#!/usr/bin/env python3
"""Живая визуализация потока Wi-Fi CSI: экран для показа на конкурсе.

Формат «гибрид»: зрителю — крупный статус и живой радиолуч TX ~~~ RX,
жюри — спектр 64 поднесущих и сейсмограф эфира с порогом движения.

Три зоны (GridSpec): шапка (~8 %), средний ряд 62/38 (~56 %), нижняя
полоса «сейсмограф» (~36 %).

Два режима:
  * без модели (--port/--replay без --model/--torch) — сенсор: ПОКОЙ / ДВИЖЕНИЕ
    по адаптивному порогу (медиана дисперсии первых 3 с фона, порог ×2.5);
  * с моделью (--model rf.joblib или --torch cnn_model.pt) — класс и
    уверенность из Predictor (src/realtime.py), окно --win, сглаживание --smooth.

Примеры:
    python src/demo_ui.py --port /dev/ttyACM0 --fs 95
    python src/demo_ui.py --replay data/raw/v1/20261106_p1_walk_01.csv --fs 25 \\
        --torch results/cnn_model.pt
    MPLBACKEND=Agg python src/demo_ui.py --replay /tmp/demo.csv --fs 50 \\
        --headless-frames 15 --save-frame /tmp/frame.png

Чтение потока — в фоновом потоке (deque под Lock), отрисовка — в главном
через FuncAnimation. Обработка окна совпадает с обучением: тот же
moving_average и тот же Predictor, иначе модель видит другое распределение.
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
import threading
import time
from collections import deque

import numpy as np

SRC_DIR = os.path.dirname(os.path.abspath(__file__))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from serial_reader import parse_line          # только stdlib, тянется без pandas

FPS_UI = 10                                   # частота перерисовки, кадров/с
CAL_SECONDS = 3.0                             # калибровка фона, с
THRESHOLD_RATIO = 2.5                         # порог ДВИЖЕНИЕ к фону
HISTORY_COLS = 900                            # колонок тепловой карты
FIG_SIZE = (14.0, 8.0)                        # дюймы, 16:9-подобный кадр

# --- палитра Modern Dark Slate --------------------------------------------
COL_WIN = "#0B1120"                           # фон окна
COL_CARD = "#131C31"                          # фон карточек
COL_BORDER = "#23304A"                        # рамка карточек и осей
COL_TEXT = "#F8FAFC"                          # основной текст
COL_MUTED = "#94A3B8"                         # вторичный текст
COL_AX = "#0F172A"                            # фон областей графиков
COL_GRID = "#1E293B"                          # сетка графиков
COL_IDLE = "#38BDF8"                          # покой: голубой
COL_IDLE_BG = "#0C2D48"
COL_MOVE = "#F97316"                          # движение: кораллово-оранжевый
COL_MOVE_BG = "#431407"
COL_CLASS = "#10B981"                         # распознанный класс: изумруд
COL_CLASS_BG = "#064E3B"
COL_WAIT = "#64748B"                          # ожидание / калибровка
COL_WAIT_BG = "#172033"
COL_PLATE = "#1B2740"                         # плашки и «платы» TX/RX
COL_PLATE_EDGE = "#2B3A57"
CARD_ROUND = 0.012                            # радиус скругления карточек, доля фигуры


# --------------------------------------------------------------------------
# Канонические куски пайплайна из репозитория. Если окружение неполное
# (в preprocess.py на уровне модуля импортируется pandas), берём локальную
# копию того же алгоритма — обработка обязана совпадать с обучением.
# --------------------------------------------------------------------------
try:                                          # pragma: no cover
    from preprocess import moving_average as _repo_moving_average
except Exception:                             # нет pandas и т. п.
    _repo_moving_average = None


def _local_moving_average(x, win):
    """Копия preprocess.moving_average: среднее по времени, края отражением."""
    if win <= 1:
        return x
    kernel = np.ones(win, dtype=np.float32) / win
    pad = win // 2
    xp = np.pad(x, ((pad, pad), (0, 0)), mode="reflect")
    return np.apply_along_axis(lambda col: np.convolve(col, kernel, mode="valid"),
                               axis=0, arr=xp)[: len(x)]


def moving_average(x, win):
    if _repo_moving_average is not None:
        return _repo_moving_average(x, win)
    return _local_moving_average(x, win)


def _ru(value, nd=1):
    """Число по-русски: запятая как десятичный разделитель (11,8)."""
    return ("%.*f" % (nd, value)).replace(".", ",")


def smooth1d(x, win):
    """Скользящее среднее по одному ряду, края — отражением (без провала в 0)."""
    win = int(max(1, win))
    if win <= 1 or x.size == 0:
        return x
    kernel = np.ones(win, dtype=np.float32) / win
    pad = win // 2
    xp = np.pad(x.astype(np.float32), (pad, pad), mode="reflect")
    return np.convolve(xp, kernel, mode="valid")[: x.size]


# --------------------------------------------------------------------------
# Источники пакетов. Берутся из src/realtime.py; если модуль не импортируется
# (realtime тянет features -> scipy), используется эквивалент на stdlib.
# --------------------------------------------------------------------------
def _local_packets_from_csv(path, speed=1.0):
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return
    ts = [float(r["timestamp"]) for r in rows]
    t0, start = ts[0], time.time()
    for r, t in zip(rows, ts):
        delay = (t - t0) / speed - (time.time() - start)
        if delay > 0:
            time.sleep(delay)
        yield [float(r[k]) for k in r if k.startswith("sc")]


def _local_packets_from_port(port, baud):
    import serial
    with serial.Serial(port, baud, timeout=1) as ser:
        while True:
            line = ser.readline().decode("utf-8", "replace").strip()
            if not line:
                continue
            rec = parse_line(line)
            if rec:
                yield rec["amps"]


def make_source(args):
    try:
        import realtime as rt
    except Exception:
        rt = None
    if args.replay:
        if rt is not None:
            return rt.packets_from_csv(args.replay, args.speed)
        return _local_packets_from_csv(args.replay, args.speed)
    if rt is not None:
        return rt.packets_from_port(args.port, args.baud)
    return _local_packets_from_port(args.port, args.baud)


def make_predictor(args, n_sub, win_len, smooth_n):
    try:
        from realtime import Predictor
    except Exception as exc:
        raise SystemExit(
            "режим модели требует scipy / scikit-learn / joblib / torch — "
            f"в этом окружении их нет ({exc}).\n"
            "Режим без модели (--model и --torch не заданы) работает без них."
        )
    return Predictor(args, n_sub, win_len, smooth_n)


def _resample(arr, cols):
    """Привести (отсчётов, поднесущих) к ровно `cols` строкам (блочное среднее)."""
    m = arr.shape[0]
    if m == cols:
        return arr
    edges = np.linspace(0, m, cols + 1)
    out = np.empty((cols, arr.shape[1]), dtype=np.float32)
    for i in range(cols):
        a = int(np.floor(edges[i]))
        b = max(int(np.ceil(edges[i + 1])), a + 1)
        out[i] = arr[a:min(b, m)].mean(axis=0)
    return out


class Feed:
    """Потокобезопасный буфер пакетов: писатель — фоновый поток, читатель — UI."""

    def __init__(self, maxlen):
        self._lock = threading.Lock()
        self._amps = deque(maxlen=max(2, int(maxlen)))
        self.total = 0                 # сколько пакетов пришло всего
        self.finished = False
        self.error = None
        self.rate = 0.0                # пакетов/с, оценка по окну 0.5 с
        self._t_rate = time.time()
        self._n_rate = 0

    def push(self, amps):
        arr = np.asarray(amps, dtype=np.float32)
        if arr.ndim != 1 or arr.size == 0:
            return
        with self._lock:
            self._amps.append(arr)
            self.total += 1
        now = time.time()
        if now - self._t_rate >= 0.5:
            self.rate = (self.total - self._n_rate) / (now - self._t_rate)
            self._t_rate, self._n_rate = now, self.total

    def snapshot(self):
        with self._lock:
            if not self._amps:
                return None
            n_sub = len(self._amps[-1])
            rows = [a for a in self._amps if len(a) == n_sub]
            if not rows:
                return None
            return np.stack(rows)


class DemoUI:
    def __init__(self, args):
        self.args = args
        self.fs = float(args.fs)
        self.win_len = max(4, int(round(args.win * self.fs)))
        self.smooth_n = max(1, int(round(args.smooth * self.fs)))
        self.history = max(1.0, float(args.history))
        self.maxlen = max(int(round(self.history * self.fs)),
                          self.win_len + self.smooth_n + 8)

        self.feed = Feed(self.maxlen)
        self.stop_event = threading.Event()
        self.source = make_source(args)
        self.thread = None
        self.anim = None

        self.fig = None
        self.n_sub = None
        self.img = None
        self.line_var = None
        self.thr_line = None
        self.fill = None
        self._vmin = self._vmax = None

        self._cal = []                 # дисперсии первых секунд (калибровка)
        self._consumed = 0
        self.baseline = None
        self._base_roll = None         # опорный уровень для режима модели
        self._ylim = None

        self.predictor = None
        self.classes = []
        self.label = None
        self.conf = 0.0
        self._last_pred = 0

        self.accent = COL_IDLE
        self.accent_bg = COL_IDLE_BG
        self.title_text = ""
        self.sub_text = ""
        self._act = 0.0                # сглаженная активность для радиолуча
        self._beam_phase = 0.0
        self._mode_key = None

    # ==================================================================
    # построение окна
    # ==================================================================
    def _build(self, n_sub):
        import matplotlib.pyplot as plt
        from matplotlib.patches import Circle, FancyBboxPatch

        self.n_sub = int(n_sub)
        plt.rcParams.update({
            "font.family": "DejaVu Sans",
            "font.size": 11,
            "text.color": COL_TEXT,
            "axes.labelcolor": COL_MUTED,
            "axes.edgecolor": COL_BORDER,
            "xtick.color": COL_MUTED,
            "ytick.color": COL_MUTED,
            "figure.facecolor": COL_WIN,
            "axes.facecolor": COL_AX,
            "savefig.facecolor": COL_WIN,
        })

        fig = plt.figure(figsize=FIG_SIZE, facecolor=COL_WIN)
        self.fig = fig
        aspect = fig.get_figwidth() / fig.get_figheight()

        gs = fig.add_gridspec(3, 2, height_ratios=[8, 56, 36],
                              width_ratios=[62, 38],
                              left=0.022, right=0.978, top=0.972, bottom=0.046,
                              hspace=0.135, wspace=0.028)
        self.ax_head = fig.add_subplot(gs[0, :])
        self.ax_left = fig.add_subplot(gs[1, 0])
        self.ax_right = fig.add_subplot(gs[1, 1])
        self.ax_bot = fig.add_subplot(gs[2, :])
        for ax in (self.ax_head, self.ax_left, self.ax_right, self.ax_bot):
            ax.set_axis_off()

        def add_card(ax, edge=COL_BORDER):
            """Карточка: скруглённый прямоугольник ровно по позиции зоны GridSpec."""
            p = ax.get_position()
            patch = FancyBboxPatch(
                (p.x0, p.y0), p.width, p.height,
                boxstyle="round,pad=0,rounding_size=%g" % CARD_ROUND,
                transform=fig.transFigure, facecolor=COL_CARD,
                edgecolor=edge, linewidth=1.2, zorder=-3, clip_on=False,
                mutation_aspect=aspect)
            fig.add_artist(patch)
            return patch

        self.card_head = add_card(self.ax_head)
        self.card_left = add_card(self.ax_left, COL_IDLE)
        self.card_right = add_card(self.ax_right)
        self.card_bot = add_card(self.ax_bot)

        self._build_header()
        self._build_status()
        self._build_beam(Circle, FancyBboxPatch)
        self._build_spectrum()
        self._build_seismograph()

    # ---------------- шапка ----------------
    def _build_header(self):
        fig = self.fig
        p = self.ax_head.get_position()
        hy = 0.5 * (p.y0 + p.y1)

        self.txt_dot = fig.text(p.x0 + 0.020, hy, "\u25cf", fontsize=11,
                                color=COL_IDLE, ha="left", va="center")
        self.txt_live = fig.text(p.x0 + 0.034, hy, "ОЖИДАНИЕ ПОТОКА…",
                                 fontsize=12.5, fontweight="bold",
                                 color=COL_MUTED, ha="left", va="center")
        self.txt_plate = fig.text(p.x0 + 0.215, hy, "", fontsize=10.5,
                                  fontweight="bold", color=COL_IDLE,
                                  ha="left", va="center",
                                  bbox=dict(boxstyle="round,pad=0.45,rounding_size=0.4",
                                            facecolor=COL_IDLE_BG,
                                            edgecolor=COL_PLATE_EDGE,
                                            linewidth=1.0))
        self.txt_brand = fig.text(p.x1 - 0.020, hy,
                                  "Wi-Fi CSI · 2 × ESP32-S3 · Канал 6 (HT20)",
                                  fontsize=11.5, color=COL_MUTED,
                                  ha="right", va="center")

    # ---------------- статус + бейдж ----------------
    def _build_status(self):
        from matplotlib.patches import FancyBboxPatch

        fig = self.fig
        p = self.ax_left.get_position()
        self._st_x = p.x0 + 0.034          # отступ бейджа от левой рамки
        self._st_y = p.y1 - 0.088          # низ бейджа: воздух сверху
        self._cy = p.y1 - 0.056            # центр крупного текста
        self._sub_y = p.y1 - 0.112

        self.badge = FancyBboxPatch(
            (self._st_x, self._st_y), 0.10, 0.05,
            boxstyle="round,pad=0,rounding_size=0.009",
            transform=fig.transFigure, facecolor=COL_IDLE_BG,
            edgecolor="none", linewidth=0, zorder=-2, clip_on=False,
            mutation_aspect=fig.get_figwidth() / fig.get_figheight())
        fig.add_artist(self.badge)

        self.txt_status = fig.text(self._st_x, self._cy, "ОЖИДАНИЕ",
                                   fontsize=28, fontweight="bold",
                                   color=COL_IDLE, ha="left", va="center")
        self.txt_sub = fig.text(self._st_x, self._sub_y,
                                "подключите плату или запустите --replay",
                                fontsize=12.5, color=COL_MUTED,
                                ha="left", va="center")

        # шкала уверенности (только в режиме модели)
        bar_x, bar_y, bar_w, bar_h = self._st_x, p.y1 - 0.150, 0.28, 0.011
        self.bar_bg = FancyBboxPatch(
            (bar_x, bar_y), bar_w, bar_h,
            boxstyle="round,pad=0,rounding_size=0.006",
            transform=fig.transFigure, facecolor="#1E2B45",
            edgecolor="none", linewidth=0, zorder=-2, clip_on=False,
            mutation_aspect=fig.get_figwidth() / fig.get_figheight())
        self.bar_fill = FancyBboxPatch(
            (bar_x, bar_y), 0.01, bar_h,
            boxstyle="round,pad=0,rounding_size=0.006",
            transform=fig.transFigure, facecolor=COL_CLASS,
            edgecolor="none", linewidth=0, zorder=-1, clip_on=False,
            mutation_aspect=fig.get_figwidth() / fig.get_figheight())
        self._bar = (bar_x, bar_y, bar_w, bar_h)
        self.bar_bg.set_visible(False)
        self.bar_fill.set_visible(False)
        self.fig.add_artist(self.bar_bg)
        self.fig.add_artist(self.bar_fill)

    # ---------------- радиолуч ----------------
    def _build_beam(self, Circle, FancyBboxPatch):
        from matplotlib.patches import FancyBboxPatch as FBP

        fig = self.fig
        p = self.ax_left.get_position()
        beam = fig.add_axes([p.x0 + 0.020, p.y0 + 0.014,
                             p.width - 0.036, p.height - 0.196])
        beam.set_xlim(0.0, 10.0)
        beam.set_ylim(-1.20, 1.20)
        beam.set_axis_off()
        self.ax_beam = beam

        def board(cx, title):
            bw, bh = 1.52, 1.06
            box = FBP((cx - bw / 2, -bh / 2), bw, bh,
                      boxstyle="round,pad=0,rounding_size=0.12",
                      facecolor=COL_PLATE, edgecolor=COL_PLATE_EDGE,
                      linewidth=1.1, zorder=3, clip_on=False,
                      mutation_aspect=1.0 + 0.30)
            beam.add_patch(box)
            beam.text(cx, 0.10, title, ha="center", va="center",
                      fontsize=12.5, fontweight="bold", color=COL_TEXT, zorder=4)
            beam.text(cx, -0.21, "ESP32-S3", ha="center", va="center",
                      fontsize=7.8, color=COL_MUTED, zorder=4)
            led = Circle((cx - bw / 2 + 0.19, bh / 2 - 0.18), 0.06,
                         facecolor=COL_IDLE, edgecolor="none", zorder=5)
            beam.add_patch(led)
            beam.plot([cx, cx], [bh / 2, bh / 2 + 0.22], color=COL_PLATE_EDGE,
                      lw=2.4, solid_capstyle="round", zorder=2)
            return box, led

        self.board_tx, self.led_tx = board(0.86, "TX")
        self.board_rx, self.led_rx = board(9.14, "RX")

        xs = np.linspace(0.0, 1.0, 420)
        self._bx0, self._bx1 = 1.66, 8.34
        self._bx = xs
        self._benv = np.sin(np.pi * xs) ** 0.55
        self._bbump = np.exp(-((xs - 0.5) / 0.21) ** 2)

        self.beam_glow, = beam.plot([], [], color=COL_IDLE, lw=11,
                                    alpha=0.09, solid_capstyle="round", zorder=2)
        self.beam_e2, = beam.plot([], [], color=COL_IDLE, lw=1.7,
                                  alpha=0.14, solid_capstyle="round", zorder=2)
        self.beam_e1, = beam.plot([], [], color=COL_IDLE, lw=2.1,
                                  alpha=0.28, solid_capstyle="round", zorder=2)
        self.beam_main, = beam.plot([], [], color=COL_IDLE, lw=2.8, alpha=1.0,
                                    solid_capstyle="round", zorder=3)

    # ---------------- спектр ----------------
    def _build_spectrum(self):
        import matplotlib

        fig = self.fig
        p = self.ax_right.get_position()
        fig.text(p.x0 + 0.018, p.y1 - 0.030, "Спектр 64 поднесущих OFDM",
                 fontsize=12, fontweight="bold", color=COL_TEXT,
                 ha="left", va="center")

        x0, x1 = p.x0 + 0.052, p.x1 - 0.052
        y0, y1 = p.y0 + 0.062, p.y1 - 0.058
        self.ax_heat = fig.add_axes([x0, y0, x1 - x0 - 0.018, y1 - y0])
        cmap = matplotlib.colormaps["magma"].copy()
        cmap.set_bad(COL_AX)                  # непрочитанные колонки — фон, без белой полосы
        self.img = self.ax_heat.imshow(
            np.zeros((self.n_sub, HISTORY_COLS), dtype=np.float32),
            origin="lower", aspect="auto", cmap=cmap,
            interpolation="nearest",
            extent=(-self.history, 0.0, -0.5, self.n_sub - 0.5))

        ax = self.ax_heat
        ax.set_facecolor(COL_AX)
        ax.set_xlim(-self.history, 0.0)
        ax.set_ylim(-0.5, self.n_sub - 0.5)
        ax.set_xlabel("время, с", fontsize=10, labelpad=3)
        ax.set_ylabel("поднесущая", fontsize=10, labelpad=4)
        ax.set_xticks([-self.history, -self.history / 2, 0.0])
        ax.set_xticklabels(["−%.0f" % self.history, "−%.0f" % (self.history / 2), "0"])
        step = max(1, self.n_sub // 4)
        ax.set_yticks(list(range(0, self.n_sub, step)))
        ax.tick_params(labelsize=8.5, length=2.5, pad=2)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        for s in ("left", "bottom"):
            ax.spines[s].set_color(COL_BORDER)
            ax.spines[s].set_linewidth(0.9)

        cax = fig.add_axes([x1 - 0.010, y0 + 0.02, 0.009, (y1 - y0) - 0.04])
        self.cbar = fig.colorbar(self.img, cax=cax)
        self.cbar.set_ticks([])
        self.cbar.outline.set_visible(False)
        cax.set_ylabel("амплитуда", fontsize=8, color=COL_MUTED, labelpad=6)

    # ---------------- сейсмограф ----------------
    def _build_seismograph(self):
        fig = self.fig
        p = self.ax_bot.get_position()
        self.txt_seis = fig.text(
            p.x0 + 0.018, p.y1 - 0.028,
            "Сейсмограф эфира: активность за последние %.0f секунд" % self.history,
            fontsize=12, fontweight="bold", color=COL_TEXT,
            ha="left", va="center")
        self.txt_index = fig.text(p.x1 - 0.018, p.y1 - 0.028, "Индекс: —",
                                  fontsize=12, fontweight="bold", color=COL_IDLE,
                                  ha="right", va="center")

        x0, x1 = p.x0 + 0.055, p.x1 - 0.018
        y0, y1 = p.y0 + 0.046, p.y1 - 0.058
        self.ax_var = fig.add_axes([x0, y0, x1 - x0, y1 - y0])
        ax = self.ax_var
        ax.set_facecolor(COL_AX)
        ax.set_xlim(-self.history, 0.0)
        ax.set_ylim(0.0, 4.0)
        ax.set_xlabel("время, с", fontsize=10, labelpad=3)
        ax.set_ylabel("активность, × к фону", fontsize=10, labelpad=4)
        ax.set_xticks([-self.history, -self.history / 2, 0.0])
        ax.set_xticklabels(["−%.0f" % self.history, "−%.0f" % (self.history / 2), "0"])
        ax.tick_params(labelsize=8.5, length=2.5, pad=2)
        from matplotlib.ticker import FuncFormatter

        ax.yaxis.set_major_formatter(FuncFormatter(
            lambda v, _p: _ru(v, 1) if abs(v - round(v)) > 1e-9 else "%.0f" % v))
        ax.grid(True, color=COL_GRID, ls=":", lw=0.9, alpha=0.6)
        ax.set_axisbelow(True)
        ax.margins(x=0)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        for s in ("left", "bottom"):
            ax.spines[s].set_color(COL_BORDER)
            ax.spines[s].set_linewidth(0.9)

        self.line_var, = ax.plot([], [], color=COL_IDLE, lw=2.4,
                                 solid_capstyle="round", zorder=3)
        self.thr_line = ax.axhline(THRESHOLD_RATIO, ls="--", lw=1.4,
                                   color=COL_MOVE, alpha=0.9, zorder=2)
        self.thr_text = ax.text(-self.history + 0.12, THRESHOLD_RATIO + 0.06,
                                "Порог движения (%s×)" % _ru(THRESHOLD_RATIO),
                                fontsize=9, color=COL_MOVE, ha="left",
                                va="bottom", zorder=5,
                                bbox=dict(boxstyle="round,pad=0.28,rounding_size=0.3",
                                          facecolor=COL_CARD, edgecolor="none",
                                          alpha=0.85))

    # ==================================================================
    # вспомогательное
    # ==================================================================
    def _measure(self, artist, fallback):
        """Правый край текста в координатах фигуры (для стыковки шапки)."""
        try:
            r = self.fig.canvas.get_renderer()
            bb = artist.get_window_extent(renderer=r)
            return bb.transformed(self.fig.transFigure.inverted()).x1
        except Exception:
            return fallback

    def _set_status(self, title, sub, accent, accent_bg):
        self.title_text, self.sub_text = title, sub
        self.accent, self.accent_bg = accent, accent_bg
        self.txt_status.set_text(title)
        self.txt_status.set_color(accent)
        self.txt_sub.set_text(sub)
        self.card_left.set_edgecolor(accent)
        self.badge.set_facecolor(accent_bg)
        self.badge.set_edgecolor(accent)
        self.badge.set_alpha(1.0)
        # бейдж подстраивается под ширину крупного текста
        try:
            bb = self.txt_status.get_window_extent(
                renderer=self.fig.canvas.get_renderer())
            bb = bb.transformed(self.fig.transFigure.inverted())
            pad_x, pad_y = 0.013, 0.007
            self.badge.set_bounds(bb.x0 - pad_x, bb.y0 - pad_y,
                                  bb.width + 2 * pad_x, bb.height + 2 * pad_y)
        except Exception:
            pass

    def _update_header(self, rate):
        if self.args.replay:
            if abs(self.args.speed - 1.0) < 0.05:
                live = "REPLAY · %.0f п/с" % self.fs
            else:
                live = "REPLAY ×%.0f · %.0f п/с" % (self.args.speed, self.fs)
        else:
            live = "В ЭФИРЕ · %.0f п/с" % rate
        self.txt_live.set_text(live)
        self.txt_dot.set_color(self.accent)
        end = self._measure(self.txt_live, 0.19)
        self.txt_plate.set_position((end + 0.016,
                                     0.5 * (self.ax_head.get_position().y0 +
                                            self.ax_head.get_position().y1)))

    def _set_mode_plate(self, text, color, bg):
        self.txt_plate.set_text(text)
        self.txt_plate.set_color(color)
        bb = self.txt_plate.get_bbox_patch()
        if bb is not None:
            bb.set_facecolor(bg)

    def _draw_beam(self, act):
        """Волна TX ~~~ RX: амплитуда, рябь и прогиб зависят от активности."""
        self._act += 0.22 * (act - self._act)
        a = float(np.clip(self._act, 0.0, 1.0))
        self._beam_phase += 0.055 * (0.55 + 2.0 * a)
        ph = self._beam_phase

        amp = (0.14 + 0.42 * a) * (1.0 + 0.06 * np.sin(ph * 1.7))
        cycles = 2.1 + 3.1 * a
        bend = 0.42 * a * np.sin(ph * 2.0)
        wob = 1.0 + 0.10 * a * np.sin(ph * 3.1)

        span = self._bx1 - self._bx0
        x = self._bx0 + self._bx * span
        base = amp * self._benv * np.sin(2 * np.pi * cycles * self._bx + ph)
        mid = bend * self._bbump * wob

        y_main = base + mid
        y_e1 = 0.72 * amp * self._benv * np.sin(2 * np.pi * cycles * self._bx
                                                + ph + 0.55) + 0.86 * mid
        y_e2 = 0.46 * amp * self._benv * np.sin(2 * np.pi * cycles * self._bx
                                                + ph + 1.05) + 0.70 * mid

        col = self.accent
        self.beam_main.set_data(x, y_main)
        self.beam_e1.set_data(x, y_e1)
        self.beam_e2.set_data(x, y_e2)
        self.beam_glow.set_data(x, y_main)
        for ln in (self.beam_main, self.beam_e1, self.beam_e2, self.beam_glow):
            ln.set_color(col)
        self.led_tx.set_facecolor(col)
        self.led_rx.set_facecolor(col)

    # ==================================================================
    # кадр
    # ==================================================================
    def draw(self, _frame=None):
        snap = self.feed.snapshot()
        if snap is None or len(snap) < 2:
            self._set_status("ОЖИДАНИЕ ПОТОКА CSI…",
                             "подключите плату или запустите --replay",
                             COL_WAIT, COL_WAIT_BG)
            self._update_header(0.0)
            self._draw_beam(0.0)
            return ()

        m = len(snap)
        if self.smooth_n > 1:
            sm = moving_average(snap, self.smooth_n)
        else:
            sm = snap
        var = sm.var(axis=1).astype(np.float32)
        t = (np.arange(m) - (m - 1)) / self.fs

        # калибровка фона (только сенсорный режим): дисперсия первых 3 с
        need = max(4, int(round(CAL_SECONDS * self.fs)))
        if self.predictor is None and self.baseline is None:
            new = min(self.feed.total - self._consumed, m)
            if new > 0:
                self._cal.extend(var[-new:].tolist())
                self._consumed = self.feed.total
            if len(self._cal) >= need:
                self.baseline = float(np.median(self._cal[:need])) or 1e-6

        # тепловая карта: фиксированная сетка колонок, время по X
        cols = int(round((m / self.fs) / self.history * HISTORY_COLS))
        cols = int(np.clip(cols, 1, HISTORY_COLS))
        canvas = np.full((self.n_sub, HISTORY_COLS), np.nan, dtype=np.float32)
        canvas[:, HISTORY_COLS - cols:] = _resample(sm, cols).T
        self.img.set_data(canvas)

        lo, hi = np.nanpercentile(canvas, [3, 97])
        if not np.isfinite(lo) or not np.isfinite(hi) or hi - lo < 1e-6:
            lo, hi = float(np.nanmin(canvas)), float(np.nanmax(canvas)) + 1e-6
        if self._vmin is None:
            self._vmin, self._vmax = float(lo), float(hi)
        else:                                  # сглаживание контраста, без мигания
            self._vmin = 0.8 * self._vmin + 0.2 * float(lo)
            self._vmax = 0.8 * self._vmax + 0.2 * float(hi)
        if self._vmax - self._vmin < 1e-6:
            self._vmax = self._vmin + 1e-6
        self.img.set_clim(self._vmin, self._vmax)

        # опорный уровень: калибровка сенсора или медленная медиана в режиме модели
        if self.baseline is not None:
            base = self.baseline
        else:
            med = float(np.median(var)) or 1e-6
            if self._base_roll is None:
                self._base_roll = med
            else:
                self._base_roll = 0.97 * self._base_roll + 0.03 * med
            base = max(self._base_roll, 1e-6)

        ratio = (var / base).astype(np.float32)
        k = max(1, int(round(0.5 * self.fs)))
        cur_ratio = float(np.median(ratio[-k:]))
        ratio_s = smooth1d(ratio, max(1, int(round(0.15 * self.fs))))

        # сейсмограф: линия + заливка
        col = COL_MOVE if (self.predictor is None and cur_ratio > THRESHOLD_RATIO) \
            else (COL_MOVE if cur_ratio > THRESHOLD_RATIO * 1.4 else COL_IDLE)
        if self.fill is not None:
            self.fill.remove()
            self.fill = None
        self.fill = self.ax_var.fill_between(t, 0.0, ratio_s, color=col, alpha=0.18,
                                            lw=0, zorder=2)
        self.line_var.set_data(t, ratio_s)
        self.line_var.set_color(col)
        self.txt_index.set_color(col)
        self.txt_index.set_text("Индекс: %s×" % _ru(cur_ratio))

        top = float(np.percentile(ratio_s, 99.5)) * 1.12
        target = max(3.4, top)
        if self.predictor is None:
            self.thr_line.set_visible(True)
            self.thr_text.set_visible(True)
            target = max(target, THRESHOLD_RATIO * 1.30)
        else:
            self.thr_line.set_visible(False)
            self.thr_text.set_visible(False)
        if self._ylim is None:
            self._ylim = target
        else:
            self._ylim = 0.88 * self._ylim + 0.12 * target
        self.ax_var.set_ylim(0.0, max(self._ylim, 1e-6))

        if self.predictor is None:
            self._update_sensor(cur_ratio)
        else:
            self._update_model(sm)

        self._draw_beam(float(np.clip((cur_ratio - 1.0) / 2.5, 0.0, 1.0)))
        self._update_header(self.feed.rate)
        return ()

    def _update_sensor(self, ratio):
        if self.baseline is None:
            self._set_status(
                "КАЛИБРОВКА ФОНА…",
                "Держите помещение неподвижным · %d/%d пакетов"
                % (len(self._cal), int(CAL_SECONDS * self.fs)),
                COL_WAIT, COL_WAIT_BG)
            return
        if ratio > THRESHOLD_RATIO:
            self._set_status("ДВИЖЕНИЕ  ×%s" % _ru(ratio),
                             "Зафиксировано возмущение Wi-Fi между платами",
                             COL_MOVE, COL_MOVE_BG)
        else:
            self._set_status("ПОКОЙ",
                             "Радиоканал стабилен, движения нет",
                             COL_IDLE, COL_IDLE_BG)

    def _update_model(self, sm):
        m = len(sm)
        step = max(4, int(round(0.2 * self.fs)))
        if m >= self.win_len + self.smooth_n and self.feed.total - self._last_pred >= step:
            window = sm[-self.win_len:].T
            try:
                label, conf = self.predictor.predict(window)
            except Exception as exc:
                self._set_status("ОШИБКА МОДЕЛИ: %s" % exc,
                                 "проверьте окно и признаки", COL_MOVE, COL_MOVE_BG)
                return
            self._last_pred = self.feed.total
            self.conf = float(conf)
            self.label = label
        if self.label is None:
            self._set_status("ОЖИДАНИЕ ОКНА…",
                             "накапливаем %.1f с данных для модели" % self.args.win,
                             COL_WAIT, COL_WAIT_BG)
            self.bar_bg.set_visible(False)
            self.bar_fill.set_visible(False)
            return
        self._set_status("КЛАСС: %s  (%.0f %%)" % (self.label, 100.0 * self.conf),
                         "Классификация по 64 поднесущим · окно %.1f с" % self.args.win,
                         COL_CLASS, COL_CLASS_BG)
        bx, by, bw, _bh = self._bar
        self.bar_bg.set_visible(True)
        self.bar_fill.set_visible(True)
        self.bar_fill.set_bounds(bx, by, max(0.012, bw * float(np.clip(self.conf, 0, 1))),
                                 self._bar[3])

    # ==================================================================
    # запуск
    # ==================================================================
    def start(self):
        import matplotlib.pyplot as plt

        self.thread = threading.Thread(target=self._reader, daemon=True,
                                       name="csi-reader")
        self.thread.start()

        deadline = time.time() + 10.0          # ждём первый пакет: нужен n_sub
        while self.feed.total < 1 and time.time() < deadline:
            if self.feed.error is not None:
                break
            time.sleep(0.02)
        if self.feed.total < 1:
            err = self.feed.error or "таймаут 10 с — данные не пришли"
            print("нет данных из источника: %s" % err, file=sys.stderr)
            self.stop()
            return 1

        self._build(len(self.feed.snapshot()[0]))

        if self.args.model or self.args.torch:
            self.predictor = make_predictor(self.args, self.n_sub,
                                            self.win_len, self.smooth_n)
            self.classes = list(self.predictor.classes)
            self._set_mode_plate("МОДЕЛЬ 1D-CNN" if self.args.torch
                                 else "МОДЕЛЬ RANDOM FOREST", COL_CLASS, COL_CLASS_BG)
        else:
            self._set_mode_plate("СЕНСОР (БЕЗ МОДЕЛИ)", COL_IDLE, COL_IDLE_BG)

        src = ("replay %s ×%.0f" % (os.path.basename(self.args.replay), self.args.speed)
               if self.args.replay else "живой поток %s" % self.args.port)
        self.fig.canvas.mpl_connect("close_event", lambda _e: self.stop())

        from matplotlib.animation import FuncAnimation

        if self.args.headless_frames:
            for _ in range(int(self.args.headless_frames)):
                self.draw()
                time.sleep(1.0 / FPS_UI)
            self.draw()
            if self.args.save_frame:
                self.fig.savefig(self.args.save_frame, dpi=110,
                                 facecolor=self.fig.get_facecolor())
                print("кадр сохранён: %s (%s)" % (
                    self.args.save_frame, os.path.getsize(self.args.save_frame)))
            print("headless: кадров %d, пакетов %d, статус «%s», источник: %s" % (
                self.args.headless_frames, self.feed.total, self.title_text, src))
            self.stop()
            plt.close(self.fig)
            return 0

        print("окно открыто: %s, поднесущих %d, режим %s" % (
            src, self.n_sub,
            "модель" if self.predictor else "сенсор (ПОКОЙ/ДВИЖЕНИЕ)"))
        self.anim = FuncAnimation(self.fig, self.draw, interval=int(1000 / FPS_UI),
                                  blit=False, cache_frame_data=False)
        try:
            plt.show()
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()
            if self.args.save_frame:
                self.fig.savefig(self.args.save_frame, dpi=110,
                                 facecolor=self.fig.get_facecolor())
            plt.close(self.fig)
        return 0

    def _reader(self):
        try:
            for amps in self.source:
                if self.stop_event.is_set():
                    break
                self.feed.push(amps)
        except Exception as exc:           # порт занят, файл пропал и т. п.
            self.feed.error = exc
        finally:
            self.feed.finished = True

    def stop(self):
        self.stop_event.set()


def build_parser():
    ap = argparse.ArgumentParser(
        description="Живая визуализация Wi-Fi CSI: статус, радиолуч, спектр, сейсмограф",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--port", help="последовательный порт, например /dev/ttyACM0")
    src.add_argument("--replay", help="CSV-файл вместо порта (проверка без железа)")
    ap.add_argument("--baud", type=int, default=921600, help="скорость порта")
    ap.add_argument("--speed", type=float, default=1.0, help="ускорение --replay")
    ap.add_argument("--fs", type=float, required=True, help="пакетов в секунду")
    ap.add_argument("--win", type=float, default=1.0, help="окно модели, с")
    ap.add_argument("--smooth", type=float, default=0.3, help="сглаживание, с")
    ap.add_argument("--history", type=float, default=10.0,
                    help="глубина истории на экране, с")
    mdl = ap.add_mutually_exclusive_group()
    mdl.add_argument("--model", help="путь к .joblib (Random Forest)")
    mdl.add_argument("--torch", help="путь к .pt (1D-CNN)")
    ap.add_argument("--headless-frames", type=int, default=0, metavar="N",
                    help="прокрутить N кадров без окна и выйти")
    ap.add_argument("--save-frame", metavar="PATH",
                    help="сохранить итоговый кадр в PNG")
    return ap


def main():
    args = build_parser().parse_args()
    if args.fs <= 0:
        raise SystemExit("--fs должен быть > 0")
    if args.history <= 0:
        raise SystemExit("--history должен быть > 0")
    if args.headless_frames < 0:
        raise SystemExit("--headless-frames должен быть >= 0")
    if args.save_frame:
        d = os.path.dirname(os.path.abspath(args.save_frame))
        os.makedirs(d, exist_ok=True)
    return DemoUI(args).start()


if __name__ == "__main__":
    sys.exit(main())
