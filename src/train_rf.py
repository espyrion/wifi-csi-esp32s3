#!/usr/bin/env python3
"""Random Forest с честной оценкой: GroupKFold по записям.

Пример:
    python src/train_rf.py --npz data/processed/v1_feat.npz --folds 5 \
        --out results --save-model

Почему GroupKFold: окна одной записи перекрываются на 50% и почти совпадают.
Если делить окна случайно, проверочная часть содержит почти копии обучающих,
и точность получается завышенной. GroupKFold держит все окна записи вместе,
поэтому проверка меряет перенос на новую запись, а не память модели.
"""
import argparse
import json
import os

import numpy as np
from joblib import dump
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import (accuracy_score, classification_report,
                             confusion_matrix, f1_score)
from sklearn.model_selection import GroupKFold


def load(npz_path):
    d = np.load(npz_path, allow_pickle=True)
    return d["X"], d["y"], d["rec_id"], [str(c) for c in d["class_names"]]


def run_cv(X, y, groups, folds, trees, seed):
    gkf = GroupKFold(n_splits=folds)
    per_fold = []
    y_true_all, y_pred_all = [], []
    for i, (tr, te) in enumerate(gkf.split(X, y, groups), 1):
        model = RandomForestClassifier(n_estimators=trees, random_state=seed,
                                       n_jobs=-1)
        model.fit(X[tr], y[tr])
        pred = model.predict(X[te])
        per_fold.append({
            "fold": i,
            "test_records": int(len(set(groups[te]))),
            "accuracy": float(accuracy_score(y[te], pred)),
            "macro_f1": float(f1_score(y[te], pred, average="macro")),
        })
        y_true_all.extend(y[te])
        y_pred_all.extend(pred)
        print(f"  фолд {i}: записей в проверке {len(set(groups[te])):2d}, "
              f"accuracy={per_fold[-1]['accuracy']:.3f}, "
              f"macro-F1={per_fold[-1]['macro_f1']:.3f}")
    return per_fold, np.array(y_true_all), np.array(y_pred_all)


def main():
    ap = argparse.ArgumentParser(description="Random Forest + GroupKFold")
    ap.add_argument("--npz", default="data/processed/v1_feat.npz")
    ap.add_argument("--folds", type=int, default=5)
    ap.add_argument("--trees", type=int, default=300)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default="results")
    ap.add_argument("--save-model", action="store_true")
    ap.add_argument("--by-windows", action="store_true",
                    help="КОНТРОЛЬНЫЙ прогон: делить случайно по окнам (утечка). "
                         "Нужен только чтобы измерить, сколько она даёт на этих данных")
    args = ap.parse_args()

    X, y, groups, names = load(args.npz)
    print(f"окон: {len(y)}, признаков: {X.shape[1]}, записей: "
          f"{len(set(groups))}, классов: {len(names)}")

    if not args.by_windows and len(set(groups)) < args.folds:
        raise SystemExit("записей меньше, чем фолдов — уменьшите --folds")

    if args.by_windows:
        from sklearn.model_selection import train_test_split
        print("ВНИМАНИЕ: деление по окнам — это контрольный замер утечки, "
              "а не честная оценка")
        tr, te = train_test_split(range(len(y)), test_size=0.3,
                                  random_state=args.seed, stratify=y)
        model = RandomForestClassifier(n_estimators=args.trees,
                                       random_state=args.seed, n_jobs=-1)
        model.fit(X[tr], y[tr])
        pred = model.predict(X[te])
        per_fold = [{"fold": 1, "test_records": -1,
                     "accuracy": float(accuracy_score(y[te], pred)),
                     "macro_f1": float(f1_score(y[te], pred, average="macro"))}]
        y_true, y_pred = y[te], pred
    else:
        per_fold, y_true, y_pred = run_cv(X, y, groups, args.folds, args.trees,
                                          args.seed)

    acc = float(accuracy_score(y_true, y_pred))
    f1 = float(f1_score(y_true, y_pred, average="macro"))
    cm = confusion_matrix(y_true, y_pred, labels=list(range(len(names))))
    corr = confusion_matrix(y_true, y_pred, labels=list(range(len(names))),
                            normalize="true")

    print(f"\naccuracy (по всем фолдам): {acc:.3f}")
    print(f"macro-F1: {f1:.3f}")
    print("\nматрица ошибок (строки — истина, столбцы — предсказание):")
    header = "        " + " ".join(f"{n[:8]:>8s}" for n in names)
    print(header)
    for i, row in enumerate(cm):
        print(f"{names[i][:8]:>8s} " + " ".join(f"{v:8d}" for v in row))
    print()
    print(classification_report(y_true, y_pred, target_names=names, digits=3,
                                zero_division=0))

    os.makedirs(args.out, exist_ok=True)
    result = {
        "model": "RandomForest", "trees": args.trees, "folds": args.folds,
        "split": "random_by_windows (leaky control)" if args.by_windows
                 else "GroupKFold(%d) by rec_id" % args.folds,
        "accuracy": acc, "macro_f1": f1,
        "classes": names, "confusion": cm.tolist(),
        "confusion_normalized": corr.round(3).tolist(),
        "per_fold": per_fold,
        "npz": os.path.basename(args.npz),
        "n_windows": int(len(y)), "n_records": int(len(set(groups))),
    }
    path = os.path.join(args.out, "rf_results.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"метрики: {path}")

    if args.save_model:
        model = RandomForestClassifier(n_estimators=args.trees,
                                       random_state=args.seed, n_jobs=-1)
        model.fit(X, y)                      # финальная модель на всех данных
        model_path = os.path.join(args.out, "rf_model.joblib")
        dump({"model": model, "classes": names,
              "feature_names": [f"f{i}" for i in range(X.shape[1])]}, model_path)
        print(f"модель: {model_path}")


if __name__ == "__main__":
    main()
