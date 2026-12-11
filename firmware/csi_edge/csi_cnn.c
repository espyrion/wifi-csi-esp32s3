/*
 * csi_cnn.c — forward pass CsiNet на чистом C99, без malloc и без TFLite.
 *
 * Архитектура (совпадает с src/train_cnn.py::CsiNet):
 *   z-score (x-mean)/std
 *   Conv1d 128->32, k=5, pad=2  + ReLU + MaxPool2      -> 32 x 50
 *   Conv1d  32->64, k=3, pad=1  + ReLU + MaxPool2      -> 64 x 25
 *   Conv1d  64->64, k=3, pad=1  + ReLU + AdaptiveAvgPool(8)
 *   Flatten (channel-major) -> Linear 512->4 -> Softmax
 *
 * Веса берутся из weights.h (float32) или weights_int8.h (int8 + per-tensor
 * scale, -DCSI_USE_INT8=1). В int8-режиме де-квантизация идёт прямо в цикле
 * свёртки: веса остаются байтами в flash, память SRAM не растёт.
 */
#include <math.h>
#include <string.h>

#include "csi_cnn.h"

#ifndef CSI_USE_INT8
#define CSI_USE_INT8 0
#endif

#if CSI_USE_INT8
#include "weights_int8.h"
#else
#include "weights.h"
#endif

#if CSI_WEIGHTS_INT8
typedef int8_t csi_w_t;
#define WD(v, s) ((float)(v) * (s))
#else
typedef float csi_w_t;
#define WD(v, s) (v)
#endif

/* --- размеры по слоям --------------------------------------------------- */
#define C1_OUT 32
#define C2_OUT 64
#define C3_OUT 64
#define T_IN   CSI_INPUT_TIME           /* 100 */
#define T_C1   (T_IN / 2)               /* 50  */
#define T_C2   (T_C1 / 2)               /* 25  */
#define T_C3   T_C2                     /* 25  */
#define AP_OUT 8
#define FC_IN  (C3_OUT * AP_OUT)        /* 512 */

/* --- статические буферы: единственное, что жрёт SRAM -------------------- */
static float s_in[CSI_INPUT_SUB * T_IN];   /* вход (сырой, затем z-score) */
static float s_c1[C1_OUT * T_IN];
static float s_p1[C1_OUT * T_C1];
static float s_p2[C2_OUT * T_C2];

/* Переиспользование памяти: буфер живёт только между двумя соседними слоями.
 *   s_c2 (12800) <- s_in  (вход больше не нужен после первой свёртки)
 *   s_c3 ( 1600) <- s_c1  (c1 больше не нужен после maxpool)
 *   s_ap ( 2048) <- s_p2  (p2 больше не нужен после третьей свёртки)
 * Экономит ~19 КБ SRAM; каждая пара проверена на непересечение по времени жизни. */
#define s_c2  s_in
#define s_c3  s_c1
#define s_ap  s_p2

/* --- свёртка с падингом нулями ----------------------------------------- */
static void conv1d(const float *x, int cin, int tin,
                   const void *wp, float wscale, const float *bias,
                   int cout, int k, int pad, float *y, int tout)
{
    const int stride_w = cin * k;
    (void)wscale;   /* используется только в int8-режиме */
    for (int o = 0; o < cout; o++) {
        float *yo = y + o * tout;
        const float b = bias[o];
        for (int t = 0; t < tout; t++) {
            yo[t] = b;
        }
        for (int i = 0; i < cin; i++) {
            const float *xi = x + i * tin;
            const int base = o * stride_w + i * k;
            for (int kk = 0; kk < k; kk++) {
                float w;
#if CSI_WEIGHTS_INT8
                w = WD(((const int8_t *)wp)[base + kk], wscale);
#else
                w = WD(((const float *)wp)[base + kk], wscale);
#endif
                const int shift = kk - pad;
                int t0 = shift < 0 ? -shift : 0;
                int t1 = tout - 1;
                if (t1 > tin - 1 - shift) {
                    t1 = tin - 1 - shift;   /* не выходить за вход */
                }
                for (int t = t0; t <= t1; t++) {
                    yo[t] += w * xi[t + shift];
                }
            }
        }
    }
}

/* --- ReLU + MaxPool(2) в один проход ----------------------------------- */
static void relu_maxpool2(const float *x, int c, int tin, float *y)
{
    const int tout = tin / 2;
    for (int ch = 0; ch < c; ch++) {
        const float *xc = x + ch * tin;
        float *yc = y + ch * tout;
        for (int j = 0; j < tout; j++) {
            float a = xc[2 * j];
            float b = xc[2 * j + 1];
            float m = a > b ? a : b;
            yc[j] = m > 0.0f ? m : 0.0f;      /* relu(max) == max(relu) */
        }
    }
}

/* --- AdaptiveAvgPool1d: границы как в PyTorch (floor / ceil) ------------ */
static void adaptive_avg_pool(const float *x, int c, int tin, float *y, int tout)
{
    for (int ch = 0; ch < c; ch++) {
        const float *xc = x + ch * tin;
        float *yc = y + ch * tout;
        for (int o = 0; o < tout; o++) {
            int s = (o * tin) / tout;                  /* floor */
            int e = ((o + 1) * tin + tout - 1) / tout; /* ceil  */
            if (e > tin) {
                e = tin;
            }
            float acc = 0.0f;
            const int n = e - s;
            for (int j = s; j < e; j++) {
                acc += xc[j];
            }
            yc[o] = n > 0 ? acc / (float)n : 0.0f;
        }
    }
}

static void forward(csi_pred_t *out);

/* Нулевое копирование для платы: пишем сырые амплитуды прямо в буфер модели
 * (zero-copy по SRAM), z-score делается на месте в csi_cnn_predict_inplace(). */
float *csi_cnn_input_buffer(void)
{
    return s_in;
}

void csi_cnn_predict(const float *win, csi_pred_t *out)
{
    memcpy(s_in, win, sizeof(s_in));
    csi_cnn_predict_inplace(out);
}

void csi_cnn_predict_inplace(csi_pred_t *out)
{
    const float inv_std = 1.0f / CSI_STD;
    const int n = CSI_INPUT_SUB * T_IN;
    for (int i = 0; i < n; i++) {
        s_in[i] = (s_in[i] - CSI_MEAN) * inv_std;
    }
    forward(out);
}

static void forward(csi_pred_t *out)
{
    /* 2. Conv1d 128->32 k=5 pad=2 + ReLU + MaxPool2 ---------------------- */
    conv1d(s_in, CSI_INPUT_SUB, T_IN, W1, W1_SCALE, b1,
           C1_OUT, 5, 2, s_c1, T_IN);
    relu_maxpool2(s_c1, C1_OUT, T_IN, s_p1);

    /* 3. Conv1d 32->64 k=3 pad=1 + ReLU + MaxPool2 ----------------------- */
    conv1d(s_p1, C1_OUT, T_C1, W2, W2_SCALE, b2,
           C2_OUT, 3, 1, s_c2, T_C1);
    relu_maxpool2(s_c2, C2_OUT, T_C1, s_p2);

    /* 4. Conv1d 64->64 k=3 pad=1 + ReLU + AdaptiveAvgPool(8) ------------- */
    conv1d(s_p2, C2_OUT, T_C2, W3, W3_SCALE, b3,
           C3_OUT, 3, 1, s_c3, T_C3);
    for (int i = 0; i < C3_OUT * T_C3; i++) {
        if (s_c3[i] < 0.0f) {
            s_c3[i] = 0.0f;
        }
    }
    adaptive_avg_pool(s_c3, C3_OUT, T_C3, s_ap, AP_OUT);

    /* 5. Linear 512->4 (flatten channel-major — как nn.Flatten) ---------- */
    float logit[CSI_OUT_CLASSES];
    for (int c = 0; c < CSI_OUT_CLASSES; c++) {
        const csi_w_t *wr = &W4[c * FC_IN];
        float acc = b4[c];
        for (int i = 0; i < FC_IN; i++) {
            acc += WD(wr[i], W4_SCALE) * s_ap[i];
        }
        logit[c] = acc;
    }

    /* 6. Softmax --------------------------------------------------------- */
    float mx = logit[0];
    for (int c = 1; c < CSI_OUT_CLASSES; c++) {
        if (logit[c] > mx) {
            mx = logit[c];
        }
    }
    float sum = 0.0f;
    for (int c = 0; c < CSI_OUT_CLASSES; c++) {
        out->prob[c] = expf(logit[c] - mx);
        sum += out->prob[c];
    }
    int best = 0;
    for (int c = 0; c < CSI_OUT_CLASSES; c++) {
        out->prob[c] /= sum;
        if (out->prob[c] > out->prob[best]) {
            best = c;
        }
    }
    out->idx = best;
    out->name = CSI_CLASSES[best];
    out->confidence = out->prob[best];
}

const char *csi_cnn_class_name(int idx)
{
    if (idx < 0 || idx >= CSI_OUT_CLASSES) {
        return "?";
    }
    return CSI_CLASSES[idx];
}

size_t csi_cnn_scratch_bytes(void)
{
    return sizeof(s_in) + sizeof(s_c1) + sizeof(s_p1) + sizeof(s_p2);
}

size_t csi_cnn_weights_bytes(void)
{
    return sizeof(W1) + sizeof(W2) + sizeof(W3) + sizeof(W4)
         + sizeof(b1) + sizeof(b2) + sizeof(b3) + sizeof(b4);
}

size_t csi_cnn_params(void)
{
    return (size_t)W1_N + W2_N + W3_N + W4_N + 32 + 64 + 64 + CSI_OUT_CLASSES;
}
