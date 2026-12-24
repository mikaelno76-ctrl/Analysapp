"""Anonymous, session-local speaker clusters and conservative audiovisual links.

Thresholds are starting points, not calibrated probabilities. No voice
embeddings, mouth images or persistent guest identifiers are exported.
"""
from __future__ import annotations

from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field

import numpy as np


def unit(vector):
    if vector is None:
        return None
    v = np.asarray(vector, dtype=np.float32).reshape(-1)
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-8 and np.isfinite(n) else None


@dataclass
class Speaker:
    key: str
    centroid: np.ndarray
    samples: int = 1
    seconds: float = 0.0
    utterances: int = 0
    tone: str = ""
    face_votes: Counter = field(default_factory=Counter)
    face_id: int | None = None
    conflicts: int = 0


class SpeakerRegistry:
    def __init__(self, threshold=0.62, new_below=0.40, margin=0.10, max_guests=6):
        self.threshold, self.new_below, self.margin = threshold, new_below, margin
        self.max_guests = max_guests
        self.guests: dict[str, Speaker] = {}
        self.stats: dict[str, dict] = {}

    def identify(self, embedding, own_score=None, own_threshold=0.55):
        """Return (anonymous voice key, cosine score, observation status).
        Uncertain observations neither update nor create a cluster."""
        v = unit(embedding)
        if v is None:
            return "okänd", None, "insufficient"
        ranks = sorted(((float(np.dot(v, s.centroid)), key)
                        for key, s in self.guests.items() if s.centroid.shape == v.shape), reverse=True)
        best, key = ranks[0] if ranks else (-1.0, None)
        second = ranks[1][0] if len(ranks) > 1 else -1.0
        own = own_score if own_score is not None and np.isfinite(own_score) else -1.0
        if own >= own_threshold and own - best >= self.margin:
            return "jag", round(own, 3), "matched"
        if best >= self.threshold and best - max(second, own) >= self.margin:
            s = self.guests[key]
            s.centroid = unit(s.centroid * min(s.samples, 12) + v)
            s.samples += 1
            return key, round(best, 3), "matched"
        own_uncertain = own >= max(self.new_below, own_threshold - 0.08)
        if best >= self.new_below or own_uncertain or len(self.guests) >= self.max_guests:
            return "okänd", round(max(best, own), 3), "ambiguous"
        key = f"voice_{len(self.guests) + 1}"
        self.guests[key] = Speaker(key, v)
        return key, None, "new"

    def link(self, key, candidate):
        """Require two distinct consistent utterances; reject competing links.
        Do not silently relabel a confirmed voice on contradictory evidence."""
        s = self.guests.get(key)
        if s is None or candidate is None or candidate == 0:
            return s.face_id if s else None
        if any(other.face_id == candidate for k, other in self.guests.items() if k != key):
            return s.face_id
        if s.face_id is not None:
            if s.face_id != candidate:
                s.conflicts += 1
                if s.conflicts >= 2:
                    s.face_id = None
                    s.face_votes.clear()
                    s.conflicts = 0
            else:
                s.conflicts = 0
            return s.face_id
        s.face_votes[candidate] += 1
        ranked = s.face_votes.most_common(2)
        if ranked[0][1] >= 2 and (len(ranked) == 1 or ranked[0][1] >= ranked[1][1] + 2):
            s.face_id = ranked[0][0]
        return s.face_id

    @staticmethod
    def label(key):
        if key == "jag":
            return "Du"
        if key.startswith("voice_"):
            return f"Röst {key.split('_')[-1]}"
        return "Okänd talare"

    def record(self, key, seconds, tone):
        stats = self.stats.setdefault(key, {"seconds": 0.0, "utterances": 0, "tone": ""})
        stats["seconds"] += max(0.0, seconds)
        stats["utterances"] += 1
        stats["tone"] = tone

    def summary(self):
        total = sum(s["seconds"] for s in self.stats.values())
        out = []
        for key, s in sorted(self.stats.items(), key=lambda item: (-item[1]["seconds"], item[0])):
            guest = self.guests.get(key)
            out.append({"id": key, "label": self.label(key), "seconds": round(s["seconds"], 1),
                        "share": round(s["seconds"] / total, 3) if total else 0,
                        "utterances": s["utterances"], "tone": s["tone"],
                        "face_id": guest.face_id if guest else (0 if key == "jag" else None),
                        "observations": guest.samples if guest else 0})
        return out


class FaceActivity:
    """Timestamped mouth motion (not lip-reading), without retained images.

    A candidate must cover enough of the utterance with a clear advantage
    over other visible faces. The scores are heuristic, not confidence %.
    """
    def __init__(self):
        self.rows = deque(maxlen=2400)

    def add(self, now, samples):
        self.rows.append((now, dict(samples)))
        while self.rows and now - self.rows[0][0] > 120:
            self.rows.popleft()

    def match(self, start, end):
        # Capture/USB latency is uncertain, allow a little end/start slack.
        rows = [(t, r) for t, r in self.rows if start - 0.15 <= t <= end + 0.15]
        if len(rows) < 6 or end - start < 0.8:
            return None
        by_id = defaultdict(list)
        for t, row in rows:
            for pid, (motion, valence) in row.items():
                by_id[pid].append((t, motion, valence))
        ranks = []
        for pid, samples in by_id.items():
            if len(samples) < max(6, len(rows) * 0.65):
                continue
            if samples[-1][0] - samples[0][0] < min(0.6, (end - start) * 0.55):
                continue
            motion = float(np.mean([m for _, m, _ in samples]))
            ranks.append((motion, pid))
        ranks.sort(reverse=True)
        if not ranks:
            return None
        best, pid = ranks[0]
        runner = ranks[1][0] if len(ranks) > 1 else 0.0
        if best < 0.025 or best - runner < 0.013 or best < runner * 1.5:
            return None
        return pid

    def valence(self, pid, start, end):
        values = [r[pid][1] for t, r in self.rows if start <= t <= end and pid in r and r[pid][1] is not None]
        return float(np.mean(values)) if len(values) >= 3 else None
