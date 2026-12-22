"""
Fler känslolägen än modellens åtta grundkänslor.

FER+ ger bara grundkänslorna. Här tolkas blandningen av dem, hur den ändrats den
senaste halvminuten och (för talare) tonläget till finare lägen. Det är TOLKNINGAR,
inte mätningar: använd dem som ledtrådar. Sexuellt eller romantiskt intresse
tolkas medvetet inte – det går inte att läsa pålitligt och är för privat.
"""
from __future__ import annotations

import numpy as np

# Ord som molnet får välja bland (engelska in, svenska ut).
CLOUD_NUANCES = {
    "amused": "road", "content": "nöjd", "excited": "uppspelt", "relieved": "lättad",
    "proud": "stolt", "warm": "varm", "grateful": "tacksam", "interested": "intresserad",
    "curious": "nyfiken", "focused": "koncentrerad", "thoughtful": "eftertänksam",
    "confused": "förvirrad", "skeptical": "skeptisk", "bored": "uttråkad", "tired": "trött",
    "tense": "spänd", "nervous": "nervös", "worried": "orolig", "frustrated": "frustrerad",
    "irritated": "irriterad", "disappointed": "besviken", "embarrassed": "generad",
    "uncomfortable": "obekväm", "resigned": "uppgiven", "calm": "lugn",
}

# Ordningen som i emotion.EMOTIONS
NEU, HAP, SUR, SAD, ANG, DIS, FEA, CON = range(8)


def interpret(probs: np.ndarray, history: list[tuple[float, float, float]], now: float,
              top: int = 3) -> list[dict]:
    """
    probs: de åtta sannolikheterna. history: [(tid, valens, aktivering)] för samma person.
    Returnerar högst `top` lägen: [{"name": "road", "strength": 0.6}], starkast först.
    """
    p = [float(x) for x in probs]
    s: dict[str, float] = {
        "lugn": p[NEU] * 0.7 if p[NEU] > 0.6 else 0.0,
        "road": p[HAP] if p[HAP] > 0.6 else 0.0,
        "nöjd": p[HAP] + 0.3 * p[NEU] if 0.2 < p[HAP] <= 0.6 else 0.0,
        "glatt överraskad": 2 * min(p[HAP], p[SUR]),
        "förvirrad": 2 * min(p[SUR], p[NEU]) * 0.8,
        "orolig": p[FEA] + 0.5 * min(p[SAD], p[SUR]),
        "frustrerad": 2 * min(p[ANG], p[SAD] + p[DIS]),
        "irriterad": p[ANG] + 0.3 * p[DIS] if 0.12 < p[ANG] < 0.5 else 0.0,
        "skeptisk": p[CON] + 0.4 * p[DIS],
        "besviken": p[SAD] + 0.3 * p[NEU] if 0.12 < p[SAD] < 0.5 else 0.0,
        "obekväm": 2 * min(p[HAP], p[FEA] + p[DIS] + p[CON]),
    }

    recent = [(t, v, a) for t, v, a in history if now - t <= 30]
    if len(recent) >= 6 and now - recent[0][0] >= 12:
        vals = np.array([v for _, v, _ in recent])
        last = vals[-3:].mean()
        before = vals[:-3].mean()
        aro = float(np.mean([a for _, _, a in recent]))
        if before < -0.25 and last > 0.05:
            s["lättad"] = min(1.0, last - before)
        if before > 0.3 and last < -0.05:
            s["besviken"] = max(s["besviken"], min(1.0, before - last))
        if vals.std() > 0.35:
            s["kluven"] = min(1.0, float(vals.std()))
        if p[NEU] > 0.6 and vals.std() < 0.08:
            if aro < -0.25 and now - recent[0][0] >= 25:
                s["avskärmad eller trött"] = 0.35
            else:
                s["koncentrerad"] = 0.3
        if aro > 0.45 and last > 0.3:
            s["uppspelt"] = min(1.0, aro)
        if aro > 0.45 and last < -0.2:
            s["spänd"] = min(1.0, aro)

    ranked = sorted(((v, k) for k, v in s.items() if v >= 0.2), reverse=True)[:top]
    return [{"name": k, "strength": round(float(min(1.0, v)), 2)} for v, k in ranked]
