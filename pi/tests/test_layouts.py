import json
import tempfile
import unittest
from unittest.mock import Mock
from pathlib import Path
from types import SimpleNamespace

from bridge.layouts import RoomLayout, mode_for, HEADING
from bridge.config import Config
from bridge.recorder import SessionRecorder
from bridge.report import ReportWriter, summarize_log


def payload(n=1):
    return {"name": "Mitt rum", "camera": [.5,.2], "microphone": [.6,.2],
            "own": [.2,.7], "guests": [[.7,.7]]*n,
            "camera_heading": 180, "camera_fov": 110, "microphone_kind": "array"}


class LayoutTests(unittest.TestCase):
    def test_selects_existing_analysis_modes(self):
        for guests, mode in [(0,"dialog"), (1,"dialog"), (2,"sittande_grupp"),
                             (11,"sittande_grupp"), (12,"stor_grupp"), (15,"stor_grupp")]:
            p = RoomLayout.parse(payload(guests))
            self.assertEqual(p.mode, mode)
            self.assertEqual(p.count, guests+1)
            self.assertEqual(p.summary()["expected_people"], guests+1)

    def test_rejects_bad_metadata(self):
        for bad in [{"name": " "}, {"name": "A\nB"}, {"name": "x"*41},
                    {"camera": [2,.5]}, {"own": [float("nan"), 0]}, {"microphone": [True,.5]},
                    {"camera_heading": -1}, {"camera_fov": 181},
                    {"microphone_kind": "invalid"}, {"guests": [[]]}, {"guests": [[0,0]]*16}]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                RoomLayout.parse(dict(payload(), **bad))

    def test_report_and_cloud_boundary(self):
        p = RoomLayout.parse(payload(4))
        with tempfile.TemporaryDirectory() as d:
            recorder = SessionRecorder(Config(logs_dir=d))
            recorder.start(p.mode, "usb_cam", "dev", layout=p.summary())
            path = recorder.path
            recorder.stop()
            row = json.loads(path.read_text().splitlines()[0])
            self.assertEqual(row["layout"]["name"], "Mitt rum")
            self.assertNotIn("guests", row["layout"])
            self.assertNotIn("own", row["layout"])
            digest = summarize_log(path)
            self.assertIn(HEADING, digest)
            self.assertIn("5 planerade platser", digest)
            self.assertIn("Mikrofonarray", digest)
            cloud = Mock()
            cloud.write_text.return_value = "Sammandrag"
            ReportWriter(SimpleNamespace(report_cloud=True), cloud).write(path)
            self.assertNotIn("Mitt rum", cloud.write_text.call_args.args[0])
            recorder.start("dialog","usb_cam","dev")
            recorder.record({"people_count": 1})
            recorder.stop()
            self.assertNotIn(HEADING, summarize_log(recorder.path))
