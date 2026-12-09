#!/usr/bin/env python3
"""Приёмка публичного CSI-датасета: что внутри и годится ли он для конвейера.

Ничего не обучает. Отвечает на вопросы, которые надо задать ДО написания
загрузчика: сколько записей, какая реальная частота, сколько поднесущих, есть ли
идентификатор человека/сессии (по нему делится на обучение и проверку), как
распределены классы.

Понимает: CSV (с заголовком и без), JSON/JSONL, текстовые логи ESP-IDF со
строками CSI_DATA, а также архивы .zip / .tar.gz (распаковывает в --extract-to).

Запуск:
    python src/inspect_public.py --path data/WiFi-Wild --sample 40
"""
import argparse
import collections
import csv
import datetime
import glob
import gzip
import io
import json
import os
import re
import statistics
import sys
import tarfile
import zipfile

NUM = re.compile(r"-?\d+(?:\.\d+)?")
CSI_TAG = "CSI_DATA"


# ---------- распаковка ----------
def maybe_extract(path, extract_to):
    if os.path.isdir(path):
        return path
    if not extract_to:
        raise SystemExit(f"{path} — архив. Укажите --extract-to, куда распаковать")
    os.makedirs(extract_to, exist_ok=True)
    low = path.lower()
    if low.endswith(".zip"):
        with zipfile.ZipFile(path) as z:
            z.extractall(extract_to)
    elif low.endswith((".tar.gz", ".tgz", ".tar")):
        with tarfile.open(path) as t:
            t.extractall(extract_to)
    else:
        raise SystemExit(f"формат архива не поддержан: {path} (распакуйте вручную)")
    return extract_to


# ---------- разбор одного файла ----------
def parse_csi_log(path, max_lines=100000):
    """Текстовый лог ESP-IDF: 'timestamp CSI_DATA,<...>, " [re im ...] "'."""
    rows, n_sub = [], None
    with open(path, encoding="utf-8", errors="replace") as f:
        for i, line in enumerate(f):
            if i > max_lines:
                break
            if CSI_TAG not in line:
                continue
            head, _, body = line.partition(CSI_TAG)
            m = re.search(r"\[([^\]]*)\]", body)
            if not m:
                continue
            nums = [float(x) for x in NUM.findall(m.group(1))]
            if len(nums) < 4:
                continue
            if len(nums) % 2:
                nums = nums[:-1]
            amps = [abs(complex(nums[i], nums[i + 1])) for i in range(0, len(nums), 2)]
            n_sub = n_sub or len(amps)
            if len(amps) != n_sub:
                continue
            ts = None
            mt = re.search(r"(\d{2})\.(\d{2})\.(\d{4}) (\d{2}):(\d{2}):(\d{2})\.(\d+)", head)
            if mt:
                # «18.04.2026 22:44:41.143» → секунды, чтобы можно было мерить частоту
                d, mo, y, hh, mi, ss, frac = mt.groups()
                ts = datetime.datetime(int(y), int(mo), int(d), int(hh), int(mi),
                                       int(ss), int(frac.ljust(6, "0")[:6])).timestamp()
            else:
                mn = NUM.findall(head)
                ts = float(mn[-1]) if mn else None
            rows.append((ts, amps))
    return rows, n_sub


def parse_csv(path, max_rows=200000):
    with open(path, encoding="utf-8", errors="replace") as f:
        head = f.readline()
        f.seek(0)
        has_header = bool(re.search(r"[A-Za-z]", head)) and "," in head
        if has_header:
            rdr = csv.DictReader(f)
            rows = []
            for i, r in enumerate(rdr):
                if i > max_rows:
                    break
                rows.append(r)
            cols = list(rows[0].keys()) if rows else (rdr.fieldnames or [])
            sc = [c for c in cols if re.match(r"^(sc|sub|subcarrier|csi)", c, re.I)]
            ts_col = next((c for c in cols if re.search(r"(time|stamp|ts)", c, re.I)), None)
            lbl_col = next((c for c in cols if re.search(r"(label|class|activity|y)$", c, re.I)), None)
            id_col = next((c for c in cols if re.search(r"(person|subject|user|session|rec|trial|id)", c, re.I)
                           and c not in (ts_col, lbl_col)), None)
            return {"kind": "csv", "rows": len(rows), "columns": cols,
                    "n_subcarriers": len(sc) or None, "ts_col": ts_col,
                    "label_col": lbl_col, "id_col": id_col,
                    "labels": collections.Counter(r[lbl_col] for r in rows) if lbl_col else {},
                    "ids": len({r[id_col] for r in rows}) if id_col else 0,
                    "timestamps": [float(r[ts_col]) for r in rows
                                   if ts_col and r[ts_col] not in ("", None)
                                   and re.fullmatch(r"-?\d+(\.\d+)?", str(r[ts_col]).strip())]}
        # CSV без заголовка — читаем как числовую матрицу
        f.seek(0)
        rdr = csv.reader(f)
        rows = [r for i, r in enumerate(rdr) if i <= max_rows]
    if not rows:
        return {"kind": "empty"}
    ncols = max(len(r) for r in rows)
    return {"kind": "csv-noheader", "rows": len(rows), "ncols": ncols,
            "n_subcarriers": ncols - 1, "timestamps": [], "labels": {}, "ids": 0}


def parse_jsonl(path, max_rows=100000):
    recs = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for i, line in enumerate(f):
            if i > max_rows:
                break
            line = line.strip()
            if not line:
                continue
            try:
                recs.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    if not recs:
        return {"kind": "jsonl-empty"}
    keys = list(recs[0].keys()) if isinstance(recs[0], dict) else []
    good = [r for r in recs if isinstance(r, dict) and CSI_TAG in json.dumps(r, ensure_ascii=False)]
    return {"kind": "jsonl", "rows": len(recs), "columns": keys, "csi_records": len(good),
            "n_subcarriers": None, "labels": {}, "ids": 0, "timestamps": []}


def detect_and_parse(path, max_rows=100000):
    low = path.lower()
    with open(path, "rb") as f:
        probe = f.read(4096)
    if probe.startswith(b"\x1f\x8b"):
        with gzip.open(path, "rb") as g:
            probe = g.read(4096)
    text = probe.decode("utf-8", "replace")
    if low.endswith((".jsonl", ".ndjson")):
        return parse_jsonl(path, max_rows)
    if low.endswith(".json"):
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                d = json.load(f)
            if isinstance(d, dict):
                return {"kind": "json-object", "rows": 1, "columns": list(d.keys()),
                        "n_subcarriers": None, "labels": {}, "ids": 0, "timestamps": []}
            return {"kind": "json-array", "rows": len(d), "columns":
                    list(d[0].keys()) if d and isinstance(d[0], dict) else [],
                    "n_subcarriers": None, "labels": {}, "ids": 0, "timestamps": []}
        except Exception as exc:  # noqa: BLE001
            return {"kind": "json-broken", "error": str(exc)[:120]}
    if CSI_TAG in text:
        rows, n_sub = parse_csi_log(path, max_rows)
        return {"kind": "csi-log", "rows": len(rows), "n_subcarriers": n_sub,
                "columns": ["timestamp", "CSI_DATA"], "labels": {}, "ids": 0,
                "timestamps": [r[0] for r in rows if isinstance(r[0], (int, float))]}
    if "," in text:
        return parse_csv(path, max_rows)
    return {"kind": "unknown"}


# ---------- сводка по каталогу ----------
def main():
    ap = argparse.ArgumentParser(description="приёмка публичного CSI-датасета")
    ap.add_argument("--path", required=True, help="каталог или архив с данными")
    ap.add_argument("--extract-to", help="куда распаковать архив")
    ap.add_argument("--sample", type=int, default=25, help="сколько файлов разобрать подробно")
    ap.add_argument("--out", default="results/public_dataset_report.json")
    args = ap.parse_args()

    root = maybe_extract(args.path, args.extract_to)
    files = []
    for dirpath, _dirs, names in os.walk(root):
        for n in names:
            files.append(os.path.join(dirpath, n))
    if not files:
        raise SystemExit(f"в {root} нет файлов")

    by_ext = collections.Counter(os.path.splitext(f)[1].lower() for f in files)
    total_mb = sum(os.path.getsize(f) for f in files) / 1e6
    print(f"каталог: {root}")
    print(f"файлов: {len(files)}, объём: {total_mb:.1f} МБ")
    print("по расширениям: " + ", ".join(f"{e or 'без расширения'}={c}"
                                         for e, c in by_ext.most_common(6)))

    per_kind = collections.Counter()
    parsed = []
    step = max(1, len(files) // args.sample)
    for f in files[::step][:args.sample]:
        if os.path.getsize(f) == 0:
            continue
        try:
            info = detect_and_parse(f, max_rows=20000)
        except Exception as exc:  # noqa: BLE001
            info = {"kind": "error", "error": str(exc)[:120]}
        per_kind[info.get("kind")] += 1
        parsed.append((f, info))
    print("разобрано примеров:", len(parsed), dict(per_kind))

    # частота по меткам времени, если они числовые
    fs_est = None
    stamps = []
    for _f, info in parsed:
        stamps += [t for t in info.get("timestamps", []) if isinstance(t, (int, float))]
    if len(stamps) > 10:
        s = sorted(stamps)
        dt = [b - a for a, b in zip(s, s[1:]) if 1e-6 < b - a < 2.0]
        if dt:
            fs_est = round(1.0 / statistics.median(dt), 2)

    # метки и группировка часто заданы структурой каталогов, а не столбцами
    dir_groups = collections.Counter()
    dir_labels = collections.Counter()
    for f in files:
        parts = os.path.relpath(f, root).split(os.sep)[:-1]
        for p in parts:
            if re.match(r"(label|class|activ|gesture)", p, re.I):
                dir_labels[p] += 1
            if re.match(r"(id_person|person|subject|user|participant)", p, re.I):
                dir_groups[p] += 1
    trials = collections.Counter()
    for f in files:
        parts = os.path.relpath(f, root).split(os.sep)[:-1]
        key = tuple(p for p in parts if re.match(r"(test|trial|rec|session)", p, re.I))
        if key:
            trials[key] += 1

    subs = [info.get("n_subcarriers") for _f, info in parsed if info.get("n_subcarriers")]
    labels = collections.Counter()
    ids = 0
    for _f, info in parsed:
        if isinstance(info.get("labels"), dict):
            labels.update({k: v for k, v in info["labels"].items()})
        ids = max(ids, int(info.get("ids", 0) or 0))

    print("\n--- что видно в выборке ---")
    print("поднесущих в кадре:", statistics.mode(subs) if subs else "не определено")
    print("частота по меткам времени:", f"{fs_est} п/с" if fs_est else "метки не числовые/нет")
    print("классы:", dict(labels) if labels else "не найдены в файлах")
    if dir_labels:
        print("классы по каталогам:", len(dir_labels), "шт.:",
              ", ".join(sorted(dir_labels)[:8]))
    print("различных id (человек/сессия):", ids or "не найден ни один столбец-идентификатор")
    if dir_groups:
        print("людей/исполнителей по каталогам:", len(dir_groups))
    print("триалов/записей по каталогам:", len(trials) or "не выделяются")

    verdict = []
    if not subs:
        verdict.append("не видно, сколько поднесущих: нужен ручной разбор формата")
    if not labels and not dir_labels:
        verdict.append("класс не найден ни в файле, ни в структуре каталогов")
    if not ids:
        verdict.append("нет id человека/сессии: деление на обучение и проверку придётся "
                       "строить по файлу-записи — это допустимо, но надо зафиксировать, по чему")
    print("\n--- вывод ---")
    print("; ".join(verdict) if verdict else "структура пригодна: есть поднесущие, метки и группировка по записям")

    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    report = {"root": root, "files": len(files), "total_mb": round(total_mb, 1),
              "by_extension": dict(by_ext), "kinds": dict(per_kind),
              "subcarriers": statistics.mode(subs) if subs else None,
              "fs_est": fs_est, "labels": dict(labels), "n_ids": ids,
              "dir_labels": len(dir_labels), "dir_people": len(dir_groups),
              "trials": len(trials),
              "verdict": verdict or ["ok"]}
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f"\nсохранено: {args.out}")


if __name__ == "__main__":
    main()
