"""
Ljud från telefonens mikrofon (skickas av appen till WS /audio som 16 kHz, mono, 16-bit).

Här händer tre saker:
  1. Röstaktivitet: vi delar upp ljudet i yttranden (någon pratar → tystnad).
  2. Tonläge per yttrande: tonhöjd, hur mycket rösten varierar, styrka och taltempo.
     Jämförs mot talarens egen baslinje – en naturligt mörk röst är inte "nedstämd".
  3. Yttrandet lämnas vidare (i en egen tråd) till talaridentifiering och tal-till-text.
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from collections import deque
from dataclasses import dataclass, field

import numpy as np

log = logging.getLogger("pi_bridge")

SR = 16000
FRAME = 480                      # 30 ms


@dataclass
class Utterance:
    start: float                 # time.monotonic()
    end: float
    pcm: np.ndarray              # float32 -1..1
    voiced: np.ndarray | None = None   # bara rutorna med tal (för röstigenkänning)
    wall: float = field(default_factory=time.time)
    speaker: str = "okänd"       # "jag" / "annan" / "okänd"
    speaker_score: float | None = None
    generation: int = 0
    speaker_key: str = "okänd"
    speaker_status: str = "insufficient"
    face_id: int | None = None
    face_valence: float | None = None
    prosody: dict | None = None
    tone: dict | None = None
    text: str = ""               # sparas ALDRIG i loggar (bara analysen)
    text_analysis: dict | None = None
    language: str | None = None
    language_probability: float | None = None
    language_auto: bool = False

    @property
    def duration(self) -> float:
        return len(self.pcm) / SR


# ---------------------------------------------------------------- tonläge

def pitch_track(x: np.ndarray, fmin: float = 70, fmax: float = 400) -> np.ndarray:
    """Grundtonen (Hz) per 40 ms-ruta med autokorrelation. 0 = tonlös ruta."""
    n, hop = 640, 320
    lag_min, lag_max = int(SR / fmax), int(SR / fmin)
    out = []
    win = np.hanning(n).astype(np.float32)
    for i in range(0, len(x) - n, hop):
        f = x[i:i + n] * win
        if np.sqrt(np.mean(f ** 2)) < 0.01:
            out.append(0.0)
            continue
        spec = np.fft.rfft(f, 2 * n)
        ac = np.fft.irfft(spec * np.conj(spec))[: n]
        ac /= ac[0] + 1e-9
        seg = ac[lag_min:lag_max]
        k = int(np.argmax(seg))
        out.append(SR / (lag_min + k) if seg[k] > 0.35 else 0.0)
    return np.array(out, np.float32)


def prosody(x: np.ndarray) -> dict:
    """Mått på HUR något sägs, oberoende av orden."""
    f0 = pitch_track(x)
    voiced = f0[f0 > 0]
    frames = x[: len(x) // FRAME * FRAME].reshape(-1, FRAME)
    rms = np.sqrt(np.mean(frames ** 2, axis=1)) + 1e-6
    db = 20 * np.log10(rms)
    speech_db = db[db > db.max() - 30]
    # Taltempo ≈ toppar i ljudstyrkans kurva (stavelsekärnor) per sekund
    env = np.convolve(rms, np.ones(3) / 3, mode="same")
    peaks = np.sum((env[1:-1] > env[:-2]) & (env[1:-1] > env[2:]) & (env[1:-1] > np.median(env) * 1.3))
    dur = len(x) / SR
    semis = 12 * np.log2(voiced / 100.0) if len(voiced) else np.array([0.0])
    return {
        "pitch_hz": round(float(np.median(voiced)), 1) if len(voiced) >= 3 else None,
        "pitch_var": round(float(np.std(semis)), 2) if len(voiced) >= 3 else None,   # halvtoner
        "energy_db": round(float(np.mean(speech_db)), 1),
        "energy_var": round(float(np.std(speech_db)), 2),
        "rate": round(peaks / max(dur, 0.1), 2),                                     # ungefär stavelser/s
        "voiced_ratio": round(len(voiced) / max(len(f0), 1), 2),
    }


class ToneBaseline:
    """Lär sig hur en talare brukar låta och beskriver nya yttranden relativt det."""
    KEYS = ("pitch_hz", "pitch_var", "energy_db", "rate")
    DEFAULTS = {"pitch_hz": (150, 50), "pitch_var": (2.5, 1.0), "energy_db": (-28, 6), "rate": (4.0, 1.2)}
    # Minsta spridning: skillnader mindre än så här är brus, inte känsla.
    MIN_SD = {"pitch_hz": 12.0, "pitch_var": 0.6, "energy_db": 2.5, "rate": 0.7}

    def __init__(self):
        self.values: dict[str, deque] = {k: deque(maxlen=40) for k in self.KEYS}

    def describe(self, p: dict, personal_only: bool = False) -> dict:
        if personal_only and len(self.values["energy_db"]) < 5:
            for k in self.KEYS:
                if p.get(k) is not None:
                    self.values[k].append(p[k])
            return {"arousal": 0.0, "label": "lär in baslinje", "z": {},
                    "baseline_n": len(self.values["energy_db"])}
        z = {}
        for k in self.KEYS:
            v = p.get(k)
            if v is None:
                continue
            hist = self.values[k]
            if len(hist) >= 5:
                mu, sd = float(np.mean(hist)), max(float(np.std(hist)), self.MIN_SD[k])
            else:
                mu, sd = self.DEFAULTS[k]
            z[k] = (v - mu) / sd
        for k in self.KEYS:
            if p.get(k) is not None:
                self.values[k].append(p[k])
        # Aktivering: högre, livligare, starkare, snabbare än vanligt
        arousal = float(np.tanh(np.mean([z.get("pitch_hz", 0) * 0.8, z.get("pitch_var", 0),
                                          z.get("energy_db", 0), z.get("rate", 0) * 0.7]) * 0.9))
        flat = z.get("pitch_var", 0) < -0.8 and z.get("energy_db", 0) < -0.5
        if arousal > 0.45:
            label = "spänd/upprörd" if z.get("energy_db", 0) > 0.8 else "engagerad"
        elif flat:
            label = "låg/monoton"
        elif arousal < -0.35:
            label = "lugn"
        else:
            label = "neutral"
        return {"arousal": round(arousal, 2), "label": label,
                "z": {k: round(v, 2) for k, v in z.items()}, "baseline_n": len(self.values["energy_db"])}


# ------------------------------------------------------------------ hubben

class AudioHub:
    """Tar emot ljudbitar, hittar yttranden och skickar dem vidare i en arbetstråd."""

    def __init__(self, on_utterance, max_seconds: float = 15.0):
        self.on_utterance = on_utterance            # anropas i arbetstråden
        self.default_max_samples = int(max_seconds * SR)
        self.max_samples = self.default_max_samples
        self.pause_frames = 20
        self._feed_lock = threading.Lock()
        self.generation = 0
        self._buf = np.zeros(0, np.float32)
        self._noise: deque = deque(maxlen=200)       # ~6 s av ljudnivåer
        self._speech: list[np.ndarray] = []
        self._flags: list[bool] = []                 # tal eller tystnad per ruta
        self._speech_start = 0.0
        self._silence = 0
        self._voiced = 0
        self._jobs: queue.Queue = queue.Queue(maxsize=8)
        self.connected = False
        self.last_audio = 0.0
        self.speaking = False
        self.level_db = -90.0
        self.dropped = 0
        self.enroll_sink: list | None = None         # röstinlärning: samlar talrutor hit
        threading.Thread(target=self._worker, name="ljud", daemon=True).start()

    def feed(self, data: bytes) -> None:
        """Anropas för varje bit från appen (PCM16 little endian)."""
        with self._feed_lock:
            self.last_audio = time.monotonic()
            x = np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0
            self._buf = np.concatenate([self._buf, x])
            while len(self._buf) >= FRAME:
                frame, self._buf = self._buf[:FRAME], self._buf[FRAME:]
                # Timestamp the end of each frame relative to the arriving audio chunk.
                self._frame(frame, self.last_audio - len(self._buf) / SR)

    def reset_session(self, diarization: bool = False) -> int:
        with self._feed_lock:
            self.generation += 1
            self.max_samples = min(self.default_max_samples, 8 * SR) if diarization else self.default_max_samples
            self.pause_frames = 15 if diarization else 20
            self._buf = np.zeros(0, np.float32)
            self._speech, self._flags = [], []
            self._noise.clear()
            self.speaking, self._silence, self._voiced = False, 0, 0
            self._speech_start = 0.0
            while True:
                try:
                    self._jobs.get_nowait()
                except queue.Empty:
                    break
            return self.generation

    def _frame(self, f: np.ndarray, frame_end: float) -> None:
        db = float(20 * np.log10(np.sqrt(np.mean(f ** 2)) + 1e-6))
        self.level_db = db
        floor = float(np.percentile(self._noise, 20)) if len(self._noise) > 20 else -60.0
        is_speech = db > max(floor + 9, -50)
        if not is_speech:
            self._noise.append(db)

        if self.speaking:
            self._speech.append(f)
            self._flags.append(is_speech)
            if self.enroll_sink is not None and is_speech:
                self.enroll_sink.append(f)
            self._silence = 0 if is_speech else self._silence + 1
            total = len(self._speech) * FRAME
            if self._silence >= self.pause_frames or total >= self.max_samples:  # pausa eller dela långt tal
                self._finish()
        else:
            self._voiced = self._voiced + 1 if is_speech else 0
            self._speech.append(f)
            self._flags.append(is_speech)
            self._speech, self._flags = self._speech[-10:], self._flags[-10:]   # behåll lite förljud
            if self._voiced >= 3:
                self.speaking = True
                self._speech_start = frame_end - len(self._speech) * FRAME / SR
                self._silence = 0

    def _finish(self) -> None:
        trim = max(self._silence - 5, 0)
        frames = self._speech[:-trim] if trim else self._speech
        flags = self._flags[:len(frames)]
        pcm = np.concatenate(frames)
        voiced_frames = [f for f, flag in zip(frames, flags) if flag]
        self.speaking, self._speech, self._flags, self._voiced = False, [], [], 0
        if len(pcm) < 0.5 * SR:
            return
        u = Utterance(start=self._speech_start, end=self._speech_start + len(pcm) / SR, pcm=pcm,
                      voiced=np.concatenate(voiced_frames) if voiced_frames else pcm, generation=self.generation)
        try:
            self._jobs.put_nowait(u)
        except queue.Full:
            self.dropped += 1          # hellre tappa ett yttrande än att halka efter

    def _worker(self) -> None:
        while True:
            u = self._jobs.get()
            try:
                self.on_utterance(u)
            except Exception:  # noqa: BLE001
                log.exception("Fel vid analys av yttrande")

    def status(self) -> dict:
        return {"connected": self.connected, "receiving": time.monotonic() - self.last_audio < 2,
                "speaking": self.speaking, "level_db": round(self.level_db, 1),
                "queue": self._jobs.qsize(), "dropped": self.dropped}
