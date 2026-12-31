import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from bridge import opensmile_research as smile
from bridge.config import Config
from bridge.live_acoustic import LiveAcoustic, WINDOW_BYTES
from bridge.recorder import SessionRecorder


class OpenSmileTest(unittest.TestCase):
    def test_child_result_and_missing(self):
        w = {'from_s': 1., 'to_s': 3., 'speaker': 2, 'models': {'rmvpe': 1}}
        selection = {k: w[k] for k in ('from_s', 'to_s', 'speaker')}
        child = Mock(stdout=json.dumps({'version': 'test', 'setup_s': .01,
            'windows': [dict(selection, status='ok', features={str(i): i for i in range(88)})]}))
        with patch.object(smile, 'PYTHON') as exe, patch.object(smile.subprocess, 'run', return_value=child) as run:
            exe.is_file.return_value = True
            r = smile.analyze(b'\x00\x00', [w])
            self.assertEqual(r['status'], 'ok')
            self.assertEqual(len(r['windows'][0]['features']), 88)
            self.assertEqual(r['selected_windows'], [selection])
            self.assertEqual(run.call_args.kwargs['input'], b'\x00\x00')
            exe.is_file.return_value = False
            self.assertEqual(smile.analyze(b'', [w])['status'], 'error')
            run.reset_mock()
            self.assertEqual(smile.analyze(b'', [])['status'], 'no_eligible_windows')
            run.assert_not_called()

    def test_sidecar_only_local_and_enabled(self):
        with tempfile.TemporaryDirectory() as d:
            rec = SessionRecorder(Config(logs_dir=d, opensmile_research=True))
            rec.start('dialog','off','off',local_test=True)
            row = {'window': 1, 'source': 'openSMILE', 'features': {'loudness': 0.3}}
            rec.opensmile_window(row)
            rec.opensmile_window(row)
            rec.stop()
            item = rec.sessions()[0]
            rows = [json.loads(x) for x in (Path(d)/item['opensmile_file']).read_text().splitlines()]
            self.assertEqual([r['type'] for r in rows], ['start','window','stop'])
            self.assertEqual(rows[1]['features'], row['features'])
            self.assertEqual(rows[2]['written_windows'], 1)
            self.assertNotIn('loudness', rec.path.read_text())
            self.assertEqual(len(rec.sessions()), 1)
            rec.start('dialog','usb_cam','cam',local_test=False)
            rec.opensmile_window(row)
            rec.stop()
            self.assertFalse(rec.path.with_suffix('.opensmile.ndjson').exists())
            rec.cfg.opensmile_research = False
            rec.start('dialog','off','off',local_test=True)
            rec.stop()
            self.assertFalse(rec.path.with_suffix('.opensmile.ndjson').exists())

    def test_worker_separate_callback_and_core_survives_smile_failure(self):
        main, separate = [], []
        w = {'from_s': 1., 'to_s': 3., 'speaker': 1}
        def analyze(*args):
            return dict(duration=20, processing_s=1, speakers=[], overlap_seconds=0,
                        sound_status='test', sounds=[], prosody_diagnostics={'windows':[w]})
        with patch.object(smile, 'analyze', side_effect=RuntimeError('test error')) as extract:
            live = LiveAcoustic(analyze=analyze, on_result=main.append, on_opensmile=separate.append)
            try:
                live.feed(bytes(WINDOW_BYTES))
                deadline = time.monotonic()+3
                while not live.snapshot()['completed'] and time.monotonic()<deadline:
                    time.sleep(.01)
                self.assertEqual(len(main), 1)
                self.assertEqual(separate[0]['status'], 'error')
                self.assertEqual(separate[0]['window'], 1)
                self.assertNotIn('opensmile', main[0])
                self.assertEqual(extract.call_args.args[1], [w])
            finally:
                live.close()
