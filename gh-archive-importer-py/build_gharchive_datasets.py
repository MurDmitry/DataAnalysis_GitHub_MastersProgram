"""Build one-row-per-object datasets for Sarp's three tasks from GH Archive events in ClickHouse.

Input: github_data.github_events loaded by importer.py for 2025-06-02..2025-06-23 (UTC) with
--event-types PullRequestEvent,IssuesEvent. Every model input is taken from the object's `opened` event.

Outputs (CSV, one row per PR or issue):
  gha_pr_merge.csv       PR merged within 14 days of opening
  gha_issue_closure.csv  issue closed within 14 days of opening
  gha_issue_labels.csv   bug vs feature, from repository labels
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from pathlib import Path

import importer

PERIOD_END = "2025-06-23"          # last loaded hour is 2025-06-22 23:00 UTC
LIFECYCLE_FROM = "2025-06-02"      # objects opened on 2-8 June have >= 14 days of follow-up
LIFECYCLE_TO = "2025-06-09"
LIFECYCLE_TEST_FROM = "2025-06-07"
LABELS_TEST_FROM = "2025-06-16"
HORIZON_DAYS = 14
PR_MIN_REPO_PRS = 10               # PRs opened in the repository during the window (all authors, bots included)
PR_MAX_AUTHOR_REPO_PRS = 20        # drops high-volume automated contributors to one repository
PR_MAX_PER_REPO = 100
ISSUE_MIN_REPO_ISSUES = 5
ISSUE_MAX_AUTHOR_REPO_ISSUES = 20  # drops bulk imports and monitoring accounts (e.g. one author opening thousands)
ISSUE_MAX_PER_REPO = 100

BOT = "(user_type = 'Bot' OR endsWith(author, '[bot]'))"

_EMOJI_CODE = re.compile(r":[a-z0-9_+-]+:")
_NON_ASCII = re.compile(r"[^\x00-\x7f]")
# A prefix is removed only when followed by a separator or a closing bracket, so 'test' stays 'test'.
_PREFIX = re.compile(r"^\[?(?:\d+\.)?(?:type|kind|t|c|issue|category)(?:\]\s*|\s*[:/.\-]\s*)")
BUG_NAMES = {"bug", "bug report"}
FEATURE_NAMES = {"feature", "enhancement", "feature request", "new feature", "enhancement request"}


def normalize_label(name: str) -> str:
    """'Type: Bug', 'kind/bug', '🐛 Bug', 'bug :bug:', 'c-bug' -> 'bug'; 'feature-request' -> 'feature request'."""
    text = _NON_ASCII.sub("", _EMOJI_CODE.sub("", name.lower())).strip()
    text = _PREFIX.sub("", text)
    return " ".join(re.sub(r"[-_]", " ", text).split())


def map_labels(names: list[str]) -> str | None:
    """Return 'bug' or 'feature'; None when neither or both classes are present."""
    normalized = {normalize_label(name) for name in names}
    bug, feature = bool(normalized & BUG_NAMES), bool(normalized & FEATURE_NAMES)
    if bug == feature:
        return None
    return "bug" if bug else "feature"


def cap_per_repo(records: list[dict], limit: int) -> list[dict]:
    """Keep at most `limit` rows per repository, chosen by a stable hash so reruns give the same rows."""
    def key(r):
        return hashlib.sha1(f"{r['repo_id']}:{r['number']}".encode()).hexdigest()
    kept, counts = [], {}
    for record in sorted(records, key=key):
        counts[record["repo_id"]] = counts.get(record["repo_id"], 0) + 1
        if counts[record["repo_id"]] <= limit:
            kept.append(record)
    return sorted(kept, key=lambda r: (r["opened_at"], int(r["repo_id"]), int(r["number"])))


def split_for(opened_at: str, test_from: str) -> str:
    return "test" if opened_at >= test_from else "train"


def opened(expr: str) -> str:
    return f"argMinIf({expr}, created_at, payload_action = 'opened')"


PR_SQL = f"""
WITH pr AS (
  SELECT repo_id, JSONExtractUInt(payload_json, 'number') AS number,
    {opened('repo_name')} AS repo_name,
    minIf(created_at, payload_action = 'opened') AS opened_ts,
    minIf(created_at, payload_action = 'closed' AND JSONExtractBool(payload_json, 'pull_request', 'merged')) AS merged_ts,
    {opened('actor_login')} AS author,
    {opened("JSONExtractString(payload_json, 'pull_request', 'user', 'type')")} AS user_type,
    {opened("JSONExtractString(payload_json, 'pull_request', 'author_association')")} AS author_association,
    {opened("JSONExtractString(payload_json, 'pull_request', 'head', 'repo', 'full_name') != JSONExtractString(payload_json, 'pull_request', 'base', 'repo', 'full_name')")} AS from_fork,
    {opened("JSONExtractString(payload_json, 'pull_request', 'title')")} AS title,
    {opened("JSONExtractString(payload_json, 'pull_request', 'body')")} AS body,
    {opened("JSONExtractBool(payload_json, 'pull_request', 'draft')")} AS draft,
    {opened("JSONExtractUInt(payload_json, 'pull_request', 'commits')")} AS commits,
    {opened("JSONExtractUInt(payload_json, 'pull_request', 'additions')")} AS additions,
    {opened("JSONExtractUInt(payload_json, 'pull_request', 'deletions')")} AS deletions,
    {opened("JSONExtractUInt(payload_json, 'pull_request', 'changed_files')")} AS changed_files
  FROM github_data.github_events FINAL
  WHERE type = 'PullRequestEvent' AND created_at < '{PERIOD_END}'
  GROUP BY repo_id, number
  HAVING opened_ts >= '{LIFECYCLE_FROM}' AND opened_ts < '{LIFECYCLE_TO}'),
counted AS (
  SELECT *, count() OVER (PARTITION BY repo_id) AS repo_prs,
    count() OVER (PARTITION BY repo_id, author) AS author_repo_prs FROM pr),
kept AS (
  SELECT *, row_number() OVER (PARTITION BY repo_id ORDER BY cityHash64(repo_id, number)) AS repo_rank
  FROM counted
  WHERE NOT {BOT} AND from_fork AND repo_prs >= {PR_MIN_REPO_PRS} AND author_repo_prs <= {PR_MAX_AUTHOR_REPO_PRS})
SELECT repo_id, repo_name, number, toString(opened_ts) AS opened_at, author, author_association,
  title, body, draft, commits, additions, deletions, changed_files,
  toUInt8(merged_ts > toDateTime64('1970-01-02', 3) AND merged_ts <= opened_ts + INTERVAL {HORIZON_DAYS} DAY) AS merged_within_14d,
  if(merged_ts > toDateTime64('1970-01-02', 3), toString(merged_ts), '') AS merged_at
FROM kept WHERE repo_rank <= {PR_MAX_PER_REPO}
ORDER BY opened_ts, repo_id, number
FORMAT JSONEachRow"""

ISSUE_FIELDS = f"""
    {opened('repo_name')} AS repo_name,
    minIf(created_at, payload_action = 'opened') AS opened_ts,
    {opened('actor_login')} AS author,
    {opened("JSONExtractString(payload_json, 'issue', 'user', 'type')")} AS user_type,
    {opened("JSONExtractString(payload_json, 'issue', 'author_association')")} AS author_association,
    {opened("JSONExtractString(payload_json, 'issue', 'title')")} AS title,
    {opened("JSONExtractString(payload_json, 'issue', 'body')")} AS body"""

CLOSURE_SQL = f"""
WITH issue AS (
  SELECT repo_id, JSONExtractUInt(payload_json, 'issue', 'number') AS number, {ISSUE_FIELDS},
    minIf(created_at, payload_action = 'closed') AS closed_ts,
    argMinIf(JSONExtractString(payload_json, 'issue', 'state_reason'), created_at, payload_action = 'closed') AS close_reason,
    {opened("arrayStringConcat(arrayMap(x -> JSONExtractString(x, 'name'), JSONExtractArrayRaw(payload_json, 'issue', 'labels')), '|')")} AS labels_at_open
  FROM github_data.github_events FINAL
  WHERE type = 'IssuesEvent' AND created_at < '{PERIOD_END}'
  GROUP BY repo_id, number
  HAVING opened_ts >= '{LIFECYCLE_FROM}' AND opened_ts < '{LIFECYCLE_TO}'),
counted AS (
  SELECT *, count() OVER (PARTITION BY repo_id) AS repo_issues,
    count() OVER (PARTITION BY repo_id, author) AS author_repo_issues,
    closed_ts > toDateTime64('1970-01-02', 3) AND closed_ts <= opened_ts + INTERVAL {HORIZON_DAYS} DAY AS closed_in_horizon
  FROM issue),
kept AS (
  SELECT *, row_number() OVER (PARTITION BY repo_id ORDER BY cityHash64(repo_id, number)) AS repo_rank
  FROM counted
  WHERE NOT {BOT} AND author_association != 'OWNER' AND repo_issues >= {ISSUE_MIN_REPO_ISSUES}
    AND author_repo_issues <= {ISSUE_MAX_AUTHOR_REPO_ISSUES})
SELECT repo_id, repo_name, number, toString(opened_ts) AS opened_at, author, author_association,
  title, body, labels_at_open,
  toUInt8(closed_in_horizon) AS closed_within_14d,
  if(closed_in_horizon, toString(closed_ts), '') AS closed_at,
  if(closed_in_horizon, close_reason, '') AS close_reason_14d
FROM kept WHERE repo_rank <= {ISSUE_MAX_PER_REPO}
ORDER BY opened_ts, repo_id, number
FORMAT JSONEachRow"""

LABELS_SQL = f"""
SELECT repo_id, number, repo_name, toString(opened_ts) AS opened_at, author_association, title, body, label_names
FROM (
  SELECT *, count() OVER (PARTITION BY repo_id, author) AS author_repo_issues
  FROM (
    SELECT repo_id, JSONExtractUInt(payload_json, 'issue', 'number') AS number, {ISSUE_FIELDS},
      groupUniqArrayArray(arrayMap(x -> JSONExtractString(x, 'name'), JSONExtractArrayRaw(payload_json, 'issue', 'labels'))) AS label_names
    FROM github_data.github_events FINAL
    WHERE type = 'IssuesEvent' AND created_at < '{PERIOD_END}'
    GROUP BY repo_id, number
    HAVING opened_ts >= '{LIFECYCLE_FROM}' AND opened_ts < '{PERIOD_END}' AND NOT {BOT}))
WHERE length(label_names) > 0 AND author_repo_issues <= {ISSUE_MAX_AUTHOR_REPO_ISSUES}
ORDER BY opened_ts, repo_id, number
FORMAT JSONEachRow"""


def rows(db: importer.ClickHouse, sql: str):
    # split("\n"), not splitlines(): issue bodies contain U+2028 and similar characters that splitlines() breaks on.
    for line in db.request(sql).decode("utf-8").split("\n"):
        if line:
            yield json.loads(line)


def write_csv(path: Path, records: list[dict]) -> None:
    if not records:
        raise RuntimeError(f"No rows for {path.name}")
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)


def summary(name: str, records: list[dict], target: str) -> str:
    def rate(part):
        positives = sum(1 for r in part if str(r[target]) in ("1", "bug"))
        return f"{len(part)} rows, {target}={positives / len(part):.1%}" if part else "0 rows"
    train = [r for r in records if r["split"] == "train"]
    test = [r for r in records if r["split"] == "test"]
    repos = len({r["repo_id"] for r in records})
    return f"{name}: {len(records)} rows from {repos} repos | train {rate(train)} | test {rate(test)}"


def build(db: importer.ClickHouse, out_dir: Path) -> list[str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    report = []

    prs = [{**r, "split": split_for(r["opened_at"], LIFECYCLE_TEST_FROM)} for r in rows(db, PR_SQL)]
    write_csv(out_dir / "gha_pr_merge.csv", prs)
    report.append(summary("gha_pr_merge.csv", prs, "merged_within_14d"))

    issues = [{**r, "split": split_for(r["opened_at"], LIFECYCLE_TEST_FROM)} for r in rows(db, CLOSURE_SQL)]
    write_csv(out_dir / "gha_issue_closure.csv", issues)
    report.append(summary("gha_issue_closure.csv", issues, "closed_within_14d"))

    labeled = []
    for r in rows(db, LABELS_SQL):
        label = map_labels(r["label_names"])
        if label:
            labeled.append({**{k: v for k, v in r.items() if k != "label_names"}, "label": label,
                            "label_names": "|".join(r["label_names"]),
                            "split": split_for(r["opened_at"], LABELS_TEST_FROM)})
    labeled = cap_per_repo(labeled, ISSUE_MAX_PER_REPO)
    write_csv(out_dir / "gha_issue_labels.csv", labeled)
    report.append(summary("gha_issue_labels.csv", labeled, "label") + " (rate = share labelled bug)")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out-dir", type=Path, default=Path(__file__).resolve().parent.parent / "data")
    args = parser.parse_args(argv)
    for line in build(importer.ClickHouse(), args.out_dir):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
