#!/usr/bin/env python3
"""Почему 1D-CNN обнуляется на новых записях и что это лечит (неделя 2).

Наблюдение: на синтетическом датасете Random Forest даёт ~0,79 при делении по
записям, а 1D-CNN — около 0,15, причём loss на обучении падает почти до нуля.
Значит модель не «недоучилась», а выучила то, что не переносится: постоянное
смещение уровня у каждой записи (другая расстановка антенн, другое усиление).
Оно одинаково для всех окон записи и не имеет отношения к классу — ровно тот
механизм, который показывает leakage_experiment.py.

Проверка гипотезы: вычесть из каждого окна его собственное среднее по времени
для каждой поднесущей. Постоянный уровень записи при этом снимается, форма
сигнала (то, что относится к классу) остаётся.

Запуск:
    python src/centering_experiment.py --npz data/processed/v1.npz --folds 3
"""
import argparse
import json
import os

import numpy as np
import torch
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score
from sklearn.model_selection import GroupKFold

from features import extract_one
from train_cnn import CsiNet, to_tensor


def cv_cnn(X, y, groups, folds, epochs=40, batch=32, lr=1e-3, seed=0):
    accs = []
    for tr, te in GroupKFold(n_splits=folds).split(X, y, groups):
        torch.manual_seed(seed)
        mean, std = X[tr].mean(), X[tr].std() + 1e-6
        net = CsiNet(X.shape[1], X.shape[2], len(np.unique(y)))
        opt = torch.optim.Adam(net.parameters(), lr=lr)
        loss_fn = torch.nn.CrossEntropyLoss()
        Xtr = to_tensor((X[tr] - mean) / std)
        ytr = torch.from_numpy(y[tr]).long()
        for _ in range(epochs):
            net.train()
            perm = torch.randperm(len(Xtr))
            for b in range(0, len(Xtr), batch):
                idx = perm[b:b + batch]
                opt.zero_grad()
                loss_fn(net(Xtr[idx]), ytr[idx]).backward()
                opt.step()
        net.eval()
        with torch.no_grad():
            pred = net(to_tensor((X[te] - mean) / std)).argmax(1).numpy()
        accs.append(float((pred == y[te]).mean()))
    return float(np.mean(accs)), [round(a, 3) for a in accs]


def cv_rf(F, y, groups, folds, seed=0):
    accs = []
    for tr, te in GroupKFold(n_splits=folds).split(F, y, groups):
        model = RandomForestClassifier(n_estimators=300, random_state=seed, n_jobs=-1)
        model.fit(F[tr], y[tr])
        accs.append(float(accuracy_score(y[te], model.predict(F[te]))))
    return float(np.mean(accs)), [round(a, 3) for a in accs]


def main():
    ap = argparse.ArgumentParser(description="смещение записи: сырые окна vs центрированные")
    ap.add_argument("--npz", default="data/processed/v1.npz")
    ap.add_argument("--folds", type=int, default=3)
    ap.add_argument("--epochs", type=int, default=40)
    ap.add_argument("--out", default="results/centering_experiment.json")
    args = ap.parse_args()

    d = np.load(args.npz, allow_pickle=True)
    X, y, g = d["X"], d["y"], d["rec_id"]

    # центрирование: из каждого окна вычитаем его среднее по времени на каждой поднесущей
    Xc = X - X.mean(axis=2, keepdims=True)
    Fc = np.stack([extract_one(w).reshape(-1) for w in Xc]).astype(np.float32)
    Fr = np.stack([extract_one(w).reshape(-1) for w in X]).astype(np.float32)

    res = {"npz": os.path.basename(args.npz), "folds": args.folds,
           "epochs": args.epochs, "n_windows": int(len(y))}
    print("считаю CNN на сырых окнах…")
    res["cnn_raw"] = dict(zip(("accuracy", "folds_list"),
                              cv_cnn(X, y, g, args.folds, args.epochs)))
    print("считаю CNN на центрированных окнах…")
    res["cnn_centered"] = dict(zip(("accuracy", "folds_list"),
                                   cv_cnn(Xc, y, g, args.folds, args.epochs)))
    print("считаю Random Forest…")
    res["rf_raw"] = dict(zip(("accuracy", "folds_list"), cv_rf(Fr, y, g, args.folds)))
    res["rf_centered"] = dict(zip(("accuracy", "folds_list"), cv_rf(Fc, y, g, args.folds)))

    for key in ("cnn_raw", "cnn_centered", "rf_raw", "rf_centered"):
        print(f"{key:14s} accuracy={res[key]['accuracy']:.3f}  "
              f"по фолдам {res[key]['folds_list']}")

    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    print(f"сохранено: {args.out}")


if __name__ == "__main__":
    main()
