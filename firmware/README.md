# Прошивки CSI: параметры стенда (неделя 5)

Статус: **собрано и проверено на хосте, не прошито.** Платы физически у товарища, поэтому
прошивка, smoke-test и сбор CSI (`data/raw/probe_60s.csv`, `probe_move.csv`) — долг,
см. чек-лист внизу.

## Где лежат бинарники

| Путь | Что это |
|---|---|
| `firmware/release/csi_send_merged.bin` | **канонический** merged-образ TX (шить с `0x0`) |
| `firmware/release/csi_recv_merged.bin` | **канонический** merged-образ RX (шить с `0x0`) |
| `firmware/release/SHA256SUMS.txt` | контрольные суммы (`sha256sum -c`) |
| `firmware/bin/*.bin` | те же образы предыдущей сборки, оставлены для `docs/hardware_guide.md`; побайтово совпадают с `release/` |
| `handoff/week5/` | пакет для товарища: оба образа + `SHA256SUMS.txt` + `serial_reader.py` + `requirements_teammate.txt` |

Обычные (не merged) образы приложения: `~/esp/esp-csi/examples/get-started/csi_{send,recv}/build/csi_{send,recv}.bin`
(741504 / 745040 B).

## Параметры

| Параметр | Значение |
|---|---|
| Платы | 2 × **ESP32-S3-DevKitC-1**, модуль **ESP32-S3-WROOM-1-N16R8** (16 МБ flash / 8 МБ PSRAM) |
| Прошивки | `csi_send` → TX, `csi_recv` → RX (`~/esp/esp-csi/examples/get-started/`) |
| Канал Wi-Fi | **6** (`CONFIG_LESS_INTERFERENCE_CHANNEL 6` в обоих `main/app_main.c`, `ESP-NOW peer.channel = 6`) |
| Ширина канала | **20 МГц** (`WIFI_BW_HT20`, `WIFI_PHY_MODE_HT20`, `WIFI_SECOND_CHAN_NONE`) |
| Интервал отправки | **10 мс** (`CONFIG_SEND_INTERVAL_MS 10`, `usleep(1000 * CONFIG_SEND_INTERVAL_MS)`) |
| Консоль | **строго UART0**, 8N1 **921600** (`CONFIG_ESP_CONSOLE_UART_CUSTOM=y`, `CONFIG_ESP_CONSOLE_UART_CUSTOM_NUM_0=y`, `CONFIG_ESP_CONSOLE_UART_NUM=0`, TX GPIO43 / RX GPIO44, `CONFIG_ESP_CONSOLE_SECONDARY_NONE=y`) |
| Логи | `CONFIG_LOG_DEFAULT_LEVEL_WARN=y` (уровень 2), secondary console выключена |
| Flash | **16 МБ**, `CONFIG_ESPTOOLPY_FLASHSIZE_16MB=y`; `flash_mode=dio`, `flash_freq=80m`, bootloader `0x0`, table `0xa000`, app `0x20000` |
| Версия ESP-IDF | **v5.3-dirty** (`idf.py --version`), сборка через `src/setup_esp_idf.sh` |
| esp-csi commit | `8633d67152db2808f141cc1595970aa9cf406045` |
| esptool | v4.13.0; merged собран `idf.py merge-bin` (в IDF 5.3 команда есть) |

### Два обязательных требования к железу

1. **Кабель — в разъём «UART», не в нативный USB.** Консоль в прошивке жёстко привязана к
   UART0 (TX GPIO43 / RX GPIO44) и второй консоли нет (`CONFIG_ESP_CONSOLE_SECONDARY_NONE=y`).
   На двухпортовой ESP32-S3-DevKitC-1 вывод идёт только через мост CP210x — это разъём
   **USB-C «UART»** у края платы, рядом с кнопками `BOOT`/`RST`. Второй разъём (маркировка
   `USB`) подключён к встроенному USB-Serial-JTAG: там не будет ни лога загрузки, ни строк
   `CSI_DATA`.
2. **Плата — именно ESP32-S3 с 16 МБ flash (N16R8).** Образ собран под `--flash_size 16MB`,
   режим `dio`, частоту `80m`; на модуле с 8 МБ (N8R2/N8R8) и на обычном ESP32 DevKit V1
   прошивка не запустится. Маркировка на экране модуля: `ESP32-S3-WROOM-1-N16R8`.

## Бинарники (sha256)

```
cc062ff5bfc58ea188d3656f3a5a17c9ee718b8e4fff8e08c76fd1fc66f9d107  csi_send_merged.bin   872576 B
d6c7ea59147f7ade7219c68e681e69499e1fad1ccfa931a887e95d7283299e51  csi_recv_merged.bin   876112 B
```

Пересборка `idf.py build && idf.py merge-bin` даёт те же хеши — сборка воспроизводима.

## Прошивка

Параметры из `build/flash_args` одинаковы для обоих проектов:
`--flash_mode dio --flash_freq 80m --flash_size 16MB`, образ пишется с `0x0`.

### Linux

```bash
source ~/wifi-csi/src/setup_esp_idf.sh     # или: . ~/esp/esp-idf/export.sh
# порт: ls -l /dev/serial/by-id/
python -m esptool --chip esp32s3 -p /dev/ttyUSB0 -b 921600 \
    write_flash --flash_mode dio --flash_freq 80m --flash_size 16MB \
    0x0 csi_send_merged.bin
python -m esptool --chip esp32s3 -p /dev/ttyUSB1 -b 921600 \
    write_flash --flash_mode dio --flash_freq 80m --flash_size 16MB \
    0x0 csi_recv_merged.bin
```

### Windows (PowerShell / cmd)

```powershell
py -m pip install esptool
py -m esptool --chip esp32s3 -p COM5 -b 921600 write_flash --flash_mode dio --flash_freq 80m --flash_size 16MB 0x0 csi_send_merged.bin
py -m esptool --chip esp32s3 -p COM6 -b 921600 write_flash --flash_mode dio --flash_freq 80m --flash_size 16MB 0x0 csi_recv_merged.bin
```

Номера `COM*` — свои (Диспетчер устройств → «Порты (COM и LPT)», устройство `Silicon Labs CP210x`).
Проверка суммы на Windows: `certutil -hashfile csi_send_merged.bin SHA256` и сверить с
`SHA256SUMS.txt`, либо
`py -c "import hashlib;print(hashlib.sha256(open('csi_send_merged.bin','rb').read()).hexdigest())"`.

Если плата не входит в bootloader — зажать `BOOT`, нажать `RST`, отпустить `RST`, отпустить `BOOT`.
Права на порт в Arch — группа `uucp` (не `dialout`).

## Реальная частота и длина окна

Измеренная частота на стенде: **не измерена** (нет плат). После C1 подставить сюда `fs_real`
из `results/week5_probe_stats.json` / отчёта C1.

Правило расчёта длины окна по реальной частоте:

```
fs_real = 1 / median(dt),  dt = np.diff(timestamp), фильтр 0 < dt < 0.5
N_отсчётов(окно T сек) = round(fs_real * T)
```

Пример: `fs_real = 60 п/с`, окно 1,0 с → `N = 60`; окно 0,5 с → `N = 30`. Окно задаётся
в отсчётах, а не «на глазок», иначе у TX/RX с разной реальной частотой получаются окна
разной длительности.

## Что изменено относительно апстрима esp-csi

- `csi_send/sdkconfig.defaults`, `csi_recv/sdkconfig.defaults`: `CONFIG_ESPTOOLPY_FLASHSIZE_16MB=y`,
  `CONFIG_ESP_CONSOLE_UART_CUSTOM=y` (IDF 5.3 не даёт задать baud иначе) + `..._CUSTOM_NUM_0=y`,
  `CONFIG_ESP_CONSOLE_UART_NUM=0`, TX GPIO43 / RX GPIO44, `CONFIG_ESP_CONSOLE_UART_BAUDRATE=921600`,
  `CONFIG_ESP_CONSOLE_SECONDARY_NONE=y`, `CONFIG_LOG_DEFAULT_LEVEL_WARN=y`,
  `CONFIG_PARTITION_TABLE_OFFSET=0xa000`.
- `csi_send/main/app_main.c`: канал 6, HT20, `CONFIG_SEND_INTERVAL_MS 10`.
- `csi_recv/main/app_main.c`: канал 6, HT20, построчный `compensate_gain` переведён `ESP_LOGI → ESP_LOGD`
  (рвал строки `CSI_DATA`).
- `csi_recv`: старый `sdkconfig`/`build` были от esp32 — пересозданы под `esp32s3`.

Копии изменённых файлов и итоговых `sdkconfig` — в `firmware/csi_send/` и `firmware/csi_recv/`
(`app_main.c`, `sdkconfig.defaults`, `sdkconfig`, `flash_args`).

## Чек-лист недели 5

- [x] Параметры обеих прошивок согласованы и зафиксированы (канал 6, 20 МГц, 10 мс, 921600, UART0)
- [x] Оба образа собраны под `esp32s3`, версия ESP-IDF и commit esp-csi зафиксированы
- [x] merged-образы + `SHA256SUMS.txt` в `firmware/release/`, сборка воспроизводима
- [x] `docs/hardware_guide.md` + `docs/setup_diagram.png` готовы и проверены визуально
- [ ] Прошить TX и RX, smoke-test 5 с (строки `CSI_DATA` целые)
- [ ] `data/raw/probe_60s.csv` + `results/intervals.png`, реальная частота в этой таблице
- [ ] `data/raw/probe_move.csv` + `results/motion_test.png`, реакция на движение численно
