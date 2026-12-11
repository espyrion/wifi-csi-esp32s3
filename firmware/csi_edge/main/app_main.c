/*
 * app_main.c — CSI -> 1D-CNN на самом ESP32-S3 (ядро 1), вывод по UART.
 *
 * Поток данных:
 *   csi_send (другая плата) --> ESP-NOW пакеты --> обратный вызов CSI
 *   --> ring buffer амплитуд 128 x 130 --> задача на ядре 1 раз в секунду
 *   собирает окно 128 x 100 (сглаживание 30 отсчётов, как при обучении)
 *   --> csi_cnn_predict_inplace() --> строка EDGE_PRED в UART.
 *
 * Формат строки (её и парсит demo_web.py):
 *   EDGE_PRED,<class_name>,<p0>,<p1>,<p2>,<p3>,<infer_ms>
 *
 * Память:
 *   веса — const в flash (~161 КБ float32 / 41 КБ int8);
 *   csi_cnn scratch — ~96 КБ SRAM (DPRAM), ring buffer — ~65 КБ.
 *   malloc внутри инференса нет: всё статическое, выделенное на этапе старта.
 *
 * Сборка и прошивка:
 *   . $HOME/esp/esp-idf/export.sh
 *   cd firmware/csi_edge && idf.py set-target esp32s3 && idf.py build flash monitor
 */
#include <math.h>
#include <stdio.h>
#include <string.h>

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#include "esp_event.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "esp_netif.h"
#include "esp_now.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "nvs_flash.h"

#include "csi_cnn.h"

#define CSI_CHANNEL        6
#define CSI_RING_T         132          /* 100 окно + 30 сглаживание + запас */
#define CSI_SMOOTH_N       30           /* 0.3 с при ~100 п/с — как при обучении */
#define CSI_SMOOTH_HALF    (CSI_SMOOTH_N / 2)  /* сглаживание центрированное,
                                                 * как moving_average() при обучении */
#define PRED_PERIOD_US     1000000LL    /* одно предсказание в секунду */

static const uint8_t CSI_SEND_MAC[6] = {0x1a, 0x00, 0x00, 0x00, 0x00, 0x00};
static const char *TAG = "csi_edge";

/* --- кольцевой буфер амплитуд (одна колонка = один пакет всех поднесущих) - */
static float s_ring[CSI_INPUT_SUB][CSI_RING_T];
static volatile int s_head;      /* индекс, куда писать следующий пакет */
static volatile int s_count;     /* сколько пакетов уже накоплено (<= RING_T) */
static TaskHandle_t s_task;

/* ------------------------------------------------------------------ Wi-Fi */
static void wifi_init(void)
{
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    ESP_ERROR_CHECK(esp_netif_init());
    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&cfg));
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));
    ESP_ERROR_CHECK(esp_wifi_set_bandwidth(ESP_IF_WIFI_STA, WIFI_BW_HT20));
    ESP_ERROR_CHECK(esp_wifi_start());
    ESP_ERROR_CHECK(esp_wifi_set_ps(WIFI_PS_NONE));
    ESP_ERROR_CHECK(esp_wifi_set_channel(CSI_CHANNEL, WIFI_SECOND_CHAN_NONE));
    ESP_ERROR_CHECK(esp_wifi_set_mac(WIFI_IF_STA, CSI_SEND_MAC));
}

static void esp_now_init_peer(void)
{
    esp_now_peer_info_t peer = {
        .channel   = CSI_CHANNEL,
        .ifidx     = WIFI_IF_STA,
        .encrypt   = false,
        .peer_addr = {0xff, 0xff, 0xff, 0xff, 0xff, 0xff},
    };
    ESP_ERROR_CHECK(esp_now_init());
    ESP_ERROR_CHECK(esp_now_set_pmk((uint8_t *)"pmk1234567890123"));
    esp_now_rate_config_t rate = {
        .phymode = WIFI_PHY_MODE_HT20,
        .rate    = WIFI_PHY_RATE_MCS0_LGI,
        .ersu    = false,
        .dcm     = false,
    };
    ESP_ERROR_CHECK(esp_now_add_peer(&peer));
    ESP_ERROR_CHECK(esp_now_set_peer_rate_config(peer.peer_addr, &rate));
}

/* ------------------------------------------------------- callback CSI (ядро 0) */
static void csi_rx_cb(void *ctx, wifi_csi_info_t *info)
{
    (void)ctx;
    if (!info || !info->buf || info->len < CSI_INPUT_SUB * 2) {
        return;
    }
    if (memcmp(info->mac, CSI_SEND_MAC, 6) != 0) {
        return;
    }

    /* Пакеты идут как пары int8 (I,Q); амплитуда = hypot(I,Q) — ровно то,
     * что писала плата в CSV (sc0..sc127), поэтому модель видит тот же вход. */
    const int8_t *buf = (const int8_t *)info->buf;
    const int head = s_head;
    for (int i = 0; i < CSI_INPUT_SUB; i++) {
        const float re = (float)buf[2 * i];
        const float im = (float)buf[2 * i + 1];
        s_ring[i][head] = sqrtf(re * re + im * im);
    }
    int next = head + 1;
    if (next >= CSI_RING_T) {
        next = 0;
    }
    s_head = next;
    if (s_count < CSI_RING_T) {
        s_count = s_count + 1;
    }

    BaseType_t woken = pdFALSE;
    if (s_task) {
        vTaskNotifyGiveFromISR(s_task, &woken);
    }
    if (woken == pdTRUE) {
        portYIELD_FROM_ISR();
    }
}

static void csi_init(void)
{
    wifi_csi_config_t csi_config = {
        .lltf_en           = true,
        .htltf_en          = true,
        .stbc_htltf2_en    = true,
        .ltf_merge_en      = true,
        .channel_filter_en = true,
        .manu_scale        = false,
        .shift             = false,
    };
    ESP_ERROR_CHECK(esp_wifi_set_promiscuous(true));
    ESP_ERROR_CHECK(esp_wifi_set_csi_config(&csi_config));
    ESP_ERROR_CHECK(esp_wifi_set_csi_rx_cb(csi_rx_cb, NULL));
    ESP_ERROR_CHECK(esp_wifi_set_csi(true));
}

/* ------------------------------------------------------------- задача (ядро 1) */
static void edge_task(void *arg)
{
    (void)arg;
    static csi_pred_t pred;
    float *win = csi_cnn_input_buffer();     /* 128x100, пишем прямо сюда */
    int64_t next_pred = esp_timer_get_time() + PRED_PERIOD_US;

    ESP_LOGI(TAG, "готово: %d классов, окно %dx%d, веса %u Б, SRAM %u Б",
             CSI_OUT_CLASSES, CSI_INPUT_SUB, CSI_INPUT_TIME,
             (unsigned)csi_cnn_weights_bytes(), (unsigned)csi_cnn_scratch_bytes());

    for (;;) {
        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(200));
        const int64_t now = esp_timer_get_time();
        if (now < next_pred || s_count < CSI_RING_T) {
            continue;
        }
        next_pred = now + PRED_PERIOD_US;

        /* Окно: последние 100 сглаженных колонок. Сглаживание центрированное
         * (30 отсчётов, половина вперёд) — ровно как moving_average(0.3 с) в
         * preprocess.py, поэтому «сейчас» отстаёт на CSI_SMOOTH_HALF = 15
         * отсчётов (~0.15 с) — для предсказаний раз в секунду это неважно. */
        const int head = s_head;
        int pos = head - CSI_INPUT_TIME - CSI_SMOOTH_HALF;  /* центр первого сглаженного */
        if (pos < 0) {
            pos += CSI_RING_T;
        }
        for (int t = 0; t < CSI_INPUT_TIME; t++, pos++) {
            if (pos >= CSI_RING_T) {
                pos = 0;
            }
            /* среднее CSI_SMOOTH_N колонок с центром в pos */
            int p = pos - CSI_SMOOTH_HALF;
            if (p < 0) {
                p += CSI_RING_T;
            }
            for (int s = 0; s < CSI_INPUT_SUB; s++) {
                float acc = 0.0f;
                int q = p;
                for (int k = 0; k < CSI_SMOOTH_N; k++, q++) {
                    if (q >= CSI_RING_T) {
                        q = 0;
                    }
                    acc += s_ring[s][q];
                }
                win[s * CSI_INPUT_TIME + t] = acc / (float)CSI_SMOOTH_N;
            }
        }

        const int64_t t0 = esp_timer_get_time();
        csi_cnn_predict_inplace(&pred);
        const float infer_ms = (esp_timer_get_time() - t0) / 1000.0f;

        /* Одна строка — одно предсказание. Порядок вероятностей = CSI_CLASSES. */
        printf("EDGE_PRED,%s,%.3f,%.3f,%.3f,%.3f,%.2f\n",
               pred.name,
               pred.prob[0], pred.prob[1], pred.prob[2], pred.prob[3],
               infer_ms);
        fflush(stdout);
    }
}

void app_main(void)
{
    esp_err_t ret = nvs_flash_init();
    if (ret == ESP_ERR_NVS_NO_FREE_PAGES || ret == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        ret = nvs_flash_init();
    }
    ESP_ERROR_CHECK(ret);

    wifi_init();
    esp_now_init_peer();
    csi_init();

    /* Инференс — на ядре 1, Wi-Fi/CSI обрабатываются на ядре 0:
     * предсказание не мешает приёму пакетов. */
    xTaskCreatePinnedToCore(edge_task, "edge_cnn", 8192, NULL, 5, &s_task, 1);
}
