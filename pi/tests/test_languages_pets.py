import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from bridge.config import Config
from bridge.conversation import parse, section as conversation_section
from bridge.languages import LanguageTracker, section as language_section
from bridge.pets import detections, compare, section as pet_section
from bridge.recorder import SessionRecorder
from bridge.report import ReportWriter, summarize_log
from bridge.speech import Transcriber


class LanguagesPetsTests(unittest.TestCase):
    def test_auto_original_language(self):
        with patch("bridge.speech.threading.Thread"):
            t = Transcriber("base", language="auto")
        t.model = Mock()
        t.model.transcribe.return_value = ([SimpleNamespace(text="Привет мир", avg_logprob=-.2, no_speech_prob=.01)],
                                             SimpleNamespace(language="ru", language_probability=.95))
        result = t.transcribe_with_language(np.zeros(32000))
        self.assertEqual(result.language, "ru")
        self.assertEqual(result.text, "Привет мир")
        self.assertIsNone(t.model.transcribe.call_args.kwargs["language"])
        self.assertTrue(result.automatic)
        t.language = "sv"
        self.assertIsNone(t.transcribe_with_language(np.zeros(100)).probability)

    def test_language_switch_requires_two_clear_turns(self):
        tracker = LanguageTracker()
        tracker.observe("sv", .95, 4)
        tracker.observe("sv", .9, 3)
        self.assertNotIn("language_switch", tracker.observe("ru", .91, 4))
        self.assertEqual(tracker.observe("ru", .91, 1), {})
        self.assertNotIn("language_switch", tracker.observe("ru", .91, 4))
        result = tracker.observe("ru", .95, 4)
        self.assertEqual(result["language_switch"], ["sv", "ru"])
        text = " ".join(language_section([dict(result, language_auto=True)]))
        self.assertIn("ryska", text)
        self.assertIn("svenska → ryska", text)

    def test_conversation_categories_only(self):
        raw = json.dumps({"turns": [{"id": 1, "move": "other", "style": "neutral",
                                    "target": "peer", "reply": None, "access": "translate",
                                    "text":"private"}]})
        tags = parse(raw, [{"id":1}], [1])
        self.assertNotIn("private", str(tags))
        text = " ".join(conversation_section([{"turn":1,"elapsed":1}], {"tags":{"1":tags[1]}}, False))
        self.assertIn("Översättning efterfrågades", text)
        self.assertNotIn("hålla någon utanför", text)

    def test_pet_detections_and_apparent_movement(self):
        a = detections([[0, 8, .91, .1, .1, .4, .4],
                        [0, 15, .99, .1, .1, .4, .4],
                        [0, 12, .4, .1, .1, .4, .4],
                        [0, 12, .9, float("nan"), .1, .4, .4]])
        self.assertEqual([x["species"] for x in a], ["katt"])
        b = detections([[0, 8, .92, .3, .1, .6, .4]])
        self.assertEqual(compare(a, b), ["katt"])
        self.assertEqual(compare(a*2, b), [])
        self.assertEqual(compare(a, []), [])
        self.assertIn("1/1", " ".join(pet_section([{"counts":{"katt":1}, "people":2, "changed":["katt"]}])))

    def test_report_and_cloud_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder = SessionRecorder(Config(logs_dir=tmp))
            recorder.start("dialog","usb_cam","device", pets=True)
            recorder.utterance({"type":"pet_sample","counts":{"hund":1},"people":1,"changed":[]})
            recorder.utterance({"type":"speech","language_auto":True,"language":"ru"})
            recorder.stop()
            digest = summarize_log(recorder.path)
            self.assertIn("Hund syntes", digest)
            self.assertIn("ryska", digest)
            cloud = Mock()
            cloud.write_text.return_value = "Sammandrag"
            ReportWriter(SimpleNamespace(report_cloud=True), cloud).write(recorder.path)
            prompt = cloud.write_text.call_args.args[0]
            self.assertNotIn("Husdjur", prompt)
            self.assertNotIn("ryska", prompt)
