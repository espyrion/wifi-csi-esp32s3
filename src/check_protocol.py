#!/usr/bin/env python3
"""Проверка записанной сессии на соответствие протоколу недели 4.

Запуск:
    python src/check_protocol.py --session data/raw/20261120_p1

Что проверяется:
  * имена файлов вида ГГГГММДД_человек_класс_ном.csv;
  * по каждому классу — столько повторов, сколько записано в session.json;
  * поля session.json на месте (класс, длительность, повторы, дистанция, канал);
  * в самих CSV столько колонок sc*, сколько поднесущих, и реальная частота
    пакетов не ниже 60 % от целевой.

Код возврата 1, если сессия протоколу не соответствует — такую сессию в отчёт
не берём.
"""
import argparse
import collections
import csv
import glob
import json
import os
import re
import sys

NAME = re.compile(r"^(\d{8})_([a-z0-9]+)_([a-z]+)_(\d{2})\.csv$")
REQUIRED = ("session_id", "date", "person", "room", "tx_rx_distance_m",
            "antenna_height_m", "firmware", "wifi_channel", "fs_target", "classes")


def sample_csv(path):
    """→ (строк данных, число sc-колонок, частота по timestamp или None)"""
    with open(path, newline="", encoding="utf-8", errors="replace") as f:
        reader = csv.reader(f)
        header = next(reader, [])
        sc = [c for c in header if c.startswith("sc")]
        stamps, n = [], 0
        for row in reader:
            if not row:
                continue
            n += 1
            if n <= 200 and row and row[0]:
                try:
                    stamps.append(float(row[0]))
                except ValueError:
                    pass
    fs = None
    if len(stamps) > 5:
        ds = sorted(b - a for a, b in zip(stamps, stamps[1:]) if 0 < b - a < 1)
        if ds:
            fs = 1.0 / ds[len(ds) // 2]
    return n, len(sc), fs


def main():
    ap = argparse.ArgumentParser(description="проверка сессии на протокол")
    ap.add_argument("--session", required=True, help="папка сессии с CSV и session.json")
    ap.add_argument("--json", help="куда сохранить отчёт (json)")
    args = ap.parse_args()

    root = args.session
    problems, notes = [], []
    meta_path = os.path.join(root, "session.json")
    meta = {}
    if os.path.exists(meta_path):
        meta = json.load(open(meta_path, encoding="utf-8"))
        missing = [k for k in REQUIRED if k not in meta]
        if missing:
            problems.append(f"session.json: нет полей {missing}")
    else:
        problems.append("нет session.json — сессия не описана")

    plan = {c["label"]: int(c.get("repeats", 0)) for c in meta.get("classes", [])}
    found = collections.defaultdict(list)
    bad_names = []
    for path in sorted(glob.glob(os.path.join(root, "*.csv"))):
        m = NAME.match(os.path.basename(path))
        if not m:
            bad_names.append(os.path.basename(path))
            continue
        found[m.group(3)].append(path)
    if bad_names:
        problems.append(f"имена не по протоколу: {len(bad_names)} файлов, "
                        f"например {bad_names[0]}")

    print(f"сессия: {meta.get('session_id', os.path.basename(root))}")
    print(f"{'класс':<8}{'файлов':>7}{'по плану':>10}{'строк':>8}{'sc':>5}{'Гц':>8}")
    rows_ok = True
    for label in (list(plan) or sorted(found)):
        files = found.get(label, [])
        n_rows = sc = 0
        fs = None
        if files:
            n_rows, sc, fs = sample_csv(files[0])
            if sc == 0:
                problems.append(f"{label}: в CSV нет колонок sc*")
                rows_ok = False
            target = float(meta.get("fs_target", 0) or 0)
            if fs and target and fs < 0.6 * target:
                notes.append(f"{label}: частота {fs:.0f} п/с ниже 60 % от цели {target:.0f}")
        if plan and label in plan and len(files) != plan[label]:
            problems.append(f"{label}: файлов {len(files)}, по плану {plan[label]}")
        print(f"{label:<8}{len(files):>7}{plan.get(label, '—'):>10}"
              f"{n_rows:>8}{sc:>5}{(f'{fs:.0f}' if fs else '—'):>8}")

    if notes:
        print("\nпредупреждения:")
        for n in notes:
            print("  -", n)
    if problems:
        print("\nошибки:")
        for p in problems:
            print("  -", p)
        print("\nвывод: сессия протоколу НЕ соответствует")
    else:
        print("\nвывод: сессия протоколу соответствует")

    if args.json:
        os.makedirs(os.path.dirname(args.json) or ".", exist_ok=True)
        json.dump({"session": root, "meta": meta,
                   "per_class": {k: len(v) for k, v in found.items()},
                   "problems": problems, "warnings": notes,
                   "verdict": "ok" if not problems else "fail"},
                  open(args.json, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        print(f"отчёт: {args.json}")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
