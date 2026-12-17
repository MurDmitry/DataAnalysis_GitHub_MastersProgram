import importlib.util
import unittest
from pathlib import Path


spec = importlib.util.spec_from_file_location("build_sarp_dataset", Path(__file__).with_name("build_sarp_dataset.py"))
collector = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collector)


class LabelSelectionTest(unittest.TestCase):
    def test_only_unambiguous_issues_receive_a_label(self):
        issue = {"title": "Example", "labels": [{"name": "Bug"}]}
        self.assertEqual(collector.classify_issue(issue), "bug")
        issue["labels"].append({"name": "feature-request"})
        self.assertIsNone(collector.classify_issue(issue))
        issue["labels"] = [{"name": "feature-request"}]
        issue["pull_request"] = {"url": "https://example.com"}
        self.assertIsNone(collector.classify_issue(issue))


if __name__ == "__main__":
    unittest.main()
