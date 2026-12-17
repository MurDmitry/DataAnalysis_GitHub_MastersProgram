from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
from scipy.sparse import hstack
from sklearn.dummy import DummyClassifier
from sklearn.feature_extraction import DictVectorizer
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score, recall_score, roc_auc_score
from sklearn.preprocessing import MaxAbsScaler

DATA = Path(__file__).resolve().parent.parent / "data"
BODY_CHARS = 4000

TASKS = {
    "pr": {"file": "gha_pr_merge.csv", "target": "merged_within_14d", "positive": "1",
           "positive_name": "merged", "weekday": ("2025-06-02", "2025-06-06", "2025-06-07")},
    "closure": {"file": "gha_issue_closure.csv", "target": "closed_within_14d", "positive": "1",
                "positive_name": "closed", "weekday": ("2025-06-02", "2025-06-06", "2025-06-07")},
    "labels": {"file": "gha_issue_labels.csv", "target": "label", "positive": "bug",
               "positive_name": "bug", "weekday": ("2025-06-02", "2025-06-16", "2025-06-21")},
}
# Never read by text() or meta(); listed so a test can check they stay out of the features.
OUTCOME_COLUMNS = {"merged_at", "closed_at", "close_reason_14d", "label_names"}


def load(path: Path) -> list[dict]:
    csv.field_size_limit(2**31 - 1)
    with path.open(encoding="utf-8", newline="") as source:
        return list(csv.DictReader(source))


def text(row: dict) -> str:
    return f"{row['title']}\n{row['body'][:BODY_CHARS]}"


def meta(row: dict, task: str) -> dict:
    """Fields known when the PR/issue is opened; empty for the text-only label task."""
    if task == "labels":
        return {}
    features = {"assoc=" + (row["author_association"] or "UNKNOWN"): 1.0,
                "body_empty": float(not row["body"].strip()),
                "log_body_len": math.log1p(len(row["body"])),
                "log_title_len": math.log1p(len(row["title"]))}
    if task == "pr":
        features["draft"] = float(row["draft"] in ("1", "true", "True"))
        for field in ("commits", "additions", "deletions", "changed_files"):
            features["log_" + field] = math.log1p(float(row[field] or 0))
    if task == "closure":
        labels = [name for name in row["labels_at_open"].split("|") if name]
        features["n_labels_at_open"] = float(len(labels))
    return features


def held_out_repo(repo_id: str) -> bool:
    return int(hashlib.sha1(repo_id.encode()).hexdigest(), 16) % 5 == 0


def designs(rows: list[dict], task: str) -> dict[str, tuple[list[dict], list[dict]]]:
    start, test_from, test_to = TASKS[task]["weekday"]
    temporal = ([r for r in rows if r["split"] == "train"], [r for r in rows if r["split"] == "test"])
    weekday = ([r for r in rows if start <= r["opened_at"] < test_from],
               [r for r in rows if test_from <= r["opened_at"] < test_to])
    unseen = ([r for r in temporal[0] if not held_out_repo(r["repo_id"])],
              [r for r in temporal[1] if held_out_repo(r["repo_id"])])
    return {"temporal": temporal, "weekday": weekday, "unseen repos": unseen}


def fit_predict(train: list[dict], test: list[dict], task: str, use_meta: bool) -> np.ndarray:
    """Return test-set probabilities of the positive class."""
    positive = TASKS[task]["positive"]
    y = np.array([r[TASKS[task]["target"]] == positive for r in train], dtype=int)
    tfidf = TfidfVectorizer(ngram_range=(1, 2), min_df=3, max_features=50_000, sublinear_tf=True)
    train_x = tfidf.fit_transform([text(r) for r in train])
    test_x = tfidf.transform([text(r) for r in test])
    if use_meta:
        vectorizer, scaler = DictVectorizer(), MaxAbsScaler()
        train_x = hstack([train_x, scaler.fit_transform(vectorizer.fit_transform([meta(r, task) for r in train]))]).tocsr()
        test_x = hstack([test_x, scaler.transform(vectorizer.transform([meta(r, task) for r in test]))]).tocsr()
    model = LogisticRegression(max_iter=2000, class_weight="balanced", C=1.0)
    return model.fit(train_x, y).predict_proba(test_x)[:, 1]


def scores(y: np.ndarray, probability: np.ndarray | None, predicted: np.ndarray) -> dict:
    return {"accuracy": accuracy_score(y, predicted),
            "macro_f1": f1_score(y, predicted, average="macro"),
            "positive_recall": recall_score(y, predicted, zero_division=0),
            "roc_auc": roc_auc_score(y, probability) if probability is not None else 0.5}


def evaluate(task: str, rows: list[dict]) -> list[dict]:
    if not rows:
        raise ValueError(f"{task}: empty dataset")
    results = []
    positive, target = TASKS[task]["positive"], TASKS[task]["target"]
    for design, (train, test) in designs(rows, task).items():
        if not train or not test:
            raise ValueError(f"{task}/{design}: empty train or test set")
        train_y = np.array([r[target] == positive for r in train], dtype=int)
        test_y = np.array([r[target] == positive for r in test], dtype=int)
        if len(set(train_y)) < 2 or len(set(test_y)) < 2:
            raise ValueError(f"{task}/{design}: both classes must appear in train and test")
        common = {"task": task, "design": design, "train": len(train), "test": len(test),
                  "test_positive_rate": float(test_y.mean()),
                  "test_repos_in_train": len({r["repo_id"] for r in test} & {r["repo_id"] for r in train})}
        majority = DummyClassifier(strategy="most_frequent").fit(np.zeros((len(train_y), 1)), train_y)
        results.append({**common, "model": "majority baseline",
                        **scores(test_y, None, majority.predict(np.zeros((len(test_y), 1))))})
        models = [("TF-IDF + LR", False)] + ([("TF-IDF + opening metadata + LR", True)] if task != "labels" else [])
        for name, use_meta in models:
            probability = fit_predict(train, test, task, use_meta)
            results.append({**common, "model": name, **scores(test_y, probability, (probability >= 0.5).astype(int))})
    return results


def markdown(results: list[dict]) -> str:
    lines = ["| Task | Test design | Train / test | Test positive rate | Model | Accuracy | Macro F1 | Positive recall | ROC-AUC |",
             "|---|---|---|---:|---|---:|---:|---:|---:|"]
    for r in results:
        lines.append(f"| {r['task']} | {r['design']} | {r['train']:,} / {r['test']:,} | {r['test_positive_rate']:.1%} | "
                     f"{r['model']} | {r['accuracy']:.3f} | {r['macro_f1']:.3f} | {r['positive_recall']:.3f} | {r['roc_auc']:.3f} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tasks", nargs="*", help=f"Any of {', '.join(TASKS)}; default: all")
    parser.add_argument("--data-dir", type=Path, default=DATA)
    parser.add_argument("--json", type=Path, help="Also write all results to this JSON file")
    args = parser.parse_args(argv)
    unknown = set(args.tasks) - set(TASKS)
    if unknown:
        parser.error(f"unknown task(s): {', '.join(sorted(unknown))}")
    results = []
    for task in args.tasks or list(TASKS):
        rows = load(args.data_dir / TASKS[task]["file"])
        print(f"{task}: {len(rows):,} rows", file=sys.stderr)
        results.extend(evaluate(task, rows))
    print(markdown(results))
    if args.json:
        args.json.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
