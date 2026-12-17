import importlib.util
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
HAS_SKLEARN = importlib.util.find_spec("sklearn") is not None


def make_row(repo: int, number: int, opened_at: str, split: str, **extra) -> dict:
    row = {"repo_id": str(repo), "number": str(number), "opened_at": opened_at, "split": split,
           "title": f"title {number}", "body": "body text", "author_association": "CONTRIBUTOR",
           "draft": "0", "commits": "1", "additions": "10", "deletions": "2", "changed_files": "1",
           "labels_at_open": "", "merged_within_14d": "0", "merged_at": "", "closed_at": "",
           "close_reason_14d": "", "label_names": ""}
    row.update(extra)
    return row


@unittest.skipUnless(HAS_SKLEARN, "scikit-learn is not installed (use the project .venv)")
class TrainGhArchiveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(HERE))
        spec = importlib.util.spec_from_file_location("train_gharchive", HERE / "train_gharchive.py")
        cls.t = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.t)

    def test_unseen_repo_design_has_no_repository_overlap(self):
        rows = [make_row(repo, n, f"2025-06-0{2 + n % 7} 12:00:00.000", "train" if n % 7 < 5 else "test")
                for repo in range(1, 60) for n in range(7)]
        train, test = self.t.designs(rows, "pr")["unseen repos"]
        self.assertTrue(train and test)
        self.assertFalse({r["repo_id"] for r in train} & {r["repo_id"] for r in test})
        self.assertTrue(all(r["split"] == "test" for r in test))

    def test_weekday_design_tests_friday_only(self):
        rows = [make_row(1, n, f"2025-06-0{day} 12:00:00.000", "train") for n, day in enumerate(range(2, 9))]
        train, test = self.t.designs(rows, "pr")["weekday"]
        self.assertEqual([r["opened_at"][:10] for r in test], ["2025-06-06"])
        self.assertEqual(max(r["opened_at"] for r in train)[:10], "2025-06-05")

    def test_outcome_columns_do_not_change_features(self):
        row = make_row(1, 1, "2025-06-02 12:00:00.000", "train")
        leaked = {**row, "merged_at": "2025-06-03", "closed_at": "2025-06-03",
                  "close_reason_14d": "completed", "label_names": "bug", "merged_within_14d": "1"}
        for task in ("pr", "closure", "labels"):
            self.assertEqual(self.t.meta(row, task), self.t.meta(leaked, task))
            self.assertEqual(self.t.text(row), self.t.text(leaked))
        self.assertEqual(self.t.meta(row, "labels"), {})


if __name__ == "__main__":
    unittest.main()
