from __future__ import annotations

import argparse
import gzip
import json
from collections import Counter
from pathlib import Path


FIELDS = {
    "PullRequestEvent": ("id", "number", "title", "body", "created_at", "closed_at", "merged_at", "merged", "state"),
    "IssuesEvent": ("id", "number", "title", "body", "created_at", "closed_at", "state", "labels"),
}
OBJECT_KEY = {"PullRequestEvent": "pull_request", "IssuesEvent": "issue"}


def profile(path: Path) -> None:
    counts = Counter()
    actions = {kind: Counter() for kind in FIELDS}
    presence = {kind: Counter() for kind in FIELDS}
    usable = {kind: Counter() for kind in FIELDS}
    label_names = Counter()
    object_actions: dict[str, dict[str, set[str]]] = {kind: {} for kind in FIELDS}
    with gzip.open(path, "rt", encoding="utf-8") as source:
        for line in source:
            event = json.loads(line)
            kind = event.get("type")
            if kind not in FIELDS:
                continue
            counts[kind] += 1
            payload = event.get("payload") or {}
            action = payload.get("action") or "<missing>"
            actions[kind][action] += 1
            if payload.get("action") is not None:
                presence[kind]["payload.action"] += 1
            obj = payload.get(OBJECT_KEY[kind]) or {}
            if not isinstance(obj, dict):
                obj = {}
            for field in FIELDS[kind]:
                value = obj.get(field)
                if value is not None:
                    presence[kind][field] += 1
                if isinstance(value, str) and value.strip():
                    usable[kind][field] += 1
                elif isinstance(value, list) and value:
                    usable[kind][field] += 1
            if kind == "IssuesEvent":
                for label in obj.get("labels") or []:
                    if isinstance(label, dict) and isinstance(label.get("name"), str):
                        label_names[label["name"].lower()] += 1
            if obj.get("id") is not None:
                object_actions[kind].setdefault(str(obj["id"]), set()).add(action)

    print(f"Source: {path}")
    for kind, fields in FIELDS.items():
        total = counts[kind]
        print(f"\n{kind}: {total} events; {len(object_actions[kind])} distinct objects")
        print("Actions:", dict(actions[kind]))
        if not total:
            continue
        for field in ("payload.action", *fields):
            found = presence[kind][field]
            print(f"  {field:16} {found:4}/{total} ({found / total:.1%})")
        if kind == "IssuesEvent":
            print("Non-empty title/body/labels:",
                  {key: usable[kind][key] for key in ("title", "body", "labels")})
            print("Most common label names:", label_names.most_common(10))
        linked = sum(len(values) > 1 for values in object_actions[kind].values())
        print(f"Objects with multiple action types in sample: {linked}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    profile(args.file)


if __name__ == "__main__":
    main()
