from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from urllib.request import ProxyHandler, Request, build_opener


HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": "GH-Archive-coursework"}
LABELS = {"bug": "bug", "feature-request": "feature"}
FIELDS = ("repo", "issue_id", "number", "created_at", "updated_at", "closed_at",
          "title", "body", "label", "label_names", "html_url", "collected_at")


def classify_issue(issue: dict) -> str | None:
    if "pull_request" in issue:
        return None
    labels = {item.get("name", "").casefold() for item in issue.get("labels", [])}
    matches = {target for name, target in LABELS.items() if name.casefold() in labels}
    if len(matches) != 1 or not str(issue.get("title") or "").strip():
        return None
    return matches.pop()


def collect(repo: str, pages: int, output: Path, since: str | None = None) -> dict:
    if repo.count("/") != 1 or any(not part for part in repo.split("/")):
        raise ValueError("repo must have owner/name format")
    owner, name = (quote(part, safe="") for part in repo.split("/"))
    opener = build_opener(ProxyHandler({}))
    issues: dict[int, dict] = {}
    for label in LABELS:
        for page in range(1, pages + 1):
            url = (f"https://api.github.com/repos/{owner}/{name}/issues?state=all"
                   f"&labels={quote(label)}&per_page=100&page={page}")
            with opener.open(Request(url, headers=HEADERS), timeout=30) as response:
                batch = json.load(response)
            for issue in batch:
                issues[issue["id"]] = issue
            if len(batch) < 100:
                break

    collected_at = datetime.now(timezone.utc).isoformat()
    rows = []
    for issue in issues.values():
        if since and issue["created_at"][:10] < since:
            continue
        label = classify_issue(issue)
        if label is None:
            continue
        rows.append({
            "repo": repo, "issue_id": issue["id"], "number": issue["number"],
            "created_at": issue["created_at"], "updated_at": issue["updated_at"],
            "closed_at": issue.get("closed_at") or "", "title": issue["title"],
            "body": issue.get("body") or "", "label": label,
            "label_names": ";".join(sorted(item.get("name", "") for item in issue.get("labels", []))),
            "html_url": issue["html_url"], "collected_at": collected_at,
        })
    rows.sort(key=lambda row: (row["created_at"], row["issue_id"]))
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8-sig", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return {"fetched_objects": len(issues), "usable_issues": len(rows),
            "bug": sum(row["label"] == "bug" for row in rows),
            "feature": sum(row["label"] == "feature" for row in rows)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default="microsoft/vscode")
    parser.add_argument("--pages", type=int, default=1)
    parser.add_argument("--since", help="Keep issues created on or after YYYY-MM-DD")
    parser.add_argument("--output", type=Path, default=Path("data/sarp_issue_labels.csv"))
    args = parser.parse_args()
    if not 1 <= args.pages <= 10:
        parser.error("--pages must be between 1 and 10")
    if args.since:
        try:
            datetime.strptime(args.since, "%Y-%m-%d")
        except ValueError:
            parser.error("--since must be YYYY-MM-DD")
    result = collect(args.repo, args.pages, args.output, args.since)
    print(f"Saved {args.output}: {result}")


if __name__ == "__main__":
    main()
