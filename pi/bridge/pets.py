"""Local MobileNet-SSD pet observations. No human emotion model is used."""
from collections import Counter
import math
import time

HEADING = "Husdjur – visuella observationer"
CLASSES = {8: "katt", 12: "hund"}


def detections(rows, threshold=.65):
    result = []
    for row in rows:
        if len(row) != 7 or not all(math.isfinite(float(x)) for x in row):
            continue
        species = CLASSES.get(int(row[1]))
        if species is None or row[2] < threshold:
            continue
        box = [max(0., min(1., float(x))) for x in row[3:7]]
        if box[2]-box[0] < .05 or box[3]-box[1] < .05:
            continue
        result.append({"species": species, "box": box, "confidence": round(float(row[2]), 2)})
    return result


def compare(previous, current):
    # Only compare unambiguous single boxes of a species; camera movement can also move them.
    changed = []
    for species in CLASSES.values():
        a = [p["box"] for p in previous if p["species"] == species]
        b = [p["box"] for p in current if p["species"] == species]
        if len(a) == len(b) == 1:
            ax, ay = (a[0][0]+a[0][2])/2, (a[0][1]+a[0][3])/2
            bx, by = (b[0][0]+b[0][2])/2, (b[0][1]+b[0][3])/2
            if math.hypot(ax-bx, ay-by) >= .08:
                changed.append(species)
    return changed


class PetObserver:
    def __init__(self, path):
        self.net = None
        self.error = None
        self.last = -1e9
        self.previous = []
        self.message = ""
        try:
            import cv2
            self.net = cv2.dnn.readNetFromCaffe(str(path / "pet_deploy.prototxt"),
                                                str(path / "pet_mobilenet.caffemodel"))
        except Exception:
            self.error = "Installera husdjursmodellen på Pi:n"

    def reset(self):
        self.last = -1e9
        self.previous = []
        self.message = "Väntar på bild"

    def sample(self, frame, people):
        if self.net is None:
            return None
        now = time.monotonic()
        if now-self.last < 1.5:
            return None
        gap = now-self.last
        self.last = now
        import cv2
        try:
            blob = cv2.dnn.blobFromImage(frame, .007843, (300, 300),
                                        (127.5, 127.5, 127.5), swapRB=False, crop=False)
            self.net.setInput(blob)
            current = detections(self.net.forward().reshape(-1, 7))
        except Exception:
            self.previous = []
            self.message = "Kunde inte analysera bilden"
            return None
        counts = Counter(p["species"] for p in current)
        movement = compare(self.previous, current) if gap < 4 else []
        self.previous = current
        self.message = ", ".join(f"{n} {s}" for s, n in counts.items()) if counts else "Ingen hund eller katt upptäckt i senaste bilden"
        return {"type": "pet_sample", "counts": dict(counts), "changed": movement, "people": people}


def section(rows):
    out = [HEADING, f"{len(rows)} analyserade ögonblicksbilder. Hundar och katter kan missas eller förväxlas."]
    for species in CLASSES.values():
        present = [r for r in rows if r.get("counts", {}).get(species, 0) > 0]
        if present:
            together = sum(r.get("people", 0) > 0 for r in present)
            moving = sum(species in r.get("changed", []) for r in present)
            out.append(f"{species.capitalize()} syntes i {len(present)}/{len(rows)} stickprov, "
                       f"varav {together} med människans ansikte i bild. "
                       f"Förändrad position i bild vid {moving} jämförelser.")
    if not any(r.get("counts") for r in rows):
        out.append("Inga säkra djurobservationer i stickproven.")
    out.append("Position i kamerabilden kan ändras även när kameran rör sig. "
               "Ingen bedömning av känslor, hälsa, stress eller djurens läten.")
    return out
