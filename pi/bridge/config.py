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


# Billiga modeller med bildstöd. Byt i config.json om en version försvinner.
CLOUD_MODEL_DEFAULTS = {
    "anthropic": "claude-haiku-5-5",
    "gemini": "gemini-flash-lite-latest",
    "openai": "gpt-5-mini",
}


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
    usb_cam_device: str = "auto"         # auto provar /dev/video0 först
    thermal_cam_device: str = "auto"     # auto letar på namn, annars /dev/video2
    thermal_crop_top_half: bool = False  # vissa värmekameror (TC001/P2) skickar bild+data staplat
    phone_v4l2_device: str = "/dev/video10"   # v4l2loopback-enheten scrcpy skriver till
    phone_camera_facing: str = "front"        # "front" (selfie, mot användaren) eller "back"
    phone_camera_size: str = ""               # tomt = telefonen väljer, t.ex. "1920x1080" för att tvinga
    phone_camera_fps: int = 30
    phone_camera_id: str = ""                 # tomt = prova alla, t.ex. "3" för att låsa framkameran
    scrcpy_path: str = "scrcpy"
    camera_open_timeout_s: float = 8.0

    # --- Analys ---
    camera_rotation: str = "auto"     # "auto", eller 0 / 90 / 180 / 270 (medurs)
    face_score_threshold: float = 0.55
    uncertain_below: float = 0.45   # lägre säkerhet än så = "osäker" (krok för moln-AI senare)

    # --- Ljud (telefonens mikrofon via appen) ---
    audio_enabled: bool = True
    asr_model: str = "base"   # flerspråkig Whisper, även svenska
    asr_compute_type: str = "int8"
    asr_threads: int = 2
    asr_language: str = "auto"
    speaker_onnx: str = "voxceleb_resnet34_LM.onnx"

    # --- Jag-profil (ditt ansikte och din röst, sparas bara på Pi:n) ---
    profiles_dir: str = str(BASE_DIR / "profiles")
    arcface_hef: str = "arcface_mobilefacenet.hef"
    sface_onnx: str = "face_recognition_sface_2021dec.onnx"
    face_match_threshold: float = 0.40     # högre = strängare "det här är jag"
    voice_match_threshold: float = 0.55
    speaker_diarization: bool = True   # tillfälliga gästprofiler under samtalet
    speaker_match_threshold: float = 0.62
    speaker_new_below: float = 0.40
    speaker_match_margin: float = 0.10
    speaker_max_guests: int = 6
    person_match_threshold: float = 0.45   # samma okända person igen under sessionen

    # --- Moln-AI (andra åsikt när Pi:n är osäker) ---
    # Nycklar läggs i secrets.env (ANTHROPIC_API_KEY, GEMINI_API_KEY, OPENAI_API_KEY),
    # aldrig här. Leverantörer utan nyckel hoppas över automatiskt.
    cloud_enabled: bool = True
    cloud_providers: tuple = ("anthropic", "gemini", "openai")   # provas i den ordningen
    cloud_models: dict = None            # se CLOUD_MODEL_DEFAULTS, kan skrivas över
    cloud_uncertain_seconds: float = 4.0  # så länge en person ska vara osäker innan vi frågar
    cloud_person_cooldown_s: float = 60.0 # samma person tidigast en gång per minut
    cloud_min_interval_s: float = 10.0    # minst så här länge mellan två anrop totalt
    cloud_max_calls_per_day: int = 200
    cloud_max_faces_per_call: int = 4     # fler ansikten i samma bild = billigare per ansikte
    cloud_face_px: int = 112              # storlek per ansikte i bilden som skickas

    # --- Loggar och händelser ---
    report_cloud: bool = True             # låt billiga moln-AI:n skriva rapporten i löpande text
    logs_dir: str = str(BASE_DIR / "logs")
    log_every_s: float = 1.0              # en sammanfattningsrad per sekund i sessionsloggen
    logs_keep_days: int = 30
    alert_strong_emotion: float = 0.6     # så stark negativ känsla...
    alert_strong_seconds: float = 3.0     # ...så länge, ger en varning
    alert_mood_shift: float = 0.3         # så stor valensändring på 20 s ger "stämningsskifte"

    # --- Test ---
    opensmile_research: bool = False  # endast lokalt helhetstest; kräver lämplig licens
    demo_source: str = ""   # sökväg till en video, eller "synthetic". Ersätter alla kameror.

    def __post_init__(self):
        if self.cloud_models is None:
            self.cloud_models = dict(CLOUD_MODEL_DEFAULTS)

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
            if key == "cloud_models":
                cfg.cloud_models.update(value)
            elif key == "cloud_providers":
                cfg.cloud_providers = tuple(value)
            else:
                setattr(cfg, key, value)
        log.info("Läste inställningar från %s", path)
    _load_env_file(BASE_DIR / "secrets.env")
    demo = os.environ.get("PI_BRIDGE_DEMO")
    if demo:
        cfg.demo_source = demo
    if os.environ.get("PI_BRIDGE_NO_HAILO"):
        cfg.use_hailo = False
    return cfg


def _load_env_file(path: Path) -> None:
    """Läser NYCKEL=värde-rader (secrets.env) om systemd inte redan gjort det."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
