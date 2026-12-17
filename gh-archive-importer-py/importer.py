from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import logging
import os
import re
import shutil
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import ProxyHandler, Request, build_opener, urlopen
import base64


LOG = logging.getLogger("gh_archive_importer")
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
UTC = timezone.utc


def setting_int(name: str, default: int, *, minimum: int = 1) -> int:
    value = int(os.getenv(name, str(default)))
    if value < minimum:
        raise ValueError(f"{name} must be at least {minimum}")
    return value


def timestamp(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")


def now() -> datetime:
    return datetime.now(UTC)


def checksum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def required_text(parent: dict, key: str) -> str:
    value = parent.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Invalid {key}")
    return value


def required_id(parent: dict, key: str) -> int:
    value = parent.get(key)
    if type(value) is not int or value <= 0 or value > 2**63 - 1:
        raise ValueError(f"Invalid {key}")
    return value


def parse_event(line: str, source_file: str, event_types: frozenset[str] = frozenset()) -> dict | None:
    """Return a row, or None when event_types is non-empty and the event's type is not in it."""
    event = json.loads(line)
    if not isinstance(event, dict):
        raise ValueError("Event must be a JSON object")
    if event_types and event.get("type") not in event_types:
        return None
    repo = event.get("repo")
    actor = event.get("actor")
    if not isinstance(repo, dict) or not isinstance(actor, dict):
        raise ValueError("Invalid repo or actor")
    created_raw = required_text(event, "created_at")
    try:
        created = datetime.fromisoformat(created_raw.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("Invalid created_at") from error
    if created.tzinfo is None:
        raise ValueError("Invalid created_at: timezone required")
    payload = event.get("payload")
    if payload is None:
        payload = {}
    action = payload.get("action") if isinstance(payload, dict) else None
    login = actor.get("login")
    return {
        "event_id": required_text(event, "id"),
        "type": required_text(event, "type"),
        "created_at": timestamp(created),
        "repo_id": required_id(repo, "id"),
        "repo_name": required_text(repo, "name"),
        "actor_id": required_id(actor, "id"),
        "actor_login": login if isinstance(login, str) else "",
        "payload_action": action if isinstance(action, str) else "",
        "payload_json": json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        "source_file": source_file,
    }


class ClickHouse:
    def __init__(self) -> None:
        self.url = os.getenv("CLICKHOUSE_URL", "http://localhost:8123").rstrip("/")
        if urlsplit(self.url).scheme not in ("http", "https"):
            raise ValueError("CLICKHOUSE_URL must be an HTTP(S) URL")
        self.user = os.getenv("CLICKHOUSE_USER", "admin")
        self.password = os.getenv("CLICKHOUSE_PASSWORD", "test")
        self.database = os.getenv("CLICKHOUSE_DATABASE", "github_data")
        if not IDENTIFIER.fullmatch(self.database):
            raise ValueError("Invalid CLICKHOUSE_DATABASE identifier")
        self.timeout = setting_int("CLICKHOUSE_TIMEOUT_SECONDS", 30)
        # A system proxy can turn requests to the local Docker port into HTTP 502.
        host = urlsplit(self.url).hostname
        self.open = (build_opener(ProxyHandler({})).open
                     if host in {"localhost", "127.0.0.1", "::1"} else urlopen)
        self.events = f"`{self.database}`.`github_events`"
        self.imports = f"`{self.database}`.`imported_files`"
        self.initialize()

    def request(self, sql: str, body: bytes = b"", params: dict | None = None) -> bytes:
        query = {"query": sql, **(params or {})}
        url = f"{self.url}/?{urlencode(query)}"
        auth = base64.b64encode(f"{self.user}:{self.password}".encode()).decode("ascii")
        request = Request(url, data=body, headers={"Authorization": f"Basic {auth}"}, method="POST")
        with self.open(request, timeout=self.timeout) as response:
            return response.read()

    def initialize(self) -> None:
        self.request(f"CREATE DATABASE IF NOT EXISTS `{self.database}`")
        self.request(f"""CREATE TABLE IF NOT EXISTS {self.events} (
            event_id String, type LowCardinality(String), created_at DateTime64(3, 'UTC'),
            repo_id UInt64, repo_name String, actor_id UInt64, actor_login String,
            payload_action LowCardinality(String), payload_json String, source_file String,
            ingested_at DateTime64(6, 'UTC'))
            ENGINE = ReplacingMergeTree(ingested_at)
            PARTITION BY toYYYYMM(created_at) ORDER BY (created_at, event_id)""")
        self.request(f"""CREATE TABLE IF NOT EXISTS {self.imports} (
            source_file String, checksum FixedString(64), file_size UInt64,
            status LowCardinality(String), total_rows UInt64, valid_rows UInt64,
            invalid_rows UInt64, inserted_rows UInt64, error_message String,
            started_at DateTime64(6, 'UTC'), updated_at DateTime64(6, 'UTC'))
            ENGINE = ReplacingMergeTree(updated_at) ORDER BY (source_file, checksum)""")
        # Columns added for event-type filtering; ALTER keeps tables created by older versions usable.
        self.request(f"""ALTER TABLE {self.imports}
            ADD COLUMN IF NOT EXISTS filtered_rows UInt64 DEFAULT 0 AFTER invalid_rows,
            ADD COLUMN IF NOT EXISTS event_types String DEFAULT '' AFTER status""")

    def insert(self, table: str, rows: list[dict]) -> None:
        if rows:
            body = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode("utf-8")
            self.request(f"INSERT INTO {table} FORMAT JSONEachRow", body)

    def is_completed(self, source_file: str, sha256: str | None, event_types: str = "") -> bool:
        """sha256=None matches the file name alone (GH Archive hourly files are immutable)."""
        sql = (f"SELECT count() AS completed FROM {self.imports} FINAL "
               "WHERE source_file = {source_file:String} AND event_types = {event_types:String} "
               "AND status = 'COMPLETED'")
        params = {"param_source_file": source_file, "param_event_types": event_types}
        if sha256 is not None:
            sql += " AND checksum = {checksum:String}"
            params["param_checksum"] = sha256
        result = self.request(sql + " FORMAT JSONEachRow", params=params)
        return json.loads(result)["completed"] > 0

    def save_state(self, source_file: str, sha256: str, file_size: int, status: str,
                   counts: dict, started_at: datetime, error: str = "", event_types: str = "") -> None:
        self.insert(self.imports, [{
            "source_file": source_file, "checksum": sha256, "file_size": file_size,
            "status": status, "event_types": event_types, **counts, "error_message": error[:2000],
            "started_at": timestamp(started_at), "updated_at": timestamp(now()),
        }])

    def write_batch(self, rows: list[dict]) -> int:
        ingested = timestamp(now())
        self.insert(self.events, [{**row, "ingested_at": ingested} for row in rows])
        return len(rows)


def empty_counts() -> dict:
    return dict(total_rows=0, valid_rows=0, invalid_rows=0, filtered_rows=0, inserted_rows=0)


def types_key(event_types: frozenset[str]) -> str:
    """Canonical text stored in imported_files.event_types; empty means all types."""
    return ",".join(sorted(event_types))


def parse_types(raw: str) -> frozenset[str]:
    types = frozenset(part.strip() for part in raw.split(",") if part.strip())
    if not types or not all(IDENTIFIER.fullmatch(t) for t in types):
        raise argparse.ArgumentTypeError("expected comma-separated event types, e.g. PullRequestEvent,IssuesEvent")
    return types


def import_file(path: Path, db: ClickHouse, batch_size: int,
                event_types: frozenset[str] = frozenset()) -> dict:
    path = path.resolve()
    if not path.is_file() or not path.name.endswith(".json.gz"):
        raise ValueError(f"Input must be an existing .json.gz file: {path}")
    source_file = path.name
    file_size = path.stat().st_size
    sha256 = checksum(path)
    key = types_key(event_types)
    if db.is_completed(source_file, sha256, key):
        LOG.info("Skipped already completed file: %s", source_file)
        return {"skipped": True, **empty_counts()}
    started = now()
    counts = empty_counts()
    db.save_state(source_file, sha256, file_size, "STARTED", counts, started, event_types=key)
    batch: list[dict] = []
    batches = 0
    try:
        with gzip.open(path, "rt", encoding="utf-8") as source:
            for line in source:
                counts["total_rows"] += 1
                try:
                    row = parse_event(line, source_file, event_types)
                except (ValueError, TypeError) as error:
                    counts["invalid_rows"] += 1
                    if counts["invalid_rows"] <= 10:
                        LOG.warning("Skipping row %s in %s: %s", counts["total_rows"], source_file, error)
                    continue
                if row is None:
                    counts["filtered_rows"] += 1
                    continue
                counts["valid_rows"] += 1
                batch.append(row)
                if len(batch) == batch_size:
                    counts["inserted_rows"] += db.write_batch(batch)
                    batches += 1
                    batch.clear()
            if batch:
                counts["inserted_rows"] += db.write_batch(batch)
                batches += 1
        if (counts["total_rows"] != counts["valid_rows"] + counts["invalid_rows"] + counts["filtered_rows"]
                or counts["inserted_rows"] != counts["valid_rows"]):
            raise RuntimeError("Import row counts do not match")
        db.save_state(source_file, sha256, file_size, "COMPLETED", counts, started, event_types=key)
        LOG.info("Completed %s: %s, batches=%s", source_file, counts, batches)
        return {"skipped": False, **counts, "batches": batches}
    except Exception as error:
        try:
            db.save_state(source_file, sha256, file_size, "FAILED", counts, started,
                          f"{type(error).__name__}: {error}", event_types=key)
        except Exception:
            LOG.exception("Could not record FAILED status for %s", source_file)
        raise


def parse_hour(raw: str) -> datetime:
    if not raw.endswith("Z"):
        raise ValueError("Hours must use UTC ISO-8601 with Z suffix")
    hour = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if hour.minute or hour.second or hour.microsecond:
        raise ValueError("Hours must align to a UTC hour")
    return hour


def hour_file_name(hour: datetime) -> str:
    return f"{hour:%Y-%m-%d}-{hour.hour}.json.gz"


def download_hour(hour: datetime, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    name = hour_file_name(hour)
    target = directory / name
    if target.is_file() and target.stat().st_size:
        return target
    partial = directory / (name + ".part")
    base = os.getenv("GH_ARCHIVE_BASE_URL", "https://data.gharchive.org/").rstrip("/") + "/"
    url = urljoin(base, name)
    attempts = setting_int("GH_DOWNLOAD_MAX_ATTEMPTS", 3)
    timeout = setting_int("GH_DOWNLOAD_TIMEOUT_SECONDS", 120)
    delay = setting_int("GH_DOWNLOAD_RETRY_DELAY_SECONDS", 2, minimum=0)
    for attempt in range(attempts):
        try:
            # data.gharchive.org rejects the default "Python-urllib/x.y" User-Agent with HTTP 403.
            headers = {"Accept": "application/gzip, application/octet-stream",
                       "User-Agent": os.getenv("GH_DOWNLOAD_USER_AGENT", "GH-Archive-coursework")}
            with urlopen(Request(url, headers=headers),
                         timeout=timeout) as response, partial.open("wb") as output:
                shutil.copyfileobj(response, output)
                expected = response.headers.get("Content-Length")
            if partial.stat().st_size == 0 or (expected and partial.stat().st_size != int(expected)):
                raise OSError(f"Incomplete download: {name}")
            with partial.open("rb") as downloaded:
                if downloaded.read(2) != b"\x1f\x8b":
                    raise OSError(f"Invalid gzip header: {name}")
            partial.replace(target)
            return target
        except (HTTPError, URLError, OSError) as error:
            partial.unlink(missing_ok=True)
            if isinstance(error, HTTPError) and error.code not in (408, 429) and error.code < 500:
                raise
            if attempt + 1 == attempts:
                raise OSError(f"Download failed after {attempts} attempts: {url}") from error
            time.sleep(delay)
    raise AssertionError("Unreachable")


def format_duration(seconds: float) -> str:
    minutes, sec = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h{minutes:02d}m" if hours else f"{minutes}m{sec:02d}s"


class Progress:
    """Logs `[n/total]` per hourly file; the ETA uses only hours processed in this run, not skipped ones."""

    def __init__(self, total: int, clock=time.monotonic) -> None:
        self.total, self.clock, self.started = total, clock, clock()
        self.position = self.processed = 0

    def skipped(self, name: str) -> None:
        self.position += 1
        LOG.info("[%s/%s] %s already completed, skipped", self.position, self.total, name)

    def missing(self, name: str) -> None:
        self.position += 1
        LOG.warning("[%s/%s] %s not in archive (HTTP 404), recorded as MISSING", self.position, self.total, name)

    def done(self, name: str, download_seconds: float, import_seconds: float) -> str:
        self.position += 1
        self.processed += 1
        elapsed = self.clock() - self.started
        remaining = self.total - self.position
        eta = format_duration(elapsed / self.processed * remaining) if remaining else "0m00s"
        line = (f"[{self.position}/{self.total}] {name} done in "
                f"{format_duration(download_seconds + import_seconds)} "
                f"(download {format_duration(download_seconds)}, import {format_duration(import_seconds)})"
                f" | elapsed {format_duration(elapsed)}, ETA ~{eta}")
        LOG.info(line)
        return line


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    single = commands.add_parser("import", help="Import a local .json.gz file")
    single.add_argument("file", type=Path)
    ranged = commands.add_parser("download-import", help="Download and import UTC hours")
    ranged.add_argument("start", type=parse_hour)
    ranged.add_argument("end", type=parse_hour)
    ranged.add_argument("directory", type=Path)
    ranged.add_argument("--delete-raw", action="store_true",
                        help="Delete each hourly file after it is imported; completed hours are not re-downloaded")
    for command in (single, ranged):
        command.add_argument("--event-types", type=parse_types, default=frozenset(),
                             help="Only import these comma-separated event types, e.g. PullRequestEvent,IssuesEvent")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        batch_size = setting_int("GH_IMPORT_BATCH_SIZE", 5000)
        db = ClickHouse()
        key = types_key(args.event_types)
        if args.command == "import":
            import_file(args.file, db, batch_size, args.event_types)
        else:
            if args.start >= args.end:
                raise ValueError("start must be before end")
            total_hours = int((args.end - args.start) / timedelta(hours=1))
            progress = Progress(total_hours)
            for index in range(total_hours):
                hour = args.start + timedelta(hours=index)
                if args.delete_raw and db.is_completed(hour_file_name(hour), None, key):
                    progress.skipped(hour_file_name(hour))
                    continue
                started = time.monotonic()
                try:
                    file = download_hour(hour, args.directory)
                except HTTPError as error:
                    if error.code != 404:
                        raise
                    # GH Archive has gaps; record the hour and keep going. Not COMPLETED, so a rerun retries it.
                    db.save_state(hour_file_name(hour), "0" * 64, 0, "MISSING", empty_counts(), now(),
                                  "HTTP 404 from archive", event_types=key)
                    progress.missing(hour_file_name(hour))
                    continue
                downloaded = time.monotonic()
                sha256 = checksum(file)
                if not db.is_completed(file.name, sha256, key):
                    db.save_state(file.name, sha256, file.stat().st_size, "DOWNLOADED", empty_counts(), now(),
                                  event_types=key)
                import_file(file, db, batch_size, args.event_types)
                if args.delete_raw:
                    file.unlink()
                progress.done(file.name, downloaded - started, time.monotonic() - downloaded)
        return 0
    except (ValueError, OSError, HTTPError, URLError) as error:
        LOG.error("Import failed: %s", error)
        return 1
    except Exception:
        LOG.exception("Import failed")
        return 1


if __name__ == "__main__":
    sys.exit(main())
