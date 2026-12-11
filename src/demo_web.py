#!/usr/bin/env python3
"""Веб-дашборд Wi-Fi CSI в браузере: shadcn/ui (Zinc Dark), без Node.js.

Один файл: страница (HTML/CSS/JS) встроена в скрипт, поток данных идёт
через Server-Sent Events (~18 Гц). Внешние зависимости — только стандартная
библиотека Python, numpy и pyserial; фронтенд — ванильный Canvas 2D.

Экран (три зоны):
  * шапка — пульсирующая точка, «В ЭФИРЕ · 96 п/с» / «REPLAY · 50 п/с»,
    бейдж режима (Сенсор / Random Forest / 1D-CNN), справа — состав стенда;
  * верхний ряд 60/40 — статус канала с живым радиолучом TX ~~~ RX
    (Canvas, 60 кадров/с) и тепловая карта спектра 64 поднесущих (Canvas);
  * нижняя полоса — «сейсмограф эфира»: активность × к фону за --history
    секунд, градиентная заливка и пунктирный порог движения.

Два режима:
  * без модели (--port/--replay без --model/--torch) — сенсор: ПОКОЙ /
    ДВИЖЕНИЕ по адаптивному порогу (медиана дисперсии первых 3 с фона ×2.5);
  * с моделью (--model rf.joblib или --torch cnn_model.pt) — класс и
    уверенность из Predictor (src/realtime.py), окно --win, сглаживание --smooth.

Примеры:
    python src/demo_web.py --port /dev/ttyUSB0 --baud 921600 --fs 96
    python src/demo_web.py --replay /tmp/demo_ui_smoke.csv --fs 50 --speed 20
    python src/demo_web.py --smoke-test --replay /tmp/demo_ui_smoke.csv --fs 50

Пайплайн совпадает с обучением и с src/demo_ui.py: тот же moving_average
из preprocess.py, тот же Predictor из realtime.py, те же калибровка фона и
сглаживание. Чтение потока — в фоновом потоке (deque под Lock), расчёт
кадра — в отдельном потоке, браузер получает готовый JSON.

Запись с экрана:
  * POST /api/record/start {"label": ...} — открывает
    data/raw/live_YYYYMMDD_HHMMSS_<label>.csv;
  * POST /api/record/stop — flush + fsync, возвращает файл, пакеты, время;
  * GET /api/record/download — отдаёт последний записанный CSV вложением.
  CSV пишется из того же потока, что читает порт, колонки и формат —
  timestamp,label,rssi,sc0..scN-1, как у src/serial_reader.py, поэтому файлы
  сразу принимают preprocess.py, analyze_week5.py и --replay.

Переключатель режима: POST /api/mode {"mode": "model"|"sensor"} меняет
отображение между классом 1D-CNN и физическим ПОКОЙ/ДВИЖЕНИЕ без перезапуска.
Если окно живого потока не совпадает с обученным (поднесущих / отсчётов),
движок приводит его линейной интерполяцией — инференс без shape mismatch.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import sys
import threading
import time
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import numpy as np

SRC_DIR = os.path.dirname(os.path.abspath(__file__))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

TICK_HZ = 18.0                                # частота кадров SSE, кадров/с
CAL_SECONDS = 3.0                             # калибровка фона, с
THRESHOLD_RATIO = 2.5                         # порог ДВИЖЕНИЕ к фону
SEIS_POINTS = 280                             # точек сейсмографа в кадре
HEAT_COLS = 480                               # колонок тепловой карты на клиенте
REC_LABELS = ("none", "empty", "walk", "wave", "sit", "fall")
DEFAULT_RAW_DIR = os.path.join("data", "raw")  # как у serial_reader.py


# --------------------------------------------------------------------------
# Пайплайн из репозитория. Берём канонические куски, если окружение полное,
# иначе — локальные копии того же алгоритма (обработка обязана совпадать
# с обучением: то же окно, то же сглаживание).
# --------------------------------------------------------------------------
try:                                          # pragma: no cover
    from preprocess import moving_average as _repo_moving_average
except Exception:                             # нет pandas и т. п.
    _repo_moving_average = None


def _local_moving_average(x, win):
    """Скользящее среднее по оси 0, края — отражением (без провала в 0)."""
    import numpy as npn

    arr = npn.asarray(x, dtype=npn.float32)
    win = max(1, int(win))
    if win <= 1 or arr.ndim != 2:
        return arr
    pad = win // 2
    mode = "reflect" if arr.shape[0] > pad else "edge"
    xp = npn.pad(arr, ((pad, pad), (0, 0)), mode=mode)
    c = npn.cumsum(npn.pad(xp, ((1, 0), (0, 0)), axis=0), axis=0, dtype=npn.float32)
    out = (c[win:] - c[:-win]) / float(win)
    return out[:arr.shape[0]]


def moving_average(x, win):
    """Сглаживание окном `win`: preprocess.py, иначе локальная копия."""
    if _repo_moving_average is not None:
        return _repo_moving_average(x, win)
    return _local_moving_average(x, win)


def smooth1d(x, win):
    """Скользящее среднее по одному ряду, края — отражением."""
    arr = np.asarray(x, dtype=np.float32)
    win = max(1, int(win))
    if win <= 1 or arr.size < 3:
        return arr
    pad = min(win // 2, arr.size - 1)
    xp = np.pad(arr, (pad, pad), mode="reflect")
    k = np.ones(win, dtype=np.float32) / float(win)
    out = np.convolve(xp, k, mode="same")
    return out[pad:pad + arr.size].astype(np.float32)


def _ru(value, nd=1):
    """Число по-русски: запятая как десятичный разделитель."""
    return (("%." + str(nd) + "f") % float(value)).replace(".", ",")


def _downsample(y, n):
    """Привести ряд к ровно `n` точкам (блочное среднее)."""
    m = len(y)
    if m <= n:
        return np.asarray(y, dtype=np.float32)
    edges = np.linspace(0, m, n + 1)
    out = np.empty(n, dtype=np.float32)
    for i in range(n):
        a = int(math.floor(edges[i]))
        b = max(int(math.ceil(edges[i + 1])), a + 1)
        out[i] = float(np.mean(y[a:min(b, m)]))
    return out


def make_source(args):
    """Источник пакетов: CSV-реплей или последовательный порт.

    Локальные генераторы отдают (амплитуды, rssi) — rssi нужен, чтобы запись
    с экрана совпадала с CSV от src/serial_reader.py. Генераторы из
    realtime.py дают только амплитуды и остаются запасным путём.
    """
    if args.replay:
        return _local_packets_from_csv(args.replay, args.speed,
                                       loop=getattr(args, "loop", False))
    return _local_packets_from_port(args.port, args.baud)


def _split_packet(pkt):
    """Источник может отдать (амплитуды, rssi) или только амплитуды."""
    if isinstance(pkt, tuple):
        return pkt[0], pkt[1]
    return pkt, None


def _local_packets_from_csv(path, speed=1.0, loop=False):
    """Копия realtime.packets_from_csv: DictReader, колонки sc*, темп по timestamp.

    Отдаёт (амплитуды, rssi): запись с экрана реплея сохраняет rssi колонку.
    loop=True — на сцене запись повторяется по кругу без паузы и без
    «поток завершён»: темп каждого прохода считается заново от его начала.
    """
    def gen():
        with open(path, newline="") as fh:
            rows = list(csv.DictReader(fh))
        if not rows:
            return
        ts = [float(r["timestamp"]) for r in rows]
        while True:
            t0 = ts[0]
            start = time.time()
            for r, t in zip(rows, ts):
                delay = (t - t0) / speed - (time.time() - start)
                if delay > 0:
                    time.sleep(delay)
                amps = np.asarray([float(r[k]) for k in r if k.startswith("sc")],
                                  dtype=np.float32)
                rssi = r.get("rssi")
                try:
                    rssi = int(float(rssi)) if rssi not in (None, "") else None
                except ValueError:
                    rssi = None
                yield amps, rssi
            if not loop:
                return

    return gen()


def _local_packets_from_port(port, baud):
    """Копия realtime.packets_from_port: pyserial + parse_line из serial_reader."""
    import serial
    from serial_reader import parse_line

    def gen():
        with serial.Serial(port, int(baud), timeout=1) as ser:
            while True:
                line = ser.readline().decode("utf-8", "replace").strip()
                if not line:
                    continue
                rec = parse_line(line)
                if rec:
                    yield (np.asarray(rec["amps"], dtype=np.float32),
                           rec.get("rssi"))

    return gen()


def make_predictor(args, n_sub, win_len, smooth_n):
    try:
        from realtime import Predictor
    except Exception as exc:
        raise SystemExit(
            "режим модели требует scikit-learn / joblib / torch — в этом "
            "окружении их нет (%s).\nРежим без модели (--model и --torch не "
            "заданы) работает без них." % exc)
    return Predictor(args, n_sub, win_len, smooth_n)


def model_expect_shape(args):
    """Форма окна (поднесущих, отсчётов), на которой обучена модель.

    train_cnn.py кладёт в чекпойнт "shape": list(X.shape[1:]) — то есть
    ровно то, что Predictor передаёт в CsiNet. Читаем до первого инференса,
    чтобы заранее понять, нужен ли ресемплинг живого окна.
    """
    if not args.torch:
        return None
    try:
        import torch
        ckpt = torch.load(args.torch, map_location="cpu")
        shape = ckpt.get("shape")
        if shape and len(shape) == 2:
            return int(shape[0]), int(shape[1])
    except Exception:
        return None
    return None


def fit_window(window, expect):
    """Привести окно (поднесущих, отсчётов) к форме, ожидаемой моделью.

    Живой поток ESP32-S3 даёт 64 поднесущих и ~96 пакетов/с: при --win 1.0
    это окно 64×96. Модель могла учиться на другом числе поднесущих или
    другой длине окна — без приведения torch падает на shape mismatch.
    Приводим линейной интерполяцией: по оси поднесущих (полосы частот) и по
    оси времени (ресемплинг окна в те же секунды). Значения амплитуд
    физически сопоставимы, поэтому интерполяция не искажает масштаб.
    """
    arr = np.asarray(window, dtype=np.float32)
    if arr.ndim != 2:
        raise ValueError("окно должно быть 2-D (поднесущих, отсчётов)")
    n_sub, n_t = arr.shape
    e_sub, e_t = int(expect[0]), int(expect[1])
    if n_sub != e_sub:
        src = np.linspace(0.0, 1.0, n_sub, dtype=np.float32)
        dst = np.linspace(0.0, 1.0, e_sub, dtype=np.float32)
        arr = np.stack([np.interp(dst, src, arr[:, j]).astype(np.float32)
                        for j in range(n_t)], axis=1)
    if n_t != e_t:
        src_t = np.linspace(0.0, n_t - 1, n_t, dtype=np.float32)
        dst_t = np.linspace(0.0, n_t - 1, e_t, dtype=np.float32)
        arr = np.stack([np.interp(dst_t, src_t, row).astype(np.float32)
                        for row in arr])
    return np.ascontiguousarray(arr, dtype=np.float32)


def safe_label(label):
    """Метка класса -> безопасный фрагмент имени файла."""
    text = re.sub(r"[^A-Za-z0-9_-]+", "_", str(label or "none")).strip("_")
    return (text or "none")[:24]


class Recorder:
    """Запись живого потока CSI в CSV формата src/serial_reader.py.

    Вызывается из потока приёма на каждый пакет: под Lock только запись
    строки в буфер файла, ни флаша, ни fsync на горячем пути — SSE /events
    и расчёт кадра не тормозят. Сброс на диск делает stop().
    """

    def __init__(self, raw_dir, fs):
        self.raw_dir = raw_dir or DEFAULT_RAW_DIR
        self.fs = float(fs)
        self._lock = threading.Lock()
        self._fh = None
        self._writer = None
        self.n_sub = None
        self.label = "none"
        self.path = None
        self.last_path = None
        self.rows = 0
        self.skipped = 0
        self.t0 = None
        self.t1 = None

    # ---------------- состояние для SSE ----------------
    def state(self):
        with self._lock:
            active = self._fh is not None
            if active and self.t0 is not None:
                sec = time.time() - self.t0
            elif self.t0 is not None and self.t1 is not None:
                sec = self.t1 - self.t0
            else:
                sec = 0.0
            return {
                "rec": active,
                "rec_rows": self.rows,
                "rec_sec": round(sec, 1),
                "rec_label": self.label,
                "rec_skipped": self.skipped,
                "last_file": (os.path.basename(self.last_path)
                              if self.last_path else ""),
            }

    def start(self, label):
        label = safe_label(label)
        os.makedirs(self.raw_dir, exist_ok=True)
        with self._lock:
            if self._fh is not None:
                raise RuntimeError("запись уже идёт: %s"
                                   % os.path.basename(self.path))
            name = "live_%s_%s.csv" % (time.strftime("%Y%m%d_%H%M%S"), label)
            path = os.path.join(self.raw_dir, name)
            self._fh = open(path, "w", newline="", encoding="utf-8")
            self._writer = None
            self.n_sub = None
            self.label = label
            self.path = path
            self.rows = 0
            self.skipped = 0
            self.t0 = time.time()
            self.t1 = None
            return os.path.basename(path)

    def write(self, amps, rssi=None):
        """Одна строка CSV: timestamp,label,rssi,sc0..scN-1 (как serial_reader)."""
        with self._lock:
            fh = self._fh
            if fh is None:
                return
            n = len(amps)
            if self._writer is None:
                self.n_sub = n
                self._writer = csv.writer(fh)
                self._writer.writerow(["timestamp", "label", "rssi"]
                                      + ["sc%d" % i for i in range(n)])
            elif n != self.n_sub:                 # другая раскладка поднесущих
                self.skipped += 1
                return
            try:
                rssi_txt = "" if rssi is None else str(int(rssi))
            except (TypeError, ValueError):
                rssi_txt = ""
            self._writer.writerow(
                ["%.6f" % time.time(), self.label, rssi_txt]
                + ["%.4f" % float(a) for a in amps])
            self.rows += 1

    def stop(self):
        with self._lock:
            fh, self._fh = self._fh, None
            self._writer = None
            if fh is None:
                return {"ok": False, "error": "запись не идёт",
                        "file": "", "rows": 0, "sec": 0.0}
            t1 = time.time()
            self.t1 = t1
            t0 = self.t0 if self.t0 is not None else t1
            self.last_path = self.path
            try:
                fh.flush()
                os.fsync(fh.fileno())
            finally:
                fh.close()
            if self.rows == 0:
                # поток не дал ни одного пакета — пустой CSV не оставляем
                empty = str(self.path or "")
                try:
                    os.remove(empty)
                except OSError:
                    pass
                return {"ok": False,
                        "error": "запись пустая: за %.1f с не пришло ни одного "
                                 "пакета CSI" % max(0.0, t1 - t0),
                        "file": "", "rows": 0,
                        "sec": round(t1 - t0, 2)}
            return {
                "ok": True,
                "file": os.path.basename(self.path),
                "path": self.path,
                "rows": self.rows,
                "sec": round(self.t1 - self.t0, 2),
                "skipped": self.skipped,
                "label": self.label,
                "n_sub": (0 if self.n_sub is None else int(self.n_sub)),
            }

    def close(self):
        try:
            self.stop()
        except Exception:
            pass


class Feed:
    """Потокобезопасный буфер пакетов: писатель — фоновый поток, читатель — движок."""

    def __init__(self, maxlen):
        self._lock = threading.Lock()
        self._amps = deque(maxlen=max(2, int(maxlen)))
        self.total = 0
        self.finished = False
        self.error = None
        self.rate = 0.0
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
            if len(rows) < 2:
                return None
            return np.stack(rows)


# ==========================================================================
# движок: считает состояние и публикует кадры для SSE
# ==========================================================================
class Engine:
    """Считает кадр состояния TICK_HZ раз в секунду и держит последний снимок."""

    def __init__(self, args, feed, recorder=None):
        self.args = args
        self.feed = feed
        self.recorder = recorder
        self.fs = float(args.fs)
        self.history = max(1.0, float(args.history))
        self.win_len = max(4, int(round(args.win * self.fs)))
        self.smooth_n = max(1, int(round(args.smooth * self.fs)))
        self.model_mode = bool(args.model or args.torch)   # модель загружена
        self.view_mode = "model" if self.model_mode else "sensor"
        self.model_ready = False
        self.model_shape = None                            # (поднесущих, отсчётов)
        self.adapt_note = ""

        self.mode_lock = threading.Lock()

        self.n_sub = 0
        self.predictor = None
        self.classes = []
        self.label = None
        self.conf = 0.0
        self.probs = {}                                    # вероятности по классам
        self._last_pred = 0

        self._cal = []
        self._consumed = 0
        self.baseline = None
        self._base_roll = None
        self._ylim = None
        self._vmin = None
        self._vmax = None
        self._sub_base = None      # фон каждой поднесущей (для тепловой карты)
        self._sub_scale = None     # её собственный разброс в покое
        self._recal = threading.Event()                    # запрос «Сброс фона»

        self.tone = "wait"
        self.status = "ОЖИДАНИЕ ПОТОКА CSI…"
        self.sub = "подключите плату или запустите --replay"
        self.err = None

        self.stop = threading.Event()
        self._cond = threading.Condition()
        self._frame = None
        self._seq = 0

    # ---------------- публикация ----------------
    def _publish(self, frame):
        with self._cond:
            self._seq += 1
            frame["seq"] = self._seq
            frame["ts"] = round(time.time(), 3)
            self._frame = frame
            self._cond.notify_all()

    def current_frame(self):
        with self._cond:
            return self._frame

    def next_frame(self, after, timeout=1.0):
        """Следующий кадр новее `after`; None по таймауту (для keep-alive)."""
        with self._cond:
            if self._seq > after:
                return self._frame
            self._cond.wait(timeout)
            if self._seq > after:
                return self._frame
            return None

    def _base_frame(self):
        need = max(4, int(round(CAL_SECONDS * self.fs)))
        frame = {
            "mode": "model" if self.view_mode == "model" else "sensor",
            "model_available": self.model_mode,
            "model_ready": self.model_ready,
            "adapt": self.adapt_note,
            "tone": self.tone,
            "status": self.status,
            "sub": self.sub,
            "ratio": 0.0,
            "col": [],
            "vmin": 0.0,
            "vmax": 1.0,
            "seis": [],
            "seis_span": 0.0,
            "ylim": max(3.4, THRESHOLD_RATIO * 1.3),
            "thr": None if self.view_mode == "model" else THRESHOLD_RATIO,
            "pps": round(self.feed.rate, 1),
            "fs": self.fs,
            "n_sub": self.n_sub,
            "history": self.history,
            "label": self.label,
            "conf": round(self.conf, 4),
            "probs": {k: round(float(v), 4) for k, v in self.probs.items()},
            "classes": list(self.classes),
            "calib": [self.baseline is not None, len(self._cal), need],
            "done": bool(self.feed.finished),
            "err": self.err or (str(self.feed.error) if self.feed.error else None),
        }
        if self.recorder is not None:
            frame.update(self.recorder.state())
        return frame

    # ---------------- цикл ----------------
    def run(self):
        period = 1.0 / TICK_HZ
        while not self.stop.is_set():
            t0 = time.time()
            try:
                self.tick()
            except Exception as exc:          # кадр не должен ронять демо
                self.tone, self.err = "move", "ошибка расчёта: %s" % exc
                self.status = "ОШИБКА РАСЧЁТА"
                self.sub = str(exc)
                try:
                    self._publish(self._base_frame())
                except Exception:
                    pass
            dt = period - (time.time() - t0)
            if dt > 0:
                self.stop.wait(dt)

    def tick(self):
        if self._recal.is_set():
            self._recal.clear()
            self._reset_calibration()
        snap = self.feed.snapshot()
        if snap is None:
            self._publish(self._base_frame())
            return

        m = len(snap)
        sm = moving_average(snap, self.smooth_n) if self.smooth_n > 1 else snap
        sm = np.asarray(sm, dtype=np.float32)
        if self.n_sub == 0:
            self.n_sub = int(sm.shape[1])
            if self.model_mode:
                self.predictor = make_predictor(self.args, self.n_sub,
                                                self.win_len, self.smooth_n)
                self.classes = list(self.predictor.classes)
                self.model_shape = model_expect_shape(self.args)
                self.model_ready = True
                if (self.model_shape
                        and self.model_shape != (self.n_sub, self.win_len)):
                    # живой поток не совпал с обученным окном — приводим
                    self.adapt_note = "%d×%d → %d×%d" % (
                        self.n_sub, self.win_len,
                        self.model_shape[0], self.model_shape[1])

        var = sm.var(axis=1).astype(np.float32)
        need = max(4, int(round(CAL_SECONDS * self.fs)))

        # калибровка фона — всегда: нужна и сенсору, и переключению режима
        if self.baseline is None:
            new = int(min(self.feed.total - self._consumed, m))
            if new > 0:
                self._cal.extend(var[-new:].tolist())
                self._consumed = self.feed.total
            if len(self._cal) >= need:
                self.baseline = float(np.median(self._cal[:need])) or 1e-6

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

        # текущая колонка спектра: короткое среднее последних пакетов
        kc = max(1, int(round(0.12 * self.fs)))
        col_raw = sm[-kc:].mean(axis=0).astype(np.float32)

        # --- тепловая карта: каждая поднесущая нормируется к своему фону ---
        # Сырые амплитуды разных поднесущих различаются в разы (у ESP32-S3
        # вторая половина 128-точечного отчёта всегда ярче), поэтому общая
        # нормировка по кадру оставляла статичную яркую полосу и гасила
        # движение. Считаем отклонение каждой поднесущей от её собственного
        # скользящего базового уровня в единицах её же разброса (MAD), затем
        # мягко клиппируем tanh: шум покоя уходит в 0, движение насыщается в 1.
        if self._sub_base is None or self._sub_base.shape != col_raw.shape:
            self._sub_base = np.median(sm, axis=0).astype(np.float32)
            dev = np.abs(sm - self._sub_base)
            self._sub_scale = np.maximum(
                np.median(dev, axis=0).astype(np.float32) * 1.4826, 1e-4)
        res = col_raw - self._sub_base
        z = res / np.maximum(self._sub_scale, 1e-4)
        heat = np.tanh(np.maximum(np.abs(z) - 1.3, 0.0) / 2.4).astype(np.float32)
        # база и масштаб подстраиваются только там, где движения нет: иначе
        # длинная ходьба «съедает» контраст за десяток секунд
        gate = np.abs(z) < 2.5
        self._sub_base[gate] += 0.02 * res[gate]
        self._sub_scale[gate] += 0.02 * (np.abs(res[gate]) - self._sub_scale[gate])
        self._sub_scale = np.maximum(self._sub_scale, 1e-4)
        col = heat

        # вертикальный масштаб сейсмографа
        top = float(np.percentile(ratio_s, 99.5)) * 1.12
        target = max(3.4, top)
        if self.view_mode != "model":
            target = max(target, THRESHOLD_RATIO * 1.30)
        self._ylim = target if self._ylim is None else 0.88 * self._ylim + 0.12 * target

        if self.view_mode == "model" and self.model_ready:
            self._model_status(sm)
        else:
            self._sensor_status(cur_ratio)

        span = (m - 1) / self.fs
        ys = _downsample(ratio_s, SEIS_POINTS)

        frame = self._base_frame()
        frame.update({
            "ratio": round(cur_ratio, 3),
            "col": [round(float(v), 3) for v in col],
            "vmin": 0.0,                       # карта нормирована по поднесущим
            "vmax": 1.0,
            "seis": [round(float(v), 3) for v in ys],
            "seis_span": round(span, 3),
            "ylim": round(float(max(self._ylim, 1e-6)), 3),
            "pps": round(self.feed.rate, 1),
        })
        self._publish(frame)

    # ---------------- статусы ----------------
    def _sensor_status(self, ratio):
        if self.baseline is None:
            need = max(4, int(round(CAL_SECONDS * self.fs)))
            self.tone = "wait"
            self.status = "КАЛИБРОВКА ФОНА…"
            self.sub = "Держите помещение неподвижным · %d/%d пакетов" % (
                min(len(self._cal), need), need)
            return
        if ratio > THRESHOLD_RATIO:
            self.tone = "move"
            self.status = "ДВИЖЕНИЕ ×%s" % _ru(ratio)
            self.sub = "Зафиксировано возмущение Wi-Fi между платами"
        else:
            self.tone = "idle"
            self.status = "ПОКОЙ"
            self.sub = "Радиоканал стабилен, движения нет"

    def _model_status(self, sm):
        m = len(sm)
        step = max(4, int(round(0.2 * self.fs)))
        pred = self.predictor
        if (pred is not None and m >= self.win_len + self.smooth_n
                and self.feed.total - self._last_pred >= step):
            window = sm[-self.win_len:].T
            if self.model_shape is not None:
                try:
                    window = fit_window(window, self.model_shape)
                except Exception as exc:
                    self.tone = "move"
                    self.err = "приведение окна: %s" % exc
                    self.status = "ОШИБКА ОКНА"
                    self.sub = str(exc)
                    return
            try:
                if hasattr(pred, "predict_proba"):
                    label, conf, probs = pred.predict_proba(window)
                else:
                    label, conf = pred.predict(window)
                    probs = {str(label): float(conf)}
            except Exception as exc:
                self.tone = "move"
                self.err = "модель: %s" % exc
                self.status = "ОШИБКА МОДЕЛИ"
                self.sub = str(exc)
                return
            self._last_pred = self.feed.total
            self.label = label
            self.conf = float(conf)
            self.probs = probs
            self.err = None
        if self.label is None:
            self.tone = "wait"
            self.status = "ОЖИДАНИЕ ОКНА…"
            self.sub = "накапливаем %.1f с данных для модели" % self.args.win
            return
        self.tone = "class"
        self.status = "КЛАСС: %s" % self.label
        adapt = (" · окно %s" % self.adapt_note) if self.adapt_note else ""
        self.sub = "уверенность %s %% · окно %s с · %d поднесущих%s" % (
            _ru(100.0 * self.conf, 1), _ru(self.args.win, 1), self.n_sub, adapt)

    def set_view(self, mode):
        """Переключить отображение: класс модели ↔ физический детектор.

        Не перезапускает сервер и не сбрасывает поток: обе ветки считаются
        на одном и том же снимке буфера, калибровка фона уже выполнена.
        """
        want = str(mode or "").strip().lower()
        want = "model" if want in ("model", "cnn", "1d-cnn", "torch", "class") \
            else "sensor"
        with self.mode_lock:
            if want == "model" and not self.model_ready:
                return False
            self.view_mode = want
            self.label = None
            self.conf = 0.0
            self.tone = "wait"
            self.status = ("ОЖИДАНИЕ ОКНА…" if want == "model"
                           else "ОЖИДАНИЕ ПОТОКА CSI…")
            self.sub = ("переключено на 1D-CNN" if want == "model"
                        else "переключено на физический детектор")
            return True

    def recalibrate(self):
        """Запросить сброс фона: движок выполнит его в своём потоке.

        Медиана дисперсии, фон поднесущих и контраст карты сбрасываются, затем
        заново набирается калибровка 3 с — без перезапуска сервера и потока.
        """
        self._recal.set()
        return {"ok": True, "calib_s": CAL_SECONDS}

    def _reset_calibration(self):
        self._cal = []
        self._consumed = self.feed.total
        self.baseline = None
        self._base_roll = None
        self._ylim = None
        self._vmin = None
        self._vmax = None
        self._sub_base = None
        self._sub_scale = None
        self.label = None
        self.conf = 0.0
        self.probs = {}
        self._last_pred = 0
        self.tone = "wait"
        self.status = "КАЛИБРОВКА ФОНА…"
        self.sub = "держите эфир в покое %s с после сброса" % _ru(CAL_SECONDS, 0)


# ==========================================================================
# HTTP: страница, SSE-поток, служебные ручки
# ==========================================================================
def _sse_bytes(obj):
    return b"data: " + json.dumps(obj, ensure_ascii=False,
                                  separators=(",", ":")).encode("utf-8") + b"\n\n"


WEB_MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".webp": "image/webp",
    ".woff2": "font/woff2",
    ".ico": "image/x-icon",
    ".map": "application/json; charset=utf-8",
}


def make_handler(engine, meta, recorder, web_dir=None):
    page = render_page(meta).encode("utf-8")
    web_root = os.path.abspath(web_dir) if web_dir else None

    class Handler(BaseHTTPRequestHandler):
        server_version = "csi-demo/1.1"
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):
            pass

        def _plain(self, code, body, ctype="text/plain; charset=utf-8"):
            raw = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _json(self, code, obj):
            self._plain(code, json.dumps(obj, ensure_ascii=False),
                        "application/json; charset=utf-8")

        def _body(self):
            """Тело POST как dict; None — битый JSON."""
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                n = 0
            raw = self.rfile.read(n) if n > 0 else b""
            if not raw:
                return {}
            try:
                obj = json.loads(raw.decode("utf-8"))
            except Exception:
                return None
            return obj if isinstance(obj, dict) else None

        def _static(self):
            """Отдать собранный фронтенд из --web-dir; False — не наш путь."""
            if not web_root:
                return False
            rel = os.path.normpath(urlsplit(self.path).path.lstrip("/"))
            if rel in (".", "index.html"):
                rel = "index.html"
            full = os.path.abspath(os.path.join(web_root, rel))
            if not full.startswith(web_root + os.sep) and full != web_root:
                self._plain(404, "not found")
                return True
            if not os.path.isfile(full):
                return False          # не наш файл: пусть решают роуты ниже
            ctype = WEB_MIME.get(os.path.splitext(full)[1].lower(),
                                 "application/octet-stream")
            with open(full, "rb") as fh:
                raw = fh.read()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)
            return True

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/meta":
                return self._plain(200, json.dumps(meta, ensure_ascii=False),
                                   "application/json; charset=utf-8")
            if self._static():
                return
            if path in ("/", "/index.html"):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(page)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(page)
            elif path == "/events":
                self._events()
            elif path == "/state":
                fr = engine.current_frame() or {}
                fr["mode"] = engine.view_mode   # без задержки кадра SSE
                self._plain(200, json.dumps(fr, ensure_ascii=False),
                            "application/json; charset=utf-8")
            elif path == "/api/record/download":
                self._download()
            elif path == "/health":
                self._plain(200, "ok")
            elif path == "/favicon.ico":
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                self._plain(404, "not found")

        def do_POST(self):
            path = urlsplit(self.path).path
            body = self._body()
            if body is None:
                return self._json(400, {"ok": False,
                                        "error": "некорректный JSON"})
            if path == "/api/record/start":
                label = body.get("label", "none")
                try:
                    name = recorder.start(label)
                except Exception as exc:
                    return self._json(409, {"ok": False, "error": str(exc)})
                return self._json(200, {"ok": True, "file": name,
                                        "label": safe_label(label)})
            if path == "/api/record/stop":
                res = recorder.stop()
                return self._json(200 if res.get("ok") else 409, res)
            if path == "/api/recalibrate":
                return self._json(200, engine.recalibrate())
            if path == "/api/mode":
                ok = engine.set_view(body.get("mode", "sensor"))
                return self._json(200 if ok else 409,
                                  {"ok": ok, "mode": engine.view_mode,
                                   "model_ready": engine.model_ready})
            return self._json(404, {"ok": False, "error": "not found"})

        def _download(self):
            """Отдать последний завершённый CSV вложением."""
            path = recorder.last_path
            if not path or not os.path.isfile(path):
                return self._plain(404, "записи ещё нет")
            with open(path, "rb") as fh:
                raw = fh.read()
            name = os.path.basename(path)
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition",
                             'attachment; filename="%s"' % name)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _events(self):
            self.close_connection = True
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-transform")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            try:
                self.wfile.write(b"retry: 1500\n\n")
                last = 0
                fr = engine.current_frame()
                if fr is not None:
                    self.wfile.write(_sse_bytes(fr))
                    self.wfile.flush()
                    last = fr["seq"]
                while not engine.stop.is_set():
                    fr = engine.next_frame(last, timeout=1.0)
                    if fr is None:
                        self.wfile.write(b": ping\n\n")
                    else:
                        last = fr["seq"]
                        self.wfile.write(_sse_bytes(fr))
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                return

    return Handler


def build_server(args, host, port):
    maxlen = max(int(round(args.history * args.fs)),
                 int(round(args.win * args.fs)) +
                 int(round(args.smooth * args.fs)) + 8)
    feed = Feed(maxlen)
    recorder = Recorder(getattr(args, "raw_dir", DEFAULT_RAW_DIR), args.fs)
    engine = Engine(args, feed, recorder)
    meta = {
        "mode": "model" if (args.model or args.torch) else "sensor",
        "mode_label": ("1D-CNN" if args.torch else
                       ("Random Forest" if args.model else "Сенсор")),
        "model_available": bool(args.model or args.torch),
        "source": ("replay" if args.replay else "port"),
        "source_text": (os.path.basename(args.replay) if args.replay
                        else str(args.port)),
        "speed": args.speed,
        "fs": args.fs,
        "history": max(1.0, float(args.history)),
        "win": args.win,
        "heat_cols": HEAT_COLS,
        "threshold": None if (args.model or args.torch) else THRESHOLD_RATIO,
        "raw_dir": recorder.raw_dir,
    }
    handler = make_handler(engine, meta, recorder,
                           web_dir=getattr(args, "web_dir", None))
    srv = ThreadingHTTPServer((host, port), handler)
    srv.daemon_threads = True
    return srv, engine, feed, recorder


def start_stream(engine, source, recorder=None):
    def run():
        try:
            for pkt in source:
                if engine.stop.is_set():
                    break
                amps, rssi = _split_packet(pkt)
                if recorder is not None:
                    recorder.write(amps, rssi)   # пишем до публикации: без потерь
                engine.feed.push(amps)
        except Exception as exc:              # порт занят, файл пропал и т. п.
            engine.feed.error = exc
        finally:
            engine.feed.finished = True

    th = threading.Thread(target=run, daemon=True, name="csi-reader")
    th.start()
    return th


# ==========================================================================
# smoke-тест: сервер на случайном порту, страница 200, валидный кадр SSE
# ==========================================================================
def run_smoke(args):
    srv, engine, _feed, recorder = build_server(args, "127.0.0.1", 0)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05},
                     daemon=True).start()
    start_stream(engine, make_source(args), recorder)
    threading.Thread(target=engine.run, daemon=True, name="csi-engine").start()

    import urllib.request

    # локальный сервер опрашиваем мимо прокси (в системе может стоять SOCKS5)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    base = "http://127.0.0.1:%d" % port
    code = 1
    try:
        with opener.open(base + "/", timeout=10) as r:
            body = r.read().decode("utf-8")
            status = r.status
        ok_page = (status == 200 and len(body) > 2000
                   and ("--background" in body or "/assets/" in body)
                   and "<canvas" in body)
        print("smoke: GET / -> %d, %d байт, canvas %s, shadcn-токены %s"
              % (status, len(body), "да" if "<canvas" in body else "нет",
                 "да" if ("--background" in body or "/assets/" in body) else "нет"))
        if not ok_page:
            raise SystemExit("smoke: страница не похожа на дашборд")

        frame = None
        deadline = time.time() + 20.0
        with opener.open(base + "/events", timeout=25) as r:
            while time.time() < deadline:
                line = r.readline()
                if not line:
                    continue
                text = line.decode("utf-8", "replace").strip()
                if not text.startswith("data:"):
                    continue
                obj = json.loads(text[5:].strip())
                if not obj.get("n_sub"):
                    continue
                frame = obj                      # держим последний полный кадр
                if len(obj.get("seis") or []) >= 60 or obj.get("done"):
                    break                        # буфер наполнился — хватит
        if frame is None:
            raise SystemExit("smoke: за 20 с не пришёл кадр с данными")

        need = ("seq", "mode", "tone", "status", "ratio", "col", "seis",
                "seis_span", "ylim", "pps", "n_sub", "history",
                "probs", "classes")
        missing = [k for k in need if k not in frame]
        if missing:
            raise SystemExit("smoke: в кадре нет полей %s" % ", ".join(missing))
        if len(frame["col"]) != frame["n_sub"]:
            raise SystemExit("smoke: колонка %d значений при n_sub=%d"
                             % (len(frame["col"]), frame["n_sub"]))
        hot = [v for v in frame["col"] if v > 1.0 + 1e-6 or v < -1e-6]
        if hot:
            raise SystemExit("smoke: тепловая карта не в 0..1: %r" % hot[:3])
        if not frame["seis"]:
            raise SystemExit("smoke: пустая история сейсмографа")
        print("smoke: кадр #%d — режим %s, статус «%s», поднесущих %d, "
              "точек сейсмографа %d, индекс %s×, п/с %s"
              % (frame["seq"], frame["mode"], frame["status"], frame["n_sub"],
                 len(frame["seis"]), _ru(frame["ratio"]), _ru(frame["pps"], 1)))
        # --- переключатель 1D-CNN / Сенсор без перезапуска сервера ---
        if engine.model_ready:
            for want in ("sensor", "model"):
                req = urllib.request.Request(
                    base + "/api/mode",
                    data=json.dumps({"mode": want}).encode("utf-8"),
                    headers={"Content-Type": "application/json"}, method="POST")
                with opener.open(req, timeout=5) as r:
                    res = json.loads(r.read().decode("utf-8"))
                if not res.get("ok") or res.get("mode") != want:
                    raise SystemExit("smoke: /api/mode %s -> %r" % (want, res))
            print("smoke: переключение model ↔ sensor через /api/mode OK "
                  "(окно %s)" % (engine.adapt_note or "без приведения"))

            # --- вероятности всех классов в кадре (4 полоски в UI) ---
            prof = None
            deadline = time.time() + 8.0
            while time.time() < deadline:
                with opener.open(base + "/state", timeout=10) as r:
                    fr = json.loads(r.read().decode("utf-8"))
                if fr.get("probs"):
                    prof = fr
                    break
                time.sleep(0.25)
            if prof is None:
                raise SystemExit("smoke: за 8 с модель не отдала probs")
            keys = list(prof["probs"])
            if sorted(keys) != sorted(prof["classes"]):
                raise SystemExit("smoke: probs %r не совпадают с классами %r"
                                 % (keys, prof["classes"]))
            total = sum(prof["probs"].values())
            if abs(total - 1.0) > 0.02:
                raise SystemExit("smoke: сумма вероятностей %.3f" % total)
            if prof["label"] not in prof["probs"]:
                raise SystemExit("smoke: метка %r вне probs" % prof["label"])
            print("smoke: probs %s — сумма %.3f, метка %s уверенность %.1f %%"
                  % (" ".join("%s=%.3f" % kv for kv in prof["probs"].items()),
                     total, prof["label"], 100.0 * prof["conf"]))

        # --- «Сброс фона»: калибровка заново без перезапуска сервера ---
        req = urllib.request.Request(
            base + "/api/recalibrate", data=b"{}",
            headers={"Content-Type": "application/json"}, method="POST")
        with opener.open(req, timeout=5) as r:
            rc = json.loads(r.read().decode("utf-8"))
        if not rc.get("ok") or float(rc.get("calib_s") or 0) <= 0:
            raise SystemExit("smoke: /api/recalibrate -> %r" % rc)
        fresh = None
        deadline = time.time() + 6.0
        while time.time() < deadline:
            with opener.open(base + "/state", timeout=10) as r:
                fr = json.loads(r.read().decode("utf-8"))
            calib = fr.get("calib") or [True, 0, 1]
            if not calib[0]:
                fresh = fr
                break
            time.sleep(0.2)
        if fresh is None:
            raise SystemExit("smoke: /api/recalibrate не сбросил калибровку")
        print("smoke: POST /api/recalibrate OK — новая калибровка %s с, "
              "набрано %d из %d"
              % (_ru(rc["calib_s"], 0), fresh["calib"][1], fresh["calib"][2]))

        # --- цикл записи и экспорта CSV точно так же, как из шапки UI ---
        made = None
        try:
            req = urllib.request.Request(
                base + "/api/record/start",
                data=json.dumps({"label": "smoke"}).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST")
            with opener.open(req, timeout=10) as r:
                started = json.loads(r.read().decode("utf-8"))
            made = started.get("file")
            if not started.get("ok") or not made:
                raise SystemExit("smoke: запись не стартовала: %r" % started)
            time.sleep(2.0)
            req = urllib.request.Request(base + "/api/record/stop", data=b"{}",
                                         headers={"Content-Type":
                                                  "application/json"},
                                         method="POST")
            with opener.open(req, timeout=10) as r:
                stopped = json.loads(r.read().decode("utf-8"))
            if not stopped.get("ok") or int(stopped.get("rows") or 0) < 5:
                raise SystemExit("smoke: запись пустая: %r" % stopped)
            with opener.open(base + "/api/record/download", timeout=10) as r:
                ctype = r.headers.get("Content-Type", "")
                disp = r.headers.get("Content-Disposition", "")
                table = list(csv.reader(r.read().decode("utf-8").splitlines()))
            if "text/csv" not in ctype or "attachment" not in disp:
                raise SystemExit("smoke: заголовки выгрузки %r / %r"
                                 % (ctype, disp))
            header, rows = table[0], table[1:]
            if header[:3] != ["timestamp", "label", "rssi"]:
                raise SystemExit("smoke: шапка CSV %r" % header[:3])
            n_sub = int(stopped.get("n_sub") or 0)
            if len(header) != 3 + n_sub:
                raise SystemExit("smoke: колонок %d при n_sub=%d"
                                 % (len(header), n_sub))
            bad = [i for i, row in enumerate(rows) if len(row) != len(header)]
            if not rows or bad:
                raise SystemExit("smoke: битые строки CSV: %r" % bad[:5])
            # файл должен без переделок читаться препроцессингом обучения
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            from preprocess import load_csv, estimate_fs
            ts, _rssi, amps_mat, _label = load_csv(stopped["path"])
            if amps_mat.shape != (len(rows), n_sub):
                raise SystemExit("smoke: preprocess.load_csv дал %r при %d×%d"
                                 % (amps_mat.shape, len(rows), n_sub))
            print("smoke: запись %s — %d строк, %d поднесущих, %.1f с, "
                  "fs≈%s п/с, CSV %d колонок, attachment да"
                  % (made, len(rows), n_sub, stopped["sec"],
                     _ru(estimate_fs(ts), 1), len(header)))
            os.remove(stopped["path"])
            made = None
            print("smoke: тестовый CSV удалён из %s" % recorder.raw_dir)
        finally:
            recorder.close()
            if made:
                left = os.path.join(recorder.raw_dir, made)
                if os.path.exists(left):
                    os.remove(left)

        print("smoke: OK, служебный порт %d" % port)
        code = 0
    finally:
        engine.stop.set()
        try:
            srv.shutdown()
            srv.server_close()
        except Exception:
            pass
    return code


# ==========================================================================
# CLI
# ==========================================================================
def build_parser():
    ap = argparse.ArgumentParser(
        description="Веб-дашборд Wi-Fi CSI (shadcn/ui Zinc Dark, SSE)",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--port", help="последовательный порт, например /dev/ttyUSB0")
    src.add_argument("--replay", help="CSV-файл вместо порта (проверка без железа)")
    ap.add_argument("--baud", type=int, default=921600, help="скорость порта")
    ap.add_argument("--speed", type=float, default=1.0, help="ускорение --replay")
    ap.add_argument("--loop", action="store_true",
                    help="повторять --replay по кругу без паузы (для защиты)")
    ap.add_argument("--fs", type=float, required=True, help="пакетов в секунду")
    ap.add_argument("--win", type=float, default=1.0, help="окно модели, с")
    ap.add_argument("--smooth", type=float, default=0.3, help="сглаживание, с")
    ap.add_argument("--history", type=float, default=10.0,
                    help="глубина истории на экране, с")
    mdl = ap.add_mutually_exclusive_group()
    mdl.add_argument("--model", help="путь к .joblib (Random Forest)")
    mdl.add_argument("--torch", help="путь к .pt (1D-CNN)")
    ap.add_argument("--host", default="127.0.0.1", help="адрес HTTP-сервера")
    ap.add_argument("--http-port", type=int, default=8765, help="порт HTTP-сервера")
    ap.add_argument("--raw-dir", default=DEFAULT_RAW_DIR,
                    help="куда писать CSV из кнопки «Запись»")
    ap.add_argument("--web-dir", default=None,
                    help="каталог собранного фронтенда (web/dist): отдавать его "
                         "вместо встроенной страницы")
    ap.add_argument("--no-browser", action="store_true", help="не открывать браузер")
    ap.add_argument("--smoke-test", action="store_true",
                    help="поднять сервер на случайном порту, проверить страницу, "
                         "кадр SSE и цикл запись/стоп/экспорт CSV, затем выйти")
    return ap


def main():
    args = build_parser().parse_args()
    if args.fs <= 0:
        raise SystemExit("--fs должен быть > 0")
    if args.history <= 0:
        raise SystemExit("--history должен быть > 0")
    if args.win <= 0:
        raise SystemExit("--win должен быть > 0")
    if args.loop and not args.replay:
        raise SystemExit("--loop работает только вместе с --replay")
    if args.loop and args.speed <= 0:
        raise SystemExit("--speed должен быть > 0")
    if args.smoke_test:
        return run_smoke(args)

    srv, engine, _feed, recorder = build_server(args, args.host, args.http_port)
    port = srv.server_address[1]
    start_stream(engine, make_source(args), recorder)
    threading.Thread(target=engine.run, daemon=True, name="csi-engine").start()

    host = "127.0.0.1" if args.host in ("0.0.0.0", "", "::") else args.host
    url = "http://%s:%d/" % (host, port)
    src = ("replay %s ×%s" % (os.path.basename(args.replay), _ru(args.speed, 1))
           if args.replay else "порт %s @ %d" % (args.port, args.baud))
    print("дашборд: %s" % url)
    print("источник: %s · %.0f пакетов/с · режим %s · SSE /events %.0f Гц"
          % (src, args.fs,
             "1D-CNN" if args.torch else ("Random Forest" if args.model else "сенсор"),
             TICK_HZ))
    print("запись с экрана: %s (кнопка «Запись» → «Экспорт CSV»)"
          % os.path.abspath(recorder.raw_dir))
    print("остановка: Ctrl+C")
    if not args.no_browser:
        threading.Timer(0.9, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        print("\nостановлено")
    finally:
        engine.stop.set()
        recorder.close()                 # незакрытая запись не теряется
        try:
            srv.shutdown()
            srv.server_close()
        except Exception:
            pass
    return 0


# ==========================================================================
# страница: встроенные CSS, разметка и JS (внешних файлов нет)
# ==========================================================================
_PAGE_CSS = r"""
*{box-sizing:border-box}
[hidden]{display:none !important}
:root{
  --background:#09090b;
  --card:#09090b;
  --surface:#18181b;
  --border:#27272a;
  --foreground:#fafafa;
  --muted-foreground:#a1a1aa;
  --radius:12px;
  --tone:#a1a1aa;
  --tone-bg:rgba(161,161,170,.08);
  --tone-bd:rgba(161,161,170,.25);
}
html,body{height:100%}
body{
  margin:0;background:var(--background);color:var(--foreground);
  font-family:Inter,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
  font-size:14px;line-height:1.4;-webkit-font-smoothing:antialiased;
  overflow:hidden;
}
body.tone-idle{--tone:#38bdf8;--tone-bg:rgba(56,189,248,.10);--tone-bd:rgba(56,189,248,.32)}
body.tone-move{--tone:#f97316;--tone-bg:rgba(249,115,22,.10);--tone-bd:rgba(249,115,22,.34)}
body.tone-class{--tone:#10b981;--tone-bg:rgba(16,185,129,.10);--tone-bd:rgba(16,185,129,.34)}
body.tone-wait{--tone:#a1a1aa;--tone-bg:rgba(161,161,170,.08);--tone-bd:rgba(161,161,170,.22)}
.num{font-variant-numeric:tabular-nums;font-feature-settings:"tnum" 1}

.app{height:100vh;display:flex;flex-direction:column;gap:12px;padding:16px 18px 14px}

.topbar{display:flex;align-items:center;justify-content:space-between;gap:16px;flex:0 0 auto}
.left{display:flex;align-items:center;gap:9px;min-width:0}
.dot{position:relative;width:8px;height:8px;border-radius:50%;background:#3f3f46;flex:0 0 auto}
.dot::after{content:"";position:absolute;inset:0;border-radius:50%;background:inherit;opacity:0}
.dot.on{background:var(--tone)}
.dot.on::after{animation:ping 2s cubic-bezier(0,0,.2,1) infinite}
@keyframes ping{0%{transform:scale(1);opacity:.5}70%,100%{transform:scale(3.2);opacity:0}}
.live{font-size:13px;font-weight:600;letter-spacing:.2px;white-space:nowrap}
.brand{font-size:12.5px;color:var(--muted-foreground);white-space:nowrap}

/* ---- группа контролов в шапке (shadcn: segment / select / button) ---- */
.controls{display:flex;align-items:center;gap:8px;flex:0 0 auto}
.seg{display:inline-flex;height:28px;padding:2px;gap:2px;border:1px solid var(--border);
  border-radius:8px;background:rgba(255,255,255,.02)}
.seg button{all:unset;cursor:pointer;padding:0 10px;border-radius:6px;font-size:12px;
  font-weight:600;color:var(--muted-foreground);display:inline-flex;align-items:center;
  transition:background .12s,color .12s}
.seg button:hover:not(:disabled){color:var(--foreground)}
.seg button.on{background:rgba(255,255,255,.09);color:var(--foreground);
  box-shadow:0 0 0 1px rgba(255,255,255,.06) inset}
.seg button:disabled{opacity:.35;cursor:not-allowed}
.sel{height:28px;padding:0 8px;border:1px solid var(--border);border-radius:8px;
  background:#111113;color:var(--foreground);font:600 12px Inter,system-ui,sans-serif;
  outline:none;cursor:pointer}
.sel:focus-visible{border-color:#52525b;box-shadow:0 0 0 2px rgba(82,82,91,.35)}
.btn{height:28px;display:inline-flex;align-items:center;gap:6px;padding:0 11px;
  border-radius:8px;border:1px solid var(--border);background:#111113;color:var(--foreground);
  font:600 12px Inter,system-ui,sans-serif;cursor:pointer;white-space:nowrap;
  transition:border-color .12s,background .12s,opacity .12s}
.btn:hover:not(:disabled){border-color:#3f3f46;background:#27272a}
.btn:disabled{opacity:.4;cursor:not-allowed}
.btn.rec{border-color:rgba(239,68,68,.45);background:rgba(239,68,68,.10);color:#fca5a5}
.btn.rec:hover{border-color:rgba(239,68,68,.7);background:rgba(239,68,68,.18)}
.led{width:8px;height:8px;border-radius:50%;background:#ef4444;flex:0 0 auto}
.btn.rec .led{animation:blink 1s steps(2,start) infinite}
@keyframes blink{50%{opacity:.15}}
.recstat{display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:600;
  color:#fca5a5;white-space:nowrap;font-variant-numeric:tabular-nums}
.recstat b{font-weight:700;color:#f87171}
.recstat .led{width:7px;height:7px;animation:blink 1s steps(2,start) infinite}

.badge{display:inline-flex;align-items:center;gap:6px;height:24px;padding:0 10px;
  border:1px solid var(--border);border-radius:999px;background:rgba(255,255,255,.03);
  color:var(--muted-foreground);font-size:12px;font-weight:600;white-space:nowrap;
  max-width:260px;overflow:hidden;text-overflow:ellipsis}
.badge .mark{width:6px;height:6px;border-radius:2px;background:var(--tone);flex:0 0 auto}
.badge.warn{color:#f97316;border-color:rgba(249,115,22,.30);background:rgba(249,115,22,.08)}

main{flex:1 1 auto;display:grid;gap:12px;min-height:0;
  grid-template-columns:60fr 40fr;
  grid-template-rows:minmax(0,1.18fr) minmax(0,.82fr)}
.card{position:relative;display:flex;flex-direction:column;min-width:0;min-height:0;
  background:var(--card);border:1px solid var(--border);border-radius:var(--radius);
  overflow:hidden}
.card.wide{grid-column:1/-1}
.card-head{flex:0 0 auto;display:flex;align-items:baseline;justify-content:space-between;
  gap:12px;padding:13px 16px 0}
.card-title{font-size:13px;font-weight:600;letter-spacing:.15px}
.card-hint{font-size:11.5px;color:var(--muted-foreground);white-space:nowrap}
canvas{display:block;width:100%;flex:1 1 auto;min-height:0}

.status{flex:0 0 auto;display:flex;flex-direction:column;gap:8px;padding:10px 16px 2px}
.pill{align-self:flex-start;max-width:100%;padding:5px 14px;border-radius:10px;
  border:1px solid var(--tone-bd);background:var(--tone-bg);color:var(--tone);
  font-size:30px;font-weight:700;letter-spacing:-.4px;line-height:1.18;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.sub{font-size:12.5px;color:var(--muted-foreground)}
.conf{display:flex;align-items:center;gap:10px;max-width:300px}
.conf-track{position:relative;flex:1 1 auto;height:6px;border-radius:999px;
  background:var(--surface);overflow:hidden}
.conf-fill{position:absolute;left:0;top:0;bottom:0;width:0;border-radius:999px;
  background:var(--tone);transition:width .18s linear}
.conf-val{font-size:12px;color:var(--muted-foreground);min-width:46px;text-align:right}

@media (max-width:1180px){
  .pill{font-size:24px}
  .brand{display:none}
  #srcBadge{display:none}
}
"""

_PAGE_BODY = r"""
<div class="app">
  <header class="topbar">
    <div class="left">
      <span class="dot" id="dot"></span>
      <span class="live num" id="live">ОЖИДАНИЕ ПОТОКА</span>
      <span class="badge" id="modeBadge"><span class="mark"></span><span id="modeText">Сенсор</span></span>
      <span class="badge" id="srcBadge"></span>
      <span class="badge warn" id="doneBadge" hidden>поток завершён</span>
    </div>
    <div class="controls">
      <div class="seg" id="modeSeg" hidden title="отображение результата">
        <button type="button" data-mode="model">1D-CNN</button>
        <button type="button" data-mode="sensor">Сенсор</button>
      </div>
      <select class="sel" id="recLabel" title="метка записываемого класса">
        <option value="none">none</option>
        <option value="empty">empty</option>
        <option value="walk">walk</option>
        <option value="wave">wave</option>
        <option value="sit">sit</option>
        <option value="fall">fall</option>
      </select>
      <button class="btn" id="recBtn" type="button" title="начать запись потока в CSV">
        <span class="led" id="recLed" hidden></span><span id="recTxt">Запись</span>
      </button>
      <span class="recstat" id="recStat" hidden><span class="led"></span>REC <b id="recTime">00:00</b>
        <span class="num" id="recRows">· 0 пак.</span></span>
      <button class="btn" id="dlBtn" type="button" disabled title="скачать последний CSV">Экспорт CSV</button>
    </div>
  </header>

  <main>
    <section class="card">
      <div class="card-head">
        <span class="card-title">Статус канала</span>
        <span class="card-hint num" id="idx">индекс —</span>
      </div>
      <div class="status">
        <div class="pill" id="pill">ОЖИДАНИЕ ПОТОКА CSI…</div>
        <div class="sub" id="sub">подключите плату или запустите --replay</div>
        <div class="conf" id="conf" hidden>
          <div class="conf-track"><div class="conf-fill" id="confFill"></div></div>
          <span class="conf-val num" id="confVal">—</span>
        </div>
      </div>
      <canvas id="beam"></canvas>
    </section>

    <section class="card">
      <div class="card-head">
        <span class="card-title">Спектр 64 поднесущих OFDM</span>
        <span class="card-hint num" id="heatHint">64 × 10 с</span>
      </div>
      <canvas id="heat"></canvas>
    </section>

    <section class="card wide">
      <div class="card-head">
        <span class="card-title">Сейсмограф эфира</span>
        <span class="card-hint">
          активность × к фону · последние <span class="num" id="histTxt">10</span> с<span id="thrHint">
          · порог <span class="num" id="thrTxt">2,5</span>×</span>
        </span>
      </div>
      <canvas id="seis"></canvas>
    </section>
  </main>
</div>
"""

_PAGE_JS = r"""
(() => {
"use strict";
const $ = (id) => document.getElementById(id);
const M = META;
const TONES = { idle: "#38bdf8", move: "#f97316", class: "#10b981", wait: "#a1a1aa" };
const FG = "#fafafa", MUTED = "#71717a", GRID = "#27272a", BG = "#09090b";

let S = null;                 // последний кадр SSE
let tone = "wait";
let act = 0, actTarget = 0, phase = 0, lastT = performance.now();

function ru(v, nd = 1) {
  if (v === null || v === undefined || !isFinite(v)) return "—";
  return v.toFixed(nd).replace(".", ",");
}
function clamp(v, a, b) { return v < a ? a : v > b ? b : v; }
function rgba(hex, a) {
  const n = parseInt(hex.slice(1), 16);
  return "rgba(" + ((n >> 16) & 255) + "," + ((n >> 8) & 255) + "," + (n & 255) + "," + a + ")";
}
function fit(cv) {
  const r = cv.getBoundingClientRect();
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const w = Math.max(2, Math.round(r.width)), h = Math.max(2, Math.round(r.height));
  if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
    cv.width = Math.round(w * dpr);
    cv.height = Math.round(h * dpr);
  }
  const ctx = cv.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return { ctx, w, h };
}
function frame(ctx, w, h) {                     // тёмный фон вместо белого
  ctx.clearRect(0, 0, w, h);
  ctx.fillStyle = BG;
  ctx.fillRect(0, 0, w, h);
}

/* ---------------------------------------------------------------- спектр */
const COLS = M.heat_cols;
let ROWS = 64;
const heatBuf = document.createElement("canvas");
const hb = heatBuf.getContext("2d", { willReadFrequently: true });
let hImg = null;
function resetHeat(n) {
  ROWS = Math.max(2, Math.min(256, n | 0));
  heatBuf.width = COLS; heatBuf.height = ROWS;
  hb.fillStyle = BG; hb.fillRect(0, 0, COLS, ROWS);
  hImg = hb.getImageData(0, 0, COLS, ROWS);
}
resetHeat(64);

const RAMP = [[10, 15, 22], [14, 42, 58], [21, 94, 117], [14, 165, 233], [186, 230, 253]];
const LUT = new Uint8Array(256 * 3);
for (let i = 0; i < 256; i++) {
  const t = i / 255 * (RAMP.length - 1), k = Math.min(RAMP.length - 2, Math.floor(t)), f = t - k;
  for (let c = 0; c < 3; c++) LUT[i * 3 + c] = Math.round(RAMP[k][c] + (RAMP[k + 1][c] - RAMP[k][c]) * f);
}
function pushHeat(col, vmin, vmax) {
  const d = hImg.data, n = col.length;
  d.copyWithin(0, 4);                            // сдвиг всей карты на 1 px влево
  const span = Math.max(1e-6, vmax - vmin), last = (COLS - 1) * 4;
  for (let i = 0; i < n; i++) {
    const k = Math.round(clamp((col[i] - vmin) / span, 0, 1) * 255);
    const row = ROWS - 1 - Math.round(i * (ROWS - 1) / Math.max(1, n - 1));
    const p = last + row * COLS * 4;
    d[p] = LUT[k * 3]; d[p + 1] = LUT[k * 3 + 1]; d[p + 2] = LUT[k * 3 + 2]; d[p + 3] = 255;
  }
  hb.putImageData(hImg, 0, 0);
}
function drawHeat() {
  const { ctx, w, h } = fit($("heat"));
  frame(ctx, w, h);
  const L = 26, R = 10, T = 8, B = 18;
  const pw = Math.max(2, w - L - R), ph = Math.max(2, h - T - B);
  if (S && S.n_sub) {
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(heatBuf, 0, 0, COLS, ROWS, L, T, pw, ph);
  }
  ctx.strokeStyle = GRID; ctx.lineWidth = 1;
  ctx.strokeRect(L + 0.5, T + 0.5, pw - 1, ph - 1);
  ctx.font = "10.5px Inter, system-ui, sans-serif";
  ctx.fillStyle = MUTED;
  ctx.textAlign = "right"; ctx.textBaseline = "middle";
  const top = ROWS - 1;
  for (const v of [top, Math.round(top * 0.75), Math.round(top * 0.5),
                   Math.round(top * 0.25), 0]) {
    ctx.fillText(String(v), L - 7, T + ph - (v / top) * ph);
  }
  ctx.textBaseline = "top";
  const hist = M.history;
  ctx.textAlign = "left"; ctx.fillText("−" + ru(hist, 0) + " с", L, T + ph + 4);
  ctx.textAlign = "center"; ctx.fillText("−" + ru(hist / 2, 0) + " с", L + pw / 2, T + ph + 4);
  ctx.textAlign = "right"; ctx.fillText("сейчас", L + pw, T + ph + 4);
}

/* ------------------------------------------------------------ радиолуч */
function roundRect(ctx, x, y, w, h, r) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}
function board(ctx, x, y, w, h, title, sub, accent) {
  ctx.fillStyle = "#18181b";
  roundRect(ctx, x, y, w, h, 10); ctx.fill();
  ctx.strokeStyle = GRID; ctx.lineWidth = 1; ctx.stroke();
  ctx.fillStyle = FG; ctx.font = "600 14px Inter, system-ui, sans-serif";
  ctx.textAlign = "center"; ctx.textBaseline = "middle";
  ctx.fillText(title, x + w / 2, y + h * 0.40);
  ctx.fillStyle = MUTED; ctx.font = "10px Inter, system-ui, sans-serif";
  ctx.fillText(sub, x + w / 2, y + h * 0.66);
  ctx.save();
  ctx.shadowColor = accent; ctx.shadowBlur = 8;
  ctx.fillStyle = accent;
  ctx.beginPath(); ctx.arc(x + w - 9, y + 9, 3, 0, Math.PI * 2); ctx.fill();
  ctx.restore();
}
function drawBeam() {
  const cv = $("beam");
  const { ctx, w, h } = fit(cv);
  frame(ctx, w, h);
  const accent = TONES[tone] || TONES.wait;
  const cy = h * 0.50, bw = Math.min(84, Math.max(56, w * 0.13)), bh = Math.min(58, h * 0.34);
  const bx0 = 16, bx1 = w - 16 - bw;
  const x0 = bx0 + bw + 10, x1 = bx1 - 10;
  const a = act;
  const S0 = h * 0.40;                            // вертикальный масштаб волны

  if (x1 - x0 > 40) {
    const baseY = cy;
    const cycles = 2.1 + 3.1 * a;
    const bend = 0.42 * a * Math.sin(2 * phase);
    const wob = 1 + 0.10 * a * Math.sin(3.1 * phase);
    const ampY = (0.16 + 0.44 * a) * (1 + 0.06 * Math.sin(1.7 * phase));
    const waves = [
      { k: 1.00, lw: 2.4, al: 1.00, ph: 0.0, dy: 0.00 },
      { k: 0.86, lw: 2.0, al: 0.28, ph: 0.95, dy: 0.05 },
      { k: 0.72, lw: 1.8, al: 0.14, ph: -0.95, dy: -0.05 }
    ];
    const N = 200;
    for (const wv of waves) {
      ctx.beginPath();
      for (let i = 0; i <= N; i++) {
        const u = i / N;
        const env = Math.pow(Math.sin(Math.PI * u), 0.55);
        let mid = ampY * env * Math.sin(2 * Math.PI * cycles * u * wob + phase + wv.ph) * wv.k;
        mid += bend * Math.exp(-Math.pow((u - 0.5) / 0.21, 2)) * wv.k;
        const px = x0 + u * (x1 - x0);
        const py = baseY + wv.dy * h + mid * S0;
        i ? ctx.lineTo(px, py) : ctx.moveTo(px, py);
      }
      ctx.lineCap = "round";
      if (wv.al > 0.5) {                          // мягкое свечение под основной
        ctx.save();
        ctx.shadowColor = rgba(accent, 0.85);
        ctx.shadowBlur = 16;
        ctx.strokeStyle = rgba(accent, 0.35);
        ctx.lineWidth = 7;
        ctx.stroke();
        ctx.restore();
      }
      ctx.strokeStyle = rgba(accent, wv.al);
      ctx.lineWidth = wv.lw;
      ctx.stroke();
    }
  }
  board(ctx, bx0, cy - bh / 2, bw, bh, "TX", "ESP32-S3", accent);
  board(ctx, bx1, cy - bh / 2, bw, bh, "RX", "ESP32-S3", accent);
}

/* ---------------------------------------------------------- сейсмограф */
function drawSeis() {
  const { ctx, w, h } = fit($("seis"));
  frame(ctx, w, h);
  const accent = TONES[tone] || TONES.wait;
  const L = 46, R = 16, T = 12, B = 20;
  const pw = Math.max(2, w - L - R), ph = Math.max(2, h - T - B);
  const hist = Math.max(1, (S && S.history) || M.history);
  const raw = Math.max(1e-6, (S && S.ylim) || 4);
  // «круглый» верх: 4 деления на целые значения (0/4/8/12/16 вместо 0/3,6/7,3/…)
  const STEPS = [1, 2, 3, 4, 5, 10, 20, 50];
  let stepY = STEPS[STEPS.length - 1];
  for (const st of STEPS) { if (st * 4 >= raw) { stepY = st; break; } }
  const ymax = stepY * 4;

  ctx.font = "10.5px Inter, system-ui, sans-serif";
  ctx.strokeStyle = GRID; ctx.lineWidth = 1;
  // горизонтали + подписи
  ctx.textAlign = "right"; ctx.textBaseline = "middle"; ctx.fillStyle = MUTED;
  for (let i = 0; i <= 4; i++) {
    const v = stepY * i, y = Math.round(T + ph - (v / ymax) * ph) + 0.5;
    ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(L + pw, y); ctx.stroke();
    ctx.fillText(Number.isInteger(v) ? String(v) : ru(v, 1), L - 8, y);
  }
  // вертикали + подписи
  ctx.textAlign = "center"; ctx.textBaseline = "top";
  for (let i = 0; i <= 4; i++) {
    const x = Math.round(L + pw * i / 4) + 0.5;
    ctx.beginPath(); ctx.moveTo(x, T); ctx.lineTo(x, T + ph); ctx.stroke();
    if (i % 2 === 0) {
      const sec = -hist + hist * i / 4;
      ctx.fillText(sec === 0 ? "сейчас" : "−" + ru(Math.abs(sec), 0) + " с", x, T + ph + 4);
    }
  }
  // порог
  const thr = (S && S.thr) || null;
  if (thr && thr < ymax) {
    const y = Math.round(T + ph - (thr / ymax) * ph) + 0.5;
    ctx.save();
    ctx.setLineDash([5, 5]);
    ctx.strokeStyle = "rgba(249,115,22,.55)";
    ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(L + pw, y); ctx.stroke();
    ctx.restore();
    ctx.textAlign = "right"; ctx.textBaseline = "bottom";
    ctx.fillStyle = "rgba(249,115,22,.85)";
    ctx.fillText("порог " + ru(thr, 1) + "×", L + pw - 6, y - 4);
  }
  // линия активности
  const ys = S && S.seis ? S.seis : [];
  if (ys.length >= 2) {
    const span = Math.max(1e-6, (S.seis_span) || 0);
    const pts = [];
    for (let i = 0; i < ys.length; i++) {
      const t = -span + span * i / (ys.length - 1);        // секунды от «сейчас»
      const x = L + pw * (1 + t / hist);
      const y = T + ph - clamp(ys[i] / ymax, 0, 1.02) * ph;
      pts.push([x, y]);
    }
    const g = ctx.createLinearGradient(0, T, 0, T + ph);
    g.addColorStop(0, rgba(accent, 0.30));
    g.addColorStop(1, rgba(accent, 0.0));
    ctx.beginPath();
    ctx.moveTo(pts[0][0], T + ph);
    for (const p of pts) ctx.lineTo(p[0], p[1]);
    ctx.lineTo(pts[pts.length - 1][0], T + ph);
    ctx.closePath();
    ctx.fillStyle = g; ctx.fill();

    ctx.beginPath();
    pts.forEach((p, i) => i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]));
    ctx.strokeStyle = accent; ctx.lineWidth = 2; ctx.lineJoin = "round";
    ctx.stroke();
  }
  ctx.strokeStyle = GRID;
  ctx.strokeRect(L + 0.5, T + 0.5, pw - 1, ph - 1);
}

/* --------------------------------------------------------------- кадры */
let nSub = 0, recOn = false, lastFile = "", recBusy = false, modeBusy = false;
let viewMode = M.mode === "model" ? "model" : "sensor";

function mmss(sec) {
  sec = Math.max(0, Math.floor(sec));
  return String(Math.floor(sec / 60)).padStart(2, "0") + ":" +
         String(sec % 60).padStart(2, "0");
}
function paintMode() {
  document.querySelectorAll("#modeSeg button").forEach((b) => {
    b.classList.toggle("on", b.dataset.mode === viewMode);
  });
}
async function postJSON(url, obj) {
  const r = await fetch(url, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(obj || {})
  });
  let data = {};
  try { data = await r.json(); } catch (e) { /* пустой ответ */ }
  return { status: r.status, data: data || {} };
}
function paintRec(sec, rows) {
  $("recBtn").classList.toggle("rec", recOn);
  $("recTxt").textContent = recOn ? "Стоп" : "Запись";
  $("recBtn").title = recOn ? "остановить и сохранить CSV" : "начать запись потока в CSV";
  $("recLed").hidden = !recOn;
  $("recStat").hidden = !recOn;
  $("recLabel").disabled = recOn;
  if (recOn) {
    $("recTime").textContent = mmss(sec);
    $("recRows").textContent = "· " + (rows || 0) + " пак.";
  }
  $("dlBtn").disabled = recOn || !lastFile;
}

async function toggleRec() {
  if (recBusy) return;
  recBusy = true;
  $("recBtn").disabled = true;
  try {
    if (recOn) {
      const { status, data } = await postJSON("/api/record/stop");
      if (status !== 200 || !data.ok) throw new Error(data.error || ("HTTP " + status));
      recOn = false;
      lastFile = data.file || "";
      $("sub").textContent = "записано " + (data.rows || 0) + " пакетов за " +
        ru(data.sec || 0, 1) + " с · " + lastFile;
    } else {
      const { status, data } = await postJSON("/api/record/start",
                                             { label: $("recLabel").value });
      if (status !== 200 || !data.ok) throw new Error(data.error || ("HTTP " + status));
      recOn = true;
      lastFile = "";
      $("sub").textContent = "запись → " + data.file;
    }
  } catch (e) {
    $("sub").textContent = "ошибка записи: " + e.message;
  } finally {
    recBusy = false;
    $("recBtn").disabled = false;
    paintRec(0, 0);
  }
}

function onFrame(f) {
  S = f;
  if (f.tone !== tone) { tone = f.tone; document.body.className = "tone-" + tone; }
  $("pill").textContent = f.status;
  $("sub").textContent = f.err ? "ошибка: " + f.err : (f.sub || "");
  $("idx").textContent = "индекс " + ru(f.ratio, 1) + "×";
  $("live").textContent = (M.source === "replay" ? "REPLAY · " : "В ЭФИРЕ · ") +
    (f.pps > 0 ? ru(f.pps, 0) : "—") + " п/с";
  $("dot").className = "dot on";
  $("doneBadge").hidden = !f.done;

  // переключатель режима: доступен, когда модель загружена
  $("modeSeg").hidden = !f.model_available;
  if (f.model_available && f.mode && f.mode !== viewMode) {
    viewMode = f.mode;
    paintMode();
  }
  $("modeText").textContent = viewMode === "model" ? M.mode_label : "Сенсор";

  const showConf = f.mode === "model" && !!f.label;
  $("conf").hidden = !showConf;
  if (showConf) {
    const pct = clamp(f.conf * 100, 0, 100);
    $("confFill").style.width = pct.toFixed(1) + "%";
    $("confVal").textContent = ru(pct, 1) + " %";
  }
  // раскладка поднесущих может отличаться от 64 (обученная модель / другой тракт)
  if (f.n_sub && f.n_sub !== nSub) {
    nSub = f.n_sub;
    resetHeat(nSub);
    const t = document.querySelector("main > section:nth-of-type(2) .card-title");
    if (t) t.textContent = "Спектр " + nSub + " поднесущих OFDM";
    $("heatHint").textContent = nSub + " × " + ru(M.history, 0) + " с";
  }
  if (f.col && f.col.length) pushHeat(f.col, f.vmin, f.vmax);

  // состояние записи приходит в каждом кадре SSE
  if (f.rec !== undefined) {
    recOn = !!f.rec;
    if (f.last_file && !recOn) lastFile = f.last_file;
    paintRec(f.rec_sec || 0, f.rec_rows || 0);
    if (recOn && f.rec_skipped) {
      $("recRows").textContent = "· " + (f.rec_rows || 0) + " пак. · пропуск " +
        f.rec_skipped;
    }
  }
  actTarget = clamp((f.ratio - 1) / 2.0, 0, 1);
}

function loop(t) {
  const dt = Math.min(0.05, Math.max(0, (t - lastT) / 1000));
  lastT = t;
  act += (actTarget - act) * Math.min(1, dt * 6);
  phase += dt * (3.4 + 9.5 * act);
  drawBeam();
  drawHeat();
  drawSeis();
  requestAnimationFrame(loop);
}

/* ---------------------------------------------------------------- старт */
$("modeText").textContent = M.mode_label;
$("srcBadge").textContent = (M.source === "replay" ? "replay " : "порт ") + M.source_text;
$("histTxt").textContent = ru(M.history, 0);
$("heatHint").textContent = "64 × " + ru(M.history, 0) + " с";
if (M.threshold) { $("thrTxt").textContent = ru(M.threshold, 1); } else { $("thrHint").hidden = true; }

$("modeSeg").hidden = !M.model_available;
paintMode();
paintRec(0, 0);

$("recBtn").addEventListener("click", toggleRec);
$("dlBtn").addEventListener("click", () => {
  if (!lastFile) return;
  window.location.href = "/api/record/download?t=" + Date.now();
});
$("modeSeg").addEventListener("click", async (ev) => {
  const b = ev.target.closest("button[data-mode]");
  if (!b || modeBusy || b.dataset.mode === viewMode) return;
  modeBusy = true;
  try {
    const { status, data } = await postJSON("/api/mode", { mode: b.dataset.mode });
    if (status === 200 && data.ok) {
      viewMode = data.mode;
      $("modeText").textContent = viewMode === "model" ? M.mode_label : "Сенсор";
      paintMode();
    } else {
      $("sub").textContent = "режим 1D-CNN ещё не готов: " + (data.error || "нет окна");
    }
  } finally {
    modeBusy = false;
  }
});

const es = new EventSource("/events");
es.onmessage = (ev) => { try { onFrame(JSON.parse(ev.data)); } catch (e) { /* битый кадр пропускаем */ } };
es.onerror = () => { if (!S) $("live").textContent = "ПЕРЕПОДКЛЮЧЕНИЕ…"; };
requestAnimationFrame(loop);
})();
"""


def render_page(meta):
    meta_json = json.dumps(meta, ensure_ascii=False)
    return (
        "<!doctype html>\n<html lang=\"ru\">\n<head>\n"
        "<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        "<title>Wi-Fi CSI · демо</title>\n"
        "<style>\n" + _PAGE_CSS + "\n</style>\n</head>\n<body>\n"
        + _PAGE_BODY
        + "\n<script>\nconst META = " + meta_json + ";\n"
        + _PAGE_JS + "\n</script>\n</body>\n</html>\n"
    )


if __name__ == "__main__":
    sys.exit(main())
