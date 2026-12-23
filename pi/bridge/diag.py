"""
DIAGNOS (finns bara i grenen "diagnos").

Varje gång analysen startas provas några kamerainställningar, 20 s var. Under tiden
sparas vad detektorn såg, och ett urval bilder. Allt packas i en zip-fil i pi/diag/
som hämtas från loggsidan. Inget skickas någonstans av sig självt.
"""
from __future__ import annotations

import logging
import time
import zipfile
from pathlib import Path

import cv2
import numpy as np

from .config import BASE_DIR

log = logging.getLogger("pi_bridge")

DIAG_DIR = BASE_DIR / "diag"
SECONDS_PER_VARIANT = 20.0
SAMPLE_EVERY = 0.5           # två mätningar per sekund
IMAGES_PER_VARIANT = 8
KEEP_DAYS = 7

# (namn, extra scrcpy-flaggor) – gäller telefonkameran
PHONE_VARIANTS = [
    ("standard-1280", ["--max-size=1280"]),
    ("skarpare-1920", ["--max-size=1920"]),
    ("30-bilder", ["--max-size=1280", "--camera-fps=30"]),
    ("zoom-2x", ["--max-size=1280", "--camera-zoom=2"]),
]


def cleanup() -> None:
    if DIAG_DIR.exists():
        for f in DIAG_DIR.glob("*.zip"):
            if time.time() - f.stat().st_mtime > KEEP_DAYS * 86400:
                f.unlink(missing_ok=True)


class Diagnosis:
    def __init__(self, camera, detector_name: str, threshold: float):
        cleanup()
        self.detector_name, self.threshold = detector_name, threshold
        self.variants = list(PHONE_VARIANTS) if camera.key == "phone_v4l2" else [(camera.key, [])]
        self.index = 0
        self.rows: list[dict] = []
        self.images: dict[str, list[tuple[float, bool, bytes]]] = {}
        self.failed: list[str] = []
        self.started = self.variant_start = time.monotonic()
        self._last = 0.0
        self.done = False
        self.path: Path | None = None

    @property
    def name(self) -> str:
        return self.variants[self.index][0]

    def apply(self, camera) -> None:
        if camera.key == "phone_v4l2":
            camera.extra_flags = self.variants[self.index][1]

    def observe(self, frame: np.ndarray, faces: list) -> None:
        now = time.monotonic()
        # Första två sekunderna hoppas över: kameran ställer in sig.
        if self.done or now - self._last < SAMPLE_EVERY or now - self.variant_start < 2.0:
            return
        self._last = now
        good = [f for f in faces if f.score >= self.threshold]
        best = max(faces, key=lambda f: f.score, default=None)
        roi = frame
        if best is not None:
            x1, y1, x2, y2 = best.box
            if x2 - x1 > 8 and y2 - y1 > 8:
                roi = frame[y1:y2, x1:x2]
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        self.rows.append({
            "variant": self.name, "t": round(now - self.started, 1),
            "width": frame.shape[1], "height": frame.shape[0],
            "faces": len(good), "best_score": round(best.score, 3) if best else 0,
            "face_px": int(best.size) if best else 0,
            "sharpness": round(float(cv2.Laplacian(cv2.resize(gray, (112, 112)), cv2.CV_64F).var()), 1),
            "brightness": round(float(gray.mean()), 1),
        })
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
        if ok:   # bilden sparas ren, utan rutor, så att den kan analyseras igen
            self.images.setdefault(self.name, []).append((self.rows[-1]["t"], bool(good), buf.tobytes()))

    def due(self) -> bool:
        return not self.done and time.monotonic() - self.variant_start >= SECONDS_PER_VARIANT

    def advance(self) -> bool:
        """Går till nästa inställning. False när alla är provade."""
        if self.index + 1 >= len(self.variants):
            return False
        self.index += 1
        self.variant_start = time.monotonic()
        return True

    def restart_clock(self) -> None:
        self.variant_start = time.monotonic()

    def report(self) -> str:
        out = [f"Detektor: {self.detector_name}. Gräns för ansikte: {self.threshold}."]
        for name, _ in self.variants:
            r = [x for x in self.rows if x["variant"] == name]
            if not r:
                out.append(f"{name}: inga mätningar")
                continue
            hit = [x for x in r if x["faces"]]

            def med(key, rows):
                return float(np.median([x[key] for x in rows])) if rows else 0.0

            out.append(f"{name}: {r[0]['width']}x{r[0]['height']}, ansikte hittat i {len(hit) / len(r):.0%} "
                       f"av {len(r)} bilder, säkerhet {med('best_score', hit):.2f}, "
                       f"ansiktets storlek {med('face_px', hit):.0f} px, skärpa {med('sharpness', hit):.0f}, "
                       f"ljus {med('brightness', hit):.0f}/255")
        out += self.failed
        return "\n".join(out) + "\n"

    def finish(self) -> Path | None:
        if self.done:
            return self.path
        self.done = True
        if not self.rows:
            return None
        DIAG_DIR.mkdir(parents=True, exist_ok=True)
        self.path = DIAG_DIR / f"diagnos_{time.strftime('%Y%m%d_%H%M%S')}.zip"
        with zipfile.ZipFile(self.path, "w") as z:
            z.writestr("rapport.txt", self.report())
            keys = list(self.rows[0])
            z.writestr("matningar.csv", "\n".join(
                [",".join(keys)] + [",".join(str(r[k]) for k in keys) for r in self.rows]))
            for name, imgs in self.images.items():
                misses = [i for i in imgs if not i[1]]
                hits = [i for i in imgs if i[1]]
                half = IMAGES_PER_VARIANT // 2
                pick = misses[::max(1, len(misses) // half)][:half]
                rest = IMAGES_PER_VARIANT - len(pick)
                pick += hits[::max(1, len(hits) // rest)][:rest]
                for t, found, data in pick:
                    z.writestr(f"{name}/{t:06.1f}_{'ansikte' if found else 'MISS'}.jpg", data)
        self.images.clear()
        log.info("Diagnos sparad: %s", self.path.name)
        return self.path
