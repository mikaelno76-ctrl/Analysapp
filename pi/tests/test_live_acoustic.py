import threading
import time
import unittest

from bridge.live_acoustic import LiveAcoustic, WINDOW_BYTES


class LiveAcousticTest(unittest.TestCase):
    def test_bounded_queue_and_result(self):
        entered, release = threading.Event(), threading.Event()

        def analyze(pcm, root, expected, threshold, hailo):
            self.assertEqual(len(pcm), WINDOW_BYTES)
            self.assertEqual(expected, 0)
            self.assertEqual(threshold, .7)
            entered.set()
            release.wait(3)
            return dict(duration=20, processing_s=1, speakers=[{}, {}],
                        overlap_seconds=2, sound_status='test', sounds=[{'label': 'Dog'}])

        worker = LiveAcoustic(analyze=analyze)
        try:
            worker.feed(bytes(WINDOW_BYTES//2))
            self.assertEqual(worker.snapshot()['partial_s'], 10)
            worker.feed(bytes(WINDOW_BYTES//2))
            self.assertTrue(entered.wait(2))
            worker.feed(bytes(WINDOW_BYTES*3))
            self.assertEqual(worker.snapshot()['dropped'], 2)
            release.set()
            deadline = time.monotonic()+3
            while worker.snapshot()['completed'] < 2 and time.monotonic() < deadline:
                time.sleep(.01)
            result = worker.snapshot()
            self.assertEqual(result['completed'], 2)
            self.assertEqual(result['latest']['speakers'], 2)
            self.assertEqual(result['latest']['sounds'], {'Dog': 1})
        finally:
            release.set()
            worker.close()
        worker.feed(bytes(WINDOW_BYTES))
        self.assertEqual(worker.snapshot()['completed'], 2)
