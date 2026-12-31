"""Optional local-only eGeMAPS extraction, using the existing research environment.

PCM is passed in memory; no audio files, models, or network calls are made here.
"""
from pathlib import Path
import json
import subprocess
import time

FEATURE_SET = "eGeMAPSv02"
FEATURE_COUNT = 88
PYTHON = Path.home() / "prosody-test/.venv-opensmile/bin/python"
CHILD = r"""
import json, sys, time
from importlib.metadata import version
import numpy as np
import opensmile

start = time.monotonic()
x = np.frombuffer(sys.stdin.buffer.read(), dtype='<i2').astype(np.float32)/32768
smile = opensmile.Smile(feature_set=opensmile.FeatureSet.eGeMAPSv02,
                      feature_level=opensmile.FeatureLevel.Functionals)
setup = time.monotonic()-start
rows = []
for w in json.loads(sys.argv[1]):
    t = time.monotonic()
    clip = x[round(w['from_s']*16000):round(w['to_s']*16000)]
    row = dict(w)
    try:
        f = smile.process_signal(clip, 16000).iloc[0]
        if len(f) != 88:
            raise ValueError('Expected 88 eGeMAPSv02 functionals')
        row['features'] = {str(k): float(v) if np.isfinite(v) else None for k,v in f.items()}
        row['status'] = 'ok'
        row['missing_features'] = sum(v is None for v in row['features'].values())
    except Exception as e:
        row.update(status='error', error=type(e).__name__ + ': ' + str(e)[:160])
    row['processing_s'] = round(time.monotonic()-t, 4)
    rows.append(row)
print(json.dumps({'version':version('opensmile'), 'setup_s':round(setup,4),
                  'windows':rows}, allow_nan=False))
"""


def analyze(pcm, windows):
    """Same bounded, non-overlap selections as the pitch research models."""
    selections = [{k: w[k] for k in ('from_s', 'to_s', 'speaker')} for w in windows]
    base = {'source': 'openSMILE', 'feature_set': FEATURE_SET,
            'feature_level': 'Functionals', 'sample_rate_hz': 16000,
            'backend': 'CPU', 'feature_count': FEATURE_COUNT,
            'selected_windows': selections}
    if not selections:
        return dict(base, status='no_eligible_windows', windows=[])
    start = time.monotonic()
    try:
        if not PYTHON.is_file():
            raise FileNotFoundError('Research environment .venv-opensmile missing')
        child = subprocess.run([str(PYTHON), '-c', CHILD, json.dumps(selections)],
                               input=pcm, capture_output=True, check=True, timeout=15)
        result = json.loads(child.stdout)
        rows = result['windows']
        if len(rows) != len(selections):
            raise ValueError('Unexpected number of openSMILE windows')
        ok = sum(r['status'] == 'ok' for r in rows)
        return dict(base, **result, status='ok' if ok == len(rows) else 'partial' if ok else 'error',
                    elapsed_s=round(time.monotonic()-start, 4))
    except Exception as e:
        return dict(base, status='error', error=type(e).__name__ + ': ' + str(e)[:200],
                    elapsed_s=round(time.monotonic()-start, 4), windows=[])
