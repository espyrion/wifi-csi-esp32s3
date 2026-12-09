#!/usr/bin/env python3
"""Замер сравнения RF и 1D-CNN: те же данные, то же деление, те же окна.

Считает на одном и том же фолде (GroupKFold-3, фолд 1):
  * accuracy и macro-F1 на проверке;
  * время обучения модели, с;
  * время предсказания одного окна, мс (100 прогонов по одному окну).

Результат — results/model_benchmark.json, из него собирается таблица в отчёте.

Запуск:
    python src/benchmark_models.py --npz data/processed/wild.npz \
        --feat data/processed/wild_feat.npz --folds 3 --epochs 30
"""
import argparse
import json
import os
import time

import numpy as np
import torch
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score
from sklearn.model_selection import GroupKFold

from train_cnn import CsiNet, to_tensor, train_fold


class Args:
    """Минимальный набор аргументов, который ждёт train_cnn.train_fold."""

    def __init__(self, epochs, batch, lr):
        self.epochs = epochs
        self.batch = batch
        self.lr = lr


def per_window_ms(predict_one, sample, n=100):
    predict_one(sample)                      # прогрев
    t0 = time.perf_counter()
    for _ in range(n):
        predict_one(sample)
    return (time.perf_counter() - t0) / n * 1000


def main():
    ap = argparse.ArgumentParser(description="RF vs 1D-CNN на одном фолде")
    ap.add_argument("--npz", default="data/processed/wild.npz")
    ap.add_argument("--feat", default="data/processed/wild_feat.npz")
    ap.add_argument("--folds", type=int, default=3)
    ap.add_argument("--epochs", type=int, default=30)
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--trees", type=int, default=300)
    ap.add_argument("--out", default="results/model_benchmark.json")
    args = ap.parse_args()

    d = np.load(args.npz, allow_pickle=True)
    Xw, y, groups = d["X"], d["y"], d["rec_id"]
    names = [str(c) for c in d["class_names"]]
    f = np.load(args.feat, allow_pickle=True)
    Xf = f["X"]

    split = next(iter(GroupKFold(n_splits=args.folds).split(Xw, y, groups)))
    tr, te = split
    print(f"окон: обучение {len(tr)}, проверка {len(te)}; "
          f"испытаний в проверке: {len(set(groups[te]))}")

    # ---------- Random Forest ----------
    t0 = time.perf_counter()
    rf = RandomForestClassifier(n_estimators=args.trees, random_state=42, n_jobs=-1)
    rf.fit(Xf[tr], y[tr])
    rf_fit = time.perf_counter() - t0
    rf_pred = rf.predict(Xf[te])
    rf_row = {
        "model": "Random Forest",
        "accuracy": float(accuracy_score(y[te], rf_pred)),
        "macro_f1": float(f1_score(y[te], rf_pred, average="macro")),
        "train_s": round(rf_fit, 2),
        "predict_ms": round(per_window_ms(rf.predict, Xf[te][:1]), 4),
        "params": f"{args.trees} деревьев, 512 признаков",
        "confusion": confusion_matrix(y[te], rf_pred).tolist(),
    }
    print(f"RF: accuracy={rf_row['accuracy']:.3f}, обучение {rf_row['train_s']} с, "
          f"{rf_row['predict_ms']} мс/окно")

    # ---------- 1D-CNN ----------
    cargs = Args(args.epochs, args.batch, args.lr)
    t0 = time.perf_counter()
    model, curve, std, mean = train_fold(Xw[tr], y[tr], Xw[te], y[te], len(names), cargs)
    cnn_fit = time.perf_counter() - t0
    model.eval()

    def cnn_predict_one(x):
        with torch.no_grad():
            return model(to_tensor((np.asarray(x)[None] - mean) / std)).argmax(1).numpy()

    preds = model(to_tensor((Xw[te] - mean) / std)).argmax(1).numpy()
    cnn_row = {
        "model": "1D-CNN",
        "accuracy": float(accuracy_score(y[te], preds)),
        "macro_f1": float(f1_score(y[te], preds, average="macro")),
        "train_s": round(cnn_fit, 2),
        "predict_ms": round(per_window_ms(cnn_predict_one, Xw[te][0]), 4),
        "params": f"{args.epochs} эпох, batch {args.batch}, {sum(p.numel() for p in model.parameters())} параметров",
        "confusion": confusion_matrix(y[te], preds).tolist(),
    }
    print(f"CNN: accuracy={cnn_row['accuracy']:.3f}, обучение {cnn_row['train_s']} с, "
          f"{cnn_row['predict_ms']} мс/окно")
    print(f"CNN, последняя эпоха: loss={curve[-1]['loss']:.3f}, "
          f"val_accuracy={curve[-1]['val_accuracy']:.3f}")

    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    json.dump({"split": f"GroupKFold({args.folds}), фолд 1; проверка "
                        f"{len(te)} окон / {len(set(groups[te]))} испытаний",
               "windows": {"train": int(len(tr)), "test": int(len(te))},
               "rows": [rf_row, cnn_row],
               "cnn_curve": curve},
              open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"сохранено: {args.out}")


if __name__ == "__main__":
    main()
