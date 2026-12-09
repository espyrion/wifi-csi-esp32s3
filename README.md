# Wi-Fi CSI Activity Recognition on ESP32-S3

![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![ESP-IDF](https://img.shields.io/badge/ESP--IDF-v5.3-E7352C?logo=espressif&logoColor=white)
![ESP32-S3](https://img.shields.io/badge/MCU-ESP32--S3-000000?logo=espressif&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-green)

Распознавание активности человека по каналу Wi-Fi (CSI) без камер и носимых датчиков.
Две платы **ESP32-S3-DevKitC-1** работают как передатчик и приёмник: движения в зоне
меняют амплитуды 64 поднесущих, а конвейер превращает поток `CSI_DATA` в класс
активности. Проект проверен на открытом ESP32-датасете и на синтетике; собственная
запись v1 ещё ждёт плат.

## Конвейер

```mermaid
flowchart LR
    TX["TX ESP32-S3<br/>csi_send"] -->|"Wi-Fi, канал 6, HT20"| RX["RX ESP32-S3<br/>csi_recv"]
    RX -->|"UART0, 921600 8N1"| SR["serial_reader.py"]
    SR --> P["preprocess.py<br/>сглаживание + окна"]
    P --> F["features.py<br/>8 статистик × 64 поднесущие"]
    P --> C["train_cnn.py<br/>CsiNet (1D-CNN)"]
    F --> R["train_rf.py<br/>Random Forest"]
    R --> RT["realtime.py"]
    C --> RT
```

```
TX ESP32-S3 -> Wi-Fi ch6 HT20 -> RX ESP32-S3 -> UART0 921600 -> serial_reader.py
    -> preprocess.py -> features.py / CsiNet -> realtime.py
```

Окно по умолчанию — 1,0 с при перекрытии 0,5; на поднесущую считается 8 статистик
(`mean`, `std`, `max`, `min`, `median`, `ptp`, `skew`, `kurt`). Все параметры окна и
частоты — аргументы командной строки и сохраняются внутрь `npz`, поэтому цифры в
отчёте всегда можно пересчитать.

## Ключевые результаты

| Эксперимент | Условие | Результат |
|---|---|---|
| Утечка при сплите, ESP32-датасет | Random Forest, 300 деревьев: случайное деление окон против `GroupKFold(5)` по испытаниям | **87,7 %** против **84,7 %** |
| Утечка при сплите, синтетика | 5 классов, разброс записи `sigma_b = 3,0`: случайное деление против `GroupKFold(5)` | **100,0 %** против **44,5 %** |
| Кросс-субъектный тест (LOPO) | `GroupKFold(4)` по людям, 4 испытуемых, macro-F1 0,428 | **45,4 %** |
| RF против 1D-CNN | Один фолд `GroupKFold(3)`: 22 386 окон обучения / 11 214 проверки | **84,5 %** против **84,1 %** |
| Инференс на окно | Замер на CPU, 100 окон после прогрева | **34,96 мс** RF против **0,125 мс** CsiNet (**×279**) |
| Размер модели | `CsiNet`: 3 свёрточных слоя, `AdaptiveAvgPool1d(8)`, dropout 0,3 | **30 884 параметра** |

Честная трактовка:

- Разрыв 87,7 → 84,7 % на открытом датасете невелик, потому что испытания там
  независимы; синтетический опыт показывает механизм утечки в чистом виде: при
  `sigma_b = 3,0` случайный сплит запоминает записи и даёт 100 %, а честный
  групповой — 44,5 %. Поэтому во всех отчётах используется `GroupKFold`.
- LOPO-тест — главный ограничитель: на новом человеке точность падает до 45,4 %.
  Без адаптации под пользователя (калибровка на нескольких его записях) модель
  переносится плохо; это заложено в план датасета v1.
- RF и CsiNet на одном фолде практически равны по точности, но CsiNet в 279 раз
  быстрее на инференсе и в 30 раз компактнее по числу параметров, чем 300-деревянный
  лес с 512 признаками на листе.

Источники чисел: `results/rf_results.json`, `results/leaky/rf_results.json`,
`results/leakage_results.json`, `results/cross_subject/rf_results.json`,
`results/model_benchmark.json`.

## Железо и прошивки

| Параметр | Значение |
|---|---|
| Платы | 2 × **ESP32-S3-DevKitC-1**, модуль **ESP32-S3-WROOM-1-N16R8** |
| Flash / PSRAM | 16 МБ / 8 МБ, `dio`, 80 МГц, образ пишется с `0x0` |
| Прошивки | `csi_send` (TX) и `csi_recv` (RX), примеры esp-csi |
| Канал Wi-Fi | **6** (2,4 ГГц, `WIFI_BAND_MODE_2G_ONLY`) |
| Ширина канала | **HT20**, 20 МГц, второй канал выключен |
| Интервал отправки | **10 мс** (`CONFIG_SEND_INTERVAL_MS 10`) |
| Консоль | **UART0**, 8N1 **921600**, TX GPIO43 / RX GPIO44 |
| ESP-IDF | **v5.3**, esp-csi commit `8633d67152db2808f141cc1595970aa9cf406045` |

Кабель подключается в разъём **USB-C «UART»** (мост CP210x), а не в нативный USB:
консоль жёстко привязана к UART0, второй консоли в прошивке нет. Плата нужна именно
с 16 МБ flash — на N8R2/N8R8 образ не запустится.

Полные параметры, sha256 merged-образов и команды прошивки для Linux и Windows —
в [`firmware/README.md`](firmware/README.md). Сами `.bin` лежат в ассетах релиза
`v0.5-week5`, в git они не хранятся.

## Быстрый старт

```bash
git clone https://github.com/espyrion/wifi-csi-esp32s3.git
cd wifi-csi-esp32s3

python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
# если индекс не отдаёт колесо torch==2.15.0+cpu:
# pip install torch --index-url https://download.pytorch.org/whl/cpu
```

Проверка конвейера без плат — на синтетике:

```bash
python src/make_synthetic.py --out data/raw/v1 --records 3 --seconds 8
python src/preprocess.py --raw data/raw/v1 --out data/processed/v1.npz
python src/features.py --npz data/processed/v1.npz --out data/processed/v1_feat.npz
python src/train_rf.py --npz data/processed/v1_feat.npz --folds 5 --out results --save-model
python src/train_cnn.py --npz data/processed/v1.npz --folds 5 --epochs 30 --out results
python src/realtime.py --replay data/raw/v1/20261111_p1_05_wave.csv --fs 95 \
    --model results/rf_model.joblib
```

Воспроизведение чисел на открытом ESP32-датасете (в репозиторий он не входит):

```bash
git clone https://huggingface.co/datasets/ilyakolosov/WIFI-CSI-Dataset data/public/hf_wifi_csi
python src/load_public.py --path data/public/hf_wifi_csi --out data/processed/wild.npz
python src/features.py --npz data/processed/wild.npz --out data/processed/wild_feat.npz
python src/train_rf.py --npz data/processed/wild_feat.npz --folds 5 --trees 300 --out results
python src/train_cnn.py --npz data/processed/wild.npz --folds 3 --epochs 30 --out results/wild_cnn
python src/benchmark_models.py --npz data/processed/wild.npz --feat data/processed/wild_feat.npz
```

Запись с плат и работа в реальном времени:

```bash
python src/serial_reader.py --port /dev/ttyUSB1 --baud 921600 \
    --out data/raw/live.csv --duration 60
python src/realtime.py --port /dev/ttyUSB1 --fs 95 --model results/rf_model.joblib
```

Анализатор недели 5 (частота пакетов и реакция на движение):

```bash
python src/analyze_week5.py \
    --probe60 data/raw/probe_60s.csv \
    --move data/raw/probe_move.csv \
    --out-dir results
```

Он пишет `week5_probe_stats.json`, `intervals.png` и `motion_test.png`; неполный CSV —
это ошибка с кодом возврата 2, а не пустой отчёт.

## Структура репозитория

```
.
├── .github/workflows/ci.yml   # py_compile по src/*.py и scripts/*.py
├── src/                       # конвейер
│   ├── serial_reader.py       # UART0 -> CSV
│   ├── record.py              # запись блока датасета по протоколу
│   ├── preprocess.py          # сглаживание и нарезка на окна
│   ├── features.py            # 8 статистик на поднесущую
│   ├── train_rf.py            # Random Forest + GroupKFold
│   ├── train_cnn.py           # CsiNet (1D-CNN) + GroupKFold
│   ├── realtime.py            # поток/CSV -> окно -> класс
│   ├── load_public.py         # адаптер открытого ESP32-датасета
│   ├── inspect_public.py      # приёмка публичного датасета
│   ├── make_synthetic.py      # синтетика для проверки без железа
│   ├── leakage_experiment.py  # цена утечки при сплите по окнам
│   ├── benchmark_models.py    # RF против CsiNet на одном фолде
│   ├── fold_check.py          # проверка классов в фолдах
│   ├── centering_experiment.py# центрирование окон
│   ├── check_protocol.py      # валидация сессии записи
│   └── setup_esp_idf.sh       # сборка прошивок в чистом окружении
├── scripts/                   # генераторы docx-методичек
├── firmware/
│   ├── csi_send/              # app_main.c, sdkconfig, flash_args
│   ├── csi_recv/
│   ├── bin/                   # merged-образы (в git не входят)
│   ├── release/               # канонические образы + SHA256SUMS.txt
│   └── README.md              # параметры стенда и команды прошивки
├── docs/                      # протокол записи, заметки недели 5, схема, сэмплы
├── results/                   # JSON-метрики экспериментов
├── reports/                   # отчёт недели 5 (HTML и PDF)
├── requirements.txt
├── LICENSE
└── README.md
```

`data/`, `.venv/`, веса моделей (`*.pt`, `*.joblib`), `.bin`, `.docx` и пакет
`handoff/` в git не попадают — см. `.gitignore`.

## Ограничения и статус

**Проверено на реальных файлах:**

- открытый ESP32 CSI-датасет (MIT, Hugging Face `ilyakolosov/WIFI-CSI-Dataset`):
  4 человека × 4 класса × 100 испытаний × 3 приёмника = 4 800 файлов; окно 1,0 с и
  перекрытие 0,5 дают **33 600 окон** и 1 600 испытаний. Имена классов в датасете —
  `label_00…label_03`, текстового соответствия авторы не опубликовали;
- честные сплиты `GroupKFold` по испытаниям и LOPO по людям, сравнение RF и CsiNet,
  парсер `serial_reader.py` на `docs/samples.txt` (199 принято / 5 отброшено) и
  `docs/samples_with_timestamp.txt` (50 / 2);
- прошивки собраны под `esp32s3`, merged-образы совпадают по sha256 с прошлой сборкой.

**Ещё не проверено:**

- собственная запись v1: платы у тиммейта, датасет пока не снят. Поэтому в отчётах
  нет реальной частоты пакетов и реального отношения «движение / фон»;
- прошивка на железе: образы собраны на хосте, но не прошиты; чек-лист недели 5
  в `firmware/README.md` открыт;
- перенос на нового человека: LOPO 45,4 % означает, что нужна калибровка под
  пользователя, а не «просто обучить на всех».

**Синтетика — это не измерения.** Числа `99,82 п/с` и `×95,38` из
`docs/lab_notes_week5.md` получены на сгенерированном CSV для проверки арифметики
анализатора; они не характеризуют канал и не подставляются в таблицу результатов.

## Авторы и лицензия

Меркушев М. М., Казаков Е. В. — ПГТУ (Йошкар-Ола), 2026.

Код распространяется по лицензии [MIT](LICENSE). Открытый датасет
`WiFi CSI Router Reception Dataset` (`ilyakolosov/WIFI-CSI-Dataset`) используется
по его собственной MIT-лицензии и в репозиторий не включён.
