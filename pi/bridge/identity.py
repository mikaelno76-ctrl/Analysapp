"""
Vem är vem?

  * Ansikten blir en "fingeravtrycksvektor": ArcFace på Hailo-8 (eller SFace på
    processorn som reserv). Samma person ger nästan samma vektor.
  * Röster blir en vektor med WeSpeaker (ONNX, på processorn).
  * Din profil ("jag") sparas lokalt i profiles/me.json – lämnar aldrig Pi:n.
  * Andra personer får ett stabilt nummer under sessionen, även om de tittar
    bort en stund (det gör "hållning mot mig över tid" möjlig).
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import cv2
import numpy as np

from .config import Config
from .detectors import Face, HailoModel

log = logging.getLogger("pi_bridge")

# Standardpositioner för ögon, näsa och mungipor i en 112×112 ansiktsbild.
TEMPLATE_112 = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
                         [41.5493, 92.3655], [70.7299, 92.2041]], np.float32)


def _norm(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, np.float32).reshape(-1)
    return v / (np.linalg.norm(v) + 1e-9)


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(_norm(a), _norm(b)))


def align_112(frame: np.ndarray, face: Face) -> np.ndarray | None:
    if face.landmarks is not None:
        m, _ = cv2.estimateAffinePartial2D(np.asarray(face.landmarks, np.float32), TEMPLATE_112)
        if m is not None:
            return cv2.warpAffine(frame, m, (112, 112), borderMode=cv2.BORDER_REPLICATE)
    x1, y1, x2, y2 = face.box
    side = max(x2 - x1, y2 - y1)
    if side < 20:
        return None
    cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
    crop = frame[max(0, cy - side // 2):cy + side // 2, max(0, cx - side // 2):cx + side // 2]
    return cv2.resize(crop, (112, 112)) if crop.size else None


# ---------------------------------------------------------------- ansikten

class FaceEmbedder:
    name = "?"

    def embed(self, frame: np.ndarray, face: Face) -> np.ndarray | None:
        raise NotImplementedError


class HailoArcFace(FaceEmbedder):
    name = "hailo8-arcface"

    def __init__(self, hef: str):
        self.model = HailoModel(hef)

    def embed(self, frame, face):
        img = align_112(frame, face)
        if img is None:
            return None
        out = self.model.run(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
        return _norm(next(iter(out.values())))


class SFaceEmbedder(FaceEmbedder):
    name = "cpu-sface"

    def __init__(self, onnx: str):
        self.rec = cv2.FaceRecognizerSF.create(onnx, "")

    def embed(self, frame, face):
        img = align_112(frame, face)
        return None if img is None else _norm(self.rec.feature(img))


def create_face_embedder(cfg: Config) -> FaceEmbedder | None:
    hef = cfg.model_path(cfg.arcface_hef)
    if cfg.use_hailo and hef.exists():
        try:
            return HailoArcFace(str(hef))
        except Exception as e:  # noqa: BLE001
            log.error("ArcFace på Hailo gick inte (%s) – provar SFace", e)
    onnx = cfg.model_path(cfg.sface_onnx)
    if onnx.exists():
        try:
            return SFaceEmbedder(str(onnx))
        except Exception as e:  # noqa: BLE001
            log.error("SFace gick inte att ladda: %s", e)
    log.warning("Ingen ansiktsigenkänning – 'jag' kan inte kännas igen på bild (kör setup_pi.sh)")
    return None


# ------------------------------------------------------------------ röster

def kaldi_fbank(pcm: np.ndarray, sr: int = 16000, n_mels: int = 80) -> np.ndarray:
    """Kaldi-lik log-mel-fbank (25 ms/10 ms, povey-fönster) som WeSpeaker förväntar sig."""
    x = pcm.astype(np.float32) * 32768.0
    n, hop, nfft = 400, 160, 512
    if len(x) < n:
        x = np.pad(x, (0, n - len(x)))
    count = 1 + (len(x) - n) // hop
    idx = np.arange(n)[None, :] + hop * np.arange(count)[:, None]
    frames = x[idx]
    frames = frames - frames.mean(axis=1, keepdims=True)
    frames = np.concatenate([frames[:, :1], frames[:, 1:] - 0.97 * frames[:, :-1]], axis=1)
    povey = np.power(0.5 - 0.5 * np.cos(2 * np.pi * np.arange(n) / (n - 1)), 0.85)
    power = np.abs(np.fft.rfft(frames * povey, nfft)) ** 2

    def mel(f):
        return 1127.0 * np.log(1.0 + f / 700.0)
    lo, hi = mel(20.0), mel(sr / 2)
    centers = np.linspace(lo, hi, n_mels + 2)
    fft_mel = mel(np.arange(nfft // 2 + 1) * sr / nfft)
    fb = np.zeros((n_mels, nfft // 2 + 1), np.float32)
    for m in range(n_mels):
        left, c, right = centers[m], centers[m + 1], centers[m + 2]
        up = (fft_mel - left) / (c - left)
        down = (right - fft_mel) / (right - c)
        fb[m] = np.maximum(0, np.minimum(up, down))
    feats = np.log(np.maximum(power @ fb.T, np.finfo(np.float32).eps))
    return (feats - feats.mean(axis=0, keepdims=True)).astype(np.float32)


class VoiceEmbedder:
    name = "wespeaker-resnet34"

    def __init__(self, onnx: str, threads: int = 1):
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        self.sess = ort.InferenceSession(onnx, opts, providers=["CPUExecutionProvider"])
        self.input = self.sess.get_inputs()[0].name

    def embed(self, pcm: np.ndarray) -> np.ndarray | None:
        if len(pcm) < 16000 * 0.8:                   # för kort för en pålitlig röstvektor
            return None
        feats = kaldi_fbank(pcm)[None, :, :]
        out = self.sess.run(None, {self.input: feats})[0]
        return _norm(out)


def create_voice_embedder(cfg: Config) -> VoiceEmbedder | None:
    path = cfg.model_path(cfg.speaker_onnx)
    if not path.exists():
        log.warning("Saknar röstmodellen %s – 'jag' kan inte kännas igen på rösten", path.name)
        return None
    try:
        return VoiceEmbedder(str(path))
    except Exception as e:  # noqa: BLE001
        log.error("Röstmodellen gick inte att ladda: %s", e)
        return None


# ---------------------------------------------------------------- profilen

class Profile:
    """Din sparade profil. Vektorer från olika modeller går inte att jämföra – modellnamnet sparas med."""

    def __init__(self, cfg: Config):
        self.path = Path(cfg.profiles_dir) / "me.json"
        self.face: list[np.ndarray] = []
        self.face_model: str | None = None
        self.voice: list[np.ndarray] = []
        self.voice_model: str | None = None
        self.load()

    def load(self) -> None:
        try:
            d = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return
        self.face = [np.array(v, np.float32) for v in d.get("face", [])]
        self.face_model = d.get("face_model")
        self.voice = [np.array(v, np.float32) for v in d.get("voice", [])]
        self.voice_model = d.get("voice_model")

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({
            "face": [v.round(5).tolist() for v in self.face], "face_model": self.face_model,
            "voice": [v.round(5).tolist() for v in self.voice], "voice_model": self.voice_model,
            "updated": time.strftime("%Y-%m-%d %H:%M"),
        }))
        self.path.chmod(0o600)

    def clear(self, kind: str | None = None) -> None:
        if kind in (None, "face"):
            self.face, self.face_model = [], None
        if kind in (None, "voice"):
            self.voice, self.voice_model = [], None
        self.save()

    def face_score(self, emb: np.ndarray, model: str) -> float | None:
        if not self.face or model != self.face_model:
            return None
        return max(cosine(emb, v) for v in self.face)

    def voice_score(self, emb: np.ndarray, model: str) -> float | None:
        if not self.voice or model != self.voice_model:
            return None
        return max(cosine(emb, v) for v in self.voice)


class SessionPeople:
    """Ger andra personer stabila nummer under en session ("Person 2" förblir Person 2)."""

    def __init__(self, threshold: float):
        self.threshold = threshold
        self.people: list[tuple[int, np.ndarray, int]] = []     # (nummer, medelvektor, antal)
        self._next = 1

    def identify(self, emb: np.ndarray) -> int:
        best, best_i = -1.0, -1
        for i, (_pid, mean, _n) in enumerate(self.people):
            s = cosine(emb, mean)
            if s > best:
                best, best_i = s, i
        if best >= self.threshold:
            pid, mean, n = self.people[best_i]
            self.people[best_i] = (pid, _norm(mean * min(n, 20) + emb), n + 1)
            return pid
        pid = self._next
        self._next += 1
        self.people.append((pid, emb, 1))
        return pid
