#!/usr/bin/env python3
"""1D-CNN по окнам CSI с тем же делением по записям, что и Random Forest.

Пример:
    python src/train_cnn.py --npz data/processed/v1.npz --folds 5 --epochs 30

Что важно в коде ниже:
  * нормализация считается ТОЛЬКО по обучающей части каждого фолда;
  * вход сети — (batch, 1, поднесущих, отсчётов): канал один, «картинка»
    это поднесущая × время;
  * сначала проверяется переобучение на 16–32 окнах: если сеть не может
    запомнить маленькую выборку, ошибка в коде, а не в данных.
"""
import argparse
import json
import os

import numpy as np
import torch
import torch.nn as nn
from sklearn.metrics import accuracy_score, f1_score
from sklearn.model_selection import GroupKFold
from torch.utils.data import DataLoader, TensorDataset


class CsiNet(nn.Module):
    """Свёртки идут по времени, поднесущие — каналы входа."""

    def __init__(self, n_sub, n_time, n_classes):
        super().__init__()
        self.features = nn.Sequential(
            nn.Conv1d(n_sub, 32, kernel_size=5, padding=2), nn.ReLU(),
            nn.MaxPool1d(2),
            nn.Conv1d(32, 64, kernel_size=3, padding=1), nn.ReLU(),
            nn.MaxPool1d(2),
            nn.Conv1d(64, 64, kernel_size=3, padding=1), nn.ReLU(),
            nn.AdaptiveAvgPool1d(8),
        )
        self.head = nn.Sequential(
            nn.Flatten(), nn.Dropout(0.3), nn.Linear(64 * 8, n_classes)
        )

    def forward(self, x):
        return self.head(self.features(x))


def to_tensor(X):
    """(окон, поднесущих, время) → батч для Conv1d: (окон, поднесущих, время)"""
    return torch.from_numpy(np.ascontiguousarray(X)).float()


def train_fold(Xtr, ytr, Xte, yte, n_classes, args, epochs=None):
    mean = Xtr.mean()
    std = Xtr.std() + 1e-6
    Xtr = (Xtr - mean) / std
    Xte = (Xte - mean) / std

    model = CsiNet(Xtr.shape[1], Xtr.shape[2], n_classes)
    opt = torch.optim.Adam(model.parameters(), lr=args.lr)
    loss_fn = nn.CrossEntropyLoss()
    loader = DataLoader(
        TensorDataset(to_tensor(Xtr), torch.from_numpy(ytr).long()),
        batch_size=args.batch, shuffle=True)

    curve = []
    for epoch in range(1, (epochs or args.epochs) + 1):
        model.train()
        total = 0.0
        for xb, yb in loader:
            opt.zero_grad()
            loss = loss_fn(model(xb), yb)
            loss.backward()
            opt.step()
            total += loss.item() * len(yb)
        model.eval()
        with torch.no_grad():
            pred = model(to_tensor(Xte)).argmax(1).numpy()
        curve.append({"epoch": epoch, "loss": total / len(Xtr),
                      "val_accuracy": float(accuracy_score(yte, pred))})
    return model, curve, float(std), float(mean)


def main():
    ap = argparse.ArgumentParser(description="1D-CNN по окнам CSI")
    ap.add_argument("--npz", default="data/processed/v1.npz")
    ap.add_argument("--folds", type=int, default=5)
    ap.add_argument("--epochs", type=int, default=30)
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--out", default="results")
    ap.add_argument("--sanity", action="store_true",
                    help="проверка переобучения на 24 окнах и выход")
    args = ap.parse_args()

    d = np.load(args.npz, allow_pickle=True)
    X, y, groups = d["X"], d["y"], d["rec_id"]
    names = [str(c) for c in d["class_names"]]
    print(f"окон: {len(y)}, форма окна: {X.shape[1:]} "
          f"(поднесущих × отсчётов), классов: {len(names)}")

    if args.sanity:
        rng = np.random.default_rng(0)
        idx = np.concatenate([rng.choice(np.flatnonzero(y == c),
                                         min(4, int((y == c).sum())), replace=False)
                              for c in np.unique(y)])   # по 4 окна на класс
        saved_lr = args.lr
        args.lr = max(args.lr, 3e-3)          # на 24 окнах нужен быстрый шаг
        _, curve, _, _ = train_fold(X[idx], y[idx], X[idx], y[idx], len(names),
                                    args, epochs=150)
        args.lr = saved_lr
        print(f"loss на 24 окнах: {curve[0]['loss']:.3f} → "
              f"{curve[-1]['loss']:.3f}, accuracy {curve[-1]['val_accuracy']:.3f}")
        drop = curve[0]["loss"] / max(curve[-1]["loss"], 1e-6)
        print(f"падение loss: x{drop:.0f}; если меньше x5 или accuracy ниже 0,85 — "
              f"ошибка в модели или в форме входа, а не в данных")
        return

    gkf = GroupKFold(n_splits=args.folds)
    per_fold, y_true, y_pred, curves = [], [], [], []
    model = None
    for i, (tr, te) in enumerate(gkf.split(X, y, groups), 1):
        model, curve, std, mean = train_fold(X[tr], y[tr], X[te], y[te],
                                             len(names), args)
        pred = model(to_tensor((X[te] - mean) / std)).argmax(1).numpy()
        per_fold.append({"fold": i,
                         "accuracy": float(accuracy_score(y[te], pred)),
                         "macro_f1": float(f1_score(y[te], pred,
                                                    average="macro"))})
        y_true.extend(y[te]); y_pred.extend(pred); curves.append(curve)
        print(f"  фолд {i}: accuracy={per_fold[-1]['accuracy']:.3f}, "
              f"macro-F1={per_fold[-1]['macro_f1']:.3f}")

    acc = float(accuracy_score(y_true, y_pred))
    f1 = float(f1_score(y_true, y_pred, average="macro"))
    print(f"\naccuracy (по всем фолдам): {acc:.3f}\nmacro-F1: {f1:.3f}")

    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "cnn_results.json"), "w",
              encoding="utf-8") as f:
        json.dump({"model": "1D-CNN", "folds": args.folds,
                   "epochs": args.epochs, "accuracy": acc, "macro_f1": f1,
                   "classes": names, "per_fold": per_fold, "curves": curves},
                  f, ensure_ascii=False, indent=2)
    torch.save({"state_dict": model.state_dict(), "classes": names,
                "mean": mean, "std": std,
                "shape": list(X.shape[1:])},
               os.path.join(args.out, "cnn_model.pt"))
    print(f"сохранено: {args.out}/cnn_results.json, {args.out}/cnn_model.pt")


if __name__ == "__main__":
    main()
