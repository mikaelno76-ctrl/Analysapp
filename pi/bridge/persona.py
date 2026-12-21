"""
Allt som rör DIG och samtalet: ljud, tal, din profil och relationerna.
Motorn (analyzer.py) anropar några få krokar härifrån.
"""
from __future__ import annotations

import logging
import threading
import time

import numpy as np

from .audio import SR, AudioHub, ToneBaseline, Utterance, prosody
from .cloud import CloudAdvisor
from .config import Config
from .emotion import VALENCE, summarize
from .events import EventBus
from .identity import (Profile, SessionPeople, create_face_embedder, create_voice_embedder)
from .recorder import SessionRecorder
from .relation import RelationTracker
from .speech import Transcriber, analyze_text
from .tracker import Track

log = logging.getLogger("pi_bridge")

FACE_ENROLL_SECONDS = 4.0
VOICE_ENROLL_SECONDS = 8.0


class Persona:
    def __init__(self, cfg: Config, events: EventBus, recorder: SessionRecorder, cloud: CloudAdvisor):
        self.cfg, self.events, self.recorder, self.cloud = cfg, events, recorder, cloud
        self.profile = Profile(cfg)
        self.face_embedder = create_face_embedder(cfg)
        self.voice_embedder = create_voice_embedder(cfg)
        self.transcriber = (Transcriber(cfg.asr_model, cfg.asr_compute_type, cfg.asr_threads, cfg.asr_language)
                            if cfg.audio_enabled else None)
        self.audio = AudioHub(self._on_utterance)
        self.relations = RelationTracker(events.emit)
        self.people = SessionPeople(cfg.person_match_threshold)
        self.tone = {"jag": ToneBaseline(), "annan": ToneBaseline(), "okänd": ToneBaseline()}
        self.active = False
        self.last_speech: dict | None = None
        self.me_face_valence: float | None = None
        self.me_face_seen = -1e9
        self.me_face_summary: dict | None = None
        self._last_tone_alert = -1e9
        self._rel_cache: tuple[float, dict] = (0.0, {})
        self.enroll = {"collecting": None, "progress": 0.0, "message": "", "started": 0.0}
        self._enroll_faces: list[np.ndarray] = []
        log.info("Jag-profil: ansikte %s, röst %s · ansiktsigenkänning %s · röstigenkänning %s",
                 "ja" if self.profile.face else "nej", "ja" if self.profile.voice else "nej",
                 self.face_embedder.name if self.face_embedder else "saknas",
                 self.voice_embedder.name if self.voice_embedder else "saknas")

    # ------------------------------------------------------------ session

    def start_session(self) -> None:
        self.relations.reset()
        self.people = SessionPeople(self.cfg.person_match_threshold)
        self.last_speech = None
        self.me_face_valence, self.me_face_summary = None, None
        self.active = True

    def stop_session(self) -> dict:
        self.active = False
        if self.enroll["collecting"] == "face":
            self.enroll.update(collecting=None, message="Avbrutet – analysen stoppades")
        return self.relations.session_summary()

    # ------------------------------------------------------- bild (krok)

    def process_faces(self, frame, now: float, visible: list[Track]) -> None:
        """Ger varje ansikte ett stabilt nummer och känner igen dig. Max 2 vektorer per bildruta."""
        if self.enroll["collecting"] == "face":
            self._collect_face(frame, now, visible)
        if not self.face_embedder:
            for t in visible:
                t.identity = t.identity or t.id
            return
        budget = 2
        for t in sorted(visible, key=lambda t: t.emb_at):
            if now - t.emb_at < 2.0 or budget == 0:
                continue
            if t.face.size < 40:
                t.identity = t.identity or t.id
                continue
            emb = self.face_embedder.embed(frame, t.face)
            budget -= 1
            t.emb_at = now
            if emb is None:
                continue
            score = self.profile.face_score(emb, self.face_embedder.name)
            t.me_score = score
            was_me = t.is_me
            t.is_me = score is not None and score >= self.cfg.face_match_threshold
            if not t.is_me and (t.identity is None or was_me):
                t.identity = self.people.identify(emb)
        # Bara en person kan vara "du" – den med högst likhet.
        mes = [t for t in visible if t.is_me]
        if len(mes) > 1:
            best = max(mes, key=lambda t: t.me_score or 0)
            for t in mes:
                if t is not best:
                    t.is_me = False
                    t.identity = t.identity or t.id

    def after_faces(self, now: float, visible: list[Track], persons: list[dict]) -> dict:
        me_val, others = None, {}
        for t in visible:
            ep = t.effective_probs()
            if ep is None:
                continue
            v = float(ep @ VALENCE)
            if t.is_me:
                me_val = v
                self.me_face_valence, self.me_face_seen = v, now
                self.me_face_summary = summarize(ep)
            elif t.identity is not None:
                others[t.identity] = v
        self.relations.update_faces(now, others, me_val)

        # Relationerna räknas om högst en gång per sekund (spegling är lite tyngre).
        if now - self._rel_cache[0] > 1.0:
            self._rel_cache = (now, self.relations.summary(now))
        rel = self._rel_cache[1]
        for p in persons:
            if p.get("is_me"):
                continue
            r = rel.get("people", {}).get(p.get("id"))
            if r:
                p["relation"] = r
        return {
            "me": self._me_block(now),
            "speech": self.last_speech,
            "talk": {"share": rel.get("talk_share"), "seconds": rel.get("talk_seconds")},
        }

    def label(self, t: Track) -> tuple[int, str]:
        if t.is_me:
            return 0, "Du"
        pid = t.identity or t.id
        return pid, f"Person {pid}"

    def _me_block(self, now: float) -> dict:
        face_visible = now - self.me_face_seen < 2.0
        voice = None
        if self.last_speech and self.last_speech.get("speaker") == "jag":
            voice = {k: self.last_speech.get(k) for k in ("tone", "sentiment", "valence", "age_s")}
        return {
            "enrolled": {"face": bool(self.profile.face), "voice": bool(self.profile.voice)},
            "face": self.me_face_summary if face_visible else None,
            "voice": voice,
            "speaking": self.audio.speaking and (self.last_speech or {}).get("speaker") == "jag",
        }

    # ----------------------------------------------------- ljud (arbetstråd)

    def _on_utterance(self, u: Utterance) -> None:
        if self.enroll["collecting"] == "voice" or not self.active:
            return
        u.prosody = prosody(u.pcm)
        u.speaker, u.speaker_score = self._who(u)
        u.tone = self.tone[u.speaker].describe(u.prosody)
        if self.transcriber:
            self.transcriber.retry_if_needed()
        if self.transcriber and self.transcriber.ready:
            t0 = time.monotonic()
            u.text = self.transcriber.transcribe(u.pcm)
            log.debug("Tal till text %.1f s för %.1f s ljud", time.monotonic() - t0, u.duration)
        u.text_analysis = analyze_text(u.text) if u.text else None
        self._interpret(u)

    def _who(self, u: Utterance) -> tuple[str, float | None]:
        if not self.voice_embedder or not self.profile.voice:
            return "okänd", None
        emb = self.voice_embedder.embed(u.voiced if u.voiced is not None else u.pcm)
        if emb is None:
            return "okänd", None
        score = self.profile.voice_score(emb, self.voice_embedder.name)
        if score is None:
            return "okänd", None
        return ("jag" if score >= self.cfg.voice_match_threshold else "annan"), round(score, 2)

    def _interpret(self, u: Utterance) -> None:
        now = time.monotonic()
        ta = u.text_analysis or {}
        # Ansiktet som hör till talaren: ditt om det är du som pratar och syns.
        face_v = self.me_face_valence if (u.speaker == "jag" and now - self.me_face_seen < 3) else None
        parts, weights = [], []
        if ta.get("hits"):
            parts.append(ta["sentiment"])
            weights.append(0.4 + 0.6 * ta["confidence"])
        if face_v is not None:
            parts.append(face_v)
            weights.append(0.6)
        valence = float(np.average(parts, weights=weights)) if parts else None

        # Ord och ton/ansikte som drar åt olika håll = möjlig ironi eller dold känsla.
        tense = u.tone["label"] in ("spänd/upprörd",)
        mismatch = bool(ta.get("hits") and ta["sentiment"] > 0.3 and
                        ((face_v is not None and face_v < -0.2) or tense))

        info = {
            "type": "speech", "speaker": u.speaker, "speaker_score": u.speaker_score,
            "duration": round(u.duration, 1), "tone": u.tone["label"], "arousal": u.tone["arousal"],
            "prosody": u.prosody, "sentiment": ta.get("sentiment"), "text_confidence": ta.get("confidence"),
            "keywords": ta.get("keywords", []), "words": ta.get("words", 0), "question": ta.get("question"),
            "valence": round(valence, 2) if valence is not None else None,
            "mismatch": mismatch, "irony": None, "cloud": None,
            "wall": round(u.wall, 1), "age_s": 0,
        }
        self.last_speech = info
        self.relations.on_utterance(u.speaker, u.start, u.end)
        if u.speaker == "jag" and valence is not None and now - self.me_face_seen > 3:
            self.relations.my_voice_valence(now, valence)
        self._record(info)

        if mismatch:
            self.events.emit("info", "mismatch",
                             f"{'Du' if u.speaker == 'jag' else 'Talaren'}: orden och tonen går isär",
                             "Positiva ord men spänd ton eller min – ironi eller dold känsla?")
        if u.speaker == "jag" and tense and now - self._last_tone_alert > 90:
            self._last_tone_alert = now
            self.events.emit("varning", "my_tone", "Du låter spänd",
                             "Högre, starkare eller snabbare än du brukar")

        # Moln bara vid behov: osäker text av rimlig längd, eller ord och ton i konflikt.
        uncertain = ta.get("words", 0) >= 5 and (ta.get("hits", 0) == 0 or ta.get("confidence", 0) < 0.3)
        if u.text and (mismatch or uncertain):
            ask = {"text": u.text, "speaker": "the user" if u.speaker == "jag" else "another person",
                   "tone": u.tone["label"].replace("/", " or "),
                   "face": f"valence {face_v:+.2f}" if face_v is not None else "not visible"}
            self.cloud.maybe_ask_text(ask, lambda r, i=info: self._cloud_text(i, r))

    def _cloud_text(self, info: dict, r: dict | None) -> None:
        if not r:
            return
        info["cloud"] = {"sentiment": r["s"], "emotion": r["e"], "provider": r["provider"]}
        info["irony"] = r["i"]
        info["valence"] = round(0.4 * (info["valence"] or 0) + 0.6 * r["s"], 2)
        who = "Du" if info["speaker"] == "jag" else "Talaren"
        if r["i"]:
            self.events.emit("info", "irony", f"{who} lät ironisk", f"Moln-AI ({r['provider']})")
        self._record({"type": "speech_cloud", "wall": info["wall"], "cloud": info["cloud"], "irony": r["i"]})

    def _record(self, info: dict) -> None:
        # Loggen får analysen och nyckelorden – aldrig hela texten.
        self.recorder.utterance({k: v for k, v in info.items() if k not in ("age_s",)})

    # ------------------------------------------------------------ inlärning

    def enroll_start(self, kind: str, running: bool) -> None:
        if kind == "face":
            if not running:
                raise ValueError("Starta analysen först och titta in i kameran")
            if not self.face_embedder:
                raise ValueError("Ansiktsigenkänning saknas på Pi:n (kör setup_pi.sh)")
            self._enroll_faces = []
            self.enroll.update(collecting="face", progress=0.0, started=time.monotonic(),
                               message="Titta in i kameran och vrid lite på huvudet")
        elif kind == "voice":
            if not self.audio.status()["receiving"]:
                raise ValueError("Slå på mikrofonen i appen först")
            if not self.voice_embedder:
                raise ValueError("Röstmodellen saknas på Pi:n (kör setup_pi.sh)")
            self.audio.enroll_sink = []
            self.enroll.update(collecting="voice", progress=0.0, started=time.monotonic(),
                               message="Prata på i ungefär 10 sekunder – läs gärna något högt")
            threading.Thread(target=self._collect_voice, daemon=True).start()
        else:
            raise ValueError("Okänd typ – använd face eller voice")

    def _collect_face(self, frame, now: float, visible: list[Track]) -> None:
        if not visible:
            self.enroll["message"] = "Ser inget ansikte – titta in i kameran"
            return
        if len(visible) > 1:
            self.enroll["message"] = "Bara du ska synas i bild under inlärningen"
            return
        emb = self.face_embedder.embed(frame, visible[0].face)
        if emb is not None:
            self._enroll_faces.append(emb)
        elapsed = now - self.enroll["started"]
        self.enroll["progress"] = round(min(1.0, elapsed / FACE_ENROLL_SECONDS), 2)
        if elapsed >= FACE_ENROLL_SECONDS:
            if len(self._enroll_faces) < 5:
                self.enroll.update(collecting=None, message="För få bra bilder – försök igen i bättre ljus")
                return
            pick = self._enroll_faces[:: max(1, len(self._enroll_faces) // 10)][:10]
            self.profile.face, self.profile.face_model = pick, self.face_embedder.name
            self.profile.save()
            self.enroll.update(collecting=None, progress=1.0, message="Ditt ansikte är inlagt ✓")
            self.events.emit("info", "enrolled", "Ditt ansikte är inlagt", f"{len(pick)} vinklar sparade")

    def _collect_voice(self) -> None:
        deadline = time.monotonic() + 40
        need = int(VOICE_ENROLL_SECONDS * SR)
        while time.monotonic() < deadline:
            got = sum(len(f) for f in (self.audio.enroll_sink or []))
            self.enroll["progress"] = round(min(1.0, got / need), 2)
            if got >= need:
                break
            time.sleep(0.3)
        frames, self.audio.enroll_sink = self.audio.enroll_sink or [], None
        pcm = np.concatenate(frames) if frames else np.zeros(0, np.float32)
        if len(pcm) < need * 0.7:
            self.enroll.update(collecting=None, message="Hörde för lite tal – försök igen och prata lite längre")
            return
        chunk = 3 * SR
        embs = [e for e in (self.voice_embedder.embed(pcm[i:i + chunk])
                            for i in range(0, len(pcm) - chunk + 1, chunk)) if e is not None]
        if not embs:
            self.enroll.update(collecting=None, message="Kunde inte göra en röstprofil – försök igen")
            return
        self.profile.voice, self.profile.voice_model = embs, self.voice_embedder.name
        self.profile.save()
        self.enroll.update(collecting=None, progress=1.0, message="Din röst är inlagd ✓")
        self.events.emit("info", "enrolled", "Din röst är inlagd", f"{len(embs)} röstprov sparade")

    def enroll_status(self) -> dict:
        return {**{k: v for k, v in self.enroll.items() if k != "started"},
                "face": bool(self.profile.face), "voice": bool(self.profile.voice),
                "face_model": self.face_embedder.name if self.face_embedder else None,
                "voice_model": self.voice_embedder.name if self.voice_embedder else None}

    def status(self) -> dict:
        return {"audio": self.audio.status(),
                "asr": self.transcriber.status() if self.transcriber else {"ready": False, "disabled": True},
                "profile": {"face": bool(self.profile.face), "voice": bool(self.profile.voice)}}

    def tick_speech_age(self) -> None:
        if self.last_speech:
            self.last_speech["age_s"] = round(time.time() - self.last_speech["wall"])
