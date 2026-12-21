"""
Motorn: läser bilder från vald kamera i en egen tråd, hittar ansikten,
läser känslor, följer personer över tid och lägger senaste resultatet
där API:t (och WebSocket) kan hämta det.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque

import cv2
import numpy as np

from .cameras import CameraError, CameraSource, create_camera
from .config import Config
from .detectors import FaceDetector, create_face_detector
from .emotion import EMOTIONS, VALENCE, create_emotion_classifier, summarize
from .modes import MODES, ModeSettings
from .tracker import Tracker

log = logging.getLogger("pi_bridge")

_ASCII = str.maketrans("åäöÅÄÖ", "aaoAAO")   # OpenCV kan inte rita å/ä/ö


class Engine:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.detector: FaceDetector = create_face_detector(cfg)
        self.emotion = create_emotion_classifier(cfg.model_path(cfg.ferplus_onnx))
        log.info("Detektor: %s · Känslomodell: %s", self.detector.name,
                 self.emotion.name if self.emotion else "saknas")

        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.camera: CameraSource | None = None
        self.mode: ModeSettings | None = None

        self.running = False
        self.started_at: float | None = None
        self.last_error: str | None = None
        self.fps = 0.0
        self.latest: dict | None = None
        self.seq = 0
        self.preview_jpeg: bytes | None = None

    # ------------------------------------------------------------ styrning

    def start(self, mode_key: str, camera_key: str) -> None:
        if mode_key not in MODES:
            raise ValueError(f"Okänt läge: {mode_key}")
        self.stop()
        camera = create_camera(camera_key, self.cfg)   # ValueError om okänd
        try:
            camera.open()                               # CameraError om den inte går
        except Exception as e:
            camera.close()
            with self._lock:
                self.last_error = str(e)
            raise
        with self._lock:
            self.camera, self.mode = camera, MODES[mode_key]
            self.running, self.started_at, self.last_error = True, time.time(), None
            self.latest, self.preview_jpeg, self.fps = None, None, 0.0
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="analys", daemon=True)
        self._thread.start()
        log.info("START läge=%s kamera=%s", mode_key, camera.describe())

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=5)
        self._thread = None
        with self._lock:
            if self.camera:
                self.camera.close()
                log.info("STOPP")
            self.camera = None
            self.running = False

    def shutdown(self) -> None:
        self.stop()
        self.detector.close()

    def status(self) -> dict:
        with self._lock:
            return {
                "running": self.running,
                "mode": self.mode.key if self.mode and self.running else None,
                "camera": self.camera.key if self.camera and self.running else None,
                "camera_device": self.camera.device if self.camera and self.running else None,
                "detector": self.detector.name,
                "emotion_model": self.emotion is not None,
                "fps": round(self.fps, 1),
                "last_error": self.last_error,
                "running_seconds": round(time.time() - self.started_at) if self.running and self.started_at else 0,
                "seq": self.seq,
            }

    # ---------------------------------------------------------------- loopen

    def _loop(self) -> None:
        mode, camera = self.mode, self.camera
        assert mode and camera
        tracker = Tracker(max_missed=int(mode.target_fps * 1.5))
        group_history: deque = deque()          # (tid, valens) för trendberäkning
        thermal_history: deque = deque()
        frame_interval = 1.0 / mode.target_fps
        last_preview = 0.0
        fps_t0, fps_n, errors = time.monotonic(), 0, 0

        while not self._stop.is_set():
            t_start = time.monotonic()
            try:
                frame = camera.read()
                if frame is None:
                    continue
                if camera.is_thermal:
                    result, drawn = self._analyze_thermal(frame, thermal_history)
                else:
                    result, drawn = self._analyze_faces(frame, mode, tracker, group_history)
                errors = 0
            except CameraError as e:
                log.error("%s", e)
                with self._lock:
                    self.last_error = str(e)
                break
            except Exception as e:  # noqa: BLE001
                log.exception("Fel i analysen")
                errors += 1
                if errors > 20:
                    with self._lock:
                        self.last_error = f"Analysen kraschade: {e}"
                    break
                continue

            now = time.monotonic()
            fps_n += 1
            if now - fps_t0 >= 2.0:
                self.fps, fps_t0, fps_n = fps_n / (now - fps_t0), now, 0

            result.update(mode=mode.key, camera=camera.key, detector=self.detector.name,
                          fps=round(self.fps, 1), time=round(time.time(), 2))
            preview = None
            if now - last_preview > 0.2:
                last_preview = now
                ok, buf = cv2.imencode(".jpg", drawn, [cv2.IMWRITE_JPEG_QUALITY, 70])
                preview = buf.tobytes() if ok else None
            with self._lock:
                self.seq += 1
                result["seq"] = self.seq
                self.latest = result
                if preview:
                    self.preview_jpeg = preview

            sleep = frame_interval - (time.monotonic() - t_start)
            if sleep > 0:
                self._stop.wait(sleep)

        # Loopen slutade av sig själv (fel) – städa så att appen ser "stoppad".
        if not self._stop.is_set():
            with self._lock:
                if self.camera:
                    self.camera.close()
                self.camera, self.running = None, False

    # ------------------------------------------------------- ansikten/känslor

    def _analyze_faces(self, frame, mode: ModeSettings, tracker: Tracker, history: deque):
        h, w = frame.shape[:2]
        faces = [f for f in self.detector.detect(frame) if f.size >= mode.min_face_px]
        faces.sort(key=lambda f: f.size, reverse=True)
        faces = faces[: mode.max_faces]
        visible = tracker.update(faces)

        if self.emotion:
            for t in visible:
                t.frames_since_emotion += 1
                if t.frames_since_emotion >= mode.emotion_every:
                    probs = self.emotion.classify(frame, t.face)
                    if probs is not None:
                        t.update_probs(probs, mode.smoothing if t.probs is not None else 1.0)
                        t.frames_since_emotion = 0

        persons, all_probs = [], []
        for t in sorted(visible, key=lambda t: t.face.box[0]):     # vänster till höger
            x1, y1, x2, y2 = t.face.box
            p = {"id": t.id, "label": f"Person {t.id}",
                 "box": [round(x1 / w, 4), round(y1 / h, 4), round(x2 / w, 4), round(y2 / h, 4)],
                 "face_score": round(t.face.score, 3)}
            if t.probs is not None:
                p.update(summarize(t.probs))
                # Osäker = låg säkerhet eller för få bildrutor. Krok för moln-AI senare.
                p["uncertain"] = bool(p["confidence"] < self.cfg.uncertain_below or t.hits < 5)
                all_probs.append(t.probs)
            persons.append(p)

        group = None
        now = time.monotonic()
        if all_probs:
            g = np.mean(all_probs, axis=0)
            group = summarize(g)
            history.append((now, group["valence"]))
            group["trend"] = _trend(history, now)
            group["uncertain"] = bool(group["confidence"] < self.cfg.uncertain_below)

        result = {
            "kind": "faces",
            "people_count": len(visible),
            "group": group,
            "persons": persons if mode.report_individuals else [],
        }
        return result, self._draw_faces(frame, visible, group)

    def _draw_faces(self, frame, visible, group):
        img = frame.copy()
        for t in visible:
            x1, y1, x2, y2 = t.face.box
            color = (180, 180, 180)
            text = f"P{t.id}"
            if t.probs is not None:
                v = float(t.probs @ VALENCE)
                color = (60, 200, 60) if v > 0.2 else (60, 60, 220) if v < -0.2 else (0, 200, 230)
                top = int(np.argmax(t.probs))
                text += f" {EMOTIONS[top]} {t.probs[top]:.0%}".translate(_ASCII)
            cv2.rectangle(img, (x1, y1), (x2, y2), color, 2)
            cv2.putText(img, text, (x1, max(14, y1 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1, cv2.LINE_AA)
        if group:
            line = f"Grupp: {group['dominant']} valens {group['valence']:+.2f} ({group['trend']})".translate(_ASCII)
            cv2.putText(img, line, (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2, cv2.LINE_AA)
        return img

    # --------------------------------------------------------------- värme

    def _analyze_thermal(self, frame, history: deque):
        """
        Okalibrerad värmebild: ljusare = varmare. Vi letar varma områden
        (troligen personer) och följer hur 'värmenivån' ändras över tid.
        """
        gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        gray = cv2.GaussianBlur(gray, (5, 5), 0)
        mean, std = float(gray.mean()), float(gray.std())
        thr = max(np.percentile(gray, 90), mean + 1.2 * std)
        mask = (gray >= thr).astype(np.uint8) * 255
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        min_area = 0.004 * gray.size
        blobs = [c for c in contours if cv2.contourArea(c) >= min_area]

        h, w = gray.shape[:2]
        spots = []
        for c in sorted(blobs, key=cv2.contourArea, reverse=True)[:20]:
            x, y, bw, bh = cv2.boundingRect(c)
            region = gray[y:y + bh, x:x + bw]
            spots.append({"box": [round(x / w, 4), round(y / h, 4), round((x + bw) / w, 4), round((y + bh) / h, 4)],
                          "relative_heat": round(float(region.max()) / 255, 3)})

        heat = round(float(np.mean([s["relative_heat"] for s in spots])) if spots else mean / 255, 3)
        now = time.monotonic()
        history.append((now, heat))
        result = {"kind": "thermal", "people_count": len(spots),
                  "thermal": {"heat_level": heat, "trend": _trend(history, now), "spots": spots},
                  "group": None, "persons": []}

        img = cv2.applyColorMap(gray, cv2.COLORMAP_INFERNO)
        for c in blobs:
            x, y, bw, bh = cv2.boundingRect(c)
            cv2.rectangle(img, (x, y), (x + bw, y + bh), (255, 255, 255), 1)
        return result, img


def _trend(history: deque, now: float, window: float = 60.0) -> str:
    """Jämför senaste 10 sekunderna med minuten innan: stigande / stabil / sjunkande."""
    while history and now - history[0][0] > window:
        history.popleft()
    recent = [v for t, v in history if now - t <= 10]
    older = [v for t, v in history if now - t > 10]
    if len(recent) < 3 or len(older) < 3:
        return "stabil"
    diff = np.mean(recent) - np.mean(older)
    return "stigande" if diff > 0.08 else "sjunkande" if diff < -0.08 else "stabil"

