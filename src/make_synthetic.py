#!/usr/bin/env python3
"""Синтетический CSI-датасет для проверки конвейера без железа (неделя 2).

Формат файлов совпадает с тем, что пишет src/serial_reader.py:
    timestamp,label,rssi,sc0..scN-1

Каждый класс имеет свой характер изменения амплитуд во времени:
    empty — почти статика с редким шумом;
    walk  — медленный дрейф + высокая дисперсия по поднесущим;
    stand — статика с еле заметным движением корпуса;
    sit   — статика, но другая глубина замираний;
    wave  — редкие периодические всплески.
У каждой записи — своё постоянное смещение уровня (как другая расстановка
антенн), поэтому датасет содержит ту же ловушку, что и настоящий.

Запуск:
    python src/make_synthetic.py --out data/raw/v1 --records 3 --seconds 8
"""
import argparse
import os

import numpy as np
import pandas as pd

CLASSES = ["empty", "walk", "stand", "sit", "wave"]


def synth_record(label, seconds, fs, rng, offset, n_sub=32):
    n = int(round(seconds * fs))
    t = np.arange(n) / fs
    base = 1.0 + offset + 0.05 * rng.normal(size=n_sub)
    amp = np.repeat(base[None, :], n, axis=0)

    sub_idx = np.arange(n_sub)[None, :]
    if label == "empty":
        amp += 0.02 * rng.normal(size=(n, n_sub))
    elif label == "walk":
        drift = 0.35 * np.sin(2 * np.pi * 0.7 * t)[:, None]
        ripple = 0.18 * np.sin(2 * np.pi * (0.9 + 0.02 * sub_idx) * t[:, None]
                             + sub_idx * 0.3)
        amp += drift + ripple + 0.10 * rng.normal(size=(n, n_sub))
    elif label == "stand":
        amp += 0.05 * np.sin(2 * np.pi * 0.25 * t)[:, None] + 0.04 * rng.normal(size=(n, n_sub))
    elif label == "sit":
        amp += 0.03 * np.sin(2 * np.pi * 0.15 * t)[:, None] + 0.03 * rng.normal(size=(n, n_sub))
    elif label == "wave":
        bursts = (np.sin(2 * np.pi * 1.2 * t) > 0.85).astype(float)[:, None]
        amp += 0.45 * bursts * np.sign(np.sin(2 * np.pi * 5 * t))[:, None]
        amp += 0.06 * rng.normal(size=(n, n_sub))
    return t, np.abs(amp)


def main():
    ap = argparse.ArgumentParser(description="синтетический CSI-датасет")
    ap.add_argument("--out", default="data/raw/v1")
    ap.add_argument("--records", type=int, default=3, help="записей на класс")
    ap.add_argument("--seconds", type=float, default=8.0)
    ap.add_argument("--fs", type=float, default=95.0)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    rng = np.random.default_rng(args.seed)
    written = []
    for i, label in enumerate(CLASSES):
        for r in range(1, args.records + 1):
            # сквозной номер повтора: в отсортированном порядке классы чередуются
            idx = (r - 1) * len(CLASSES) + i + 1
            offset = rng.normal(scale=0.6)      # своё смещение записи
            t, amp = synth_record(label, args.seconds, args.fs, rng, offset)
            df = pd.DataFrame(amp, columns=[f"sc{j}" for j in range(amp.shape[1])])
            df.insert(0, "rssi", -45 + rng.normal(scale=1.5, size=len(df)).round(1))
            df.insert(0, "label", label)
            df.insert(0, "timestamp", (t + 1_700_000_000 + r * 10).round(6))
            name = f"20261111_p1_{idx:02d}_{label}.csv"
            df.to_csv(os.path.join(args.out, name), index=False)
            written.append((name, len(df), round(offset, 2)))

    print(f"записано файлов: {len(written)} в {args.out}")
    for name, n, off in written:
        print(f"  {name:32s} {n:4d} пакетов  смещение записи {off:+.2f}")


if __name__ == "__main__":
    main()
