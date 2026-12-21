"""
Enkel test-version av pi_bridge.py – svarar på samma anrop som appen gör,
men startar ingen riktig kamera eller AI. Bra för att testa appen först.

Installera:  pip install fastapi uvicorn
Kör:         python3 pi_bridge_test.py
"""
from typing import Optional

from fastapi import FastAPI
from pydantic import BaseModel
import uvicorn

app = FastAPI(title="pi_bridge (test)")

KAMEROR = {"phone_v4l2", "usb_cam", "thermal_cam"}
LAGEN = {"dialog", "sittande_grupp", "stor_grupp"}

state = {"running": False, "mode": None, "camera": None}


class StartRequest(BaseModel):
    mode: str
    camera: str


@app.get("/status")
def status():
    return state


@app.post("/start")
def start(req: StartRequest):
    if req.mode not in LAGEN or req.camera not in KAMEROR:
        from fastapi import HTTPException
        raise HTTPException(400, f"Okänt läge/kamera: {req.mode}/{req.camera}")
    state.update(running=True, mode=req.mode, camera=req.camera)
    print(f"START  läge={req.mode}  kamera={req.camera}")
    return {"ok": True, **state}


@app.post("/stop")
def stop(body: Optional[dict] = None):
    state.update(running=False)
    print("STOPP")
    return {"ok": True, **state}


if __name__ == "__main__":
    # 127.0.0.1 räcker – adb reverse leder trafiken från telefonen hit.
    uvicorn.run(app, host="127.0.0.1", port=8000)
