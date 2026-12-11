# -*- coding: utf-8 -*-
"""Сборка сценария выступления (.docx) к docs/wifi_csi_pitch_2026.pptx.

Текст — дословно авторский; скрипт только раскладывает его по слайдам,
выделяет ремарки курсивом и считает слова/минуты по факту.

    ~/wifi-csi/.venv/bin/python docs/build_speech_docx.py
"""

import sys
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

TITLE = "СЦЕНАРИЙ ВЫСТУПЛЕНИЯ"
SUBTITLE = "Wi-Fi CSI на ESP32-S3: приватное распознавание активности без камеры"
SPEAKER = ("Докладчик: Меркушев М. М., группа ПС-12, ПГТУ, Йошкар-Ола. "
           "Слайды: docs/wifi_csi_pitch_2026.pptx")
SLOT = "4,0 минуты"
WPM = 120  # защита перед жюри: нервы режут темп, считаем по 120, а не по 140

# --------------------------------------------------------------------- CONTENT
# ("note", текст) — ремарка: режиссёрская пометка, курсив
# ("say", текст)  — реплика: произносится вслух

SLIDES = [
    (1, "ПРОБЛЕМА", "0:00–0:45", [
        ("say", "Поднимите руку, кто готов поставить видеокамеру с интернетом "
                "у себя в спальне."),
        ("note", "ПАУЗА 2 с (спокойно обводишь взглядом жюри)"),
        ("say", "Никто. И это логично. Но когда дома один живёт пожилой человек, "
                "остаётся тупик: либо слежка, либо слепое пятно. Умные часы забывают "
                "надеть или зарядить. Мы убрали этот выбор."),
        ("note", "(поднимаешь на ладони две платы ESP32-S3)"),
        ("say", "Посмотрите на мою руку. Вот вся система. Две платы дешевле одной "
                "IP-камеры. Здесь физически нет оптики — видео невозможно ни слить, "
                "ни украсть. Платы ловят искажения обычного Wi-Fi, когда в комнате "
                "движется человек."),
        ("say", "Как две крошечные платы без камеры понимают, что именно он делает?"),
    ]),
    (2, "АРХИТЕКТУРА", "0:45–1:30", [
        ("say", "Всё держится на трёх цифрах."),
        ("note", "ПАУЗА"),
        ("say", "Первая — 100 пакетов в секунду. Передатчик шлёт импульсы по ESP-NOW, "
                "а приёмник снимает отклик радиоканала в реальном времени."),
        ("note", "ПАУЗА"),
        ("say", "Вторая — 128 поднесущих OFDM. Каждый пакет даёт детальный срез эфира. "
                "Мы сглаживаем шум и нарезаем поток на окна по одной секунде."),
        ("note", "ПАУЗА"),
        ("say", "Третья — 41 тысяча параметров. Это вся наша нейросеть 1D-CNN. Никаких "
                "видеокарт и облачных серверов: модель весит 168 килобайт — меньше "
                "одной фотографии в мессенджере."),
        ("say", "Но в инженерии цифры на слайде ничего не значат без живого экрана."),
    ]),
    (3, "ЖИВОЕ ДЕМО", "1:30–2:25", [
        ("note", "(Alt+Tab на заранее открытый браузер localhost:8765 в F11)"),
        ("say", "Переключаюсь на живой дашборд. Сейчас между платами никого нет. "
                "Радиолуч и сейсмограф внизу ровные — в эфире тишина. Теперь провожу "
                "рукой между платами."),
        ("note", "ПАУЗА 2 с (жест рукой через луч)"),
        ("say", "Спектр справа мгновенно вспыхивает яркой вертикальной полосой, индекс "
                "пробивает порог, статус меняется на «Движение». Убираю руку — тишина "
                "возвращается за секунду."),
        ("say", "Теперь включаю режим 1D-CNN. Система больше не просто ловит факт "
                "движения: она называет конкретное действие и в реальном времени "
                "пересчитывает вероятности по всем четырём классам. Если в комнате "
                "сменилась обстановка, фон перекалибруется одной кнопкой."),
        ("say", "Главный вопрос: насколько точно эта модель работает в реальных замерах?"),
    ]),
    (4, "РЕЗУЛЬТАТЫ", "2:25–3:10", [
        ("note", "(Alt+Tab обратно на презентацию, слайд 4)"),
        ("say", "Мы записали реальный датасет с наших плат по четырём действиям: покой, "
                "приседания, ходьба и взмахи руками. Чтобы полностью исключить утечку "
                "данных, мы не перемешивали перекрывающиеся окна. Тестом стал финальный "
                "отрезок каждой записи — модель сдавала экзамен строго на «будущем»."),
        ("note", "ПАУЗА"),
        ("say", "Результат: точность 75,7 процента и macro-F1 0,765. Покой система "
                "отделяет безошибочно. Матрица ошибок честно показывает и главную "
                "границу: ходьба и взмахи дают близкий профиль сигнала, что снимается "
                "расширением выборки и аугментацией."),
        ("say", "Но у вас наверняка остался один вопрос: зачем на столе стоит ноутбук?"),
    ]),
    (5, "EDGE AI", "3:10–4:00", [
        ("note", "ПАУЗА 2 с"),
        ("say", "Ноутбук не нужен."),
        ("say", "Мы уже перенесли нейросеть в чистый C99 и собрали прошивку csi_edge.bin "
                "под ESP32-S3 без единого предупреждения."),
        ("note", "ПАУЗА"),
        ("say", "После квантизации в int8 веса занимают 40,6 килобайта — в двести раз "
                "меньше восьми мегабайт PSRAM на плате. Оперативные буферы уложены "
                "в 75 килобайт без динамического выделения памяти, а на пяти реальных "
                "тестовых окнах предсказания совпали с PyTorch пять из пяти."),
        ("say", "Следующий шаг — компактный дисплей на плате для автономного датчика "
                "в розетку, а второй приёмник даст перекрёстный луч и базовую 2D-карту "
                "комнаты."),
        ("say", "Ни одной камеры в спальне. Весь приватный мониторинг умещается "
                "на ладони. Готов ответить на вопросы — и предлагаю кому-нибудь из жюри "
                "проверить наш радиолуч прямо сейчас."),
    ]),
]

# ------------------------------------------------------------------------ build

INK = RGBColor(0x0B, 0x3D, 0x6B)
NOTE = RGBColor(0x60, 0x60, 0x60)
RULE = "999999"


def para(doc, text="", size=14, bold=False, italic=False, align=None, indent=Cm(1.0),
         before=0, after=6, spacing=1.5, color=None, keep_with_next=False):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.first_line_indent = indent
    pf.space_before = Pt(before)
    pf.space_after = Pt(after)
    pf.line_spacing = spacing
    pf.keep_with_next = keep_with_next
    if align is not None:
        p.alignment = align
    if text:
        r = p.add_run(text)
        r.font.size = Pt(size)
        r.bold = bold
        r.italic = italic
        if color is not None:
            r.font.color.rgb = color
    return p


def rule(doc):
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(6)
    pPr = p._p.get_or_add_pPr()
    bdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "6")
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), RULE)
    bdr.append(bottom)
    pPr.append(bdr)


def footer_page_number(section):
    p = section.footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), "PAGE")
    p._p.append(fld)


def count_say():
    total = 0
    per = []
    for num, _, _, items in SLIDES:
        w = sum(len(t.split()) for kind, t in items if kind == "say")
        per.append((num, w))
        total += w
    return total, per


def build(out_path: Path):
    total, per = count_say()
    n_notes = sum(1 for _, _, _, items in SLIDES for kind, _ in items if kind == "note")
    minutes = total / float(WPM)

    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.left_margin, sec.right_margin = Cm(2.5), Cm(1.5)
    sec.top_margin, sec.bottom_margin = Cm(2.0), Cm(2.0)

    st = doc.styles["Normal"]
    st.font.name = "Times New Roman"
    st.font.size = Pt(14)
    st.element.rPr.rFonts.set(qn("w:eastAsia"), "Times New Roman")
    st.element.rPr.rFonts.set(qn("w:cs"), "Times New Roman")
    pf = st.paragraph_format
    pf.line_spacing = 1.5
    pf.space_after = Pt(6)
    pf.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    pf.first_line_indent = Cm(1.0)

    footer_page_number(sec)

    meta = (f"{len(SLIDES)} слайдов · целевой слот {SLOT} · {total} слов чистой речи "
            f"при темпе {WPM} слов в минуту = {f'{minutes:.2f}'.replace('.', ',')} мин "
            f"(с паузами и живым жестом ≈ {f'{minutes + 25/60:.1f}'.replace('.', ',')} мин)")
    para(doc, TITLE, size=16, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER,
         indent=Cm(0), after=4)
    para(doc, SUBTITLE, size=13, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER,
         indent=Cm(0), after=8)
    para(doc, meta, size=11, italic=True, align=WD_ALIGN_PARAGRAPH.CENTER,
         indent=Cm(0), after=2, color=NOTE, spacing=1.15)
    para(doc, SPEAKER, size=11, italic=True, align=WD_ALIGN_PARAGRAPH.CENTER,
         indent=Cm(0), after=4, color=NOTE, spacing=1.15)
    para(doc, f"Курсивом — ремарки ({n_notes} шт.): их не произносят, "
              f"они задают действие и паузу.",
         size=11, italic=False, align=WD_ALIGN_PARAGRAPH.CENTER,
         indent=Cm(0), after=10, color=NOTE, spacing=1.15)
    rule(doc)

    for num, rubric, slot, items in SLIDES:
        h = doc.add_paragraph()
        hpf = h.paragraph_format
        hpf.first_line_indent = Cm(0)
        hpf.space_before = Pt(16 if num > 1 else 4)
        hpf.space_after = Pt(8)
        hpf.keep_with_next = True
        hpf.line_spacing = 1.15
        h.alignment = WD_ALIGN_PARAGRAPH.LEFT
        rh = h.add_run(f"Слайд {num} · {rubric} · {slot}")
        rh.bold = True
        rh.font.size = Pt(15)
        rh.font.color.rgb = INK

        for kind, text in items:
            if kind == "note":
                p = para(doc, f"— {text}", size=12, italic=True, indent=Cm(0),
                         align=WD_ALIGN_PARAGRAPH.LEFT, before=2, after=8,
                         spacing=1.15, color=NOTE, keep_with_next=True)
                p.paragraph_format.left_indent = Cm(1.0)
            else:
                para(doc, text, color=RGBColor(0x20, 0x20, 0x20))

    # ---- тайминг
    th = doc.add_paragraph()
    th.paragraph_format.first_line_indent = Cm(0)
    th.paragraph_format.space_before = Pt(20)
    th.paragraph_format.space_after = Pt(10)
    th.paragraph_format.keep_with_next = True
    r = th.add_run("ТАЙМИНГ")
    r.bold = True
    r.font.size = Pt(15)
    r.font.color.rgb = INK

    tbl = doc.add_table(rows=1, cols=3)
    tbl.style = "Table Grid"
    hdr = ("Слайд", "Слот по часам", "Слов")
    for i, val in enumerate(hdr):
        cell = tbl.rows[0].cells[i]
        cell.text = ""
        rp = cell.paragraphs[0]
        rp.paragraph_format.first_line_indent = Cm(0)
        rp.paragraph_format.line_spacing = 1.0
        rp.paragraph_format.space_after = Pt(0)
        rr = rp.add_run(val)
        rr.bold = True
        rr.font.size = Pt(12)

    words_by_num = dict(per)
    for num, rubric, slot, _ in SLIDES:
        row = tbl.add_row()
        for i, val in enumerate((f"{num}. {rubric}", slot, str(words_by_num[num]))):
            cell = row.cells[i]
            cell.text = ""
            rp = cell.paragraphs[0]
            rp.paragraph_format.first_line_indent = Cm(0)
            rp.paragraph_format.line_spacing = 1.0
            rp.paragraph_format.space_after = Pt(0)
            if i == 0:
                rp.alignment = WD_ALIGN_PARAGRAPH.LEFT
            rr = rp.add_run(val)
            rr.font.size = Pt(12)

    row = tbl.add_row()
    for i, val in enumerate(("Итого", SLOT, str(total))):
        cell = row.cells[i]
        cell.text = ""
        rp = cell.paragraphs[0]
        rp.paragraph_format.first_line_indent = Cm(0)
        rp.paragraph_format.line_spacing = 1.0
        rp.paragraph_format.space_after = Pt(0)
        rr = rp.add_run(val)
        rr.bold = True
        rr.font.size = Pt(12)

    for w, c in zip((Cm(9.0), Cm(4.0), Cm(2.0)), tbl.columns):
        for cell in c.cells:
            if w == Cm(9.0):
                cell.width = w
    # ширины столбцов через tblGrid стабильнее, чем cell.width
    for i, w in enumerate((9.0, 4.0, 2.0)):
        for cell in tbl.columns[i].cells:
            cell.width = Cm(w)

    para(doc, "", after=4, indent=Cm(0))
    para(doc, "Паузы и жест на слайде 3 добавляют около 25 секунд. Сумма выходит примерно "
              "4,1 минуты — на восемь секунд больше слота. Чтобы уложиться в 4:00: снять "
              "абзац «Следующий шаг» на слайде 5 или последнюю фразу слайда 2 "
              "и первое предложение слайда 4.",
         size=11, italic=True, indent=Cm(0), color=NOTE, spacing=1.15)

    doc.save(str(out_path))
    print(f"saved: {out_path}")
    print(f"words(say)={total}  minutes@{WPM}={minutes:.2f}  notes={n_notes}")
    print("per slide:", per)


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(
        "/home/stingcorpse/Документы/generated/Сценарий_выступления_WiFi_CSI.docx")
    out.parent.mkdir(parents=True, exist_ok=True)
    build(out)
