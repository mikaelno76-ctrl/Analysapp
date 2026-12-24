"""Frivilligt experiment med positiva ansiktsuttryck, inte attraktion."""
from __future__ import annotations

import math


def positive_expression(person: dict) -> dict | None:
    """Groks två föreslagna vikter, utan tolkning av personens avsikter.

    Skalan 0–0,55 är ett okalibrerat experimentindex med två fasta
    bidrag; ingen sannolikhet. Saknade eller osäkra modellresultat räknas inte.
    """
    if person.get("is_me") or person.get("id") == 0 or person.get("uncertain", True):
        return None
    valence = person.get("valence")
    dominant = person.get("dominant")
    if not isinstance(valence, (int, float)) or not math.isfinite(valence) or not dominant:
        return None
    positive = valence > 0.2
    happy = dominant == "glad"
    return {
        "score": round(0.3 * positive + 0.25 * happy, 2),
        "positive_valence": positive,
        "happy_class": happy,
        "note": "positiva modellsignaler" if positive and happy else "svaga eller blandade modellsignaler",
    }
