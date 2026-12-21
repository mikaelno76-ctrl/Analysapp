"""
Händelser: korta meddelanden om något som ändrats – det är dessa som blir
aviseringar i telefonen och rader i loggen.

  nivå "varning": stark negativ känsla, stämningen sjunker, kameran tappades
  nivå "info":    någon kom/gick, stämningen stiger, moln-AI:ns svar, värmeändring
"""
from __future__ import annotations

import threading
import time
from collections import deque

import numpy as np

from .config import Config
from .emotion import EMOTIONS

NEGATIVE = {"ledsen", "arg", "äcklad", "rädd", "föraktfull"}
NEG_IDX = [EMOTIONS.index(e) for e in NEGATIVE]

# Hur känslan skrivs i en mening: "Person 2 verkar arg"
PHRASE = {"ledsen": "ledsen", "arg": "arg", "äcklad": "äcklad", "rädd": "rädd", "föraktfull": "föraktfull"}


class EventBus:
    def __init__(self, maxlen: int = 300):
        self._events: deque = deque(maxlen=maxlen)
        self._seq = 0
        self._lock = threading.Lock()
        self.listeners: list = []          # t.ex. loggskrivaren

    def emit(self, level: str, kind: str, title: str, text: str = "", **extra) -> dict:
        with self._lock:
            self._seq += 1
            ev = {"type": "event", "seq": self._seq, "time": round(time.time(), 2),
                  "clock": time.strftime("%H:%M:%S"), "level": level, "kind": kind,
                  "title": title, "text": text, **extra}
            self._events.append(ev)
        for fn in self.listeners:
            try:
                fn(ev)
            except Exception:  # noqa: BLE001
                pass
        return ev

    def since(self, seq: int = 0) -> list[dict]:
        with self._lock:
            return [e for e in self._events if e["seq"] > seq]

    def recent(self, n: int = 20) -> list[dict]:
        with self._lock:
            return list(self._events)[-n:]

    @property
    def last_seq(self) -> int:
        return self._seq


class EventDetector:
    """Tittar på varje analysresultat och avgör om något värt att säga har hänt."""

    def __init__(self, cfg: Config, bus: EventBus):
        self.cfg, self.bus = cfg, bus
        self.reset()

    def reset(self) -> None:
        self.stable_count: int | None = None
        self.count_candidate: int | None = None
        self.count_since = 0.0
        self.strong: dict[tuple[int, int], float] = {}     # (person, känsla) -> sedan när
        self.alerted: dict[tuple[int, int], float] = {}    # (person, känsla) -> senaste varning
        self.valence_hist: deque = deque()
        self.last_shift = 0.0
        self.heat_hist: deque = deque()
        self.last_heat_event = 0.0

    # ------------------------------------------------------------ ansikten

    def on_faces(self, now: float, tracks, group: dict | None, people: int) -> None:
        self._people(now, people)
        self._strong(now, tracks)
        if group:
            self._mood(now, group["valence"])

    def _people(self, now: float, n: int) -> None:
        if self.stable_count is None:
            self.stable_count = n
            return
        if n != self.count_candidate:
            self.count_candidate, self.count_since = n, now
            return
        if n != self.stable_count and now - self.count_since >= 3.0:   # måste hålla i 3 s
            diff = n - self.stable_count
            if diff > 0:
                self.bus.emit("info", "people", f"{'En person' if diff == 1 else f'{diff} personer'} till",
                              f"Nu {n} i bild", people=n)
            else:
                self.bus.emit("info", "people", f"{'En person' if diff == -1 else f'{-diff} personer'} försvann",
                              f"Nu {n} i bild", people=n)
            self.stable_count = n

    def _strong(self, now: float, tracks) -> None:
        seen = set()
        for t in tracks:
            probs = t.effective_probs()
            if probs is None:
                continue
            for i in NEG_IDX:
                key = (t.id, i)
                if probs[i] >= self.cfg.alert_strong_emotion:
                    seen.add(key)
                    since = self.strong.setdefault(key, now)
                    if (now - since >= self.cfg.alert_strong_seconds
                            and now - self.alerted.get(key, -1e9) >= 60):
                        self.alerted[key] = now
                        self.bus.emit("varning", "strong_emotion",
                                      f"Person {t.id} verkar {PHRASE[EMOTIONS[i]]}",
                                      f"{probs[i]:.0%} säkerhet i {now - since:.0f} s",
                                      person=t.id, emotion=EMOTIONS[i])
        for key in list(self.strong):
            if key not in seen:
                del self.strong[key]

    def _mood(self, now: float, valence: float) -> None:
        h = self.valence_hist
        h.append((now, valence))
        while h and now - h[0][0] > 30:
            h.popleft()
        old = [v for t, v in h if 18 <= now - t <= 30]       # för ~20 s sedan
        new = [v for t, v in h if now - t <= 4]
        if len(old) < 3 or len(new) < 3 or now - self.last_shift < 30:
            return
        diff = float(np.mean(new) - np.mean(old))
        if abs(diff) >= self.cfg.alert_mood_shift:
            self.last_shift = now
            if diff < 0:
                self.bus.emit("varning", "mood_shift", "Stämningen sjunker",
                              f"Valens {np.mean(old):+.2f} → {np.mean(new):+.2f}", valence=round(float(np.mean(new)), 3))
            else:
                self.bus.emit("info", "mood_shift", "Stämningen stiger",
                              f"Valens {np.mean(old):+.2f} → {np.mean(new):+.2f}", valence=round(float(np.mean(new)), 3))

    # --------------------------------------------------------------- värme

    def on_thermal(self, now: float, heat: float, people: int) -> None:
        self._people(now, people)
        h = self.heat_hist
        h.append((now, heat))
        while h and now - h[0][0] > 30:
            h.popleft()
        old = [v for t, v in h if now - t >= 18]
        new = [v for t, v in h if now - t <= 4]
        if len(old) >= 3 and len(new) >= 3 and now - self.last_heat_event > 30:
            diff = float(np.mean(new) - np.mean(old))
            if abs(diff) >= 0.12:
                self.last_heat_event = now
                self.bus.emit("info", "heat", "Värmen ökar" if diff > 0 else "Värmen minskar",
                              f"Relativ värmenivå {np.mean(new):.2f}")
