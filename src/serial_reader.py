#!/usr/bin/env python3
"""Чтение потока CSI с ESP32-S3 и запись в CSV.

Примеры:
    python src/serial_reader.py --port /dev/ttyACM0 --label walk \
        --out data/raw/p1_walk_01.csv
    python src/serial_reader.py --file samples.txt --out /tmp/probe.csv  # без железа

Формат строки берётся из примера csi_recv (esp-csi): метка CSI_DATA, служебные
поля через запятую и массив пар [re im re im ...]. Парсер намеренно терпимый:
порядок служебных полей в разных версиях ESP-IDF отличается, поэтому RSSI
ищется как первое целое в диапазоне -120..0, а массив извлекается по скобкам.
"""
import argparse
import csv
import re
import sys
import time
from math import hypot

MARKER = "CSI_DATA"
NUM = re.compile(r"-?\d+(?:\.\d+)?")


def parse_line(line: str):
    """Разобрать одну строку. Возвращает dict или None, если строка не CSI.

    Метка ищется в любом месте строки: ESP32-CSI-Tool печатает её с начала
    строки, а логгеры (и датасеты вида WiFi-Wild) добавляют спереди метку
    времени — такие строки тоже обязаны разбираться.
    """
    line = line.strip()
    pos = line.find(MARKER)
    if pos < 0:
        return None

    body = line[pos + len(MARKER):]
    m = re.search(r"\[([^\]]*)\]", body)
    if not m:
        return None

    nums = [float(x) for x in NUM.findall(m.group(1))]
    if len(nums) < 4:
        return None
    if len(nums) % 2:
        nums = nums[:-1]

    amps = [hypot(nums[i], nums[i + 1]) for i in range(0, len(nums), 2)]

    rssi = None
    for token in body[:m.start()].split(","):
        token = token.strip()
        try:
            value = int(token)
        except ValueError:
            continue
        if -120 <= value < 0:
            rssi = value
            break

    return {"rssi": rssi, "amps": amps}


def run(stream, out_path, label, duration=None, live=True):
    kept = dropped = 0
    n_sub = None
    t0 = time.time()

    with open(out_path, "w", newline="") as f:
        writer = None
        for line in stream:
            if duration and time.time() - t0 > duration:
                break
            if isinstance(line, bytes):        # pyserial отдаёт bytes
                line = line.decode("utf-8", errors="replace")
            rec = parse_line(line)
            if rec is None:
                dropped += 1
                continue
            if writer is None:
                n_sub = len(rec["amps"])
                writer = csv.writer(f)
                writer.writerow(["timestamp", "label", "rssi"]
                                + [f"sc{i}" for i in range(n_sub)])
            if len(rec["amps"]) != n_sub:      # другая раскладка поднесущих
                dropped += 1
                continue
            writer.writerow([f"{time.time():.6f}", label,
                             "" if rec["rssi"] is None else rec["rssi"]]
                            + [f"{a:.4f}" for a in rec["amps"]])
            kept += 1

    dt = time.time() - t0
    rate = kept / dt if dt > 0 else 0.0
    tail = f", ~{rate:.1f} пакетов/с" if live else ""
    print(f"строк принято: {kept}, отброшено: {dropped}, "
          f"поднесущих: {n_sub}{tail}", file=sys.stderr)
    if dropped > kept * 0.1:
        print("ВНИМАНИЕ: больше 10% строк отброшено — проверьте формат и скорость порта",
              file=sys.stderr)
    return kept, dropped, n_sub


def main():
    ap = argparse.ArgumentParser(description="ESP32 CSI -> CSV")
    ap.add_argument("--port", help="последовательный порт, например /dev/ttyACM0")
    ap.add_argument("--baud", type=int, default=921600, help="скорость порта")
    ap.add_argument("--file", help="читать из текстового файла вместо порта")
    ap.add_argument("--out", required=True, help="выходной CSV")
    ap.add_argument("--label", default="none", help="метка класса на весь файл")
    ap.add_argument("--duration", type=float, help="остановиться через N секунд")
    args = ap.parse_args()

    if args.file:
        with open(args.file, encoding="utf-8", errors="replace") as f:
            run(f, args.out, args.label, args.duration, live=False)
        return

    if not args.port:
        ap.error("нужен либо --port, либо --file")

    import serial  # pyserial
    with serial.Serial(args.port, args.baud, timeout=1) as ser:
        run(iter(ser.readline, b""), args.out, args.label, args.duration)


if __name__ == "__main__":
    main()
