"""
Vänder bilden rätt. Telefonens kamerabild kommer ofta liggande, och då missar
detektorn ansikten. Här provas de fyra vändningarna och den där ansiktet
känns igen säkrast används.
"""
from __future__ import annotations

import logging

import cv2
import numpy as np

log = logging.getLogger("pi_bridge")

_CODES = {0: None, 90: cv2.ROTATE_90_CLOCKWISE, 180: cv2.ROTATE_180, 270: cv2.ROTATE_90_COUNTERCLOCKWISE}
CHECK_EVERY = 3.0       # sekunder mellan jämförelserna
MARGIN = 0.05           # så mycket bättre måste en annan vändning vara


def rotate(frame: np.ndarray, angle: int) -> np.ndarray:
    return frame if angle == 0 else cv2.rotate(frame, _CODES[angle])


def _upright(face) -> float:
    """Träffsäkerheten, men sänkt om munnen inte ligger under ögonen."""
    lm = face.landmarks
    if lm is not None and (lm[3:5, 1].mean() - lm[0:2, 1].mean()) < 0.15 * face.size:
        return face.score * 0.6
    return face.score


class AutoRotate:
    def __init__(self, setting="auto"):
        self.fixed = None if str(setting) == "auto" else int(setting) % 360
        self.angle = self.fixed or 0
        self._checked = -1e9

    def apply(self, frame: np.ndarray, detector, now: float) -> np.ndarray:
        current = rotate(frame, self.angle)
        if self.fixed is not None or now - self._checked < CHECK_EVERY:
            return current
        self._checked = now

        def score(img):
            return max((_upright(f) for f in detector.detect(img)), default=0.0)

        here = score(current)
        others = {a: score(rotate(frame, a)) for a in _CODES if a != self.angle}
        best = max(others, key=others.get)
        if others[best] >= 0.5 and others[best] > here + MARGIN:
            log.info("Vänder bilden %d grader (träff %.2f mot %.2f)", best, others[best], here)
            self.angle = best
            return rotate(frame, best)
        return current
