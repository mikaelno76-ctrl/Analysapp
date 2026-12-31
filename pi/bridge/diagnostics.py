"""Objective, local test telemetry. Missing measurements remain missing."""
from pathlib import Path
from statistics import median
import math


def number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


class Sampler:
    def __init__(self):
        self.previous = None
        self.last = -float("inf")
        self.cpu_pct = self.temp_c = None

    def sample(self, now, frame, fps, camera_enabled=True):
        # Read system counters at most once per second; camera state is current.
        if now - self.last >= 1:
            self.last = now
            self.cpu_pct = self.temp_c = None
            try:
                fields = [int(x) for x in Path("/proc/stat").read_text().splitlines()[0].split()[1:9]]
                current = (sum(fields), fields[3] + fields[4])
                if self.previous and current[0] > self.previous[0]:
                    self.cpu_pct = round(100 * (1 - (current[1] - self.previous[1]) /
                                               (current[0] - self.previous[0])), 1)
                self.previous = current
            except (OSError, ValueError, IndexError):
                self.previous = None
            try:
                self.temp_c = round(int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000, 1)
            except (OSError, ValueError):
                pass
        level = None if frame is None else round(float(frame[::16, ::16].mean()), 1)
        return {"camera_enabled": camera_enabled, "frame_present": frame is not None if camera_enabled else None, "mean_pixel": level,
                "dark_frame": None if level is None else level < 20,
                "loop_fps": fps, "cpu_pct": self.cpu_pct, "thermal_zone0_c": self.temp_c}


def section(ticks, windows, stop):
    out = ["Diagnostik – sammanställning (lokalt, utan tolkning av känslor)."]
    samples = [r["diagnostics"] for r in ticks if isinstance(r.get("diagnostics"), dict)]
    if samples:
        camera_samples = [s for s in samples if s.get("camera_enabled", True)]
        if camera_samples:
            present = sum(s.get("frame_present") is True for s in camera_samples)
            dark = sum(s.get("dark_frame") is True for s in camera_samples)
            out.append(f"Kamerastickprov: {len(camera_samples)}, bild saknas {len(camera_samples)-present}, mörka bilder {dark}/{present} (medelpixel <20/255).")
        if len(camera_samples) != len(samples):
            out.append(f"Kamera avsiktligt avstängd: {len(samples)-len(camera_samples)} stickprov (inte kamerabortfall).")
        for key, label, unit in [("loop_fps","Analysloop","fps"),("cpu_pct","System-CPU","%"),("thermal_zone0_c","Temperatur zon 0","°C")]:
            vals = [s[key] for s in samples if number(s.get(key))]
            if vals:
                out.append(f"{label}: median {median(vals):.1f}, max {max(vals):.1f} {unit} (n={len(vals)}).")
    else:
        out.append("Inga kamerastickprov med diagnostik.")
    live = stop.get("live_acoustic") or {}
    out.append(f"Ljudfönster: {len(windows)} loggade; färdiga {live.get('completed','?')}, tappade {live.get('dropped','?')}, fel {live.get('failed','?')}, köade {live.get('pending','?')} vid stopp.")
    if live.get("inflight") is not None:
        out.append(f"Ljudfönster {live['inflight']} var under bearbetning vid stopp; ej färdigställt.")
    if number(live.get("partial_s")) and live["partial_s"] > 0:
        out.append(f"Ofullständigt ljudfönster vid stopp: {live['partial_s']} s (inte analyserat).")
    if number(live.get("completed")) and live["completed"] > len(windows):
        out.append(f"OBS: {live['completed']-len(windows)} färdiga ljudfönster saknas i loggen.")
    rtfs = [w["processing_s"]/w["duration"] for w in windows if number(w.get("processing_s")) and number(w.get("duration")) and w["duration"] > 0]
    if rtfs:
        out.append(f"Ljudanalysens RTF: median {median(rtfs):.3f}, max {max(rtfs):.3f}; {sum(x>1 for x in rtfs)}/{len(rtfs)} över realtid.")
    models = {}
    pairs = {}
    selected = 0.0
    for w in windows:
        d = w.get("prosody_diagnostics") or {}
        if number(d.get("sampled_seconds")):
            selected += d["sampled_seconds"]
        for name, m in d.get("models", {}).items():
            stats = models.setdefault(name, {"ok": 0, "error": 0, "seconds": 0., "rtfs": []})
            if m.get("error"):
                stats["error"] += 1
            elif number(m.get("processing_s")):
                stats["ok"] += 1
                stats["seconds"] += m["processing_s"]
                if number(m.get("rtf")):
                    stats["rtfs"].append(m["rtf"])
        for segment in d.get("windows", []):
            for name, a in segment.get("agreement", {}).items():
                stats = pairs.setdefault(name, [0., 0, 0., 0])
                for i, count, percent in [(0,"both_voiced","within_50_cents_pct"),(2,"shared_frames","voicing_agree_pct")]:
                    if number(a.get(count)) and a[count]>0 and number(a.get(percent)):
                        stats[i] += a[percent]*a[count]
                        stats[i+1] += a[count]
    out.append(f"Prosodiurval: {selected:.2f} s (utvalda avsnitt, inte hela samtalet).")
    for name, s in sorted(models.items()):
        rtf = f"{median(s['rtfs']):.3f}" if s["rtfs"] else "saknas"
        out.append(f"{name}: {s['ok']} fönster med processtid, {s['error']} fel, totalt {s['seconds']:.2f} s, median RTF {rtf}.")
    for name, (pitch, n, voicing, total) in sorted(pairs.items()):
        pitch_text = f"{pitch/n:.1f} %" if n else "saknas"
        voiced_text = f"{voicing/total:.1f} %" if total else "saknas"
        out.append(f"{name}: {pitch_text} inom 50 cent (n={n}); tonande/otonande {voiced_text} (n={total}).")
    out.append("Överensstämmelse mellan modeller är inte facit. Mörk bild betyder inte automatiskt kamerafel.")
    return out
