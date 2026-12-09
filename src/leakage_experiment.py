#!/usr/bin/env python3
"""Эксперимент «сколько стоит утечка»: случайное деление окон против GroupKFold.

Модель ситуации, которая возникает на реальном CSI:

  * каждый класс имеет своё среднее положение в пространстве признаков (mu_c);
  * каждая ЗАПИСЬ имеет постоянное смещение b_r (усиление, положение человека,
    расстояние до антенн, температура в комнате) — оно одинаково для всех окон
    этой записи и не имеет отношения к классу;
  * внутри записи окно = mu_c + b_r + шум, причём соседние окна перекрываются
    на 50 %, то есть почти совпадают.

Разброс смещений между записями задаётся sigma_b. При sigma_b = 0 все записи
одинаковы; при sigma_b = 3 смещение записи в разы больше расстояния между
классами — и тогда «запоминание записи» полностью подменяет распознавание класса.

Сравниваются два протокола:
  random  — train_test_split по окнам (как делают по умолчанию);
  group   — GroupKFold(5) по номеру записи (все окна записи в одном фолде).

Запуск:
    python src/leakage_experiment.py --out results
"""
import argparse
import json
import os

import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score
from sklearn.model_selection import GroupKFold, train_test_split

N_CLASSES = 5
N_SUBS = 8          # «поднесущих» в синтетическом признаковом пространстве
CLASS_RADIUS = 1.0  # насколько далеко классы друг от друга
NOISE_W = 0.12      # шум внутри окна — небольшой, иначе классы не разделяются


def make_dataset(sigma_b, n_records_per_class=6, n_windows_per_record=20, seed=0):
    """→ X (окон, признаков), y, groups (номер записи)."""
    rng = np.random.default_rng(seed)
    centers = rng.normal(size=(N_CLASSES, N_SUBS))
    centers *= CLASS_RADIUS / np.linalg.norm(centers, axis=1, keepdims=True)

    X, y, groups = [], [], []
    rec = 0
    for c in range(N_CLASSES):
        for _ in range(n_records_per_class):
            # смещение записи: общее для всех её окон, к классу не относится.
            # нормируем на sqrt(D), чтобы sigma_b читался как МОДУЛЬ смещения,
            # а не как разброс по каждой поднесущей отдельно
            b = rng.normal(size=N_SUBS) * (0.55 * sigma_b) / np.sqrt(N_SUBS)
            # «окна» одной записи почти совпадают: общий шум записи + малый шум окна
            shared = rng.normal(scale=NOISE_W, size=N_SUBS)
            for _ in range(n_windows_per_record):
                x = centers[c] + b + shared + rng.normal(scale=NOISE_W / 3, size=N_SUBS)
                X.append(x)
                y.append(c)
                groups.append(rec)
            rec += 1
    return np.asarray(X), np.asarray(y), np.asarray(groups)


def accuracy_random_split(X, y, seed=0):
    Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=0.3, random_state=seed,
                                          stratify=y)
    model = RandomForestClassifier(n_estimators=300, random_state=seed, n_jobs=-1)
    model.fit(Xtr, ytr)
    return float(accuracy_score(yte, model.predict(Xte)))


def accuracy_group_kfold(X, y, groups, folds=5, seed=0):
    accs = []
    for tr, te in GroupKFold(n_splits=folds).split(X, y, groups):
        model = RandomForestClassifier(n_estimators=300, random_state=seed, n_jobs=-1)
        model.fit(X[tr], y[tr])
        accs.append(accuracy_score(y[te], model.predict(X[te])))
    return float(np.mean(accs)), [float(a) for a in accs]


def main():
    ap = argparse.ArgumentParser(description="утечка при делении по окнам")
    ap.add_argument("--out", default="results")
    ap.add_argument("--sigmas", default="0,0.5,1,2,3")
    args = ap.parse_args()

    sigmas = [float(s) for s in args.sigmas.split(",")]
    rows = []
    print(f"{'sigma_b':>8} {'случайное':>11} {'GroupKFold':>11} {'разрыв':>8}")
    for sigma_b in sigmas:
        X, y, g = make_dataset(sigma_b)
        acc_r = accuracy_random_split(X, y)
        acc_g, folds = accuracy_group_kfold(X, y, g)
        rows.append({"sigma_b": sigma_b, "random_split": round(acc_r, 4),
                     "group_kfold": round(acc_g, 4),
                     "gap": round(acc_r - acc_g, 4), "folds": [round(f, 4) for f in folds]})
        print(f"{sigma_b:8.1f} {acc_r:11.4f} {acc_g:11.4f} {acc_r - acc_g:8.3f}")

    os.makedirs(args.out, exist_ok=True)
    path = os.path.join(args.out, "leakage_results.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"params": {"n_classes": N_CLASSES, "n_subs": N_SUBS,
                              "class_radius": CLASS_RADIUS, "noise_w": NOISE_W,
                              "records_per_class": 6, "windows_per_record": 20,
                              "est": "RandomForest(300)"},
                   "rows": rows}, f, ensure_ascii=False, indent=2)
    print(f"\nсохранено: {path}")
    print("Читать надо не цифры, а механизм: при sigma_b=0 разницы нет, потому что "
          "все записи одинаковы. С ростом разброса случайное деление продолжает "
          "показывать высокую точность, а честное падает.")


if __name__ == "__main__":
    main()
