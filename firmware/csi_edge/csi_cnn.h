/*
 * csi_cnn.h — инференс 1D-CNN (CsiNet) по CSI на ESP32-S3, чистый C99.
 *
 * Модель: results/cnn_model.pt, 41 124 параметра.
 * Вход: окно амплитуд [128 поднесущих][100 отсчётов] (последние 1 с при ~100 п/с).
 * Выход: 4 класса (rest, sit_stand, walk, wave), softmax.
 *
 * Внутри — никакого malloc: все промежуточные буферы статические,
 * размер фиксирован на этапе компиляции.
 */
#ifndef CSI_CNN_H
#define CSI_CNN_H

#include <stddef.h>
#include <stdint.h>

#define CSI_INPUT_SUB    128
#define CSI_INPUT_TIME   100
#define CSI_OUT_CLASSES  4

typedef struct {
    int         idx;             /* индекс класса = argmax */
    const char *name;            /* CSI_CLASSES[idx] */
    float       prob[CSI_OUT_CLASSES];
    float       confidence;      /* prob[idx] */
} csi_pred_t;

/*
 * Один forward pass.
 *   win — амплитуды, row-major [sub * CSI_INPUT_TIME + t], sub = 0..127, t = 0..99.
 *         Порядок поднесущих тот же, что в CSV-логах (sc0..sc127), значения —
 *         модули CSI (hypot(I,Q)), уже сглаженные по времени (moving_average).
 *   out — результат; не должен пересекаться с win.
 */
void csi_cnn_predict(const float *win, csi_pred_t *out);

/*
 * Режим без лишней копии (плата): заполнить csi_cnn_input_buffer() сырыми
 * амплитудами 128x100 в том же порядке, затем вызвать
 * csi_cnn_predict_inplace(). Буфер перезаписывается нормализованными
 * значениями — после вызова он уже не «сырой».
 */
float *csi_cnn_input_buffer(void);
void csi_cnn_predict_inplace(csi_pred_t *out);

/* Имя класса по индексу (для UART-строки EDGE_PRED). */
const char *csi_cnn_class_name(int idx);

/* Диагностика по памяти, байты. */
size_t csi_cnn_scratch_bytes(void);   /* статические промежуточные буферы (SRAM) */
size_t csi_cnn_weights_bytes(void);   /* веса (rodata/flash) */
size_t csi_cnn_params(void);          /* число параметров */

#endif /* CSI_CNN_H */
