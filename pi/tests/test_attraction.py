import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from bridge.attraction import positive_expression
from bridge.config import Config
from bridge.recorder import SessionRecorder
from bridge.report import EXPERIMENT_HEADING, ReportWriter, summarize_log


class AttractionTest(unittest.TestCase):
    def setUp(self):
        self.person = dict(id=1, is_me=False, uncertain=False, valence=0.4,
                           dominant="glad", confidence=0.8)

    def test_expression_index(self):
        self.assertEqual(positive_expression(self.person)["score"], 0.55)
        self.assertEqual(positive_expression(dict(self.person, dominant="neutral"))["score"], 0.3)
        self.assertEqual(positive_expression(dict(self.person, valence=0))["score"], 0.25)
        self.assertEqual(positive_expression(dict(self.person, valence=0, dominant="neutral"))["score"], 0)

    def test_skip_missing_self_and_uncertain(self):
        for p in (dict(self.person, is_me=True), dict(self.person, id=0),
                  dict(self.person, uncertain=True), dict(self.person, valence=None),
                  dict(self.person, valence=float("nan")), {"id": 2}):
            self.assertIsNone(positive_expression(p))

    def test_opt_in_records_and_reports_locally(self):
        with tempfile.TemporaryDirectory() as directory:
            recorder = SessionRecorder(Config(logs_dir=directory, log_every_s=0))
            signal = positive_expression(self.person)
            result = {"people_count": 1, "persons": [dict(self.person, attraction=signal)]}
            recorder.start("dialog", "usb_cam", "/dev/test", attraction=True)
            active_path = recorder.path
            for _ in range(5):
                recorder.record(result)
            recorder.stop()
            rows = [json.loads(line) for line in active_path.read_text().splitlines()]
            self.assertTrue(rows[0]["attraction"])
            self.assertEqual(rows[1]["attraction"][0][1]["score"], 0.55)
            digest = summarize_log(active_path)
            self.assertIn(EXPERIMENT_HEADING, digest)
            self.assertIn("5 loggade observationer", digest)
            cloud = Mock()
            cloud.write_text.return_value = "Molnrapport."
            report = ReportWriter(SimpleNamespace(report_cloud=True), cloud).write(active_path)
            self.assertIn(EXPERIMENT_HEADING, report.read_text(encoding="utf-8-sig"))
            self.assertNotIn(EXPERIMENT_HEADING, cloud.write_text.call_args.args[0])
            self.assertNotIn("medelindex", cloud.write_text.call_args.args[0])
            recorder.start("dialog", "usb_cam", "/dev/test")  # old/default client
            off_path = recorder.path
            recorder.record(result)  # even if a stale result contains a signal
            recorder.stop()
            self.assertNotEqual(active_path, off_path)
            rows = [json.loads(line) for line in off_path.read_text().splitlines()]
            self.assertFalse(rows[0]["attraction"])
            self.assertNotIn("attraction", rows[1])
            self.assertNotIn(EXPERIMENT_HEADING, summarize_log(off_path))

    def test_old_log_and_no_data(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / "old.jsonl"
            p.write_text('{"type":"start"}\n{"t":"12:00:00","n":1}\n')
            self.assertNotIn(EXPERIMENT_HEADING, summarize_log(p))
            p.write_text('{"type":"start","attraction":true}\n')
            self.assertIn("Inget tillförlitligt", summarize_log(p))


if __name__ == "__main__":
    unittest.main()
