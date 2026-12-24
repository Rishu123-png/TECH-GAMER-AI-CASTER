"""S6: recorded-match evaluation framework on scripted manifests.

These numbers describe the scripted fixture ONLY — real-footage
accuracy remains unmeasured until labelled recordings exist.
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from tech_gamer_caster.cli import main as cli_main
from tech_gamer_caster.evaluation import evaluate_manifest, format_report

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "sample_manifest.json")


def load_fixture():
    with open(FIXTURE, encoding="utf-8") as fh:
        return json.load(fh)


class TestEvaluateSample(unittest.TestCase):
    def setUp(self):
        self.report = evaluate_manifest(load_fixture())

    def test_known_events_detected_no_false_names(self):
        r = self.report
        self.assertEqual(r["kind"], "scripted")
        self.assertEqual(r["false_name_violations"], [])
        self.assertEqual(r["overall"]["fp"], 0)
        self.assertEqual(r["overall"]["tp"], 3)       # knock + elim + match_end
        self.assertEqual(r["overall"]["precision"], 1.0)
        self.assertEqual(r["overall"]["recall"], 1.0)
        self.assertTrue(r["passed"])

    def test_per_type_and_latency_present(self):
        r = self.report
        self.assertEqual(r["per_type"]["KNOCK_DOWN"]["recall"], 1.0)
        self.assertEqual(r["per_type"]["CONFIRMED_ELIMINATION"]["tp"], 1)
        self.assertEqual(r["latency"]["matched"], 3)
        self.assertIsNotNone(r["latency"]["median_sec"])
        # Elimination needed a 2nd sighting → positive latency vs frame-3 GT.
        self.assertGreaterEqual(r["latency"]["median_sec"], 0.0)

    def test_report_format_mentions_scripted(self):
        text = format_report(self.report)
        self.assertIn("scripted", text)
        self.assertIn("PASS", text)


class TestMissAndFalsePositiveAccounting(unittest.TestCase):
    def test_miss_when_event_shown_once_at_mid_confidence(self):
        manifest = load_fixture()
        # Keep only ONE sighting of the elimination (needs two at 0.70)
        # by blanking frames 4-5 words; GT still expects it → miss.
        for idx in (4, 5):
            manifest["frames"][idx]["words"] = []
        report = evaluate_manifest(manifest)
        self.assertEqual(report["per_type"]["CONFIRMED_ELIMINATION"]["fn"], 1)
        self.assertEqual(report["per_type"]["CONFIRMED_ELIMINATION"]["recall"], 0.0)
        self.assertTrue(any(m["type"] == "CONFIRMED_ELIMINATION"
                            for m in report["misses"]))
        self.assertFalse(report["passed"])   # recall gate fails overall too if low

    def test_unexpected_named_event_counts_as_fp_and_violation(self):
        manifest = load_fixture()
        # A confident invented pair the GT never mentions → FP + violation.
        manifest["frames"][6]["words"] = [
            {"t": "GhostX", "c": 0.95, "b": [305, 12, 339, 24]},
            {"t": "—", "c": 0.95, "b": [347, 12, 381, 24]},
            {"t": "PhantomZ", "c": 0.95, "b": [389, 12, 423, 24]},
        ]
        report = evaluate_manifest(manifest)
        self.assertGreaterEqual(report["overall"]["fp"], 1)
        self.assertGreaterEqual(len(report["false_name_violations"]), 1)
        self.assertFalse(report["passed"])


class TestCliEval(unittest.TestCase):
    def test_cli_exit_zero_on_pass_and_writes_json(self):
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "report.json")
            rc = cli_main(["eval", "--manifest", FIXTURE, "--json-out", out])
            self.assertEqual(rc, 0)
            with open(out, encoding="utf-8") as fh:
                report = json.load(fh)
            self.assertEqual(report["name"], "scripted-sample-match")
            self.assertTrue(report["passed"])

    def test_cli_exit_two_on_missing_manifest(self):
        rc = cli_main(["eval", "--manifest", "/nonexistent/nope.json"])
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
