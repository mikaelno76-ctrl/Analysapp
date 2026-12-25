"""Validate session layout metadata. Coordinates are illustrative, not calibrated tracking."""
from dataclasses import dataclass

HEADING = "Sparad rumskonfiguration"
MIC_NAMES = {"phone": "Telefonmikrofon", "single": "Enkel extern mikrofon",
             "directional": "Riktad mikrofon", "array": "Mikrofonarray"}


def number(value, low, high):
    if (type(value) not in (int, float) or
            not low <= value <= high):
        raise ValueError("Ogiltigt värde i rumskonfigurationen")
    return float(value)


def point(value):
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError("Ogiltig plats i rumskonfigurationen")
    return tuple(number(v, 0, 1) for v in value)


def mode_for(count):
    return "dialog" if count <= 2 else "sittande_grupp" if count <= 12 else "stor_grupp"


@dataclass(frozen=True)
class RoomLayout:
    name: str
    camera: tuple
    microphone: tuple
    own: tuple
    guests: tuple
    camera_heading: float
    camera_fov: float
    microphone_kind: str

    @classmethod
    def parse(cls, raw):
        if not isinstance(raw, dict):
            raise ValueError("Ogiltig rumskonfiguration")
        name = raw.get("name")
        guests = raw.get("guests")
        mic = raw.get("microphone_kind")
        if (not isinstance(name, str) or not name.strip() or len(name) > 40 or
                not name.isprintable() or not isinstance(guests, list) or len(guests) > 15 or
                not isinstance(mic, str) or mic not in MIC_NAMES):
            raise ValueError("Ogiltigt namn, antal platser eller mikrofontyp")
        return cls(name.strip(), point(raw.get("camera")), point(raw.get("microphone")),
                   point(raw.get("own")), tuple(point(p) for p in guests),
                   number(raw.get("camera_heading"), 0, 360),
                   number(raw.get("camera_fov"), 30, 180), mic)

    @property
    def count(self):
        return 1 + len(self.guests)

    @property
    def mode(self):
        return mode_for(self.count)

    def summary(self):
        # Only the declared hardware + count. No coordinates in permanent logs.
        return {"name": self.name, "expected_people": self.count,
                "mode": self.mode, "camera_heading": self.camera_heading,
                "camera_fov": self.camera_fov, "microphone_kind": self.microphone_kind}


def section(layout):
    return [HEADING, f"Profil {layout['name']} · {layout['expected_people']} planerade platser inklusive du.",
            f"Vald kameravinkel {layout['camera_fov']:g}° (uppgiven, inte kalibrerad). "
            f"Mikrofontyp {MIC_NAMES.get(layout['microphone_kind'], 'okänd')}.",
            "Antalet platser väljer analysläge. Platserna används inte för att avgöra vem som talar, "
            "och ljud från telefonen är fortfarande mono."]
