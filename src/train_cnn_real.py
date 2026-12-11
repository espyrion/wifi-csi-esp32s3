#!/usr/bin/env python3
"""1D-CNN на реальных записях ESP32-S3 с честной валидацией по временным блокам.

Зачем отдельный скрипт: в `train_cnn.py` деление идёт GroupKFold по записям,
а здесь данные — несколько длинных записей (54–81 с, ~100 п/с, 128 поднесущих)
с перекрытием окон 50 %. Если резать такие окна случайно, соседние окна
(они делят половину отсчётов) попадут и в train, и в test — утечка. Поэтому
каждая запись режется по времени: первые 70 % — train, следующие 15 % — val,
последние 15 % — test; окна не пересекают границы блоков и не перемешиваются
между блоками.

Нормализация (mean/std) считается только по train. Модель, классы, окно и
нормализация сохраняются в results/cnn_model.pt в том виде, который читает
Predictor из src/realtime.py (state_dict, classes, mean, std, shape).

Пример:
    python src/train_cnn_real.py --raw /run/media/$USER/Ventoy \
        --out results --epochs 60 --win 1.0 --overlap 0.5
"""
import argparse
import datetime as dt
import glob
import json
import os

import numpy as np
import torch
import torch.nn as nn
from sklearn.metrics import (accuracy_score, classification_report,
                            confusion_matrix, f1_score)
from torch.utils.data import DataLoader, TensorDataset

from preprocess import estimate_fs, load_csv, make_windows, moving_average
from train_cnn import CsiNet

# Имя файла -> класс. Записи писались с платы по одной активности на файл,
# значение в колонке label при этом равно "none".
LABEL_MAP = {
    "покой": "rest",
    "ходьба": "walk",
    "сажусь и встаю": "sit_stand",
    "махание руками": "wave",
}


def label_for(path):
    stem = os.path.splitext(os.path.basename(path))[0]
    if stem in LABEL_MAP:
        return LABEL_MAP[stem]
    for key, name in LABEL_MAP.items():
        if key in stem:
            return name
    return stem.replace(" ", "_")


def block_split(x, win_len, step, fractions=(0.70, 0.15, 0.15)):
    """Режет запись по времени на train/val/test и режет каждый блок на окна.

    Возвращает список (окна блока, границы в отсчётах) для трёх блоков.
    """
    n = len(x)
    cuts = np.cumsum([0] + [int(round(n * f)) for f in fractions])
    cuts[-1] = n
    blocks = []
    for b in range(3):
        seg = x[cuts[b]:cuts[b + 1]]
        blocks.append((make_windows(seg, win_len, step), (int(cuts[b]), int(cuts[b + 1]))))
    return blocks


def main():
    ap = argparse.ArgumentParser(description="1D-CNN по реальным CSI-записям, block-split")
    ap.add_argument("--raw", default="/run/media/" + os.environ.get("USER", "user") + "/Ventoy")
    ap.add_argument("--out", default="results")
    ap.add_argument("--win", type=float, default=1.0, help="окно, с")
    ap.add_argument("--overlap", type=float, default=0.5, help="перекрытие окон")
    ap.add_argument("--smooth", type=float, default=0.3, help="сглаживание, с")
    ap.add_argument("--fractions", default="0.70,0.15,0.15")
    ap.add_argument("--epochs", type=int, default=60)
    ap.add_argument("--patience", type=int, default=15)
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    torch.manual_seed(args.seed)
    np.random.seed(args.seed)
    fractions = tuple(float(v) for v in args.fractions.split(","))

    files = sorted(f for f in glob.glob(os.path.join(args.raw, "*.csv"))
                   if any(k in os.path.basename(f) for k in LABEL_MAP))
    if not files:
        raise SystemExit(f"в {args.raw} нет известных записей {list(LABEL_MAP)}")

    classes = sorted({label_for(f) for f in files})
    cls_idx = {c: i for i, c in enumerate(classes)}

    splits = {k: {"X": [], "y": [], "rec": [], "block": []} for k in ("train", "val", "test")}
    meta_rows = []
    # Длина окна одна на весь датасет (медианная частота): окна из разных записей
    # должны иметь одинаковую форму, иначе numpy не соберёт батч.
    loaded = []
    for path in files:
        t, _rssi, x, _lab = load_csv(path)
        fs = estimate_fs(t)
        if fs <= 0:
            print(f"  пропуск {os.path.basename(path)}: частота не определяется")
            continue
        loaded.append((path, t, x, fs))
    fs_median = float(np.median([fs for _, _, _, fs in loaded]))
    win_len = max(4, int(round(args.win * fs_median)))
    step = max(1, int(round(win_len * (1.0 - args.overlap))))
    print(f"частота: медиана {fs_median:.1f} п/с -> окно {win_len} отсчётов "
          f"({args.win:g} с), шаг {step} (перекрытие {args.overlap:g})")

    for rec_id, (path, t, x, fs) in enumerate(loaded):
        smooth = max(1, int(round(args.smooth * fs)))
        x_s = moving_average(x, smooth)
        blocks = block_split(x_s, win_len, step, fractions)
        name = label_for(path)
        row = {"file": path, "label": name, "fs": round(fs, 2),
               "n_sub": int(x.shape[1]), "packets": int(len(x)),
               "duration_s": round(float(t[-1] - t[0]), 2), "windows": {}}
        for key, (w, bounds) in zip(("train", "val", "test"), blocks):
            splits[key]["X"].append(w)
            splits[key]["y"].extend([cls_idx[name]] * len(w))
            splits[key]["rec"].extend([rec_id] * len(w))
            splits[key]["block"].extend([key] * len(w))
            row["windows"][key] = int(len(w))
        meta_rows.append(row)
        print(f"  {os.path.basename(path)[:24]:24s} {name:9s} {len(x):5d} пакетов "
              f"fs={fs:.1f} {row['duration_s']:6.2f} с ns={x.shape[1]} "
              f"окон train/val/test = {row['windows']['train']}/"
              f"{row['windows']['val']}/{row['windows']['test']}")

    Xtr = np.concatenate(splits["train"]["X"]); ytr = np.array(splits["train"]["y"])
    Xva = np.concatenate(splits["val"]["X"]);   yva = np.array(splits["val"]["y"])
    Xte = np.concatenate(splits["test"]["X"]);  yte = np.array(splits["test"]["y"])
    n_sub, n_time = Xtr.shape[1], Xtr.shape[2]
    print(f"\nокна: train {len(ytr)}, val {len(yva)}, test {len(yte)}; "
          f"форма окна {n_sub}×{n_time} (поднесущих × отсчётов)")

    mean = float(Xtr.mean()); std = float(Xtr.std() + 1e-6)
    def norm(X): return (X - mean) / std
    train_dl = DataLoader(TensorDataset(torch.from_numpy(norm(Xtr)).float(),
                                        torch.from_numpy(ytr).long()),
                          batch_size=args.batch, shuffle=True)

    model = CsiNet(n_sub, n_time, len(classes))
    opt = torch.optim.Adam(model.parameters(), lr=args.lr)
    loss_fn = nn.CrossEntropyLoss()
    best = {"val_acc": -1.0, "epoch": 0, "state": None}
    curve, seen = [], 0
    for epoch in range(1, args.epochs + 1):
        model.train()
        total = 0.0
        for xb, yb in train_dl:
            opt.zero_grad()
            loss = loss_fn(model(xb), yb)
            loss.backward()
            opt.step()
            total += loss.item() * len(yb)
        model.eval()
        with torch.no_grad():
            pv = model(torch.from_numpy(norm(Xva)).float()).argmax(1).numpy()
        acc = float(accuracy_score(yva, pv))
        curve.append({"epoch": epoch, "loss": total / len(ytr), "val_accuracy": acc})
        if acc > best["val_acc"]:
            best = {"val_acc": acc, "epoch": epoch,
                    "state": {k: v.clone() for k, v in model.state_dict().items()}}
            seen = 0
        else:
            seen += 1
        if epoch % 5 == 0 or epoch == 1:
            print(f"  epoch {epoch:3d}: loss {total / len(ytr):.4f}, val accuracy {acc:.3f}")
        if seen >= args.patience:
            print(f"  ранняя остановка на эпохе {epoch} (лучшая val {best['val_acc']:.3f})")
            break

    assert best["state"] is not None, "валидация не дала ни одной эпохи"
    model.load_state_dict(best["state"])
    model.eval()
    with torch.no_grad():
        pv = model(torch.from_numpy(norm(Xva)).float()).argmax(1).numpy()
        pte = model(torch.from_numpy(norm(Xte)).float()).argmax(1).numpy()

    acc_te = float(accuracy_score(yte, pte))
    f1_te = float(f1_score(yte, pte, average="macro"))
    cm = confusion_matrix(yte, pte, labels=list(range(len(classes)))).tolist()
    report = classification_report(yte, pte, labels=list(range(len(classes))),
                                   target_names=classes, output_dict=True,
                                   zero_division=0)
    n_params = int(sum(p.numel() for p in model.parameters()))

    print(f"\nval:  accuracy {best['val_acc']:.3f} (эпоха {best['epoch']})")
    print(f"test: accuracy {acc_te:.3f}, macro-F1 {f1_te:.3f}")
    print("confusion matrix (строки — истина, столбцы — предсказание):")
    print("            " + " ".join(f"{c:>10s}" for c in classes))
    for c, row in zip(classes, cm):
        print(f"  {c:9s} " + " ".join(f"{v:10d}" for v in row))

    ckpt = {"state_dict": model.state_dict(), "classes": classes,
            "mean": mean, "std": std, "shape": [n_sub, n_time]}
    os.makedirs(args.out, exist_ok=True)
    torch.save(ckpt, os.path.join(args.out, "cnn_model.pt"))

    metrics = {
        "model": "1D-CNN (CsiNet)",
        "trained_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "dataset": {"sources": [r["file"] for r in meta_rows], "records": meta_rows},
        "preprocessing": {"win_s": args.win, "overlap": args.overlap,
                          "smooth_s": args.smooth, "window_samples": n_time,
                          "subcarriers": n_sub, "normalization": "z-score по train"},
        "split": {"scheme": "временные блоки внутри каждой записи (без перемешивания)",
                  "fractions": {"train": fractions[0], "val": fractions[1],
                                "test": fractions[2]},
                  "windows": {"train": int(len(ytr)), "val": int(len(yva)),
                              "test": int(len(yte))}},
        "classes": classes,
        "input_shape": [n_sub, n_time],
        "n_parameters": n_params,
        "best_epoch": best["epoch"],
        "epochs_run": len(curve),
        "val": {"accuracy": best["val_acc"],
                "macro_f1": float(f1_score(yva, pv, average="macro"))},
        "test": {"accuracy": acc_te, "macro_f1": f1_te,
                 "confusion_matrix": cm,
                 "labels_order": classes,
                 "per_class": {c: {"precision": report[c]["precision"],
                                   "recall": report[c]["recall"],
                                   "f1": report[c]["f1-score"],
                                   "support": int(report[c]["support"])}
                               for c in classes}},
        "curve": curve,
        "artifacts": {"model": os.path.join(args.out, "cnn_model.pt")},
    }
    with open(os.path.join(args.out, "cnn_real_metrics.json"), "w", encoding="utf-8") as f:
        json.dump(metrics, f, ensure_ascii=False, indent=2)
    print(f"\nсохранено: {args.out}/cnn_model.pt, {args.out}/cnn_real_metrics.json")


if __name__ == "__main__":
    main()
