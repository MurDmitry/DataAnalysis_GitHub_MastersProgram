"""Загрузка данных GH Archive в ClickHouse.

Из каждого события оставляем только то, что нужно для задач (≈10 полей из сотен):
    id, type, created_at, actor.id, actor.login, repo.id, repo.name,
    payload.size (PushEvent), payload.ref_type (CreateEvent/DeleteEvent)

Использование:
    python load_clickhouse.py                 # все .json.gz из DATA_DIR
    python load_clickhouse.py --reset         # пересоздать таблицы
Загрузка идемпотентна: уже загруженные файлы пропускаются (таблица loaded_files),
а дубли событий схлопывает ReplacingMergeTree по event_id.
"""
import argparse
import gzip
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import config
from db import DB

COLUMNS = ["event_id", "type", "created_at", "day_label", "actor_id", "actor_login",
           "repo_id", "repo_name", "push_size", "ref_type"]
BATCH = 200_000
FILE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})-(\d{1,2})\.json\.gz$")

DDL_EVENTS = """
CREATE TABLE IF NOT EXISTS events (
    event_id    UInt64,
    type        LowCardinality(String),
    created_at  DateTime('UTC'),
    day         Date MATERIALIZED toDate(created_at),
    hour        UInt8 MATERIALIZED toHour(created_at),
    day_label   LowCardinality(String),
    actor_id    UInt64,
    actor_login String,
    repo_id     UInt64,
    repo_name   String,
    push_size   UInt32,
    ref_type    LowCardinality(String)
) ENGINE = ReplacingMergeTree
PARTITION BY toYYYYMM(created_at)
ORDER BY (day, type, created_at, event_id)
"""
DDL_LOADED = """
CREATE TABLE IF NOT EXISTS loaded_files (
    file String, rows UInt64, skipped UInt64, loaded_at DateTime DEFAULT now()
) ENGINE = MergeTree ORDER BY file
"""


def parse_ts(s: str) -> datetime:
    # '2015-01-14T12:34:56Z' - быстрее, чем strptime
    return datetime(int(s[0:4]), int(s[5:7]), int(s[8:10]),
                    int(s[11:13]), int(s[14:16]), int(s[17:19]))


def parse_line(line: bytes, day_labels: dict):
    """Возвращает кортеж полей или None, если строка не разобралась."""
    try:
        e = json.loads(line)
        created = parse_ts(e["created_at"])
        actor = e.get("actor")
        if isinstance(actor, dict):                 # формат Events API (с 2015)
            actor_id, actor_login = int(actor.get("id") or 0), actor.get("login") or ""
        else:                                       # старый формат: actor - строка
            actor_id, actor_login = 0, actor or ""
        repo = e.get("repo") or e.get("repository") or {}
        repo_id = int(repo.get("id") or 0)
        repo_name = repo.get("name") or ""
        payload = e.get("payload") or {}
        push_size = int(payload.get("size") or 0) if e["type"] == "PushEvent" else 0
        ref_type = payload.get("ref_type") or "" if e["type"] in ("CreateEvent", "DeleteEvent") else ""
        day = created.strftime("%Y-%m-%d")
        return (int(e["id"]), e["type"], created, day_labels.get(day, ""),
                actor_id, actor_login, repo_id, repo_name, push_size, ref_type)
    except (KeyError, ValueError, TypeError, json.JSONDecodeError):
        return None


def load_file(db: DB, path: Path, day_labels: dict) -> tuple[int, int]:
    rows, total, skipped = [], 0, 0
    with gzip.open(path, "rb") as f:
        for line in f:
            r = parse_line(line, day_labels)
            if r is None:
                skipped += 1
                continue
            rows.append(r)
            if len(rows) >= BATCH:
                db.insert_rows("events", rows, COLUMNS)
                total += len(rows)
                rows = []
    if rows:
        db.insert_rows("events", rows, COLUMNS)
        total += len(rows)
    return total, skipped


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", default=str(config.DATA_DIR))
    ap.add_argument("--reset", action="store_true", help="удалить таблицы и загрузить заново")
    args = ap.parse_args()

    db = DB()
    if args.reset:
        db.command("DROP TABLE IF EXISTS events")
        db.command("DROP TABLE IF EXISTS loaded_files")
    db.command(DDL_EVENTS)
    db.command(DDL_LOADED)

    done = set(db.query_df("SELECT file FROM loaded_files")["file"]) if db.scalar(
        "SELECT count() FROM loaded_files") else set()
    files = sorted(p for p in Path(args.data).glob("*.json.gz") if FILE_RE.match(p.name))
    if not files:
        print(f"В {args.data} нет файлов YYYY-MM-DD-H.json.gz. Сначала запустите download.py")
        return 1

    for i, p in enumerate(files, 1):
        if p.name in done:
            print(f"[{i}/{len(files)}] {p.name}: уже загружен")
            continue
        try:
            n, sk = load_file(db, p, config.DAYS)
        except (OSError, EOFError) as err:           # битый/недокачанный gz
            print(f"[{i}/{len(files)}] {p.name}: ПРОПУЩЕН ({err}). Удалите файл и скачайте заново.")
            continue
        db.insert_rows("loaded_files", [(p.name, n, sk, datetime.now(timezone.utc).replace(tzinfo=None))],
                       ["file", "rows", "skipped", "loaded_at"])
        print(f"[{i}/{len(files)}] {p.name}: {n} строк, пропущено {sk}", flush=True)

    total = db.scalar("SELECT count() FROM events")
    print(f"Готово. Всего событий в таблице events: {total}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
