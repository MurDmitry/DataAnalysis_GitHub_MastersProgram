from __future__ import annotations

import argparse
import csv
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urlencode
from urllib.request import ProxyHandler, Request, build_opener


HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": "GH-Archive-coursework"}
PR_FIELDS = ("repo", "pr_id", "number", "created_at", "merged_at", "title", "body",
             "merged_within_horizon", "horizon_days", "collected_at", "html_url")
ISSUE_FIELDS = ("repo", "issue_id", "number", "created_at", "closed_at", "duration_days",
                "title", "body", "collected_at", "html_url")


def parse_time(raw: str) -> datetime:
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))


def api_get(opener, url: str):
    headers = dict(HEADERS)
    if os.getenv("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    with opener.open(Request(url, headers=headers), timeout=30) as response:
        return json.load(response)


def save_csv(path: Path, fields: tuple[str, ...], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def pr_label(pr: dict, collected_at: datetime, horizon_days: int) -> int | None:
    created = parse_time(pr["created_at"])
    horizon_end = created + timedelta(days=horizon_days)
    if horizon_end > collected_at:
        return None  # The outcome window is incomplete.
    merged = pr.get("merged_at")
    return int(merged is not None and parse_time(merged) <= horizon_end)


def collect_pr(repo: str, pages: int, horizon_days: int, output: Path) -> dict:
    opener = build_opener(ProxyHandler({}))
    collected_at = datetime.now(timezone.utc)
    objects: dict[int, dict] = {}
    for page in range(1, pages + 1):
        url = (f"https://api.github.com/repos/{repo}/pulls?"
               f"{urlencode({'state': 'all', 'sort': 'created', 'direction': 'desc', 'per_page': 100, 'page': page})}")
        batch = api_get(opener, url)
        for pr in batch:
            objects[pr["id"]] = pr
        if len(batch) < 100:
            break
    rows = []
    for pr in objects.values():
        label = pr_label(pr, collected_at, horizon_days)
        if label is None or not str(pr.get("title") or "").strip():
            continue
        rows.append({
            "repo": repo, "pr_id": pr["id"], "number": pr["number"],
            "created_at": pr["created_at"], "merged_at": pr.get("merged_at") or "",
            "title": pr["title"], "body": pr.get("body") or "",
            "merged_within_horizon": label, "horizon_days": horizon_days,
            "collected_at": collected_at.isoformat(), "html_url": pr["html_url"],
        })
    rows.sort(key=lambda row: (row["created_at"], row["pr_id"]))
    save_csv(output, PR_FIELDS, rows)
    return {"fetched": len(objects), "matured": len(rows),
            "merged_within_horizon": sum(row["merged_within_horizon"] for row in rows),
            "not_merged_within_horizon": sum(1 - row["merged_within_horizon"] for row in rows)}


def month_windows(month: str) -> list[tuple[str, str]]:
    first = datetime.strptime(month + "-01", "%Y-%m-%d").date()
    next_month = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    last = next_month - timedelta(days=1)
    windows = []
    start = first
    while start <= last:
        end = min(start + timedelta(days=7), last)
        windows.append((start.isoformat(), end.isoformat()))
        start = end + timedelta(days=1)
    return windows


def issue_duration(issue: dict) -> float | None:
    if "pull_request" in issue or not issue.get("closed_at"):
        return None
    days = (parse_time(issue["closed_at"]) - parse_time(issue["created_at"])).total_seconds() / 86400
    return days if days >= 0 else None


def collect_issues(repo: str, month: str, pages_per_window: int, output: Path) -> dict:
    opener = build_opener(ProxyHandler({}))
    collected_at = datetime.now(timezone.utc).isoformat()
    objects: dict[int, dict] = {}
    for start, end in month_windows(month):
        query = f"repo:{repo} is:issue is:closed created:{start}..{end}"
        for page in range(1, pages_per_window + 1):
            url = "https://api.github.com/search/issues?" + urlencode(
                {"q": query, "sort": "created", "order": "desc", "per_page": 100, "page": page})
            batch = api_get(opener, url)["items"]
            for issue in batch:
                objects[issue["id"]] = issue
            if len(batch) < 100:
                break
    rows = []
    for issue in objects.values():
        duration = issue_duration(issue)
        if duration is None or not str(issue.get("title") or "").strip():
            continue
        rows.append({
            "repo": repo, "issue_id": issue["id"], "number": issue["number"],
            "created_at": issue["created_at"], "closed_at": issue["closed_at"],
            "duration_days": round(duration, 6), "title": issue["title"],
            "body": issue.get("body") or "", "collected_at": collected_at,
            "html_url": issue["html_url"],
        })
    rows.sort(key=lambda row: (row["created_at"], row["issue_id"]))
    save_csv(output, ISSUE_FIELDS, rows)
    return {"fetched_closed_issues": len(objects), "usable_closed_issues": len(rows),
            "min_days": min((row["duration_days"] for row in rows), default=None),
            "max_days": max((row["duration_days"] for row in rows), default=None)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="task", required=True)
    prs = sub.add_parser("pr")
    prs.add_argument("--repo", default="scikit-learn/scikit-learn")
    prs.add_argument("--pages", type=int, default=7)
    prs.add_argument("--horizon-days", type=int, default=14)
    prs.add_argument("--output", type=Path, default=Path("data/sarp_pr_merge.csv"))
    issues = sub.add_parser("issue")
    issues.add_argument("--repo", default="microsoft/vscode")
    issues.add_argument("--month", default="2026-06")
    issues.add_argument("--pages-per-window", type=int, default=1)
    issues.add_argument("--output", type=Path, default=Path("data/sarp_issue_closure.csv"))
    args = parser.parse_args()
    if args.task == "pr":
        if not 1 <= args.pages <= 20 or args.horizon_days < 1:
            parser.error("--pages must be 1..20 and --horizon-days must be positive")
        result = collect_pr(args.repo, args.pages, args.horizon_days, args.output)
    else:
        try:
            datetime.strptime(args.month, "%Y-%m")
        except ValueError:
            parser.error("--month must be YYYY-MM")
        if not 1 <= args.pages_per_window <= 10:
            parser.error("--pages-per-window must be 1..10")
        result = collect_issues(args.repo, args.month, args.pages_per_window, args.output)
    print(f"Saved {args.output}: {result}")


if __name__ == "__main__":
    main()
