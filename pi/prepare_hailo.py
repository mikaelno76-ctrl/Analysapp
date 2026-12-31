"""Offline preparation only: fixed-input ONNX candidates and CPU parity tests.
No DFC, HEF, upload, device access or change to the running service.
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path


def specialize(src, dst, shape):
    import onnx
    m = onnx.load(str(src))
    initializers = {i.name for i in m.graph.initializer}
    inputs = [i for i in m.graph.input if i.name not in initializers]
    if len(inputs) != 1:
        raise ValueError(f'Expected one model input, got {len(inputs)}')
    dims = inputs[0].type.tensor_type.shape.dim
    if len(dims) != len(shape):
        raise ValueError(f'Unexpected input rank: {len(dims)}')
    for axis, (dim, size) in enumerate(zip(dims, shape)):
        if dim.HasField('dim_value') and dim.dim_value != size:
            raise ValueError(f'Axis {axis} is already fixed at {dim.dim_value}')
        dim.ClearField('dim_param')
        dim.dim_value = size
    # Inference does not simplify all shape arithmetic, and outputs can remain dynamic.
    try:
        m = onnx.shape_inference.infer_shapes(m)
    except Exception as e:
        print(f'Shape inference warning: {e}', flush=True)
    onnx.checker.check_model(m)
    onnx.save(m, str(dst))
    return {'path':str(dst), 'input':inputs[0].name, 'shape':shape,
            'opsets':{o.domain or 'ai.onnx':o.version for o in m.opset_import},
            'output_shapes':{o.name:[d.dim_value if d.HasField('dim_value') else
                d.dim_param or '?' for d in o.type.tensor_type.shape.dim] for o in m.graph.output}}


def compare(name, source, fixed, root):
    import numpy as np
    import onnxruntime as ort
    if name == 'fcpe':
        # The same public test utterance and 2 s waveform for both exports.
        raw = subprocess.check_output(['ffmpeg','-v','error','-ss','2','-i',
            str(root/'mic_F01_sa1.wav'),'-t','2','-ac','1','-ar','16000','-f','f32le','-'])
        x = np.frombuffer(raw,dtype='<f4').copy()
        if len(x) != 32000:
            raise ValueError(f'Expected 32000 samples, got {len(x)}')
        x = x[None,:]
    elif name == 'embedding':
        # Synthetic feature tensor; validates graph parity only, not recognition quality.
        x = np.random.default_rng(42).standard_normal((1,200,80)).astype(np.float32)
    else:
        raise ValueError(name)
    outputs=[]
    elapsed=[]
    setup=[]
    for path in (source,fixed):
        opts=ort.SessionOptions()
        opts.intra_op_num_threads=1
        opts.inter_op_num_threads=1
        t=time.monotonic()
        session=ort.InferenceSession(str(path),sess_options=opts,providers=['CPUExecutionProvider'])
        setup.append(round(time.monotonic()-t,3))
        key=session.get_inputs()[0].name
        output=session.run(None,{key:x})
        times=[]
        for _ in range(3):
            t=time.monotonic()
            output=session.run(None,{key:x})
            times.append(time.monotonic()-t)
        if len(output)!=1 or not np.isfinite(output[0]).all():
            raise ValueError('Expected one finite output')
        outputs.append(output[0])
        elapsed.append(round(float(np.median(times)),4))
    a,b=outputs
    if a.shape!=b.shape:
        raise ValueError(f'Output shapes differ: {a.shape}, {b.shape}')
    diff=np.abs(a.astype(np.float64)-b.astype(np.float64))
    print(json.dumps({'candidate':name,'output_shape':list(a.shape),
        'max_abs_diff':float(diff.max()),'mean_abs_diff':float(diff.mean()),
        'allclose':bool(np.allclose(a,b,rtol=1e-4,atol=1e-5)),
        'original_setup_s':setup[0],'fixed_setup_s':setup[1],
        'original_cpu_s':elapsed[0],'fixed_cpu_s':elapsed[1],
        'input_kind':'speech' if name=='fcpe' else 'synthetic features for parity only'}))


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--root',type=Path,default=Path.home()/'prosody-test')
    p.add_argument('--diarization',type=Path,default=Path.home()/'hailo-audio-test/diarization')
    p.add_argument('--compare',nargs=3,metavar=('NAME','ORIGINAL','FIXED'))
    p.add_argument('--candidate',choices=['fcpe','embedding'],action='append')
    args=p.parse_args()
    if args.compare:
        name,src,dst=args.compare
        compare(name,Path(src),Path(dst),args.root)
        return
    root=args.root
    out=root/'hailo-fixed-candidates'
    out.mkdir(exist_ok=True)
    candidates={'fcpe':(root/'fcpe.onnx',(1,32000)),
                'embedding':(args.diarization/'embedding.onnx',(1,200,80))}
    interpreter=root/'.venv/bin/python'
    failed=False
    for name in args.candidate or candidates:
        print(f'=== {name} ===',flush=True)
        src,shape=candidates[name]
        dst=out/(name+'_fixed.onnx')
        try:
            print(json.dumps(specialize(src,dst,shape)),flush=True)
            result=subprocess.run([str(interpreter),str(Path(__file__).resolve()),
                '--root',str(root),'--compare',name,str(src),str(dst)],
                capture_output=True,text=True,check=True,timeout=120)
            print(result.stdout.strip(),flush=True)
            parity=json.loads(result.stdout)
            if not parity['allclose']:
                print('CPU PARITY NOT VERIFIED – do not compile this candidate',flush=True)
                failed=True
        except Exception as e:
            print(f'ERROR: {e}',flush=True)
            if isinstance(e,subprocess.CalledProcessError):
                print(e.stderr,flush=True)
            failed=True
    print('Local copies only; Hailo compatibility NOT verified.',flush=True)
    if failed:
        sys.exit(1)

if __name__=='__main__':
    main()
