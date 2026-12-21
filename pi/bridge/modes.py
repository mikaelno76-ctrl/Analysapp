"""
Analyslägen. Varje läge styr hur många ansikten som följs, hur små ansikten
som räknas och hur mycket resultaten jämnas ut över tid.

NYTT LÄGE? Lägg till en post i MODES – och samma värde i appens AnalysisMode.kt.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class ModeSettings:
    key: str
    label: str
    max_faces: int            # fler än så ignoreras (de största behålls)
    min_face_px: int          # mindre ansikten är för suddiga för känsloläsning
    emotion_every: int        # kör känslomodellen var N:e bildruta per person
    smoothing: float          # 0–1, lägre = lugnare kurvor (EMA-faktor)
    report_individuals: bool  # visa varje person, eller bara gruppen
    target_fps: float


MODES: dict[str, ModeSettings] = {
    "dialog": ModeSettings(
        key="dialog", label="Dialog (1–2 personer)",
        max_faces=2, min_face_px=48, emotion_every=1, smoothing=0.35,
        report_individuals=True, target_fps=15,
    ),
    "sittande_grupp": ModeSettings(
        key="sittande_grupp", label="Möte / flera sittande",
        max_faces=12, min_face_px=32, emotion_every=2, smoothing=0.25,
        report_individuals=True, target_fps=10,
    ),
    "stor_grupp": ModeSettings(
        key="stor_grupp", label="Större grupp / publik",
        max_faces=60, min_face_px=20, emotion_every=3, smoothing=0.15,
        report_individuals=False, target_fps=6,
    ),
}
