#!/usr/bin/env python3
"""Экспорт CsiNet (results/cnn_model.pt) в чистый C для ESP32-S3.

Что делает:
  1. читает state_dict/classes/mean/std/shape из results/cnn_model.pt;
  2. пишет firmware/csi_edge/weights.h (float32) или weights_int8.h (--int8);
  3. вытаскивает окна из тестового блока реальных записей (последние 15 %
     каждой записи, тот же block-split, что в train_cnn_real.py), считает
     эталонные вероятности PyTorch и пишет firmware/csi_edge/test_vectors.h;
  4. проверяет сам себя: перечитывает сгенерированные хедеры, гоняет
     независимый forward на numpy и сравнивает с PyTorch.

Окна в test_vectors.h — уже после moving_average (сглаживание 0.3 с), но до
z-score: нормализацию (x-mean)/std делает C, как в Predictor из realtime.py.

Пример:
    .venv/bin/python src/export_c_model.py
    .venv/bin/python src/export_c_model.py --int8
"""
import argparse
import datetime as dt
import json
import os
import re
import sys

import numpy as np
import torch

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from preprocess import estimate_fs, load_csv, make_windows, moving_average  # noqa: E402
from train_cnn import CsiNet  # noqa: E402

LABEL_MAP = {
    "покой": "rest",
    "ходьба": "walk",
    "сажусь и встаю": "sit_stand",
    "махание руками": "wave",
}
FRACTIONS = (0.70, 0.15, 0.15)


# --------------------------------------------------------------------------- #
# выгрузка окна из тестового блока записи
# --------------------------------------------------------------------------- #
def label_for(path):
    stem = os.path.splitext(os.path.basename(path))[0]
    if stem in LABEL_MAP:
        return LABEL_MAP[stem]
    for key, name in LABEL_MAP.items():
        if key in stem:
            return name
    return stem.replace(" ", "_")


def load_record(path):
    """(t, x, fs) — сырые амплитуды записи."""
    t, _rssi, x, _lab = load_csv(path)
    fs = estimate_fs(t)
    if fs <= 0:
        raise SystemExit(f"нет частоты в {path}")
    return t, x, fs


def test_windows(x, fs, win_len, step, smooth_s=0.3):
    """Последние 15 % записи -> окна (как в train_cnn_real.py block_split).

    win_len/step — общие на весь датасет (по медианной частоте), как в
    train_cnn_real.py: иначе записи с другой fs дают окно 101 отсчёт.
    """
    smooth = max(1, int(round(smooth_s * fs)))
    x_s = moving_average(x, smooth)
    cuts = np.cumsum([0] + [int(round(len(x_s) * f)) for f in FRACTIONS])
    cuts[-1] = len(x_s)
    seg = x_s[cuts[2]:cuts[3]]
    return make_windows(seg, win_len, step)


def softmax(z):
    z = z - z.max(axis=1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=1, keepdims=True)


# --------------------------------------------------------------------------- #
# независимый forward на numpy — проверка того, что попадёт в C
# --------------------------------------------------------------------------- #
def conv1d(x, w, b, pad):
    """x: (Cin, T), w: (Cout, Cin, k) -> (Cout, T)."""
    cout, cin, k = w.shape          # noqa: F841
    t = x.shape[1]
    xp = np.pad(x, ((0, 0), (pad, pad)), mode="constant")
    y = np.empty((w.shape[0], t), dtype=np.float32)
    for o in range(w.shape[0]):
        acc = np.zeros(t, dtype=np.float32)
        for i in range(w.shape[1]):
            for kk in range(k):
                acc += w[o, i, kk] * xp[i, kk:kk + t]
        y[o] = acc + np.float32(b[o])
    return y


def maxpool2(x):
    c, t = x.shape
    return x[:, : t // 2 * 2].reshape(c, t // 2, 2).max(axis=2)


def adaptive_avg_pool(x, out_size):
    c, t = x.shape
    y = np.empty((c, out_size), dtype=np.float32)
    for o in range(out_size):
        s = (o * t) // out_size
        e = -(-((o + 1) * t) // out_size)      # ceil
        y[:, o] = x[:, s:e].mean(axis=1)
    return y


def numpy_forward(sd, win, mean, std):
    """win: (128, 100) амплитуды -> вероятности (4,). float32 на всём пути."""
    x = ((np.asarray(win, dtype=np.float32) - np.float32(mean)) / np.float32(std)).astype(np.float32)
    x = conv1d(x, sd["features.0.weight"].numpy(), sd["features.0.bias"].numpy(), 2)
    x = np.maximum(x, 0)
    x = maxpool2(x)
    x = conv1d(x, sd["features.3.weight"].numpy(), sd["features.3.bias"].numpy(), 1)
    x = np.maximum(x, 0)
    x = maxpool2(x)
    x = conv1d(x, sd["features.6.weight"].numpy(), sd["features.6.bias"].numpy(), 1)
    x = np.maximum(x, 0)
    x = adaptive_avg_pool(x, 8)
    flat = x.reshape(-1)                          # порядок channel-major, как nn.Flatten
    logits = sd["head.2.weight"].numpy() @ flat + sd["head.2.bias"].numpy()
    return softmax(logits[None, :].astype(np.float32))[0]


# --------------------------------------------------------------------------- #
# генерация хедеров
# --------------------------------------------------------------------------- #
def fmt(v):
    s = f"{float(v):.9g}"
    if not any(ch in s for ch in ".eE"):
        s += ".0"          # иначе C прочтёт 0f как восьмеричное 0 + мусор
    return s + "f"


def write_weights(dst, sd, mean, std, classes, shape, int8=False):
    names = [
        ("W1", "features.0.weight", "b1", "features.0.bias"),
        ("W2", "features.3.weight", "b2", "features.3.bias"),
        ("W3", "features.6.weight", "b3", "features.6.bias"),
        ("W4", "head.2.weight", "b4", "head.2.bias"),
    ]
    scales = []
    lines = [
        "/* Автогенерация: src/export_c_model.py. Руками не править. */",
        "#ifndef CSI_WEIGHTS_H",
        "#define CSI_WEIGHTS_H",
        "",
        "#include <stdint.h>",
        "",
        "#define CSI_N_SUB     %d" % shape[0],
        "#define CSI_N_TIME    %d" % shape[1],
        "#define CSI_N_CLASSES %d" % len(classes),
        "#define CSI_WEIGHTS_INT8 %d" % (1 if int8 else 0),
        "#define CSI_MEAN      %s" % fmt(mean),
        "#define CSI_STD       %s" % fmt(std),
        "",
        "static const char *const CSI_CLASSES[CSI_N_CLASSES] = { %s };"
        % ", ".join('"%s"' % c for c in classes),
        "",
    ]
    if int8:
        lines.insert(4, "/* Целочисленные веса: int8 на тензор + per-tensor scale. */")
    for arr, key, bias, bkey in names:
        w = sd[key].numpy().astype(np.float32)
        b = sd[bkey].numpy().astype(np.float32)
        lines.append(f"#define {arr}_N {w.size}")
        if int8:
            scale = float(np.abs(w).max()) / 127.0 or 1.0
            q = np.clip(np.round(w / scale), -127, 127).astype(np.int8)
            scales.append(scale)
            lines.append(f"#define {arr}_SCALE {scale:.9g}f")
            lines.append(f"static const int8_t {arr}[{q.size}] = {{")
            flat = q.reshape(-1)
        else:
            scales.append(1.0)
            lines.append(f"#define {arr}_SCALE 1.0f  /* float32: де-квантизация не нужна */")
            lines.append(f"static const float {arr}[{w.size}] = {{")
            flat = w.reshape(-1)
        chunk = []
        for i, v in enumerate(flat):
            chunk.append("%d" % v if int8 else fmt(v))
            if len(chunk) == 12:
                lines.append("  " + ", ".join(chunk) + ",")
                chunk = []
        if chunk:
            lines.append("  " + ", ".join(chunk) + ",")
        lines.append("};")
        lines.append("")
        lines.append(f"static const float {bias}[{b.size}] = {{ "
                     + ", ".join(fmt(v) for v in b.reshape(-1)) + " };")
        lines.append("")
    lines += ["#endif /* CSI_WEIGHTS_H */", ""]
    with open(dst, "w") as f:
        f.write("\n".join(lines))
    return os.path.getsize(dst)


def write_test_vectors(dst, wins, probs, trues):
    lines = [
        "/* Автогенерация: src/export_c_model.py. Руками не править.",
        " * Окна — реальные тестовые окна (последние 15 % записей),",
        " * уже после moving_average, до z-score. PROBS — эталон PyTorch. */",
        "#ifndef CSI_TEST_VECTORS_H",
        "#define CSI_TEST_VECTORS_H",
        "",
        "#include <stdint.h>",
        "",
        "#define TEST_N %d" % len(wins),
        "",
        "static const char *const TEST_TRUE[TEST_N] = { %s };"
        % ", ".join('"%s"' % t for t in trues),
        "",
        "/* эталонные вероятности PyTorch softmax, порядок CSI_CLASSES */",
        "static const float TEST_PROBS[TEST_N][4] = {",
    ]
    for p in probs:
        lines.append("  { " + ", ".join(fmt(v) for v in p) + " },")
    lines += ["};", "", "/* окна: (128 поднесущих) x (100 отсчётов), row-major [sub][time] */",
              "static const float TEST_WIN[TEST_N][128 * 100] = {"]
    for i, w in enumerate(wins):
        lines.append(f"  {{ /* окно {i}, label={trues[i]} */")
        flat = np.asarray(w, dtype=np.float32).reshape(-1)
        chunk = []
        for v in flat:
            chunk.append(fmt(v))
            if len(chunk) == 12:
                lines.append("  " + ", ".join(chunk) + ",")
                chunk = []
        if chunk:
            lines.append("  " + ", ".join(chunk) + ",")
        lines.append("  },")
    lines += ["};", "", "#endif /* CSI_TEST_VECTORS_H */", ""]
    with open(dst, "w") as f:
        f.write("\n".join(lines))
    return os.path.getsize(dst)


# --------------------------------------------------------------------------- #
def parse_arrays(txt):
    """{имя: np.float32[...]} из сгенерированного хедера (только массивы)."""
    out = {}
    for m in re.finditer(r"static const float (\w+)\[\d+\] = \{(.*?)\};", txt, re.S):
        out[m.group(1)] = np.array(
            [float(x.rstrip("f")) for x in
             re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?f", m.group(2))],
            dtype=np.float32)
    return out


def main():
    ap = argparse.ArgumentParser(description="CsiNet -> чистый C (ESP32-S3)")
    ap.add_argument("--model", default=os.path.join(ROOT, "results/cnn_model.pt"))
    ap.add_argument("--out", default=os.path.join(ROOT, "firmware/csi_edge"))
    ap.add_argument("--raw", default="/run/media/" + os.environ.get("USER", "user") + "/Ventoy")
    ap.add_argument("--int8", action="store_true", help="int8-веса + per-tensor scale")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    ckpt = torch.load(args.model, map_location="cpu")
    sd = ckpt["state_dict"]
    classes = list(ckpt["classes"])
    mean, std = float(ckpt["mean"]), float(ckpt["std"])
    shape = list(ckpt["shape"])
    print(f"модель: {args.model}")
    print(f"  classes={classes} shape={shape} mean={mean:.6f} std={std:.6f}")

    model = CsiNet(shape[0], shape[1], len(classes))
    model.load_state_dict(sd)
    model.eval()

    # --- окна из тестового блока ------------------------------------------
    files = sorted(f for f in (os.path.join(args.raw, n) for n in
                               (f"{k}.csv" for k in LABEL_MAP))
                   if os.path.exists(f))
    if not files:
        raise SystemExit(f"в {args.raw} нет записей {list(LABEL_MAP)}")
    recs = [(path, *load_record(path)) for path in files]
    fs_median = float(np.median([fs for _, _, _, fs in recs]))
    win_len = max(4, int(round(1.0 * fs_median)))          # 100 отсчётов
    step = max(1, int(round(win_len * 0.5)))
    pools = {}
    for path, _t, x, fs in recs:
        W = test_windows(x, fs, win_len, step)
        if W.shape[1:] != (shape[0], shape[1]):
            raise SystemExit(f"{path}: окно {W.shape[1:]} != модели {tuple(shape)}")
        lab = label_for(path)
        pools[lab] = (W, fs)
        print(f"  {os.path.basename(path):<26s} {lab:<9s} test-окон {len(W)} (fs={fs:.2f})")

    # эталонные вероятности всех тестовых окон -> выбор 5 показательных
    chosen = []
    for lab in classes:
        W, _ = pools[lab]
        x = (W - mean) / std
        with torch.no_grad():
            p = torch.softmax(model(torch.from_numpy(x.astype(np.float32))), 1).numpy()
        own = p[:, classes.index(lab)]
        i = int(np.argmax(own))
        chosen.append((lab, W[i], p[i]))
        print(f"  выбрано окно {lab:<9s} p(true)={own[i]:.4f} pred={classes[int(p[i].argmax())]}")
    # пятое окно: второй по уверенности 'walk' (самый «шумный» класс)
    W, _ = pools["walk"]
    x = (W - mean) / std
    with torch.no_grad():
        p = torch.softmax(model(torch.from_numpy(x.astype(np.float32))), 1).numpy()
    i = int(np.argsort(p[:, classes.index("walk")])[-2])
    chosen.append(("walk", W[i], p[i]))
    print(f"  выбрано окно walk(#2)  p(true)={p[i, classes.index('walk')]:.4f}")

    wins = [c[1] for c in chosen]
    probs = [c[2] for c in chosen]
    trues = [c[0] for c in chosen]

    # --- запись -----------------------------------------------------------
    wheader = os.path.join(args.out, "weights_int8.h" if args.int8 else "weights.h")
    wsize = write_weights(wheader, sd, mean, std, classes, shape, int8=args.int8)
    tsize = write_test_vectors(os.path.join(args.out, "test_vectors.h"),
                               wins, probs, trues)
    print(f"\n{wheader}: {wsize/1024:.1f} КБ")
    print(f"test_vectors.h: {tsize/1024:.1f} КБ")

    # --- самопроверка: перечитать хедер и прогнать numpy forward -----------
    with open(wheader) as f:
        txt = f.read()
    got = parse_arrays(txt)
    pairs = [("W1", "features.0.weight"), ("b1", "features.0.bias"),
             ("W2", "features.3.weight"), ("b2", "features.3.bias"),
             ("W3", "features.6.weight"), ("b3", "features.6.bias"),
             ("W4", "head.2.weight"), ("b4", "head.2.bias")]
    src = np.concatenate([sd[k].numpy().astype(np.float32).reshape(-1) for _, k in pairs])
    if args.int8:
        scales = [float(v) for v in re.findall(r"_SCALE\s+([-0-9.e+]+)f", txt)]
        print("int8: scales=" + ", ".join("%.4g" % v for v in scales))
        print("  точность int8 меряется по вероятностям в test_host.c")
    else:
        parsed = np.concatenate([got[n] for n, _ in pairs])
        err = float(np.abs(parsed - src).max())
        n_lit = int(sum(v.size for v in got.values()))
        print(f"хедер перечитан: float-литералов {n_lit}, max abs err веса/смещения = {err:.3e}")
        if err > 1e-7:
            raise SystemExit("веса в хедере расходятся с state_dict")

    # --- независимый numpy forward vs PyTorch ------------------------------
    worst = 0.0
    for lab, w, p_ref in zip(trues, wins, probs):
        p_np = numpy_forward(sd, w, mean, std)
        d = float(np.abs(p_np - np.asarray(p_ref, dtype=np.float32)).max())
        worst = max(worst, d)
        print(f"  numpy vs torch  {lab:<9s} max|dp|={d:.2e} "
              f"argmax {classes[int(np.argmax(p_np))]} / {classes[int(np.argmax(p_ref))]}")
    if worst > 1e-5:
        raise SystemExit(f"numpy forward расходится с PyTorch: {worst:.2e}")

    meta = {
        "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "model": os.path.relpath(args.model, ROOT),
        "weights_header": os.path.basename(wheader),
        "weights_header_kb": round(wsize / 1024, 1),
        "test_vectors_kb": round(tsize / 1024, 1),
        "int8": bool(args.int8),
        "classes": classes,
        "shape": shape,
        "mean": mean,
        "std": std,
        "n_parameters": int(sum(v.numel() for v in sd.values())),
        "test_windows": trues,
        "numpy_vs_torch_max_abs": worst,
    }
    with open(os.path.join(args.out, "export_meta.json"), "w") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    print("\nok: хедеры согласованы, numpy == PyTorch")


if __name__ == "__main__":
    main()
