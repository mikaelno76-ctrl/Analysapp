"""Offline repeatable CPU benchmark of the local test pipeline, with optional research openSMILE."""
import argparse
import json
import subprocess
import time
from pathlib import Path

from bridge import audio_lab, prosody_research

OPENSMILE = '''
import json, sys, time
import numpy as np
import opensmile
start=time.monotonic()
x=np.frombuffer(sys.stdin.buffer.read(),dtype='<i2').astype(np.float32)/32768
smile=opensmile.Smile(feature_set=opensmile.FeatureSet.eGeMAPSv02,
                      feature_level=opensmile.FeatureLevel.Functionals)
counts=[]
for a,b in json.loads(sys.argv[1]):
    f=smile.process_signal(x[int(a*16000):int(b*16000)],16000)
    counts.append(f.shape[1])
print(json.dumps({'seconds':round(time.monotonic()-start,3),'feature_counts':counts}))
'''

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--threads',nargs='+',type=int,default=[3])
    p.add_argument('--repeats',type=int,choices=[1,2,3],default=2)
    p.add_argument('--root',type=Path,default=Path.home()/'hailo-audio-test')
    p.add_argument('--opensmile',action='store_true',help='Offline research only; requires existing environment and suitable licence')
    args=p.parse_args()
    pcm=subprocess.check_output(['ffmpeg','-v','error','-i',str(args.root/'diarization/test.wav'),
                                '-t','20','-ac','1','-ar','16000','-f','s16le','-'])
    duration=len(pcm)/32000
    reference=None
    for threads in args.threads:
        cache=prosody_research.PitchModelCache()
        for i in range(args.repeats):
            start=time.monotonic()
            r=audio_lab.analyze(pcm,args.root,hailo=False,threads=threads,pitch_factory=cache)
            d=r['prosody_diagnostics']
            if reference is None:
                reference=r['segments']
            extra=None
            if args.opensmile:
                windows=[[w['from_s'],w['to_s']] for w in d['windows']]
                try:
                    child=subprocess.run([str(Path.home()/'prosody-test/.venv-opensmile/bin/python'),
                                          '-c',OPENSMILE,json.dumps(windows)],input=pcm,
                                          capture_output=True,check=True,timeout=60)
                    extra=json.loads(child.stdout)
                except Exception as e:
                    extra={'error':str(e)}
            total=time.monotonic()-start
            print(json.dumps({'threads':r['sherpa_threads'],'run':i+1,'sherpa_s':r['sherpa_s'],
                'speakers':len(r['speakers']),'segments_equal_first':reference==r['segments'],
                'prosody_status':d['status'],'models_reused':d.get('models_reused',False),
                'models':{n:{k:m.get(k) for k in ('setup_s','processing_s','error')} for n,m in d['models'].items()},
                'opensmile':extra,'total_s':round(total,3),'rtf':round(total/duration,3)},
                ensure_ascii=False),flush=True)

if __name__=='__main__':
    main()
