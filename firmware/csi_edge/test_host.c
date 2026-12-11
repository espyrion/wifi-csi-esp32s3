/*
 * test_host.c — проверка C-инференса на ПК (gcc) против эталона PyTorch.
 *
 * Сборка:
 *   gcc -O3 -std=c99 -o /tmp/test_csi test_host.c csi_cnn.c -lm
 *   gcc -O3 -std=c99 -DCSI_USE_INT8=1 -o /tmp/test_csi_int8 test_host.c csi_cnn.c -lm
 *
 * Сравниваем вероятности softmax из C с TEST_PROBS (PyTorch) на 5 реальных
 * тестовых окнах и замеряем время одного forward pass.
 */
#define _POSIX_C_SOURCE 199309L
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "csi_cnn.h"
#include "test_vectors.h"

#ifndef CSI_USE_INT8
#define CSI_USE_INT8 0
#endif
#if CSI_USE_INT8
#define MODE_NAME "int8 (per-tensor scale)"
#else
#define MODE_NAME "float32"
#endif

#if CSI_USE_INT8
#define TOL_PROB 5e-3f   /* int8 деградирует по определению; классы должны совпасть */
#else
#define TOL_PROB 1e-4f
#endif

static double now_ms(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1e3 + ts.tv_nsec / 1e6;
}

int main(void)
{
    printf("=== CsiNet: C99 forward vs PyTorch ===\n");
    printf("режим весов: %s\n", MODE_NAME);
    printf("параметров: %zu, веса: %zu байт (%.1f КБ), SRAM-буферы: %zu байт (%.1f КБ)\n",
           csi_cnn_params(), csi_cnn_weights_bytes(),
           csi_cnn_weights_bytes() / 1024.0,
           csi_cnn_scratch_bytes(), csi_cnn_scratch_bytes() / 1024.0);
    printf("вход: %d x %d = %zu байт; классов: %d\n\n",
           CSI_INPUT_SUB, CSI_INPUT_TIME,
           (size_t)CSI_INPUT_SUB * CSI_INPUT_TIME * sizeof(float), CSI_OUT_CLASSES);

    printf("%-10s %-10s %-10s %-9s %s\n",
           "окно", "эталон", "C", "max|dp|", "вероятности C / PyTorch");
    printf("%s\n", "--------------------------------------------------------------");

    float worst = 0.0f;
    int matched = 0;

    for (int w = 0; w < TEST_N; w++) {
        csi_pred_t pred;
        csi_cnn_predict(TEST_WIN[w], &pred);

        float max_dp = 0.0f;
        for (int c = 0; c < CSI_OUT_CLASSES; c++) {
            float d = fabsf(pred.prob[c] - TEST_PROBS[w][c]);
            if (d > max_dp) {
                max_dp = d;
            }
        }
        if (max_dp > worst) {
            worst = max_dp;
        }
        int ref_idx = 0;
        for (int c = 1; c < CSI_OUT_CLASSES; c++) {
            if (TEST_PROBS[w][c] > TEST_PROBS[w][ref_idx]) {
                ref_idx = c;
            }
        }
        int ok = (ref_idx == pred.idx);
        matched += ok;

        printf("%-10s %-10s %-10s %.2e %s [%.3f %.3f %.3f %.3f] / [%.3f %.3f %.3f %.3f]\n",
               TEST_TRUE[w], csi_cnn_class_name(ref_idx), pred.name, max_dp,
               ok ? "OK" : "FAIL",
               pred.prob[0], pred.prob[1], pred.prob[2], pred.prob[3],
               TEST_PROBS[w][0], TEST_PROBS[w][1], TEST_PROBS[w][2], TEST_PROBS[w][3]);
    }

    /* --- время: 20 прогонов на окно, берём среднее и минимум ------------ */
    csi_pred_t pred;
    const int iters = 20;
    double best = 1e9, total = 0.0;
    for (int rep = 0; rep < 5; rep++) {          /* прогрев кэша */
        csi_cnn_predict(TEST_WIN[0], &pred);
    }
    for (int w = 0; w < TEST_N; w++) {
        for (int it = 0; it < iters; it++) {
            double t0 = now_ms();
            csi_cnn_predict(TEST_WIN[w], &pred);
            double dt = now_ms() - t0;
            total += dt;
            if (dt < best) {
                best = dt;
            }
        }
    }
    printf("\nвремя forward pass (x86_64, gcc -O3): avg %.3f мс, min %.3f мс "
           "(%d прогонов на 5 окнах)\n", total / (TEST_N * iters), best, TEST_N * iters);

    printf("\nИТОГ: классов совпало %d/%d, max abs diff vs PyTorch = %.2e (порог %.0e)\n",
           matched, TEST_N, worst, TOL_PROB);
    if (matched != TEST_N || worst > TOL_PROB) {
        printf("РЕЗУЛЬТАТ: FAIL\n");
        return 1;
    }
    printf("РЕЗУЛЬТАТ: OK\n");
    return 0;
}
