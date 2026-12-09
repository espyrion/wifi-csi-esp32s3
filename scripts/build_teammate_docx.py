#!/usr/bin/env python3
"""Сборка инструкции для тиммейта: handoff/week5/Инструкция_ESP32_CSI_неделя5.docx.

Документ генерируется из фактов, лежащих в репозитории, а не из текста в этом
файле: хэши и размеры образов берутся из firmware/release/SHA256SUMS.txt и самих
файлов handoff/week5/, а перед сборкой скрипт проверяет, что каждая команда и
каждый флаг действительно есть в firmware/README.md и handoff/week5/serial_reader.py.
Если исходники разойдутся с инструкцией — сборка падает, а не врёт тиммейту.

Запуск:  .venv/bin/python scripts/build_teammate_docx.py
Результат: handoff/week5/Инструкция_ESP32_CSI_неделя5.docx + идентичная копия
docs/teammate_week5_guide.docx.
"""
from __future__ import annotations

import hashlib
import re
import shutil
import sys
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
HANDOFF = ROOT / "handoff" / "week5"
DOCX_NAME = "Инструкция_ESP32_CSI_неделя5.docx"
DOCX_PATH = HANDOFF / DOCX_NAME
DOCX_COPY = ROOT / "docs" / "teammate_week5_guide.docx"

FONT_BODY = "Calibri"
FONT_MONO = "Consolas"
BODY_PT = 11
CODE_PT = 9.5
HEAD_FILL = "1F3864"
CODE_FILL = "D9D9D9"
IMPORTANT_FILL = "FFF2CC"
IMPORTANT_BORDER = "C00000"

# Параметры прошивки и порта — ровно те, что в firmware/README.md и build/flash_args.
FLASH_FLAGS = "--flash_mode dio --flash_freq 80m --flash_size 16MB"
FLASH_ADDR = "0x0"
BAUD = "921600"
BAUD_SLOW = "460800"
CHIP = "esp32s3"
BOARD = "ESP32-S3-DevKitC-1"
MODULE = "ESP32-S3-WROOM-1-N16R8"


# ---------------------------------------------------------------- факты из репо
def load_facts() -> dict:
    sums_text = (ROOT / "firmware" / "release" / "SHA256SUMS.txt").read_text(encoding="utf-8")
    sums = {}
    for line in sums_text.splitlines():
        parts = line.split()
        if len(parts) == 2:
            sums[parts[1]] = parts[0]
    for name in ("csi_send_merged.bin", "csi_recv_merged.bin"):
        if name not in sums:
            raise SystemExit(f"нет {name} в firmware/release/SHA256SUMS.txt")
        if not (HANDOFF / name).is_file():
            raise SystemExit(f"нет handoff/week5/{name}")

    files = {}
    for p in sorted(HANDOFF.iterdir()):
        if p.is_file() and p.suffix in (".bin", ".py", ".txt"):
            files[p.name] = p.stat().st_size

    readme = (ROOT / "firmware" / "README.md").read_text(encoding="utf-8")
    reader = (HANDOFF / "serial_reader.py").read_text(encoding="utf-8")

    # Инструкция обязана совпадать с источниками; проверяем это до сборки документа.
    for h in (sums["csi_send_merged.bin"], sums["csi_recv_merged.bin"]):
        assert h in readme, f"хэш {h[:12]}… отсутствует в firmware/README.md"
    for token in (FLASH_FLAGS, "write_flash", BAUD, CHIP, BOARD, MODULE,
                  "SECONDARY_NONE=y", "0x0", "dio", "80m", "16MB"):
        assert token in readme, f"{token!r} отсутствует в firmware/README.md"
    for flag in ("--port", "--baud", "--out", "--label", "--duration", "--file"):
        assert f'"{flag}"' in reader, f"флага {flag} нет в handoff/week5/serial_reader.py"
    for phrase in ("строк принято", "отброшено", "поднесущих", "пакетов/с", "10%"):
        assert phrase in reader, f"строки вывода {phrase!r} нет в serial_reader.py"

    req = (HANDOFF / "requirements_teammate.txt").read_text(encoding="utf-8").strip()
    assert req == "pyserial==3.5", f"неожиданный requirements_teammate.txt: {req!r}"

    return {"sums": sums, "files": files, "req": req, "readme": readme, "reader": reader}


# ------------------------------------------------------------------- оформление
def set_style_font(style, name: str, size_pt: float, bold: bool | None = None,
                   color: str | None = None) -> None:
    style.font.name = name
    style.font.size = Pt(size_pt)
    if bold is not None:
        style.font.bold = bold
    if color:
        style.font.color.rgb = RGBColor.from_string(color)
    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        rfonts.set(qn(attr), name)


def shade_paragraph(p, fill: str) -> None:
    ppr = p._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    ppr.append(shd)


def border_paragraph(p, sides=("top", "left", "bottom", "right"), color="BFBFBF", sz=4) -> None:
    ppr = p._p.get_or_add_pPr()
    pbdr = ppr.find(qn("w:pBdr"))
    if pbdr is None:
        pbdr = OxmlElement("w:pBdr")
        ppr.append(pbdr)
    for side in sides:
        el = OxmlElement(f"w:{side}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), str(sz))
        el.set(qn("w:space"), "4")
        el.set(qn("w:color"), color)
        pbdr.append(el)


def shade_cell(cell, fill: str) -> None:
    tcpr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    tcpr.append(shd)


def set_table_borders(table, color: str = "7F7F7F", sz: int = 6) -> None:
    tbl_pr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), str(sz))
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), color)
        borders.append(el)
    tbl_pr.append(borders)


def mark_header_row(table) -> None:
    tr = table.rows[0]._tr
    tr_pr = tr.get_or_add_trPr()
    el = OxmlElement("w:tblHeader")
    el.set(qn("w:val"), "true")
    tr_pr.append(el)


def setup_document() -> Document:
    doc = Document()
    section = doc.sections[0]
    section.page_height, section.page_width = Cm(29.7), Cm(21.0)
    section.top_margin = section.bottom_margin = Cm(1.8)
    section.left_margin = section.right_margin = Cm(2.0)

    normal = doc.styles["Normal"]
    set_style_font(normal, FONT_BODY, BODY_PT)
    normal.paragraph_format.space_after = Pt(4)
    normal.paragraph_format.line_spacing = 1.08

    h1 = doc.styles["Heading 1"]
    set_style_font(h1, FONT_BODY, 16, bold=True, color="1F3864")
    h1.paragraph_format.space_before = Pt(16)
    h1.paragraph_format.space_after = Pt(6)
    h1.paragraph_format.keep_with_next = True

    h2 = doc.styles["Heading 2"]
    set_style_font(h2, FONT_BODY, 12.5, bold=True, color="2E5395")
    h2.paragraph_format.space_before = Pt(10)
    h2.paragraph_format.space_after = Pt(4)
    h2.paragraph_format.keep_with_next = True

    code = doc.styles.add_style("CodeBlock", 1)  # 1 = paragraph style
    code.base_style = normal
    set_style_font(code, FONT_MONO, CODE_PT)
    code.paragraph_format.space_before = Pt(0)
    code.paragraph_format.space_after = Pt(0)
    code.paragraph_format.left_indent = Cm(0.25)
    code.paragraph_format.line_spacing = 1.0

    footer = section.footer.paragraphs[0]
    footer.text = "handoff/week5 · CSI на ESP32-S3 · неделя 5"
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for run in footer.runs:
        run.font.size = Pt(8.5)
        run.font.color.rgb = RGBColor.from_string("808080")
    return doc


def h1(doc, text: str):
    return doc.add_heading(text, level=1)


def h2(doc, text: str):
    return doc.add_heading(text, level=2)


def para(doc, text: str, bold: bool = False, italic: bool = False):
    p = doc.add_paragraph()
    run = p.add_run(text)
    run.bold = bold
    run.italic = italic
    return p


def bullet(doc, text: str, bold_lead: str | None = None):
    p = doc.add_paragraph(style="List Bullet")
    if bold_lead:
        p.add_run(bold_lead).bold = True
    p.add_run(text)
    p.paragraph_format.space_after = Pt(2)
    return p


def numbered(doc, text: str, bold_lead: str | None = None):
    p = doc.add_paragraph(style="List Number")
    if bold_lead:
        p.add_run(bold_lead).bold = True
    p.add_run(text)
    p.paragraph_format.space_after = Pt(2)
    return p


def code(doc, text: str) -> None:
    lines = text.split("\n")
    for i, line in enumerate(lines):
        p = doc.add_paragraph(style="CodeBlock")
        p.add_run(line if line else " ")
        shade_paragraph(p, CODE_FILL)
        border_paragraph(p, ("left", "right"), color="BFBFBF", sz=4)
        if i == 0:
            border_paragraph(p, ("top",), color="BFBFBF", sz=4)
        if i == len(lines) - 1:
            border_paragraph(p, ("bottom",), color="BFBFBF", sz=4)
            p.paragraph_format.space_after = Pt(8)
        p.paragraph_format.keep_with_next = i < len(lines) - 1


def table(doc, headers: list[str], rows: list[list[str]], widths_cm: list[float] | None = None):
    t = doc.add_table(rows=1, cols=len(headers))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    set_table_borders(t)
    for cell, text in zip(t.rows[0].cells, headers):
        cell.text = ""
        run = cell.paragraphs[0].add_run(text)
        run.bold = True
        run.font.size = Pt(10)
        run.font.color.rgb = RGBColor.from_string("FFFFFF")
        shade_cell(cell, HEAD_FILL)
    for row in rows:
        cells = t.add_row().cells
        for cell, text in zip(cells, row):
            cell.text = ""
            run = cell.paragraphs[0].add_run(str(text))
            run.font.size = Pt(10)
    if widths_cm:
        for r in t.rows:
            for cell, w in zip(r.cells, widths_cm):
                cell.width = Cm(w)
    mark_header_row(t)
    spacer = doc.add_paragraph()
    spacer.paragraph_format.space_after = Pt(2)
    spacer.paragraph_format.space_before = Pt(0)
    return t


def important(doc, title: str, body: list[str]) -> None:
    t = doc.add_table(rows=1, cols=1)
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    cell = t.rows[0].cells[0]
    cell.width = Cm(17.0)
    shade_cell(cell, IMPORTANT_FILL)
    set_table_borders(t, color=IMPORTANT_BORDER, sz=14)

    first = cell.paragraphs[0]
    run = first.add_run("ВАЖНО. " + title)
    run.bold = True
    run.font.size = Pt(11.5)
    run.font.color.rgb = RGBColor.from_string(IMPORTANT_BORDER)
    first.paragraph_format.space_after = Pt(3)

    for line in body:
        p = cell.add_paragraph()
        r = p.add_run(line)
        r.font.size = Pt(10.5)
        p.paragraph_format.space_after = Pt(2)
    spacer = doc.add_paragraph()
    spacer.paragraph_format.space_after = Pt(2)
    spacer.paragraph_format.space_before = Pt(0)


def size_human(n: int) -> str:
    return f"{n:,}".replace(",", " ") + " Б"


# ------------------------------------------------------------------- документ
def build(facts: dict) -> Document:
    sums = facts["sums"]
    files = facts["files"]
    send_sha = sums["csi_send_merged.bin"]
    recv_sha = sums["csi_recv_merged.bin"]

    doc = setup_document()
    doc.core_properties.title = "Инструкция: CSI на ESP32-S3, неделя 5"
    doc.core_properties.subject = "Прошивка двух плат без ESP-IDF, съёмка probe_60s / probe_move"
    doc.core_properties.author = "WiFi-CSI, неделя 5"

    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.LEFT
    run = title.add_run("Инструкция: поток CSI с ESP32-S3")
    run.bold = True
    run.font.size = Pt(22)
    run.font.color.rgb = RGBColor.from_string("1F3864")
    sub = doc.add_paragraph()
    run = sub.add_run("Неделя 5 · пакет handoff/week5 · прошивка, проверка потока и две записи CSV")
    run.font.size = Pt(11.5)
    run.font.color.rgb = RGBColor.from_string("595959")

    para(doc, "Что нужно сделать: прошить две платы ESP32-S3 готовыми образами, убедиться, что с "
              "приёмника идёт поток CSI_DATA, и записать два CSV — 60 секунд в пустой комнате и "
              "30 секунд с движением руки. ESP-IDF, PyTorch и scikit-learn ставить не нужно: "
              "прошивка — через браузер или esptool, съёмка — через pyserial. Времени уходит "
              "около 40 минут, из них 90 секунд — сами записи.")
    para(doc, "Обратно нужно ровно пять пунктов (раздел 7). Графики и JSON считаются на основном ПК, "
              "вам их строить не нужно.")

    # ---------------------------------------------------------------- раздел 1
    h1(doc, "1. Состав пакета и проверка железа")
    para(doc, "Распакуйте пакет в отдельную папку (например, week5) и выполняйте все команды из неё: "
              "имена файлов в командах указаны без путей. Целостность образов проверяется по "
              "SHA256SUMS.txt до прошивки.")

    rows = []
    purposes = {
        "csi_send_merged.bin": "единый образ TX: прошивается с 0x0",
        "csi_recv_merged.bin": "единый образ RX: прошивается с 0x0",
        "SHA256SUMS.txt": "контрольные суммы обоих образов",
        "serial_reader.py": "чтение потока CSI с порта в CSV",
        "requirements_teammate.txt": "единственная зависимость: pyserial==3.5",
    }
    for name in ("csi_send_merged.bin", "csi_recv_merged.bin", "SHA256SUMS.txt",
                 "serial_reader.py", "requirements_teammate.txt"):
        rows.append([name, size_human(files[name]), purposes[name]])
    rows.append([DOCX_NAME, "этот документ", "пошаговая инструкция"])
    table(doc, ["Файл", "Размер", "Назначение"], rows, [6.2, 2.6, 8.2])

    para(doc, "Проверка сумм (Linux):")
    code(doc, "sha256sum -c SHA256SUMS.txt")
    para(doc, "Проверка сумм (Windows, PowerShell):")
    code(doc, "certutil -hashfile csi_send_merged.bin SHA256\n"
              "certutil -hashfile csi_recv_merged.bin SHA256")
    para(doc, "Сверьте с этими значениями (они же лежат в SHA256SUMS.txt):")
    code(doc, f"{send_sha}  csi_send_merged.bin\n{recv_sha}  csi_recv_merged.bin")

    h2(doc, "Что должно быть на столе")
    bullet(doc, "2 × ESP32-S3-DevKitC-1 с модулем ESP32-S3-WROOM-1-N16R8 (16 МБ flash). "
                "Проверьте маркировку на экране модуля: платы с 8 МБ (N8R2/N8R8) и обычный "
                "ESP32 DevKit V1 не подойдут — образ собран под 16 МБ.", "Платы: ")
    bullet(doc, "2 внешние IPEX-антенны, обе прикручены к платам до включения (раздел 2).",
           "Антенны: ")
    bullet(doc, "2 USB-кабеля с передачей данных. Зарядные кабели без линий данных не годятся: "
                "порт не появится.", "Кабели: ")
    bullet(doc, "маркер или стикеры: подписать платы TX и RX сразу после прошивки.",
           "Маркировка: ")
    bullet(doc, "рулетка (записать точную дистанцию между платами) и секундомер — телефон подойдёт.",
           "Измерения: ")
    bullet(doc, "пауэрбанк, зарядка или второй USB-порт ПК — питание TX во время записи.",
           "Питание: ")

    # ---------------------------------------------------------------- раздел 2
    h1(doc, "2. Два критических правила до включения")
    important(doc, "Антенны IPEX — до подачи питания", [
        "Прикрутите обе внешние антенны к разъёмам IPEX на платах ДО того, как вставите USB. "
        "Передатчик без антенны работает на рассогласованную нагрузку: ВЧ-тракт греется, "
        "дальность и стабильность падают, а в худшем случае выходит из строя выходной каскад.",
        "Порядок один: антенна → USB. Если антенна не прикручена, питание не подавайте вообще, "
        "даже на пять секунд «просто проверить порт».",
    ])
    important(doc, "Кабель — в разъём UART, не в нативный USB", [
        "На двухпортовой ESP32-S3-DevKitC-1 консоль в этой прошивке выведена строго на UART0: "
        "TX GPIO43 / RX GPIO44, вторая консоль отключена (SECONDARY_NONE=y). Вывод идёт только "
        "через мост CP210x — это разъём с маркировкой UART у края платы, рядом с кнопками BOOT и RST.",
        "Второй разъём (маркировка USB) подключён к встроенному USB-Serial-JTAG. Если воткнуть "
        "кабель туда, будет пусто: ни лога загрузки, ни строк CSI_DATA, ни порта с ожидаемым "
        "номером. Это самая частая причина «плата не отвечает».",
    ])

    # ---------------------------------------------------------------- раздел 3
    h1(doc, "3. Прошивка двух плат (без установки ESP-IDF)")
    para(doc, "Оба образа — единые, пишутся одним файлом с адреса 0x0. Параметры flash одинаковы "
              "для обеих плат: режим dio, частота 80 МГц, размер 16 МБ. Выберите один способ: "
              "браузер проще, CLI удобнее, если esptool уже стоит.")
    table(doc, ["Плата", "Файл", "Адрес", "Скорость"], [
        ["TX (отправитель)", "csi_send_merged.bin", FLASH_ADDR, BAUD],
        ["RX (приёмник)", "csi_recv_merged.bin", FLASH_ADDR, BAUD],
    ], [4.4, 7.2, 1.8, 3.0])

    h2(doc, "Способ 1. Браузер Chrome или Edge (проще всего)")
    numbered(doc, "Откройте https://espressif.github.io/esptool-js/ в Chrome или Edge. Firefox и "
                  "Safari не подходят: нужен WebSerial.")
    numbered(doc, "Подключите плату кабелем в разъём UART и нажмите Connect. В списке портов "
                  "выберите устройство Silicon Labs CP210x.")
    numbered(doc, "Введите плату в режим загрузки: зажмите BOOT, коротко нажмите RST, отпустите "
                  "RST, затем отпустите BOOT.")
    numbered(doc, "Поставьте скорость 921600 (если связь рвётся — 460800), адрес 0x0, выберите "
                  "файл csi_send_merged.bin и нажмите Program. Дождитесь сообщения об успешной "
                  "записи.")
    numbered(doc, "Нажмите RST, чтобы плата вышла из режима загрузки, и отключите Connect. "
                  "Подпишите плату: TX.")
    numbered(doc, "Повторите шаги 2–5 для второй платы с файлом csi_recv_merged.bin и подпишите "
                  "её RX.")

    h2(doc, "Способ 2. esptool из командной строки")
    para(doc, "Windows (PowerShell или cmd):")
    code(doc, "py -m pip install esptool\n"
              f"py -m esptool --chip {CHIP} -p COM5 -b {BAUD} write_flash "
              f"{FLASH_FLAGS} {FLASH_ADDR} csi_send_merged.bin\n"
              f"py -m esptool --chip {CHIP} -p COM6 -b {BAUD} write_flash "
              f"{FLASH_FLAGS} {FLASH_ADDR} csi_recv_merged.bin")
    para(doc, "Номер COMx смотрите в Диспетчере устройств, раздел «Порты (COM и LPT)», устройство "
              "Silicon Labs CP210x. У вас номера будут свои: подставьте их вместо COM5 и COM6 "
              "по очереди — сначала та плата, что подключена одна.")

    para(doc, "Linux:")
    code(doc, "ls -l /dev/ttyUSB* /dev/ttyACM*\n"
              "sudo usermod -aG uucp $USER\n"
              f"python3 -m esptool --chip {CHIP} -p /dev/ttyUSB0 -b {BAUD} write_flash "
              f"{FLASH_FLAGS} {FLASH_ADDR} csi_send_merged.bin\n"
              f"python3 -m esptool --chip {CHIP} -p /dev/ttyUSB1 -b {BAUD} write_flash "
              f"{FLASH_FLAGS} {FLASH_ADDR} csi_recv_merged.bin")
    para(doc, "В Arch и CachyOS порт принадлежит группе uucp, в Debian и Ubuntu — dialout. После "
              "usermod нужно выйти из сессии и войти снова, иначе права не применятся. Если "
              "esptool не установлен: python3 -m pip install esptool.")

    para(doc, "Если плата не входит в загрузку, esptool сообщает об ошибке соединения — повторите "
              "BOOT + RST и запустите команду снова. Порт должен быть свободен: закройте мониторы "
              "порта и другие терминалы.")

    h2(doc, "Подпишите платы сразу")
    para(doc, "Образы разные: csi_send отправляет пакеты по ESP-NOW, csi_recv печатает CSI_DATA. "
              "Если перепутать платы, поток с приёмника не пойдёт, и вы потратите время на "
              "диагностику. Подпишите TX и RX маркером или стикером до первой записи.")

    # ---------------------------------------------------------------- раздел 4
    h1(doc, "4. Проверка живого потока CSI")
    numbered(doc, "Подайте питание на TX: пауэрбанк, зарядка или второй USB-порт ПК. Плата TX "
                  "должна просто работать, терминал ей не нужен.")
    numbered(doc, "Подключите RX кабелем в разъём UART к ПК и запомните порт: COMx в Windows, "
                  "/dev/ttyUSB0 или /dev/ttyACM0 в Linux.")
    numbered(doc, "Установите зависимость из пакета (в файле одна строка, pyserial==3.5):")
    code(doc, "py -m pip install -r requirements_teammate.txt        # Windows\n"
              "python3 -m pip install -r requirements_teammate.txt   # Linux")
    numbered(doc, "Сделайте пробный прогон на 5 секунд:")
    code(doc, "py serial_reader.py --port COM6 --baud 921600 --out test5.csv --duration 5 --label none\n"
              "python3 serial_reader.py --port /dev/ttyUSB1 --baud 921600 --out test5.csv "
              "--duration 5 --label none")
    para(doc, "CSV пишется в test5.csv, итоговая строка — в консоль. Выглядит она так (числа у вас "
              "будут свои, это пример формата):")
    code(doc, "строк принято: 481, отброшено: 0, поднесущих: 64, ~96.2 пакетов/с")
    para(doc, "Что здесь важно: «строк принято» больше нуля, «поднесущих: 64» и «отброшено» меньше "
              "10 % от принятых. Если отброшено больше, скрипт сам напечатает предупреждение про "
              "формат и скорость порта. Если принято 0 — смотрите раздел 8.")

    # ---------------------------------------------------------------- раздел 5
    h1(doc, "5. Расстановка стенда и запись двух CSV")
    h2(doc, "Геометрия")
    bullet(doc, "дистанция 2–3 м между платами по рулетке; точное значение запишите, оно нужно "
                "для отчёта (например, 2,4 м).", "Расстояние: ")
    bullet(doc, "примерно 1 м от пола: стол, полка или штатив. Обе платы на одной высоте.",
           "Высота: ")
    bullet(doc, "антенны вертикально и направлены друг на друга, между платами прямая видимость, "
                "без людей и предметов на линии.", "Антенны: ")
    bullet(doc, "дверь закрыта, в комнате никого, роутер и микроволновка подальше от линии.",
           "Обстановка: ")
    bullet(doc, "на время записи никто не подходит к платам и не трогает кабели.",
           "Помехи: ")

    h2(doc, "Запись 1 — probe_60s.csv, 60 секунд в пустой комнате")
    code(doc, "py serial_reader.py --port COM6 --baud 921600 --out probe_60s.csv "
              "--duration 60 --label none\n"
              "python3 serial_reader.py --port /dev/ttyUSB1 --baud 921600 --out probe_60s.csv "
              "--duration 60 --label none")
    para(doc, "Комната должна быть пустой все 60 секунд: это фон. Скрипт остановится сам.")

    h2(doc, "Запись 2 — probe_move.csv, 30 секунд с движением")
    para(doc, "Сценарий строго по секундомеру: секундомер запускается одновременно с командой.")
    table(doc, ["Время", "Что делает человек"], [
        ["0–10 с", "никого между платами, комната пустая"],
        ["10–20 с", "активно махать рукой строго на линии между платами, не задевая их"],
        ["20–30 с", "снова пусто, руку убрать"],
    ], [3.0, 14.0])
    code(doc, "py serial_reader.py --port COM6 --baud 921600 --out probe_move.csv "
              "--duration 30 --label none\n"
              "python3 serial_reader.py --port /dev/ttyUSB1 --baud 921600 --out probe_move.csv "
              "--duration 30 --label none")
    para(doc, "Обе записи делаются с одной и той же расстановки, ничего не переставляйте между "
              "ними и не перезагружайте платы.")

    h2(doc, "Сырые строки CSI_DATA — raw_sample.txt")
    para(doc, "Нужны 10–20 строк ровно в том виде, в каком их печатает прошивка: по ним проверяется "
              "формат ESP-IDF v5.3 и поле bandwidth (8-е поле строки): 0 означает 20 МГц, 1 — 40 МГц. "
              "Однострочная команда, ничего сохранять в файл вручную не надо:")
    code(doc, "py -c \"import serial,itertools as i; s=serial.Serial('COM6',921600,timeout=2); "
              "f=open('raw_sample.txt','w',encoding='utf-8'); "
              "[f.write(x) for x in i.islice((l.decode('utf-8','replace') for l in "
              "(s.readline() for _ in range(2000)) if b'CSI_DATA' in l), 15)]; f.close()\"")
    para(doc, "Для Linux замените порт на свой:")
    code(doc, "python3 -c \"import serial,itertools as i; "
              "s=serial.Serial('/dev/ttyUSB1',921600,timeout=2); "
              "f=open('raw_sample.txt','w',encoding='utf-8'); "
              "[f.write(x) for x in i.islice((l.decode('utf-8','replace') for l in "
              "(s.readline() for _ in range(2000)) if b'CSI_DATA' in l), 15)]; f.close()\"")
    para(doc, "Команда берёт первые 15 строк CSI_DATA и выходит; порт освобождается при завершении "
              "процесса. Номер порта подставьте свой.")

    # ---------------------------------------------------------------- раздел 6
    h1(doc, "6. Самопроверка перед отправкой")
    table(doc, ["Что проверяем", "Как", "Норма"], [
        ["три файла созданы и непустые", "dir (Windows) или ls -l (Linux)",
         "probe_60s.csv, probe_move.csv, raw_sample.txt больше 0 байт"],
        ["строк отброшено мало", "строка «отброшено:» в консоли",
         "меньше 10 % от принятых"],
        ["частота стабильна", "число из конца той же строки", "50–100 пакетов/с; запишите своё"],
        ["шапка CSV на месте", "type probe_60s.csv (Windows) или head -1 probe_60s.csv (Linux)",
         "timestamp,label,rssi,sc0,..."],
        ["сырые строки сняты", "открыть raw_sample.txt",
         "около 15 строк, каждая с CSI_DATA и полем bandwidth = 0"],
        ["запись без обрывов", "платы не отключались, кабель не трогали",
         "файл пишется от начала до конца без переподключения порта"],
    ], [4.6, 6.4, 6.0])
    para(doc, "Число пакетов в секунду запишите в отчёт или в сообщение: на основном ПК оно "
              "сверяется с медианой интервалов из CSV.")

    # ---------------------------------------------------------------- раздел 7
    h1(doc, "7. Что прислать обратно")
    numbered(doc, "probe_60s.csv — 60 секунд пустой комнаты.")
    numbered(doc, "probe_move.csv — 30 секунд: пусто, рука, пусто.")
    numbered(doc, "raw_sample.txt — 10–20 сырых строк CSI_DATA из порта RX.")
    numbered(doc, "фото расстановки стенда и точную дистанцию между платами в метрах.")
    numbered(doc, "текст или скрин вывода консоли serial_reader.py после каждой записи: строки "
                  "«строк принято», «отброшено», «поднесущих», «пакетов/с».")
    para(doc, "Графики и JSON строить не нужно: они считаются на основном ПК из ваших CSV. "
              "PyTorch, scikit-learn и ESP-IDF не нужны ни на одном шаге.", bold=True)

    # ---------------------------------------------------------------- раздел 8
    h1(doc, "8. Если пошло не так")
    table(doc, ["Симптом", "Причина", "Что делать"], [
        ["Терминал молчит, строк CSI_DATA нет",
         "кабель в разъёме USB (USB-Serial-JTAG), а не UART",
         "переставить кабель в разъём UART и подключиться заново"],
        ["Порт не виден: нет COMx или /dev/ttyUSB*",
         "зарядный кабель без линий данных или нет драйвера CP210x",
         "взять другой кабель, поставить драйвер Silicon Labs CP210x"],
        ["Linux: Permission denied на /dev/ttyUSB0",
         "пользователь не в группе порта",
         "sudo usermod -aG uucp $USER (Debian: dialout), затем перезайти в систему"],
        ["esptool: ошибка соединения, плата не входит в загрузку",
         "не нажата последовательность BOOT + RST или порт занят",
         "зажать BOOT, нажать RST, отпустить RST и BOOT; закрыть мониторы порта"],
        ["строк принято: 0",
         "TX не питается, не та прошивка, другой порт",
         "проверить питание TX и разъём UART на RX, сверить номер порта"],
        ["отброшено больше 10 %",
         "неверная скорость порта или битые строки",
         "проверить --baud 921600, кабель и отсутствие удлинителей"],
        ["частота 50–80 пакетов/с вместо ~100",
         "нормальная потеря пакетов ESP-NOW на стенде, не ошибка",
         "запись не прерывать, частоту записать как есть"],
        ["в probe_move нет реакции на движение",
         "не та дистанция или ориентация антенн",
         "2–3 м, антенны вертикально друг на друга, махать строго на линии"],
        ["плата перезагружается в процессе записи",
         "слабое питание от USB-порта",
         "питать TX от пауэрбанка или другого порта, кабель покороче"],
    ], [5.4, 6.0, 5.6])

    para(doc, "Если ничего не помогло — пришлите, что есть: вывод команды, фото платы со стороны "
              "разъёмов и модель модуля. По этим трём вещам причина находится почти всегда.")
    return doc


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    facts = load_facts()
    doc = build(facts)
    HANDOFF.mkdir(parents=True, exist_ok=True)
    DOCX_PATH.parent.mkdir(parents=True, exist_ok=True)
    DOCX_COPY.parent.mkdir(parents=True, exist_ok=True)
    doc.save(DOCX_PATH)
    shutil.copyfile(DOCX_PATH, DOCX_COPY)

    if sha256(DOCX_PATH) != sha256(DOCX_COPY):
        raise SystemExit("копия в docs/ не совпала с файлом в handoff/week5/")

    check = Document(DOCX_PATH)
    text = "\n".join([p.text for p in check.paragraphs]
                     + [c.text for t in check.tables for r in t.rows for c in r.cells])
    for word in ("TODO", "TBD", "[вставить]"):
        if word in text:
            raise SystemExit(f"в документе остался плейсхолдер {word!r}")

    print(f"готово: {DOCX_PATH.relative_to(ROOT)} ({DOCX_PATH.stat().st_size} Б), "
          f"копия {DOCX_COPY.relative_to(ROOT)}")
    print(f"параграфов: {len(check.paragraphs)}, таблиц: {len(check.tables)}, "
          f"символов текста: {len(text)}")
    print(f"sha256: {sha256(DOCX_PATH)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
