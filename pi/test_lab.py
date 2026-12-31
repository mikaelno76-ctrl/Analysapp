#!/usr/bin/env python3
"""Offline, consent-based Test Lab. Input via stdin, output one JSON object.

No cloud, identity matching, raw media retention or new dependencies. The media
decoder is constrained to local files. Observable measurements and existing
FER+ output are separate; an acoustic emotion classifier is not supplied.
"""
import argparse
import dataclasses
import json
import math
from statistics import median
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

MAX_BYTES = 100 * 1024 * 1024
MAX_S = 90
BLOCK_S = 20
SR = 16000
WIDTH, HEIGHT = 640, 360
ID = re.compile(r"[a-f0-9]{32}\Z")


def receive(stream, path):
    size = 0
    with path.open("xb") as f:
        while chunk := stream.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_BYTES:
                raise ValueError("Maximal filstorlek är 100 MiB")
            f.write(chunk)
    if not size:
        raise ValueError("Tom fil")
    return size


def ffmpeg(path, args):
    p = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist",
                        "file,pipe", "-i", str(path), *args, "-"],
                       capture_output=True, timeout=120)
    if p.returncode:
        raise ValueError("FFmpeg kunde inte avkoda den valda medieströmmen")
    return p.stdout


def audio_analysis(path, cfg):
    from bridge import audio_lab, opensmile_research, prosody_research
    # Extra second lets the output distinguish a truncated clip from an exact limit.
    pcm = ffmpeg(path, ["-map","0:a:0","-vn","-t",str(MAX_S+1),"-ac","1","-ar",str(SR),"-f","s16le"])
    truncated = len(pcm) > MAX_S*SR*2
    pcm = pcm[:MAX_S*SR*2]
    cache = prosody_research.PitchModelCache()
    rows = []
    step = BLOCK_S*SR*2
    for start in range(0, len(pcm), step):
        clip = pcm[start:start+step]
        row = {"from_s": start/(SR*2), "to_s": (start+len(clip))/(SR*2)}
        if len(clip) < 2*SR*2:
            rows.append(dict(row,status="too_short"))
            continue
        try:
            r = audio_lab.analyze(clip, Path.home()/"hailo-audio-test", hailo=False, pitch_factory=cache)
            row.update(status="ok", data=r)
            if cfg.opensmile_research is True:
                row["opensmile"] = opensmile_research.analyze(clip, r["prosody_diagnostics"].get("windows", []))
        except Exception as e:
            row.update(status="error", error=type(e).__name__+": "+str(e)[:160])
        rows.append(row)
    return {"status": "ok" if any(r["status"]=="ok" for r in rows) else "unavailable",
            "duration_s": len(pcm)/(SR*2), "truncated": truncated, "blocks": rows,
            "note": "Talar-ID är lokala per 20 s block. Taltempo är en grov indikator; inga akustiska känsloetiketter."}


def visual_analysis(path, kind, cfg):
    import numpy as np
    from bridge.detectors import create_face_detector
    from bridge.emotion import create_emotion_classifier, summarize
    vf = f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2"
    args = ["-map","0:v:0","-an","-t",str(MAX_S+1),"-vf",("fps=1:start_time=0," if kind=="video" else "")+vf,
            "-frames:v",str(MAX_S+1 if kind=="video" else 1),"-pix_fmt","bgr24","-f","rawvideo"]
    raw = ffmpeg(path,args)
    frame_size = WIDTH*HEIGHT*3
    if not raw or len(raw)%frame_size:
        raise ValueError("Inga avkodade bildrutor")
    frames = np.frombuffer(raw,dtype=np.uint8).reshape(-1, HEIGHT, WIDTH, 3)
    detector = create_face_detector(dataclasses.replace(cfg,use_hailo=False))
    classifier = create_emotion_classifier(cfg.model_path(cfg.ferplus_onnx))
    rows = []
    try:
        for i, frame in enumerate(frames[:MAX_S]):
            faces = detector.detect(frame)
            row = {"at_s": i if kind=="video" else None,"faces":len(faces)}
            if len(faces)==1 and classifier is not None:
                p = classifier.classify(frame,faces[0])
                if p is not None and np.isfinite(p).all():
                    row["ferplus"] = summarize(p)
            rows.append(row)
    finally:
        detector.close()
    return {"status":"ok","frames":rows,"detector":detector.name,"classifier": classifier.name if classifier else None,
            "truncated":len(frames)>MAX_S,"sample_interval_s":1 if kind=="video" else None,
            "note":"FER+ ger modellens ansiktsuttrycksklasser, inte belägg för faktiska känslor. Endast rutor med ett ansikte klassificeras; ingen identitetskoppling."}


def describe(result):
    lines=[]
    for b in result.get("audio",{}).get("blocks",[]):
        prefix=f"Ljud {b['from_s']:.1f}–{b['to_s']:.1f} s"
        if b["status"]!="ok":
            lines.append(f"{prefix}: {b['status']}")
            continue
        for speaker in b["data"].get("speakers",[]):
            parts=[]
            for key, label, unit in [("pitch_hz","F0 (äldre metod)","Hz"),("pitch_var","F0-variation","halvtoner"),("energy_db","signalnivå","dBFS"),("rate","uppskattat taltempo","toppar/s")]:
                if speaker.get(key) is not None:
                    parts.append(f"{label} {speaker[key]} {unit}")
            lines.append(f"{prefix}, lokal talargrupp {speaker['speaker']}: "+("; ".join(parts) or "saknar mätvärden"))
        previous_pitches = {}
        for w in sorted((b["data"].get("prosody_diagnostics") or {}).get("windows",[]), key=lambda w: w["from_s"]):
            pitch=[f"{name} {m['median_hz']} Hz" for name,m in w.get("models",{}).items() if m.get("median_hz") is not None]
            if pitch:
                lines.append(f"  {b['from_s']+w['from_s']:.1f}–{b['from_s']+w['to_s']:.1f}s: "+", ".join(pitch))
            current = {name:m["median_hz"] for name,m in w.get("models",{}).items()
                       if m.get("median_hz") and m.get("voiced_frames",0)>=20}
            speaker = w.get("speaker")
            before = previous_pitches.get(speaker)
            if before:
                deltas = [12*math.log2(current[n]/before[n]) for n in current.keys() & before.keys()]
                if len(deltas)>=2 and (all(d>=1 for d in deltas) or all(d<=-1 for d in deltas)):
                    lines.append(f"  Ungefär {b['from_s']+w['from_s']:.1f}s: lokal talargrupp {speaker}, "
                                 f"tonhöjden {'stiger' if median(deltas)>0 else 'sjunker'} "
                                 f"{abs(median(deltas)):.1f} halvtoner jämfört med föregående urval "
                                 f"({len(deltas)} samstämmiga modeller; explorativ tröskel).")
            if speaker is not None:
                previous_pitches[speaker] = current
    previous=None
    for f in result.get("visual",{}).get("frames",[]):
        p=f.get("ferplus") or {}
        label=p.get("dominant") if p.get("confidence",0)>=.45 else "otillräckligt underlag"
        if label!=previous:
            at="bild" if f["at_s"] is None else f"ca {f['at_s']} s"
            lines.append(f"{at}: ansiktsmodellens uttrycksklass: {label} ({f['faces']} ansikten)")
            previous=label
    return lines or ["Inga analysbara mätvärden. Kontrollera felstatus och modeller."]


def run(path, kind, test_id, cfg):
    result={"schema_version":1,"test_id":test_id,"kind":kind,
            "scope":"Lokala mätvärden och ansiktsmodellens uttrycksklasser; inte slutsatser om känslor, intresse eller avsikter."}
    start=time.monotonic()
    for name, func in (("audio",lambda:audio_analysis(path,cfg)),("visual",lambda:visual_analysis(path,kind,cfg))):
        if (name=="audio" and kind=="image") or (name=="visual" and kind=="audio"):
            continue
        try:
            result[name]=func()
        except Exception as e:
            result[name]={"status":"unavailable","error":type(e).__name__+": "+str(e)[:200]}
    result["processing_s"]=round(time.monotonic()-start,3)
    result["report"]=describe(result)
    return result


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--stdin",action="store_true",required=True)
    parser.add_argument("--kind",choices=["audio","video","image"],required=True)
    parser.add_argument("--id",required=True)
    args=parser.parse_args()
    if not ID.fullmatch(args.id):
        parser.error("Ogiltigt test-ID")
    from bridge.config import load_config
    with tempfile.TemporaryDirectory(prefix="pulskarnan-testlab-") as tmp:
        path=Path(tmp)/"media"
        receive(sys.stdin.buffer,path)
        result=run(path,args.kind,args.id,load_config())
    print(json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2))


if __name__=="__main__":
    main()
