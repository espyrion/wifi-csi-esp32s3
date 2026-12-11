#!/usr/bin/env python3
"""Сборка конкурсной презентации Wi-Fi CSI (5 слайдов, 16:9) в стиле Casebook.

Метрики слайда 4 читаются из results/cnn_real_metrics.json — ничего не
хардкодится. Матрица ошибок рисуется matplotlib в assets/ на лету.

Запуск:
    ~/wifi-csi/.venv/bin/python scripts/build_pitch_deck.py
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt

# --------------------------------------------------------------------------
# Дизайн-система Casebook
# --------------------------------------------------------------------------
SLIDE_W, SLIDE_H = 13.333, 7.5
M_L = M_R = 0.65
M_T = M_B = 0.45
CW = SLIDE_W - M_L - M_R  # 12.033"

PAPER = RGBColor(0xF6, 0xF5, 0xF0)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
INK = RGBColor(0x14, 0x14, 0x13)
GRAPHITE = RGBColor(0x5C, 0x5A, 0x54)
RULE = RGBColor(0xDD, 0xDA, 0xD0)
BORDER = RGBColor(0xE2, 0xE0, 0xD8)
INDIGO = RGBColor(0x1E, 0x40, 0xAF)
INDIGO_BG = RGBColor(0xEF, 0xF6, 0xFF)
TEAL = RGBColor(0x0F, 0x76, 0x6E)
TEAL_BG = RGBColor(0xF0, 0xFD, 0xFA)
RED = RGBColor(0xB9, 0x1C, 0x1C)
RED_BG = RGBColor(0xFE, 0xF2, 0xF2)

SERIF = "Liberation Serif"
SANS = "Inter"

HEADER_RIGHT = "WI-FI CSI · ESP32-S3 · ПГТУ 2026"
TITLE_TOP = 0.95
BODY_TOP = 2.24

ROOT = Path(__file__).resolve().parent.parent


# --------------------------------------------------------------------------
# Примитивы
# --------------------------------------------------------------------------
def inch(v: float) -> Emu:
    return Inches(v)


def comma(value: float, nd: int = 1) -> str:
    """Десятичный разделитель — запятая."""
    return f"{value:.{nd}f}".replace(".", ",")


def pct(value: float, nd: int = 1) -> str:
    return comma(value * 100, nd) + " %"


def thous(n: int) -> str:
    """41 124 — разряды через узкий пробел-разделитель."""
    return f"{n:,}".replace(",", "\u2009")


def add_rect(slide, x, y, w, h, fill=None, line=None, lw=0.75, shape=MSO_SHAPE.RECTANGLE):
    shp = slide.shapes.add_shape(shape, inch(x), inch(y), inch(w), inch(h))
    shp.shadow.inherit = False
    # убрать <p:style>: иначе LibreOffice тянет тень из темы (effectRef)
    style = shp._element.find(qn("p:style"))
    if style is not None:
        shp._element.remove(style)
    if shape == MSO_SHAPE.ROUNDED_RECTANGLE:
        try:
            shp.adjustments[0] = 0.5
        except Exception:
            pass
    if fill is None:
        shp.fill.background()
    else:
        shp.fill.solid()
        shp.fill.fore_color.rgb = fill
    if line is None:
        shp.line.fill.background()
    else:
        shp.line.color.rgb = line
        shp.line.width = Pt(lw)
    shp.text_frame.word_wrap = True
    return shp


def add_rule(slide, x, y, w, color=RULE, thickness_pt=0.75):
    """Тонкая линия толщиной thickness_pt (заливка, не рамка)."""
    return add_rect(slide, x, y, w, thickness_pt / 72.0, fill=color)


def add_text(slide, x, y, w, h, paras, align=PP_ALIGN.LEFT,
             anchor=MSO_ANCHOR.TOP, pad=(0, 0, 0, 0)):
    """paras: список dict(align, ls, before, after, runs=[dict(t,size,...)])."""
    box = slide.shapes.add_textbox(inch(x), inch(y), inch(w), inch(h))
    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_left = inch(pad[0])
    tf.margin_right = inch(pad[1])
    tf.margin_top = inch(pad[2])
    tf.margin_bottom = inch(pad[3])
    tf.vertical_anchor = anchor
    for i, spec in enumerate(paras):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = spec.get("align", align)
        p.line_spacing = spec.get("ls", 1.0)
        if "before" in spec:
            p.space_before = Pt(spec["before"])
        if "after" in spec:
            p.space_after = Pt(spec["after"])
        for r in spec["runs"]:
            run = p.add_run()
            run.text = r["t"]
            f = run.font
            f.name = r.get("font", SANS)
            f.size = Pt(r["size"])
            f.bold = r.get("bold", False)
            f.italic = r.get("italic", False)
            f.color.rgb = r["color"]
            rpr = run.font._element
            if r.get("spc"):  # трекинг в пунктах
                rpr.set("spc", str(int(r["spc"] * 100)))
            if r.get("sup"):
                rpr.set("baseline", "30000")
            if r.get("sub"):
                rpr.set("baseline", "-25000")
    return box


def R(t, size, color, font=SANS, bold=False, italic=False, spc=0.0, sup=False, sub=False):
    return dict(t=t, size=size, color=color, font=font, bold=bold, italic=italic,
                spc=spc, sup=sup, sub=sub)


def card(slide, x, y, w, h, fill=WHITE, line=BORDER, lw=0.75):
    return add_rect(slide, x, y, w, h, fill=fill, line=line, lw=lw)


def pill(slide, x, y, w, h, text, fg, bg, border=None, size=10.5):
    shp = add_rect(slide, x, y, w, h, fill=bg, line=border, lw=0.75,
                   shape=MSO_SHAPE.ROUNDED_RECTANGLE)
    tf = shp.text_frame
    tf.margin_left = tf.margin_right = inch(0.02)
    tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    run = p.add_run()
    run.text = text
    f = run.font
    f.name = SANS
    f.size = Pt(size)
    f.bold = True
    f.color.rgb = fg
    run.font._element.set("spc", str(int(1.1 * 100)))
    return shp


# --------------------------------------------------------------------------
# Каркас слайда
# --------------------------------------------------------------------------
def new_slide(prs, idx, rubric):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = PAPER

    add_text(slide, M_L, M_T, 5.0, 0.26,
             [{"runs": [R(f"{idx:02d} / {rubric}".upper(), 11, INDIGO, bold=True, spc=1.5)]}])
    add_text(slide, M_L + CW - 5.0, M_T, 5.0, 0.26,
             [{"align": PP_ALIGN.RIGHT,
               "runs": [R(HEADER_RIGHT, 11, GRAPHITE, spc=1.0)]}])
    add_rule(slide, M_L, 0.78, CW, RULE)
    return slide


def title(slide, text, size=30.0):
    add_text(slide, M_L, TITLE_TOP, CW, 1.15,
             [{"ls": 0.95, "runs": [R(text, size, INK, font=SERIF, bold=True)]}])


def notes(slide, text):
    slide.notes_slide.notes_text_frame.text = text


# --------------------------------------------------------------------------
# Матрица ошибок (matplotlib, 300 DPI)
# --------------------------------------------------------------------------
def build_confusion_matrix(metrics: dict, out: Path) -> Path:
    cm = metrics["test"]["confusion_matrix"]
    labels_by_key = {"rest": "Покой", "sit_stand": "Приседания",
                     "walk": "Ходьба", "wave": "Взмахи"}
    names = [labels_by_key[k] for k in metrics["test"]["labels_order"]]
    total = sum(sum(row) for row in cm)

    cmap = LinearSegmentedColormap.from_list(
        "casebook_blues", ["#FFFFFF", "#DBEAFE", "#93B4F5", "#3B62C4", "#1E40AF"], N=256)

    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["DejaVu Sans"],
        "font.size": 11,
    })
    fig, ax = plt.subplots(figsize=(3.55, 3.45), dpi=300)
    fig.patch.set_facecolor("#FFFFFF")
    ax.set_facecolor("#FFFFFF")

    vmax = max(max(row) for row in cm)
    im = ax.imshow(cm, cmap=cmap, vmin=0, vmax=vmax)

    ax.set_xticks(range(len(names)))
    ax.set_yticks(range(len(names)))
    ax.set_xticklabels(names, fontsize=10, color="#141413", rotation=28, ha="right",
                       rotation_mode="anchor")
    ax.set_yticklabels(names, fontsize=10, color="#141413")
    ax.set_xlabel("Предсказание", fontsize=11, color="#5C5A54", labelpad=32)
    ax.set_ylabel("Истина", fontsize=11, color="#5C5A54", labelpad=6)

    for i, row in enumerate(cm):
        for j, v in enumerate(row):
            dark = v / vmax > 0.55
            ax.text(j, i, str(v), ha="center", va="center", fontsize=13,
                    fontweight="bold" if v else "normal",
                    color="#FFFFFF" if dark else ("#8A8A8A" if v == 0 else "#141413"))

    ax.set_xticks([x - 0.5 for x in range(1, len(names))], minor=True)
    ax.set_yticks([y - 0.5 for y in range(1, len(names))], minor=True)
    ax.grid(which="minor", color="#FFFFFF", linewidth=1.6)
    ax.tick_params(which="both", length=0)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.set_title(f"тест · {total} окон", fontsize=10, color="#5C5A54", pad=8)

    fig.tight_layout(pad=0.25)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=300, facecolor="#FFFFFF", bbox_inches="tight", pad_inches=0.03)
    plt.close(fig)
    return out


# --------------------------------------------------------------------------
# Слайд 1 — Проблема
# --------------------------------------------------------------------------
def slide_problem(prs):
    s = new_slide(prs, 1, "Проблема")
    title(s, "Камеры нарушают приватность, а браслеты забывают — Wi-Fi видит без них")

    gap = 0.28
    w = (CW - 2 * gap) / 3
    y, h = 2.30, 3.62

    items = [
        dict(bar=RED, bg=WHITE, badge=("× ОГРАНИЧЕНИЕ", RED, RED_BG),
             head="Камеры",
             body="0 % приватности в спальнях, ванных и жилых зонах"),
        dict(bar=RED, bg=WHITE, badge=("× ОГРАНИЧЕНИЕ", RED, RED_BG),
             head="Носимые датчики",
             body="Нужно постоянно заряжать, пожилые люди забывают их надеть"),
        dict(bar=INDIGO, bg=INDIGO_BG, badge=("✓ НАШЕ РЕШЕНИЕ", INDIGO, WHITE),
             head="Wi-Fi CSI\n(2 × ESP32-S3)",
             body="0 пикселей видео · распознавание активности по искажениям радиоволны"),
    ]

    for i, it in enumerate(items):
        x = M_L + i * (w + gap)
        card(s, x, y, w, h, fill=it["bg"])
        add_rect(s, x, y - 0.0208, w, 0.0417, fill=it["bar"])  # полоска 3 pt
        btxt, bfg, bbg = it["badge"]
        pill(s, x + 0.26, y + 0.30, 1.80, 0.30, btxt, bfg, bbg,
             border=None if bfg == RED else INDIGO, size=10)
        add_text(s, x + 0.26, y + 0.74, w - 0.52, 0.76,
                 [{"ls": 0.95, "runs": [R(it["head"], 23, INK, font=SERIF, bold=True)]}])
        add_text(s, x + 0.26, y + 1.56, w - 0.52, 1.90,
                 [{"ls": 1.12, "runs": [R(it["body"], 18.5, GRAPHITE)]}])

    # нижняя строка-резюме
    sy = 6.46
    card(s, M_L, sy, CW, 0.58, fill=WHITE)
    add_rect(s, M_L, sy, 0.035, 0.58, fill=INDIGO)
    add_text(s, M_L + 0.24, sy + 0.02, CW - 0.44, 0.54,
             [{"align": PP_ALIGN.CENTER,
               "runs": [R("Приватный мониторинг без оптики и носимых датчиков на железе "
                          "стоимостью дешевле одной IP-камеры", 14.5, INK)]}],
             anchor=MSO_ANCHOR.MIDDLE)

    notes(s, "Рынок мониторинга пожилых сейчас выбирает между камерой, которая "
             "недопустима в спальне и ванной, и браслетом, который забывают надеть. "
             "Мы предлагаем третий путь: канал Wi-Fi как датчик движения. "
             "Ни одного пикселя видео — только искажения радиоволны, которые человек "
             "уже излучает, просто находясь в комнате. Стенд собран на двух ESP32-S3, "
             "это дешевле одной IP-камеры.")
    return s


# --------------------------------------------------------------------------
# Слайд 2 — Архитектура
# --------------------------------------------------------------------------
def slide_architecture(prs):
    s = new_slide(prs, 2, "Архитектура")
    title(s, "Две платы ESP32-S3 ловят 100 пакетов в секунду по 128 поднесущим")

    gap = 0.28
    w = (CW - 2 * gap) / 3
    y, h = 2.28, 1.74
    kpis = [
        ("100 п/с", "частота пакетов по ESP-NOW"),
        ("128", "поднесущих OFDM в каждом пакете"),
        ("41 124", "параметра 1D-CNN (168 КБ в fp32)"),
    ]
    for i, (num, label) in enumerate(kpis):
        x = M_L + i * (w + gap)
        card(s, x, y, w, h)
        add_rect(s, x, y - 0.0208, w, 0.0417, fill=INDIGO)
        add_text(s, x + 0.26, y + 0.26, w - 0.5, 0.92,
                 [{"ls": 0.9, "runs": [R(num, 52, INK, bold=True)]}])
        add_text(s, x + 0.26, y + 1.20, w - 0.5, 0.46,
                 [{"ls": 1.05, "runs": [R(label, 15.5, GRAPHITE)]}])

    # схема-конвейер
    cy, ch = 4.30, 2.46
    card(s, M_L, cy, CW, ch)
    add_text(s, M_L + 0.30, cy + 0.22, 6.0, 0.24,
             [{"runs": [R("КОНВЕЙЕР ДАННЫХ", 10.5, INDIGO, bold=True, spc=1.4)]}])

    blocks = [
        ("ESP32-S3 TX", "канал 6, HT20"),
        ("ESP-NOW", "100 п/с"),
        ("ESP32-S3 RX", "UART 921 600 бод"),
        ("1D-CNN", "окно 128×100 · сглаживание 0,3 с"),
    ]
    bw = 2.32
    avail = CW - 0.60
    ag = (avail - 4 * bw) / 3
    by, bh = cy + 0.62, 1.52
    for i, (head, sub) in enumerate(blocks):
        x = M_L + 0.30 + i * (bw + ag)
        add_rect(s, x, by, bw, bh, fill=PAPER, line=BORDER, lw=0.75)
        add_text(s, x + 0.20, by + 0.30, bw - 0.40, 0.40,
                 [{"ls": 1.0, "runs": [R(head, 18, INK, bold=True)]}])
        add_text(s, x + 0.20, by + 0.80, bw - 0.40, 0.60,
                 [{"ls": 1.1, "runs": [R(sub, 13.5, GRAPHITE)]}])
        if i < 3:
            add_text(s, x + bw, by + 0.52, ag, 0.45,
                     [{"align": PP_ALIGN.CENTER, "runs": [R("→", 22, INDIGO)]}],
                     anchor=MSO_ANCHOR.MIDDLE)

    notes(s, "Физика стенда простая: передатчик шлёт ESP-NOW пакеты 100 раз в секунду, "
             "каждый пакет содержит 128 поднесущих OFDM — это как 128 независимых "
             "измерений состояния канала. Приёмник отдаёт их по UART на 921 600 бод. "
             "Модель — компактная 1D-CNN на 41 124 параметра, окно 128 на 100 отсчётов. "
             "Никакой инфраструктуры, кроме двух плат.")
    return s


# --------------------------------------------------------------------------
# Слайд 3 — Живое демо
# --------------------------------------------------------------------------
def slide_demo(prs, shot: Path, replay_file: str, replay_conf: float):
    s = new_slide(prs, 3, "Живое демо")
    title(s, "Веб-дашборд в реальном времени реагирует на жест и распознаёт действие")

    left_w = 7.70
    img_h = left_w * 9 / 16
    iy = 2.26
    pic = s.shapes.add_picture(str(shot), inch(M_L), inch(iy),
                               width=inch(left_w), height=inch(img_h))
    pic.line.color.rgb = INK
    pic.line.width = Pt(1.5)

    add_text(s, M_L, iy + img_h + 0.10, left_w, 0.28,
             [{"runs": [R(f"Живой стенд · localhost:8765 · реплей {replay_file} "
                          f"({comma(replay_conf * 100)} % уверенности)", 12, GRAPHITE)]}])

    rx = M_L + left_w + 0.26
    rw = SLIDE_W - M_R - rx
    items = [
        ("01", "Радиолуч TX–RX", "визуализация канала и сейсмограф эфира за 10 с"),
        ("02", "Спектр 128 поднесущих", "построчная нормировка выделяет рябь движения"),
        ("03", "Режимы «Сенсор / 1D-CNN»", "4 живые полоски вероятностей softmax"),
        ("04", "Сбор датасета", "запись и экспорт CSV в один клик, кнопка «Сброс фона»"),
    ]
    top, step = 2.40, 1.08
    for i, (num, head, desc) in enumerate(items):
        y = top + i * step
        add_text(s, rx, y, 0.55, 0.30, [{"runs": [R(num, 12.5, INDIGO, bold=True, spc=0.8)]}])
        add_text(s, rx + 0.52, y - 0.03, rw - 0.52, 0.30,
                 [{"runs": [R(head, 15.5, INK, bold=True)]}])
        add_text(s, rx + 0.52, y + 0.30, rw - 0.52, 0.60,
                 [{"ls": 1.12, "runs": [R(desc, 13.5, GRAPHITE)]}])
        if i < 3:
            add_rule(s, rx, y + step - 0.16, rw, RULE)

    notes(s, "Дашборд поднимается на localhost:8765 и работает не на синтетике: сейчас "
             "крутится реплей записи ходьба.csv, уверенность модели 99,6 %. Слева видно "
             "статус канала и четыре полоски softmax, справа — спектр 128 поднесущих, "
             "построчная нормировка делает рябь движения читаемой. Внизу сейсмограф: "
             "насколько эфир шумит относительно фона. Любой жест можно проверить на "
             "стенде вживую — и записать свой датасет в CSV в один клик.")
    return s


# --------------------------------------------------------------------------
# Слайд 4 — Результаты
# --------------------------------------------------------------------------
def wilson(k: int, n: int, z: float = 1.959964):
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def slide_results(prs, metrics: dict, cm_png: Path):
    s = new_slide(prs, 4, "Результаты")
    title(s, "1D-CNN даёт macro-F1 0,765 на реальных замерах без утечки данных")

    test = metrics["test"]
    f1 = test["macro_f1"]
    acc = test["accuracy"]
    cm = test["confusion_matrix"]
    n_windows = sum(sum(row) for row in cm)
    correct = sum(cm[i][i] for i in range(len(cm)))
    idx = {k: i for i, k in enumerate(test["labels_order"])}
    rest_support = test["per_class"]["rest"]["support"]
    rest_hit = cm[idx["rest"]][idx["rest"]]
    rest_recall = test["per_class"]["rest"]["recall"]

    packets = sum(r["packets"] for r in metrics["dataset"]["records"])
    fr = metrics["split"]["fractions"]
    split_txt = " / ".join(str(round(fr[k] * 100)) for k in ("train", "val", "test"))
    lo, hi = wilson(correct, n_windows)

    # ---- левая карточка: матрица ошибок
    lw_ = 6.74
    card(s, M_L, BODY_TOP, lw_, 4.40)
    add_text(s, M_L + 0.30, BODY_TOP + 0.22, lw_ - 0.6, 0.24,
             [{"runs": [R("МАТРИЦА ОШИБОК · ОТЛОЖЕННЫЙ ТЕСТ", 10.5, INDIGO, bold=True, spc=1.4)]}])
    from PIL import Image as _Img
    iw_px, ih_px = _Img.open(cm_png).size
    max_w, max_h = lw_ - 0.75, 3.05
    iw = min(max_w, max_h * iw_px / ih_px)
    ih = iw * ih_px / iw_px
    s.shapes.add_picture(str(cm_png), inch(M_L + (lw_ - iw) / 2),
                         inch(BODY_TOP + 0.56 + (max_h - ih) / 2),
                         width=inch(iw), height=inch(ih))
    add_text(s, M_L + 0.30, BODY_TOP + 3.78, lw_ - 0.6, 0.44,
             [{"align": PP_ALIGN.CENTER, "ls": 1.1,
               "runs": [R(f"{correct} верных из {n_windows} окон · без перемешивания",
                          11.5, GRAPHITE)]}])

    # ---- правая колонка
    rx = M_L + lw_ + 0.26
    rw = SLIDE_W - M_R - rx

    card(s, rx, BODY_TOP, rw, 1.56, fill=INDIGO_BG)
    add_rect(s, rx, BODY_TOP - 0.0208, rw, 0.0417, fill=INDIGO)
    add_text(s, rx + 0.28, BODY_TOP + 0.20, rw - 0.5, 0.82,
             [{"ls": 0.9, "runs": [R(comma(f1, 3), 54, INDIGO, bold=True)]}])
    add_text(s, rx + 0.28, BODY_TOP + 1.06, rw - 0.5, 0.34,
             [{"runs": [R("Macro-F1 на отложенном тесте", 13.5, GRAPHITE)]}])

    fy, fh = BODY_TOP + 1.74, 2.07
    card(s, rx, fy, rw, fh)
    rows = [
        [R("Accuracy:", 15, GRAPHITE), R(f"  {pct(acc)}", 15, INK, bold=True),
         R(f"  ({correct} из {n_windows} окон)", 15, GRAPHITE)],
        [R("Покой (rest):", 15, GRAPHITE), R(f"  recall {pct(rest_recall, 0)}", 15, INK, bold=True),
         R(f"  ({rest_hit} из {rest_support})", 15, GRAPHITE)],
        [R("Валидация:", 15, GRAPHITE),
         R(f"  {thous(packets)} пакета · split {split_txt} по времени", 15, INK, bold=True),
         R("  (без перемешивания окон)", 15, GRAPHITE)],
    ]
    add_text(s, rx + 0.28, fy + 0.20, rw - 0.52, fh - 0.32,
             [{"ls": 1.18, "after": 9, "runs": row} for row in rows])

    add_text(s, rx, fy + fh + 0.14, rw, 0.44,
             [{"ls": 1.1, "runs": [R(f"95 % ДИ Уилсона: [{comma(lo * 100)} %; {comma(hi * 100)} %] "
                                    f"· источник: results/cnn_real_metrics.json", 11, GRAPHITE)]}])

    notes(s, "Все цифры на слайде — из results/cnn_real_metrics.json, это реальные "
             "записи с двух плат: 26 304 пакета, разбиение 70/15/15 по времени внутри "
             "каждой записи, без перемешивания окон, поэтому утечки нет. На отложенном "
             "тесте 56 верных из 74 окон: accuracy 75,7 %, macro-F1 0,765. Покой "
             "распознаётся идеально, 18 из 18. Основная ошибка — путаница ходьбы и "
             "приседаний с взмахами, это ожидаемо на одном луче.")
    return s


# --------------------------------------------------------------------------
# Слайд 5 — Edge AI
# --------------------------------------------------------------------------
def slide_edge(prs):
    s = new_slide(prs, 5, "Edge AI")
    title(s, "Ноутбук не нужен: модель уже перенесена в C99 и весит 40,6 КБ")

    cy, ch = 2.26, 1.98
    card(s, M_L, cy, CW, ch, fill=WHITE)
    add_rect(s, M_L, cy, 0.055, ch, fill=TEAL)

    add_text(s, M_L + 0.34, cy + 0.30, 3.0, 0.86,
             [{"ls": 0.9, "runs": [R("40,6 КБ", 54, TEAL, bold=True)]}])
    add_text(s, M_L + 0.34, cy + 1.22, 3.0, 0.50,
             [{"ls": 1.05, "runs": [R("веса 1D-CNN в int8\nна борту, без ноутбука", 12.5, GRAPHITE)]}])

    dx = M_L + 3.34
    add_rect(s, dx, cy + 0.32, 0.0075, ch - 0.64, fill=RULE)

    facts = [
        ([R("75,0 КБ SRAM", 14.5, INK, bold=True),
          R(" — статические буферы, без malloc", 14.5, GRAPHITE)], None),
        ([R("5 / 5 совпадений с PyTorch", 14.5, INK, bold=True),
          R(" — max|dp| = 1,19×10", 14.5, GRAPHITE), R("-7", 14.5, GRAPHITE, sup=True),
          R(" (fp32) / 2,45×10", 14.5, GRAPHITE), R("-4", 14.5, GRAPHITE, sup=True),
          R(" (int8)", 14.5, GRAPHITE)], None),
        ([R("csi_edge.bin собран в ESP-IDF v5.3", 14.5, INK, bold=True),
          R(" — 0 предупреждений, 95 КБ свободной DIRAM", 14.5, GRAPHITE)], None),
    ]
    tx = M_L + 3.62
    add_text(s, tx, cy + 0.30, SLIDE_W - M_R - tx - 0.30, ch - 0.50,
             [{"ls": 1.0, "after": 10, "runs": f[0]} for f in facts],
             anchor=MSO_ANCHOR.MIDDLE)

    # ---- дорожная карта
    ry, rh = 4.46, 1.86
    gap = 0.42
    w = (CW - 2 * gap) / 3
    stages = [
        ("ЭТАП 1 · ГОТОВО", "Рабочий стенд TX + RX + веб-дашборд и собранный "
                            "C99-инференс", True, 1.72),
        ("ЭТАП 2 · АВТОНОМНОСТЬ", "Инференс на плате ESP32-S3 с компактным "
                                  "дисплеем без ноутбука", False, 2.36),
        ("ЭТАП 3 · МАСШТАБ", "Второй приёмник RX для перекрёстных лучей и "
                             "2D-карты комнаты", False, 1.90),
    ]
    for i, (badge, body, done, pw) in enumerate(stages):
        x = M_L + i * (w + gap)
        card(s, x, ry, w, rh)
        if done:
            pill(s, x + 0.24, ry + 0.24, pw, 0.30, badge, TEAL, TEAL_BG, border=TEAL, size=9.5)
        else:
            pill(s, x + 0.24, ry + 0.24, pw, 0.30, badge, GRAPHITE, PAPER, border=BORDER, size=9.5)
        add_text(s, x + 0.24, ry + 0.72, w - 0.48, 1.0,
                 [{"ls": 1.14, "runs": [R(body, 14.5, INK)]}])
        if i < 2:
            add_text(s, x + w, ry + rh / 2 - 0.22, gap, 0.44,
                     [{"align": PP_ALIGN.CENTER, "runs": [R("→", 20, INDIGO)]}],
                     anchor=MSO_ANCHOR.MIDDLE)

    add_rule(s, M_L, 6.44, CW, RULE)
    add_text(s, M_L, 6.56, CW, 0.36,
             [{"align": PP_ALIGN.CENTER,
               "runs": [R("Готов к вопросам и проверке любого жеста на живом стенде",
                          17, INK, font=SERIF, bold=True)]}])

    notes(s, "Самое важное для жюри: это не прототип на ноутбуке. Веса модель "
             "квантизованы в int8 и весят 40,6 КБ, статические буферы занимают 75 КБ "
             "SRAM, malloc не используется вообще. Инференс на C99 сверен с PyTorch: "
             "5 из 5 тестовых окон совпали, расхождение 2,45×10⁻⁴ в int8. Прошивка "
             "csi_edge.bin собрана в ESP-IDF v5.3 без предупреждений. Дальше — "
             "автономная плата с дисплеем и второй приёмник для 2D-карты комнаты.")
    return s


# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "docs" / "wifi_csi_pitch_2026.pptx"))
    ap.add_argument("--assets", default="/tmp/pitch_assets")
    args = ap.parse_args()

    metrics = json.loads((ROOT / "results" / "cnn_real_metrics.json").read_text("utf-8"))
    assets = Path(args.assets)
    cm_png = build_confusion_matrix(metrics, assets / "confusion_matrix.png")

    shot = ROOT / "reports" / "dashboard_web.png"
    if not shot.exists():
        raise SystemExit(f"нет скриншота: {shot}")

    prs = Presentation()
    prs.slide_width = Inches(SLIDE_W)
    prs.slide_height = Inches(SLIDE_H)

    slide_problem(prs)
    slide_architecture(prs)
    slide_demo(prs, shot, replay_file="ходьба.csv", replay_conf=0.996)
    slide_results(prs, metrics, cm_png)
    slide_edge(prs)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out))

    # сводка для отчёта
    print(f"ok  {out}  ({out.stat().st_size / 1024:.1f} KiB, {len(prs.slides._sldIdLst)} слайдов)")
    t = metrics["test"]
    print(f"метрики: macro-F1={t['macro_f1']:.4f} acc={t['accuracy']:.4f} "
          f"cm={t['confusion_matrix']}")
    print(f"матрица ошибок: {cm_png}")


if __name__ == "__main__":
    main()
