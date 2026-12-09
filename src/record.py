#!/usr/bin/env python3
"""Запись одного блока датасета: обратный отсчёт, сигнал, отдельный CSV, JSON.

Пример:
    python src/record.py --port /dev/ttyACM0 --label walk --repeats 30 \
        --person p1 --out data/raw/v1 --minutes 3

Каждый повтор — отдельный CSV (3 с записи), метка ставится на весь блок.
Рядом кладётся JSON с условиями записи: их нельзя восстановить потом по данным,
а в отчёте они обязательны.
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime

from serial_reader import parse_line   # лежит в той же папке src/


def beep(times=1, pause=0.15):
    for _ in range(times):
        print("\a", end="", flush=True)
        time.sleep(pause)


def record_one(ser, path, label, seconds, warmup=2.0):
    import csv
    kept = dropped = 0
    n_sub = None
    t_end = time.time() + warmup + seconds
    with open(path, "w", newline="") as f:
        writer = None
        while time.time() < t_end:
            line = ser.readline()
            if not line:
                continue
            rec = parse_line(line.decode("utf-8", "replace"))
            if rec is None:
                dropped += 1
                continue
            if time.time() < t_end - seconds:    # warmup: греем буфер, не пишем
                continue
            if writer is None:
                n_sub = len(rec["amps"])
                writer = csv.writer(f)
                writer.writerow(["timestamp", "label", "rssi"]
                                + [f"sc{i}" for i in range(n_sub)])
            writer.writerow([f"{time.time():.6f}", label, rec["rssi"]]
                            + [f"{a:.4f}" for a in rec["amps"]])
            kept += 1
    return kept, dropped, n_sub


def main():
    ap = argparse.ArgumentParser(description="Запись блока CSI-датасета")
    ap.add_argument("--port", required=True)
    ap.add_argument("--baud", type=int, default=921600)
    ap.add_argument("--label", required=True,
                    choices=["empty", "walk", "stand", "sit", "wave"])
    ap.add_argument("--repeats", type=int, default=30)
    ap.add_argument("--seconds", type=float, default=3.0, help="длительность повтора")
    ap.add_argument("--pause", type=float, default=2.0, help="пауза между повторами")
    ap.add_argument("--person", default="p1")
    ap.add_argument("--out", default="data/raw/v1")
    ap.add_argument("--room", default="lab_301")
    ap.add_argument("--distance", type=float, default=2.5, help="TX-RX, м")
    ap.add_argument("--height", type=float, default=1.0, help="высота антенн, м")
    ap.add_argument("--firmware", default="esp-idf unknown")
    ap.add_argument("--countdown", type=int, default=3)
    args = ap.parse_args()

    import serial
    os.makedirs(args.out, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    meta_path = os.path.join(args.out, f"{stamp}_{args.person}_{args.label}.json")
    files, stats = [], []

    with serial.Serial(args.port, args.baud, timeout=1) as ser:
        print(f"блок «{args.label}», {args.repeats} повторов по {args.seconds} с. "
              f"Порядок: отсчёт → сигнал → действие → сигнал.")
        for i in range(1, args.repeats + 1):
            for k in range(args.countdown, 0, -1):
                print(f"\rповтор {i}/{args.repeats}: старт через {k}…  ", end="",
                      flush=True)
                time.sleep(1)
            beep(1)
            name = f"{stamp}_{args.person}_{args.label}_{i:02d}.csv"
            path = os.path.join(args.out, name)
            kept, dropped, n_sub = record_one(ser, path, args.label, args.seconds)
            beep(2, 0.1)
            rate = kept / args.seconds
            files.append(name)
            stats.append({"file": name, "packets": kept, "dropped": dropped,
                          "packets_per_s": round(rate, 1)})
            print(f"\rповтор {i}/{args.repeats}: {kept} пакетов, {rate:.0f} п/с      ")
            if rate < 40:
                print("  ВНИМАНИЕ: частота низкая, повтор лучше переснять")
            time.sleep(args.pause)

    meta = {
        "block": {
            "label": args.label, "repeats": args.repeats,
            "seconds_per_repeat": args.seconds, "pause_s": args.pause,
            "started": stamp,
        },
        "setup": {
            "room": args.room, "person": args.person,
            "distance_m": args.distance, "height_m": args.height,
            "firmware": args.firmware, "port": args.port, "baud": args.baud,
            "door_closed": True,
        },
        "files": stats,
    }
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    print(f"\nзаписано файлов: {len(files)}\nописание: {meta_path}")
    rates = [s["packets_per_s"] for s in stats]
    if rates:
        print(f"частота: медиана {sorted(rates)[len(rates)//2]:.0f} п/с, "
              f"минимум {min(rates):.0f} п/с")


if __name__ == "__main__":
    main()
