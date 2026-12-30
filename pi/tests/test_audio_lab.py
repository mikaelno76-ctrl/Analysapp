import unittest
import numpy as np
from bridge.audio_lab import parse_segments, exclusive_metrics, log_mel, analyze, sherpa_threads
from pathlib import Path

class AudioLabTest(unittest.TestCase):
    def test_segments_and_overlap(self):
        segments = parse_segments('noise\n0.0 -- 2.0 speaker_00\n1.0 -- 3.0 speaker_01\n', 3)
        rows, overlap = exclusive_metrics(segments, np.zeros(48000, np.float32))
        self.assertEqual(overlap, 1)
        self.assertEqual([r['exclusive_seconds'] for r in rows], [1,1])
    def test_mel(self):
        f = log_mel(np.zeros(16000, np.float32))
        self.assertEqual(f.shape[1], 64)
        self.assertTrue(np.isfinite(f).all())
        self.assertTrue(np.allclose(f, np.log(.001)))
    def test_reject_short(self):
        with self.assertRaises(ValueError):
            analyze(b'12', Path('/nothing'))

    def test_threads(self):
        from unittest.mock import patch
        with patch('bridge.audio_lab.os.cpu_count',return_value=4):
            self.assertEqual(sherpa_threads(3),3)
            with self.assertRaises(ValueError):
                sherpa_threads(5)
            with patch.dict('os.environ',{'PROSODY_SHERPA_THREADS':'2'}):
                self.assertEqual(sherpa_threads(),2)
        with patch('bridge.audio_lab.os.cpu_count',return_value=2):
            self.assertEqual(sherpa_threads(4),2)
