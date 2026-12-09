#!/usr/bin/env python3
"""Адаптер публичного ESP32 CSI-датасета к формату конвейера.

Замена WiFi-Wild (Zenodo 18431784, файлы restricted, доступ не выдан) на открытый
ESP32 CSI HAR датасет `data/public/hf_wifi_csi`: 4 человека × 4 класса × 100
испытаний × 3 приёмника, лог-файлы CSI_DATA по 128 целых (64 комплексных
поднесущие в виде I/Q пар).

На выходе — npz в том же формате, что даёт src/preprocess.py:
    X (окон, поднесущих, отсчётов), y, rec_id, class_names, params, records

Ключевое для честной оценки: rec_id — это ИСПЫТАНИЕ (человек+класс+номер теста),
а не файл. Три файла одного испытания (dev1..dev3) сняты одновременно, поэтому
они обязаны попадать в один фолд, иначе проверка течёт.

Запуск:
    python src/load_public.py --path data/public/hf_wifi_csi \
        --out data/processed/wild.npz --smooth 0.3 --win 1.0 --overlap 0.5
"""
import argparse
import collections
import glob
import os

import numpy as np

SUB = 64          # поднесущих: 128 целых = 64 пары (re, im)
FRAME = 128


def parse_time_seconds(ts):
    """'18.04.2026 22:44:41.102 +03:00' → секунды внутри суток (для оценки fs)."""
    part = ts.split(" ")[1]
    h, m, s = part.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def read_file(path):
    """→ (время[с], амплитуды[n, 64]); битые строки пропускаются."""
    ts, amp = [], []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if " CSI_DATA," not in line:
                continue
            head, rest = line.split(" CSI_DATA,", 1)
            i0, i1 = rest.find('"['), rest.rfind("]")
            if i0 < 0 or i1 < 0:
                continue                      # известный битый первый кадр
            try:
                vals = np.fromstring(rest[i0 + 1:i1 + 1].strip("[] "), sep=",",
                                     dtype=np.float64)
            except Exception:
                continue
            if vals.size != FRAME:
                continue
            try:
                t = parse_time_seconds(head.strip())
            except Exception:
                continue
            re, im = vals[0::2], vals[1::2]
            ts.append(t)
            amp.append(np.sqrt(re * re + im * im))
    if not ts:
        return np.empty(0), np.empty((0, SUB))
    return np.asarray(ts), np.asarray(amp, dtype=np.float32)


def estimate_fs(t):
    dt = np.diff(t)
    dt = dt[(dt > 1e-3) & (dt < 1.0)]
    return float(1.0 / np.median(dt)) if dt.size else 0.0


def moving_average(x, win):
    if win <= 1 or len(x) < win:
        return x
    kernel = np.ones(win, dtype=np.float32) / win
    pad = win // 2
    xp = np.pad(x, ((pad, pad), (0, 0)), mode="reflect")
    return np.stack([np.convolve(xp[:, c], kernel, mode="valid")[: len(x)]
                     for c in range(x.shape[1])], axis=1).astype(np.float32)


def make_windows(x, win_len, step):
    if len(x) < win_len:
        return np.empty((0, x.shape[1], win_len), dtype=np.float32)
    return np.stack([x[s:s + win_len].T for s in range(0, len(x) - win_len + 1, step)]
                    ).astype(np.float32)


def main():
    ap = argparse.ArgumentParser(description="ESP32 CSI .data → npz конвейера")
    ap.add_argument("--path", default="data/public/hf_wifi_csi")
    ap.add_argument("--out", default="data/processed/wild.npz")
    ap.add_argument("--smooth", type=float, default=0.3, help="сглаживание, с")
    ap.add_argument("--win", type=float, default=1.0, help="окно, с")
    ap.add_argument("--overlap", type=float, default=0.5)
    ap.add_argument("--limit", type=int, default=0, help="только N файлов (отладка)")
    ap.add_argument("--fs", type=float, default=None,
                    help="частота пакетов, Гц (по умолчанию — медиана по датасету)")
    args = ap.parse_args()

    files = sorted(glob.glob(os.path.join(args.path, "**", "*.data"), recursive=True))
    if args.limit:
        files = files[: args.limit]
    if not files:
        raise SystemExit(f"в {args.path} нет .data файлов")
    print(f"файлов: {len(files)}")

    # Частота у ESP32 гуляет 23–28 Гц от файла к файлу, а длина окна должна быть
    # одинаковой во всём датасете (иначе окна не складываются в один массив).
    # Поэтому берём одно значение на весь датасет: медиану по выборке файлов.
    if args.fs:
        fs_global = float(args.fs)
    else:
        sample = files[:: max(1, len(files) // 120)][:120]
        est = []
        for p in sample:
            t, _ = read_file(p)
            if len(t) > 8:
                f = estimate_fs(t)
                if 5 < f < 200:
                    est.append(f)
        fs_global = float(np.median(est)) if est else 25.0
    print(f"частота на весь датасет (медиана): {fs_global:.2f} Гц")

    trials = collections.OrderedDict()   # (person, label, test) → rec_id
    X, y, rec, persons, trials_of_win = [], [], [], [], []
    meta = []
    skipped = 0

    for path in files:
        rel = os.path.relpath(path, args.path).split(os.sep)
        person = next((p for p in rel if p.startswith("id_person_")), "unknown")
        label = next((p for p in rel if p.startswith("label_")), "unknown")
        test = next((p for p in rel if p.startswith("test_")), "unknown")
        dev = "dev" + os.path.basename(path).split("__dev")[-1][0] \
            if "__dev" in os.path.basename(path) else "dev?"

        t, a = read_file(path)
        if len(t) < 8:
            skipped += 1
            continue
        fs = estimate_fs(t)
        if fs <= 0:
            skipped += 1
            continue

        win_len = max(4, int(round(args.win * fs_global)))
        step = max(1, int(round(win_len * (1.0 - args.overlap))))
        smooth = max(1, int(round(args.smooth * fs_global)))

        w = make_windows(moving_average(a, smooth), win_len, step)
        if w.size == 0:
            skipped += 1
            continue

        key = (person, label, test)
        rid = trials.setdefault(key, len(trials))

        X.append(w)
        y.extend([label] * len(w))
        rec.extend([rid] * len(w))
        persons.extend([person] * len(w))
        trials_of_win.extend([f"{person}|{label}|{test}"] * len(w))
        meta.append({"file": os.path.relpath(path, args.path), "person": person,
                     "label": label, "test": test, "dev": dev,
                     "rec_id": rid, "fs": round(fs, 2),
                     "packets": int(len(t)), "windows": int(len(w)),
                     "subcarriers": int(a.shape[1])})

    if not X:
        raise SystemExit("ни одного окна не получилось")

    X = np.concatenate(X, axis=0)
    labels = np.array(y)
    class_names = sorted(set(y))
    y_idx = np.array([class_names.index(v) for v in labels], dtype=np.int64)

    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    np.savez_compressed(
        args.out, X=X, y=y_idx, rec_id=np.array(rec, dtype=np.int64),
        class_names=np.array(class_names),
        persons=np.array(persons),
        group_names=np.array(trials_of_win),
        params=np.array([{"smooth_s": args.smooth, "win_s": args.win,
                          "overlap": args.overlap, "source": "hf_wifi_csi"}]),
        records=np.array(meta, dtype=object),
    )

    print(f"испытаний (rec_id): {len(trials)}, файлов пропущено: {skipped}")
    print(f"окон: {X.shape[0]}, поднесущих: {X.shape[1]}, длина окна: {X.shape[2]}")
    print(f"классы: {list(class_names)}")
    print(f"людей: {len(set(persons))}, сохранено: {args.out}")


if __name__ == "__main__":
    main()
