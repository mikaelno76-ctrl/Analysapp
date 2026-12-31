"""Explicit, foreground-only acoustic experiment. No identity, camera or cloud calls.
Raw PCM is held in memory and a private temporary directory only for the CLI.
"""
from __future__ import annotations

import csv
import logging
import os
import re
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path

import numpy as np

from .audio import SR, prosody
from . import prosody_research

log = logging.getLogger('pi_bridge')
MAX_SECONDS = 120
MAX_BYTES = MAX_SECONDS * SR * 2
SEGMENT = re.compile(r'^\s*(\d+(?:\.\d+)?)\s*--\s*(\d+(?:\.\d+)?)\s+speaker_(\d+)\s*$')
LAB_LOCK = threading.Lock()


def parse_segments(output: str, duration: float) -> list[dict]:
    segments = []
    for line in output.splitlines():
        match = SEGMENT.match(line)
        if match:
            a, b = map(float, match.group(1, 2))
            a, b = max(0., a), min(duration, b)
            if b > a:
                segments.append({'start': a, 'end': b, 'speaker': int(match.group(3)) + 1})
    return sorted(segments, key=lambda x: (x['start'], x['end'], x['speaker']))


def exclusive_metrics(segments, x):
    """Only measure acoustic features on non-overlapping intervals; not emotions."""
    points = sorted({t for s in segments for t in (s['start'], s['end'])})
    overlap = 0.0
    single = {}
    for a, b in zip(points, points[1:]):
        active = {s['speaker'] for s in segments if s['start'] < b and s['end'] > a}
        if len(active) > 1:
            overlap += b - a
        elif len(active) == 1:
            single.setdefault(next(iter(active)), []).append((a, b))
    result = []
    for speaker in sorted({s['speaker'] for s in segments}):
        intervals = single.get(speaker, [])
        seconds = sum(b-a for a,b in intervals)
        rows = [prosody(x[int(a*SR):int(b*SR)]) for a,b in intervals if b-a >= .5]
        metrics = {}
        for k in ('pitch_hz', 'pitch_var', 'energy_db', 'rate'):
            vals = [r[k] for r in rows if r.get(k) is not None]
            metrics[k] = round(float(np.median(vals)), 2) if vals else None
        result.append({'speaker': speaker, 'exclusive_seconds': round(seconds, 2), **metrics})
    return result, round(overlap, 2)


def log_mel(x):
    n = max(0, int(np.ceil((len(x)-15600)/7680)))
    x = np.pad(x, (0, 15600+n*7680-len(x)))
    frames = np.lib.stride_tricks.sliding_window_view(x, 400)[::160]
    spec = np.abs(np.fft.rfft(frames*np.hanning(401)[:-1], n=512))
    mel = lambda f: 1127*np.log1p(f/700)
    freq = mel(np.fft.rfftfreq(512, 1/16000))
    edges = np.linspace(mel(125), mel(7500), 66)
    weights = np.maximum(0, np.minimum(
        (freq[:,None]-edges[:-2])/np.diff(edges)[:-1],
        (edges[2:]-freq[:,None])/np.diff(edges)[1:]))
    return np.log(spec @ weights + 0.001)


def sound_events(root, x):
    """Use existing shared Hailo scheduler, never reserve the accelerator exclusively."""
    from hailo_platform import FormatType
    from .detectors import shared_vdevice
    with (root/'labels.csv').open() as f:
        labels = [r['display_name'] for r in csv.DictReader(f)]
    if len(labels) != 521:
        raise ValueError('Fel antal ljudetiketter')
    features = log_mel(x)
    model = shared_vdevice().create_infer_model(str(root/'yamnet.hef'))
    model.set_batch_size(1)
    model.input().set_format_type(FormatType.FLOAT32)
    model.output().set_format_type(FormatType.FLOAT32)
    # Observable sound classes only; not inferred feelings or intentions.
    allowed = {'Speech', 'Conversation', 'Laughter', 'Giggle', 'Cough', 'Sneeze',
               'Clapping', 'Applause', 'Dog', 'Bark', 'Cat', 'Meow', 'Door', 'Car',
               'Vehicle', 'Wind', 'Silence', 'Music', 'Whistling'}
    events = []
    with model.configure() as configured:
        for i in range(0, len(features)-95, 48):
            inp = np.ascontiguousarray(features[i:i+96,:,None], dtype=np.float32)
            out = np.full(model.output().shape, np.nan, np.float32)
            b = configured.create_bindings()
            b.input().set_buffer(inp)
            b.output().set_buffer(out)
            errors = []
            def done(completion_info):
                if completion_info.exception:
                    errors.append(completion_info.exception)
            configured.wait_for_async_ready(2000)
            configured.run_async([b], done).wait(5000)
            if errors or not np.isfinite(out).all():
                raise RuntimeError('Ogiltigt Hailo-resultat')
            scores = out.reshape(-1)
            for k in np.argsort(scores)[-3:][::-1]:
                # HEF returns logits; only report positive raw scores, not confidence.
                if labels[k] in allowed and scores[k] > 0:
                    events.append({'at': round(i*.01, 2), 'label': labels[k], 'score': round(float(scores[k]), 2)})
    return events


def sherpa_threads(threads=None):
    value = int(os.environ.get('PROSODY_SHERPA_THREADS', '3')) if threads is None else int(threads)
    if not 1 <= value <= 4:
        raise ValueError('Sherpa-trådantal måste vara 1–4')
    return min(value, os.cpu_count() or 1)


def analyze(pcm: bytes, root: Path, expected: int = 0, threshold: float = .7, hailo: bool = True,
            *, threads=None, pitch_factory=prosody_research.PitchModels, include_tracks=False):
    if len(pcm) % 2 or not 2*SR*2 <= len(pcm) <= MAX_BYTES:
        raise ValueError('Spela in mellan 2 och 120 sekunder')
    if not 0 <= expected <= 8 or not .3 <= threshold <= .9:
        raise ValueError('Ogiltiga talarinställningar')
    threads = sherpa_threads(threads)
    d = root/'diarization'
    exe = d/'.venv/bin/sherpa-onnx-offline-speaker-diarization'
    seg = d/'sherpa-onnx-pyannote-segmentation-3-0/model.int8.onnx'
    emb = d/'embedding.onnx'
    if not all(p.is_file() for p in (exe, seg, emb)):
        raise ValueError('Ljudlabbet saknar modeller. Kör pi/setup_audio_lab.sh')
    x = np.frombuffer(pcm, dtype='<i2').astype(np.float32)/32768
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='analysapp-audio-lab-') as tmp:
        path = Path(tmp)/'test.wav'
        with wave.open(str(path), 'wb') as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(pcm)
        args = [str(exe), f'--segmentation.pyannote-model={seg}', f'--embedding.model={emb}',
                f'--clustering.cluster-threshold={threshold}',
                f'--segmentation.num-threads={threads}', f'--embedding.num-threads={threads}']
        if expected:
            args.append(f'--clustering.num-clusters={expected}')
        sherpa_start = time.monotonic()
        output = subprocess.run(args + [str(path)], capture_output=True, text=True, timeout=180, check=True)
    sherpa_s = round(time.monotonic()-sherpa_start, 3)
    duration = len(x)/SR
    segments = parse_segments(output.stdout, duration) or parse_segments(output.stderr, duration)
    speakers, overlap = exclusive_metrics(segments, x)
    sound_status, sounds = 'av', []
    sound_start = time.monotonic()
    if hailo:
        try:
            sounds = sound_events(root, x)
            sound_status = 'Hailo-8'
        except Exception:
            log.exception('Ljudlabbet: Hailo-ljudhändelser otillgängliga')
            sound_status = 'otillgänglig – talanalysen är klar ändå'
    sound_s = round(time.monotonic() - sound_start, 3)
    try:
        research = prosody_research.analyze(x, segments, factory=pitch_factory, include_tracks=include_tracks)
    except Exception:
        log.exception('Prosodilabbet otillgängligt')
        research = {'status': 'unavailable', 'windows': [], 'models': {}}
    return {'sherpa_threads': threads, 'sherpa_s': sherpa_s, 'prosody_diagnostics': research, 'duration': round(duration, 2), 'processing_s': round(time.monotonic()-started, 2),
            'segments': segments, 'speakers': speakers, 'overlap_seconds': overlap,
            'sound_status': sound_status, 'sounds': sounds,
            'expected': expected, 'threshold': threshold,
            'sound_processing_s': sound_s, 'sample_rate_hz': SR,
            'model_sources': {'segmentation': 'sherpa-onnx-pyannote-segmentation-3-0/model.int8.onnx (CPU)',
                              'embedding': 'embedding.onnx (CPU)', 'legacy_acoustics': 'bridge.audio.prosody (CPU; heuristic)',
                              'sound_events': 'yamnet.hef (Hailo)' if sound_status == 'Hailo-8' else sound_status,
                              'rmvpe': 'rmvpe.onnx (CPU)', 'fcpe': 'fcpe.onnx (CPU)', 'praat': 'Praat autocorrelation (CPU)'}}
