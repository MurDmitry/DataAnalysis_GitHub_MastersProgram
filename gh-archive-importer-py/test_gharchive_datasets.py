import importlib.util
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
spec = importlib.util.spec_from_file_location("build_gharchive_datasets", HERE / "build_gharchive_datasets.py")
datasets = importlib.util.module_from_spec(spec)
spec.loader.exec_module(datasets)


class LabelMappingTest(unittest.TestCase):
    def test_normalizes_common_label_spellings(self):
        cases = {
            "Bug": "bug", "type: bug": "bug", "kind/bug": "bug", "type/bug": "bug", "c-bug": "bug",
            "\U0001f41b Bug": "bug", "bug :bug:": "bug", "0.kind: bug": "bug", "[type] bug": "bug",
            "feature-request": "feature request", ":sparkles: feature": "feature",
            "Type: Enhancement": "enhancement",
        }
        for raw, expected in cases.items():
            self.assertEqual(datasets.normalize_label(raw), expected, raw)

    def test_short_prefixes_need_a_separator(self):
        self.assertEqual(datasets.normalize_label("test"), "test")
        self.assertEqual(datasets.normalize_label("critical"), "critical")

    def test_map_labels_requires_exactly_one_class(self):
        self.assertEqual(datasets.map_labels(["bug", "priority:major"]), "bug")
        self.assertEqual(datasets.map_labels(["enhancement"]), "feature")
        self.assertIsNone(datasets.map_labels(["bug", "feature request"]))
        self.assertIsNone(datasets.map_labels(["debug", "bugsnag", "documentation"]))


class SamplingTest(unittest.TestCase):
    def test_cap_per_repo_is_stable_and_limited(self):
        records = [{"repo_id": str(repo), "number": str(n), "opened_at": f"2025-06-0{2 + n % 5}"}
                   for repo in (1, 2) for n in range(10)]
        first = datasets.cap_per_repo(records, 3)
        self.assertEqual(sorted(r["repo_id"] for r in first), ["1"] * 3 + ["2"] * 3)
        self.assertEqual(first, datasets.cap_per_repo(list(reversed(records)), 3))
        self.assertEqual(first, sorted(first, key=lambda r: (r["opened_at"], int(r["repo_id"]), int(r["number"]))))

    def test_split_is_chronological(self):
        self.assertEqual(datasets.split_for("2025-06-06 23:59:59.000", "2025-06-07"), "train")
        self.assertEqual(datasets.split_for("2025-06-07 00:00:00.000", "2025-06-07"), "test")


if __name__ == "__main__":
    unittest.main()
