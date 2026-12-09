#!/usr/bin/env python3
"""Сборка полной методички по проекту: docs/Методичка_WiFi_CSI_ESP32S3.docx.

Документ генерируется скриптом, а не пишется руками: так его можно пересобрать
после любой правки и он не разъедется с репозиторием. Все числа, имена файлов,
классы и параметры прошивки взяты из реальных файлов проекта и заметок недель
2–5; перед сохранением скрипт сам проверяет, что в тексте есть ключевые факты и
нет запрещённых слов.

Запуск:
    .venv/bin/python scripts/build_project_handbook_docx.py
    .venv/bin/python scripts/build_project_handbook_docx.py --copy-ventoy

Результат:
    docs/Методичка_WiFi_CSI_ESP32S3.docx
    <Ventoy>/проект/Методичка_WiFi_CSI_ESP32S3.docx  (при --copy-ventoy)
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
DOCX_NAME = "Методичка_WiFi_CSI_ESP32S3.docx"
DOCX_PATH = ROOT / "docs" / DOCX_NAME

FONT_BODY = "Calibri"
FONT_MONO = "Consolas"
BODY_PT = 11
CODE_PT = 9.5

HEAD_FILL = "1F3864"
HEAD2_FILL = "2E5395"
CODE_FILL = "EFEFEF"
IMPORTANT_FILL = "FFF2CC"
IMPORTANT_BORDER = "C00000"
HANDS_FILL = "E2EFDA"
HANDS_BORDER = "2E7D32"
TEXT_COLOR = "262626"

# Факты, которые обязаны быть в готовом документе (проверяются ниже).
REQUIRED_TOKENS = [
    "84,7", "45,4", "0,125", "34,96", "279", "30 884", "GroupKFold",
    "N16R8", "UART0", "921600", "serial_reader.py", "realtime.py", "CsiNet",
]
FORBIDDEN_TOKENS = ["Orange Pi", "TODO", "TBD", "[вставить]"]


# ------------------------------------------------------------------ оформление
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


def border_paragraph(p, sides=("top", "left", "bottom", "right"),
                     color="BFBFBF", sz=4) -> None:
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


def set_table_borders(table, color: str = "808080", sz: int = 6) -> None:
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


def add_page_field(paragraph) -> None:
    run = paragraph.add_run()
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = "PAGE"
    fld_sep = OxmlElement("w:fldChar")
    fld_sep.set(qn("w:fldCharType"), "separate")
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run._r.append(fld_begin)
    run._r.append(instr)
    run._r.append(fld_sep)
    run._r.append(fld_end)
    run.font.size = Pt(8.5)
    run.font.color.rgb = RGBColor.from_string("808080")


def setup_document() -> Document:
    doc = Document()
    section = doc.sections[0]
    section.page_height, section.page_width = Cm(29.7), Cm(21.0)
    section.top_margin = section.bottom_margin = Cm(1.8)
    section.left_margin = section.right_margin = Cm(2.0)

    normal = doc.styles["Normal"]
    set_style_font(normal, FONT_BODY, BODY_PT, color=TEXT_COLOR)
    normal.paragraph_format.space_after = Pt(5)
    normal.paragraph_format.line_spacing = 1.12

    h1 = doc.styles["Heading 1"]
    set_style_font(h1, FONT_BODY, 17, bold=True, color=HEAD_FILL)
    h1.paragraph_format.space_before = Pt(20)
    h1.paragraph_format.space_after = Pt(8)
    h1.paragraph_format.keep_with_next = True

    h2 = doc.styles["Heading 2"]
    set_style_font(h2, FONT_BODY, 13, bold=True, color=HEAD2_FILL)
    h2.paragraph_format.space_before = Pt(13)
    h2.paragraph_format.space_after = Pt(4)
    h2.paragraph_format.keep_with_next = True

    h3 = doc.styles["Heading 3"]
    set_style_font(h3, FONT_BODY, 11.5, bold=True, color="404040")
    h3.paragraph_format.space_before = Pt(9)
    h3.paragraph_format.space_after = Pt(3)
    h3.paragraph_format.keep_with_next = True

    code = doc.styles.add_style("CodeBlock", 1)
    code.base_style = normal
    set_style_font(code, FONT_MONO, CODE_PT, color="1A1A1A")
    code.paragraph_format.space_before = Pt(0)
    code.paragraph_format.space_after = Pt(0)
    code.paragraph_format.left_indent = Cm(0.3)
    code.paragraph_format.line_spacing = 1.0

    footer = section.footer.paragraphs[0]
    footer.text = "Методичка WiFi-CSI на ESP32-S3 · ПГТУ, 2026 · стр. "
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for run in footer.runs:
        run.font.size = Pt(8.5)
        run.font.color.rgb = RGBColor.from_string("808080")
    add_page_field(footer)
    return doc


# ------------------------------------------------------------- блоки документа
def h1(doc, text: str):
    return doc.add_heading(text, level=1)


def h2(doc, text: str):
    return doc.add_heading(text, level=2)


def h3(doc, text: str):
    return doc.add_heading(text, level=3)


def para(doc, text: str, bold: bool = False, italic: bool = False):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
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
            p.paragraph_format.space_after = Pt(9)
        p.paragraph_format.keep_with_next = i < len(lines) - 1


def table(doc, headers: list[str], rows: list[list[str]],
          widths_cm: list[float] | None = None, font_pt: float = 9.5):
    t = doc.add_table(rows=1, cols=len(headers))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    set_table_borders(t)
    for cell, text in zip(t.rows[0].cells, headers):
        cell.text = ""
        p = cell.paragraphs[0]
        run = p.add_run(text)
        run.bold = True
        run.font.size = Pt(font_pt + 0.5)
        run.font.color.rgb = RGBColor.from_string("FFFFFF")
        shade_cell(cell, HEAD_FILL)
        p.paragraph_format.space_after = Pt(1)
    for row in rows:
        cells = t.add_row().cells
        for cell, text in zip(cells, row):
            cell.text = ""
            p = cell.paragraphs[0]
            run = p.add_run(str(text))
            run.font.size = Pt(font_pt)
            p.paragraph_format.space_after = Pt(1)
            p.paragraph_format.line_spacing = 1.0
    if widths_cm:
        for r in t.rows:
            for cell, w in zip(r.cells, widths_cm):
                cell.width = Cm(w)
    mark_header_row(t)
    spacer = doc.add_paragraph()
    spacer.paragraph_format.space_after = Pt(3)
    spacer.paragraph_format.space_before = Pt(0)
    return t


def callout(doc, title: str, body: list[str], fill: str, border: str,
            prefix: str) -> None:
    t = doc.add_table(rows=1, cols=1)
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    cell = t.rows[0].cells[0]
    cell.width = Cm(17.0)
    shade_cell(cell, fill)
    set_table_borders(t, color=border, sz=12)

    first = cell.paragraphs[0]
    run = first.add_run(prefix + " " + title)
    run.bold = True
    run.font.size = Pt(11)
    run.font.color.rgb = RGBColor.from_string(border)
    first.paragraph_format.space_after = Pt(3)
    first.paragraph_format.line_spacing = 1.05

    for line in body:
        p = cell.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        r = p.add_run(line)
        r.font.size = Pt(10)
        p.paragraph_format.space_after = Pt(2)
        p.paragraph_format.line_spacing = 1.05
    spacer = doc.add_paragraph()
    spacer.paragraph_format.space_after = Pt(2)
    spacer.paragraph_format.space_before = Pt(0)


def important(doc, title: str, body: list[str]) -> None:
    callout(doc, title, body, IMPORTANT_FILL, IMPORTANT_BORDER, "ВАЖНО.")


def hands(doc, title: str, body: list[str]) -> None:
    callout(doc, title, body, HANDS_FILL, HANDS_BORDER, "НА ПАЛЬЦАХ.")


def page_break(doc) -> None:
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


# ------------------------------------------------------------------ документ
def build() -> Document:
    doc = setup_document()
    doc.core_properties.title = "Методичка: распознавание активности по Wi-Fi CSI на ESP32-S3"
    doc.core_properties.subject = "Полное учебное пособие по проекту: физика CSI, железо, код, ML, эксперименты"
    doc.core_properties.author = "Меркушев М. М., Казаков Е. В."
    doc.core_properties.keywords = "Wi-Fi CSI, ESP32-S3, ESP-NOW, Random Forest, 1D-CNN, GroupKFold"

    # ---------------------------------------------------------------- титул
    title = doc.add_paragraph()
    run = title.add_run("Распознавание активности человека\nпо Wi-Fi CSI на ESP32-S3")
    run.bold = True
    run.font.size = Pt(26)
    run.font.color.rgb = RGBColor.from_string(HEAD_FILL)
    title.paragraph_format.space_after = Pt(4)

    sub = doc.add_paragraph()
    run = sub.add_run("Полная методичка проекта: от физики радиоканала до работающего кода,\n"
                      "экспериментов и ответов на вопросы жюри")
    run.font.size = Pt(13)
    run.font.color.rgb = RGBColor.from_string("595959")
    sub.paragraph_format.space_after = Pt(24)

    meta = doc.add_paragraph()
    run = meta.add_run("Меркушев М. М., Казаков Е. В.\n"
                       "Поволжский государственный технологический университет, 2026\n"
                       "Репозиторий проекта: ~/wifi-csi · стенд: 2 × ESP32-S3-DevKitC-1 (N16R8)")
    run.font.size = Pt(10.5)
    run.font.color.rgb = RGBColor.from_string("404040")

    hands(doc, "Зачем эта методичка", [
        "Это не отчёт и не набор слайдов. Это пособие, по которому человек, впервые "
        "увидевший проект, за один вечер разберётся, почему Wi-Fi видит движение, как "
        "устроен стенд из двух плат по 400 рублей, как байты из UART превращаются в "
        "признаки, а признаки — в предсказание класса, и какие грабли мы уже собрали.",
        "Каждый раздел отвечает на вопрос «почему так, а не иначе». Если вы готовитесь "
        "к защите — раздел 8 написан специально под неё, с короткими ответами на неудобные "
        "вопросы. Если вы продолжаете проект — разделы 3, 4 и 6 экономят вам недели.",
    ])

    para(doc, "Как читать. Разделы 1–2 — физика и железо, их полезно прочитать целиком "
              "один раз. Раздел 3 — карта кода, к нему возвращаются как к справочнику. "
              "Раздел 4 — данные и модели. Раздел 5 — главные эксперименты и все цифры "
              "проекта: это то, что нужно помнить наизусть к защите. Раздел 6 — журнал "
              "найденных багов, раздел 7 — честный статус, раздел 8 — шпаргалка.")

    h3(doc, "Навигация по разделам")
    table(doc, ["Раздел", "О чём", "Когда нужен"], [
        ["1. Суть и физика", "задача, RSSI против CSI, OFDM, multipath, фаза, глоссарий",
         "первое чтение, объяснение жюри «с нуля»"],
        ["2. Железо и прошивки", "стенд, параметры прошивки, UART0, HT20, CSI_DATA",
         "сборка стенда, вопросы про железо"],
        ["3. Карта кода", "все скрипты src/, путь данных от байта до предсказания",
         "работа с кодом, демонстрация конвейера"],
        ["4. Данные и модели", "датасет, GroupKFold, Random Forest, CsiNet",
         "вопросы «как учили», «почему такие модели»"],
        ["5. Эксперименты", "утечка данных, провал CNN, LOPO, бенчмарк RF против CNN",
         "главные цифры проекта, защита"],
        ["6. Журнал багов", "пять реальных багов: симптом, причина, фикс, проверка",
         "вопрос «что было самым сложным»"],
        ["7. Статус", "что готово, что ждёт плат, честные ограничения",
         "вопрос «что не работает»"],
        ["8. Шпаргалка", "вопросы жюри с ответами, сценарий демо и План Б",
         "за час до выступления"],
    ], [4.0, 7.6, 5.4])

    page_break(doc)

    # ================================================================ РАЗДЕЛ 1
    h1(doc, "1. Суть проекта и физика Wi-Fi CSI")

    hands(doc, "Вся идея в одном абзаце", [
        "Wi-Fi-передатчик и приёмник постоянно обмениваются пакетами. Пакет летит по "
        "комнате не одним лучом: часть энергии идёт напрямую, часть — через стены, пол, "
        "мебель и человека. В приёмнике эти копии складываются, и на каждой частоте "
        "(поднесущей) получается свой коэффициент передачи — CSI, Channel State "
        "Information. Человек между платами меняет картину отражений, и она меняется "
        "по-разному в зависимости от того, идёт он, стоит или машет рукой. Значит, по "
        "одному только Wi-Fi можно узнать, что происходит в комнате, не ставя ни одной "
        "камеры.",
    ])

    h2(doc, "1.1. Проблема, которую мы решаем")
    para(doc, "Задача — определять активность человека в помещении без камеры и без "
              "устройств на самом человеке. Камеры дают точную картинку, но это "
              "видеонаблюдение: в спальне, в палате, в квартире пожилого человека их "
              "ставят неохотно и часто запрещают. Носимые датчики (браслет, маячок, "
              "метка) работают точно, но требуют, чтобы человек их носил, заряжал и не "
              "снимал — а пожилые люди снимают, забывают и теряют.")
    para(doc, "Wi-Fi уже есть в помещении. Он не смотрит, не записывает и не требует "
              "ничего надевать. Радиоканал при этом честно реагирует на движение: это "
              "физика распространения волн, а не машинное зрение. Отсюда область "
              "применения: уход за пожилыми (упал, не встаёт, не двигается сутки), "
              "больничные палаты (контроль подвижности без камер), умный дом (свет и "
              "климат по фактическому присутствию, а не по датчику движения в коридоре).")

    h2(doc, "1.2. RSSI против CSI: один столбик против целой картинки")
    para(doc, "RSSI — Received Signal Strength Indicator — это одно число: насколько "
              "громко пришёл пакет. Один столбик на весь канал. По нему видно, что "
              "уровень сигнала изменился, но не видно, на каких частотах и как именно. "
              "Два совершенно разных движения могут дать одинаковое RSSI, и наоборот.")
    para(doc, "CSI — это уже не столбик, а развёрнутая картина канала. Wi-Fi по "
              "стандарту 802.11n (и новее) передаёт данные одновременно на множестве "
              "частот внутри канала — это называется OFDM, Orthogonal Frequency "
              "Division Multiplexing. В канале шириной 20 МГц таких частот 64 (у нас в "
              "прошивке ровно 64 поднесущие, из них часть служебные, но приёмник отдаёт "
              "все). Для каждой поднесущей известен коэффициент передачи: комплексное "
              "число, то есть пара (re, im) — действительная и мнимая части.")
    para(doc, "Комплексное число неудобно показывать на графике и скармливать модели, "
              "поэтому из пары берут амплитуду: A = hypot(re, im), то есть "
              "sqrt(re² + im²). Это ровно модуль вектора на комплексной плоскости — "
              "длина стрелки, без учёта её поворота. Получается 64 числа на каждый "
              "пакет: насколько сильно сигнал прошёл на каждой из 64 частот.")

    hands(doc, "Почему перепутанный порядок в паре не ломает амплитуду", [
        "В строке CSI_DATA комплексные числа идут подряд: re, im, re, im… Иногда "
        "разные прошивки и разные датасеты кладут их в обратном порядке или сдвигают "
        "на одну позицию. Амплитуда от этого не страдает: hypot(a, b) = hypot(b, a) — "
        "квадрат и сумма симметричны. Порядок внутри пары важен только для фазы, а фазу "
        "мы не используем (см. 1.5). Поэтому парсер может ошибиться в чётности "
        "индексов и всё равно выдать физически верные 64 амплитуды.",
    ])

    h2(doc, "1.3. Многолучевое распространение: почему отражения — это плюс")
    para(doc, "В комнате сигнал приходит в приёмник несколькими путями: напрямую, "
              "отразившись от стены, от пола, от шкафа, от человека. Это многолучевое "
              "распространение, multipath. Копии приходят с разной задержкой и разной "
              "фазой и складываются: где-то в фазе — усиление, где-то в противофазе — "
              "провал. Именно поэтому картина по 64 поднесущим получается «рябой»: на "
              "соседних частотах амплитуда может отличаться в разы.")
    para(doc, "Инженеру это обычно мешает: такой канал трудно декодировать. Нам — "
              "помогает. Каждое движение в комнате меняет геометрию отражений, а значит "
              "меняет интерференционную картину. Причём по-разному на разных "
              "поднесущих: идущий человек перекрывает одни лучи и открывает другие, "
              "стоящий — стабильно гасит конкретную группу частот, машущая рука даёт "
              "быстрые колебания. Эти различия и есть информационный сигнал, который "
              "видит модель.")
    important(doc, "Multipath — не шум, а источник информации", [
        "Если убрать все отражения (идеальная безэховая камера), различать активности "
        "станет почти невозможно: останется один прямой луч и медленное изменение его "
        "уровня. Вся «магия» Wi-Fi-сенсинга живёт в отражениях. Поэтому в протоколе "
        "записи отдельно оговорено: одна и та же комната, одна и та же расстановка, "
        "дверь закрыта. Мы сознательно держим геометрию отражений постоянной, чтобы "
        "модель учила движения человека, а не перестановку мебели.",
    ])

    h2(doc, "1.4. Почему мы отказались от фазы")
    para(doc, "У комплексного коэффициента есть не только амплитуда, но и фаза — угол "
              "той самой стрелки. Фаза гораздо чувствительнее к движению: сдвиг человека "
              "на сантиметр меняет её заметно. Звучит как подарок, но есть проблема.")
    para(doc, "Передатчик и приёмник — разные платы с разными тактовыми генераторами. "
              "Их частоты никогда не совпадают идеально, и между ними есть частотный "
              "сдвиг (CFO) и сдвиг по времени (SFO). Плюс у каждого пакета своя "
              "начальная фаза, потому что канал оценивается заново. В результате фаза "
              "«плывёт» от сессии к сессии и даже от пакета к пакету: абсолютное её "
              "значение ничего не значит, а медленный дрейф легко перепутать с медленным "
              "движением.")
    para(doc, "Чтобы работать с фазой, нужна калибровка: синхронизация часов, опорный "
              "тон, компенсация CFO/SFO, часто — отдельная аппаратная доработка. Это "
              "отдельный большой проект. Мы выбрали амплитуду: она грубее, но устойчива "
              "и переносится между сессиями без калибровки. Для пяти бытовых классов "
              "этого хватило — ниже видно, что амплитудных признаков достаточно для "
              "84,7 % точности на честном делении.")

    h2(doc, "1.5. Что именно предсказывает система")
    para(doc, "Пять классов, они же пять состояний комнаты: empty (никого), walk "
              "(человек идёт между платами), stand (стоит в центре зоны), sit (сидит на "
              "стуле), wave (машет рукой перед собой). Классы выбраны так, чтобы они "
              "различались физически, а не «на бумаге»: у них разная амплитуда "
              "колебаний, разная скорость изменения и разная занятая площадь в зоне "
              "между антеннами.")
    para(doc, "На выходе модели — метка класса и уверенность. В реальном времени "
              "предсказание обновляется раз в секунду по окну длиной 1 с, поэтому "
              "«мгновенных» переключений нет: система видит именно состояние, а не "
              "отдельный пакет.")

    h2(doc, "1.6. Мини-глоссарий")
    para(doc, "Термины, которые встретятся дальше и которые жюри любит спрашивать. "
              "Столбец «где у нас» важен: на защите нужно не определение из учебника, а "
              "место в нашем коде или стенде.")
    table(doc, ["Термин", "Простыми словами", "Где в нашем проекте"], [
        ["CSI", "Channel State Information — как канал передал сигнал на каждой частоте",
         "64 амплитуды на пакет в каждом CSV"],
        ["RSSI", "общий уровень принятого сигнала, одно число",
         "колонка rssi, только для диагностики"],
        ["OFDM", "передача одновременно на многих частотах внутри канала",
         "20 МГц канал = 64 поднесущие"],
        ["Поднесущая (subcarrier)", "одна из этих частот",
         "колонки sc0…sc63"],
        ["re / im", "действительная и мнимая части коэффициента передачи",
         "128 целых чисел в строке CSI_DATA"],
        ["Амплитуда", "длина вектора: hypot(re, im) = √(re²+im²)",
         "именно её считает serial_reader.py"],
        ["Фаза", "угол вектора; у нас отброшена из-за дрейфа генераторов",
         "не используется вообще"],
        ["Multipath", "приход сигнала несколькими путями: напрямую и отражениями",
         "источник информативности канала"],
        ["ESP-NOW", "быстрый протокол Espressif поверх Wi-Fi без роутера",
         "csi_send шлёт пакеты csi_recv"],
        ["HT20", "канал 20 МГц (HT40 — 40 МГц)", "зафиксирован, проверяется по полю cwb"],
        ["UART0", "первый аппаратный последовательный порт",
         "TX GPIO43 / RX GPIO44, 921600 8N1"],
        ["Baud (бод)", "скорость порта, бит в секунду", "921600 на обеих платах"],
        ["Data leakage", "утечка: проверка содержит почти копии обучающих данных",
         "лечится GroupKFold по rec_id"],
        ["GroupKFold", "кросс-валидация, где группа целиком в одном фолде",
         "группа = запись (trial)"],
        ["rec_id", "идентификатор записи: человек + класс + номер испытания",
         "ключ группировки и имён файлов"],
        ["LOPO", "leave-one-person-out: проверка на человеке, которого модель не видела",
         "даёт 45,4 % — честная граница переноса"],
        ["macro-F1", "F1, усреднённый по классам с равным весом",
         "вторая метрика рядом с accuracy"],
        ["Conv1d", "свёртка по времени: ищет одинаковые узоры в сигнале",
         "основа CsiNet, вход (64, 25)"],
        ["deque", "двусторонняя очередь с ограничением длины",
         "буфер последних пакетов в realtime.py"],
        ["int8-квантизация", "хранение весов в 8 битах вместо 32",
         "путь к запуску модели на самой ESP32-S3"],
        ["Window (окно)", "кусок сигнала фиксированной длины, по нему одно предсказание",
         "1,0 с при 25 п/с = 25 отсчётов"],
    ], [3.4, 8.0, 5.6], font_pt=9.0)

    page_break(doc)

    # ================================================================ РАЗДЕЛ 2
    h1(doc, "2. Железо и прошивки ESP32-S3")

    h2(doc, "2.1. Состав стенда")
    para(doc, "Стенд предельно дешёвый и полностью воспроизводимый: две платы "
              "ESP32-S3-DevKitC-1 с модулем ESP32-S3-WROOM-1-N16R8 (16 МБ flash, "
              "8 МБ PSRAM), две внешние антенны в разъёмах IPEX, два USB-кабеля с "
              "передачей данных. Одна плата работает передатчиком (TX, прошивка "
              "csi_send), вторая — приёмником (RX, прошивка csi_recv) и печатает CSI в "
              "UART. TX шлёт пакеты по ESP-NOW, RX принимает их и для каждого пакета "
              "отдаёт вектор CSI.")
    para(doc, "Геометрия по умолчанию: расстояние 2–3 м между платами, высота около 1 м "
              "от пола, антенны вертикально и друг на друга, прямая видимость. Эти же "
              "значения стоят по умолчанию в record.py (--distance 2.5, --height 1.0), "
              "то есть в метаданные сессии они попадают автоматически и потом сверяются "
              "валидатором. Для теста движения на короткой дистанции (probe_move) "
              "допустимо 0,5–1 м — эффект сильнее, но для датасета держим 2–3 м.")

    h2(doc, "2.2. Два правила, которые нельзя нарушать")
    important(doc, "Антенна — до питания", [
        "Внешняя антенна вкручивается в разъём IPEX на модуле ДО подачи питания. "
        "Передатчик без антенны работает на рассогласованную нагрузку: выходной каскад "
        "греется, часть мощности отражается обратно в усилитель, и в худшем случае "
        "радиотракт выходит из строя. Порядок один: антенна, потом USB. Даже «на пять "
        "секунд проверить порт» — нет.",
    ])
    important(doc, "Кабель — в разъём UART, а не USB", [
        "У ESP32-S3-DevKitC-1 два USB-C. Тот, что с маркировкой UART и мостом CP210x "
        "(рядом с кнопками BOOT и RST), подключён к UART0 — именно туда в этой прошивке "
        "выведены и лог, и строки CSI_DATA. Второй, с маркировкой USB, идёт на "
        "встроенный USB-Serial-JTAG: вставите туда — будет пусто, ни одной строки.",
        "Проверка, что вы попали в нужный разъём: в dmesg/lsusb появляется CP210x "
        "(Silicon Labs) и устройство /dev/ttyUSB*; для второго разъёма был бы "
        "/dev/ttyACM* и USB-JTAG. Это самая частая причина «плата не отвечает».",
    ])

    h2(doc, "2.3. Параметры прошивки: что зафиксировано и где")
    para(doc, "Параметры не «примерно такие», а жёстко зафиксированы в конфигурации и "
              "проверены сверкой с исходниками (см. docs/lab_notes_week5.md). Любое "
              "расхождение между TX и RX ломает приём: пакет просто не декодируется.")
    table(doc, ["Параметр", "Значение", "Где задан / чем проверен"], [
        ["Плата", "ESP32-S3-DevKitC-1", "маркировка модуля на экране"],
        ["Модуль", "ESP32-S3-WROOM-1-N16R8", "16 МБ flash, 8 МБ PSRAM"],
        ["ESP-IDF", "v5.3", "idf.py --version → v5.3"],
        ["esp-csi", "коммит 8633d67152db", "examples/get-started/csi_send, csi_recv"],
        ["Канал Wi-Fi", "6 (2,4 ГГц, только 2G)", "одинаковый на TX и RX"],
        ["Ширина канала", "HT20, 20 МГц", "проверка по полю cwb = 0 в CSI_DATA"],
        ["Интервал отправки", "10 мс (≈100 пакетов/с)", "CONFIG_SEND_INTERVAL_MS 10"],
        ["Порт консоли", "UART0, TX GPIO43 / RX GPIO44", "sdkconfig"],
        ["Скорость порта", "921600 8N1", "serial_reader.py --baud 921600"],
        ["Вторая консоль", "выключена (SECONDARY_NONE=y)", "иначе поток рвётся"],
        ["Уровень логов", "WARN", "DEBUG забивает 921600 и рвёт строки"],
        ["Flash", "16 МБ, режим dio, 80 МГц", "esptool write_flash"],
        ["Адрес записи", "0x0 (единый образ)", "bootloader 0x0, table 0xa000, app 0x20000"],
        ["Такт FreeRTOS", "1000 Гц", "sdkconfig"],
        ["esptool", "v4.13.0", "использовался для прошивки образами"],
    ], [4.4, 5.4, 7.2], font_pt=9.5)
    para(doc, "Размеры и контрольные суммы готовых образов (совпадают на двух машинах, "
              "сверялись через sha256sum -c и побайтовым cmp):")
    code(doc,
         "csi_send_merged.bin   872576 Б   cc062ff5bfc58ea188d3656f3a5a17c9ee718b8e4fff8e08c76fd1fc66f9d107\n"
         "csi_recv_merged.bin   876112 Б   d6c7ea59147f7ade7219c68e681e69499e1fad1ccfa931a887e95d7283299e51")

    h2(doc, "2.4. Ловушка HT40: почему в конфиге стоит 40, а канал на самом деле 20")
    para(doc, "В sdkconfig по умолчанию стоит CONFIG_WIFI_2G_BANDWIDTHS=HT40 — то есть "
              "«разрешить 40 МГц». Если оставить как есть, легко получить разную ширину "
              "канала на TX и RX и потерять весь поток, а в отчёте — неверно указать "
              "полосу. В нашем app_main.c ширина принудительно выставляется в HT20 "
              "(вызов конфигурации с 20 МГц и WIFI_SECOND_CHAN_NONE), поэтому "
              "фактическая полоса — 20 МГц, а 64 поднесущие — это именно 20-мегагерцовый "
              "набор.")
    para(doc, "Проверяется это не на глаз, а по самому потоку: в строке CSI_DATA восьмое "
              "поле — cwb (channel width bandwidth). cwb = 0 означает HT20, cwb = 1 — "
              "HT40. Мы смотрели живые строки и убедились, что там 0. Это и есть "
              "доказательство для отчёта: не «в конфиге написано», а «в данных видно».")

    h2(doc, "2.5. Формат строки CSI_DATA")
    para(doc, "RX печатает по строке на пакет. Формат зависит от версии ESP-IDF, поэтому "
              "парсер написан терпимым: он ищет маркер CSI_DATA в любом месте строки, а "
              "не в начале. Реальная строка выглядит примерно так (числа — пример "
              "формата, у вас будут свои):")
    code(doc,
         "CSI_DATA,<MAC>,<rssi>,<rate>,<sig_mode>,<mcs>,<cwb>,<smoothing>,<not_sounding>,\n"
         "  <aggregation>,<stbc>,<fec_coding>,<sgi>,<noise_floor>,<ampdu_cnt>,<channel>,\n"
         "  <secondary_channel>,<local_timestamp>,<ant>,<sig_len>,<rx_state>,\n"
         "  [re0,im0,re1,im1,...,re63,im63]")
    para(doc, "Ключевое для нас: маркер CSI_DATA, поле rssi, поле cwb и массив в "
              "квадратных скобках — 128 целых чисел, то есть 64 пары (re, im). Из них "
              "получаются 64 амплитуды, и строка CSV становится 67 колонок: "
              "timestamp, label, rssi и sc0…sc63.")
    important(doc, "Формат строки различается между версиями ESP-IDF", [
        "Поэтому в serial_reader.py нельзя жёстко рассчитывать на позицию поля. rssi "
        "ищется как первое целое в диапазоне −120…0 (реальный RSSI всегда отрицательный), "
        "массив — по квадратным скобкам, маркер — по вхождению подстроки. Именно эта "
        "терпимость спасла нас от двух багов из раздела 6.",
    ])

    h2(doc, "2.6. Сборка прошивки и почему нужен setup_esp_idf.sh")
    para(doc, "Сборка выполняется ESP-IDF v5.3 из дерева esp-csi: два примера "
              "get-started/csi_send и get-started/csi_recv, исходники приложения не "
              "менялись — правились только конфигурации (канал, ширина, интервал, "
              "консоль, размер flash). Дальше из двух bin-файлов собирается единый образ "
              "с адреса 0x0, чтобы прошивать одной командой и не путать адреса.")
    para(doc, "Отдельная история — почему сборка запускается через "
              "src/setup_esp_idf.sh, а не напрямую. При активном Python-окружении "
              "проекта (~/wifi-csi/.venv) в PATH первым стоит python3 из venv, и "
              "install.sh/export.sh ESP-IDF отказываются работать: «This script was "
              "called from a virtual environment». Скрипт снимает VIRTUAL_ENV, "
              "PYTHONHOME, PYTHONPATH и вычищает из PATH всё, что похоже на venv, conda "
              "или окружения Hermes, после чего подключает ESP-IDF:")
    code(doc,
         "source src/setup_esp_idf.sh\n"
         "idf.py --version          # ESP-IDF v5.3\n"
         "idf.py -C ~/esp/esp-csi/examples/get-started/csi_send build\n"
         "idf.py -C ~/esp/esp-csi/examples/get-started/csi_recv build")
    para(doc, "Вызывать только через source: иначе изменённые переменные не переживут "
              "вызов скрипта и в текущей оболочке ничего не изменится.")

    h2(doc, "2.7. Прошивка готовыми образами")
    para(doc, "Тому, у кого в руках платы, ESP-IDF не нужен: достаточно esptool и двух "
              "merged-образов из firmware/release (они же продублированы в "
              "handoff/week5 и firmware/bin). Параметры flash одинаковы для обеих плат: "
              "режим dio, 80 МГц, 16 МБ, адрес 0x0.")
    code(doc,
         "python -m esptool --chip esp32s3 -p /dev/ttyUSB0 -b 921600 write_flash \\\n"
         "    --flash_mode dio --flash_freq 80m --flash_size 16MB 0x0 csi_send_merged.bin\n"
         "python -m esptool --chip esp32s3 -p /dev/ttyUSB1 -b 921600 write_flash \\\n"
         "    --flash_mode dio --flash_freq 80m --flash_size 16MB 0x0 csi_recv_merged.bin")
    para(doc, "Порядок работы: подключать по одной плате, сначала TX (найти порт, "
              "прошить, подписать маркером), потом RX. Если плата не входит в загрузку — "
              "зажать BOOT, коротко нажать RST, отпустить RST, отпустить BOOT. На Arch и "
              "CachyOS порт принадлежит группе uucp (не dialout), после usermod нужно "
              "перезайти в сессию.")

    page_break(doc)

    # ================================================================ РАЗДЕЛ 3
    h1(doc, "3. Карта кода и путь данных: от байта в UART до предсказания")

    para(doc, "Весь конвейер — это пять шагов и девять небольших скриптов. Ни один "
              "скрипт не содержит «магических» констант: все параметры обработки "
              "передаются аргументами командной строки и записываются в npz вместе с "
              "данными. Это принципиальное решение — иначе невозможно доказать, что "
              "обучение и инференс обрабатывали сигнал одинаково.")

    h2(doc, "3.1. Все скрипты src/")
    table(doc, ["Файл", "Задача", "Вход → выход", "Ключевая команда"], [
        ["serial_reader.py", "читать поток CSI с порта или из текста и писать CSV",
         "UART / txt → CSV 67 колонок",
         "serial_reader.py --port /dev/ttyUSB1 --out data/raw/probe_60s.csv --duration 60"],
        ["record.py", "записывать сессию по протоколу: блоки по классам с отсчётом",
         "порт → N CSV + session.json",
         "record.py --port /dev/ttyUSB1 --label walk --repeats 30"],
        ["check_protocol.py", "проверить сессию на соответствие протоколу",
         "папка сессии → отчёт, код 0/1",
         "check_protocol.py --session data/raw/20261120_p1"],
        ["preprocess.py", "оценить fs, сгладить, нарезать окна",
         "CSV → npz (X, y, rec_id)",
         "preprocess.py --raw data/raw/v1 --out data/processed/v1.npz"],
        ["features.py", "посчитать 8 статистик по 64 поднесущим",
         "npz → npz с 512 признаками",
         "features.py --npz data/processed/v1.npz --out data/processed/v1_feat.npz"],
        ["train_rf.py", "Random Forest с GroupKFold по записям",
         "npz → rf_results.json (+ модель)",
         "train_rf.py --npz data/processed/v1_feat.npz --folds 5 --save-model"],
        ["train_cnn.py", "1D-CNN (CsiNet) с GroupKFold и нормализацией по train",
         "npz → cnn_results.json + cnn_model.pt",
         "train_cnn.py --npz data/processed/v1.npz --folds 3 --epochs 30"],
        ["realtime.py", "предсказание в реальном времени или реплей CSV",
         "порт / CSV + модель → метки в консоль",
         "realtime.py --replay data/raw/probe_60s.csv --fs 25 --model results/rf_model.joblib"],
        ["analyze_week5.py", "метрики потока и тест реакции на движение",
         "2 CSV → JSON + 2 PNG",
         "analyze_week5.py --probe60 probe_60s.csv --move probe_move.csv --out-dir results"],
        ["setup_esp_idf.sh", "подключить ESP-IDF вне venv проекта",
         "— → окружение в текущей оболочке",
         "source src/setup_esp_idf.sh"],
    ], [3.4, 4.6, 4.2, 6.0], font_pt=8.5)

    para(doc, "Кроме основных, в src/ лежат вспомогательные скрипты экспериментов: "
              "make_synthetic.py (синтетический CSI для проверки конвейера без железа), "
              "load_public.py и inspect_public.py (приёмка и адаптация публичного "
              "датасета), leakage_experiment.py (сколько стоит утечка), "
              "centering_experiment.py (почему CNN обнулялась), fold_check.py (состав "
              "фолдов), benchmark_models.py (замер RF против CNN). Их результаты — "
              "основа раздела 5.")

    h2(doc, "3.2. Шаг 1: чтение UART и формат CSV")
    para(doc, "serial_reader.py открывает порт на 921600, читает построчно, ищет маркер "
              "CSI_DATA, вытаскивает rssi и массив комплексных чисел, считает амплитуды "
              "и пишет строку CSV: timestamp, label, rssi, sc0…sc63. Метка класса "
              "ставится на весь файл аргументом --label — это принципиально: мы не "
              "размечаем отдельные пакеты, потому что движение не имеет чёткой границы "
              "на уровне 10 мс.")
    para(doc, "Ключевые аргументы: --port, --baud (по умолчанию 921600), --file (читать "
              "текстовый лог вместо порта — так проверялся парсер), --out, --label "
              "(по умолчанию none), --duration (остановиться через N секунд). В конце "
              "скрипт печатает сводку: сколько строк принято, сколько отброшено, сколько "
              "поднесущих, какая частота. Если отброшено больше 10 %, он сам "
              "предупреждает — это защита от тихой потери данных.")
    important(doc, "Две разные причины «отброшено»", [
        "Строка может не содержать маркер CSI_DATA (это нормальные лог-строки загрузки) "
        "или быть битой из-за обрыва на скорости 921600. Порог 10 % отделяет норму от "
        "проблемы: 2–3 % на живом потоке — обычное дело, 50 % — почти всегда неверная "
        "скорость порта, «зарядный» кабель или включённый DEBUG-лог.",
    ])

    h2(doc, "3.3. Шаг 2: протокол записи датасета")
    para(doc, "Датасет собирается record.py по жёсткому протоколу: блок одного класса "
              "подряд, 30 повторов по 3 секунды, пауза между повторами 2 с, между "
              "блоками — не меньше 10 с. Пять классов дают 150 повторов, около 7,5 минут "
              "чистого сигнала; вся сессия вместе с настройкой занимает 40–50 минут.")
    table(doc, ["Класс", "Что делает человек", "Длительность", "Повторов"], [
        ["empty", "в комнате никого, дверь закрыта", "3 с", "30"],
        ["walk", "ходит между передатчиком и приёмником", "3 с", "30"],
        ["stand", "стоит в центре зоны, не двигаясь", "3 с", "30"],
        ["sit", "сидит на стуле в центре зоны", "3 с", "30"],
        ["wave", "машет рукой перед собой", "3 с", "30"],
    ], [2.6, 9.4, 2.6, 2.4])
    para(doc, "Каждый повтор — отдельный CSV с именем ГГГГММДД_человек_класс_номер.csv, "
              "например 20261120_p1_walk_01.csv. Номер повтора входит в rec_id вместе с "
              "человеком и классом: rec_id — это и есть «запись» (trial), и именно по "
              "нему потом делится выборка. Плюс на сессию пишется session.json с полями "
              "session_id, date, person, room, tx_rx_distance_m, antenna_height_m, "
              "firmware, wifi_channel, fs_target и списком классов с числом повторов.")
    para(doc, "record.py делает отсчёт перед записью, подаёт звуковые сигналы и сам "
              "следит за частотой: если меньше 40 пакетов/с, предупреждает — такой блок "
              "лучше переснять сразу. Переименовывать файлы после съёмки нельзя: от "
              "имени зависит rec_id, а от rec_id — честность всех дальнейших чисел.")
    para(doc, "После сессии запускается валидатор: check_protocol.py проверяет имена "
              "файлов, наличие всех полей session.json, число повторов по каждому классу, "
              "число колонок sc* и реальную частоту (не ниже 60 % от целевой). Сессия, "
              "которая не проходит проверку, в отчёт не идёт — код возврата 1. На "
              "тестовых сессиях это сработало: корректная дала «соответствует», а "
              "сессия с 29 повторами sit, 20 повторами wave и посторонним файлом "
              "sit1.csv — три ошибки.")
    code(doc, "python src/check_protocol.py --session data/raw/20261120_p1")

    h2(doc, "3.4. Шаг 3: предобработка")
    para(doc, "preprocess.py делает четыре вещи и записывает все параметры в npz.")
    numbered(doc, "Оценивает реальную частоту пакетов: медиана интервалов между "
                  "timestamp, а не заявленные 100 Гц. На публичном датасете вышло "
                  "25,0 п/с при цели 100 — если бы мы взяли целевую частоту, окна "
                  "нарезались бы вчетверо короче реальных.")
    numbered(doc, "Сглаживает каждую поднесущую скользящим средним 0,3 с (отражение на "
                  "краях, чтобы не терять длину). Это убирает быстрый шум приёмника, "
                  "но сохраняет движение: 0,3 с — заметно короче окна.")
    numbered(doc, "Нарезает окна длиной 1,0 с с перекрытием 50 %: при 25 п/с окно — "
                  "25 отсчётов, следующий стартует через 12–13. На 33 600 окнах "
                  "перекрытие даёт больше обучающих примеров, но требует группового "
                  "деления — об этом в 4.3.")
    numbered(doc, "Опционально срезает края записи (--trim секунд): начало и конец "
                  "повтора часто содержат движение человека к стартовой точке.")
    code(doc, "python src/preprocess.py --raw data/raw/v1 --out data/processed/v1.npz \\\n"
              "    --smooth 0.3 --win 1.0 --overlap 0.5")
    para(doc, "Правило проекта: те же самые функции (load_csv, estimate_fs, "
              "moving_average, make_windows) вызываются и при обучении, и в реальном "
              "времени. Не «похожий код», а буквально те же функции из того же модуля. "
              "Иначе получается классическая ошибка: в обучении сигнал сглажен, в "
              "инференсе — нет, и модель видит не тот вход, на котором училась.")

    h2(doc, "3.5. Шаг 4: признаки")
    para(doc, "features.py считает по каждой из 64 поднесущих восемь статистик во "
              "временном окне: mean, std, max, min, median, ptp (размах max−min), "
              "skew (асимметрия), kurt (эксцесс). 8 × 64 = 512 признаков на окно — это "
              "вход Random Forest.")
    para(doc, "Смысл набора простой: mean и median говорят о среднем уровне (человек "
              "стоит — уровень просел), std и ptp — о размахе колебаний (идёт или машет — "
              "размах большой), skew и kurt — о форме распределения (ровное стояние или "
              "рваное движение). Признаки дешёвые: 512 чисел считаются за доли "
              "миллисекунды, и именно они дают Random Forest его скорость обучения.")
    important(doc, "Честный нюанс: skew и kurt ругаются на слабых поднесущих", [
        "На части поднесущих сигнал настолько слаб, что после квантования амплитуда "
        "почти постоянна (десятки одинаковых значений). scipy в таком случае печатает "
        "RuntimeWarning: Precision loss occurred in moment calculation — формально "
        "дисперсия около нуля, и момент не определён. NaN при этом не появляется, "
        "числа остаются конечными, поэтому результаты валидны, и мы это честно "
        "записали в ограничения. План следующей итерации — заменить skew/kurt на "
        "IQR и 25/75-перцентили: они устойчивы к почти постоянным рядам и дают ту же "
        "информацию о форме без предупреждений.",
    ])

    h2(doc, "3.6. Шаг 5: предсказание в реальном времени")
    para(doc, "realtime.py держит буфер последних пакетов (collections.deque с "
              "ограничением длины: максимум ~1,5 окна), на каждом шаге берёт последнее "
              "окно, прогоняет его через ту же предобработку и те же признаки и отдаёт "
              "метку. Буфер нужен, потому что окно — это 25 отсчётов, а не один пакет: "
              "deque сам выбрасывает старое, когда приходит новое, и память не растёт.")
    para(doc, "Два режима: с порта (packets_from_port) и реплей CSV "
              "(packets_from_csv, с ускорением --speed). Реплей — это способ проверить "
              "весь путь без железа: подаём записанный CSV и смотрим, что модель "
              "отвечает. Аргументы: --fs обязателен (частота должна совпадать с той, "
              "что была при обучении), --win 1.0, --smooth 0.3, --every 1.0 (как часто "
              "печатать), --model для RF или --torch для CNN.")
    code(doc, "python src/realtime.py --replay data/raw/probe_60s.csv --fs 25 \\\n"
              "    --model results/rf_model.joblib --every 1.0")
    important(doc, "Почему класс «залипает», если предобработка не совпала", [
        "Самая коварная ошибка инференса — не та частота. Если обучить на окне 1,0 с "
        "при 25 п/с (25 отсчётов), а в реальном времени резать окно по 100 п/с, модель "
        "получит 100 отсчётов вместо 25, и признаки (std, ptp, skew) изменятся в "
        "несколько раз. Внешне это выглядит как «модель залипла на одном классе» — "
        "хотя на самом деле она получает другой вход. Лечится только одним: --fs брать "
        "из оценки частоты, а не из головы, и использовать общий код предобработки.",
    ])

    h2(doc, "3.7. Полный конвейер одной командной строкой")
    para(doc, "Так выглядит путь от сырых CSV до метрик и модели — ровно в том порядке, "
              "в котором мы его прогоняли:")
    code(doc,
         "# 1. запись сессии по протоколу (5 классов)\n"
         "python src/record.py --port /dev/ttyUSB1 --label empty --repeats 30\n"
         "# 2. проверка, что сессия соответствует протоколу\n"
         "python src/check_protocol.py --session data/raw/20261120_p1\n"
         "# 3. предобработка: fs, сглаживание, окна → npz\n"
         "python src/preprocess.py --raw data/raw/20261120_p1 --out data/processed/v1.npz\n"
         "# 4. признаки: 8 статистик × 64 поднесущие = 512\n"
         "python src/features.py --npz data/processed/v1.npz --out data/processed/v1_feat.npz\n"
         "# 5. Random Forest с GroupKFold по rec_id\n"
         "python src/train_rf.py --npz data/processed/v1_feat.npz --folds 5 --save-model\n"
         "# 5-альтернатива. 1D-CNN на сырых окнах\n"
         "python src/train_cnn.py --npz data/processed/v1.npz --folds 3 --epochs 30\n"
         "# 6. предсказание в реальном времени (или реплей)\n"
         "python src/realtime.py --port /dev/ttyUSB1 --fs 25 --model results/rf_model.joblib")

    page_break(doc)

    # ================================================================ РАЗДЕЛ 4
    h1(doc, "4. Данные и ML-модели: как всё устроено внутри")

    h2(doc, "4.1. Почему не WiFi-Wild")
    para(doc, "Изначально планировался датасет WiFi-Wild — он ближе всего к нашей задаче "
              "по классам и сценарию. Проверка показала: на Zenodo (запись 18431784 и "
              "более ранняя 17544159) файлы закрыты как restricted, доступа нет; на IEEE "
              "DataPort есть только описание (DOI 10.1109/IEEEDATA.2026.3681245) без "
              "данных. Мы прошли IEEE DataPort, Kaggle, HuggingFace, GitHub, figshare, "
              "OSF, Dataverse, Mendeley Data, archive.org, DataCite, hyper.ai, openbayes, "
              "репозиторий TARA TU Dublin и отдельный внешний поиск — публичного зеркала "
              "нет.")
    important(doc, "Это не «не нашли», это отрицательный результат с перечнем", [
        "На защите вопрос «почему не WiFi-Wild» надо закрывать именно так: датасет "
        "закрыт правообладателем, публичного доступа нет, и мы проверили "
        "перечисленные площадки. После этого взяли открытый датасет в том же формате "
        "(ESP32 CSI, строки CSI_DATA) и написали собственный протокол съёмки — так "
        "проект не зависит от чужого разрешения.",
    ])

    h2(doc, "4.2. Паспорт реального датасета")
    para(doc, "Вместо закрытого WiFi-Wild взят открытый «WiFi CSI Router Reception "
              "Dataset» под лицензией MIT, который уже лежит в "
              "data/public/hf_wifi_csi. Формат — тот же ESP32-CSI-Tool: строки "
              "CSI_DATA с массивом из 128 целых, то есть 64 комплексные пары.")
    table(doc, ["Свойство", "Значение", "Почему важно"], [
        ["Файлов", "4 800 .data, 281 МБ", "хватает на честное деление по испытаниям"],
        ["Людей", "4", "позволяет сделать LOPO (проверку на новом человеке)"],
        ["Классов", "4 (label_00 … label_03)", "имена обезличены — ограничение работы"],
        ["Испытаний", "100 на класс на человека", "много независимых записей"],
        ["Приёмников", "3", "разные точки приёма = разные отражения"],
        ["Кадров в файле", "100 (~4 с)", "одна запись ≈ 4 секунды"],
        ["Частота", "25,0 п/с (23–28 по файлам)", "ниже заявленных 100 — считаем медианой"],
        ["Поднесущих", "64 (128 чисел)", "тот же формат, что у нашего стенда"],
        ["Окон после нарезки", "33 600 (1,0 с, перекрытие 50 %)", "объём обучающей выборки"],
        ["Лицензия", "MIT", "можно использовать и публиковать результаты"],
    ], [4.0, 5.4, 7.4])
    para(doc, "Датасет не идеален: классы безымянные (label_00 не значит «идёт»), "
              "записи делались в одном помещении, а частота почти вчетверо ниже целевой. "
              "Но для проверки методики, сравнения моделей и честного группового деления "
              "его достаточно — и все ограничения записаны в разделе 7.")

    h2(doc, "4.3. Почему GroupKFold по rec_id, а не случайное деление")
    para(doc, "Окна нарезаются с перекрытием 50 %: два соседних окна одной записи "
              "содержат половину одних и тех же отсчётов, то есть почти копируют друг "
              "друга. Если делить окна случайно, проверочная часть будет содержать "
              "почти-копии обучающих. Модель их «узнает», и точность получится "
              "завышенной — это и есть data leakage.")
    para(doc, "GroupKFold держит все окна одной записи вместе: если запись в проверке, "
              "то её окон нет в обучении. Группа — rec_id (человек + класс + номер "
              "испытания), потому что три файла одного испытания (dev1, dev2, dev3) — "
              "это одна и та же физическая ситуация и разносить их по разным фолдам "
              "нельзя. Проверка меряет перенос на новую запись, а не память модели.")
    para(doc, "Отдельно проверили гипотезу «в фолды попадают не все классы». "
              "fold_check.py показал: и GroupKFold, и StratifiedGroupKFold дают все "
              "пять классов в каждом проверочном фолде, при этом GroupKFold даже "
              "лучше (0,691 против 0,652 на трёх фолдах). Значит проблема была не в "
              "составе фолдов, а в самих данных и утечке — гипотеза не подтвердилась, "
              "и это тоже результат.")

    h2(doc, "4.4. Random Forest: 300 деревьев на 512 признаках")
    para(doc, "Random Forest — ансамбль из 300 решающих деревьев (n_estimators=300, "
              "random_state=42, n_jobs=-1). Каждое дерево обучается на случайной "
              "подвыборке окон и случайном подмножестве признаков, а ответ — голосование "
              "большинства. Это даёт устойчивость к шуму и не требует нормализации: "
              "деревья сравнивают значения порогами, масштаб признака им безразличен.")
    para(doc, "Для нас это идеальный baseline: обучение 11,4 с на 12 ядрах, нет "
              "требований к GPU, легко объяснить жюри («много решающих деревьев "
              "голосуют»). В train_rf.py есть и контрольный режим --by-windows: он "
              "специально делит окна случайно, чтобы измерить, сколько даёт утечка. "
              "Это не честная оценка, и скрипт сам печатает предупреждение.")
    code(doc, "python src/train_rf.py --npz data/processed/v1_feat.npz --folds 5 \\\n"
              "    --trees 300 --seed 42 --save-model")

    h2(doc, "4.5. CsiNet: 1D-CNN по времени")
    para(doc, "Вторая модель работает не с готовыми статистиками, а с сырым окном: вход "
              "(batch, 64, 25) — 64 поднесущие как каналы и 25 отсчётов как длина. "
              "Свёртки Conv1d идут по времени и ищут одинаковые временны́е узоры на всех "
              "поднесущих сразу: нарастание, спад, периодическое качание от шагов.")
    table(doc, ["Слой", "Параметры", "Что делает"], [
        ["Conv1d(64 → 32, k=5)", "10 272", "первый уровень узоров по времени"],
        ["Conv1d(32 → 64, k=5)", "10 304", "комбинирует узоры между поднесущими"],
        ["Conv1d(64 → 64, k=3)", "12 352", "уточняет составной узор"],
        ["AdaptiveAvgPool1d(8)", "0", "сжимает время до 8 позиций, не зависит от длины"],
        ["Dropout(0.3)", "0", "регуляризация перед классификатором"],
        ["Linear(64×8 → 4)", "2 052", "выход на классы"],
        ["Итого", "30 884", "≈ 30 КБ в int8"],
    ], [5.6, 3.4, 7.8])
    para(doc, "Adam, lr=1e-3, batch 32, 30 эпох. Нормализация mean/std считается строго "
              "по обучающему фолду и сохраняется вместе с моделью: в cnn_model.pt лежат "
              "state_dict, список классов, mean, std и форма окна — без этих чисел "
              "инференс невозможен, поэтому они часть модели, а не «настройка».")
    important(doc, "Нормализация только по train-фолду", [
        "Если посчитать mean/std по всей выборке, средние «подсмотрят» на проверку — "
        "это утечка, пусть и мягкая. Поэтому в train_cnn.py статистики считаются "
        "внутри фолда, на обучающей части, и применяются к проверочной. Разница в "
        "метриках небольшая, но принцип важен: на защите это первый вопрос, который "
        "задаёт грамотный проверяющий.",
    ])

    h2(doc, "4.6. Тест --sanity: 24 окна и переобучение до нуля")
    para(doc, "Прежде чем запускать 30 эпох на 33 600 окнах, мы проверяем, что сеть "
              "вообще способна выучить данные: train_cnn.py --sanity берёт 24 окна, "
              "обучает на них и требует, чтобы loss упал почти до нуля. Если сеть не "
              "может переобучить 24 примера — ошибка в коде (форма входа, порядок "
              "размерностей, потеря функции), и гонять полный прогон бессмысленно.")
    para(doc, "На синтетике этот тест дал падение loss с 1,610 до 0,052 — значит "
              "архитектура и цикл обучения рабочие. Это экономит часы: ошибка формы "
              "тензора, найденная за 20 секунд, а не после 2,5 минут на фолд.")
    code(doc, "python src/train_cnn.py --npz data/processed/v1.npz --sanity")

    page_break(doc)

    # ================================================================ РАЗДЕЛ 5
    h1(doc, "5. Главные эксперименты и реальные цифры проекта")

    para(doc, "В этом разделе — всё, что нужно помнить наизусть. Каждая таблица "
              "соответствует json-файлу в results/, то есть числа не переписаны из "
              "конспекта, а взяты из результатов прогонов.")

    h2(doc, "5.1. Ловушка №1: утечка данных")
    para(doc, "Эксперимент leakage_experiment.py строит синтетику, максимально похожую "
              "на реальный CSI: у каждого класса своё среднее положение в пространстве "
              "признаков, у каждой записи — постоянное смещение (усиление, положение "
              "человека, расстояние до антенн). Дальше сравниваются два деления: "
              "случайное по окнам и GroupKFold по записям. Параметр sigma_b — сила "
              "смещения записи.")
    table(doc, ["sigma_b", "Случайное деление", "GroupKFold", "Разрыв, п.п."], [
        ["0,0", "0,994", "0,998", "−0,4"],
        ["0,5", "1,000", "0,878", "12,2"],
        ["1,0", "1,000", "0,822", "17,8"],
        ["2,0", "1,000", "0,585", "41,5"],
        ["3,0", "1,000", "0,445", "55,5"],
    ], [3.0, 5.0, 4.4, 4.0])
    para(doc, "Читается так: при малом смещении разницы почти нет, а при sigma_b = 3 "
              "случайное деление показывает 1,000, честное — 0,445. Разрыв 55,5 "
              "процентных пункта. Модель не «поняла» движение: она запомнила смещение "
              "каждой записи и по нему узнавала запись в проверке. Это и есть утечка в "
              "чистом виде.")
    hands(doc, "Как объяснить это жюри за 30 секунд", [
        "Окна нарезаны с перекрытием 50 %, поэтому соседние окна одной записи — почти "
        "копии. Если делить случайно, проверка состоит из почти-копий обучения, и "
        "точность врёт. Мы делим по записям: все окна одной записи всегда в одном "
        "фолде. На синтетике это стоит до 55,5 п.п. точности, на реальном датасете — "
        "3,0 п.п. (87,7 % против 84,7 %). Поэтому все числа проекта — честные, "
        "полученные на GroupKFold.",
    ])
    para(doc, "На реальном ESP32-датасете эффект скромнее, но того же знака: случайное "
              "деление по окнам даёт 0,877 и 0,876 macro-F1, честное GroupKFold-5 по "
              "испытаниям — 0,847 и 0,846. Разница 3,0 п.п. Именно потому, что записи "
              "делались разными людьми и в разное время, смещение записи слабее, чем в "
              "синтетике. Но и 3 п.п. — это разница между «хорошо» и «подозрительно "
              "хорошо» на защите.")

    h2(doc, "5.2. Провал 1D-CNN и центрирование")
    para(doc, "На синтетических данных Random Forest давал около 0,81, а 1D-CNN — "
              "0,067. При этом loss на обучении падал почти до нуля: сеть не "
              "недоучилась, она выучила то, что не переносится. Причина — постоянный "
              "уровень записи: у каждой записи своя яркость сигнала (усиление, "
              "расстояние, ориентация), и свёрточная сеть с первого слоя видит "
              "абсолютные значения амплитуд. Она выучила «у записи №5 уровень такой-то — "
              "значит класс такой-то», а на новой записи уровень другой.")
    table(doc, ["Модель", "Без центрирования", "С центрированием", "Прирост"], [
        ["1D-CNN", "0,067 (фолды 0,00 / 0,20 / 0,00)", "0,924 (0,900 / 0,957 / 0,914)", "+85,7 п.п."],
        ["Random Forest", "0,814 (0,843 / 0,943 / 0,657)", "0,905 (0,829 / 0,943 / 0,943)", "+9,0 п.п."],
    ], [3.6, 6.4, 6.4, 3.0])
    para(doc, "Лечение — центрирование по времени на каждой поднесущей: из каждого окна "
              "вычитается его собственное среднее по времени. Абсолютный уровень "
              "исчезает, остаётся динамика — то, что действительно относится к "
              "движению. CNN после этого выходит на 0,924 и обгоняет Random Forest; "
              "лес тоже прибавляет 9 п.п., потому что часть его признаков (mean, "
              "median, min, max) тоже страдала от уровня записи.")
    important(doc, "Урок, который дороже цифр", [
        "Падение accuracy до 0,067 при loss 0,007 — это не «мало данных» и не «плохая "
        "архитектура». Это признак того, что модель выучила признак, постоянный внутри "
        "записи и разный между записями. Диагностический признак простой: обучение "
        "идеально, проверка на уровне случайности. Лечится не увеличением сети, а "
        "удалением непереносимого признака.",
    ])

    h2(doc, "5.3. Ловушка №2: кросс-субъектный тест (LOPO)")
    para(doc, "Самое неприятное число проекта. Обучаем на трёх людях, проверяем на "
              "четвёртом — том, которого модель не видела вообще (leave-one-person-out, "
              "4 фолда по одному человеку). Результат: accuracy 0,454, macro-F1 0,428. "
              "То есть на новом человеке модель угадывает чуть лучше монетки, хотя на "
              "новой записи того же человека даёт 0,847.")
    table(doc, ["Класс", "Recall", "Precision", "Что происходит"], [
        ["label_00", "0,93", "высокая", "«пусто/статика» переносится: у всех похожа"],
        ["label_01", "0,28", "0,30", "разваливается: похож на остальные движения"],
        ["label_02", "0,27", "0,40", "разваливается, часто путается с label_01/03"],
        ["label_03", "0,34", "0,38", "разваливается, чаще всего уходит в label_01"],
        ["Итого", "—", "—", "accuracy 0,454, macro-F1 0,428"],
    ], [3.2, 2.6, 2.8, 8.4])
    para(doc, "Смотрите на диагональ матрицы ошибок: 0,93 у label_00 и 0,27–0,34 у "
              "остальных. Класс «никого» физически одинаков у всех людей — нет человека, "
              "нет его отражений. А вот как именно ходит конкретный человек (походка, "
              "рост, ширина шага, одежда) — это его личная подпись, и она не переносится "
              "на другого. Модель фактически выучила людей, а не движения.")
    para(doc, "Что с этим делать: дообучение последнего слоя (net.head) на нескольких "
              "записях нового человека — это стандартный путь (few-shot / fine-tune). "
              "Меняются только веса классификатора, свёрточные слои остаются: они "
              "извлекают общие временны́е узоры. Мы этот эксперимент описали как "
              "следующий шаг, а не выдаём 45,4 % за успех.")
    hands(doc, "Как отвечать на «почему на новом человеке 45 %»", [
        "Потому что амплитуда CSI несёт две вещи: движение и индивидуальную подпись "
        "человека. На новой записи того же человека мы меряем перенос движения — 84,7 %. "
        "На новом человеке меряем перенос между людьми — 45,4 %, и это честная граница "
        "метода без калибровки. Класс «пусто» переносится (recall 0,93), потому что он "
        "не зависит от человека. Дальше — дообучение последнего слоя на 2–3 записях "
        "нового человека, это задача следующей итерации.",
    ])

    h2(doc, "5.4. Бенчмарк: Random Forest против 1D-CNN")
    para(doc, "Один и тот же фолд (GroupKFold-3, фолд 1), одни и те же окна: 22 386 "
              "обучающих и 11 214 проверочных. Замер на CPU рабочей станции (12 ядер), "
              "без GPU.")
    table(doc, ["Метрика", "Random Forest", "1D-CNN (CsiNet)"], [
        ["Accuracy", "0,845 (84,5 %)", "0,841 (84,1 %)"],
        ["macro-F1", "0,844", "0,841"],
        ["Обучение, с", "11,4", "52,7"],
        ["Предсказание одного окна, мс", "34,96", "0,125"],
        ["Параметров", "300 деревьев, 512 признаков", "30 884"],
        ["Расчёт признаков", "отдельно, 512 чисел", "не нужен, вход — сырое окно"],
    ], [5.4, 5.8, 5.8])
    para(doc, "Точность практически одинаковая — 84,5 % против 84,1 %. А вот скорость "
              "инференса различается в 279 раз: 0,125 мс против 34,96 мс на окно. Причина "
              "в том, что Random Forest должен обойти 300 деревьев, а CNN — один проход "
              "по трём свёрткам. При 10 предсказаниях в секунду Random Forest занимает "
              "около 35 % ядра постоянно, CNN — доли процента.")
    important(doc, "Честная оговорка про ×279", [
        "34,96 мс — это только предсказание леса, без расчёта 512 статистик, которые "
        "тоже стоят времени. С учётом признаков преимущество CNN меньше, но остаётся "
        "кратным. На защите называйте цифру правильно: «предсказание по готовым "
        "признакам против предсказания по сырому окну».",
    ])
    para(doc, "Ошибки у моделей одинаковые: recall label_00 около 0,97, у label_02 — "
              "около 0,78, матрицы ошибок почти совпадают. Это важный вывод: раз две "
              "совершенно разные модели ошибаются на одних и тех же классах, предел не "
              "в модели, а в данных. label_02 физически похож на соседей (сидящий "
              "человек даёт слабое движение), и никакая архитектура это не исправит — "
              "нужны либо другие признаки, либо другая геометрия стенда.")

    h2(doc, "5.5. Перспектива: модель на самой ESP32-S3")
    para(doc, "30 884 параметра — это примерно 30 КБ после int8-квантизации, если "
              "хранить веса в 8 битах. Модуль N16R8 имеет 16 МБ flash и 8 МБ PSRAM, "
              "так что модель помещается с запасом в тысячи раз. Технически путь такой: "
              "обучить в PyTorch, сконвертировать в TFLite/ONNX, прогнать "
              "post-training квантизацию, развернуть через ESP-DL. Тогда приёмник сам "
              "считает класс и отдаёт готовую метку — без ПК, без USB, без потока CSI "
              "на 921600.")
    para(doc, "Это перспектива, а не сделанное: в текущем состоянии инференс идёт на ПК. "
              "Формулировка для защиты: «архитектура и размер модели это позволяют, "
              "инженерная работа по развёртыванию — следующий этап».")

    page_break(doc)

    # ================================================================ РАЗДЕЛ 6
    h1(doc, "6. Журнал багов: пять ошибок, которые мы поймали сами")

    para(doc, "Этот раздел часто оказывается самым полезным: он показывает, что проект "
              "делали руками, а не пересказывали статью. Каждый баг — с симптомом, "
              "причиной, фиксом и тем, чем именно проверили исправление.")

    table(doc, ["№", "Симптом", "Причина", "Фикс"], [
        ["1", "парсер отбрасывает 100 % строк, хотя данные идут",
         "маркер CSI_DATA искали только в начале строки, а логгеры и датасет ставят "
         "перед ним timestamp",
         "искать маркер в любом месте строки, поля разбирать после него"],
        ["2", "TypeError: argument should be integer or bytes-like object, not 'str'",
         "порт отдаёт bytes, а текстовый файл — str; код предполагал одно из двух",
         "явно декодировать bytes и работать со str на всём пути"],
        ["3", "в CSV вместо rssi стоит 0, метки классов «съезжают»",
         "второе поле строки — id пакета, а не rssi; парсер брал его по позиции",
         "искать первое целое в диапазоне −120…0: реальный RSSI всегда отрицательный"],
        ["4", "1D-CNN accuracy 0,067 при train loss 0,007",
         "постоянный уровень записи: сеть выучила яркость записи, а не движение",
         "центрирование по времени на каждой поднесущей → 0,924"],
        ["5", "install.sh ESP-IDF: «called from a virtual environment»",
         "python3 в PATH — из ~/wifi-csi/.venv, ESP-IDF отказывается работать",
         "снять VIRTUAL_ENV/PYTHONHOME/PYTHONPATH и вычистить venv из PATH"],
    ], [1.0, 4.6, 5.6, 5.8], font_pt=8.8)

    h2(doc, "6.1. Маркер CSI_DATA после timestamp")
    para(doc, "Симптом: парсер принимает ноль строк из живого потока, при этом в "
              "терминале видно, что строки идут. Причина: в первых версиях ESP-IDF "
              "строка начиналась с CSI_DATA, а логгеры (и публичный датасет) печатают "
              "перед ним timestamp. Парсер искал startswith — и отбрасывал всё.")
    para(doc, "Фикс: маркер ищется как подстрока в любом месте строки, поля разбираются "
              "после его позиции. Проверено на двух файлах-образцах: docs/samples.txt "
              "(формат ESP32-CSI-Tool) дал 199 принятых из 204 (отброшено 5, то есть "
              "2,5 % — ниже порога 10 %), docs/samples_with_timestamp.txt — 50 из 52. "
              "Результат записан в results/serial_probe.json.")

    h2(doc, "6.2. bytes против str")
    para(doc, "Симптом: TypeError: argument should be integer or bytes-like object, not "
              "'str'. Причина: pyserial отдаёт bytes, а тестовые файлы читаются как str; "
              "функция разбора получала то одно, то другое, и chr()/int() падали на "
              "неожиданном типе.")
    para(doc, "Фикс: декодирование bytes выполняется один раз, на границе — сразу после "
              "чтения строки, и дальше весь конвейер работает только со str. Это общее "
              "правило: конвертировать типы на входе, а не в середине обработки.")

    h2(doc, "6.3. id вместо rssi")
    para(doc, "Симптом: в CSV колонка rssi заполнена нулями, а дальше «плывут» метки и "
              "классы. Причина: парсер брал второе поле строки как RSSI, но второе поле "
              "в этом формате — id пакета (счётчик, начинается с 0).")
    para(doc, "Фикс: RSSI ищется не по позиции, а по смыслу — первое целое число в "
              "диапазоне −120…0, потому что уровень принятого сигнала всегда "
              "отрицательный и лежит в этих пределах. Проверено на живых строках: "
              "rssi в CSV перестал быть нулём и меняется от пакета к пакету.")

    h2(doc, "6.4. Постоянное смещение записи в 1D-CNN")
    para(doc, "Самый дорогой баг по времени. Симптом: accuracy 0,067 при train loss "
              "0,007 — модель идеально запомнила обучение и полностью провалилась на "
              "проверке. Первая гипотеза «мало данных» не подтвердилась: Random Forest "
              "на тех же данных давал 0,814.")
    para(doc, "Причина: у каждой записи свой постоянный уровень амплитуды (усиление, "
              "расстояние, ориентация). Свёртка видит абсолютные значения и учит "
              "«яркость записи» как признак класса. Разные записи одного класса имеют "
              "разную яркость, поэтому на новой записи признак обманывает. Фикс — "
              "вычитание среднего по времени на каждой поднесущей. Проверено "
              "centering_experiment.py: CNN 0,067 → 0,924, RF 0,814 → 0,905.")

    h2(doc, "6.5. ESP-IDF и виртуальное окружение")
    para(doc, "Симптом: install.sh ESP-IDF падает с сообщением «This script was called "
              "from a virtual environment». Причина: в PATH первым стоит python3 из "
              "~/wifi-csi/.venv, и установщик ESP-IDF принципиально отказывается "
              "работать в чужом окружении (у него свой python в ~/.espressif).")
    para(doc, "Фикс: src/setup_esp_idf.sh снимает VIRTUAL_ENV, PYTHONHOME, PYTHONPATH и "
              "вычищает из PATH каталоги venv/conda/окружений, после чего подключает "
              "export.sh ESP-IDF. Проверено: idf.py --version печатает v5.3, сборка "
              "csi_send и csi_recv проходит, ESP-IDF использует свой интерпретатор "
              "~/.espressif/python_env/idf5.3_py3.14_env/bin/python3.")

    page_break(doc)

    # ================================================================ РАЗДЕЛ 7
    h1(doc, "7. Текущий статус, честные ограничения и план")

    para(doc, "Раздел написан так, чтобы на вопрос «что у вас реально работает» можно "
              "было ответить без запинки и без преувеличений. Всё, что ниже, "
              "соответствует состоянию репозитория на момент сборки методички.")

    h2(doc, "7.1. Готово и проверено")
    table(doc, ["Что", "Чем подтверждено"], [
        ["Конвейер обработки: CSV → окна → признаки → npz",
         "прогоны на синтетике и публичном датасете, 33 600 окон"],
        ["Random Forest, GroupKFold-5 по испытаниям",
         "accuracy 0,847, macro-F1 0,846, пять фолдов 0,842–0,854"],
        ["1D-CNN (CsiNet), GroupKFold-3",
         "accuracy 0,844, macro-F1 0,844, 30 884 параметра"],
        ["Сравнение RF и CNN на одном фолде",
         "results/model_benchmark.json, одинаковые матрицы ошибок"],
        ["Эксперименты по утечке и центрированию",
         "leakage_results.json, centering_experiment.json"],
        ["Кросс-субъектный тест LOPO",
         "accuracy 0,454, macro-F1 0,428, четыре фолда по человеку"],
        ["Парсер CSI-потока",
         "199/204 строк ESP32-CSI-Tool, результаты в serial_probe.json"],
        ["Протокол записи и валидатор",
         "check_protocol.py: корректная сессия — «соответствует», битая — 3 ошибки"],
        ["Прошивки csi_send и csi_recv",
         "собраны, единые образы, sha256 сверены на двух машинах"],
        ["Инструкция для владельца плат",
         "handoff/week5/Инструкция_ESP32_CSI_неделя5.docx"],
    ], [7.8, 9.6], font_pt=9.5)

    h2(doc, "7.2. В процессе: ждёт съёмки с плат")
    table(doc, ["Шаг", "Состояние", "Что даст"], [
        ["Прошивка TX и RX на физические платы",
         "не выполнено: платы у второго участника",
         "живой поток CSI на стенде"],
        ["Проверка потока 5 секунд",
         "не выполнено", "подтверждение целых строк CSI_DATA"],
        ["probe_60s.csv + results/intervals.png",
         "не выполнено (нужен 60-секундный CSV)", "реальная частота и стабильность"],
        ["probe_move.csv + results/motion_test.png",
         "не выполнено (нужен 30-секундный CSV)", "отношение дисперсии движение/фон"],
        ["Собственная сессия по протоколу (150 повторов)",
         "не выполнено", "датасет со своим стендом и своими классами"],
    ], [6.4, 5.6, 5.4], font_pt=9.5)
    important(doc, "Синтетические числа недели 5 — не замеры", [
        "В results/week5_probe_stats.json лежат 99,82 пакета/с и отношение дисперсий "
        "×95,38. Эти числа получены на СИНТЕТИЧЕСКИХ данных, сгенерированных для "
        "проверки самого скрипта analyze_week5.py: они доказывают, что скрипт считает "
        "правильно, и ничего не говорят о реальном канале. Называть их жюри как "
        "«результаты измерений с плат» нельзя — это прямая подмена. Реальные числа "
        "появятся после записи probe_60s.csv и probe_move.csv.",
    ])

    h2(doc, "7.3. Ограничения работы")
    table(doc, ["Ограничение", "Следствие", "Как обходим / что дальше"], [
        ["В зоне один человек", "модель не умеет считать людей и различать двоих",
         "заявлено как ограничение; следующий шаг — сценарии с двумя людьми"],
        ["Одна комната, одна расстановка", "перенос в другое помещение не проверен",
         "протокол фиксирует геометрию; в планах — вторая комната"],
        ["Без калибровки фазы", "фаза не используется, потеряна чувствительность",
         "осознанный выбор: амплитуда переносится без синхронизации часов"],
        ["Классы публичного датасета безымянные", "нельзя сказать «идёт/сидит» "
         "по чужим данным", "используем для методики и сравнения моделей"],
        ["Замеры времени на CPU рабочей станции", "на другом железе цифры другие",
         "указано в отчёте вместе с конфигурацией (12 ядер, без GPU)"],
        ["skew/kurt предупреждают на слабых поднесущих", "шум в логах, числа валидны",
         "план: заменить на IQR и перцентили 25/75"],
        ["Частота публичного датасета 25 п/с", "окно 1 с = 25 отсчётов, не 100",
         "частота оценивается медианой интервалов, а не берётся из паспорта"],
    ], [5.4, 5.8, 6.2], font_pt=9.0)
    para(doc, "Отдельно стоит сказать про перенос между сессиями: амплитудный подход "
              "устойчивее фазового, но и он чувствителен к сильным изменениям "
              "обстановки (переставили мебель, открыли дверь, пришли гости). Валидатор "
              "протокола и требование не менять расстановку внутри сессии — это не "
              "бюрократия, а способ не смешать в одном датасете разные физические "
              "условия.")

    h2(doc, "7.4. План дальнейших работ")
    numbered(doc, "Прошить платы и записать probe_60s.csv и probe_move.csv — закрыть "
                  "неделю 5 живыми числами (частота, пропуски, отношение дисперсий).")
    numbered(doc, "Собрать полную сессию по протоколу: 5 классов × 30 повторов, "
                  "150 файлов, метаданные и проверка валидатором.")
    numbered(doc, "Повторить обучение на своём датасете и сравнить с публичным: "
                  "ожидаем увидеть, насколько свой стенд и свои классы меняют метрики.")
    numbered(doc, "Дообучение последнего слоя CNN на новом человеке (few-shot): цель — "
                  "поднять LOPO выше 70 % без полного переобучения.")
    numbered(doc, "Заменить skew/kurt на IQR и перцентили, убрать предупреждения и "
                  "проверить, не изменились ли метрики.")
    numbered(doc, "Квантизация int8 и развёртывание модели на ESP32-S3 через ESP-DL — "
                  "автономный сенсор без ПК.")

    page_break(doc)

    # ================================================================ РАЗДЕЛ 8
    h1(doc, "8. Шпаргалка к защите и конкурсу")

    para(doc, "Пятнадцать вопросов, которые задают чаще всего, и короткие ответы. "
              "Ответы не нужно заучивать дословно — важно помнить структуру: признать "
              "факт, назвать причину, назвать решение. Уверенность берётся из цифр, а "
              "цифры — из раздела 5.")

    h2(doc, "8.1. Вопросы про данные и честность метрик")
    qa = [
        ("Почему вы делите по записям, а не случайно?",
         "Окна нарезаны с перекрытием 50 %, соседние окна одной записи — почти копии. "
         "При случайном делении проверка состоит из почти-копий обучения, и точность "
         "завышается. На синтетике этот эффект стоит до 55,5 п.п. (1,000 против 0,445), "
         "на реальном датасете — 3,0 п.п. (87,7 % против 84,7 %). Поэтому все числа "
         "проекта получены на GroupKFold по rec_id."),
        ("Что такое rec_id и зачем он нужен?",
         "Это идентификатор испытания: человек + класс + номер повтора. Из него "
         "складывается группа для GroupKFold. Три файла одного испытания (три приёмника) "
         "физически описывают одну ситуацию, поэтому они всегда в одном фолде — иначе "
         "модель проверяется на почти том же, на чём училась."),
        ("Почему на новом человеке только 45,4 %?",
         "Амплитуда CSI несёт и движение, и индивидуальную подпись человека: походку, "
         "рост, ширину шага. На новой записи того же человека модель показывает 84,7 %, "
         "на новом человеке — 45,4 %, macro-F1 42,8 %. Класс «пусто» переносится "
         "(recall 0,93), потому что не зависит от человека, а движения разваливаются. "
         "Решение — дообучение последнего слоя на 2–3 записях нового человека."),
        ("Почему вы не взяли WiFi-Wild? Он же ближе к задаче.",
         "Он закрыт: на Zenodo (18431784 и 17544159) файлы в статусе restricted, на "
         "IEEE DataPort только описание без данных. Мы проверили Kaggle, HuggingFace, "
         "GitHub, figshare, OSF, Dataverse, Mendeley, archive.org, DataCite, hyper.ai, "
         "openbayes, репозиторий TARA TU Dublin — публичного зеркала нет. Взяли открытый "
         "MIT-датасет в том же формате ESP32 и написали свой протокол съёмки."),
    ]
    n = 1
    for q, a in qa:
        p = doc.add_paragraph()
        run = p.add_run(f"{n}. {q}")
        run.bold = True
        run.font.size = Pt(11)
        p.paragraph_format.space_before = Pt(6)
        p.paragraph_format.space_after = Pt(2)
        p.paragraph_format.keep_with_next = True
        pa = doc.add_paragraph()
        pa.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        pa.add_run(a)
        pa.paragraph_format.left_indent = Cm(0.5)
        pa.paragraph_format.space_after = Pt(5)
        n += 1

    h2(doc, "8.2. Вопросы про физику и железо")
    qa2 = [
        ("Почему вы не используете фазу? Ведь она чувствительнее.",
         "У TX и RX разные тактовые генераторы: между ними есть частотный и временной "
         "сдвиг, плюс начальная фаза своя у каждого пакета. Фаза «плывёт» между "
         "сессиями, и медленный дрейф неотличим от медленного движения. Для фазы нужна "
         "калибровка (синхронизация, компенсация CFO/SFO) — это отдельный проект. "
         "Амплитуда грубее, но переносится без калибровки, и её хватило на 84,7 %."),
        ("Что такое CSI и чем он отличается от RSSI?",
         "RSSI — одно число, общий уровень пакета. CSI — коэффициент передачи на каждой "
         "из 64 частот канала: 64 комплексные пары (re, im), из которых берётся "
         "амплитуда hypot(re, im). RSSI говорит «стало громче», CSI — «на этих частотах "
         "картина изменилась так», и именно это различает типы движения."),
        ("Почему канал 6 и ширина 20 МГц?",
         "Канал 6 — середина 2,4 ГГц, обычно наименее загружен в помещении, и он "
         "одинаков на TX и RX. Ширина HT20 даёт ровно 64 поднесущие и меньше "
         "подвержена помехам соседних сетей; в конфиге по умолчанию стоит HT40, но "
         "ширина принудительно выставлена в 20 МГц, и это подтверждено по полю cwb=0 в "
         "живых строках CSI_DATA."),
        ("Почему нельзя вставлять кабель во второй USB?",
         "На плате два разъёма: UART (мост CP210x, подключён к UART0 — TX GPIO43, "
         "RX GPIO44) и USB (встроенный USB-Serial-JTAG). В нашей прошивке консоль "
         "выведена на UART0, вторая консоль отключена (SECONDARY_NONE=y). Во втором "
         "разъёме будет пусто: ни лога, ни строк CSI_DATA. Это самая частая причина "
         "«плата не отвечает»."),
    ]
    for q, a in qa2:
        p = doc.add_paragraph()
        run = p.add_run(f"{n}. {q}")
        run.bold = True
        run.font.size = Pt(11)
        p.paragraph_format.space_before = Pt(6)
        p.paragraph_format.space_after = Pt(2)
        p.paragraph_format.keep_with_next = True
        pa = doc.add_paragraph()
        pa.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        pa.add_run(a)
        pa.paragraph_format.left_indent = Cm(0.5)
        pa.paragraph_format.space_after = Pt(5)
        n += 1

    h2(doc, "8.3. Вопросы про модели и скорость")
    qa3 = [
        ("Цифра ×279 не преувеличение?",
         "Это честное отношение времени предсказания по готовым признакам: 34,96 мс у "
         "леса против 0,125 мс у сети. Но у леса не учтён расчёт 512 статистик, который "
         "тоже стоит времени, поэтому реальный выигрыш меньше — остаётся кратным. Мы "
         "так и формулируем: «предсказание по готовым признакам против предсказания по "
         "сырому окну»."),
        ("Потянет ли ESP32-S3 саму нейросеть?",
         "Да, по размеру: 30 884 параметра — около 30 КБ в int8 при 16 МБ flash и "
         "8 МБ PSRAM. По вычислениям: три Conv1d по окну из 25 отсчётов — это десятки "
         "тысяч умножений, для 240 МГц ядра приемлемо при 1–10 предсказаниях в секунду. "
         "Инженерная работа — конвертация в TFLite/ONNX, квантизация, ESP-DL. В текущем "
         "состоянии инференс на ПК, развёртывание — следующий этап."),
        ("Почему skew и kurtosis ругаются на некоторых окнах?",
         "На почти постоянных окнах — пустая комната, глубокая тень на отдельной "
         "поднесущей — стандартное отклонение близко к нулю, а skew и kurtosis делят на "
         "него. scipy выдаёт RuntimeWarning: Precision loss occurred in moment "
         "calculation. NaN при этом не появляется: проверяли, пропусков в матрице "
         "признаков нет. То есть это не поломка, а сигнал, что статистика на таком окне "
         "бессмысленна. План — заменить её на IQR и перцентили 25–75: они не делят на σ и "
         "ведут себя устойчиво."),
        ("Как устроен буфер в realtime.py и почему он на deque?",
         "Буфер создан как deque(maxlen=win_len + smooth_n) — длина окна плюс длина "
         "сглаживающего ядра. Новый отсчёт вытесняет самый старый автоматически, список "
         "не растёт, память постоянна, а последние win_len отсчётов всегда под рукой. "
         "Дальше каждый пакет проходит те же шаги, что при обучении: сглаживание 0,3 с, "
         "окно 1,0 с, те же 512 признаков, та же модель. Если в инференсе сделать «почти "
         "так же», класс залипает: модель видит распределение, которого не было в "
         "обучении."),
    ]
    for q, a in qa3:
        p = doc.add_paragraph()
        run = p.add_run(f"{n}. {q}")
        run.bold = True
        run.font.size = Pt(11)
        p.paragraph_format.space_before = Pt(6)
        p.paragraph_format.space_after = Pt(2)
        p.paragraph_format.keep_with_next = True
        pa = doc.add_paragraph()
        pa.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        pa.add_run(a)
        pa.paragraph_format.left_indent = Cm(0.5)
        pa.paragraph_format.space_after = Pt(5)
        n += 1

    h2(doc, "8.4. Вопросы «а если» — самые неприятные")
    qa4 = [
        ("Что будет, если в комнате два человека?",
         "Модель обучена на одном человеке в зоне и на двух людях не проверялась — это "
         "записанное ограничение. Физически CSI от двух людей — суперпозиция вкладов, и "
         "простой классификатор увидит «непонятное движение». Путь решения: либо классы "
         "с двумя людьми в обучении, либо детекция аномалии, либо разделение источников. "
         "Мы это честно называем границей работы."),
        ("Что если в зале шумный эфир и чужие Wi-Fi?",
         "Канал 6 выбран как обычно наименее загруженный, ширина 20 МГц уменьшает "
         "пересечение с соседями. Но главное — стенд короткий (2–3 м), полезный сигнал "
         "сильный, а ESP-NOW шлёт пакеты напрямую между платами, без роутера. Если "
         "частота в блоке просела вдвое, протокол требует переснять блок сразу, а не "
         "«потом разобраться». На демо План Б — реплей заранее записанного CSV."),
        ("Можно ли обмануть систему?",
         "Да, и это нормально для амплитудного метода: неподвижный человек, закутанный "
         "в одеяло, даст картину, близкую к «пусто». Система определяет активность, а не "
         "личность, и не является системой безопасности. Для сценариев ухода за "
         "пожилыми это не критично: нам важно «не двигается сутки», а не «кто именно»."),
    ]
    for q, a in qa4:
        p = doc.add_paragraph()
        run = p.add_run(f"{n}. {q}")
        run.bold = True
        run.font.size = Pt(11)
        p.paragraph_format.space_before = Pt(6)
        p.paragraph_format.space_after = Pt(2)
        p.paragraph_format.keep_with_next = True
        pa = doc.add_paragraph()
        pa.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        pa.add_run(a)
        pa.paragraph_format.left_indent = Cm(0.5)
        pa.paragraph_format.space_after = Pt(5)
        n += 1

    h2(doc, "8.5. Памятка команд и сценарий демо")
    para(doc, "Минимальный набор команд, который может понадобиться на демонстрации. "
              "Все запускаются из каталога ~/wifi-csi, в активированном окружении "
              "(.venv).")
    code(doc,
         "# 1. живой поток: 60 секунд пустой комнаты\n"
         "python src/serial_reader.py --port /dev/ttyUSB1 --baud 921600 \\\n"
         "    --out data/raw/probe_60s.csv --duration 60 --label none\n"
         "# 2. метрики потока и графики\n"
         "python src/analyze_week5.py --probe60 data/raw/probe_60s.csv \\\n"
         "    --move data/raw/probe_move.csv --out-dir results\n"
         "# 3. предсказание в реальном времени\n"
         "python src/realtime.py --port /dev/ttyUSB1 --fs 25 \\\n"
         "    --model results/rf_model.joblib\n"
         "# 4. реплей без железа (План Б)\n"
         "python src/realtime.py --replay data/raw/probe_move.csv --fs 25 \\\n"
         "    --model results/rf_model.joblib --speed 2")
    table(doc, ["Шаг демо", "Что показываем", "Резерв"], [
        ["1. Железо на столе", "две платы, антенны, кабель в разъёме UART",
         "фото стенда из docs/hardware_guide.md"],
        ["2. Живой поток", "строки CSI_DATA в терминале, целые, без обрывов",
         "запись экрана с потоком"],
        ["3. Частота", "analyze_week5.py: медиана интервалов, пакеты/с",
         "results/intervals.png"],
        ["4. Реакция на движение", "motion_test.png: дисперсия растёт на 10–20 с",
         "results/motion_test.png"],
        ["5. Классификация", "realtime.py печатает метку и уверенность",
         "replay того же CSV с --speed 2"],
        ["6. Итоги", "таблица метрик: 84,7 % честно, 45,4 % на новом человеке",
         "раздел 5 этой методички на экране"],
    ], [4.0, 7.6, 5.6], font_pt=9.5)

    hands(doc, "Три фразы, которые нельзя говорить", [
        "«Точность 99 %» — это синтетика или случайное деление по окнам. Честные числа: "
        "84,7 % на новой записи и 45,4 % на новом человеке.",
        "«99,82 пакета в секунду мы измерили на стенде» — это синтетический прогон "
        "analyze_week5.py, реальные замеры появятся после записи probe_60s.csv.",
        "«Работает на ESP32» — модель обучена и работает на ПК, на плате пока только "
        "прошивка, отдающая CSI. Развёртывание модели на плате — следующий этап.",
    ])

    para(doc, "Финальная мысль. Проект ценен не тем, что «нейросеть распознаёт "
              "движение», а тем, что все числа в нём проверяемы: у каждого — json-файл, "
              "у каждого эксперимента — скрипт, у каждого бага — воспроизведение. Если "
              "жюри спросит что-то, чего нет в этой шпаргалке, правильный ответ "
              "начинается со слов «у нас есть файл, где это видно» — и это лучшая "
              "позиция на защите.")

    return doc


# ---------------------------------------------------------------- проверки
def doc_text(doc: Document) -> str:
    parts = [p.text for p in doc.paragraphs]
    for t in doc.tables:
        for row in t.rows:
            for cell in row.cells:
                parts.append(cell.text)
    return "\n".join(parts)


def verify(doc: Document) -> None:
    text = doc_text(doc)
    missing = [tok for tok in REQUIRED_TOKENS if tok not in text]
    if missing:
        raise SystemExit(f"в документе нет обязательных фактов: {missing}")
    bad = [tok for tok in FORBIDDEN_TOKENS if tok in text]
    if bad:
        raise SystemExit(f"в документе найдены запрещённые слова: {bad}")
    if len(doc.paragraphs) < 120:
        raise SystemExit(f"параграфов {len(doc.paragraphs)}, нужно не меньше 120")
    if len(doc.tables) < 7:
        raise SystemExit(f"таблиц {len(doc.tables)}, нужно не меньше 7")
    if not any(p.style.name.startswith("Heading 1") for p in doc.paragraphs):
        raise SystemExit("нет заголовков первого уровня")


def find_ventoy() -> Path | None:
    base = Path("/run/media")
    user = Path.home().name
    for cand in sorted(base.glob(f"{user}/*")):
        if cand.name.lower() == "ventoy" and (cand / "проект").is_dir():
            return cand / "проект"
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description="сборка методички по проекту WiFi-CSI")
    ap.add_argument("--copy-ventoy", action="store_true",
                    help="скопировать готовый docx в <Ventoy>/проект/")
    args = ap.parse_args()

    doc = build()
    verify(doc)
    DOCX_PATH.parent.mkdir(parents=True, exist_ok=True)
    doc.save(DOCX_PATH)

    check = Document(DOCX_PATH)
    text = doc_text(check)
    print(f"готово: {DOCX_PATH} ({DOCX_PATH.stat().st_size} Б)")
    print(f"параграфов: {len(check.paragraphs)}, таблиц: {len(check.tables)}, "
          f"символов текста: {len(text)}")
    print("обязательные факты: все на месте; запрещённых слов нет")

    if args.copy_ventoy:
        target_dir = find_ventoy()
        if target_dir is None:
            print("Ventoy не смонтирован — копия не сделана")
            return 1
        target = target_dir / DOCX_NAME
        shutil.copyfile(DOCX_PATH, target)
        if target.stat().st_size != DOCX_PATH.stat().st_size:
            raise SystemExit("копия на Ventoy не совпала по размеру")
        print(f"копия: {target} ({target.stat().st_size} Б)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
