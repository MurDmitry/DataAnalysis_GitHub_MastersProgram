import importlib.util
import unittest
from datetime import datetime, timezone
from pathlib import Path


spec = importlib.util.spec_from_file_location("build_sarp_lifecycle", Path(__file__).with_name("build_sarp_lifecycle.py"))
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class OutcomeRulesTest(unittest.TestCase):
    def test_pr_horizon_requires_complete_follow_up(self):
        collected = datetime(2026, 12, 13, tzinfo=timezone.utc)
        pr = {"created_at": "2026-12-01T00:00:00Z", "merged_at": None}
        self.assertIsNone(builder.pr_label(pr, collected, 14))
        pr["created_at"] = "2026-11-01T00:00:00Z"
        pr["merged_at"] = "2026-11-10T00:00:00Z"
        self.assertEqual(builder.pr_label(pr, collected, 14), 1)
        pr["merged_at"] = "2026-11-20T00:00:00Z"
        self.assertEqual(builder.pr_label(pr, collected, 14), 0)

    def test_issue_duration_uses_only_closed_issues(self):
        issue = {"created_at": "2026-06-01T00:00:00Z", "closed_at": None}
        self.assertIsNone(builder.issue_duration(issue))
        issue["closed_at"] = "2026-06-03T12:00:00Z"
        self.assertEqual(builder.issue_duration(issue), 2.5)
        issue["pull_request"] = {"url": "https://example.com"}
        self.assertIsNone(builder.issue_duration(issue))


if __name__ == "__main__":
    unittest.main()
