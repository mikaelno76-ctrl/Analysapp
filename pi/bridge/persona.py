"""
Allt som rör DIG och samtalet: ljud, tal, din profil och relationerna.
Motorn (analyzer.py) anropar några få krokar härifrån.
"""
from __future__ import annotations

import logging
import threading
import time

import numpy as np
import cv2

from .audio import SR, AudioHub, ToneBaseline, Utterance, prosody
from .cloud import CloudAdvisor
from .conversation import Conversation
from .languages import LanguageTracker
from .live_acoustic import LiveAcoustic
from .config import Config
from .diarization import FaceActivity, SpeakerRegistry
from .emotion import VALENCE, summarize
from .events import EventBus
from .identity import (Profile, SessionPeople, align_112, create_face_embedder, create_voice_embedder)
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
        self._session_lock = threading.RLock()
        self.generation = 0
        self.conversation = None
        self.languages = LanguageTracker()
        self.diarization = False
        self.local_test = False
        self.live_acoustic = None
        self.visible_tracks = set()
        self.speakers = self._new_speakers()
        self.face_activity = FaceActivity()
        self._patches = {}
        self._last_mouth_sample = -1e9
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

    def _new_speakers(self):
        return SpeakerRegistry(self.cfg.speaker_match_threshold, self.cfg.speaker_new_below,
                               self.cfg.speaker_match_margin, self.cfg.speaker_max_guests)

    def start_session(self, individuals: bool = True, conversation: bool = False, local_test: bool = False) -> None:
        with self._session_lock:
            self.active = False
            self.local_test = local_test
            self.visible_tracks = set()
            self.live_acoustic = LiveAcoustic(
                self.cfg.use_hailo, on_result=self.recorder.audio_window,
                on_opensmile=self.recorder.opensmile_window if self.cfg.opensmile_research is True else None,
            ) if local_test else None
            self.diarization = bool((individuals or local_test) and self.cfg.speaker_diarization and self.voice_embedder)
            self.generation = self.audio.reset_session(self.diarization)
            self.speakers = self._new_speakers()
            self.face_activity = FaceActivity()
            self._patches.clear()
            self._last_mouth_sample = -1e9
            self.tone = {"jag": ToneBaseline(), "annan": ToneBaseline(), "okänd": ToneBaseline()}
            self._rel_cache = (0.0, {})
            self._last_tone_alert = -1e9
            self.relations.reset()
            self.people = SessionPeople(self.cfg.person_match_threshold)
            self.last_speech = None
            self.me_face_valence, self.me_face_summary = None, None
            self.me_face_seen = -1e9
            self.languages = LanguageTracker()
            self.conversation = Conversation(self.cloud) if conversation else None
            self.active = True

    def stop_session(self) -> tuple[dict, Conversation | None]:
        with self._session_lock:
            self.active = False
            self.generation = self.audio.reset_session()
            if self.enroll["collecting"] == "face":
                self.enroll.update(collecting=None, message="Avbrutet – analysen stoppades")
            summary = self.relations.session_summary() if not self.local_test else {}
            if self.live_acoustic:
                summary["live_acoustic"] = self.live_acoustic.close()
                self.live_acoustic = None
            self.local_test = False
            self.visible_tracks = set()
            if self.diarization:
                summary["speakers"] = self.speakers.summary()
            # Guest voice vectors and visual history never survive the session.
            self.speakers = self._new_speakers()
            self.face_activity = FaceActivity()
            self._patches.clear()
            self.people = SessionPeople(self.cfg.person_match_threshold)
            self.tone.clear()
            self.last_speech = None
            self.diarization = False
            conversation, self.conversation = self.conversation, None
            if conversation:
                conversation.close()
            return summary, conversation

    # ------------------------------------------------------- bild (krok)

    def process_faces(self, frame, now: float, visible: list[Track]) -> None:
        """Ger varje ansikte ett stabilt nummer och känner igen dig. Max 2 vektorer per bildruta."""
        if self.local_test:
            for t in visible:
                t.identity = t.id
            with self._session_lock:
                self.visible_tracks = {t.id for t in visible}
            return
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

    def observe_mouths(self, frame, now, visible):
        if not self.diarization or (not self.face_embedder and not self.local_test) or not self.audio.status()["receiving"] or now - self._last_mouth_sample < 0.12:
            return
        self._last_mouth_sample = now
        samples = {}
        patches = {}
        # Ignore unstable/unaligned faces. Comparing with the upper face limits
        # motion from head movement and camera jitter.
        for t in sorted(visible, key=lambda x: -x.face.size)[:6]:
            if t.hits < 5 or t.face.size < 60 or t.face.landmarks is None:
                continue
            if not t.is_me and t.identity is None:
                continue
            pid = 0 if t.is_me else t.identity
            img = align_112(frame, t.face)
            if img is None:
                continue
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            patch = cv2.resize(gray, (48, 48)).astype(np.float32) / 255.0
            if pid in patches:
                samples.pop(pid, None)
                continue
            patches[pid] = (now, patch, t.id)
            old = self._patches.get(pid)
            if old is None or now - old[0] > 0.4 or old[2] != t.id:
                continue
            delta = np.abs(patch - old[1])
            mouth = float(np.mean(delta[33:44, 13:35]))
            upper = float(np.mean(delta[15:30, 13:35]))
            motion = max(0.0, mouth - upper)
            ep = t.effective_probs()
            valence = float(ep @ VALENCE) if ep is not None and float(ep.max()) >= self.cfg.uncertain_below else None
            samples[pid] = (motion, valence)
        with self._session_lock:
            if self.active and self.diarization:
                self._patches = patches
                self.face_activity.add(now, samples)

    def audio_snapshot(self, now):
        with self._session_lock:
            self.tick_speech_age()
            if self.local_test:
                speakers = self.speakers.summary() if self.diarization else []
                for voice in speakers:
                    if voice['face_id'] not in self.visible_tracks:
                        voice['face_id'] = None
                return {"me": None, "speech": None, "talk": {"speakers": speakers},
                        "live_acoustic": self.live_acoustic.snapshot() if self.live_acoustic else None}
            if now - self._rel_cache[0] > 1:
                self._rel_cache = (now, self.relations.summary(now))
            rel = self._rel_cache[1]
            return {"me": self._me_block(now),
                    "speech": dict(self.last_speech) if self.last_speech else None,
                    "talk": {"share": rel.get("talk_share"), "seconds": rel.get("talk_seconds"),
                             "speakers": self.speakers.summary() if self.diarization else []}}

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
        return self.audio_snapshot(now)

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
            "speaking": not self.diarization and self.audio.speaking and (self.last_speech or {}).get("speaker") == "jag",
        }

    # ----------------------------------------------------- ljud (arbetstråd)

    def _on_utterance(self, u: Utterance) -> None:
        with self._session_lock:
            if self.enroll["collecting"] == "voice" or not self.active or u.generation != self.generation:
                return
            diarization = self.diarization
        u.prosody = prosody(u.pcm)
        pcm = u.voiced if u.voiced is not None else u.pcm
        emb = self.voice_embedder.embed(pcm) if self.voice_embedder and len(pcm) >= SR * (1.2 if diarization else 0.8) else None
        # Long VAD chunks can contain more than one speaker if people switch
        # without silence. Reject the label when first/last windows disagree strongly.
        mixed = False
        if diarization and emb is not None and len(pcm) >= 5 * SR:
            a = self.voice_embedder.embed(pcm[:2 * SR])
            b = self.voice_embedder.embed(pcm[-2 * SR:])
            if a is not None and b is not None and len(a) == len(b):
                mixed = float(np.dot(a, b)) < 0.28
        with self._session_lock:
            if not self.active or u.generation != self.generation:
                return
            u.speaker, u.speaker_score = self._who(u, emb, mixed)
            personal = self.diarization and u.speaker_key != "okänd"
            if self.diarization and u.speaker_key == "okänd":
                u.tone = {"label": "okänd talare", "arousal": 0.0, "baseline_n": 0}
            elif self.local_test:
                u.tone = {"label": "akustiskt mått", "arousal": 0.0, "baseline_n": 0}
            else:
                tone_key = u.speaker_key if personal else u.speaker
                u.tone = self.tone.setdefault(tone_key, ToneBaseline()).describe(u.prosody, personal_only=personal)
            if self.diarization and u.speaker_key != "okänd" and u.speaker_status == "matched":
                candidate = self.face_activity.match(u.start, u.end)
                if u.speaker_key == "jag":
                    u.face_id = 0 if candidate == 0 else None
                else:
                    linked = self.speakers.link(u.speaker_key, candidate)
                    u.face_id = linked if (candidate == linked or (candidate is None and not self.local_test)) else None
                if u.face_id is not None and u.face_id == candidate:
                    u.face_valence = self.face_activity.valence(u.face_id, u.start, u.end)
            if self.local_test:
                # No transcription, cloud, persistent profile, or emotion inference in the test.
                key = u.speaker_key
                seconds = len(pcm) / SR
                self.speakers.record(key, seconds, "akustiskt mått")
                self._record({"type": "speech", "speaker_id": key,
                              "speaker_label": self.speakers.label(key), "speaker_status": u.speaker_status,
                              "duration": round(u.duration, 2), "voiced_seconds": round(seconds, 2),
                              "prosody": u.prosody if key != "okänd" else None,
                              "face_id": u.face_id if u.face_id in self.visible_tracks else None})
                return
        if self.transcriber:
            self.transcriber.retry_if_needed()
        if self.transcriber and self.transcriber.ready:
            t0 = time.monotonic()
            transcript = self.transcriber.transcribe_with_language(u.pcm)
            u.text, u.language, u.language_probability, u.language_auto = (
                transcript.text, transcript.language, transcript.probability, transcript.automatic)
            log.debug("Tal till text %.1f s för %.1f s ljud", time.monotonic() - t0, u.duration)
        u.text_analysis = analyze_text(u.text) if u.text and u.language == "sv" and (
            not u.language_auto or (u.language_probability or 0) >= .8) else None
        with self._session_lock:
            if self.active and u.generation == self.generation:
                self._interpret(u)

    def _who(self, u, emb, mixed=False) -> tuple[str, float | None]:
        if mixed:
            u.speaker_status = "mixed"
            return "okänd", None
        if emb is None:
            return "okänd", None
        score = None if self.local_test else self.profile.voice_score(emb, self.voice_embedder.name)
        if self.diarization:
            u.speaker_key, score, u.speaker_status = self.speakers.identify(
                emb, score, self.cfg.voice_match_threshold)
            if u.speaker_key == "jag":
                return "jag", score
            return ("annan" if u.speaker_key.startswith("voice_") else "okänd"), score
        if score is None:
            return "okänd", None
        return ("jag" if score >= self.cfg.voice_match_threshold else "annan"), round(score, 2)

    def _interpret(self, u: Utterance) -> None:
        now = time.monotonic()
        ta = u.text_analysis or {}
        # Använd endast tidsmässigt underbyggd ansiktsvalens i det nya läget.
        face_v = (u.face_valence if self.diarization else
                  self.me_face_valence if (u.speaker == "jag" and now - self.me_face_seen < 3) else None)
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
        if self.diarization:
            info.update(speaker_id=u.speaker_key, speaker_label=self.speakers.label(u.speaker_key),
                        speaker_status=u.speaker_status, face_id=u.face_id,
                        tone_baseline_n=u.tone.get("baseline_n"))
            voiced_seconds = len(u.voiced) / SR if u.voiced is not None else u.duration
            info["voiced_seconds"] = round(voiced_seconds, 2)
            self.speakers.record(u.speaker_key, voiced_seconds, u.tone["label"])
        if u.language_auto and u.text:
            info["language_auto"] = True
            info.update(self.languages.observe(u.language, u.language_probability, u.duration))
        if self.conversation:
            info["keywords"] = []
            info["mismatch"] = False
            if u.text and u.text.strip():
                speaker = u.speaker_key if self.diarization and u.speaker_status == "matched" else "okänd"
                info.update(self.conversation.add(u.text, speaker, u.end, info.get("language")))
                if speaker != "okänd" and u.face_valence is not None:
                    info["linked_valence"] = round(float(u.face_valence), 2)
        self.last_speech = info
        self.relations.on_utterance(u.speaker, u.start, u.end)
        if u.speaker == "jag" and valence is not None and now - self.me_face_seen > 3:
            self.relations.my_voice_valence(u.end, valence)
        self._record(info)

        if mismatch and not self.conversation:
            self.events.emit("info", "mismatch",
                             f"{'Du' if u.speaker == 'jag' else 'Talaren'}: orden och tonen går isär",
                             "Positiva ord men spänd ton eller min – ironi eller dold känsla?")
        if u.speaker == "jag" and tense and now - self._last_tone_alert > 90:
            self._last_tone_alert = now
            self.events.emit("varning", "my_tone", "Du låter spänd",
                             "Högre, starkare eller snabbare än du brukar")

        # Moln bara vid behov: osäker text av rimlig längd, eller ord och ton i konflikt.
        uncertain = ta.get("words", 0) >= 5 and (ta.get("hits", 0) == 0 or ta.get("confidence", 0) < 0.3)
        # Do not introduce a new cloud trigger or send linked guest-face information.
        cloud_face_v = face_v if u.speaker == "jag" else None
        cloud_mismatch = bool(ta.get("hits") and ta["sentiment"] > 0.3 and
                              ((cloud_face_v is not None and cloud_face_v < -0.2) or tense))
        if not self.conversation and u.text and u.language == "sv" and (cloud_mismatch or uncertain):
            ask = {"text": u.text, "speaker": "the user" if u.speaker == "jag" else "another person",
                   "tone": u.tone["label"].replace("/", " or "),
                   "face": f"valence {cloud_face_v:+.2f}" if cloud_face_v is not None else "not visible"}
            self.cloud.maybe_ask_text(ask, lambda r, i=info, gen=u.generation: self._cloud_text(i, r, gen))

    def _cloud_text(self, info: dict, r: dict | None, gen: int) -> None:
        with self._session_lock:
            if not r or not self.active or gen != self.generation:
                return
            self._apply_cloud_text(info, r)

    def _apply_cloud_text(self, info, r):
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
        if self.local_test:
            raise ValueError("Profilinlärning är avstängd i lokalt helhetstest")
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

    def feed_live_audio(self, data):
        lab = self.live_acoustic
        if self.active and lab is not None:
            lab.feed(data)

    def status(self) -> dict:
        context = self.conversation
        return {"language": {"automatic": bool(self.transcriber and self.transcriber.language == "auto"),
                             "message": self.languages.status() if self.active else ""},
                "conversation": {"active": context is not None,
                                 "available": bool(self.transcriber and self.cloud.enabled),
                                 "message": context.status() if context else ""},
                "audio": self.audio.status(),
                "asr": self.transcriber.status() if self.transcriber else {"ready": False, "disabled": True},
                "profile": {"face": bool(self.profile.face), "voice": bool(self.profile.voice)},
                "diarization": {"available": bool(self.voice_embedder and self.cfg.speaker_diarization),
                                "active": self.diarization}}

    def tick_speech_age(self) -> None:
        if self.conversation:
            self.conversation.tick()
        if self.last_speech:
            self.last_speech["age_s"] = round(time.time() - self.last_speech["wall"])
