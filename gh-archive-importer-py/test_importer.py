import gzip
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


spec = importlib.util.spec_from_file_location("importer", Path(__file__).with_name("importer.py"))
importer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(importer)


class FakeClickHouse:
    def __init__(self):
        self.rows = []
        self.states = []
        self.completed = False

    def is_completed(self, source_file, sha256, event_types=""):
        return self.completed

    def save_state(self, source_file, sha256, file_size, status, counts, started_at, error="", event_types=""):
        self.states.append((status, counts.copy()))
        self.event_types = event_types
        if status == "COMPLETED":
            self.completed = True

    def write_batch(self, rows):
        self.rows.extend(rows)
        return len(rows)


class ImporterTest(unittest.TestCase):
    def test_streaming_counts_batches_and_skip(self):
        event = {
            "id": "1", "type": "WatchEvent", "created_at": "2024-01-15T12:00:00Z",
            "repo": {"id": 2, "name": "owner/repo"},
            "actor": {"id": 3, "login": "user"}, "payload": {"action": "started"},
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "2024-01-15-12.json.gz"
            with gzip.open(path, "wt", encoding="utf-8") as output:
                for line in (json.dumps(event), "{bad json", json.dumps({**event, "id": "2"})):
                    output.write(line + "\n")
            db = FakeClickHouse()
            result = importer.import_file(path, db, 3)
            self.assertEqual((result["total_rows"], result["valid_rows"],
                              result["invalid_rows"], result["inserted_rows"], result["batches"]),
                             (3, 2, 1, 2, 1))
            self.assertEqual([state for state, _ in db.states], ["STARTED", "COMPLETED"])
            self.assertEqual(db.rows[0]["payload_action"], "started")
            self.assertTrue(importer.import_file(path, db, 3)["skipped"])
            self.assertEqual(len(db.rows), 2)

    def test_event_type_filter_counts_filtered_rows(self):
        base = {"created_at": "2024-01-15T12:00:00Z", "repo": {"id": 2, "name": "owner/repo"},
                "actor": {"id": 3, "login": "user"}, "payload": {"action": "opened"}}
        lines = [json.dumps({**base, "id": "1", "type": "PullRequestEvent"}),
                 json.dumps({**base, "id": "2", "type": "WatchEvent"}),
                 json.dumps({**base, "id": "3", "type": "IssuesEvent"}),
                 json.dumps({"id": "4", "type": "IssuesEvent"}),  # selected type, but invalid
                 json.dumps({"id": "5", "type": "PushEvent"})]  # other type, invalid fields are not checked
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "2024-01-15-12.json.gz"
            with gzip.open(path, "wt", encoding="utf-8") as output:
                output.write("\n".join(lines) + "\n")
            db = FakeClickHouse()
            types = importer.parse_types("PullRequestEvent, IssuesEvent")
            result = importer.import_file(path, db, 10, types)
        self.assertEqual((result["total_rows"], result["valid_rows"], result["invalid_rows"],
                          result["filtered_rows"], result["inserted_rows"]), (5, 2, 1, 2, 2))
        self.assertEqual([row["event_id"] for row in db.rows], ["1", "3"])
        self.assertEqual(db.event_types, "IssuesEvent,PullRequestEvent")

    def test_progress_eta_ignores_skipped_hours(self):
        clock = iter([0, 30, 90]).__next__
        progress = importer.Progress(4, clock)
        progress.skipped("a.json.gz")
        self.assertIn("[2/4] b.json.gz done in 0m30s (download 0m20s, import 0m10s)", progress.done("b.json.gz", 20, 10))
        # 2 processed hours in 90s -> 45s per hour, 1 hour left.
        self.assertTrue(progress.done("c.json.gz", 40, 20).endswith("elapsed 1m30s, ETA ~0m45s"))
        self.assertEqual(importer.format_duration(4 * 3600 + 2 * 60 + 5), "4h02m")

    def test_missing_archive_hour_is_recorded_and_range_continues(self):
        event = {"id": "1", "type": "PullRequestEvent", "created_at": "2025-06-12T18:00:00Z",
                 "repo": {"id": 2, "name": "owner/repo"}, "actor": {"id": 3}}
        db = FakeClickHouse()
        with tempfile.TemporaryDirectory() as directory:
            def fake_download(hour, target):
                name = importer.hour_file_name(hour)
                if hour.hour == 17:
                    raise importer.HTTPError(name, 404, "Not Found", None, None)
                path = Path(target) / name
                with gzip.open(path, "wt", encoding="utf-8") as output:
                    output.write(json.dumps(event) + "\n")
                return path
            original = importer.ClickHouse, importer.download_hour
            importer.ClickHouse, importer.download_hour = (lambda: db), fake_download
            try:
                code = importer.main(["download-import", "2025-06-12T17:00:00Z", "2025-06-12T19:00:00Z",
                                      directory, "--delete-raw"])
            finally:
                importer.ClickHouse, importer.download_hour = original
            self.assertEqual(code, 0)
            self.assertEqual(list(Path(directory).iterdir()), [])
        self.assertEqual([state for state, _ in db.states], ["MISSING", "DOWNLOADED", "STARTED", "COMPLETED"])
        self.assertEqual(len(db.rows), 1)

    def test_parse_types_rejects_bad_input(self):
        for raw in ("", " , ", "PullRequestEvent;DROP"):
            with self.assertRaises(importer.argparse.ArgumentTypeError):
                importer.parse_types(raw)

    def test_rejects_invalid_ids_and_date(self):
        event = {
            "id": "1", "type": "PushEvent", "created_at": "2024-01-15T12:00:00Z",
            "repo": {"id": True, "name": "owner/repo"}, "actor": {"id": 3},
        }
        with self.assertRaisesRegex(ValueError, "Invalid id"):
            importer.parse_event(json.dumps(event), "sample.json.gz")
        event["repo"]["id"] = 2
        event["created_at"] = "not-a-date"
        with self.assertRaisesRegex(ValueError, "Invalid created_at"):
            importer.parse_event(json.dumps(event), "sample.json.gz")

    def test_failed_write_records_failed_status(self):
        event = {
            "id": "1", "type": "PushEvent", "created_at": "2024-01-15T12:00:00Z",
            "repo": {"id": 2, "name": "owner/repo"}, "actor": {"id": 3},
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "2024-01-15-12.json.gz"
            with gzip.open(path, "wt", encoding="utf-8") as output:
                output.write(json.dumps(event) + "\n")
            db = FakeClickHouse()
            db.write_batch = lambda rows: (_ for _ in ()).throw(OSError("write failed"))
            with self.assertRaisesRegex(OSError, "write failed"):
                importer.import_file(path, db, 1)
            self.assertEqual([state for state, _ in db.states], ["STARTED", "FAILED"])


if __name__ == "__main__":
    unittest.main()
