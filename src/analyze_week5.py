#!/usr/bin/env python3
"""Неделя 5: проверка качества потока CSI и реакции на движение, без железа.

Два независимых прогона, оба необязательные, но нужен хотя бы один:

  * ``--probe60 probe_60s.csv`` — пассивная проба ~60 с: сколько пакетов реально
    пришло, какая частота, насколько ровные интервалы, сколько провалов > 50 мс.
    Рисует гистограмму интервалов ``intervals.png``.
  * ``--move probe_move.csv`` — тест движения ~30 с: средняя амплитуда и дисперсия
    по поднесущим от времени, три интервала [0–10), [10–20), [20–30] с и отношение
    дисперсии в движении к фону. Рисует ``motion_test.png`` (2 панели).

Метрики, точная команда запуска и пути к картинкам пишутся в
``<out-dir>/week5_probe_stats.json``.

Пример:
    .venv/bin/python src/analyze_week5.py \\
        --probe60 data/raw/probe_60s.csv --move data/raw/probe_move.csv \\
        --out-dir results

Пустые/неполные данные — это ошибка, а не пустой отчёт: скрипт печатает причину
в stderr и выходит с кодом 2, ничего не подменяя нулями.
"""
import argparse
import datetime as dt
import json
import os
import shlex
import sys
import warnings

import numpy as np
import pandas as pd

import matplotlib
matplotlib.use("Agg")                      # без дисплея (сервер, ssh, CI)
import matplotlib.pyplot as plt            # noqa: E402

DT_FILTER_MS = 500.0        # интервалы длиннее считаем паузой и не пускаем в статистику
GAP_MS = 50.0               # порог «пропуска» для отчёта
MOVE_WINDOWS = ((0.0, 10.0), (10.0, 20.0), (20.0, 30.0))


class Week5Error(Exception):
    """Данные не годятся для отчёта — печатается как ошибка, код возврата 2."""


def load_csi(path):
    """→ (t, amp[n, поднесущих], колонки sc*). Строки с NaN по времени отброшены."""
    if not os.path.exists(path):
        raise Week5Error(f"{path}: файл не найден")
    try:
        df = pd.read_csv(path)
    except Exception as exc:                       # пустой файл, битый CSV и т.п.
        raise Week5Error(f"{path}: не читается как CSV ({exc})")

    if "timestamp" not in df.columns:
        raise Week5Error(f"{path}: нет колонки timestamp")
    cols = [c for c in df.columns if c.startswith("sc")]
    if not cols:
        raise Week5Error(f"{path}: нет колонок поднесущих sc*")
    if df.empty:
        raise Week5Error(f"{path}: файл содержит только заголовок")

    t = pd.to_numeric(df["timestamp"], errors="coerce").to_numpy(dtype=float)
    amp = df[cols].apply(pd.to_numeric, errors="coerce").to_numpy(dtype=float)

    row_has_amp = np.isfinite(amp).any(axis=1)
    keep = np.isfinite(t) & row_has_amp
    t, amp = t[keep], amp[keep]
    if t.size < 2:
        raise Week5Error(f"{path}: пригодных строк {t.size}, для статистики нужно ≥ 2")

    order = np.argsort(t, kind="stable")
    t, amp = t[order], amp[order]
    # дубликаты метки времени дают dt = 0 — они не информативны, но и не мешают:
    # из статистики интервалов нули отсекаются ниже.
    return t, amp, cols


def safe_ratio(num, den):
    """Отношение, которое не падает на нулевом фоне (возвращает None)."""
    if den is None or num is None:
        return None
    if not np.isfinite(den) or den <= 0:
        return None
    return float(num / den)


def analyze_probe60(path, out_dir):
    t, amp, cols = load_csi(path)
    dt_ms = np.diff(t) * 1000.0
    positive = dt_ms[dt_ms > 0]
    if positive.size < 2:
        raise Week5Error(f"{path}: положительных интервалов {positive.size}, "
                         f"для медианы нужно ≥ 2 (все метки времени одинаковы?)")

    core = positive[positive < DT_FILTER_MS]
    if core.size < 2:
        raise Week5Error(f"{path}: после отсева пауз > {DT_FILTER_MS:.0f} мс "
                         f"осталось интервалов {core.size}")

    median_ms = float(np.median(core))
    p95_ms = float(np.percentile(core, 95.0))
    rate = 1000.0 / median_ms if median_ms > 0 else 0.0
    gaps = int((positive > GAP_MS).sum())

    fig, ax = plt.subplots(figsize=(8.0, 4.5))
    ax.hist(core, bins=50, color="#4472c4", edgecolor="white", linewidth=0.4)
    ax.axvline(median_ms, color="#c00000", lw=1.6,
               label=f"медиана {median_ms:.1f} мс ({rate:.1f} п/с)")
    ax.axvline(p95_ms, color="#ed7d31", lw=1.3, ls="--",
               label=f"p95 {p95_ms:.1f} мс")
    ax.set_xlabel("интервал между пакетами, мс")
    ax.set_ylabel("пакетов")
    ax.set_title(f"probe_60s: {len(t)} пакетов, {median_ms:.1f} мс медиана, "
                 f"{gaps} пропусков >{GAP_MS:.0f} мс")
    ax.grid(alpha=0.25)
    ax.legend(loc="upper right", fontsize=9)
    fig.tight_layout()
    intervals_png = os.path.join(out_dir, "intervals.png")
    fig.savefig(intervals_png, dpi=150)
    plt.close(fig)

    return {
        "file": os.path.abspath(path),
        "packets": int(t.size),
        "subcarriers": len(cols),
        "duration_s": float(t[-1] - t[0]),
        "median_dt_ms": median_ms,
        "rate_hz": float(rate),
        "p95_dt_ms": p95_ms,
        "gaps_over_50ms": gaps,
        "dt_used": int(core.size),
        "dt_dropped_as_pause": int(positive.size - core.size),
        "dt_zero_or_negative": int((dt_ms <= 0).sum()),
        "histogram_png": os.path.abspath(intervals_png),
    }


def analyze_move(path, out_dir):
    t, amp, cols = load_csi(path)
    rel = t - t[0]
    duration = float(rel[-1])

    # 1) средняя по поднесущим амплитуда для каждого пакета — «амплитуда от времени»
    with np.errstate(invalid="ignore"):
        mean_amp = np.nanmean(amp, axis=1)

    # 2) скользящая дисперсия по времени отдельно по каждой поднесущей;
    #    медиана по поднесущим — один ряд, по нему видно движение
    rate = (len(rel) - 1) / duration if duration > 0 else 0.0
    win = max(3, int(round(rate * 1.0)))            # окно ≈ 1 с
    win = min(win, max(3, len(rel) // 4))
    roll_var = pd.DataFrame(amp).rolling(win, min_periods=max(2, win // 2)).var(ddof=1)
    with warnings.catch_warnings():          # первые строки окна — NaN, это норма
        warnings.simplefilter("ignore", RuntimeWarning)
        roll_med = np.nanmedian(roll_var.to_numpy(dtype=float), axis=1)

    per_window = []
    for lo, hi in MOVE_WINDOWS:
        if hi >= MOVE_WINDOWS[-1][1]:
            mask = (rel >= lo) & (rel <= hi)        # последний интервал закрытый
        else:
            mask = (rel >= lo) & (rel < hi)
        idx = np.flatnonzero(mask)
        if idx.size < 2:
            raise Week5Error(
                f"{path}: интервал [{lo:.0f}–{hi:.0f}] с содержит {idx.size} пакет(ов), "
                f"нужно ≥ 2; длительность файла {duration:.1f} с — CSV неполный")
        seg = amp[idx]
        with np.errstate(invalid="ignore"):
            var_sc = np.nanvar(seg, axis=0, ddof=1)   # дисперсия по времени, по каждой sc
            med_var = float(np.nanmedian(var_sc))
            mean_of_amp = float(np.nanmean(seg))
        per_window.append({
            "interval_s": f"{lo:.0f}-{hi:.0f}",
            "samples": int(idx.size),
            "median_var": med_var,
            "mean_amp": mean_of_amp,
        })

    background = per_window[0]
    motion = per_window[1]
    recovery = per_window[2]
    ratio_motion = safe_ratio(motion["median_var"], background["median_var"])
    ratio_recovery = safe_ratio(recovery["median_var"], background["median_var"])

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(9.0, 6.4), sharex=True)
    ax1.plot(rel, mean_amp, lw=0.8, color="#1f3b73",
             label="средняя амплитуда по поднесущим")
    ax2.plot(rel, roll_med, lw=0.9, color="#2e7d32",
             label=f"медианная дисперсия по поднесущим (окно ≈1 с)")

    fills = ("#d9d9d9", "#f4b183", "#a9d18e")
    labels = ("фон 0–10 с", "движение 10–20 с", "после 20–30 с")
    for (lo, hi), color, text in zip(MOVE_WINDOWS, fills, labels):
        ax1.axvspan(lo, hi, color=color, alpha=0.35)
        ax2.axvspan(lo, hi, color=color, alpha=0.25)
        ax1.text(lo + 0.2, ax1.get_ylim()[1], text, va="top", fontsize=8, alpha=0.85)
    for w, color in zip(per_window, ("#555555", "#c00000", "#2e7d32")):
        ax2.axhline(w["median_var"], color=color, ls="--", lw=1.1)
        ax2.annotate(f"{w['median_var']:.2f}", xy=(2.3, w["median_var"]),
                     fontsize=8, color=color, va="bottom")

    ax1.set_ylabel("|H|, среднее")
    ax2.set_ylabel("дисперсия |H|")
    ax2.set_xlabel("время от начала записи, с")
    if all(w["median_var"] > 0 for w in per_window):
        ax2.set_yscale("log")
    ratio_txt = "n/a" if ratio_motion is None else f"×{ratio_motion:.2f}"
    fig.suptitle(f"probe_move: движение/фон = {ratio_txt} "
                 f"(медианная дисперсия 10–20 с против 0–10 с)")
    ax1.grid(alpha=0.25)
    ax2.grid(alpha=0.25, which="both")
    ax1.legend(loc="upper right", fontsize=8)
    ax2.legend(loc="upper left", fontsize=8)
    fig.tight_layout()
    motion_png = os.path.join(out_dir, "motion_test.png")
    fig.savefig(motion_png, dpi=150)
    plt.close(fig)

    return {
        "file": os.path.abspath(path),
        "packets": int(t.size),
        "subcarriers": len(cols),
        "duration_s": duration,
        "rate_hz": float(rate),
        "rolling_window_samples": int(win),
        "windows": per_window,
        "background_interval_s": background["interval_s"],
        "motion_interval_s": motion["interval_s"],
        "motion_to_background": ratio_motion,
        "recovery_to_background": ratio_recovery,
        "plot_png": os.path.abspath(motion_png),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Неделя 5: метрики потока CSI и теста движения (без железа)")
    ap.add_argument("--probe60", help="CSV пассивной пробы ~60 с (timestamp,label,rssi,sc*)")
    ap.add_argument("--move", help="CSV теста движения ~30 с (формат тот же)")
    ap.add_argument("--out-dir", default="results", help="куда писать PNG и JSON")
    args = ap.parse_args(argv)

    if not args.probe60 and not args.move:
        ap.error("нужен хотя бы один вход: --probe60 и/или --move")

    os.makedirs(args.out_dir, exist_ok=True)
    command = shlex.join([sys.executable] + list(sys.argv))
    report = {
        "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "command": command,
        "interpreter": sys.executable,
        "out_dir": os.path.abspath(args.out_dir),
    }

    try:
        if args.probe60:
            report["probe60"] = analyze_probe60(args.probe60, args.out_dir)
        if args.move:
            report["move"] = analyze_move(args.move, args.out_dir)
    except Week5Error as exc:
        print(f"ОШИБКА: {exc}", file=sys.stderr)
        return 2

    json_path = os.path.join(args.out_dir, "week5_probe_stats.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    report["json"] = os.path.abspath(json_path)

    if "probe60" in report:
        p = report["probe60"]
        print(f"probe60: {p['packets']} пакетов, {p['subcarriers']} поднесущих, "
              f"медиана {p['median_dt_ms']:.2f} мс ≈ {p['rate_hz']:.2f} п/с, "
              f"p95 {p['p95_dt_ms']:.2f} мс, пропусков >50 мс: {p['gaps_over_50ms']}")
    if "move" in report:
        m = report["move"]
        ratio = m["motion_to_background"]
        ratio_txt = "n/a" if ratio is None else f"{ratio:.2f}"
        print(f"move: дисперсии по интервалам "
              + ", ".join(f"{w['interval_s']} с = {w['median_var']:.3f}"
                          for w in m["windows"])
              + f"; движение/фон = {ratio_txt}")
    print(f"JSON: {report['json']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
