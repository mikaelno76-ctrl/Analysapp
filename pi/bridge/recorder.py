"""
Loggar på Pi:n (mappen logs/):

  logs/2026-12-21/session_143012_dialog_usb_cam.jsonl   en rad per sekund + alla händelser
  logs/2026-12-21/session_143012_dialog_usb_cam.summary.json   sammanfattning när sessionen slutar
  logs/sessions.csv   en rad per session – öppnas direkt i Excel/Google Kalkylark (svenskt format)

Telefonens webbläsare når allt på http://127.0.0.1:8000/logs
"""
from __future__ import annotations

import csv
import json
import logging
import shutil
import threading
import time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from .config import Config

log = logging.getLogger("pi_bridge")

CSV_HEADER = ["datum", "start", "slut", "minuter", "läge", "kamera", "snitt_personer", "max_personer",
              "snitt_valens", "vanligaste_känslor", "händelser", "varningar", "molnanrop", "loggfil",
              "min_taltid_andel", "yttranden", "reaktioner_på_mig"]


def _sv(x: float, d: int = 2) -> str:
    return f"{x:.{d}f}".replace(".", ",")      # svensk decimal för Excel


class SessionRecorder:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.root = Path(cfg.logs_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._fh = None
        self._smile_fh = None
        self.path: Path | None = None
        self._cleanup()

    # ------------------------------------------------------------- session

    def start(self, mode: str, camera: str, device: str, attraction: bool = False,
              conversation: bool = False, pets: bool = False, layout: dict | None = None, local_test: bool = False) -> None:
        self.stop("ny session")
        now = datetime.now()
        day = self.root / now.strftime("%Y-%m-%d")
        day.mkdir(parents=True, exist_ok=True)
        self.path = day / f"session_{now:%H%M%S}_{mode}_{camera}.jsonl"
        with self._lock:
            suffix = 0
            while self.path.exists():
                suffix += 1
                self.path = day / f"session_{now:%H%M%S}_{mode}_{camera}_{suffix}.jsonl"
            self._fh = self.path.open("x", encoding="utf-8")
            self._started = now
            self._mode, self._camera = mode, camera
            self._attraction = attraction
            self._local_test = local_test
            self._last_audio_window = 0
            self._smile_written = 0
            self._smile_last = 0
            if local_test and self.cfg.opensmile_research is True:
                try:
                    self._smile_fh = self.path.with_suffix(".opensmile.ndjson").open("x", encoding="utf-8")
                    self._write_smile({"type": "start", "time": now.isoformat(timespec="seconds"),
                                       "session": self.path.name, "source": "openSMILE",
                                       "feature_set": "eGeMAPSv02", "feature_level": "Functionals",
                                       "schema_version": 1, "sample_rate_hz": 16000,
                                       "note": "Local research; relative sample offsets; speaker labels local to each 20 s window. No emotion labels."})
                except OSError:
                    log.exception("Kunde inte öppna openSMILE-logg")
                    if self._smile_fh:
                        self._smile_fh.close()
                    self._smile_fh = None
            self._last_write = 0.0
            self._n = 0
            self._people_sum = 0
            self._people_max = 0
            self._val_sum = 0.0
            self._val_n = 0
            self._dominant = Counter()
            self._events = 0
            self._warnings = 0
            self._cloud = 0
            self._utterances = 0
            self._write({"type": "start", "time": now.isoformat(timespec="seconds"),
                         "mode": mode, "camera": camera, "device": device, "attraction": attraction,
                         "conversation": conversation, "pets": pets, "layout": layout, "local_test": local_test})
        log.info("Loggar till %s", self.path)

    def record(self, result: dict) -> None:
        if not self._fh:
            return
        now = time.monotonic()
        if now - self._last_write < self.cfg.log_every_s:
            return
        self._last_write = now
        n = int(result.get("people_count", 0))
        row = {"t": time.strftime("%H:%M:%S"), "n": n}
        g = result.get("group")
        if g:
            row.update(v=g["valence"], a=g["arousal"], d=g["dominant"], c=g["confidence"])
        if result.get("persons"):
            row["p"] = [[p["id"], p.get("dominant"), p.get("confidence"), p.get("valence")]
                        for p in result["persons"]]
        nuances = [[p["id"], [x["name"] for x in p["nuances"]]] for p in result.get("persons", []) if p.get("nuances")]
        if nuances:
            row["x"] = nuances
        if result.get("thermal"):
            row["heat"] = result["thermal"]["heat_level"]
        with self._lock:
            if not self._fh:
                return
            if self._attraction:
                signals = [[p["id"], p["attraction"]] for p in result.get("persons", [])
                           if not p.get("is_me") and p.get("attraction") is not None]
                if signals:
                    row["attraction"] = signals
            if self._local_test and result.get("diagnostics") is not None:
                row["diagnostics"] = result["diagnostics"]
            window = (result.get("live_acoustic") or {}).get("latest")
            if window and window["window"] > self._last_audio_window:
                self._last_audio_window = window["window"]
                self._write({"type": "audio_window", **window})
            self._write(row)
            self._n += 1
            self._people_sum += n
            self._people_max = max(self._people_max, n)
            if g:
                self._val_sum += g["valence"]
                self._val_n += 1
                self._dominant[g["dominant"]] += 1

    def audio_window(self, window: dict) -> None:
        """Write every finished local window immediately, rather than polling latest."""
        with self._lock:
            if self._fh and self._local_test and window["window"] > self._last_audio_window:
                self._write({"type": "audio_window", **window})
                self._last_audio_window = window["window"]

    def _write_smile(self, row: dict) -> None:
        self._smile_fh.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
        self._smile_fh.flush()

    def opensmile_window(self, row: dict) -> None:
        with self._lock:
            if not self._smile_fh or row["window"] <= self._smile_last:
                return
            try:
                self._write_smile({"type": "window", **row})
                self._smile_last = row["window"]
                self._smile_written += 1
            except (OSError, ValueError):
                log.exception("Kunde inte skriva openSMILE-fönster")

    def event(self, ev: dict) -> None:
        with self._lock:
            if not self._fh:
                return
            self._write({k: v for k, v in ev.items() if k != "type"} | {"type": "event"})
            self._events += 1
            self._warnings += ev.get("level") == "varning"
            self._cloud += ev.get("kind") == "cloud"

    def utterance(self, info: dict) -> None:
        """Ett yttrande: talare, tonläge, sentiment, nyckelord – aldrig själva texten."""
        with self._lock:
            if not self._fh:
                return
            self._write({"t": time.strftime("%H:%M:%S"), **info})
            if info.get("type") == "speech":
                self._utterances += 1

    def stop(self, reason: str = "stopp", extra: dict | None = None) -> dict | None:
        with self._lock:
            if not self._fh:
                return None
            end = datetime.now()
            minutes = (end - self._started).total_seconds() / 60
            top = [f"{k} {v / max(1, sum(self._dominant.values())):.0%}" for k, v in self._dominant.most_common(3)]
            summary = {
                "start": self._started.isoformat(timespec="seconds"), "end": end.isoformat(timespec="seconds"),
                "minutes": round(minutes, 1), "mode": self._mode, "camera": self._camera, "reason": reason,
                "avg_people": round(self._people_sum / max(1, self._n), 2), "max_people": self._people_max,
                "avg_valence": round(self._val_sum / self._val_n, 3) if self._val_n else None,
                "top_emotions": top, "events": self._events, "warnings": self._warnings,
                "cloud_answers": self._cloud,
                "utterances": self._utterances,
                **(extra or {}),
            }
            window = (summary.get("live_acoustic") or {}).get("latest")
            if self._local_test and window and window["window"] > self._last_audio_window:
                self._write({"type": "audio_window", **window})
            if self._smile_fh:
                try:
                    progress = summary.get("live_acoustic") or {}
                    self._write_smile({"type": "stop", "time": end.isoformat(timespec="seconds"),
                                       "reason": reason, "written_windows": self._smile_written,
                                       "pipeline": {k: progress.get(k) for k in
                                                    ("completed", "dropped", "pending", "inflight", "failed", "partial_s")}})
                except OSError:
                    log.exception("Kunde inte avsluta openSMILE-logg")
                finally:
                    self._smile_fh.close()
                    self._smile_fh = None
            self._write({"type": "stop", **summary})
            self._fh.close()
            self._fh = None
            self.path.with_suffix(".summary.json").write_text(
                json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
            self._append_csv(summary)
            return summary

    # ------------------------------------------------------------- listning

    def sessions(self) -> list[dict]:
        out = []
        for f in sorted(self.root.glob("*/session_*.jsonl"), reverse=True):
            item = {"file": str(f.relative_to(self.root)), "size_kb": round(f.stat().st_size / 1024, 1)}
            smile = f.with_suffix(".opensmile.ndjson")
            if smile.is_file():
                item["opensmile_file"] = str(smile.relative_to(self.root))
            for key, suffix in (("speech_audio_file", ".speech.wav"), ("speech_text_file", ".speech.txt")):
                speech = f.with_suffix(suffix)
                if speech.is_file():
                    item[key] = str(speech.relative_to(self.root))
            s = f.with_suffix(".summary.json")
            if s.exists():
                try:
                    item["summary"] = json.loads(s.read_text(encoding="utf-8"))
                    item["summary_file"] = str(s.relative_to(self.root))
                except json.JSONDecodeError:
                    pass
            else:
                item["active"] = f == self.path and self._fh is not None
            out.append(item)
        return out

    def safe_path(self, rel: str) -> Path | None:
        p = (self.root / rel).resolve()
        return p if p.is_file() and p.is_relative_to(self.root.resolve()) and not p.name.endswith((".speech.wav", ".speech.txt")) else None

    # --------------------------------------------------------------- intern

    def _write(self, obj: dict) -> None:
        self._fh.write(json.dumps(obj, ensure_ascii=False) + "\n")
        self._fh.flush()

    def _append_csv(self, s: dict) -> None:
        path = self.root / "sessions.csv"
        new = not path.exists()
        start = datetime.fromisoformat(s["start"])
        with path.open("a", encoding="utf-8-sig" if new else "utf-8", newline="") as f:
            w = csv.writer(f, delimiter=";")
            if new:
                w.writerow(CSV_HEADER)
            w.writerow([start.date(), start.strftime("%H:%M"), s["end"][11:16], _sv(s["minutes"], 1),
                        s["mode"], s["camera"], _sv(s["avg_people"], 1), s["max_people"],
                        _sv(s["avg_valence"]) if s["avg_valence"] is not None else "",
                        ", ".join(s["top_emotions"]), s["events"], s["warnings"], s["cloud_answers"],
                        str(self.path.relative_to(self.root)),
                        _sv(s["talk_share"] * 100, 0) + " %" if s.get("talk_share") is not None else "",
                        s.get("utterances", 0),
                        ", ".join(f"P{k}: {_sv(v['reaction'])}" for k, v in (s.get("relations") or {}).items()
                                  if v.get("reaction") is not None)])

    def _cleanup(self) -> None:
        limit = datetime.now() - timedelta(days=self.cfg.logs_keep_days)
        for d in self.root.iterdir():
            try:
                if d.is_dir() and datetime.strptime(d.name, "%Y-%m-%d") < limit:
                    shutil.rmtree(d)
                    log.info("Rensade gamla loggar %s", d.name)
            except ValueError:
                continue
