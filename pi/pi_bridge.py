#!/usr/bin/env python3
"""
pi_bridge – API:t som Analysapp pratar med.

  GET  /status       anslutning + vad som körs (appen frågar var 3:e sekund)
  POST /start        {"mode": "dialog", "camera": "usb_cam"}
  POST /stop
  GET  /latest       senaste analysresultatet (JSON)
  WS   /ws           ström av analysresultat (för appens framtida live-vy)
  GET  /preview.jpg  senaste bilden med rutor och etiketter
  GET  /cameras      vilka videoenheter Pi:n ser (felsökning)

Kör:  python3 pi_bridge.py
Test utan kamera:  PI_BRIDGE_DEMO=synthetic python3 pi_bridge.py
"""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from pydantic import BaseModel

from bridge.analyzer import Engine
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


@app.get("/status")
def status():
    return engine.status()


@app.post("/start")
def start(req: StartRequest):
    if req.mode not in MODES:
        raise HTTPException(400, f"Okänt läge '{req.mode}'. Giltiga: {', '.join(MODES)}")
    if req.camera not in CAMERAS:
        raise HTTPException(400, f"Okänd kamera '{req.camera}'. Giltiga: {', '.join(CAMERAS)}")
    try:
        engine.start(req.mode, req.camera)
    except CameraError as e:
        raise HTTPException(503, str(e)) from e
    except Exception as e:  # noqa: BLE001
        log.exception("Start misslyckades")
        raise HTTPException(500, f"Kunde inte starta: {e}") from e
    return {"ok": True, **engine.status()}


@app.post("/stop")
def stop():
    engine.stop()
    return {"ok": True, **engine.status()}


@app.get("/latest")
def latest():
    return engine.latest or {"kind": "none", "people_count": 0, "group": None, "persons": []}


@app.get("/preview.jpg")
def preview():
    if not engine.preview_jpeg:
        raise HTTPException(404, "Ingen bild ännu – starta analysen först")
    return Response(engine.preview_jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/cameras")
def cameras():
    return {"devices": [{"path": p, "name": n} for p, n in list_video_devices()],
            "sources": list(CAMERAS), "modes": {k: m.label for k, m in MODES.items()}}


@app.websocket("/ws")
async def ws(websocket: WebSocket):
    await websocket.accept()
    last_seq = -1
    try:
        while True:
            data = engine.latest
            if data and data.get("seq") != last_seq:
                last_seq = data["seq"]
                await websocket.send_json(data)
            await asyncio.sleep(0.1)
    except (WebSocketDisconnect, RuntimeError):
        pass


if __name__ == "__main__":
    uvicorn.run(app, host=cfg.host, port=cfg.port, log_level="warning")
