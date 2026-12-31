import json
import tempfile
import unittest
from pathlib import Path

from bridge.diagnostics import Sampler, section
from bridge.report import summarize_log


class DiagnosticsTest(unittest.TestCase):
    def test_no_camera(self):
        sample = Sampler().sample(0, None, 2)
        self.assertFalse(sample["frame_present"])
        self.assertIsNone(sample["dark_frame"])

    def test_weighted_agreement(self):
        def window(n, pct):
            return {"processing_s": 12, "duration": 20, "prosody_diagnostics": {
                "sampled_seconds": 2, "windows": [{"agreement": {"a/b": {
                    "both_voiced": n, "within_50_cents_pct": pct,
                    "shared_frames": n, "voicing_agree_pct": 100}}}]}}
        result = "\n".join(section([], [window(10, 0), window(90, 100)], {"live_acoustic": {"completed": 3}}))
        self.assertIn("90.0 % inom 50 cent (n=100)", result)
        self.assertIn("1 färdiga ljudfönster saknas", result)
        self.assertIn("median 0.600", result)

    def test_empty_local_report(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"session.jsonl"
            p.write_text(json.dumps({"type":"start","local_test":True})+"\n")
            self.assertIn("Diagnostik", summarize_log(p))

    def test_unvoiced_agreement_not_fake(self):
        result = "\n".join(section([], [{"prosody_diagnostics":{"windows":[{"agreement":{"a/b":{"both_voiced":0,"within_50_cents_pct":None,"shared_frames":100,"voicing_agree_pct":100}}}]}}], {}))
        self.assertIn("saknas inom 50 cent (n=0)", result)
