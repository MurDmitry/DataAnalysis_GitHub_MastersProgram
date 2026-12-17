from __future__ import annotations

import argparse
import csv
from collections import Counter
from pathlib import Path

from sklearn.dummy import DummyClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix, f1_score
from sklearn.pipeline import Pipeline


CLASSES = ("bug", "feature")


def load_rows(path: Path) -> tuple[list[str], list[str], list[str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    ids = [row["issue_id"] for row in rows]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate issue IDs in dataset")
    if any(row["label"] not in CLASSES for row in rows):
        raise ValueError("Unexpected label in dataset")
    class_counts = Counter(row["label"] for row in rows)
    if any(class_counts[label] < 2 for label in CLASSES):
        raise ValueError("Both classes need at least two issues")
    rows.sort(key=lambda row: (row["created_at"], row["issue_id"]))
    return ([f"{row['title']}\n{row['body']}" for row in rows],
            [row["label"] for row in rows], [row["created_at"] for row in rows])


def evaluate(path: Path, test_from: str | None = None) -> None:
    texts, labels, dates = load_rows(path)
    boundary = (next((i for i, date in enumerate(dates) if date >= test_from), len(dates))
                if test_from else int(len(labels) * 0.75))
    if boundary == 0 or boundary == len(labels):
        raise ValueError("--test-from must leave rows in both periods")
    train_x, test_x = texts[:boundary], texts[boundary:]
    train_y, test_y = labels[:boundary], labels[boundary:]
    if any(label not in train_y or label not in test_y for label in CLASSES):
        raise ValueError("Both classes must appear in both time periods")
    baseline = DummyClassifier(strategy="most_frequent")
    baseline.fit(train_x, train_y)
    model = Pipeline([
        ("tfidf", TfidfVectorizer(ngram_range=(1, 2), min_df=2, max_features=20_000)),
        ("classifier", LogisticRegression(max_iter=1000)),
    ])
    model.fit(train_x, train_y)
    print(f"Dataset: {path}; total={len(labels)}, train={len(train_y)}, test={len(test_y)}")
    print(f"Chronological split: train through {dates[boundary - 1]}, test from {dates[boundary]}")
    print("Class counts:", dict(Counter(labels)))
    for name, estimator in (("Majority baseline", baseline), ("TF-IDF + logistic regression", model)):
        predictions = estimator.predict(test_x)
        print(f"\n{name}: accuracy={accuracy_score(test_y, predictions):.3f}, "
              f"macro-F1={f1_score(test_y, predictions, average='macro'):.3f}")
        print("Confusion matrix [bug, feature] rows=true, columns=predicted:")
        print(confusion_matrix(test_y, predictions, labels=CLASSES))
        print(classification_report(test_y, predictions, labels=CLASSES, zero_division=0))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--test-from", help="UTC creation-time cutoff, for example 2026-12-04T00:02:09Z")
    args = parser.parse_args()
    evaluate(args.file, args.test_from)


if __name__ == "__main__":
    main()
