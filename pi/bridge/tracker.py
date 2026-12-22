"""
Enkel följning av ansikten mellan bildrutor, så att "Person 1" förblir samma
person och känslokurvan kan jämnas ut över tid i stället för att fladdra.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np

from .detectors import Face


@dataclass
class Track:
    id: int
    face: Face
    probs: np.ndarray | None = None
    hits: int = 1
    missed: int = 0
    frames_since_emotion: int = 10**6
    uncertain_since: float | None = None           # när personen blev osäker (för moln-AI)
    cloud: dict | None = None                       # senaste svaret från moln-AI
    cloud_vec: np.ndarray | None = None             # molnets svar som sannolikheter
    cloud_at: float = 0.0                           # när svaret kom (time.monotonic)
    identity: int | None = None                     # stabilt personnummer i sessionen
    is_me: bool = False                             # ansiktet matchar din profil
    me_score: float | None = None
    history: list = field(default_factory=list)      # (tid, valens, aktivering) för nyanser
    emb_at: float = -1e9                            # när ansiktsvektorn senast räknades

    def effective_probs(self, hold_s: float = 90.0) -> np.ndarray | None:
        """Lokala känslor, med molnets svar inblandat medan det är färskt (klingar av)."""
        if self.probs is None:
            return None
        if self.cloud_vec is None:
            return self.probs

        weight = 0.7 * max(0.0, 1.0 - (time.monotonic() - self.cloud_at) / hold_s)
        if weight <= 0:
            return self.probs
        return (1 - weight) * self.probs + weight * self.cloud_vec

    def update_probs(self, new: np.ndarray, alpha: float) -> None:
        self.probs = new if self.probs is None else (1 - alpha) * self.probs + alpha * new


def iou(a, b) -> float:
    ix1, iy1, ix2, iy2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


class Tracker:
    def __init__(self, max_missed: int = 15):
        self.tracks: list[Track] = []
        self.max_missed = max_missed
        self._next_id = 1

    def update(self, faces: list[Face]) -> list[Track]:
        """Matchar nya ansikten mot befintliga spår. Returnerar spåren som syns nu."""
        pairs = []
        for ti, t in enumerate(self.tracks):
            for fi, f in enumerate(faces):
                score = iou(t.face.box, f.box)
                if score < 0.2:   # tillåt snabbare rörelse: jämför mittpunkter
                    tc = np.array([(t.face.box[0] + t.face.box[2]) / 2, (t.face.box[1] + t.face.box[3]) / 2])
                    fc = np.array([(f.box[0] + f.box[2]) / 2, (f.box[1] + f.box[3]) / 2])
                    if np.linalg.norm(tc - fc) < 0.6 * max(t.face.size, 1):
                        score = 0.2
                if score >= 0.2:
                    pairs.append((score, ti, fi))
        pairs.sort(reverse=True)

        used_t, used_f, visible = set(), set(), []
        for _, ti, fi in pairs:
            if ti in used_t or fi in used_f:
                continue
            used_t.add(ti)
            used_f.add(fi)
            t = self.tracks[ti]
            t.face, t.hits, t.missed = faces[fi], t.hits + 1, 0
            visible.append(t)

        for ti, t in enumerate(self.tracks):
            if ti not in used_t:
                t.missed += 1
        self.tracks = [t for t in self.tracks if t.missed <= self.max_missed]

        for fi, f in enumerate(faces):
            if fi not in used_f:
                t = Track(id=self._next_id, face=f)
                self._next_id += 1
                self.tracks.append(t)
                visible.append(t)
        return visible
