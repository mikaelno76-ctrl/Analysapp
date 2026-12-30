"""Bounded local audio windows alongside the camera, with no cross-window identities."""
from __future__ import annotations

import logging
import queue
import threading
from pathlib import Path
from collections import Counter

from . import audio_lab, prosody_research
from .audio import SR

log = logging.getLogger('pi_bridge')
WINDOW_SECONDS = 20
WINDOW_BYTES = WINDOW_SECONDS * SR * 2


class LiveAcoustic:
    def __init__(self, hailo=True, analyze=audio_lab.analyze, root=None):
        self.hailo, self.analyze = hailo, analyze
        self.root = Path(root) if root else Path.home() / 'hailo-audio-test'
        self.lock = threading.Lock()
        self.jobs = queue.Queue(maxsize=1)
        self.buf = bytearray()
        self.closed = False
        self.index = self.completed = self.dropped = self.failed = 0
        self.latest = None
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
                self.status_message = f'Analyserar ljudfönster {idx}'
            try:
                if self.analyze is audio_lab.analyze:
                    result = self.analyze(pcm, self.root, 0, .7, self.hailo, pitch_factory=cache)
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
                if 'prosody_diagnostics' in result:
                    summary['prosody_diagnostics'] = result['prosody_diagnostics']
                with self.lock:
                    if not self.closed:
                        self.latest = summary
                        self.completed += 1
                        self.status_message = 'Senaste färdiga ljudfönster'
            except Exception:
                log.exception('Lokalt ljudfönster misslyckades')
                with self.lock:
                    if not self.closed:
                        self.failed += 1
                        self.status_message = 'Ljudfönster misslyckades – kontrollera modeller och Pi-logg'

    def snapshot(self):
        with self.lock:
            return {'status': self.status_message, 'completed': self.completed, 'dropped': self.dropped,
                    'pending': self.jobs.qsize(), 'failed': self.failed, 'partial_s': round(len(self.buf)/(SR*2), 1), 'latest': self.latest}

    def close(self):
        with self.lock:
            self.closed = True
            self.buf.clear()
            while True:
                try: self.jobs.get_nowait()
                except queue.Empty: break
            self.jobs.put_nowait(None)
