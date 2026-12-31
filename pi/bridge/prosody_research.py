"""Opt-in local acoustic measurements. No emotion, identity or intent inference."""
from __future__ import annotations

import argparse
import itertools
import json
import shutil
import subprocess
import tempfile
import time
import wave
from pathlib import Path

import numpy as np

SR = 16000
HOP = .01
MODELS = ('rmvpe', 'fcpe', 'praat')
PRAAT = '''
form Pitch
    sentence input
endform
Read from file: input$
To Pitch (ac): 0.01, 60, 15, "no", 0.03, 0.45, 0.01, 0.35, 0.14, 600
n = Get number of frames
for i from 1 to n
    t = Get time from frame number: i
    f = Get value in frame: i, "Hertz"
    if f = undefined
        f = 0
    endif
    appendInfoLine: t, " ", f
endfor
'''

def select_windows(segments, length, limit=6):
    """Bounded samples only where exactly one diarization group is active."""
    points = sorted({max(0., min(length, float(s[k]))) for s in segments for k in ('start', 'end')})
    by_speaker = {}
    for a,b in zip(points,points[1:]):
        active = {s['speaker'] for s in segments if s['start'] < b and s['end'] > a}
        if len(active) != 1 or b-a < 1:
            continue
        speaker = next(iter(active))
        intervals = by_speaker.setdefault(speaker, [])
        while b-a >= 1:
            end = min(a+2,b)
            intervals.append((a,end,speaker))
            a = end
    # Round-robin to avoid using all samples for the first group.
    result = []
    for group in itertools.zip_longest(*by_speaker.values()):
        result.extend(w for w in group if w is not None)
        if len(result) >= limit:
            break
    return sorted(result[:limit])

def decode(scores, model):
    a = np.asarray(scores)
    if a.ndim == 3 and a.shape[0] == 1:
        a = a[0]
    if a.ndim != 2 or a.shape[-1] != 360 or not np.isfinite(a).all():
        raise ValueError(f'Unexpected pitch output shape: {a.shape}')
    if np.min(a) < 0 or np.max(a) > 1.001:
        raise ValueError('Expected pitch activation scores in [0,1]')
    cents = (1997.379408 + 20*np.arange(360) if model == 'rmvpe'
             else np.linspace(1200*np.log2(32.7/10),1200*np.log2(1975.5/10),360))
    peak = a.argmax(axis=1)
    idx = np.clip(peak[:,None]+np.arange(-4,5),0,359)
    weights = np.take_along_axis(a,idx,axis=1)
    # Do not duplicate boundary bins.
    weights *= ((peak[:,None]+np.arange(-4,5)>=0)&(peak[:,None]+np.arange(-4,5)<360))
    pitch = 10*2**((weights*cents[idx]).sum(axis=1)/np.maximum(weights.sum(axis=1),1e-12)/1200)
    pitch[a.max(axis=1) < (.35 if model=='rmvpe' else .33)] = 0
    pitch[(pitch < 60)|(pitch > 600)] = 0
    return pitch

def align(t, f, duration):
    grid = np.arange(0,duration,HOP)
    out = np.full(len(grid),np.nan)
    if len(t):
        idx = np.searchsorted(t,grid)
        lo,hi = np.maximum(0,idx-1),np.minimum(len(t)-1,idx)
        nearest = np.where(abs(t[lo]-grid)<=abs(t[hi]-grid),lo,hi)
        ok = abs(t[nearest]-grid)<=.0051
        out[ok] = f[nearest[ok]]
    return out

class PitchModels:
    def __init__(self, root):
        self.sessions, self.errors, self.setup = {}, {}, {}
        for name in MODELS:
            start=time.monotonic()
            try:
                if name == 'praat':
                    if not shutil.which('praat'):
                        raise FileNotFoundError('praat')
                    self.sessions[name] = None
                else:
                    import onnxruntime as ort
                    path = root/(name+'.onnx')
                    if not path.is_file():
                        raise FileNotFoundError(path.name)
                    opts = ort.SessionOptions()
                    opts.intra_op_num_threads = 1
                    opts.inter_op_num_threads = 1
                    session = ort.InferenceSession(str(path),sess_options=opts,providers=['CPUExecutionProvider'])
                    if len(session.get_inputs()) != 1 or len(session.get_outputs()) != 1:
                        raise ValueError('Expected one input and output')
                    self.sessions[name] = session
            except Exception as e:
                self.errors[name] = type(e).__name__ + ': ' + str(e)[:160]
            self.setup[name] = round(time.monotonic()-start,3)

    def run(self,name,x):
        if name == 'praat':
            with tempfile.TemporaryDirectory(prefix='prosody-') as tmp:
                tmp = Path(tmp)
                script = tmp/'pitch.praat'
                script.write_text(PRAAT)
                audio = tmp/'sample.wav'
                with wave.open(str(audio),'wb') as w:
                    w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
                    w.writeframes((np.clip(x,-1,32767/32768)*32768).astype('<i2').tobytes())
                r = subprocess.run(['praat','--run',str(script),str(audio)],capture_output=True,text=True,check=True,timeout=15)
                pairs = [line.split() for line in r.stdout.splitlines() if line.strip()]
                tf = np.asarray(pairs,dtype=float).reshape(-1,2)
                return align(tf[:,0],tf[:,1],len(x)/SR)
        s = self.sessions[name]
        output = s.run(None,{s.get_inputs()[0].name:np.asarray(x,dtype=np.float32)[None,:]})[0]
        f = decode(output,name)
        return align(np.arange(len(f))*HOP+(.005 if name=='fcpe' else 0),f,len(x)/SR)

class PitchModelCache:
    """One sequential worker/session only. Stores model objects, never audio or results."""
    def __init__(self, factory=PitchModels):
        self.factory = factory
        self.root = None
        self.models = None

    def __call__(self, root):
        if self.models is None or self.root != root or self.models.errors:
            self.models = self.factory(root)
            self.root = root
            self.models.reused = False
        else:
            self.models.setup = dict.fromkeys(MODELS, 0.)
            self.models.reused = True
        return self.models


def stats(f):
    v=f[np.isfinite(f)&(f>0)]
    n=int(np.isfinite(f).sum())
    return {'median_hz':round(float(np.median(v)),2) if len(v) else None,
            'range_10_90_hz':round(float(np.percentile(v,90)-np.percentile(v,10)),2) if len(v) else None,
            'valid_frames':n,'voiced_frames':len(v)}

def agreement(a,b):
    valid=np.isfinite(a)&np.isfinite(b)
    both=valid&(a>0)&(b>0)
    return {'shared_frames':int(valid.sum()),'both_voiced':int(both.sum()),
            'voicing_agree_pct':round(float(np.mean((a[valid]>0)==(b[valid]>0))*100),1) if valid.any() else None,
            'within_50_cents_pct':round(float(np.mean(abs(1200*np.log2(a[both]/b[both]))<=50)*100),1) if both.any() else None}

def analyze(x,segments,root=None, factory=PitchModels, include_tracks=False):
    root=Path(root) if root else Path.home()/'prosody-test'
    windows=select_windows(segments,len(x)/SR)
    result={'status':'no_eligible_windows','windows':[],'models':{},'sampled_seconds':0,
            'pitch_range_hz':[60,600], 'note':'Local samples without detected overlap; agreement is not ground truth.'}
    if not windows:
        return result
    begin=time.monotonic()
    models=factory(root)
    result['models_reused']=getattr(models,'reused',False)
    result['models']={n:{'setup_s':models.setup[n],'error':models.errors.get(n),
                         'processing_s':0.,'valid_frames':0,'voiced_frames':0} for n in MODELS}
    for a,b,speaker in windows:
        clip=x[int(a*SR):int(b*SR)]
        row={'from_s':round(a,3),'to_s':round(b,3),'speaker':speaker,
             'rms_dbfs':round(float(20*np.log10(max(1e-8,np.sqrt(np.mean(clip**2))))),2),
             'models':{},'agreement':{}}
        tracks={}
        for n in models.sessions:
            t=time.monotonic()
            try:
                track=models.run(n,clip)
                tracks[n]=track
                row['models'][n]=stats(track)
                if include_tracks:
                    row['models'][n]['f0_grid_s'] = HOP
                    row['models'][n]['f0_hz'] = [round(float(f), 2) if np.isfinite(f) else None for f in track]
                for k in ('valid_frames','voiced_frames'):
                    result['models'][n][k]+=row['models'][n][k]
            except Exception as e:
                row['models'][n]={'error':type(e).__name__+': '+str(e)[:160]}
            finally:
                dt=time.monotonic()-t
                row['models'][n]['processing_s']=round(dt,3)
                result['models'][n]['processing_s']+=dt
        for n,m in itertools.combinations(tracks,2):
            row['agreement'][n+'/'+m]=agreement(tracks[n],tracks[m])
        result['windows'].append(row)
    result['sampled_seconds']=round(sum(b-a for a,b,_ in windows),3)
    for m in result['models'].values():
        m['rtf']=round(m['processing_s']/result['sampled_seconds'],3) if m['valid_frames'] else None
        m['processing_s']=round(m['processing_s'],3)
    ready=sum(m['valid_frames']>0 for m in result['models'].values())
    result['status']='ok' if ready==3 else 'partial' if ready else 'unavailable'
    result['elapsed_s']=round(time.monotonic()-begin,3)
    return result

def probe(root):
    result={'praat':shutil.which('praat'),'hailo_compilation':'Not performed; no verified HEF.',
            'models':{}}
    for name in ('rmvpe','fcpe'):
        p=root/(name+'.onnx')
        info={'exists':p.is_file(),'path':str(p)}
        if p.is_file():
            try:
                import onnx
                from collections import Counter
                graph=onnx.load(str(p),load_external_data=False).graph
                info['operators']=dict(Counter(n.op_type for n in graph.node))
            except Exception as e:
                info['operator_audit']=str(e)[:160]
        result['models'][name]=info
    try:
        import opensmile
        result['opensmile']=getattr(opensmile,'__version__','installed')
    except ImportError:
        result['opensmile']='Not installed (optional research only)'
    return result

def opensmile_features(x):
    """Optional offline research; no usage in the running service."""
    import opensmile
    start=time.monotonic()
    smile=opensmile.Smile(feature_set=opensmile.FeatureSet.eGeMAPSv02,
                          feature_level=opensmile.FeatureLevel.Functionals)
    # Retain signal descriptors only, not inferred affect.
    features=smile.process_signal(x,SR).iloc[0]
    values={str(k):round(float(v),6) if np.isfinite(v) else None
            for k,v in features.items()}
    return {'feature_set':'eGeMAPSv02','processing_s':round(time.monotonic()-start,3),
            'features':values}


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--root',type=Path,default=Path.home()/'prosody-test')
    p.add_argument('--wav',type=Path)
    p.add_argument('--probe',action='store_true')
    p.add_argument('--opensmile',action='store_true',help='Optional offline research only; requires installed package and suitable licence')
    args=p.parse_args()
    if args.wav:
        with wave.open(str(args.wav),'rb') as w:
            if w.getnchannels()!=1 or w.getsampwidth()!=2:
                p.error('WAV must be mono PCM16')
            rate=w.getframerate()
            x=np.frombuffer(w.readframes(min(w.getnframes(),rate*120)),dtype='<i2').astype(np.float32)/32768
        if rate!=SR:
            from scipy.signal import resample_poly
            from math import gcd
            d=gcd(rate,SR)
            x=resample_poly(x,SR//d,rate//d)
        result=analyze(x,[{'start':0,'end':len(x)/SR,'speaker':1}],args.root)
        if args.opensmile:
            try:
                result['opensmile']=opensmile_features(x)
            except Exception as e:
                result['opensmile']={'error':type(e).__name__+': '+str(e)[:160]}
    else:
        result=probe(args.root)
    print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))

if __name__=='__main__':
    main()
