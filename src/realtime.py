#!/usr/bin/env python3
"""Реальное время: поток CSI → окно → модель → класс, раз в секунду.

Примеры:
    python src/realtime.py --port /dev/ttyACM0 --fs 95 --model results/rf_model.joblib
    python src/realtime.py --replay data/raw/v1/20261106_p1_walk_01.csv \
        --fs 95 --model results/rf_model.joblib
    python src/realtime.py --port /dev/ttyACM0 --fs 95 --torch results/cnn_model.pt

Ключевое требование: обработка окна здесь и при обучении — один и тот же код
(сглаживание, признаки). Если разойтись, предсказания «залипают» на одном
классе: модель видит не то распределение, на котором училась.
"""
import argparse
import csv
import sys
import time
from collections import deque

import numpy as np

from features import extract_one
from preprocess import moving_average


class Predictor:
    def __init__(self, args, n_sub, win_len, smooth_n):
        self.backend = "torch" if args.torch else "rf"
        self.n_sub = n_sub
        self.win_len = win_len
        self.smooth_n = smooth_n

        if self.backend == "rf":
            import joblib
            blob = joblib.load(args.model)
            self.model = blob["model"]
            self.classes = blob["classes"]
        else:
            import torch
            from train_cnn import CsiNet
            ckpt = torch.load(args.torch, map_location="cpu")
            self.classes = ckpt["classes"]
            self.mean, self.std = ckpt["mean"], ckpt["std"]
            self.model = CsiNet(ckpt["shape"][0], ckpt["shape"][1],
                                len(self.classes))
            self.model.load_state_dict(ckpt["state_dict"])
            self.model.eval()

    def predict_proba(self, window):
        """window: (поднесущих, отсчётов) -> (метка, уверенность, вероятности).

        Третий элемент — словарь по всем классам модели в порядке self.classes,
        его отдаёт SSE (/events), из него UI рисует 4 полоски вероятностей.
        """
        if self.backend == "rf":
            x = extract_one(window).reshape(1, -1)
            proba = self.model.predict_proba(x)[0]
        else:
            import torch
            x = (window[None, :, :] - self.mean) / self.std
            with torch.no_grad():
                proba = torch.softmax(self.model(torch.from_numpy(x).float()),
                                      dim=1)[0].numpy()
        idx = int(np.argmax(proba))
        probs = {str(c): float(p) for c, p in zip(self.classes, proba)}
        return self.classes[idx], float(proba[idx]), probs

    def predict(self, window):
        """window: (поднесущих, отсчётов)"""
        label, conf, _probs = self.predict_proba(window)
        return label, conf


def packets_from_port(port, baud):
    import serial
    from serial_reader import parse_line
    with serial.Serial(port, baud, timeout=1) as ser:
        while True:
            line = ser.readline().decode("utf-8", "replace").strip()
            if not line:
                continue
            rec = parse_line(line)
            if rec:
                yield rec["amps"]


def packets_from_csv(path, speed=1.0):
    """Повтор файла в темпе записи — проверка без платы."""
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    ts = [float(r["timestamp"]) for r in rows]
    t0 = ts[0]
    start = time.time()
    for r, t in zip(rows, ts):
        target = (t - t0) / speed
        delay = target - (time.time() - start)
        if delay > 0:
            time.sleep(delay)
        yield [float(r[k]) for k in r if k.startswith("sc")]


def main():
    ap = argparse.ArgumentParser(description="CSI-классификация в реальном времени")
    ap.add_argument("--port")
    ap.add_argument("--baud", type=int, default=921600)
    ap.add_argument("--replay", help="CSV-файл вместо порта (проверка без железа)")
    ap.add_argument("--model", default="results/rf_model.joblib")
    ap.add_argument("--torch", default=None, help="путь к cnn_model.pt")
    ap.add_argument("--fs", type=float, required=True, help="пакетов в секунду")
    ap.add_argument("--win", type=float, default=1.0, help="окно, с")
    ap.add_argument("--smooth", type=float, default=0.3, help="сглаживание, с")
    ap.add_argument("--every", type=float, default=1.0, help="интервал вывода, с")
    ap.add_argument("--speed", type=float, default=1.0, help="ускорение replay")
    args = ap.parse_args()

    if not args.port and not args.replay:
        ap.error("нужен --port или --replay")

    win_len = int(round(args.win * args.fs))
    smooth_n = max(1, int(round(args.smooth * args.fs)))

    source = (packets_from_port(args.port, args.baud) if args.port
              else packets_from_csv(args.replay, args.speed))
    first = next(source)
    predictor = Predictor(args, len(first), win_len, smooth_n)
    print(f"готово: классов {len(predictor.classes)}, окно {win_len} отсчётов, "
          f"сглаживание {smooth_n}, модель {predictor.backend}")

    buf = deque([first], maxlen=win_len + smooth_n)
    n_packets = 1
    t_start = t_last_out = time.time()

    for amps in source:
        buf.append(amps)
        n_packets += 1
        if len(buf) < win_len or time.time() - t_last_out < args.every:
            continue
        arr = np.asarray(buf, dtype=np.float32)             # (отсчётов, поднесущих)
        if smooth_n > 1:
            arr = moving_average(arr, smooth_n)
        window = arr[-win_len:].T                           # (поднесущих, отсчётов)
        label, conf = predictor.predict(window)
        t_last_out = time.time()
        rate = n_packets / (t_last_out - t_start)
        print(f"{time.strftime('%H:%M:%S')}  {label:<6s} {conf:5.1%}  "
              f"[{rate:4.0f} п/с, буфер {len(buf)}]")


if __name__ == "__main__":
    main()
