import os
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from bridge.speech_retention import SpeechRetention, MAX_BYTES, save_session

class SpeechRetentionTest(unittest.TestCase):
    def test_disabled_and_automatic_stop(self):
        buffer = SpeechRetention()
        buffer.feed(b'\x01\x00')
        self.assertEqual(buffer.finish(True), b'')
        buffer.start(True)
        buffer.feed(b'\x02\x00')
        self.assertEqual(buffer.finish(False), b'')
        self.assertEqual(buffer.finish(True), b'')

    def test_latest_three_minutes_only(self):
        buffer = SpeechRetention()
        buffer.start(True)
        buffer.feed(b'\x01\x00' * (MAX_BYTES // 2))
        tail = b'\x02\x00' * 10
        buffer.feed(tail)
        data = buffer.finish(True)
        self.assertEqual(len(data), MAX_BYTES)
        self.assertTrue(data.endswith(tail))
        self.assertFalse(buffer.enabled)

    def test_local_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'session.jsonl'
            model = SimpleNamespace(transcribe=lambda *args, **kwargs: (
                [SimpleNamespace(start=0, end=1, text='test')], None))
            transcriber = SimpleNamespace(ready=True, language='sv', model=model)
            # Execute the background job synchronously for deterministic test.
            with patch('bridge.speech_retention.threading.Thread') as thread:
                thread.side_effect = lambda target, **kw: SimpleNamespace(start=target)
                save_session(path, b'\x01\x00' * 16000, transcriber)
            wav = path.with_suffix('.speech.wav')
            txt = path.with_suffix('.speech.txt')
            with wave.open(str(wav)) as w:
                self.assertEqual(w.getnframes(), 16000)
                self.assertEqual(w.getframerate(), 16000)
            self.assertIn('test', txt.read_text())
            self.assertEqual(os.stat(wav).st_mode & 0o777, 0o600)
            self.assertEqual(os.stat(txt).st_mode & 0o777, 0o600)

if __name__ == '__main__':
    unittest.main()
