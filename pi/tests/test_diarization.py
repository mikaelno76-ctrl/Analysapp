import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from bridge.audio import AudioHub, ToneBaseline, SR
from bridge.diarization import FaceActivity, SpeakerRegistry
from bridge.report import ReportWriter, summarize_log


class SpeakerTests(unittest.TestCase):
    def setUp(self):
        self.v = np.eye(5, dtype=np.float32)
        self.registry = SpeakerRegistry(max_guests=4)

    def test_four_guests_without_own_profile(self):
        keys = [self.registry.identify(v)[0] for v in self.v[:4]]
        self.assertEqual(keys, ["voice_1", "voice_2", "voice_3", "voice_4"])
        for i in [3, 0, 1, 2, 0, 3]:
            v = self.v[i] + self.v[4] * 0.1
            key, score, status = self.registry.identify(v)
            self.assertEqual(key, keys[i])
            self.assertEqual(status, "matched")
            self.assertGreater(score, 0.95)
        self.assertEqual(len(self.registry.guests), 4)
        self.assertEqual(self.registry.identify(self.v[4])[0], "okänd")

    def test_own_and_ambiguous_never_contaminate(self):
        self.assertEqual(self.registry.identify(self.v[0], own_score=0.9)[0], "jag")
        self.registry.identify(self.v[1])
        self.registry.identify(self.v[2])
        self.assertEqual(self.registry.identify(self.v[1] + self.v[2])[0], "okänd")
        self.assertEqual(self.registry.identify(None)[0], "okänd")
        self.assertEqual(self.registry.identify(np.zeros(5))[0], "okänd")
        self.assertEqual(self.registry.guests["voice_1"].samples, 1)
        self.assertEqual(len(self.registry.guests), 2)

    def test_links_need_repetition_and_do_not_steal(self):
        first = self.registry.identify(self.v[0])[0]
        second = self.registry.identify(self.v[1])[0]
        self.assertIsNone(self.registry.link(first, 8))
        self.assertEqual(self.registry.link(first, 8), 8)
        self.assertIsNone(self.registry.link(second, 8))
        self.assertIsNone(self.registry.link(second, 9))
        self.assertEqual(self.registry.link(second, 9), 9)
        self.assertEqual(self.registry.link(first, 10), 8)
        self.assertIsNone(self.registry.link(first, 10))
        self.assertIsNone(self.registry.guests[first].face_id)

    def test_stats_keep_unknown_in_denominator(self):
        self.registry.identify(self.v[0])
        self.registry.record("voice_1", 3, "lär in baslinje")
        self.registry.record("okänd", 1, "okänd talare")
        summary = self.registry.summary()
        self.assertEqual(summary[0]["share"], 0.75)
        self.assertEqual(summary[1]["share"], 0.25)
        self.assertNotIn("centroid", json.dumps(summary))


class FaceTests(unittest.TestCase):
    def test_clear_and_ambiguous_mouths(self):
        history = FaceActivity()
        for i in range(12):
            history.add(i / 10, {1: (0.06, 0.2), 2: (0.01, -0.3)})
        self.assertEqual(history.match(0, 1.1), 1)
        self.assertAlmostEqual(history.valence(1, 0, 1.1), 0.2)
        self.assertIsNone(history.match(4, 5))
        history = FaceActivity()
        for i in range(12):
            history.add(i / 10, {1: (0.06, None), 2: (0.055, None)})
        self.assertIsNone(history.match(0, 1.1))
        self.assertIsNone(history.valence(1, 0, 1.1))


class AudioTests(unittest.TestCase):
    def test_personal_tone_learns_individually(self):
        a, b = ToneBaseline(), ToneBaseline()
        low = dict(pitch_hz=80, pitch_var=2, energy_db=-40, rate=2)
        high = dict(pitch_hz=250, pitch_var=3, energy_db=-15, rate=6)
        for _ in range(5):
            self.assertEqual(a.describe(low, personal_only=True)["label"], "lär in baslinje")
            self.assertEqual(b.describe(high, personal_only=True)["label"], "lär in baslinje")
        self.assertEqual(a.describe(low, personal_only=True)["label"], "neutral")
        self.assertEqual(b.describe(high, personal_only=True)["label"], "neutral")

    def test_generation_and_trim(self):
        import threading
        got = []
        arrived = threading.Event()
        def callback(u):
            got.append(u)
            arrived.set()
        hub = AudioHub(callback)
        gen = hub.reset_session()
        # Numerical PCM fixture: 1.2 s above VAD floor, followed by 0.6 s silence.
        hub.feed(np.full(int(1.2 * SR), 7000, dtype="<i2").tobytes())
        hub.feed(np.zeros(int(0.6 * SR), dtype="<i2").tobytes())
        self.assertTrue(arrived.wait(2))
        u = got[0]
        self.assertEqual(u.generation, gen)
        self.assertEqual(len(u.voiced), int(1.2 * SR))
        self.assertLess(u.duration, 1.5)
        self.assertEqual(hub.reset_session(), gen + 1)
        self.assertFalse(hub.speaking)


class ReportTests(unittest.TestCase):
    def test_local_voice_summary_and_old_client(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "session.jsonl"
            rows = [{"type": "start"}, {"type": "speech", "speaker": "annan", "speaker_id": "voice_1",
                                       "speaker_label": "Röst 1", "tone": "neutral", "duration": 3},
                    {"type": "stop", "speakers": [{"id": "voice_1", "label": "Röst 1", "seconds": 3,
                     "share": 1, "utterances": 1, "face_id": 2}]}]
            p.write_text("\n".join(json.dumps(r) for r in rows))
            self.assertIn("Röst 1 · kopplad till Person 2", summarize_log(p))
            cloud = Mock()
            cloud.write_text.return_value = "Rapport"
            report = ReportWriter(SimpleNamespace(report_cloud=True), cloud).write(p)
            self.assertIn("Röst 1", report.read_text(encoding="utf-8-sig"))
            self.assertNotIn("Röst 1", cloud.write_text.call_args.args[0])
            p.write_text("\n".join(json.dumps(r) for r in rows[:2]))
            self.assertIn("Röst 1", summarize_log(p))  # interrupted session
            rows[1].pop("speaker_id")
            rows[1].pop("speaker_label")
            p.write_text("\n".join(json.dumps(r) for r in rows[:2]))
            self.assertNotIn("Röster under sessionen", summarize_log(p))


if __name__ == "__main__":
    unittest.main()
