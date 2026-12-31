"""Bounded local audio windows alongside the camera, with no cross-window identities."""
from __future__ import annotations

import logging
import queue
import threading
import time
from pathlib import Path
from collections import Counter

from . import audio_lab, prosody_research, opensmile_research
from .audio import SR

log = logging.getLogger('pi_bridge')
WINDOW_SECONDS = 20
WINDOW_BYTES = WINDOW_SECONDS * SR * 2


class LiveAcoustic:
    def __init__(self, hailo=True, analyze=audio_lab.analyze, root=None, on_result=None, on_opensmile=None):
        self.hailo, self.analyze = hailo, analyze
        self.on_result = on_result
        self.on_opensmile = on_opensmile
        self.root = Path(root) if root else Path.home() / 'hailo-audio-test'
        self.lock = threading.Lock()
        self.jobs = queue.Queue(maxsize=1)
        self.buf = bytearray()
        self.closed = False
        self.index = self.completed = self.dropped = self.failed = 0
        self.latest = None
        self.inflight = None
        self.status_message = 'Samlar första 20 sekunderna ljud'
        threading.Thread(target=self.worker, daemon=True, name='ljudfönster').start()

    def feed(self, pcm):
        if len(pcm) % 2:
            return
        with self.lock:
            if self.closed:
                return
            self.buf.extend(pcm)
            while len(self.buf) >= WINDOW_BYTES:
                self.index += 1
                data = bytes(self.buf[:WINDOW_BYTES])
                del self.buf[:WINDOW_BYTES]
                try:
                    self.jobs.put_nowait((self.index, data))
                except queue.Full:
                    self.dropped += 1

    def worker(self):
        cache = prosody_research.PitchModelCache()
        while True:
            job = self.jobs.get()
            if job is None:
                return
            idx, pcm = job
            with self.lock:
                if self.closed:
                    return
                self.inflight = idx
                self.status_message = f'Analyserar ljudfönster {idx}'
            started = time.monotonic()
            try:
                if self.analyze is audio_lab.analyze:
                    result = self.analyze(pcm, self.root, 0, .7, self.hailo, pitch_factory=cache, include_tracks=True)
                else:
                    result = self.analyze(pcm, self.root, 0, .7, self.hailo)
                counts = Counter(s['label'] for s in result['sounds'])
                summary = {'window': idx, 'from_s': (idx-1)*WINDOW_SECONDS,
                           'duration': result['duration'], 'processing_s': result['processing_s'],
                           'speakers': len(result['speakers']), 'overlap_s': result['overlap_seconds'],
                           'sound_status': result['sound_status'], 'sounds': dict(counts.most_common(8))}
                for key in ('sherpa_threads', 'sherpa_s'):
                    if key in result:
                        summary[key] = result[key]
                detail = dict(summary)
                for key in ('segments', 'sample_rate_hz', 'expected', 'threshold', 'model_sources', 'sound_processing_s'):
                    if key in result:
                        detail[key] = result[key]
                detail['speaker_metrics'] = result['speakers']
                detail['sound_events'] = result['sounds']
                if 'prosody_diagnostics' in result:
                    d = result['prosody_diagnostics']
                    detail['prosody_diagnostics'] = d
                    # Keep high-resolution tracks in the report, not each live WS message.
                    summary['prosody_diagnostics'] = dict(d, windows=[
                        dict(w, models={n: {k: v for k, v in m.items() if k != 'f0_hz'}
                                       for n, m in w.get('models', {}).items()})
                        for w in d.get('windows', [])])
                smile = None
                if self.on_opensmile:
                    try:
                        smile = opensmile_research.analyze(pcm, (result.get('prosody_diagnostics') or {}).get('windows', []))
                    except Exception as e:
                        smile = {'status': 'error', 'error': type(e).__name__ + ': ' + str(e)[:160]}
                if smile is not None:
                    # Include ancillary processing in the total window RTF, but not its data.
                    summary['processing_s'] = detail['processing_s'] = round(time.monotonic()-started, 3)
                with self.lock:
                    if not self.closed:
                        if smile is not None:
                            self._notify_opensmile({'window': idx, 'from_s': summary['from_s'],
                                               'duration': summary['duration'], **smile})
                        if self.on_result:
                            self.on_result(detail)
                        self.latest = summary
                        self.completed += 1
                        self.inflight = None
                        self.status_message = 'Senaste färdiga ljudfönster'
            except Exception:
                log.exception('Lokalt ljudfönster misslyckades')
                with self.lock:
                    if not self.closed:
                        if self.on_opensmile:
                            self._notify_opensmile({'window': idx, 'from_s': (idx-1)*WINDOW_SECONDS,
                                               'duration': WINDOW_SECONDS, 'status': 'skipped_core_error'})
                        self.failed += 1
                        self.inflight = None
                        self.status_message = 'Ljudfönster misslyckades – kontrollera modeller och Pi-logg'

    def _notify_opensmile(self, row):
        try:
            self.on_opensmile(row)
        except Exception:
            log.exception("Separat openSMILE-logg misslyckades")

    def _snapshot_locked(self):
        return {'status': self.status_message, 'completed': self.completed, 'dropped': self.dropped,
                'pending': self.jobs.qsize(), 'inflight': self.inflight, 'failed': self.failed,
                'partial_s': round(len(self.buf)/(SR*2), 1), 'latest': self.latest}

    def snapshot(self):
        with self.lock:
            return self._snapshot_locked()

    def close(self):
        with self.lock:
            final = self._snapshot_locked()
            self.closed = True
            self.buf.clear()
            while True:
                try: self.jobs.get_nowait()
                except queue.Empty: break
            self.jobs.put_nowait(None)
            return final
