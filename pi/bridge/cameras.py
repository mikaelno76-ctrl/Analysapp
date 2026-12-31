"""
Kamerakällor. Varje källa ger BGR-bilder (numpy) via read().

NY KAMERATYP? Skriv en klass som ärver CameraSource och lägg till den i
CAMERAS längst ner – och samma värde i appens CameraSource.kt.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import time
from abc import ABC, abstractmethod
from pathlib import Path

import cv2
import numpy as np

from .config import Config

log = logging.getLogger("pi_bridge")


class CameraError(RuntimeError):
    """Fel som visas för användaren i appen – skriv dem begripligt."""


class CameraSource(ABC):
    key: str = ""
    is_thermal: bool = False

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.device: str = ""

    @abstractmethod
    def open(self) -> None: ...

    @abstractmethod
    def read(self) -> np.ndarray | None:
        """Nästa bild (BGR), eller None om ingen bild kom just nu."""

    @abstractmethod
    def close(self) -> None: ...

    def describe(self) -> str:
        return f"{self.key} ({self.device or '?'})"


# ---------------------------------------------------------------- V4L2-hjälp

# Pi 5 har många interna /dev/video-noder (ISP, kodare) som inte är kameror.
_NOT_CAMERAS = ("pispbe", "rp1-cfe", "rpivid", "hevc", "bcm2835", "unicam", "codec", "isp")
_THERMAL_WORDS = ("thermal", "infiray", "topdon", "tc001", "p2pro", "p2 pro", "flir", "seek",
                  "lepton", "purethermal", "hikmicro", "uti", "ir camera")
_LOOPBACK_WORDS = ("scrcpy", "loopback", "dummy")


def list_video_devices() -> list[tuple[str, str]]:
    """[(\"/dev/video0\", \"USB Camera\"), ...] sorterat på nummer."""
    out = []
    root = Path("/sys/class/video4linux")
    if not root.exists():
        return out
    for node in root.iterdir():
        try:
            name = (node / "name").read_text().strip()
        except OSError:
            name = ""
        out.append((f"/dev/{node.name}", name))
    out.sort(key=lambda d: int("".join(c for c in d[0] if c.isdigit()) or 0))
    return out


def _try_open(device: str, width: int, height: int) -> cv2.VideoCapture | None:
    cap = cv2.VideoCapture(device, cv2.CAP_V4L2)
    if not cap.isOpened():
        cap.release()
        return None
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)   # alltid färskaste bilden
    for _ in range(5):                    # första bilderna kan vara tomma
        ok, frame = cap.read()
        if ok and frame is not None and frame.size:
            return cap
        time.sleep(0.05)
    cap.release()
    return None


class V4L2Camera(CameraSource):
    """Vanlig Linux-kamera via OpenCV."""

    def __init__(self, cfg: Config):
        super().__init__(cfg)
        self.cap: cv2.VideoCapture | None = None
        self._fails = 0

    def candidates(self) -> list[str]:
        raise NotImplementedError

    def open(self) -> None:
        tried = []
        for dev in self.candidates():
            tried.append(dev)
            cap = _try_open(dev, self.cfg.capture_width, self.cfg.capture_height)
            if cap:
                self.cap, self.device = cap, dev
                w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                log.info("Kamera %s öppnad: %s %dx%d", self.key, dev, w, h)
                return
        if not tried:
            raise CameraError(self.not_found_message())
        raise CameraError(f"Kunde inte läsa bild från {', '.join(tried)}")

    def not_found_message(self) -> str:
        return "Hittade ingen kamera"

    def read(self) -> np.ndarray | None:
        if not self.cap:
            return None
        ok, frame = self.cap.read()
        if not ok or frame is None:
            self._fails += 1
            if self._fails > 30:
                raise CameraError(f"Kameran {self.device} slutade skicka bilder (urdragen?)")
            time.sleep(0.02)
            return None
        self._fails = 0
        return frame

    def close(self) -> None:
        if self.cap:
            self.cap.release()
            self.cap = None


class UsbCamera(V4L2Camera):
    key = "usb_cam"

    def candidates(self) -> list[str]:
        if self.cfg.usb_cam_device != "auto":
            return [self.cfg.usb_cam_device]
        devs = []
        for path, name in list_video_devices():
            low = name.lower()
            if any(w in low for w in _NOT_CAMERAS + _LOOPBACK_WORDS + _THERMAL_WORDS):
                continue
            if path == self.cfg.phone_v4l2_device:
                continue
            devs.append(path)
        return devs

    def not_found_message(self) -> str:
        return "Hittade ingen USB-webbkamera. Är den inkopplad i Pi:n?"


class ThermalCamera(V4L2Camera):
    key = "thermal_cam"
    is_thermal = True

    def candidates(self) -> list[str]:
        if self.cfg.thermal_cam_device != "auto":
            return [self.cfg.thermal_cam_device]
        found = [p for p, n in list_video_devices() if any(w in n.lower() for w in _THERMAL_WORDS)]
        if not found and Path("/dev/video2").exists():
            found = ["/dev/video2"]          # Mikaels standardplats för värmekameran
        return found

    def not_found_message(self) -> str:
        return ("Hittade ingen värmekamera automatiskt. Ange den i config.json, "
                "t.ex. \"thermal_cam_device\": \"/dev/video2\" (se GET /cameras)")

    def read(self) -> np.ndarray | None:
        frame = super().read()
        if frame is not None and self.cfg.thermal_crop_top_half:
            frame = frame[: frame.shape[0] // 2]
        return frame


class PhoneCamera(V4L2Camera):
    """
    Telefonens kamera via USB. scrcpy (2.2+) hämtar kamerabilden över adb och
    skriver den till en virtuell webbkamera (v4l2loopback), som vi läser som
    vilken kamera som helst. Kräver Android 12+.
    """
    key = "phone_v4l2"

    def __init__(self, cfg: Config):
        super().__init__(cfg)
        self.proc: subprocess.Popen | None = None

    def candidates(self) -> list[str]:
        return [self.cfg.phone_v4l2_device]

    _help_text: str | None = None

    def _supports(self, flag: str) -> bool:
        if PhoneCamera._help_text is None:
            try:
                PhoneCamera._help_text = subprocess.run(
                    [self.cfg.scrcpy_path, "--help"], capture_output=True, text=True, timeout=5).stdout
            except (OSError, subprocess.TimeoutExpired):
                PhoneCamera._help_text = ""
        return flag in PhoneCamera._help_text

    def list_cameras(self) -> list[tuple[str, str, list[int]]]:
        """Frågar telefonen vilka kameror den har: [(id, riktning, fps-lista), ...]."""
        try:
            out = subprocess.run([self.cfg.scrcpy_path, "--list-cameras"], capture_output=True,
                                 text=True, timeout=15, env=self._env()).stdout
        except (OSError, subprocess.TimeoutExpired):
            return []
        return parse_camera_list(out)

    def _memory_file(self) -> Path:
        return Path(self.cfg.logs_dir) / "phone_camera.json"

    def _remembered_id(self) -> str | None:
        try:
            return json.loads(self._memory_file().read_text()).get("camera_id")
        except (OSError, ValueError):
            return None

    def _remember(self, cam_id: str) -> None:
        try:
            self._memory_file().parent.mkdir(parents=True, exist_ok=True)
            self._memory_file().write_text(json.dumps({"camera_id": cam_id}))
        except OSError:
            pass

    def _attempts(self) -> list[tuple[str | None, list[str]]]:
        """Kameror att prova, bäst gissning först: (kamera-id, extra flaggor)."""
        size = ([f"--camera-size={self.cfg.phone_camera_size}"] if self.cfg.phone_camera_size
                else ["--max-size=1280"])
        if self.cfg.phone_camera_fps:
            size.append(f"--camera-fps={self.cfg.phone_camera_fps}")   # 30 gav skarpare träffar än standard
        if self.cfg.phone_camera_id:                 # låst i config.json
            return [(self.cfg.phone_camera_id, [f"--camera-id={self.cfg.phone_camera_id}", *size])]
        cams = self.list_cameras()
        if not cams:   # kunde inte lista – gissa
            return [(None, [f"--camera-facing={self.cfg.phone_camera_facing}", *size])]
        log.info("Telefonens kameror: %s", ", ".join(f"{i} ({f})" for i, f, _ in cams))
        remembered = self._remembered_id()
        want = self.cfg.phone_camera_facing
        # Rätt riktning går alltid först; minnet avgör bara ordningen inom den.
        cams.sort(key=lambda c: (c[1] != want, c[0] != remembered, c[1] == "external"))
        return [(cam_id, [f"--camera-id={cam_id}", *size]) for cam_id, _f, _fps in cams]

    def _env(self) -> dict:
        # Pi:n har ingen skärm i tjänsten – säg åt SDL att inte leta efter någon.
        return {**os.environ, "SDL_VIDEO_DRIVER": "dummy", "SDL_VIDEODRIVER": "dummy",
                "SDL_AUDIO_DRIVER": "dummy", "XDG_RUNTIME_DIR": os.environ.get("XDG_RUNTIME_DIR", "/tmp")}

    def open(self) -> None:
        dev = self.cfg.phone_v4l2_device
        if not Path(dev).exists():
            raise CameraError(f"{dev} saknas – v4l2loopback är inte laddad (kör setup_pi.sh)")
        if not shutil.which(self.cfg.scrcpy_path):
            raise CameraError("scrcpy är inte installerat (kör setup_pi.sh)")
        last_error = "okänt fel"
        for cam_id, extra in self._attempts():
            try:
                self._open_with(dev, extra)
                if cam_id is not None:
                    self._remember(cam_id)        # snabbare start nästa gång
                return
            except CameraError as e:
                last_error = str(e)
                log.warning("Telefonkamera med %s gick inte: %s", " ".join(extra), last_error[-200:])
        raise CameraError(f"Telefonens kamera startade inte. Är telefonen upplåst? Senaste fel: {last_error[-300:]}")

    def _open_with(self, dev: str, extra: list[str]) -> None:
        cmd = [self.cfg.scrcpy_path, "--video-source=camera", *extra, f"--v4l2-sink={dev}",
               "--no-playback", "--no-audio", "--no-control"]
        if self._supports("--no-window"):       # scrcpy 3.0+: skapa inget fönster alls
            cmd.append("--no-window")
        env = self._env()
        log.info("Startar: %s", " ".join(cmd))
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)

        deadline = time.monotonic() + self.cfg.camera_open_timeout_s
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                output = (self.proc.stdout.read() if self.proc.stdout else "")
                self.proc = None
                errors = [ln for ln in output.splitlines() if "ERROR" in ln or "error" in ln.lower()]
                raise CameraError(" / ".join(errors[-3:]) or output.strip()[-300:] or "scrcpy stängdes")
            cap = _try_open(dev, self.cfg.capture_width, self.cfg.capture_height)
            if cap:
                self.cap, self.device = cap, dev
                log.info("Telefonkamera aktiv via %s (%s)", dev, " ".join(extra))
                return
            time.sleep(0.4)
        self.close()
        raise CameraError("svarade inte i tid")

    def close(self) -> None:
        super().close()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None


def parse_camera_list(text: str) -> list[tuple[str, str, list[int]]]:
    """Tolkar raden '--camera-id=3    (front, 3216x2208, fps=[15, 20, 24, 30])' från scrcpy."""
    cams = []
    for m in re.finditer(r"--camera-id=(\S+)\s+\((\w+)[^)]*?fps=[\[{]([\d,\s]*)[\]}]", text):
        fps = [int(x) for x in re.findall(r"\d+", m.group(3))]
        cams.append((m.group(1), m.group(2), fps))
    return cams


class DemoCamera(CameraSource):
    """För test utan kamera: spelar en videofil i loop, eller ritar testbilder."""

    def __init__(self, cfg: Config, key: str):
        super().__init__(cfg)
        self.key = key
        self.is_thermal = key == "thermal_cam"
        self.cap: cv2.VideoCapture | None = None
        self.t0 = 0.0

    def open(self) -> None:
        src = self.cfg.demo_source
        self.device = f"demo:{src}"
        self.t0 = time.monotonic()
        if src != "synthetic":
            self.cap = cv2.VideoCapture(src)
            if not self.cap.isOpened():
                raise CameraError(f"Demo-videon {src} gick inte att öppna")

    def read(self) -> np.ndarray | None:
        if self.cap:
            ok, frame = self.cap.read()
            if not ok:
                self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                ok, frame = self.cap.read()
            time.sleep(1 / 30)
            return frame if ok else None
        t = time.monotonic() - self.t0
        img = np.full((360, 640, 3), 30, np.uint8)
        x = int(320 + 200 * np.sin(t))
        cv2.circle(img, (x, 180), 50, (200, 200, 200), -1)
        time.sleep(1 / 30)
        return img

    def close(self) -> None:
        if self.cap:
            self.cap.release()
            self.cap = None


class DisabledCamera(CameraSource):
    """Explicit audio-only source; never opens a video device or starts scrcpy."""
    key = "off"

    def open(self):
        self.device = "avstängd"

    def read(self):
        return None

    def close(self):
        pass


CAMERAS: dict[str, type[CameraSource]] = {
    "off": DisabledCamera,
    "phone_v4l2": PhoneCamera,
    "usb_cam": UsbCamera,
    "thermal_cam": ThermalCamera,
}


def create_camera(key: str, cfg: Config) -> CameraSource:
    if key not in CAMERAS:
        raise ValueError(f"Okänd kamera: {key}")
    if key == "off":
        return DisabledCamera(cfg)
    if cfg.demo_source:
        return DemoCamera(cfg, key)
    return CAMERAS[key](cfg)
