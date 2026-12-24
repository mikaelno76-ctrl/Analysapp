import json
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from bridge.conversation import Conversation, HEADING, MAX_CALLS, parse, section
from bridge.config import Config
from bridge.recorder import SessionRecorder
from bridge.report import ReportWriter, summarize_log


def tag(i, move="follow", style="warm", target="peer"):
    return dict(id=i, move=move, style=style, target=target, reply=i-1)


def answer(prompt):
    request = json.loads(prompt.splitlines()[-1])
    return json.dumps({"turns": [tag(i) for i in request["ids"]]})


def speech(i):
    return dict(type="speech", turn=i, elapsed=10*i, tone="lugn", tone_baseline_n=7,
                speaker_status="matched", speaker_label="Du" if i % 2 else "Röst 1",
                speaker_id="jag" if i % 2 else "voice_1", linked_valence=.45)


class ConversationTest(unittest.TestCase):
    def setUp(self):
        self.cloud = Mock(cfg=SimpleNamespace(cloud_min_interval_s=10))
        self.cloud.ask_context.side_effect = answer
        self.cloud.write_text.return_value = "Rapport"

    def test_strict_output_and_references(self):
        self.assertEqual(parse("broken", [], []), {})
        raw = json.dumps({"turns": [tag(2, style="free prose"), tag(9), tag(True),
                                     dict(tag(3), reply=4, quote="secret"), tag(1)]})
        result = parse(raw, [{"id": i} for i in range(1, 5)], [2, 3])
        self.assertEqual(list(result), [3])
        self.assertIsNone(result[3]["reply"])
        self.assertNotIn("secret", str(result))

    @patch("bridge.conversation.time.monotonic", return_value=200)
    def test_window_masking_and_throttle(self, clock):
        c = Conversation(self.cloud)
        c.add("obsolete", "okänd", 18)
        c.add("Mitt nummer 070-123 45 67", "voice_1", 199)
        c.add("x@example.org", "jag", 200)
        c.tick()
        c.worker.join()
        prompt = self.cloud.ask_context.call_args.args[0]
        self.assertNotIn("obsolete", prompt)
        self.assertNotIn("070", prompt)
        self.assertNotIn("example.org", prompt)
        self.assertIn("voice_1", prompt)
        c.add("ny replik", "jag", 201)
        clock.return_value = 205
        c.tick()
        self.assertEqual(c.calls, 1)
        clock.return_value = 221
        c.tick()
        c.worker.join()
        self.assertEqual(c.calls, 2)
        clock.return_value = 382
        c.tick()
        self.assertFalse(c.buffer)
        c.close()
        self.assertEqual(len(c.finish()["tags"]), 3)

    def test_reserve_last_batch_and_bound_input(self):
        c = Conversation(self.cloud)
        c.calls = MAX_CALLS - 1
        for i in range(60):
            c.add("X"*500, "jag", time.monotonic())
        self.assertEqual(len(c.buffer), 24)
        c.tick()
        self.cloud.ask_context.assert_not_called()
        c.close()
        result = c.finish()
        self.assertEqual(result["batches"], MAX_CALLS)
        self.assertIn(60, result["tags"])
        request = json.loads(self.cloud.ask_context.call_args.args[0].splitlines()[-1])
        self.assertLessEqual(sum(len(x["text"]) for x in request["dialog"]), 3000)
        self.assertFalse(c.buffer)

    def test_three_phases_and_reciprocity(self):
        turns = [speech(i) for i in range(1, 7)]
        tags = {str(i): tag(i) for i in range(1, 7)}
        tags["5"] = tag(5, "invite", target="topic")
        tags["6"] = tag(6, "boundary", "playful")
        text = "\n".join(section(turns, {"tags": tags}, True))
        for word in ("Början", "Mitten", "Slutet", "båda riktningarna", "Avböjanden",
                     "avböjande eller gräns · lekfullt · röstläge lugn · ansiktsvalens positiv"):
            self.assertIn(word, text)
        self.assertNotIn("Inbjudningar", text)
        for t in turns:
            t.update(speaker_status="ambiguous")
        text = "\n".join(section(turns, {"tags": tags}, True))
        self.assertNotIn("båda riktningarna", text)
        self.assertNotIn("ansiktsvalens", text)
        self.assertNotIn("Samtalsintresse", "\n".join(section(turns, {"tags": tags}, False)))

    def test_change_in_language_requires_same_voice_and_repeated_observations(self):
        turns = [speech(i) for i in range(1, 13)]
        tags = {str(i): tag(i, style=("formal", "warm", "playful")[(i-1)//4]) for i in range(1, 13)}
        text = "\n".join(section(turns, {"tags": tags}, False))
        self.assertIn("formellt i början, varmt i mitten och lekfullt i slutet", text)
        for t in turns[-4:]:
            t.update(speaker_status="ambiguous")
        self.assertNotIn("vanligaste språkbruket", "\n".join(section(turns, {"tags": tags}, False)))

    def test_short_session_and_failed_call(self):
        c = Conversation(self.cloud)
        c.add("hemlig", "jag", time.monotonic())
        c.close()
        self.cloud.ask_context.side_effect = RuntimeError("hemlig")
        self.assertEqual(c.finish()["tags"], {})
        self.assertNotIn("hemlig", c.status())
        text = "\n".join(section([speech(1)], {"tags": {"1": tag(1)}}, False))
        self.assertIn("För kort", text)
        self.assertNotIn("Början", text)

    def test_delayed_reply_and_final_batch_stay_in_original_log(self):
        wait = threading.Event()
        def delayed(prompt):
            wait.wait(3)
            return answer(prompt)
        self.cloud.ask_context.side_effect = delayed
        with tempfile.TemporaryDirectory() as directory:
            cfg = Config(logs_dir=directory)
            recorder = SessionRecorder(cfg)
            recorder.start("dialog", "usb_cam", "dev", conversation=True)
            original = recorder.path
            c = Conversation(self.cloud)
            for i in (1, 2, 3):
                info = c.add(f"hemlig {i}", "jag", time.monotonic())
                recorder.utterance(dict(speech(i), **info))
                if i == 2:
                    c.tick()
            c.close()
            recorder.stop()
            writer = ReportWriter(cfg, self.cloud)
            writer.write_later(original, c)
            self.assertTrue(writer.pending(original))
            recorder.start("dialog", "usb_cam", "dev")
            recorder.stop()
            wait.set()
            for _ in range(300):
                if not writer.pending(original):
                    break
                time.sleep(.01)
            self.assertFalse(writer.pending(original))
            self.assertEqual(self.cloud.ask_context.call_count, 2)
            self.assertNotIn("hemlig", original.read_text())
            self.assertIn("3 av 3", summarize_log(original))
            self.assertNotIn(HEADING, self.cloud.write_text.call_args.args[0])
            self.assertNotIn('"tags"', recorder.path.read_text())
            self.assertTrue(original.with_suffix(".rapport.txt").exists())
