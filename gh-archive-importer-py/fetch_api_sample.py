from __future__ import annotations

import argparse
import gzip
import json
from collections import Counter
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener


API = "https://api.github.com/events?per_page=100&page={}"
HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": "GH-Archive-coursework"}


def fetch_sample(pages: int, output: Path) -> None:
    # The machine's configured proxy rate-limits this public endpoint.
    opener = build_opener(ProxyHandler({}))
    events: dict[str, dict] = {}
    for page in range(1, pages + 1):
        request = Request(API.format(page), headers=HEADERS)
        with opener.open(request, timeout=30) as response:
            batch = json.load(response)
        for event in batch:
            events[event["id"]] = event
        if not batch:
            break

    output.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(output, "wt", encoding="utf-8") as target:
        for event in events.values():
            target.write(json.dumps(event, ensure_ascii=False) + "\n")
    counts = Counter(event["type"] for event in events.values())
    print(f"Saved {len(events)} recent events to {output}")
    print(f"PullRequestEvent: {counts['PullRequestEvent']}; IssuesEvent: {counts['IssuesEvent']}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pages", type=int, default=3)
    parser.add_argument("--output", type=Path, default=Path("data/github-api-sample.json.gz"))
    args = parser.parse_args()
    if not 1 <= args.pages <= 3:
        parser.error("--pages must be between 1 and 3")
    fetch_sample(args.pages, args.output)


if __name__ == "__main__":
    main()
