<div align="center">

# Wi-Fi CSI on ESP32-S3

**Приватное распознавание активности человека по каналу Wi‑Fi — без видеокамер, без носимых датчиков, на двух платах за пару тысяч рублей.**

[![CI](https://github.com/espyrion/wifi-csi-esp32s3/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/espyrion/wifi-csi-esp32s3/actions/workflows/ci.yml)
[![ESP32-S3](https://img.shields.io/badge/ESP32--S3-2%20%C3%97%20DevKitC--1-0F172A?style=for-the-badge&logo=espressif&logoColor=10B981)](https://www.espressif.com/en/products/socs/esp32-s3)
[![ESP-IDF](https://img.shields.io/badge/ESP--IDF-5.3%20%2F%205.5-10B981?style=for-the-badge)](https://github.com/espressif/esp-idf)
[![PyTorch](https://img.shields.io/badge/PyTorch-1D--CNN%20CsiNet-0F172A?style=for-the-badge&logo=pytorch&logoColor=10B981)](https://pytorch.org/)
[![Edge C99](https://img.shields.io/badge/Edge%20C99-40.6%20KB%20int8-10B981?style=for-the-badge)](firmware/csi_edge)
[![Macro-F1](https://img.shields.io/badge/Macro--F1-0.765-0F172A?style=for-the-badge)](results/cnn_real_metrics.json)
[![ПГТУ](https://img.shields.io/badge/%D0%9F%D0%93%D0%A2%D0%A3-2026-10B981?style=for-the-badge)](https://volgatech.net/)

[Архитектура](#архитектура) · [Живое демо](#живое-демо) · [Результаты](#валидация-и-метрики) · [Edge AI (C99)](#автономный-edge-ai-на-c99-firmwarecsi_edge) · [Быстрый старт](#быстрый-старт) · [Ограничения](#ограничения-и-roadmap)

[![Веб-дашборд Wi-Fi CSI](reports/dashboard_web.png)](src/demo_web.py)

<sub><b>src/demo_web.py</b> — живой дашборд: радиолуч TX ⇢ RX, тепловая карта 128 поднесущих, «сейсмограф эфира» и строка предсказания. Поток — Server-Sent Events, ~18 кадров/с.</sub>

</div>

---

## Зачем это нужно

Wi‑Fi — это уже развёрнутая сенсорная сеть: каждый пакет несёт 128 комплексных отсчётов канала (CSI). Человек, идущий через луч, меняет амплитуды и фазы — этого достаточно, чтобы отличить покой от ходьбы, а `sit ↔ stand` от `wave`, не снимая ни одного пикселя.

| Подход | Что измеряет | Видео | Ориентир по цене | Главный минус |
|---|---|---|---|---|
| Камера + CV | поза, лицо, силуэт | пиксели | 2 000 – 15 000 ₽ | снимает всё, что попало в кадр; нужен свет; юридически чувствительна |
| Носимые датчики | акселерометр, пульс | 0 | 3 000 – 20 000 ₽ | нужно носить и заряжать; человек снимает браслет |
| мм‑радар, 60 ГГц | дыхание, микро‑движения | 0 | 8 000 – 40 000 ₽ | узкий луч, дорого, почти нет открытых моделей |
| **Wi‑Fi CSI, 2 × ESP32‑S3** | искажения радиоканала телом | **0 пикселей** | **~1 500 – 2 500 ₽ за пару** | видит только крупную моторику, зависит от расстановки |

## Ключевые цифры

| Частота кадров CSI | Сенсор | Модель | Качество (без утечки) | Автономный инференс |
|:---:|:---:|:---:|:---:|:---:|
| **100 п/с** ESP‑NOW | **128** поднесущих OFDM | **41 124** параметра · 160,6 КиБ fp32 | **Macro‑F1 0,765** · Accuracy 75,7 % | **40,6 КБ** int8 в flash / **75 КБ** SRAM |

## Архитектура

[![Конвейер обработки Wi-Fi CSI: от ESP-NOW до двух потребителей модели](docs/assets/pipeline_github.svg)](docs/assets/pipeline_github.svg)

<details>
<summary>То же самое в Mermaid (текстовая версия схемы)</summary>

```mermaid
flowchart LR
    TX["ESP32-S3 TX<br/>csi_send<br/>канал 6, HT20"]
    LINK["ESP-NOW<br/>~100 пакетов/с"]
    RX["ESP32-S3 RX<br/>csi_recv"]
    UART["UART0<br/>921600 8N1 · CSI_DATA"]
    PRE["MA 0,3 с<br/>+ z-score по train"]
    CNN["1D-CNN (CsiNet)<br/>41 124 параметра"]
    WEB["Веб-дашборд<br/>demo_web.py · SSE ~18 Гц"]
    EDGE["Автономный C99<br/>csi_edge.bin · 40,6 КБ int8"]

    TX --> LINK --> RX --> UART --> PRE --> CNN
    CNN --> WEB
    CNN --> EDGE
```

</details>

Передатчик и приёмник — ESP32‑S3‑DevKitC‑1 на канале 6 (HT20). Приёмник отдаёт каждый пакет строкой `CSI_DATA,...` в UART0 на 921600; дальше один и тот же путь обработки, что при обучении: центрированное скользящее среднее 0,3 с, окно 1,0 с с шагом 0,5 с, z‑score по статистикам train. Ветвление в конце — это два потребителя одной модели: десктопный дашборд и прошивка, где forward pass целиком на C.

## Живое демо

`src/demo_web.py` — один файл, ни Node.js, ни внешних бандлов: страница встроена, данные идут через SSE.

| Режим | Ключ | Что показывает |
|---|---|---|
| Сенсор без модели | `--port` / `--replay` | класс `ПОКОЙ / ДВИЖЕНИЕ` по адаптивному порогу (медиана дисперсии первых 3 с фона ×2,5) |
| Random Forest | `--model results/rf_model.joblib` | класс и уверенность из `src/realtime.py` |
| 1D‑CNN | `--torch results/cnn_model.pt` | те же окна и нормализация, что в прошивке `csi_edge` |
| Прошивка на плате | строка `EDGE_PRED,...` в порту | предсказание уже с ESP32‑S3, дашборд её только рисует |

Кнопка «Запись» пишет `data/raw/live_YYYYMMDD_HHMMSS_<label>.csv` в формате `timestamp,label,rssi,sc0..scN-1` — тот же, что у `src/serial_reader.py`, поэтому файл сразу принимают `preprocess.py` и `--replay`.

## Валидация и метрики

Метрики сняты на **собственной записи** двух плат, а не на открытом датасете: 4 класса, `fs ≈ 100 п/с`, 128 поднесущих.

| Класс | Пакетов | Длительность, с | Окна train / val / test |
|---|---:|---:|---:|
| `rest` (покой) | 6 354 | 63,58 | 87 / 18 / 18 |
| `sit_stand` (сажусь‑встаю) | 5 431 | 54,35 | 75 / 15 / 15 |
| `walk` (ходьба) | 6 452 | 64,54 | 89 / 18 / 18 |
| `wave` (махание руками) | 8 067 | 80,68 | 111 / 23 / 23 |
| **Итого** | **26 304** | **263,15** | **362 / 74 / 74** |

Разбиение — **строго по времени внутри каждой записи** (70 / 15 / 15 % подряд идущими блоками, без перемешивания окон). Окна train, val и test не пересекаются, поэтому цифры ниже — это не запоминание конкретных фрагментов записи.

| Класс | Precision | Recall | F1 | Support |
|---|---:|---:|---:|---:|
| `rest` | 0,857 | 1,000 | 0,923 | 18 |
| `sit_stand` | 1,000 | 0,667 | 0,800 | 15 |
| `walk` | 0,538 | 0,778 | 0,636 | 18 |
| `wave` | 0,824 | 0,609 | 0,700 | 23 |
| **Итог** | — | — | **0,765 macro‑F1** | **74** |

**Accuracy 75,7 %** (56 из 74 окон), **Macro‑F1 0,765**, 95 % доверительный интервал Уилсона — **[64,8 %; 84,0 %]**. Валидация: accuracy 82,4 %, macro‑F1 0,824, лучшая эпоха — 17 из 32.

<details>
<summary>Матрица ошибок 4 × 4 (истина → предсказание)</summary>

| истина \ предсказано | `rest` | `sit_stand` | `walk` | `wave` |
|---|---:|---:|---:|---:|
| `rest` | **18** | 0 | 0 | 0 |
| `sit_stand` | 0 | **10** | 5 | 0 |
| `walk` | 1 | 0 | **14** | 3 |
| `wave` | 2 | 0 | 7 | **14** |

Основная путаница — `sit_stand → walk` (5 окон) и `wave → walk` (7 окон): обе пары дают похожий всплеск дисперсии на одном луче.

</details>

Источник цифр — [`results/cnn_real_metrics.json`](results/cnn_real_metrics.json) (`test.per_class`, `test.confusion_matrix`); сама модель — [`results/cnn_model.pt`](results/cnn_model.pt) (165 КБ, лежит в репозитории как исключение из правила `*.pt`, чтобы дашборд запускался сразу после клона).

## Автономный Edge AI на C99 (`firmware/csi_edge`)

Модель выгружается в чистый C скриптом [`src/export_c_model.py`](src/export_c_model.py) — без TFLite и без microTVM: три `conv1d`, ReLU + MaxPool, `AdaptiveAvgPool(8)`, `Linear 512→4`, softmax. Никакого `malloc`: все буферы статические, размеры известны на этапе компиляции, промежуточные слои переиспользуют память друг друга.

| Метрика | PyTorch fp32 | C99 fp32 | C99 int8 |
|---|---:|---:|---:|
| Размер весов | 160,6 КиБ (41 124 × 4 Б) | 160,6 КиБ (`weights.h`) | **40,6 КиБ** (`weights_int8.h`) |
| SRAM на инференс | — (куча Python/Torch) | 75,0 КиБ static | 75,0 КиБ static |
| `max\|Δp\|` против PyTorch | 7,45·10⁻⁸ (numpy ↔ torch) | 1,19·10⁻⁷ | 2,45·10⁻⁴ |
| Совпадение классов, 5 окон | эталон | **5/5** | **5/5** |
| Forward pass, x86_64 `gcc -O3` | — | 0,328 мс | 0,313 мс |
| Сборка | — | `gcc -O3` OK · **ESP‑IDF v5.3, 0 warnings** | `gcc -O3 -DCSI_USE_INT8=1` OK · кросс‑компиляция `xtensa-esp32s3-elf-gcc -Wall -Wextra`, 0 warnings |

Первые две строки — из [`firmware/csi_edge/export_meta.json`](firmware/csi_edge/export_meta.json), остальные — из вывода хост‑теста `firmware/csi_edge/test_host.c` (реальные тестовые окна, эталонные вероятности PyTorch зашиты в `test_vectors.h`). Прошивка печатает в UART строку `EDGE_PRED,<класс>,<p0..p3>,<мс>` — её же умеет читать дашборд.

## Быстрый старт

Нужны Python 3.12+, `gcc` и (для прошивки) ESP‑IDF 5.3. Платы для первых трёх шагов не требуются.

```bash
git clone https://github.com/espyrion/wifi-csi-esp32s3.git
cd wifi-csi-esp32s3
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

**1. Дашборд без плат — офлайн‑реплей.** Синтетическая запись в формате `serial_reader.py`, затем воспроизведение:

```bash
python src/make_synthetic.py --out data/raw/v1 --records 1 --seconds 20 --fs 95
python src/demo_web.py --replay data/raw/v1/20261111_p1_05_wave.csv --fs 95
# ускорить и зациклить: --speed 4 --loop
# проверить без браузера (страница + кадр SSE + цикл записи CSV):
python src/demo_web.py --smoke-test --replay data/raw/v1/20261111_p1_05_wave.csv --fs 95
```

Одной командой всё сразу (синтетика, `--loop`, 1D‑CNN и React‑сборка, если они в дереве):

```bash
./scripts/demo.sh                  # порт 8765
./scripts/demo.sh path/to.csv 100  # своя запись и её реальная частота
```

**Полный вид дашборда** — переключатель Сенсор / 1D‑CNN, четыре вероятности и графики shadcn/ui — это два флага: `--torch results/cnn_model.pt --web-dir web/dist`. Веса (165 КБ) и собранный фронтенд (68 КБ) идут в репозитории, так что после `pip install -r requirements.txt` ничего доставлять не нужно; встроенная страница без этих флагов умеет только сенсор ПОКОЙ / ДВИЖЕНИЕ:

```bash
python src/demo_web.py --replay data/raw/v1/20261111_p1_05_wave.csv --fs 95 --loop \
    --torch results/cnn_model.pt --web-dir web/dist
```

`results/rf_model.joblib` (176 МБ) в git не входит — режим Random Forest включается только со своей моделью.

Реальную запись воспроизводят так же: `--replay <файл>.csv --fs <реальная частота>`; при записи без модели дашборд работает как сенсор движения.

**2. Живые платы по UART.** Кабель — в разъём USB‑C «UART» приёмника (CP210x), консоль жёстко на UART0:

```bash
python src/demo_web.py --port /dev/ttyUSB0 --baud 921600 --fs 100
# с моделью (нужен results/cnn_model.pt или results/rf_model.joblib):
python src/demo_web.py --port /dev/ttyUSB0 --baud 921600 --fs 100 --torch results/cnn_model.pt
# запись датасета в CSV без дашборда:
python src/serial_reader.py --port /dev/ttyUSB0 --baud 921600 --label walk \
    --out data/raw/live_walk.csv --duration 60
```

**3. Хост‑тест C99 — сверка с PyTorch.**

```bash
cd firmware/csi_edge
gcc -O3 -std=c99 -o /tmp/test_csi test_host.c csi_cnn.c -lm && /tmp/test_csi
gcc -O3 -std=c99 -DCSI_USE_INT8=1 -o /tmp/test_csi_int8 test_host.c csi_cnn.c -lm && /tmp/test_csi_int8
cd ../..
```

Оба прогона печатают размеры весов/SRAM, `max|Δp|` по пяти реальным окнам и `РЕЗУЛЬТАТ: OK`.

**4. Прошивка автономного инференса.**

```bash
source src/setup_esp_idf.sh          # снимает venv из PATH и подключает ESP-IDF
cd firmware/csi_edge
idf.py set-target esp32s3 && idf.py build
idf.py -p /dev/ttyUSB0 flash monitor  # строка EDGE_PRED раз в секунду
```

**5. Перевыгрузка весов из PyTorch** (нужны `results/cnn_model.pt` и записи классов; по умолчанию берутся из `/run/media/$USER/Ventoy`):

```bash
python src/export_c_model.py            # weights.h     (float32)
python src/export_c_model.py --int8     # weights_int8.h (int8 + per-tensor scale)
```

<details>
<summary>Структура репозитория</summary>

```
.
├── src/
│   ├── serial_reader.py       # UART0 -> CSV
│   ├── preprocess.py          # сглаживание + нарезка на окна
│   ├── features.py            # 8 статистик на поднесущую (RF)
│   ├── train_cnn.py           # CsiNet (1D-CNN)
│   ├── train_cnn_real.py      # обучение на собственных записях, block-split
│   ├── realtime.py            # поток/CSV -> окно -> класс
│   ├── demo_web.py            # веб-дашборд (SSE), replay и живой порт
│   ├── demo_ui.py             # консольный дашборд (matplotlib)
│   ├── export_c_model.py      # cnn_model.pt -> weights.h / weights_int8.h
│   ├── load_public.py         # адаптер открытого датасета
│   ├── make_synthetic.py      # синтетика для проверки без железа
│   └── setup_esp_idf.sh       # ESP-IDF вне venv
├── firmware/
│   ├── csi_send/              # TX: app_main.c, sdkconfig, flash_args
│   ├── csi_recv/              # RX: app_main.c, sdkconfig, flash_args
│   ├── csi_edge/              # автономный C99-инференс: csi_cnn.c/h, weights*.h
│   │   ├── test_host.c        # хост-тест gcc против эталона PyTorch
│   │   └── main/app_main.c    # CSI -> ring buffer -> predict -> EDGE_PRED
│   └── README.md              # параметры стенда и команды прошивки
├── results/                   # JSON-метрики (cnn_real_metrics.json и др.)
├── reports/                   # dashboard_web.png, отчёт недели 5 (HTML/PDF)
├── docs/                      # протокол записи, заметки, схема, описание проекта (.docx)
├── web/                       # исходники Vite-сборки дашборда
├── scripts/                   # генераторы docx-документов
├── .github/workflows/ci.yml
├── requirements.txt
└── README.md
```

`data/`, `.venv/`, веса (`*.pt`, `*.joblib`), `.bin`, `build/` и `node_modules/` в git не попадают — см. `.gitignore`.

</details>

## Ограничения и Roadmap

Честно о том, где метод ломается:

- **`walk ↔ wave` на одном луче.** Обе активности дают похожий всплеск дисперсии; 5 из 18 ошибок `walk` и 7 из 23 ошибок `wave` уходят именно в эту пару. Лечится не сетью, а геометрией: второй луч под углом или две антенны на приёмнике.
- **Один субъект, одна комната, одна расстановка.** Записи сняты на одном человеке; кросс‑субъектная проверка на открытом датасете давала LOPO‑точность 45,4 % — без калибровки под пользователя модель переносится плохо. Это ограничение данных, а не архитектуры.
- **`esp_csi_gain_ctrl` в `csi_edge` пока не перенесён.** Прошивка фиксирует усиление так же, как при записи, но ручной AGC (`gain_ctrl`) остался только в `csi_recv`; без него амплитуды «плывут» при смене дальности, и окно уходит из распределения, на котором учились.

[![Дорожная карта проекта: стенд → автономный хаб → масштаб на два луча](docs/assets/roadmap_github.svg)](docs/assets/roadmap_github.svg)

Чек-лист этапов:

- [x] Собственная запись 4 классов, строгий временной сплит, честные метрики без перемешивания окон (Accuracy 75,7 %, Macro‑F1 0,765).
- [x] Автономный инференс на C99: `max|Δp| ≤ 2,45·10⁻⁴`, 5/5 классов, 40,6 КБ int8, 75 КБ SRAM, 0 warnings.
- [ ] Перенести `esp_csi_gain_ctrl` в `csi_edge`, снять записи с 2–3 испытуемых и вторым лучом, закрыть пару `walk ↔ wave` калибровкой на 30 с.

## Данные, документы, лицензия

- [`docs/project_description.docx`](docs/project_description.docx) — описание проекта; [`docs/hardware_guide.md`](docs/hardware_guide.md) — стенд; [`docs/protocol_zapisi.md`](docs/protocol_zapisi.md) — протокол записи; [`docs/lab_notes_week5.md`](docs/lab_notes_week5.md) — журнал недели 5; [`firmware/README.md`](firmware/README.md) — прошивка и sha256 образов.
- Открытый ESP32 CSI‑датасет (`ilyakolosov/WIFI-CSI-Dataset`, MIT) используется только для методологических экспериментов (утечка при сплите, LOPO) и в репозиторий не включён.
- Код — [MIT](LICENSE). Меркушев М. М., Казаков Е. В., ПГТУ (Йошкар‑Ола), 2026.
