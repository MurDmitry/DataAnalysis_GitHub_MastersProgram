
from __future__ import annotations

import argparse
import csv
from collections import Counter
from pathlib import Path

import numpy as np
from sklearn.dummy import DummyClassifier, DummyRegressor
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.metrics import (accuracy_score, classification_report, f1_score,
                             mean_absolute_error, median_absolute_error)
from sklearn.pipeline import Pipeline


def load(path: Path, id_field: str) -> list[dict]:
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    if len({row[id_field] for row in rows}) != len(rows):
        raise ValueError(f"Duplicate {id_field} in {path}")
    rows.sort(key=lambda row: (row["created_at"], row[id_field]))
    if len(rows) < 40:
        raise ValueError("At least 40 rows are required for a pilot evaluation")
    return rows


def split(rows: list[dict], test_from: str | None = None) -> tuple[list[dict], list[dict]]:
    if test_from:
        train = [row for row in rows if row["created_at"] < test_from]
        test = [row for row in rows if row["created_at"] >= test_from]
        if not train or not test:
            raise ValueError("--test-from must leave rows in both periods")
    else:
        cut = int(len(rows) * 0.75)
        train, test = rows[:cut], rows[cut:]
    print(f"Rows: {len(rows)}; train={len(train)}, test={len(test)}")
    print(f"Chronological split: train through {train[-1]['created_at']}; "
          f"test from {test[0]['created_at']}")
    return train, test


def text(rows: list[dict]) -> list[str]:
    return [f"{row['title']}\n{row['body']}" for row in rows]


def evaluate_pr(path: Path, test_from: str | None = None) -> None:
    rows = load(path, "pr_id")
    if len({row["horizon_days"] for row in rows}) != 1:
        raise ValueError("Mixed prediction horizons")
    train, test = split(rows, test_from)
    train_y = [int(row["merged_within_horizon"]) for row in train]
    test_y = [int(row["merged_within_horizon"]) for row in test]
    if set(train_y) != {0, 1} or set(test_y) != {0, 1}:
        raise ValueError("Both merge outcomes must appear in both periods")
    print(f"Horizon: {rows[0]['horizon_days']} days; labels={dict(Counter(int(row['merged_within_horizon']) for row in rows))}")
    baseline = DummyClassifier(strategy="most_frequent").fit(text(train), train_y)
    model = Pipeline([
        ("tfidf", TfidfVectorizer(ngram_range=(1, 2), min_df=2, max_features=20_000)),
        ("classifier", LogisticRegression(max_iter=1000)),
    ]).fit(text(train), train_y)
    for name, estimator in (("Majority baseline", baseline), ("TF-IDF + logistic regression", model)):
        predicted = estimator.predict(text(test))
        print(f"\n{name}: accuracy={accuracy_score(test_y, predicted):.3f}, "
              f"macro-F1={f1_score(test_y, predicted, average='macro'):.3f}")
        print(classification_report(test_y, predicted, labels=[0, 1],
                                    target_names=["not merged in horizon", "merged in horizon"],
                                    zero_division=0))


def evaluate_issue(path: Path, test_from: str | None = None) -> None:
    rows = load(path, "issue_id")
    train, test = split(rows, test_from)
    train_y = np.array([float(row["duration_days"]) for row in train])
    test_y = np.array([float(row["duration_days"]) for row in test])
    if np.any(train_y < 0) or np.any(test_y < 0):
        raise ValueError("Negative closure duration")
    print(f"Training median duration: {np.median(train_y):.2f} days; "
          f"test median: {np.median(test_y):.2f} days")
    baseline = DummyRegressor(strategy="median").fit(text(train), train_y)
    model = Pipeline([
        ("tfidf", TfidfVectorizer(ngram_range=(1, 2), min_df=2, max_features=20_000)),
        ("regressor", Ridge(alpha=10.0)),
    ]).fit(text(train), np.log1p(train_y))
    for name, predicted in (
        ("Median baseline", baseline.predict(text(test))),
        ("TF-IDF + log-duration Ridge", np.maximum(0, np.expm1(model.predict(text(test))))),
    ):
        print(f"{name}: MAE={mean_absolute_error(test_y, predicted):.2f} days, "
              f"median AE={median_absolute_error(test_y, predicted):.2f} days")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=("pr", "issue"))
    parser.add_argument("file", type=Path)
    parser.add_argument("--test-from", help="UTC creation-time cutoff, for example 2026-11-11T10:24:49Z")
    args = parser.parse_args()
    if args.task == "pr":
        evaluate_pr(args.file, args.test_from)
    else:
        evaluate_issue(args.file, args.test_from)


if __name__ == "__main__":
    main()
