#!/usr/bin/env python3
"""
pi_bridge – API:t som Analysapp pratar med (http://127.0.0.1:8000 via adb reverse).

  GET  /status            anslutning + vad som körs (appen frågar var 3:e sekund)
  POST /start             {"mode": "dialog", "camera": "phone_v4l2", "attraction": false, "conversation": false}
  POST /stop
  GET  /latest            senaste analysresultatet (JSON)
  GET  /events?since=N    händelser efter nummer N
  WS   /ws                ström: {"type":"analysis",...} och {"type":"event",...}
  GET  /preview.jpg       senaste bilden med rutor och etiketter
  GET  /logs              loggsida – öppna i telefonens webbläsare
  GET  /logs/file/<väg>   ladda ner en loggfil
  GET  /logs/report/<väg> rapport på svenska för en session
  GET  /cloud             moln-AI: leverantörer och dagens förbrukning
  GET  /cameras           vilka videoenheter Pi:n ser (felsökning)
  WS   /audio             appen skickar mikrofonljud hit (PCM 16 kHz, mono, 16-bit)
  POST /enroll            {"kind": "face" | "voice"} – lär in ditt ansikte eller din röst
  GET  /enroll            hur inlärningen går + om du är inlagd
  DELETE /enroll?kind=    ta bort ansikte, röst eller allt

Kör:  python3 pi_bridge.py      (eller uvicorn pi_bridge:app --host 127.0.0.1 --port 8000)
Test utan kamera:  PI_BRIDGE_DEMO=synthetic python3 pi_bridge.py
"""
from __future__ import annotations

import asyncio
import html
import logging
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel

from bridge.analyzer import Engine
from bridge import audio_lab
from pathlib import Path
from starlette.concurrency import run_in_threadpool
from bridge.cameras import CAMERAS, CameraError, list_video_devices
from bridge.config import load_config
from bridge.modes import MODES

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("pi_bridge")

cfg = load_config()
engine: Engine | None = None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global engine
    engine = Engine(cfg)          # laddar Hailo-modellen en gång vid start
    yield
    engine.shutdown()


app = FastAPI(title="pi_bridge", lifespan=lifespan)


class StartRequest(BaseModel):
    mode: str
    camera: str
    attraction: bool = False
    conversation: bool = False
    pets: bool = False
    layout: dict | None = None
    local_test: bool = False
    test_consent: bool = False
    analysis_consent: bool = False
    retain_speech: bool = False


class EnrollRequest(BaseModel):
    kind: str


@app.get("/status")
def status():
    return engine.status()


@app.post("/start")
def start(req: StartRequest):
    if not req.analysis_consent:
        raise HTTPException(400, "Alla deltagare måste godkänna analysen")
    if req.local_test and not req.test_consent:
        raise HTTPException(400, "Alla deltagare måste godkänna helhetstestet")
    if req.mode not in MODES:
        raise HTTPException(400, f"Okänt läge '{req.mode}'. Giltiga: {', '.join(MODES)}")
    if req.camera not in CAMERAS:
        raise HTTPException(400, f"Okänd kamera '{req.camera}'. Giltiga: {', '.join(CAMERAS)}")
    if not audio_lab.LAB_LOCK.acquire(blocking=False):
        raise HTTPException(409, "Ljudlabbet arbetar – vänta tills det är klart")
    if engine.running:
        audio_lab.LAB_LOCK.release()
        raise HTTPException(409, "Stoppa pågående analys först")
    try:
        engine.start(req.mode, req.camera, req.attraction, req.conversation, req.pets, req.layout, req.local_test, req.retain_speech)
    except (CameraError, ValueError) as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:  # noqa: BLE001
        log.exception("Start misslyckades")
        raise HTTPException(500, f"Kunde inte starta: {e}") from e
    finally:
        audio_lab.LAB_LOCK.release()
    return {"message": "Startad", "state": engine.status()}


@app.post("/stop")
def stop(save_speech: bool = False):
    engine.stop(save_speech=save_speech)
    return {"message": "Stoppad", "state": engine.status()}


@app.post("/audio-lab/analyze")
async def analyze_audio_lab(request: Request, expected: int = 0, threshold: float = .7, hailo: bool = True):
    if request.headers.get("X-Audio-Lab-Consent") != "yes":
        raise HTTPException(400, "Alla deltagare måste ha godkänt testet")
    if not audio_lab.LAB_LOCK.acquire(blocking=False):
        raise HTTPException(409, "Ett ljudtest pågår redan")
    try:
        if engine.running:
            raise HTTPException(409, "Stoppa ordinarie analys före ljudlabbet")
        data = bytearray()
        async for part in request.stream():
            if len(data) + len(part) > audio_lab.MAX_BYTES:
                raise HTTPException(413, "Max 120 sekunder ljud")
            data.extend(part)
        try:
            return await run_in_threadpool(audio_lab.analyze, bytes(data),
                Path.home() / "hailo-audio-test", expected, threshold, hailo and cfg.use_hailo)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:
            log.exception("Ljudlabbet misslyckades")
            raise HTTPException(500, "Ljudanalysen misslyckades; kontrollera Pi-loggen") from exc
    finally:
        audio_lab.LAB_LOCK.release()


@app.get("/latest")
def latest():
    return engine.latest or {"type": "analysis", "kind": "none", "people_count": 0, "group": None, "persons": []}


@app.get("/events")
def events(since: int = 0):
    return {"events": engine.events.since(since), "last_seq": engine.events.last_seq}


@app.get("/preview.jpg")
def preview():
    if not engine.preview_jpeg:
        raise HTTPException(404, "Ingen bild ännu – starta analysen först")
    return Response(engine.preview_jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/cloud")
def cloud():
    return engine.cloud.status()


@app.get("/cameras")
def cameras():
    return {"devices": [{"path": p, "name": n} for p, n in list_video_devices()],
            "sources": list(CAMERAS), "modes": {k: m.label for k, m in MODES.items()}}


# ------------------------------------------------------- ljud och jag-profil

@app.websocket("/audio")
async def audio(websocket: WebSocket):
    await websocket.accept()
    hub = engine.persona.audio
    hub.connected = True
    log.info("Mikrofonen i appen är ansluten")
    try:
        while True:
            data = await websocket.receive_bytes()
            hub.feed(data)
            if engine.running:
                engine.speech_retention.feed(data)
            engine.persona.feed_live_audio(data)
    except (WebSocketDisconnect, RuntimeError, KeyError):
        pass
    finally:
        hub.connected = False
        log.info("Mikrofonen i appen kopplades från")


@app.post("/enroll")
def enroll(req: EnrollRequest):
    try:
        engine.persona.enroll_start(req.kind, engine.running)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return engine.persona.enroll_status()


@app.get("/enroll")
def enroll_status():
    return engine.persona.enroll_status()


@app.delete("/enroll")
def enroll_delete(kind: str | None = None):
    engine.persona.profile.clear(kind if kind in ("face", "voice") else None)
    return engine.persona.enroll_status()


# ----------------------------------------------------------------- loggar

@app.get("/logs")
def logs_page(format: str = "html"):
    sessions = engine.recorder.sessions()
    if format == "json":
        return JSONResponse(sessions)
    rows = []
    for s in sessions[:200]:
        sm = s.get("summary") or {}
        when = s["file"].split("/")[0] + " " + s["file"].split("_")[1][:4]
        when = when[:-2] + ":" + when[-2:]
        val = sm.get("avg_valence")
        report = ""
        if not s.get("active"):
            report = f"<a href='/logs/report/{html.escape(s['file'])}'><b>rapport</b></a> · "
        rows.append(
            "<tr><td>{w}</td><td>{m}</td><td>{min}</td><td>{p}</td><td>{v}</td><td>{e}</td><td>{warn}</td>"
            "<td>{rep}<a href='/logs/file/{f}'>logg</a>{sumlink}{smilelink}{speechlink}</td></tr>".format(
                w=html.escape(when), m=html.escape(sm.get("mode", "pågår" if s.get("active") else "?")),
                min=sm.get("minutes", ""), p=sm.get("avg_people", ""),
                v=f"{val:+.2f}" if isinstance(val, (int, float)) else "",
                e=html.escape(", ".join(sm.get("top_emotions", []))), warn=sm.get("warnings", ""),
                f=html.escape(s["file"]), rep=report,
                sumlink=f" · <a href='/logs/file/{html.escape(s['summary_file'])}'>summering</a>"
                if s.get("summary_file") else "",
                smilelink=f" · <a href='/logs/file/{html.escape(s['opensmile_file'])}'>openSMILE</a>"
                if s.get("opensmile_file") else "",
                speechlink="".join(f" · {label} (endast lokalt på Pi)"
                                   for key,label in (("speech_audio_file","tal (WAV)"),("speech_text_file","tal (text)"))
                                   if s.get(key))))
    csv_link = "<a href='/logs/file/sessions.csv'>sessions.csv (Excel)</a>" \
        if engine.recorder.safe_path("sessions.csv") else "Ingen avslutad session ännu"
    body = f"""<!doctype html><html lang="sv"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Analysloggar</title>
<style>body{{font-family:system-ui;background:#111418;color:#e8e8e8;margin:16px}}
a{{color:#6aa8ff}}table{{border-collapse:collapse;width:100%;font-size:14px}}
td,th{{border-bottom:1px solid #2a2f37;padding:6px 4px;text-align:left}}th{{color:#9aa3af}}</style></head>
<body><h2>Analysloggar</h2><p>{csv_link} · <a href='/preview.jpg'>senaste bild</a> ·
<a href='/cloud'>moln-AI</a></p>
<table><tr><th>När</th><th>Läge</th><th>Min</th><th>Pers.</th><th>Valens</th><th>Känslor</th>
<th>Varn.</th><th></th></tr>{''.join(rows) or '<tr><td colspan=8>Inga sessioner ännu</td></tr>'}</table>
</body></html>"""
    return HTMLResponse(body)


@app.get("/logs/file/{rel:path}")
def log_file(rel: str):
    path = engine.recorder.safe_path(rel)
    if not path:
        raise HTTPException(404, "Filen finns inte")
    media = {".csv": "text/csv", ".json": "application/json", ".jsonl": "text/plain", ".wav": "audio/wav", ".txt": "text/plain"}.get(path.suffix, "text/plain")
    return FileResponse(path, media_type=f"{media}; charset=utf-8", filename=path.name)


@app.get("/logs/report/{rel:path}")
def log_report(rel: str):
    """Visar rapporten; skapar den först om den saknas (gäller även gamla sessioner)."""
    path = engine.recorder.safe_path(rel)
    if not path or path.suffix != ".jsonl":
        raise HTTPException(404, "Filen finns inte")
    if engine.running and path == engine.recorder.path:
        raise HTTPException(409, "Sessionen pågår – stoppa först")
    if engine.reports.pending(path):
        return Response("Rapporten skapas. Uppdatera sidan om en liten stund.",
                        media_type="text/plain", headers={"Retry-After": "5"}, status_code=202)
    out = path.with_suffix(".rapport.txt")
    if not out.exists():
        out = engine.reports.write(path)
    if not out:
        return Response("Sessionen innehåller inget att rapportera.", media_type="text/plain; charset=utf-8")
    return Response(out.read_text(encoding="utf-8-sig"), media_type="text/plain; charset=utf-8")


# --------------------------------------------------------------- websocket

@app.websocket("/ws")
async def ws(websocket: WebSocket):
    """Händelser skickas direkt, analyser max ~4 gånger/s. Vid anslutning skickas
    de senaste händelserna med "replay": true (så att appen inte aviserar dem igen)."""
    await websocket.accept()
    last_seq, last_event = -1, engine.events.last_seq
    try:
        for ev in engine.events.recent(20):
            await websocket.send_json({**ev, "replay": True})
        while True:
            for ev in engine.events.since(last_event):
                await websocket.send_json(ev)
                last_event = ev["seq"]
            data = engine.latest
            if data and data.get("seq") != last_seq:
                last_seq = data["seq"]
                await websocket.send_json(data)
            await asyncio.sleep(0.25)
    except (WebSocketDisconnect, RuntimeError):
        pass


if __name__ == "__main__":
    uvicorn.run(app, host=cfg.host, port=cfg.port, log_level="warning")
