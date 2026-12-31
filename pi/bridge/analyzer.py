"""
Motorn: läser bilder från vald kamera i en egen tråd, hittar ansikten,
läser känslor, följer personer över tid, frågar moln-AI när den är osäker,
skapar händelser och skriver loggar.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque

import cv2
import numpy as np

from .attraction import positive_expression
from .cameras import CameraError, CameraSource, create_camera
from .cloud import CloudAdvisor, CloudRequest
from .config import Config
from .detectors import FaceDetector, create_face_detector
from .emotion import EMOTIONS, VALENCE, create_emotion_classifier, summarize
from .events import EventBus, EventDetector
from .modes import MODES, ModeSettings
from .nuance import interpret
from .orient import AutoRotate
from .persona import Persona
from .pets import PetObserver
from .layouts import RoomLayout
from .recorder import SessionRecorder
from .diagnostics import Sampler
from .speech_retention import SpeechRetention, save_session
from .report import ReportWriter
from .tracker import Track, Tracker

log = logging.getLogger("pi_bridge")

_ASCII = str.maketrans("åäöÅÄÖ", "aaoAAO")   # OpenCV kan inte rita å/ä/ö


class Engine:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.detector: FaceDetector = create_face_detector(cfg)
        self.emotion = create_emotion_classifier(cfg.model_path(cfg.ferplus_onnx))
        log.info("Detektor: %s · Känslomodell: %s", self.detector.name,
                 self.emotion.name if self.emotion else "saknas")
        self.cloud = CloudAdvisor(cfg)
        self.events = EventBus()
        self.recorder = SessionRecorder(cfg)
        self.speech_retention = SpeechRetention()
        self.events.listeners.append(self.recorder.event)
        self.reports = ReportWriter(cfg, self.cloud)
        self.alerts = EventDetector(cfg, self.events)
        self.persona = Persona(cfg, self.events, self.recorder, self.cloud)
        self.pets = PetObserver(cfg.model_path("pet_deploy.prototxt").parent)
        self.pets_active = False
        self.local_test = False

        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.camera: CameraSource | None = None
        self.mode: ModeSettings | None = None

        self.running = False
        self.layout: RoomLayout | None = None
        self.attraction_enabled = False
        self.started_at: float | None = None
        self.last_error: str | None = None
        self.fps = 0.0
        self.latest: dict | None = None
        self.seq = 0
        self.preview_jpeg: bytes | None = None

    # ------------------------------------------------------------ styrning

    def start(self, mode_key: str, camera_key: str, attraction: bool = False,
              conversation: bool = False, pets: bool = False, layout: dict | None = None,
              local_test: bool = False, retain_speech: bool = False) -> None:
        plan = RoomLayout.parse(layout) if layout is not None else None
        if plan is not None:
            mode_key = plan.mode
        if mode_key not in MODES:
            raise ValueError(f"Okänt läge: {mode_key}")
        if camera_key == "off" and not local_test:
            raise ValueError("Kamera av kräver lokalt helhetstest med samtycke")
        if local_test:
            if camera_key == "thermal_cam" or not self.cfg.audio_enabled:
                raise ValueError("Helhetstest kräver ljud; välj vanlig kamera eller kamera av")
            if self.persona.enroll["collecting"]:
                raise ValueError("Avsluta profilinlärningen först")
            attraction = conversation = False
            pets = self.pets.net is not None and camera_key != "off"
        if conversation and not (MODES[mode_key].report_individuals and self.cfg.audio_enabled and self.cloud.enabled):
            raise ValueError("AI-samtalsminne kräver dialog eller möte, ljud och en aktiv molnnyckel")
        if pets and (self.pets.net is None or camera_key == "thermal_cam"):
            raise ValueError("Husdjursanalys kräver installerad modell och vanlig kamera")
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
            self.layout = plan if camera_key != "off" else None
            self.attraction_enabled = attraction
            self.local_test = local_test
            self.running, self.started_at, self.last_error = True, time.time(), None
            self.latest, self.preview_jpeg, self.fps = None, None, 0.0
        self.pets_active = pets
        self.pets.reset()
        self.alerts.reset()
        self.cloud.reset_session()
        self.persona.start_session(individuals=MODES[mode_key].report_individuals, conversation=conversation, local_test=local_test)
        self.recorder.start(mode_key, camera_key, camera.device, attraction=self.attraction_enabled,
                            conversation=conversation, pets=pets, layout=plan.summary() if plan and camera_key != "off" else None, local_test=local_test)
        self.speech_retention.start(retain_speech and self.cfg.audio_enabled)
        self.events.emit("info", "started", "Analys startad", f"{MODES[mode_key].label} · {camera.describe()}")
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="analys", daemon=True)
        self._thread.start()
        log.info("START läge=%s kamera=%s", mode_key, camera.describe())

    def stop(self, save_speech: bool = False) -> None:
        self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=5)
        self._thread = None
        was_running = False
        with self._lock:
            if self.camera:
                self.camera.close()
                was_running = True
            self.camera = None
            self.layout = None
            self.running = False
            self.attraction_enabled = False
            self.pets_active = False
        if was_running:
            self.events.emit("info", "stopped", "Analys stoppad")
            self._finish_session("stopp", save_speech)
            log.info("STOPP")

    def shutdown(self) -> None:
        self.stop()
        self.detector.close()

    def status(self) -> dict:
        with self._lock:
            active = self.running and self.camera is not None
            return {
                "running": self.running,
                "speech_retention_active": active and self.speech_retention.enabled,
                "local_test": {"supported": True, "camera_off_supported": True, "active": active and self.local_test},
                "layout": {"supported": True, "active": self.layout.summary() if active and self.layout else None},
                "attraction": bool(active and self.attraction_enabled),
                "mode": self.mode.key if self.mode and active else None,
                "camera": self.camera.key if active else None,
                "device_path": self.camera.device if active else None,
                "detector": self.detector.name,
                "emotion_model": self.emotion is not None,
                "fps": round(self.fps, 1),
                "last_error": self.last_error,
                "running_seconds": round(time.time() - self.started_at) if active and self.started_at else 0,
                "seq": self.seq,
                "event_seq": self.events.last_seq,
                "pets": {"available": self.pets.net is not None, "active": active and self.pets_active,
                         "message": self.pets.message if active and self.pets_active else self.pets.error or ""},
                "cloud": {"enabled": self.cloud.enabled and not self.local_test, "providers": self.cloud.providers,
                          "calls_today": self.cloud.usage["calls_today"]},
                **self.persona.status(),
            }

    # ---------------------------------------------------------------- loopen

    def _loop(self) -> None:
        mode, camera = self.mode, self.camera
        assert mode and camera
        tracker = Tracker(max_missed=int(mode.target_fps * 1.5))
        group_history: deque = deque()          # (tid, valens) för trendberäkning
        thermal_history: deque = deque()
        frame_interval = 1.0 / mode.target_fps
        orient = AutoRotate(self.cfg.camera_rotation)
        last_preview = 0.0
        fps_t0, fps_n, errors = time.monotonic(), 0, 0
        failure: str | None = None
        sampler = Sampler() if self.local_test else None

        while not self._stop.is_set():
            t_start = time.monotonic()
            if self.local_test and self.started_at and time.time() - self.started_at > 20 and not self.persona.audio.status()["receiving"]:
                failure = "Helhetstest stoppat: mikrofonanslutning saknas"
                break
            try:
                frame = camera.read()
                if frame is None and not self.local_test:
                    continue
                if frame is None:
                    if camera.key != "off":
                        tracker.update([])
                        self.persona.process_faces(None, time.monotonic(), [])
                        self.persona.observe_mouths(None, time.monotonic(), [])
                    result, drawn = {"kind": "audio" if camera.key == "off" else "faces", "people_count": 0, "group": None, "persons": [],
                                     **self.persona.audio_snapshot(time.monotonic())}, None
                elif camera.is_thermal:
                    result, drawn = self._analyze_thermal(frame, thermal_history)
                    result.update(self.persona.audio_snapshot(time.monotonic()))
                else:
                    frame = orient.apply(frame, self.detector, time.monotonic())
                    result, drawn = self._analyze_faces(frame, mode, tracker, group_history)
                    if self.pets_active:
                        sample = self.pets.sample(frame, result["people_count"])
                        if sample is not None:
                            self.recorder.utterance(sample)
                errors = 0
            except CameraError as e:
                log.error("%s", e)
                failure = str(e)
                break
            except Exception as e:  # noqa: BLE001
                log.exception("Fel i analysen")
                errors += 1
                if errors > 20:
                    failure = f"Analysen kraschade: {e}"
                    break
                continue

            now = time.monotonic()
            fps_n += 1
            if now - fps_t0 >= 2.0:
                self.fps, fps_t0, fps_n = fps_n / (now - fps_t0), now, 0

            result.update(type="analysis", mode=mode.key, camera=camera.key, detector=self.detector.name,
                          fps=round(self.fps, 1), time=round(time.time(), 2))
            if sampler is not None:
                result['diagnostics'] = sampler.sample(now, frame, round(self.fps, 1), camera_enabled=camera.key != "off")
            preview = None
            if drawn is not None and now - last_preview > 0.2:
                last_preview = now
                ok, buf = cv2.imencode(".jpg", drawn, [cv2.IMWRITE_JPEG_QUALITY, 70])
                preview = buf.tobytes() if ok else None
            with self._lock:
                self.seq += 1
                result["seq"] = self.seq
                self.latest = result
                if preview:
                    self.preview_jpeg = preview
                elif drawn is None:
                    self.preview_jpeg = None
            self.recorder.record(result)

            sleep = frame_interval - (time.monotonic() - t_start)
            if sleep > 0:
                self._stop.wait(sleep)

        # Loopen slutade av sig själv (fel) – städa så att appen ser "stoppad".
        if failure and not self._stop.is_set():
            with self._lock:
                self.last_error = failure
                if self.camera:
                    self.camera.close()
                self.camera, self.running = None, False
                self.layout = None
                self.attraction_enabled = False
            self.events.emit("varning", "error", "Analysen avbröts", failure)
            self._finish_session("fel: " + failure)

    def _finish_session(self, reason, save_speech=False):
        pcm = self.speech_retention.finish(save_speech)
        summary, conversation = self.persona.stop_session()
        self.recorder.stop(reason, summary)
        if pcm and self.recorder.path:
            save_session(self.recorder.path, pcm, self.persona.transcriber)
        self.reports.write_later(self.recorder.path, conversation)
        self.local_test = False

    # ------------------------------------------------------- ansikten/känslor

    def _analyze_faces(self, frame, mode: ModeSettings, tracker: Tracker, history: deque):
        h, w = frame.shape[:2]
        now = time.monotonic()
        faces = [f for f in self.detector.detect(frame) if f.size >= mode.min_face_px]
        faces.sort(key=lambda f: f.size, reverse=True)
        faces = faces[: (max(8, mode.max_faces) if self.local_test else mode.max_faces)]
        visible = tracker.update(faces)

        if self.local_test:
            self.persona.process_faces(frame, now, visible)
            self.persona.observe_mouths(frame, now, visible)
            persons = [{"id": t.id, "label": f"Bildspår {t.id}", "is_me": False,
                        "box": [round(v / d, 4) for v, d in zip(t.face.box, (w,h,w,h))]}
                       for t in visible]
            return {"kind": "faces", "people_count": len(visible), "group": None,
                    "persons": persons, "local_test": True, **self.persona.audio_snapshot(now)}, self._draw_faces(frame, visible, None)
        if self.emotion:
            for t in visible:
                t.frames_since_emotion += 1
                if t.frames_since_emotion >= mode.emotion_every:
                    probs = self.emotion.classify(frame, t.face)
                    if probs is not None:
                        t.update_probs(probs, mode.smoothing if t.probs is not None else 1.0)
                        t.frames_since_emotion = 0

        self._apply_cloud(tracker.tracks)
        if self.persona.conversation is None:
            self._ask_cloud(frame, visible, now)
        self.persona.process_faces(frame, now, visible)
        self.persona.observe_mouths(frame, now, visible)

        persons, all_probs, my_probs = [], [], []
        for t in sorted(visible, key=lambda t: (not t.is_me, t.face.box[0])):   # du först, sen vänster→höger
            x1, y1, x2, y2 = t.face.box
            pid, label = self.persona.label(t)
            p = {"id": pid, "label": label, "is_me": t.is_me,
                 "box": [round(x1 / w, 4), round(y1 / h, 4), round(x2 / w, 4), round(y2 / h, 4)],
                 "face_score": round(t.face.score, 3)}
            ep = t.effective_probs()
            if ep is not None:
                p.update(summarize(ep))
                p["uncertain"] = self._is_uncertain(t)
                if not t.history or now - t.history[-1][0] >= 1.0:
                    t.history = [h for h in t.history if now - h[0] <= 30] + [(now, p["valence"], p["arousal"])]
                p["nuances"] = interpret(ep, t.history, now) if t.hits >= 5 else []
                if t.cloud and t.cloud.get("nuance") and time.time() - t.cloud["time"] < 90:
                    p["nuances"] = [{"name": t.cloud["nuance"], "strength": t.cloud["confidence"]}] + [
                        n for n in p["nuances"] if n["name"] != t.cloud["nuance"]][:2]
                (my_probs if t.is_me else all_probs).append(ep)
            if t.cloud and time.time() - t.cloud["time"] < 120:
                p["cloud"] = t.cloud
            if self.attraction_enabled and mode.report_individuals:
                signal = positive_expression(p)
                if signal is not None:
                    p["attraction"] = signal
            persons.append(p)

        group = None
        all_probs = all_probs or my_probs        # gruppen = de andra; bara du i bild → du
        if all_probs:
            g = np.mean(all_probs, axis=0)
            group = summarize(g)
            history.append((now, group["valence"]))
            group["trend"] = _trend(history, now)
            group["uncertain"] = bool(group["confidence"] < self.cfg.uncertain_below)

        self.alerts.on_faces(now, visible, group, len(visible))
        extra = self.persona.after_faces(now, visible, persons)
        result = {
            "kind": "faces",
            "people_count": len(visible),
            "group": group,
            "persons": persons if mode.report_individuals else [p for p in persons if p.get("is_me")],
            **extra,
        }
        return result, self._draw_faces(frame, visible, group)

    def _is_uncertain(self, t: Track) -> bool:
        ep = t.effective_probs()
        return bool(ep is None or float(ep.max()) < self.cfg.uncertain_below or t.hits < 5)

    def _ask_cloud(self, frame, visible: list[Track], now: float) -> None:
        if not self.cloud.enabled:
            return
        candidates = []
        for t in visible:
            ep = t.effective_probs()
            if ep is None or t.hits < 5 or t.face.size < 40:
                t.uncertain_since = None
                continue
            if float(ep.max()) < self.cfg.uncertain_below:
                if t.uncertain_since is None:
                    t.uncertain_since = now
                elif now - t.uncertain_since >= self.cfg.cloud_uncertain_seconds:
                    candidates.append(CloudRequest(t.id, t.face, t.probs.copy()))
            else:
                t.uncertain_since = None
        if self.cloud.maybe_ask(frame, candidates):
            log.info("Frågar moln-AI om %d osäkra ansikten", min(len(candidates), self.cfg.cloud_max_faces_per_call))

    def _apply_cloud(self, tracks: list[Track]) -> None:
        by_id = {t.id: t for t in tracks}
        for v in self.cloud.take_results():
            t = by_id.get(v.track_id)
            if not t or t.probs is None:
                continue
            # Blanda in molnets svar: säkrare svar väger tyngre.
            cloud_vec = np.full(len(EMOTIONS), (1 - v.confidence) / len(EMOTIONS), np.float32)
            cloud_vec[v.emotion_index] += v.confidence
            t.cloud_vec, t.cloud_at = cloud_vec, time.monotonic()
            t.uncertain_since = None
            t.cloud = {"emotion": v.emotion, "confidence": round(v.confidence, 2),
                       "nuance": v.nuance, "provider": v.provider, "time": round(time.time(), 1)}
            self.events.emit("info", "cloud", f"Moln-AI: Person {t.id} {v.emotion}",
                             f"{v.provider}, {v.confidence:.0%} säkerhet", person=t.id, emotion=v.emotion)

    def _draw_faces(self, frame, visible, group):
        img = frame.copy()
        for t in visible:
            x1, y1, x2, y2 = t.face.box
            color = (180, 180, 180)
            text = "Du" if t.is_me else f"P{t.identity or t.id}"
            ep = t.effective_probs()
            if ep is not None:
                v = float(ep @ VALENCE)
                color = (60, 200, 60) if v > 0.2 else (60, 60, 220) if v < -0.2 else (0, 200, 230)
                top = int(np.argmax(ep))
                text += f" {EMOTIONS[top]} {ep[top]:.0%}".translate(_ASCII)
                if t.cloud:
                    text += " *"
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
        self.alerts.on_thermal(now, heat, len(spots))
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
