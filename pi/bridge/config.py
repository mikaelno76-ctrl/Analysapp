"""
Inställningar. Standardvärdena fungerar för de flesta – ändra bara det du
behöver i config.json (bredvid pi_bridge.py). Exempel finns i
config.example.json.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, fields
from pathlib import Path

log = logging.getLogger("pi_bridge")

BASE_DIR = Path(__file__).resolve().parent.parent


@dataclass
class Config:
    # --- Server ---
    host: str = "127.0.0.1"          # 127.0.0.1 räcker: adb reverse leder telefonen hit
    port: int = 8000

    # --- Modeller (filnamn i mappen models/) ---
    models_dir: str = str(BASE_DIR / "models")
    scrfd_hef: str = "scrfd_2.5g.hef"                       # ansikten på Hailo-8
    yunet_onnx: str = "face_detection_yunet_2023mar.onnx"   # reserv på CPU
    ferplus_onnx: str = "emotion-ferplus-8.onnx"            # känslor på CPU
    use_hailo: bool = True

    # --- Kameror ---
    capture_width: int = 1280
    capture_height: int = 720
    usb_cam_device: str = "auto"         # t.ex. "/dev/video0" om auto väljer fel
    thermal_cam_device: str = "auto"     # t.ex. "/dev/video2"
    thermal_crop_top_half: bool = False  # vissa värmekameror (TC001/P2) skickar bild+data staplat
    phone_v4l2_device: str = "/dev/video42"   # v4l2loopback-enheten scrcpy skriver till
    phone_camera_facing: str = "back"         # "back" eller "front"
    phone_camera_size: str = "1280x720"
    scrcpy_path: str = "scrcpy"
    camera_open_timeout_s: float = 8.0

    # --- Analys ---
    face_score_threshold: float = 0.55
    uncertain_below: float = 0.45   # lägre säkerhet än så = "osäker" (krok för moln-AI senare)

    # --- Test ---
    demo_source: str = ""   # sökväg till en video, eller "synthetic". Ersätter alla kameror.

    def model_path(self, filename: str) -> Path:
        return Path(self.models_dir) / filename


def load_config(path: str | os.PathLike | None = None) -> Config:
    cfg = Config()
    path = Path(path) if path else BASE_DIR / "config.json"
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        known = {f.name: f for f in fields(Config)}
        for key, value in data.items():
            if key.startswith("_"):
                continue
            if key not in known:
                log.warning("Okänd inställning i %s: %s (ignoreras)", path.name, key)
                continue
            setattr(cfg, key, value)
        log.info("Läste inställningar från %s", path)
    demo = os.environ.get("PI_BRIDGE_DEMO")
    if demo:
        cfg.demo_source = demo
    if os.environ.get("PI_BRIDGE_NO_HAILO"):
        cfg.use_hailo = False
    return cfg
