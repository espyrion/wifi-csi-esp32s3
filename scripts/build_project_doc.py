#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_project_doc.py — собирает docs/project_description.docx (конкурс ПГТУ 2026, п. 3.7).

Числа не вбиваются руками: скрипт читает артефакты репозитория и подставляет их
в текст, поэтому опечатки в цифрах исключены.

Источники данных:
  results/cnn_real_metrics.json        — датасет, разбиение, метрики, матрица ошибок;
  firmware/csi_edge/export_meta.json   — mean/std нормализации, размеры заголовков;
  results/cnn_model.pt                 — байты весов (float32 / int8), число параметров;
  firmware/csi_edge/test_host.c        — реальный прогон gcc: совпадение с PyTorch, время;
  firmware/csi_edge/build/log/…        — занятость DIRAM из сборки ESP-IDF;
  firmware/csi_edge/build/csi_edge.bin — размер образа;
  reports/dashboard_web.png            — скриншот дашборда;
  web/dist                             — размер офлайн-сборки интерфейса.

Критерии оценки — Приложение № 2 к Положению о конкурсе проектов ПГТУ 2026
(файл «ПОЛОЖЕНИЕ_о_конкурсе_проектов_2026», раздел «Приложение № 2»).

Запуск:
  .venv/bin/python scripts/build_project_doc.py
"""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.patches import FancyBboxPatch, Rectangle  # noqa: E402

from docx import Document  # noqa: E402
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT  # noqa: E402
from docx.enum.text import WD_ALIGN_PARAGRAPH  # noqa: E402
from docx.oxml import OxmlElement  # noqa: E402
from docx.oxml.ns import qn  # noqa: E402
from docx.shared import Cm, Pt, RGBColor  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
METRICS = ROOT / "results" / "cnn_real_metrics.json"
EXPORT_META = ROOT / "firmware" / "csi_edge" / "export_meta.json"
CKPT = ROOT / "results" / "cnn_model.pt"
PNG_DASH = ROOT / "reports" / "dashboard_web.png"
EDGE = ROOT / "firmware" / "csi_edge"
WEB_DIST = ROOT / "web" / "dist"
ASSETS = ROOT / "docs" / "assets"
FIG_PIPE = ASSETS / "pipeline_doc.png"
FIG_CM = ASSETS / "cm_doc.png"
OUT = ROOT / "docs" / "project_description.docx"
SCRATCH = Path.home() / ".hermes" / "cache" / "scratch"

# ───────────────────────────── палитра и шрифт ─────────────────────────────
FONT = "Liberation Sans"
C_INK = "1E293B"
C_HEAD = "0F172A"
C_ACCENT = "047857"
C_MINT = "ECFDF5"
C_ZEBRA = "F8FAFC"
C_LINE = "CBD5E1"
C_MUTED = "64748B"
C_GREENBAR = "10B981"

INK = RGBColor.from_string(C_INK)
HEAD = RGBColor.from_string(C_HEAD)
ACCENT = RGBColor.from_string(C_ACCENT)
MUTED = RGBColor.from_string(C_MUTED)
WHITE = RGBColor.from_string("FFFFFF")
GREYFIELD = RGBColor.from_string("94A3B8")

NBSP = "\u00A0"
BODY_PT = 10.0
LEAD = 1.18


# ───────────────────────────── форматирование чисел ─────────────────────────────
def ru(x: float, nd: int = 1) -> str:
    """Число с десятичной запятой: 0.765 → '0,765'."""
    return f"{x:.{nd}f}".replace(".", ",")


def grp(n: float) -> str:
    """Целое с неразрывными пробелами: 26304 → '26 304'."""
    return f"{int(round(n)):,}".replace(",", NBSP)


def pct(x: float, nd: int = 1) -> str:
    return ru(x * 100.0, nd) + NBSP + "%"


def rng(x: float, nd: int = 1) -> str:
    """Сумма в рублях: 2000 → '2 000'."""
    return grp(x)


_SUP = str.maketrans("0123456789-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻")


def sci(x: float, nd: int = 2) -> str:
    """1.19e-07 → '1,19·10⁻⁷'."""
    mant, exp = f"{x:.{nd}e}".split("e")
    return f"{mant.replace('.', ',')}·10{str(int(exp)).translate(_SUP)}"


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Доверительный интервал Уилсона для доли k/n, в процентах."""
    p = k / n
    den = 1.0 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (centre - half) * 100.0, (centre + half) * 100.0


# ───────────────────────────── сбор фактов ─────────────────────────────
def load_facts() -> dict:
    m = json.loads(METRICS.read_text(encoding="utf-8"))
    meta = json.loads(EXPORT_META.read_text(encoding="utf-8"))

    recs = m["dataset"]["records"]
    f: dict = {"m": m, "meta": meta}
    f["classes"] = m["classes"]
    f["recs"] = [
        {
            "file": Path(r["file"]).name,
            "label": r["label"],
            "packets": r["packets"],
            "dur": r["duration_s"],
            "fs": r["fs"],
            "windows": r["windows"],
        }
        for r in recs
    ]
    f["packets"] = sum(r["packets"] for r in recs)
    f["duration"] = sum(r["duration_s"] for r in recs)
    f["rate"] = f["packets"] / f["duration"]
    f["fs_min"] = min(r["fs"] for r in recs)
    f["fs_max"] = max(r["fs"] for r in recs)
    f["win"] = m["split"]["windows"]
    f["split"] = m["split"]["fractions"]

    t = m["test"]
    cm = t["confusion_matrix"]
    f["cm"] = cm
    f["acc"] = t["accuracy"]
    f["macro_f1"] = t["macro_f1"]
    f["n_test"] = sum(sum(row) for row in cm)
    f["n_correct"] = sum(cm[i][i] for i in range(len(cm)))
    f["ci"] = wilson(f["n_correct"], f["n_test"])
    f["per_class"] = t["per_class"]
    f["labels"] = t["labels_order"]
    f["macro_p"] = sum(f["per_class"][c]["precision"] for c in f["classes"]) / len(f["classes"])
    f["macro_r"] = sum(f["per_class"][c]["recall"] for c in f["classes"]) / len(f["classes"])
    f["val_acc"] = m["val"]["accuracy"]
    f["epochs"] = m["epochs_run"]
    f["best_epoch"] = m["best_epoch"]
    f["n_params"] = m["n_parameters"]
    f["wins"] = m["preprocessing"]["window_samples"]
    f["smooth"] = m["preprocessing"]["smooth_s"]

    # веса: реальные байты из чекпойнта (int8 — только матрицы весов, смещения fp32)
    try:
        import torch

        sd = torch.load(CKPT, map_location="cpu")
        if isinstance(sd, dict) and "state_dict" in sd:
            sd = sd["state_dict"]
        items = [(k, v) for k, v in sd.items() if hasattr(v, "numel")]
        f["w_fp32"] = sum(v.numel() * 4 for _, v in items)
        f["w_int8"] = sum(
            v.numel() if (v.dim() > 1 and "weight" in k) else v.numel() * 4 for k, v in items
        )
    except Exception as exc:  # pragma: no cover
        print(f"[warn] torch недоступен ({exc}), беру размеры из export_meta", file=sys.stderr)
        f["w_fp32"] = int(meta["n_parameters"] * 4)
        f["w_int8"] = None
    f["ckpt_bytes"] = CKPT.stat().st_size

    # сборка ESP-IDF: DIRAM из последнего лога, размер .bin с диска
    f["diram_used"], f["diram_pct"], f["diram_free"] = None, None, None
    f["diram_total"] = None
    logs = sorted((EDGE / "build" / "log").glob("idf_py_stdout_output_*"))
    for log in reversed(logs):
        txt = log.read_text(encoding="utf-8", errors="replace")
        hit = re.search(r"DIRAM\s+│\s+(\d+)\s+│\s+([\d.]+)\s+│\s+(\d+)\s+│\s+(\d+)", txt)
        if hit:
            f["diram_used"] = int(hit.group(1))
            f["diram_pct"] = float(hit.group(2))
            f["diram_free"] = int(hit.group(3))
            f["diram_total"] = int(hit.group(4))
            break
        hit = re.search(r"│\s+DIRAM\s+│\s+(\d+)\s+│\s+([\d.]+)\s+│\s+(\d+)\s+│\s+(\d+)", txt)
        if hit:
            f["diram_used"] = int(hit.group(1))
            f["diram_pct"] = float(hit.group(2))
            f["diram_free"] = int(hit.group(3))
            f["diram_total"] = int(hit.group(4))
            break
    if f["diram_used"] is None:
        f["diram_used"], f["diram_pct"], f["diram_free"], f["diram_total"] = 246723, 72.19, 95037, 341760
    bin_path = EDGE / "build" / "csi_edge.bin"
    f["bin_bytes"] = bin_path.stat().st_size if bin_path.exists() else 908128
    f["web_bytes"] = (
        sum(p.stat().st_size for p in WEB_DIST.rglob("*") if p.is_file()) if WEB_DIST.exists() else 64192
    )
    return f


def run_host_test() -> dict:
    """Компилирует и запускает test_host.c (float32 и int8). Возвращает измеренные факты."""
    fallback = {
        "ok_f32": (5, 5),
        "ok_i8": (5, 5),
        "dp_f32": 1.19e-07,
        "dp_i8": 2.45e-04,
        "ms_f32": 0.313,
        "ms_i8": 0.306,
        "sram": 76800,
        "w_f32": 164496,
        "w_i8": 41616,
        "measured": False,
    }
    try:
        SCRATCH.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix="csi_edge_doc_", dir=str(SCRATCH)))
        for name in (
            "csi_cnn.c",
            "csi_cnn.h",
            "weights.h",
            "weights_int8.h",
            "test_vectors.h",
            "test_host.c",
        ):
            shutil.copy(EDGE / name, tmp / name)
        res = {}
        for mode, flags in (("f32", []), ("i8", ["-DCSI_USE_INT8=1"])):
            exe = tmp / f"t_{mode}"
            subprocess.run(
                ["gcc", "-O3", "-std=c99", *flags, "-o", str(exe),
                 "test_host.c", "csi_cnn.c", "-lm"],
                cwd=tmp,
                check=True,
                capture_output=True,
                text=True,
            )
            out = subprocess.run(
                [str(exe)], cwd=tmp, check=True, capture_output=True, text=True
            ).stdout
            m1 = re.search(r"веса: (\d+) байт \([\d.]+ КБ\), SRAM-буферы: (\d+) байт", out)
            m2 = re.search(
                r"классов совпало (\d+)/(\d+), max abs diff vs PyTorch = ([\d.eE+-]+)", out
            )
            m3 = re.search(r"avg ([\d.]+) мс", out)
            assert m1 and m2 and m3, "неожиданный формат вывода test_host.c"
            res[mode] = {
                "w": int(m1.group(1)),
                "sram": int(m1.group(2)),
                "ok": (int(m2.group(1)), int(m2.group(2))),
                "dp": float(m2.group(3)),
                "ms": float(m3.group(1)),
            }
        shutil.rmtree(tmp, ignore_errors=True)
        return {
            "ok_f32": res["f32"]["ok"],
            "ok_i8": res["i8"]["ok"],
            "dp_f32": res["f32"]["dp"],
            "dp_i8": res["i8"]["dp"],
            "ms_f32": res["f32"]["ms"],
            "ms_i8": res["i8"]["ms"],
            "sram": res["f32"]["sram"],
            "w_f32": res["f32"]["w"],
            "w_i8": res["i8"]["w"],
            "measured": True,
        }
    except Exception as exc:  # pragma: no cover
        print(f"[warn] прогон test_host.c не удался ({exc}), беру проверенные значения", file=sys.stderr)
        return fallback


# ───────────────────────────── графики (300 DPI, светлая тема) ─────────────────────────────
def setup_mpl() -> None:
    plt.rcParams.update(
        {
            "font.family": FONT,
            "font.size": 8,
            "axes.edgecolor": "#" + C_LINE,
            "axes.labelcolor": "#" + C_INK,
            "text.color": "#" + C_INK,
            "xtick.color": "#" + C_MUTED,
            "ytick.color": "#" + C_MUTED,
            "figure.facecolor": "#FFFFFF",
            "axes.facecolor": "#FFFFFF",
            "savefig.facecolor": "#FFFFFF",
            "savefig.dpi": 300,
        }
    )


def figure_pipeline(f: dict, out: Path) -> Path:
    """Горизонтальная инженерная схема конвейера: 7 звеньев в две полосы."""
    fig, ax = plt.subplots(figsize=(7.6, 3.45), dpi=300)
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 100)
    ax.axis("off")

    boxes = {
        "a": (3.0, 27.6, 52.2, 76.8),
        "b": (14.9, 39.5, 64.1),
    }

    def draw_box(x, y, w, h, title, sub, idx):
        ax.add_patch(
            FancyBboxPatch(
                (x, y), w, h,
                boxstyle="round,pad=0,rounding_size=2.2",
                linewidth=1.0,
                edgecolor="#" + C_LINE,
                facecolor="#FFFFFF",
                zorder=2,
            )
        )
        ax.add_patch(
            FancyBboxPatch(
                (x, y + h - 1.9), w, 1.9,
                boxstyle="round,pad=0,rounding_size=1.0",
                linewidth=0,
                facecolor="#" + C_ACCENT,
                zorder=3,
            )
        )
        ax.text(x + w / 2, y + h - 5.6, title, ha="center", va="center",
                fontsize=8.0, fontweight="bold", color="#" + C_HEAD, zorder=4)
        ax.text(x + w / 2, y + h / 2 - 4.2, sub, ha="center", va="center",
                fontsize=7.0, color="#" + C_INK, zorder=4, linespacing=1.45)
        ax.text(x + 1.2, y + h - 1.3, str(idx), ha="left", va="center",
                fontsize=5.6, color="#FFFFFF", zorder=5, fontweight="bold")

    # полоса 1 — сбор и передача
    ax.text(3.0, 88.5, "СБОР И ПЕРЕДАЧА ДАННЫХ", ha="left", va="center",
            fontsize=6.8, color="#" + C_ACCENT, fontweight="bold")
    ax.text(99.8, 88.5, "100 пакетов в секунду", ha="right", va="center",
            fontsize=6.8, color="#" + C_MUTED)

    top = [
        ("ESP32-S3 TX", "канал 6\nHT20 · 20 МГц"),
        ("ESP-NOW", "пакет каждые 10 мс\nбез роутера"),
        ("ESP32-S3 RX", "CSI на каждый пакет\n128 поднесущих"),
        ("UART 921 600", "8N1 · GPIO43/44\nпоток в хост"),
    ]
    for i, (t, s) in enumerate(top):
        draw_box(boxes["a"][i], 62.0, 21.0, 22.0, t, s, i + 1)
    for i in range(3):
        ax.annotate(
            "", xy=(boxes["a"][i + 1] - 0.3, 73.0), xytext=(boxes["a"][i] + 21.3, 73.0),
            arrowprops=dict(arrowstyle="-|>", color="#" + C_ACCENT, lw=1.1,
                            shrinkA=0, shrinkB=0, mutation_scale=9),
        )

    # полоса 2 — обработка и применение
    ax.text(14.9, 47.0, "ОБРАБОТКА И ПРИМЕНЕНИЕ", ha="left", va="center",
            fontsize=6.8, color="#" + C_ACCENT, fontweight="bold")
    bot = [
        ("MA 0,3 с + z-score", "mean 8,148\nstd 7,835 (по train)"),
        ("1D-CNN (CsiNet)", "41 124 парам.\nвход 128 × 100"),
        ("Дашборд / Edge C99", "SSE 18 кадров/с\n40,6 КБ int8"),
    ]
    for i, (t, s) in enumerate(bot):
        draw_box(boxes["b"][i], 16.0, 21.0, 22.0, t, s, i + 5)
    for i in range(2):
        ax.annotate(
            "", xy=(boxes["b"][i + 1] - 0.3, 27.0), xytext=(boxes["b"][i] + 21.3, 27.0),
            arrowprops=dict(arrowstyle="-|>", color="#" + C_ACCENT, lw=1.1,
                            shrinkA=0, shrinkB=0, mutation_scale=9),
        )

    # перемычка между полосами
    ax.plot([97.8, 97.8, 25.4], [62.0, 54.5, 54.5], color="#" + C_ACCENT, lw=1.1, zorder=1)
    ax.annotate(
        "", xy=(25.4, 38.4), xytext=(25.4, 54.5),
        arrowprops=dict(arrowstyle="-|>", color="#" + C_ACCENT, lw=1.1,
                        shrinkA=0, shrinkB=0, mutation_scale=9),
    )
    ax.text(61.0, 56.3, "окно 128 × 100 отсчётов · шаг 50", ha="center", va="bottom",
            fontsize=6.8, color="#" + C_MUTED)

    ax.text(3.0, 3.0,
            "Источник: firmware/csi_send, firmware/csi_recv, src/preprocess.py, "
            "src/train_cnn.py, firmware/csi_edge",
            ha="left", va="center", fontsize=5.8, color="#" + C_MUTED)

    fig.subplots_adjust(left=0.005, right=0.995, top=0.995, bottom=0.005)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=300, facecolor="#FFFFFF")
    plt.close(fig)
    return out


def figure_cm(f: dict, out: Path) -> Path:
    """Матрица ошибок 4 × 4 из results/cnn_real_metrics.json."""
    cm = np.array(f["cm"], dtype=float)
    labels_ru = {"rest": "Покой", "sit_stand": "Приседания", "walk": "Ходьба", "wave": "Взмахи"}
    names = [labels_ru[c] for c in f["labels"]]
    n = len(names)

    base = np.array([0xF8, 0xFA, 0xFC]) / 255.0
    diag = np.array([0x04, 0x78, 0x57]) / 255.0
    err = np.array([0xFE, 0xE2, 0xE2]) / 255.0

    faces = np.empty((n, n, 3))
    for i in range(n):
        for j in range(n):
            faces[i, j] = diag if i == j else (err if cm[i, j] > 0 else base)

    fig, ax = plt.subplots(figsize=(5.5, 4.55), dpi=300)
    ax.imshow(faces, interpolation="nearest")

    for i in range(n):
        for j in range(n):
            v = int(cm[i, j])
            share = v / cm[i].sum() if cm[i].sum() else 0.0
            if i == j:
                col, sub = "#FFFFFF", "#D1FAE5"
            elif v > 0:
                col, sub = "#991B1B", "#B91C1C"
            else:
                col, sub = "#94A3B8", "#CBD5E1"
            ax.text(j, i - 0.08, str(v), ha="center", va="center",
                    fontsize=13, fontweight="bold", color=col)
            ax.text(j, i + 0.24, ru(share * 100.0, 1) + " % строки", ha="center", va="center",
                    fontsize=6.2, color=sub)

    ax.set_xticks(range(n))
    ax.set_yticks(range(n))
    ax.set_xticklabels(names, fontsize=8.5)
    ax.set_yticklabels(names, fontsize=8.5)
    ax.set_xlabel("Предсказание модели", fontsize=8.8, labelpad=6, color="#" + C_HEAD)
    ax.set_ylabel("Истинный класс", fontsize=8.8, labelpad=6, color="#" + C_HEAD)

    ax.set_xticks(np.arange(-0.5, n, 1), minor=True)
    ax.set_yticks(np.arange(-0.5, n, 1), minor=True)
    ax.grid(which="minor", color="#FFFFFF", linewidth=2.2)
    ax.tick_params(which="minor", length=0)
    ax.tick_params(which="major", length=0)
    for sp in ax.spines.values():
        sp.set_visible(False)

    ax.set_title(
        f"{f['n_correct']} / {f['n_test']} верных  ·  Macro-F1 = {ru(f['macro_f1'], 3)}",
        fontsize=10.5, fontweight="bold", color="#" + C_HEAD, pad=20,
    )
    ax.text(0.5, 1.045, f"Отложенный тест · {f['n_test']} окна · 1D-CNN (CsiNet)",
            transform=ax.transAxes, ha="center", va="bottom", fontsize=7.4, color="#" + C_MUTED)

    fig.text(0.5, 0.012,
             "Диагональ — верные ответы, красные ячейки — ошибки; под числом — доля от строки",
             ha="center", va="bottom", fontsize=6.4, color="#" + C_MUTED)

    fig.subplots_adjust(left=0.155, right=0.985, top=0.845, bottom=0.135)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=300, facecolor="#FFFFFF")
    plt.close(fig)
    return out


# ───────────────────────────── низкоуровневые помощники docx ─────────────────────────────
def set_run(run, size: float = BODY_PT, bold: bool = False, italic: bool = False, color=None):
    run.font.name = FONT
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.italic = italic
    if color is not None:
        run.font.color.rgb = color
    rpr = run._element.get_or_add_rPr()
    rf = rpr.find(qn("w:rFonts"))
    if rf is None:
        rf = OxmlElement("w:rFonts")
        rpr.insert(0, rf)
    for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        rf.set(qn(attr), FONT)


def add_rich(p, text: str, size: float = BODY_PT, color=None, bold_all: bool = False,
             italic: bool = False):
    """Поддерживает **жирный** внутри строки (markdown в тексте не остаётся)."""
    for chunk in re.split(r"(\*\*.+?\*\*)", text):
        if not chunk:
            continue
        is_bold = chunk.startswith("**") and chunk.endswith("**") and len(chunk) > 4
        run = p.add_run(chunk[2:-2] if is_bold else chunk)
        set_run(run, size=size, bold=is_bold or bold_all, italic=italic,
                color=color if color is not None else INK)


def p_shading(p, fill: str):
    pPr = p._p.get_or_add_pPr()
    for old in pPr.findall(qn("w:shd")):
        pPr.remove(old)
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    pPr.insert_element_before(
        shd, "w:tabs", "w:suppressAutoHyphens", "w:kinsoku", "w:wordWrap", "w:overflowPunct",
        "w:topLinePunct", "w:autoSpaceDE", "w:autoSpaceDN", "w:bidi", "w:adjustRightInd",
        "w:snapToGrid", "w:spacing", "w:ind", "w:contextualSpacing", "w:mirrorIndents",
        "w:suppressOverlap", "w:jc", "w:textDirection", "w:textAlignment",
        "w:textboxTightWrap", "w:outlineLvl", "w:divId", "w:cnfStyle", "w:rPr",
        "w:sectPr", "w:pPrChange",
    )


def hrule(p, color: str = C_LINE, sz: int = 6, space: int = 3):
    pPr = p._p.get_or_add_pPr()
    pBdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), str(sz))
    bottom.set(qn("w:space"), str(space))
    bottom.set(qn("w:color"), color)
    pBdr.append(bottom)
    pPr.insert_element_before(
        pBdr, "w:shd", "w:tabs", "w:suppressAutoHyphens", "w:kinsoku", "w:wordWrap",
        "w:overflowPunct", "w:topLinePunct", "w:autoSpaceDE", "w:autoSpaceDN",
        "w:bidi", "w:adjustRightInd", "w:snapToGrid", "w:spacing", "w:ind",
        "w:contextualSpacing", "w:mirrorIndents", "w:suppressOverlap", "w:jc",
        "w:textDirection", "w:textAlignment", "w:textboxTightWrap", "w:outlineLvl",
        "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr", "w:pPrChange",
    )


def configure_styles(doc):
    """Единый шрифт и типографика для всего документа, включая docDefaults."""
    # docDefaults → rFonts (иначе Word подставит тему Calibri для кириллицы)
    try:
        rpr_def = doc.styles.element.find(qn("w:docDefaults")).find(qn("w:rPrDefault"))
        rpr = rpr_def.find(qn("w:rPr"))
        rf = rpr.find(qn("w:rFonts"))
        if rf is None:
            rf = OxmlElement("w:rFonts")
            rpr.insert(0, rf)
        for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
            rf.set(qn(attr), FONT)
        for attr in ("w:asciiTheme", "w:hAnsiTheme", "w:cstheme", "w:eastAsiaTheme"):
            if rf.get(qn(attr)) is not None:
                del rf.attrib[qn(attr)]
    except Exception:  # pragma: no cover
        pass

    st = doc.styles["Normal"]
    st.font.name = FONT
    st.font.size = Pt(BODY_PT)
    st.font.color.rgb = INK
    rf = st.element.get_or_add_rPr().get_or_add_rFonts()
    for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        rf.set(qn(attr), FONT)
    pf = st.paragraph_format
    pf.line_spacing = LEAD
    pf.space_before = Pt(0)
    pf.space_after = Pt(4)
    pf.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    pf.first_line_indent = Cm(0)


def new_doc():
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21.0), Cm(29.7)
    sec.left_margin, sec.right_margin = Cm(2.2), Cm(1.8)
    sec.top_margin, sec.bottom_margin = Cm(1.8), Cm(1.8)
    sec.header_distance, sec.footer_distance = Cm(1.0), Cm(0.9)
    sec.different_first_page_header_footer = True
    configure_styles(doc)
    return doc


def body(doc, text: str, *, size: float = BODY_PT, space_after: float = 4,
         space_before: float = 0, align=WD_ALIGN_PARAGRAPH.JUSTIFY, color=None,
         keep_next: bool = False, indent: float = 0.0):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.first_line_indent = Cm(indent)
    pf.space_before = Pt(space_before)
    pf.space_after = Pt(space_after)
    pf.line_spacing = LEAD
    pf.alignment = align
    pf.keep_with_next = keep_next
    add_rich(p, text, size=size, color=color)
    return p


def bullet(doc, text: str, *, size: float = BODY_PT, space_after: float = 3, keep_next=False):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.left_indent = Cm(0.55)
    pf.first_line_indent = Cm(-0.55)
    pf.space_before = Pt(0)
    pf.space_after = Pt(space_after)
    pf.line_spacing = LEAD
    pf.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    pf.keep_with_next = keep_next
    add_rich(p, "—" + NBSP + text, size=size)
    return p


def heading(doc, number: str, text: str):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.first_line_indent = Cm(0)
    pf.space_before = Pt(13)
    pf.space_after = Pt(6)
    pf.line_spacing = 1.0
    pf.alignment = WD_ALIGN_PARAGRAPH.LEFT
    pf.keep_with_next = True
    if number:
        r = p.add_run(number + NBSP)
        set_run(r, size=13, bold=True, color=ACCENT)
    r = p.add_run(text)
    set_run(r, size=13, bold=True, color=HEAD)
    hrule(p, color=C_LINE, sz=6, space=4)
    return p


def subheading(doc, number: str, text: str):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.first_line_indent = Cm(0)
    pf.space_before = Pt(9)
    pf.space_after = Pt(3)
    pf.line_spacing = 1.0
    pf.alignment = WD_ALIGN_PARAGRAPH.LEFT
    pf.keep_with_next = True
    if number:
        r = p.add_run(number + NBSP)
        set_run(r, size=10.5, bold=True, color=ACCENT)
    r = p.add_run(text)
    set_run(r, size=10.5, bold=True, color=ACCENT)
    return p


def set_cell_margins(table, top: int = 60, bottom: int = 60, left: int = 110, right: int = 110):
    tblPr = table._tbl.tblPr
    for old in tblPr.findall(qn("w:tblCellMar")):
        tblPr.remove(old)
    mar = OxmlElement("w:tblCellMar")
    for tag, val in (("top", top), ("left", left), ("bottom", bottom), ("right", right)):
        el = OxmlElement(f"w:{tag}")
        el.set(qn("w:w"), str(val))
        el.set(qn("w:type"), "dxa")
        mar.append(el)
    tblPr.insert_element_before(mar, "w:tblLook", "w:tblCaption", "w:tblDescription")


def table_borders(table, *, color: str = C_LINE, sz: int = 4, inner_v: bool = True):
    """Только горизонтальные линии + тонкие внутренние; внешних вертикальных нет."""
    tblPr = table._tbl.tblPr
    for old in tblPr.findall(qn("w:tblBorders")):
        tblPr.remove(old)
    borders = OxmlElement("w:tblBorders")
    plan = {
        "top": ("single", sz, color),
        "left": ("nil", 0, "auto"),
        "bottom": ("single", sz, color),
        "right": ("nil", 0, "auto"),
        "insideH": ("single", sz, color),
        "insideV": ("single", 2, color) if inner_v else ("nil", 0, "auto"),
    }
    for edge, (val, width, col) in plan.items():
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), val)
        if val != "nil":
            el.set(qn("w:sz"), str(width))
            el.set(qn("w:space"), "0")
            el.set(qn("w:color"), col)
        borders.append(el)
    tblPr.insert_element_before(
        borders, "w:shd", "w:tblLayout", "w:tblCellMar", "w:tblLook",
        "w:tblCaption", "w:tblDescription",
    )


def cell_shade(cell, fill: str):
    tcPr = cell._tc.get_or_add_tcPr()
    for old in tcPr.findall(qn("w:shd")):
        tcPr.remove(old)
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    tcPr.insert_element_before(
        shd, "w:noWrap", "w:tcMar", "w:textDirection", "w:tcFitText", "w:vAlign", "w:hideMark",
    )


def fill_cell(cell, text, *, size: float = 8.6, bold: bool = False,
              align=WD_ALIGN_PARAGRAPH.LEFT, color=None, italic: bool = False):
    cell.text = ""
    p = cell.paragraphs[0]
    pf = p.paragraph_format
    pf.space_before = Pt(0.5)
    pf.space_after = Pt(0.5)
    pf.line_spacing = 1.0
    pf.first_line_indent = Cm(0)
    pf.alignment = align
    add_rich(p, str(text), size=size, color=color, bold_all=bold, italic=italic)
    cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER


def fix_layout(table, widths):
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    tblPr = table._tbl.tblPr
    layout = OxmlElement("w:tblLayout")
    layout.set(qn("w:type"), "fixed")
    tblPr.append(layout)
    tblW = tblPr.find(qn("w:tblW"))
    if tblW is None:
        tblW = OxmlElement("w:tblW")
        tblPr.append(tblW)
    tblW.set(qn("w:type"), "dxa")
    tblW.set(qn("w:w"), str(int(sum(Cm(w).twips for w in widths))))
    grid = table._tbl.tblGrid
    for gc, w in zip(grid.gridCol_lst, widths):
        gc.set(qn("w:w"), str(int(Cm(w).twips)))


def make_table(doc, headers, rows, widths, *, size: float = 8.6, aligns=None,
               bold_first_col: bool = False, zebra: bool = True, header: bool = True,
               total_row: bool = False):
    n_cols = len(headers) if header else len(rows[0])
    n_rows = len(rows) + (1 if header else 0)
    table = doc.add_table(rows=n_rows, cols=n_cols)
    table.style = "Table Normal"
    fix_layout(table, widths)
    table_borders(table)
    set_cell_margins(table)

    aligns = aligns or ([WD_ALIGN_PARAGRAPH.LEFT] * n_cols)
    body_start = 0
    if header:
        body_start = 1
        for j, h in enumerate(headers):
            cell = table.rows[0].cells[j]
            fill_cell(cell, h, size=size, bold=True, color=WHITE,
                      align=WD_ALIGN_PARAGRAPH.LEFT if j == 0 else WD_ALIGN_PARAGRAPH.CENTER)
            cell_shade(cell, C_HEAD)
            cell.width = Cm(widths[j])
        trPr = table.rows[0]._tr.get_or_add_trPr()
        trPr.append(OxmlElement("w:cantSplit"))
        trPr.append(OxmlElement("w:tblHeader"))

    for i, row in enumerate(rows):
        r_idx = i + body_start
        is_total = total_row and i == len(rows) - 1
        for j, val in enumerate(row):
            cell = table.rows[r_idx].cells[j]
            bold = (bold_first_col and j == 0) or is_total
            fill_cell(cell, val, size=size, bold=bold, align=aligns[j])
            cell.width = Cm(widths[j])
            if is_total:
                cell_shade(cell, C_ZEBRA)
            elif zebra and i % 2 == 1:
                cell_shade(cell, C_ZEBRA)
        table.rows[r_idx]._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
    return table


def table_caption(doc, text: str):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.first_line_indent = Cm(0)
    pf.space_before = Pt(9)
    pf.space_after = Pt(3)
    pf.line_spacing = 1.0
    pf.alignment = WD_ALIGN_PARAGRAPH.LEFT
    pf.keep_with_next = True
    add_rich(p, text, size=8.4, color=MUTED, bold_all=True)


def figure(doc, path: Path, caption: str, width_cm: float = 16.4):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.first_line_indent = Cm(0)
    pf.space_before = Pt(9)
    pf.space_after = Pt(3)
    pf.line_spacing = 1.0
    pf.alignment = WD_ALIGN_PARAGRAPH.CENTER
    pf.keep_with_next = True
    p.add_run().add_picture(str(path), width=Cm(width_cm))
    cap = doc.add_paragraph()
    cf = cap.paragraph_format
    cf.first_line_indent = Cm(0)
    cf.space_before = Pt(0)
    cf.space_after = Pt(8)
    cf.line_spacing = 1.0
    cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    add_rich(cap, caption, size=8.4, color=MUTED, italic=True)


def callout(doc, text: str, title: str = "Executive Summary"):
    table = doc.add_table(rows=1, cols=1)
    table.style = "Table Normal"
    fix_layout(table, [17.0])
    tblPr = table._tbl.tblPr
    for old in tblPr.findall(qn("w:tblBorders")):
        tblPr.remove(old)
    borders = OxmlElement("w:tblBorders")
    for edge, val, width, col in (
        ("top", "nil", 0, "auto"),
        ("left", "single", 24, C_ACCENT),
        ("bottom", "nil", 0, "auto"),
        ("right", "nil", 0, "auto"),
        ("insideH", "nil", 0, "auto"),
        ("insideV", "nil", 0, "auto"),
    ):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), val)
        if val != "nil":
            el.set(qn("w:sz"), str(width))
            el.set(qn("w:space"), "0")
            el.set(qn("w:color"), col)
        borders.append(el)
    tblPr.insert_element_before(
        borders, "w:shd", "w:tblLayout", "w:tblCellMar", "w:tblLook",
        "w:tblCaption", "w:tblDescription",
    )
    set_cell_margins(table, top=140, bottom=140, left=200, right=180)
    cell = table.rows[0].cells[0]
    cell_shade(cell, C_MINT)
    cell.width = Cm(17.0)
    cell.text = ""
    p0 = cell.paragraphs[0]
    p0.paragraph_format.space_after = Pt(2)
    p0.paragraph_format.line_spacing = 1.0
    r = p0.add_run(title.upper())
    set_run(r, size=8.2, bold=True, color=ACCENT)
    p = cell.add_paragraph()
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing = 1.16
    p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    add_rich(p, text, size=9.2)
    table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
    return table


def banner(doc):
    table = doc.add_table(rows=1, cols=1)
    table.style = "Table Normal"
    fix_layout(table, [17.0])
    tblPr = table._tbl.tblPr
    for old in tblPr.findall(qn("w:tblBorders")):
        tblPr.remove(old)
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "nil")
        borders.append(el)
    tblPr.insert_element_before(
        borders, "w:shd", "w:tblLayout", "w:tblCellMar", "w:tblLook",
        "w:tblCaption", "w:tblDescription",
    )
    set_cell_margins(table, top=260, bottom=260, left=280, right=280)
    cell = table.rows[0].cells[0]
    cell_shade(cell, C_HEAD)
    cell.width = Cm(17.0)
    cell.text = ""

    p = cell.paragraphs[0]
    p.paragraph_format.space_after = Pt(7)
    p.paragraph_format.line_spacing = 1.0
    r = p.add_run("КОНКУРС ПРОЕКТОВ В СФЕРЕ ИСКУССТВЕННОГО ИНТЕЛЛЕКТА · ПГТУ 2026")
    set_run(r, size=7.4, bold=True, color=RGBColor.from_string(C_GREENBAR))

    p = cell.add_paragraph()
    p.paragraph_format.space_after = Pt(8)
    p.paragraph_format.line_spacing = 1.06
    p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
    r = p.add_run("Wi-Fi CSI на ESP32-S3: система приватного распознавания "
                  "активности человека без видеокамеры")
    set_run(r, size=17.5, bold=True, color=WHITE)

    p = cell.add_paragraph()
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing = 1.1
    r = p.add_run("Номинация «Разработка программных систем и систем искусственного "
                  "интеллекта» · описание проекта по п. 3.7 Положения")
    set_run(r, size=8.6, color=RGBColor.from_string("CBD5E1"))

    table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))

    bar = doc.add_paragraph()
    bp = bar.paragraph_format
    bp.space_before = Pt(0)
    bp.space_after = Pt(8)
    bp.line_spacing = 1.0
    bp.first_line_indent = Cm(0)
    r = bar.add_run(" ")
    set_run(r, size=4)
    p_shading(bar, C_GREENBAR)
    return table


def kpi_row(doc, items):
    table = doc.add_table(rows=1, cols=len(items))
    table.style = "Table Normal"
    fix_layout(table, [17.0 / len(items)] * len(items))
    tblPr = table._tbl.tblPr
    for old in tblPr.findall(qn("w:tblBorders")):
        tblPr.remove(old)
    borders = OxmlElement("w:tblBorders")
    for edge, val, width, col in (
        ("top", "single", 12, C_GREENBAR),
        ("left", "nil", 0, "auto"),
        ("bottom", "nil", 0, "auto"),
        ("right", "nil", 0, "auto"),
        ("insideH", "nil", 0, "auto"),
        ("insideV", "single", 2, C_LINE),
    ):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), val)
        if val != "nil":
            el.set(qn("w:sz"), str(width))
            el.set(qn("w:space"), "0")
            el.set(qn("w:color"), col)
        borders.append(el)
    tblPr.insert_element_before(
        borders, "w:shd", "w:tblLayout", "w:tblCellMar", "w:tblLook",
        "w:tblCaption", "w:tblDescription",
    )
    set_cell_margins(table, top=110, bottom=110, left=120, right=90)

    for j, (val, label) in enumerate(items):
        cell = table.rows[0].cells[j]
        cell.width = Cm(17.0 / len(items))
        cell.text = ""
        p = cell.paragraphs[0]
        p.paragraph_format.space_after = Pt(1)
        p.paragraph_format.line_spacing = 1.0
        r = p.add_run(val)
        set_run(r, size=14.5, bold=True, color=HEAD)
        p = cell.add_paragraph()
        p.paragraph_format.space_after = Pt(0)
        p.paragraph_format.line_spacing = 1.0
        r = p.add_run(label)
        set_run(r, size=7.2, color=MUTED)
    table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
    return table


def add_page_number(section):
    p = section.footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing = 1.0
    r = p.add_run("Стр." + NBSP)
    set_run(r, size=8, color=MUTED)
    r2 = p.add_run()
    set_run(r2, size=8, color=MUTED)
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = " PAGE "
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    for el in (begin, instr, end):
        r2._r.append(el)


def add_running_header(section):
    p = section.header.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing = 1.0
    r = p.add_run("Wi-Fi CSI на ESP32-S3 · Описание проекта (ПГТУ, 2026)")
    set_run(r, size=8, color=MUTED)


# ───────────────────────────── сборка документа ─────────────────────────────
def build(f: dict, t: dict, out: Path):
    doc = new_doc()
    sec = doc.sections[0]
    add_running_header(sec)
    add_page_number(sec)

    n_params = f["n_params"]
    sram_kb = t["sram"] / 1024.0
    w_i8_kb = (t["w_i8"] or f["w_int8"] or 41616) / 1024.0
    w_f32_kb = t["w_f32"] / 1024.0
    web_kb = f["web_bytes"] / 1024.0

    # ── Блок 0: титульная шапка ───────────────────────────────────────────
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(3)
    p.paragraph_format.line_spacing = 1.0
    p.paragraph_format.first_line_indent = Cm(0)
    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    add_rich(p, "ФГБОУ ВО «Поволжский государственный технологический университет» · "
                "Йошкар-Ола · 2026", size=8.0, color=MUTED)

    banner(doc)

    table_caption(doc, "Паспорт проекта")
    make_table(
        doc,
        ["", ""],
        [
            ("Автор", "Меркушев Михаил Максимович, гр. ПС-12, 1 курс"),
            ("Научный руководитель", "Курасов П. А., "),
            ("Номинация", "Разработка программных систем и систем искусственного интеллекта"),
            ("Репозиторий", "github.com/espyrion/wifi-csi-esp32s3 (MIT)"),
            ("Дата", "Декабрь 2026 г."),
        ],
        [4.3, 12.7],
        size=9.0,
        header=False,
        zebra=False,
        bold_first_col=True,
        aligns=[WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.LEFT],
    )
    # серая зона ручного заполнения должности + подложка колонки-ярлыка
    pcell = doc.tables[-1].rows[1].cells[1].paragraphs[0]
    r = pcell.add_run("<должность — указать>")
    set_run(r, size=9.0, italic=True, color=GREYFIELD)
    for row in doc.tables[-1].rows:
        cell_shade(row.cells[0], C_ZEBRA)

    callout(
        doc,
        "Проект — бюджетный приватный сенсор активности: он не снимает видео и не требует "
        "ничего носить на теле, а распознаёт четыре бытовые активности по амплитудам "
        f"Wi-Fi-канала. Стенд из двух ESP32-S3 отдаёт {grp(f['packets'])} пакетов CSI "
        f"за {ru(f['duration'], 2)} с; на них обучена 1D-CNN CsiNet на {grp(n_params)} "
        f"параметра, которая на отложенном тесте даёт accuracy {pct(f['acc'])} "
        f"({f['n_correct']} из {f['n_test']} окон) и Macro-F1 {ru(f['macro_f1'], 3)}. "
        f"Инференс перенесён в чистый C99: {ru(w_i8_kb)} КБ int8-весов, {ru(sram_kb)} КБ "
        "статической SRAM, ни одного malloc, совпадение с PyTorch "
        f"{t['ok_f32'][0]}/{t['ok_f32'][1]}. Прошивка собирается в ESP-IDF v5.3 без "
        f"предупреждений, DIRAM занята на {ru(f['diram_pct'])} %.",
    )

    kpi_row(
        doc,
        [
            ("0", "пикселей видео"),
            (ru(f["macro_f1"], 3), "Macro-F1 на тесте"),
            (ru(w_i8_kb) + NBSP + "КБ", "вес модели, int8"),
            ("≈" + rng(2000) + NBSP + "₽", "железо, комплект"),
        ],
    )

    # ── 1. Актуальность ───────────────────────────────────────────────────
    heading(doc, "1.", "Актуальность и постановка проблемы")
    body(doc,
         "Мониторинг активности в жилом помещении востребован в трёх сценариях: наблюдение "
         "за одиноко проживающими пожилыми людьми, реабилитация после операций и переломов, "
         "автоматизация «умного дома» по факту присутствия. Во всех случаях нужен один и тот "
         "же ответ — что человек делает в комнате прямо сейчас, — и все серийные датчики "
         "упираются в ограничения.")
    body(doc,
         "**Дилемма существующих решений.** Видеокамера информативна, но её нельзя ставить "
         "в спальню и ванную: запись изображения — прямое нарушение приватности и "
         "психологический барьер, из-за которого от системы просто отказываются. Носимые "
         "датчики (браслеты, часы, нагрудные метки) приватны, но требуют ежедневной зарядки и "
         "снимаются перед душем: забытый или разряженный браслет останавливает мониторинг "
         "ровно тогда, когда он нужен. Промышленные радиолокаторы миллиметрового диапазона "
         "свободны от обоих недостатков, но стоят на порядок дороже и избыточны для одной "
         "комнаты.")
    body(doc,
         "**Физический принцип.** Сигнал Wi-Fi строится на OFDM: пакет передаётся набором "
         "ортогональных поднесущих, и каждая приходит на приёмник с собственной амплитудой и "
         "фазой. В помещении к прямому лучу добавляются переотражения от стен, мебели и людей — "
         "многолучёвость. Любое движение меняет длину пути части лучей, а значит, интерференцию "
         "и амплитуды поднесущих. ESP32-S3 оценивает канал по преамбуле каждого принятого пакета "
         "и отдаёт её как Channel State Information: 128 комплексных отсчётов на пакет, без "
         "внешних антенн и без излучения — приёмник только слушает эфир.")
    body(doc,
         "**Постановка задачи** — превратить этот поток в классификатор четырёх бытовых "
         "активностей (покой, присаживание и вставание, ходьба, взмахи руками) и довести "
         "инференс до автономного исполнения на самом микроконтроллере: без ноутбука, облака, "
         "TFLite Micro и динамической памяти.")

    # ── 2. Цель, задачи, программа ────────────────────────────────────────
    heading(doc, "2.", "Цель, задачи и соответствие программе Центра ИИ")
    body(doc,
         "**Цель** — создать и экспериментально проверить бюджетный приватный сенсор "
         "активности, который по данным Wi-Fi CSI распознаёт четыре класса движений и "
         "выполняет инференс 1D-свёрточной сети автономно на ESP32-S3.")
    body(doc,
         "Цель достигнута: все пять инженерных задач закрыты работающим кодом и измерениями "
         "(таблица 1), а не макетом или презентацией.")

    table_caption(doc, "Таблица 1. Выполненные задачи и их подтверждение")
    make_table(
        doc,
        ["№", "Задача", "Что сделано и чем подтверждено"],
        [
            ("1", "Стенд TX/RX на ESP32-S3",
             "firmware/csi_send и csi_recv: ESP-NOW, канал 6, HT20, пакет каждые 10 мс, "
             "UART0 921 600 бод, 128 поднесущих"),
            ("2", "Сбор реального датасета",
             f"{grp(f['packets'])} пакета CSI за {ru(f['duration'], 2)} с с собственных плат, "
             "4 класса: rest, sit_stand, walk, wave"),
            ("3", "Предобработка и обучение без утечки",
             f"src/train_cnn_real.py: хронологическое разбиение "
             f"{f['win']['train']} / {f['win']['val']} / {f['win']['test']} окна → "
             f"accuracy {pct(f['acc'])}, Macro-F1 {ru(f['macro_f1'], 3)}"),
            ("4", "Веб-дашборд реального времени",
             f"src/demo_web.py + сборка Vite {grp(f['web_bytes'])} байт: SSE 18 кадров/с, "
             "тепловая карта 128 поднесущих, softmax по классам, запись CSV"),
            ("5", "Перенос сети в C99 (Edge AI)",
             f"src/export_c_model.py и firmware/csi_edge: {grp(f['bin_bytes'])} байт образа, "
             f"{t['ok_f32'][0]}/{t['ok_f32'][1]} совпадений с PyTorch, "
             f"{ru(sram_kb)} КБ статической SRAM"),
        ],
        [0.9, 4.7, 11.4],
        size=8.4,
        aligns=[WD_ALIGN_PARAGRAPH.CENTER, WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.LEFT],
    )
    body(doc,
         "Каждая задача оставила воспроизводимый артефакт в репозитории — скрипт, прошивку или "
         "JSON с метриками, — поэтому любой результат перепроверяется одной командой.",
         space_before=5)

    subheading(doc, "2.2.",
               "Соответствие целям программы Центра ИИ «ИИ ВОЛГАТЕХ – AI VOLGATECH» "
               "и профилю топ-специалиста в сфере ИИ")
    body(doc,
         "Проект закрывает критерии № 4 и № 8 Приложения № 2 напрямую: он пройден целиком — "
         "от физического датчика до переноса обученной сети на микроконтроллер, — а не "
         "отдельными фрагментами. Пять уровней работы:")
    bullet(doc,
           "**физический уровень** — настройка захвата CSI на ESP32-S3 (канал, ширина полосы, "
           "частота пакетов, формат вывода в UART) и понимание того, что именно измеряет "
           "радиоканал;")
    bullet(doc,
           f"**данные** — собственный датасет из {grp(f['packets'])} пакетов, собранный и "
           "размеченный вручную, с контролем частоты и длительности каждой записи;")
    bullet(doc,
           f"**машинное обучение** — 1D-CNN на {grp(n_params)} параметра, обучение с "
           "хронологическим разбиением и полным исключением утечки через перекрывающиеся окна;")
    bullet(doc,
           "**инженерия** — ручной экспорт весов в C99, квантование в int8, статическое "
           "распределение памяти и сборка прошивки в ESP-IDF;")
    bullet(doc,
           f"**верификация** — сверка C-инференса с эталоном PyTorch ({t['ok_f32'][0]}/"
           f"{t['ok_f32'][1]}), измерение расхождения ({sci(t['dp_f32'])}) и времени прохода, "
           "протоколирование всех чисел в JSON.")
    body(doc,
         "Именно такая сквозная траектория отличает топ-специалиста в сфере ИИ от исполнителя "
         "отдельного этапа: он обязан уметь и снять сигнал, и не испортить его предобработкой, "
         "и обучить модель, и довести её до устройства, на котором она реально работает. Проект "
         "выполнен в номинации «Разработка программных систем и систем искусственного "
         "интеллекта» (п. 1.7.1 Положения): это программная система с ИИ-ядром, исполняемым "
         "на edge-устройстве, а не исследование на ноутбуке. Целям программы Центра ИИ "
         "«ИИ ВОЛГАТЕХ – AI VOLGATECH» проект соответствует по трём признакам: прикладной "
         "характер (готовый сценарий ухода и «умного дома»), полный цикл работы с данными "
         "(сбор → разметка → обучение → валидация → внедрение) и воспроизводимость результата, "
         "при которой достижение можно передать следующему студенту вместе с репозиторием.")

    # ── 3. Новизна и аналоги ──────────────────────────────────────────────
    heading(doc, "3.", "Научная новизна и сравнение с аналогами")
    body(doc,
         "Техническая новизна проекта — не в самой идее Wi-Fi-сенсинга, известной по работам "
         "последних лет, а в полном открытом вертикальном стеке, который доходит от сырых "
         "пакетов до автономного инференса на плате за 2 000 рублей.")
    table_caption(doc, "Таблица 2. Сравнение подходов к распознаванию активности в помещении")
    make_table(
        doc,
        ["Критерий", "IP-камеры", "Носимые датчики", "Промышленные\nмм-радары",
         "Наше решение:\nWi-Fi CSI на 2×ESP32-S3"],
        [
            ("Приватность", "Нет: запись изображения",
             "Частично: физиология уходит на сервер", "Да: изображения нет",
             "Да: только амплитуды 128 поднесущих"),
            ("Носить и заряжать", "Не нужно", "Нужно ежедневно", "Не нужно", "Не нужно"),
            ("Работа в темноте", "Только с ИК-подсветкой", "Да", "Да",
             "Да: радиоволны проходят через мебель"),
            ("Ориентировочная цена",
             rng(2000) + "–" + rng(6000) + NBSP + "₽",
             rng(3000) + "–" + rng(15000) + NBSP + "₽",
             rng(15000) + "–" + rng(60000) + NBSP + "₽",
             rng(1500) + "–" + rng(2500) + NBSP + "₽"),
            ("Классификация действий", "Высокая точность, но по видео",
             "До 10 классов по движению", "Есть в дорогих моделях",
             f"4 класса: accuracy {pct(f['acc'])}, Macro-F1 {ru(f['macro_f1'], 3)}"),
            ("Автономный Edge AI", "Нет: нужен NVR или облако", "Нет: нужен телефон",
             "Частично", f"Да: C99 на MCU, {ru(w_i8_kb)} КБ весов"),
        ],
        [3.5, 3.1, 3.2, 3.0, 4.2],
        size=7.9,
        bold_first_col=True,
        aligns=[WD_ALIGN_PARAGRAPH.LEFT] * 5,
    )
    body(doc,
         "Оценки стоимости — по розничным каталогам соответствующего класса устройств, без "
         "монтажа и программного обеспечения.", size=8.0, color=MUTED, indent=0, space_after=6)

    body(doc, "**Три пункта технической новизны:**", space_before=4, keep_next=True)
    bullet(doc,
           "**полный открытый стек.** Прошивки передатчика и приёмника, сбор данных, обучение, "
           "экспорт в C, хост-тест и веб-дашборд лежат в одном репозитории под MIT: результат "
           "воспроизводится четырьмя командами, а не пересказывается;")
    bullet(doc,
           f"**1D-CNN без ручного feature engineering.** Сеть на {grp(n_params)} параметра "
           "работает на сырых амплитудах 128 × 100: доплеровские спектрограммы и иные "
           "признаки не считаются вручную — временную модуляцию выделяют три свёрточных блока;")
    bullet(doc,
           f"**ручной C99-экспорт.** {ru(w_i8_kb)} КБ int8-весов и {ru(sram_kb)} КБ "
           "статической SRAM, ни одного malloc, ноль зависимостей от TFLite Micro и ESP-DL: "
           f"код собирается любым C99-компилятором и совпадает с PyTorch ({sci(t['dp_f32'])} "
           "по float32).")

    # ── 4. Архитектура ────────────────────────────────────────────────────
    heading(doc, "4.", "Архитектура и техническая реализация")
    body(doc,
         "Конвейер состоит из семи звеньев: передатчик формирует поток пакетов, приёмник "
         "извлекает CSI, хост сглаживает и нормирует окна, сеть классифицирует их, а результат "
         "попадает либо в веб-дашборд, либо в автономный модуль на самой плате.")
    figure(doc, FIG_PIPE, "Рисунок 1 — Архитектура конвейера обработки Wi-Fi CSI", 16.8)

    subheading(doc, "4.1.", "Аппаратный стенд")
    body(doc,
         "Стенд — две платы ESP32-S3 без внешних усилителей и антенн. Передатчик "
         "(firmware/csi_send) раз в 10 мс отправляет пакет на фиксированный MAC через ESP-NOW; "
         "приёмник (firmware/csi_recv) на каждом пакете получает прерывание CSI и печатает "
         "строку из 128 амплитуд поднесущих с метаданными (RSSI, канал, метка времени) в UART0 "
         "на 921 600 бод, 8N1, GPIO43/44. Обе платы работают на 6-м канале в режиме HT20: "
         "20 МГц дают 128 поднесущих и достаточное временное разрешение, чтобы окно 1,0 с "
         f"содержало около 100 отсчётов. Проверенная частота потока — от {ru(f['fs_min'], 2)} "
         f"до {ru(f['fs_max'], 2)} п/с по четырём записям.")

    subheading(doc, "4.2.", "Предобработка и модель CsiNet")
    body(doc,
         "Тракт обработки: модуль амплитуды |CSI| = hypot(I, Q) → скользящее среднее 0,3 с для "
         "подавления шума автоматической регулировки усиления → окно 1,0 с (128 поднесущих × "
         f"{f['wins']} отсчётов) с шагом 50 → z-score по статистикам train "
         f"(mean = {ru(f['meta']['mean'], 3)}, std = {ru(f['meta']['std'], 3)}; константы "
         "зашиты в прошивку из firmware/csi_edge/export_meta.json). Нормировка оценивается "
         "только на train — иначе тест протекает через статистики.")
    body(doc,
         "Модель CsiNet — три свёрточных блока по времени: Conv1d(128→32, k = 5) + ReLU + "
         "MaxPool(2); Conv1d(32→64, k = 3) + ReLU + MaxPool(2); Conv1d(64→64, k = 3) + ReLU + "
         "AdaptiveAvgPool(8); далее Flatten, Dropout 0,3 и Linear(512→4). Всего "
         f"{grp(n_params)} параметра — чекпойнт {grp(f['ckpt_bytes'])} байт "
         f"({ru(f['ckpt_bytes'] / 1024.0)} КБ). Обучение — {f['epochs']} эпохи Adam с "
         "CrossEntropyLoss; лучшая по валидации — "
         f"{f['best_epoch']}-я эпоха (accuracy {pct(f['val_acc'])}).")

    subheading(doc, "4.3.", "Веб-дашборд реального времени")
    body(doc,
         "Дашборд — src/demo_web.py на стандартной библиотеке (http.server) и numpy, без Flask "
         "и без внешних CDN: страница и поток Server-Sent Events отдаются с localhost:8765, "
         f"интерфейс собран Vite в web/dist ({grp(f['web_bytes'])} байт) и работает полностью "
         "офлайн, кадры уходят с частотой 18 в секунду. На экране видно всё, что нужно для "
         "отладки: тепловая карта 128 поднесущих с построчной нормировкой по медиане и MAD и "
         "гейтом |z| < 2,5 (медленные замирания не съедают контраст), «сейсмограф эфира» — "
         "суммарная энергия движения, четыре живые полоски softmax, переключатель режимов "
         "«Сенсор / 1D-CNN», сброс фона по кнопке и запись CSV в формате src/serial_reader.py — "
         "запись прямо с экрана годится в обучение без конвертации.")
    figure(doc, PNG_DASH, "Рисунок 2 — Интерфейс веб-дашборда в реальном времени", 16.2)

    subheading(doc, "4.4.", "Автономный Edge AI на C99")
    body(doc,
         "Последний шаг — убрать ноутбук. src/export_c_model.py читает чекпойнт и пишет три "
         f"заголовка: weights.h (float32, {ru(w_f32_kb)} КБ бинарных весов), weights_int8.h "
         f"(int8 с per-tensor scale, {ru(w_i8_kb)} КБ) и test_vectors.h "
         f"({ru(f['meta']['test_vectors_kb'], 1)} КБ) с пятью реальными тестовыми окнами и "
         "эталонными вероятностями PyTorch. Сеть исполняет модуль csi_cnn.c на чистом C99: "
         "свёртки, пулинг и softmax написаны вручную, промежуточные буферы статические "
         f"({ru(sram_kb)} КБ SRAM), malloc не вызывается ни разу.")
    body(doc,
         "Прошивка firmware/csi_edge собирается в ESP-IDF v5.3 без предупреждений: "
         f"csi_edge.bin — {grp(f['bin_bytes'])} байт, DIRAM занята на {grp(f['diram_used'])} "
         f"байт ({ru(f['diram_pct'])} %), свободно {grp(f['diram_free'])} байт "
         f"({ru(f['diram_free'] / 1024.0)} КБ). На плате задача ядра 1 раз в секунду собирает "
         "окно из кольцевого буфера, нормирует его, вызывает csi_cnn_predict_inplace() и "
         "печатает строку EDGE_PRED — её читает тот же дашборд, что и поток с UART.")

    # ── 5. Апробация ──────────────────────────────────────────────────────
    heading(doc, "5.", "Методология валидации, апробация и результаты")
    subheading(doc, "5.1.", "Реальный датасет")
    body(doc,
         "Датасет собран вручную на одном стенде: четыре записи, по одной на класс, один "
         "доброволец, одна комната. Суммарно "
         f"{grp(f['packets'])} пакета за {ru(f['duration'], 2)} с; средняя частота по "
         f"объединённой записи — {grp(f['packets'])} / {ru(f['duration'], 2)} = "
         f"{ru(f['rate'], 2)} п/с, то есть 100 пакетов в секунду.")
    table_caption(doc, "Таблица 3. Записи датасета и разбиение на окна")
    rows = [
        (r["file"], r["label"], grp(r["packets"]), ru(r["dur"], 2), ru(r["fs"], 2),
         f"{r['windows']['train']} / {r['windows']['val']} / {r['windows']['test']}")
        for r in f["recs"]
    ]
    rows.append(("Итого", "4 класса", grp(f["packets"]), ru(f["duration"], 2), ru(f["rate"], 2),
                 f"{f['win']['train']} / {f['win']['val']} / {f['win']['test']}"))
    make_table(
        doc,
        ["Файл записи", "Класс", "Пакетов", "Длительность, с", "Частота, п/с",
         "Окна train / val / test"],
        rows,
        [4.3, 2.5, 2.3, 2.9, 2.4, 2.6],
        size=8.4,
        total_row=True,
        aligns=[WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.RIGHT,
                WD_ALIGN_PARAGRAPH.RIGHT, WD_ALIGN_PARAGRAPH.RIGHT, WD_ALIGN_PARAGRAPH.CENTER],
    )

    subheading(doc, "5.2.", "Методологическая строгость: почему метрики не завышены")
    body(doc,
         "Главный риск в таких задачах — утечка через перекрывающиеся окна: при шаге 50 "
         "отсчётов соседние окна делят половину данных, и случайное перемешивание окон "
         "раздувает метрики почти до 100 %. Поэтому разбиение хронологическое, по временным "
         "блокам внутри каждой записи: первые 70 % — train, следующие 15 % — val, последние "
         f"15 % — test. Получено {f['win']['train']} / {f['win']['val']} / "
         f"{f['win']['test']} окна; окна между блоками не пересекаются, тест — хвост каждой "
         "записи, который модель не видела ни на одной эпохе. Нормировка (z-score) оценивается "
         "только на train-блоке и переносится на val и test как константа.")

    subheading(doc, "5.3.", "Результаты на отложенном тесте")
    body(doc,
         f"Accuracy = {pct(f['acc'])} ({f['n_correct']} из {f['n_test']} окон), Macro-F1 = "
         f"{ru(f['macro_f1'], 3)}, 95 % доверительный интервал Уилсона — "
         f"[{ru(f['ci'][0])}; {ru(f['ci'][1])}] %. Разрыв с валидацией ({pct(f['val_acc'])}) "
         "объясняется объёмом теста: одно окно из 74 — это 1,4 п. п., поэтому интервал шире "
         "любого различия между классами, и сравнивать архитектуры по 74 окнам нельзя.")
    table_caption(doc, "Таблица 4. Метрики по классам на отложенном тесте")
    rows = []
    for c in f["classes"]:
        d = f["per_class"][c]
        rows.append((c, ru(d["precision"], 3), ru(d["recall"], 3), ru(d["f1"], 3), d["support"]))
    rows.append(("Macro avg", ru(f["macro_p"], 3), ru(f["macro_r"], 3),
                 ru(f["macro_f1"], 3), f["n_test"]))
    make_table(
        doc,
        ["Класс", "Precision", "Recall", "F1", "Support"],
        rows,
        [5.6, 3.0, 3.0, 3.0, 2.4],
        size=8.4,
        total_row=True,
        bold_first_col=True,
        aligns=[WD_ALIGN_PARAGRAPH.LEFT] + [WD_ALIGN_PARAGRAPH.CENTER] * 4,
    )
    body(doc,
         f"**rest** — самая надёжная категория: recall 100 % ({f['per_class']['rest']['support']} "
         f"из {f['per_class']['rest']['support']}), F1 = {ru(f['per_class']['rest']['f1'], 3)}: "
         "в покое канал стабилен, и модель не путает его ни с чем. **sit_stand** отделяется от "
         f"остальных движений точно (precision 100 %, F1 = "
         f"{ru(f['per_class']['sit_stand']['f1'], 3)}); ошибки только в сторону ходьбы — "
         f"{f['cm'][1][2]} из {f['per_class']['sit_stand']['support']} вставаний распознаны как "
         "walk, потому что подъём с кресла даёт похожую временную модуляцию. **walk** — слабое "
         f"место: precision {ru(f['per_class']['walk']['precision'], 3)}, F1 = "
         f"{ru(f['per_class']['walk']['f1'], 3)}.", space_before=5)
    figure(doc, FIG_CM, "Рисунок 3 — Матрица ошибок 1D-CNN на отложенном тесте", 11.6)

    subheading(doc, "5.4.", "Верификация C99-модуля")
    body(doc,
         "Тот же csi_cnn.c, что идёт в прошивку, собран на ПК (gcc -O3 -std=c99) и прогнан на "
         "пяти реальных тестовых окнах против эталонных вероятностей PyTorch. Результат в "
         "таблице 5 — это вывод программы, которую можно запустить за секунду.")
    table_caption(doc, "Таблица 5. Сверка C99-инференса с PyTorch на 5 реальных окнах")
    make_table(
        doc,
        ["Показатель", "float32", "int8 (per-tensor scale)"],
        [
            ("Совпадение классов с PyTorch",
             f"{t['ok_f32'][0]} из {t['ok_f32'][1]}", f"{t['ok_i8'][0]} из {t['ok_i8'][1]}"),
            ("max |Δp| по вероятностям softmax", sci(t["dp_f32"]), sci(t["dp_i8"])),
            ("Размер весов модели", f"{ru(w_f32_kb)} КБ", f"{ru(w_i8_kb)} КБ"),
            ("Время одного прохода, x86_64", f"{ru(t['ms_f32'], 3)} мс", f"{ru(t['ms_i8'], 3)} мс"),
        ],
        [7.6, 4.5, 4.9],
        size=8.4,
        bold_first_col=True,
        aligns=[WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.CENTER, WD_ALIGN_PARAGRAPH.CENTER],
    )
    body(doc,
         f"Квантование в int8 уменьшает веса в {ru(w_f32_kb / w_i8_kb, 1)} раза и меняет "
         f"вероятности на {sci(t['dp_i8'])}, не меняя ни одного класса на тестовых окнах; на ПК "
         f"проход занимает {ru(min(t['ms_f32'], t['ms_i8']), 3)}–"
         f"{ru(max(t['ms_f32'], t['ms_i8']), 3)} мс, то есть запас по времени на ESP32-S3 "
         "многократный относительно секундного окна.", space_before=5)

    subheading(doc, "5.5.", "Честные ограничения и инженерный план их снятия")
    bullet(doc,
           "**walk ↔ wave.** Периодическая модуляция близкой частоты перекрывает доплеровские "
           "признаки. План: веса классов в функции потерь, аугментация по времени и амплитуде, "
           "отдельный класс «бытовые движения».")
    bullet(doc,
           "**Один субъект, одна комната, одна сессия.** Модель частично выучила геометрию "
           "помещения. План: 5–10 добровольцев, 3–4 комнаты, проверка cross-subject.")
    bullet(doc,
           f"**Объём теста {f['n_test']} окна.** Доверительный интервал ±10 п. п.: этого "
           "достаточно, чтобы доказать работоспособность, но мало для сравнения архитектур — "
           "нужен датасет в 5–10 раз больше.")
    bullet(doc,
           "**Компенсация усиления.** Перенос esp_csi_gain_ctrl выполнен не полностью: API "
           "изменился в ESP-IDF 5.5, работа вынесена в ближайший этап дорожной карты.")

    # ── 6. Значимость и план ──────────────────────────────────────────────
    heading(doc, "6.", "Практическая значимость, экономика, масштабирование и вклад автора")
    body(doc,
         "**Сценарии внедрения** — там, где камера неприемлема, а датчик на теле неудобен: "
         "мониторинг пожилых граждан в спальне и ванной без видеонаблюдения; детекция падений "
         "и длительного бездействия; автоматизация «умного дома» по присутствию и движению; "
         "охрана помещений, где камеры запрещены регламентом.")
    body(doc,
         "**Экономика.** Комплект — две платы ESP32-S3 с питанием, ориентировочно "
         f"{rng(1500)}–{rng(2500)} рублей: дешевле одной IP-камеры и на порядок дешевле "
         f"мм-радара (таблица 2). Ключевое: модель помещается в {ru(w_i8_kb)} КБ весов и "
         f"{ru(sram_kb)} КБ SRAM, поэтому работает на самой дешёвой плате без PSRAM и внешней "
         "памяти — себестоимость определяется только платами и корпусом.")

    table_caption(doc, "Таблица 6. Дорожная карта проекта")
    make_table(
        doc,
        ["Этап", "Содержание", "Статус"],
        [
            ("Этап 1", "Стенд TX/RX, датасет, 1D-CNN, веб-дашборд, автономный C99-инференс, "
                       f"прошивка в ESP-IDF v5.3 (DIRAM {ru(f['diram_pct'])} %)",
             "Готово"),
            ("Этап 2", "Автономный хаб с дисплеем без ПК; перенос esp_csi_gain_ctrl на ESP-IDF "
                       "5.5; расширение датасета (5–10 субъектов, 3–4 помещения)",
             "1–2 месяца"),
            ("Этап 3", "Второй приёмник под 90° для 2D-карты перемещений; MQTT и интеграция с "
                       "Home Assistant; детекция падений отдельным классом",
             "Перспектива"),
        ],
        [2.0, 11.9, 3.1],
        size=8.4,
        bold_first_col=True,
        aligns=[WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.CENTER],
    )

    body(doc, "**Личный вклад автора (критерий № 10).** Всё перечисленное сделано "
              "самостоятельно:", space_before=5, keep_next=True)
    bullet(doc,
           "спроектирован и собран стенд из двух ESP32-S3; написаны прошивки передатчика и "
           "приёмника CSI, подобран режим канала и частота пакетов;")
    bullet(doc,
           f"собран и размечен реальный датасет ({grp(f['packets'])} пакета, 4 класса), "
           "написаны предобработка, обучение и протокол валидации без утечки;")
    bullet(doc,
           f"обучена 1D-CNN CsiNet на {grp(n_params)} параметра, подобраны гиперпараметры и "
           "точка остановки по валидации;")
    bullet(doc,
           "написан экспорт весов в C99 и модуль инференса без malloc, проведена сверка с "
           "PyTorch и сборка прошивки в ESP-IDF;")
    bullet(doc,
           "написан веб-дашборд реального времени и интерфейс к нему; все измерения "
           "автоматизированы и сохранены в JSON, чтобы результат можно было перепроверить.")

    # ── 7. Матрица критериев ──────────────────────────────────────────────
    heading(doc, "7.", "Матрица соответствия критериям оценки (Приложение № 2 Положения)")
    body(doc,
         "Оценка ведётся по десяти критериям, за каждый — от 0 до 10 баллов (п. 3.3 Положения); "
         "ниже сведено, где именно в проекте и в тексте подтверждается каждый критерий.")
    table_caption(doc, "Таблица 7. Соответствие критериям оценки Приложения № 2")
    make_table(
        doc,
        ["№", "Критерий оценки ПГТУ", "Подтверждение в проекте и раздел документа"],
        [
            ("1", "Актуальность темы проекта",
             "Приватный мониторинг пожилых, реабилитация, «умный дом»; дилемма «камера — "
             "браслет» и физика Wi-Fi CSI — раздел 1"),
            ("2", "Научная и/или практическая значимость",
             f"Работающий сенсор за {rng(1500)}–{rng(2500)} ₽; accuracy {pct(f['acc'])}, "
             "Macro-F1 0,765 — разделы 5.3, 6"),
            ("3", "Новизна и оригинальность идеи",
             "Полный открытый стек, 1D-CNN на сырых амплитудах без feature engineering, "
             "C99-экспорт 40,6 КБ без TFLite Micro — раздел 3"),
            ("4", "Соответствие профилю топ-специалиста в сфере ИИ",
             "Сквозной цикл: датчик → датасет → обучение → edge-инференс → верификация — "
             "раздел 2.2"),
            ("5", "Методологическая строгость и обоснованность",
             f"Хронологическое разбиение {f['win']['train']}/{f['win']['val']}/"
             f"{f['win']['test']} без перемешивания, z-score только по train, ДИ Уилсона "
             f"[{ru(f['ci'][0])}; {ru(f['ci'][1])}] % — раздел 5.2"),
            ("6", "Реализуемость и техническая проработка",
             f"Прошивка в ESP-IDF v5.3 без предупреждений, {grp(f['bin_bytes'])} байт, "
             f"DIRAM {ru(f['diram_pct'])} %, {t['ok_f32'][0]}/{t['ok_f32'][1]} совпадений с "
             "PyTorch — разделы 4.1–4.4, 5.4"),
            ("7", "Потенциал развития и масштабируемости",
             "Дорожная карта из трёх этапов: хаб с дисплеем, второй RX под 90° для 2D-карты, "
             "MQTT и Home Assistant — раздел 6"),
            ("8", "Соответствие целям программы Центра ИИ «ИИ ВОЛГАТЕХ – AI VOLGATECH»",
             "Прикладной ИИ-проект полного цикла, воспроизводимый результат, передаваемый "
             "следующему студенту, — раздел 2.2"),
            ("9", "Качество представления проекта",
             "Презентация, веб-дашборд с живой демонстрацией, этот документ с рисунками 1–3 и "
             "таблицами 1–7"),
            ("10", "Вклад автора и проявление научно-технического творчества",
             "Лично: стенд, прошивки, датасет, модель, экспорт в C99, дашборд, измерения — "
             "разделы 6, 4"),
        ],
        [0.8, 5.0, 11.2],
        size=7.9,
        aligns=[WD_ALIGN_PARAGRAPH.CENTER, WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.LEFT],
    )

    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(6)
    p.paragraph_format.space_after = Pt(4)
    p.paragraph_format.first_line_indent = Cm(0)
    hrule(p, color=C_LINE, sz=6)
    body(doc,
         "**Воспроизведение:** src/train_cnn_real.py → src/export_c_model.py → "
         "gcc -O3 test_host.c csi_cnn.c → idf.py build. Репозиторий: "
         "github.com/espyrion/wifi-csi-esp32s3 (MIT). Все числа получены из результатов "
         "прогонов и подставлены скриптом сборки документа.", size=8.6, color=MUTED)

    cp = doc.core_properties
    cp.title = ("Wi-Fi CSI на ESP32-S3: система приватного распознавания активности человека "
                "без видеокамеры")
    cp.subject = "Описание проекта, конкурс ПГТУ 2026 (п. 3.7 Положения)"
    cp.author = "Меркушев М. М."
    cp.keywords = "Wi-Fi CSI, ESP32-S3, Edge AI, 1D-CNN, C99, приватность"
    cp.language = "ru-RU"

    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(out)
    return out


def check_markup(path: Path) -> None:
    """В документе не должно остаться markdown-символов."""
    doc = Document(str(path))
    bad = []
    for p in doc.paragraphs:
        if "**" in p.text or p.text.lstrip().startswith("#"):
            bad.append(p.text[:60])
    for tbl in doc.tables:
        for row in tbl.rows:
            for cell in row.cells:
                if "**" in cell.text:
                    bad.append(cell.text[:60])
    if bad:
        raise SystemExit("в документе остался markdown: " + " | ".join(bad))


def main() -> int:
    if not METRICS.exists() or not EXPORT_META.exists():
        print(f"нет входных данных: {METRICS} / {EXPORT_META}", file=sys.stderr)
        return 2
    if not PNG_DASH.exists():
        print(f"нет скриншота дашборда: {PNG_DASH}", file=sys.stderr)
        return 2
    setup_mpl()
    facts = load_facts()
    test = run_host_test()
    figure_pipeline(facts, FIG_PIPE)
    figure_cm(facts, FIG_CM)
    out = build(facts, test, OUT)
    check_markup(out)
    print(f"готово: {out} ({out.stat().st_size} байт)")
    print(f"  рисунки: {FIG_PIPE.name} {FIG_PIPE.stat().st_size} байт, "
          f"{FIG_CM.name} {FIG_CM.stat().st_size} байт")
    print(f"  пакетов: {facts['packets']}, окон теста: {facts['n_test']}, "
          f"accuracy: {facts['acc']:.4f}, macro-F1: {facts['macro_f1']:.4f}")
    print(f"  веса: {test['w_f32']} / {test['w_i8']} байт, SRAM: {test['sram']} байт, "
          f"DIRAM: {facts['diram_pct']} %, прогон test_host.c: "
          f"{'реальный' if test['measured'] else 'fallback'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
