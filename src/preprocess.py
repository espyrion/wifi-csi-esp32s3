#!/usr/bin/env python3
"""Предобработка: сглаживание, нарезка на окна, сохранение датасета.

Пример:
    python src/preprocess.py --raw data/raw/v1 --out data/processed/v1.npz \
        --smooth 0.3 --win 1.0 --overlap 0.5

Правило: все параметры (частота, длина окна, перекрытие, сглаживание) —
аргументы командной строки, а не константы в коде. Именно эти значения потом
попадают в отчёт, поэтому они же сохраняются внутрь npz.
"""
import argparse
import glob
import os

import numpy as np
import pandas as pd


def load_csv(path):
    """→ (время, rssi, амплитуды[n, поднесущих], метка)"""
    df = pd.read_csv(path)
    cols = [c for c in df.columns if c.startswith("sc")]
    if not cols:
        raise ValueError(f"{path}: нет колонок sc*")
    t = df["timestamp"].to_numpy(dtype=np.float64)
    rssi = df["rssi"].to_numpy(dtype=np.float32) if "rssi" in df else None
    x = df[cols].to_numpy(dtype=np.float32)
    label = str(df["label"].iloc[0]) if "label" in df else "none"
    return t, rssi, x, label


def estimate_fs(t):
    """Частота пакетов по медианному интервалу между отметками времени."""
    dt = np.diff(t)
    dt = dt[(dt > 1e-4) & (dt < 1.0)]
    if dt.size == 0:
        return 0.0
    return float(1.0 / np.median(dt))


def moving_average(x, win):
    """Скользящее среднее по времени (ось 0), края — отражением."""
    if win <= 1:
        return x
    kernel = np.ones(win, dtype=np.float32) / win
    pad = win // 2
    xp = np.pad(x, ((pad, pad), (0, 0)), mode="reflect")
    return np.apply_along_axis(lambda col: np.convolve(col, kernel, mode="valid"),
                               axis=0, arr=xp)[: len(x)]


def make_windows(x, win_len, step):
    """→ (число окон, поднесущих, win_len)"""
    if len(x) < win_len:
        return np.empty((0, x.shape[1], win_len), dtype=np.float32)
    starts = range(0, len(x) - win_len + 1, step)
    return np.stack([x[s:s + win_len].T for s in starts]).astype(np.float32)


def process_dir(raw_dir, smooth_s=0.3, win_s=1.0, overlap=0.5, fs=None, trim=0.0):
    files = sorted(glob.glob(os.path.join(raw_dir, "*.csv")))
    if not files:
        raise SystemExit(f"в {raw_dir} нет CSV")

    X, y, rec, meta = [], [], [], []
    labels = sorted({load_csv(f)[3] for f in files[:5]})   # подсказка для человека

    for rec_id, path in enumerate(files):
        t, rssi, x, label = load_csv(path)
        fs_local = fs or estimate_fs(t)
        if fs_local <= 0:
            print(f"  пропуск {os.path.basename(path)}: не определяется частота")
            continue
        if trim > 0:
            cut = int(round(trim * fs_local))
            if len(x) > 2 * cut:
                x = x[cut:len(x) - cut]

        win_len = max(4, int(round(win_s * fs_local)))
        step = max(1, int(round(win_len * (1.0 - overlap))))
        smooth = max(1, int(round(smooth_s * fs_local)))

        x_s = moving_average(x, smooth)
        w = make_windows(x_s, win_len, step)
        if w.size == 0:
            print(f"  пропуск {os.path.basename(path)}: короче одного окна")
            continue

        X.append(w)
        y.extend([label] * len(w))
        rec.extend([rec_id] * len(w))
        meta.append({"rec_id": rec_id, "file": os.path.basename(path),
                     "label": label, "fs": round(fs_local, 2),
                     "packets": int(len(x)), "windows": int(len(w)),
                     "trim": trim})
        print(f"  {os.path.basename(path)}: {len(x)} пакетов, fs={fs_local:.1f}, "
              f"окон {len(w)}")

    if not X:
        raise SystemExit("ни одного окна не получилось")

    X = np.concatenate(X, axis=0)
    y_arr = np.array(y)
    class_names = sorted(set(y))
    y_idx = np.array([class_names.index(v) for v in y_arr])

    return {
        "X": X,
        "y": y_idx,
        "rec_id": np.array(rec),
        "class_names": np.array(class_names),
        "params": np.array([{"smooth_s": smooth_s, "win_s": win_s,
                             "overlap": overlap}]),
        "records": np.array(meta),
    }, meta


def main():
    ap = argparse.ArgumentParser(description="CSI CSV -> окна npz")
    ap.add_argument("--raw", default="data/raw/v1")
    ap.add_argument("--out", default="data/processed/v1.npz")
    ap.add_argument("--smooth", type=float, default=0.3, help="сглаживание, с")
    ap.add_argument("--win", type=float, default=1.0, help="длина окна, с")
    ap.add_argument("--overlap", type=float, default=0.5)
    ap.add_argument("--fs", type=float, default=None, help="частота, если известна")
    ap.add_argument("--trim", type=float, default=0.0,
                    help="срезать по N секунд с краёв каждой записи")
    args = ap.parse_args()

    ds, meta = process_dir(args.raw, args.smooth, args.win, args.overlap,
                           args.fs, args.trim)
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    np.savez_compressed(args.out, **ds)

    fs_all = [m["fs"] for m in meta]
    print(f"\nокон: {len(ds['y'])}, форма X: {ds['X'].shape}, "
          f"классы: {list(ds['class_names'])}")
    print(f"частота: медиана {np.median(fs_all):.1f} п/с "
          f"(мин {min(fs_all):.1f}, макс {max(fs_all):.1f})")
    counts = {c: int((ds["y"] == i).sum()) for i, c in enumerate(ds["class_names"])}
    print(f"окон по классам: {counts}")
    print(f"записей (rec_id): {len(set(ds['rec_id']))}")
    print(f"сохранено: {args.out}")


if __name__ == "__main__":
    main()
