"""
Jag-läget: andras känslor i relation till dig.

  * Reaktion:  hur ändras en persons stämning de närmaste sekunderna efter att
               du pratat, jämfört med strax innan du började?
  * Spegling:  följer personens stämning din? (korrelation över senaste minuten,
               med upp till 3 s fördröjning – folk speglar med eftersläpning)
  * Hållning:  utjämnad bild av hur personen är mot dig över hela samtalet,
               och om den blir varmare eller kallare.
  * Taltid:    hur stor del av pratet som är ditt.
"""
from __future__ import annotations

import threading
import time
from collections import deque

import numpy as np


class PersonRelation:
    def __init__(self):
        self.series: deque = deque(maxlen=600)       # (tid, valens) ~ senaste 10 min
        self.reactions: list[float] = []
        self.attitude: float | None = None
        self.attitude_hist: deque = deque(maxlen=200)

    def mean_between(self, t0: float, t1: float) -> float | None:
        vals = [v for t, v in self.series if t0 <= t <= t1]
        return float(np.mean(vals)) if len(vals) >= 2 else None


class RelationTracker:
    def __init__(self, emit):
        self.emit = emit                             # EventBus.emit
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with getattr(self, "_lock", threading.Lock()):
            self.people: dict[int, PersonRelation] = {}
            self.me_series: deque = deque(maxlen=600)
            self.pending: list[tuple[float, float, float]] = []   # (utvärdera_vid, start, slut)
            self.talk = {"jag": 0.0, "andra": 0.0}
            self.last_tick = 0.0

    # ------------------------------------------------------------ indata

    def update_faces(self, now: float, others: dict[int, float], me_valence: float | None) -> None:
        with self._lock:
            for pid, v in others.items():
                self.people.setdefault(pid, PersonRelation()).series.append((now, v))
            if me_valence is not None:
                self.me_series.append((now, me_valence))
            self._tick(now)

    def my_voice_valence(self, now: float, valence: float) -> None:
        """När ditt ansikte inte syns får rösten och orden representera din stämning."""
        with self._lock:
            self.me_series.append((now, valence))

    def on_utterance(self, speaker: str, start: float, end: float) -> None:
        with self._lock:
            dur = max(0.0, end - start)
            if speaker == "jag":
                self.talk["jag"] += dur
                self.pending.append((end + 4.0, start, end))
            else:
                self.talk["andra"] += dur

    # ---------------------------------------------------------- beräkning

    def _tick(self, now: float) -> None:
        due = [p for p in self.pending if p[0] <= now]
        self.pending = [p for p in self.pending if p[0] > now]
        for _when, start, end in due:
            for pid, rel in self.people.items():
                before = rel.mean_between(start - 3.0, start)
                after = rel.mean_between(end + 0.5, end + 4.0)
                if before is None or after is None:
                    continue
                r = after - before
                rel.reactions.append(r)
                during = rel.mean_between(start, end + 4.0) or after
                sample = 0.6 * during + 0.4 * float(np.clip(r * 2, -1, 1))
                rel.attitude = sample if rel.attitude is None else 0.75 * rel.attitude + 0.25 * sample
                rel.attitude_hist.append(rel.attitude)
                if abs(r) >= 0.25:
                    self.emit("varning" if r < -0.35 else "info", "reaction",
                              f"Person {pid} {'ljusnade' if r > 0 else 'mörknade'} när du pratat",
                              f"Stämning {before:+.2f} → {after:+.2f}", person=pid, reaction=round(r, 2))
        if now - self.last_tick > 5:
            self.last_tick = now

    def _mirroring(self, rel: PersonRelation, now: float) -> float | None:
        def resample(series):
            out = {}
            for t, v in series:
                if now - t <= 60:
                    out.setdefault(int(t), []).append(v)
            return {k: float(np.mean(v)) for k, v in out.items()}
        me, them = resample(self.me_series), resample(rel.series)
        best = None
        for lag in range(0, 4):
            keys = [k for k in me if k + lag in them]
            if len(keys) < 15:
                continue
            a = np.array([me[k] for k in keys])
            b = np.array([them[k + lag] for k in keys])
            if a.std() < 0.03 or b.std() < 0.03:     # ingen variation = inget att spegla
                continue
            c = float(np.corrcoef(a, b)[0, 1])
            if best is None or abs(c) > abs(best):
                best = c
        return best

    def summary(self, now: float) -> dict:
        with self._lock:
            people = {}
            for pid, rel in self.people.items():
                if not rel.series or now - rel.series[-1][0] > 120:
                    continue
                trend = "stabil"
                h = list(rel.attitude_hist)
                if len(h) >= 4:
                    half = len(h) // 2
                    d = np.mean(h[half:]) - np.mean(h[:half])
                    trend = "varmare" if d > 0.08 else "kallare" if d < -0.08 else "stabil"
                mirror = self._mirroring(rel, now)
                people[pid] = {
                    "reaction": round(float(np.mean(rel.reactions[-5:])), 2) if rel.reactions else None,
                    "reactions_n": len(rel.reactions),
                    "mirroring": round(mirror, 2) if mirror is not None else None,
                    "attitude": round(rel.attitude, 2) if rel.attitude is not None else None,
                    "trend": trend,
                }
            total = self.talk["jag"] + self.talk["andra"]
            return {
                "people": people,
                "talk_share": round(self.talk["jag"] / total, 2) if total > 3 else None,
                "talk_seconds": {k: round(v) for k, v in self.talk.items()},
            }

    def session_summary(self) -> dict:
        s = self.summary(time.monotonic() + 0)
        return {"talk_share": s["talk_share"], "talk_seconds": s["talk_seconds"],
                "relations": {str(k): v for k, v in s["people"].items()}}
