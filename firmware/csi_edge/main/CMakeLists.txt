# C-модуль инференса лежит в родительском каталоге, чтобы его можно было
# собрать и на ПК (gcc), и в ESP-IDF одним и тем же csi_cnn.c.
idf_component_register(
    SRCS "app_main.c" "../csi_cnn.c"
    INCLUDE_DIRS "." ".."
    REQUIRES esp_wifi esp_netif esp_event nvs_flash esp_timer
)
