#!/usr/bin/env python3
"""Признаки окна: 8 статистик на каждую поднесущую.

Пример:
    python src/features.py --npz data/processed/v1.npz --out data/processed/v1_feat.npz

Вход X имеет форму (окон, поднесущих, отсчётов). Выход — (окон, поднесущих × 8).
Порядок столбцов фиксирован константой FEATURE_NAMES: он же используется при
инференсе в realtime.py, поэтому менять список нельзя без переобучения модели.
"""
import argparse

import numpy as np
from scipy.stats import kurtosis, skew

FEATURE_NAMES = ["mean", "std", "max", "min", "median", "ptp", "skew", "kurt"]


def extract_one(window):
    """window: (поднесущих, отсчётов) → (поднесущих × 8,)"""
    return np.column_stack([
        window.mean(axis=1),
        window.std(axis=1),
        window.max(axis=1),
        window.min(axis=1),
        np.median(window, axis=1),
        np.ptp(window, axis=1),
        skew(window, axis=1),
        kurtosis(window, axis=1),
    ]).astype(np.float32)


def build(X):
    """X: (окон, поднесущих, отсчётов) → (окон, поднесущих × 8)"""
    return np.stack([extract_one(w) for w in X]).reshape(len(X), -1)


def column_names(n_sub):
    return [f"{name}_sc{i}" for i in range(n_sub) for name in FEATURE_NAMES]


def main():
    ap = argparse.ArgumentParser(description="окна → признаки")
    ap.add_argument("--npz", default="data/processed/v1.npz")
    ap.add_argument("--out", default="data/processed/v1_feat.npz")
    args = ap.parse_args()

    d = np.load(args.npz, allow_pickle=True)
    X = d["X"]
    F = build(X)
    np.savez_compressed(args.out, X=F, y=d["y"], rec_id=d["rec_id"],
                        class_names=d["class_names"],
                        feature_names=np.array(column_names(X.shape[1])),
                        params=d["params"])
    print(f"признаков: {F.shape[1]} ({X.shape[1]} поднесущих × 8), "
          f"окон: {F.shape[0]}")
    print(f"сохранено: {args.out}")


if __name__ == "__main__":
    main()
