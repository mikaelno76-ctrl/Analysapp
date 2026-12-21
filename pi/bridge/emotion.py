"""
Känsloläsning per ansikte med FER+ (8 känslor), körs på Pi:ns processor.
Ansiktet rätas upp med ögonpunkterna först – det ger märkbart bättre träffar.
"""
from __future__ import annotations

import logging
import math

import cv2
import numpy as np

from .detectors import Face

log = logging.getLogger("pi_bridge")

# Ordningen måste matcha modellens utdata.
EMOTIONS = ["neutral", "glad", "förvånad", "ledsen", "arg", "äcklad", "rädd", "föraktfull"]

# Valens: hur positiv känslan är (-1..1). Aktivering: hur laddad/energisk (-1..1).
VALENCE = np.array([0.0, 1.0, 0.2, -0.8, -1.0, -0.9, -0.7, -0.6], np.float32)
AROUSAL = np.array([-0.3, 0.5, 0.9, -0.4, 0.8, 0.4, 0.8, 0.0], np.float32)


def softmax(x: np.ndarray) -> np.ndarray:
    e = np.exp(x - x.max())
    return e / e.sum()


class EmotionClassifier:
    name = "ferplus"

    def __init__(self, onnx_path: str):
        self.net = cv2.dnn.readNetFromONNX(onnx_path)
        self.net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
        self.net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)

    def classify(self, frame_bgr: np.ndarray, face: Face) -> np.ndarray | None:
        crop = aligned_face(frame_bgr, face, 64)
        if crop is None:
            return None
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY).astype(np.float32)
        self.net.setInput(gray.reshape(1, 1, 64, 64))
        return softmax(self.net.forward().reshape(-1)[: len(EMOTIONS)])


def aligned_face(frame: np.ndarray, face: Face, size: int) -> np.ndarray | None:
    x1, y1, x2, y2 = face.box
    w, h = x2 - x1, y2 - y1
    if w < 8 or h < 8:
        return None
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    side = max(w, h) * 1.1
    angle = 0.0
    if face.landmarks is not None:
        (lx, ly), (rx, ry) = face.landmarks[0], face.landmarks[1]
        angle = math.degrees(math.atan2(ry - ly, rx - lx))
        if abs(angle) > 45:      # orimligt – lita inte på punkterna
            angle = 0.0
    m = cv2.getRotationMatrix2D((cx, cy), angle, size / side)
    m[0, 2] += size / 2 - cx
    m[1, 2] += size / 2 - cy
    return cv2.warpAffine(frame, m, (size, size), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def summarize(probs: np.ndarray) -> dict:
    """Gör om sannolikheter till något läsbart."""
    top = int(np.argmax(probs))
    return {
        "dominant": EMOTIONS[top],
        "confidence": round(float(probs[top]), 3),
        "valence": round(float(probs @ VALENCE), 3),
        "arousal": round(float(probs @ AROUSAL), 3),
        "emotions": {e: round(float(p), 3) for e, p in zip(EMOTIONS, probs)},
    }


def create_emotion_classifier(path) -> EmotionClassifier | None:
    if not path.exists():
        log.warning("Saknar känslomodellen %s – bara ansikten räknas (kör setup_pi.sh)", path)
        return None
    try:
        return EmotionClassifier(str(path))
    except Exception as e:  # noqa: BLE001
        log.error("Känslomodellen gick inte att ladda: %s", e)
        return None
