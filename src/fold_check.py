#!/usr/bin/env python3
"""Проверка состава фолдов: GroupKFold против StratifiedGroupKFold.

Зачем: если записи шли блоками по классам (сначала все empty, потом все walk…),
то при сортировке по имени файла номера записей идут кучно по классу. GroupKFold
режет записи по порядку, и в проверочный фолд попадают 2–3 класса вместо пяти.
Модель, обученная без этих классов, физически не может угадать их в проверке —
точность падает не из-за признаков, а из-за раскладки фолдов.

StratifiedGroupKFold держит записи вместе, но балансирует классы по фолдам.

Запуск:
    python src/fold_check.py --npz data/processed/v1_block_feat.npz
"""
import argparse
import json
import os

import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score
from sklearn.model_selection import GroupKFold, StratifiedGroupKFold


def run(npz, splitter, folds):
    d = np.load(npz, allow_pickle=True)
    X, y, g = d["X"], d["y"], d["rec_id"]
    accs, composition = [], []
    for tr, te in splitter.split(X, y, g):
        model = RandomForestClassifier(n_estimators=300, random_state=0, n_jobs=-1)
        model.fit(X[tr], y[tr])
        accs.append(float(accuracy_score(y[te], model.predict(X[te]))))
        composition.append(sorted({int(v) for v in y[te]}))
    return {"accuracy_mean": round(float(np.mean(accs)), 4),
            "folds": [round(a, 4) for a in accs],
            "classes_in_test_fold": composition}


def main():
    ap = argparse.ArgumentParser(description="состав фолдов: group vs stratified group")
    ap.add_argument("--npz", default="data/processed/v1_block_feat.npz")
    ap.add_argument("--folds", type=int, default=3)
    ap.add_argument("--out", default="results/fold_check.json")
    args = ap.parse_args()

    res = {"npz": os.path.basename(args.npz), "folds": args.folds}
    res["group_kfold"] = run(args.npz, GroupKFold(n_splits=args.folds), args.folds)
    res["stratified_group_kfold"] = run(
        args.npz, StratifiedGroupKFold(n_splits=args.folds, shuffle=True, random_state=0),
        args.folds)

    for key in ("group_kfold", "stratified_group_kfold"):
        r = res[key]
        print(f"{key:26s} accuracy={r['accuracy_mean']:.3f}  "
              f"классов в проверке по фолдам: {[len(c) for c in r['classes_in_test_fold']]}")

    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    print(f"сохранено: {args.out}")


if __name__ == "__main__":
    main()
