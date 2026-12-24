"""Conservative, session-local language observations; never infer someone's language skills."""
from collections import Counter
import re

HEADING = "Språk i samtalet"
NAMES = {"sv": "svenska", "ru": "ryska", "en": "engelska", "es": "spanska",
         "de": "tyska", "fr": "franska", "it": "italienska", "ar": "arabiska",
         "uk": "ukrainska", "fi": "finska", "pl": "polska", "tr": "turkiska",
         "no": "norska", "da": "danska", "zh": "kinesiska", "ja": "japanska"}


def name(code):
    return NAMES.get(code, code if isinstance(code, str) and re.fullmatch(r"[a-z]{2,3}", code) else "osäkert")


class LanguageTracker:
    def __init__(self):
        self.stable = None
        self.candidate = None
        self.count = 0

    def observe(self, code, probability, duration):
        # A short interjection is poor evidence, as is a single low-confidence chunk.
        if not code or probability is None or probability < .80 or duration < 2:
            self.candidate, self.count = None, 0
            return {}
        info = {"language": code, "language_probability": round(probability, 3)}
        if self.candidate == code:
            self.count += 1
        else:
            self.candidate, self.count = code, 1
        if self.count >= 2 and code != self.stable:
            if self.stable:
                info["language_switch"] = [self.stable, code]
            self.stable = code
        return info

    def status(self):
        return "Bekräftat i flera talavsnitt: " + name(self.stable) if self.stable else "Väntar på tydligt språkunderlag"


def section(rows):
    auto = [r for r in rows if r.get("language_auto")]
    if not auto:
        return []
    counts = Counter(r["language"] for r in auto if r.get("language"))
    out = [HEADING, "Uppskattat språk per talavsnitt. " +
           (", ".join(f"{name(k)} ({v})" for k, v in counts.most_common()) or "Inget säkert språkunderlag") +
           f". Osäkra avsnitt: {len(auto)-sum(counts.values())}."]
    voices = {}
    for r in auto:
        if r.get("speaker_status") == "matched" and r.get("language"):
            voices.setdefault(r.get("speaker_label", "Okänd talare"), Counter())[r["language"]] += 1
    for voice, observations in voices.items():
        out.append(f"{voice} – " + ", ".join(f"{name(k)} ({v})" for k, v in observations.most_common()))
    for r in auto:
        switch = r.get("language_switch")
        if switch:
            out.append(f"{r.get('t', '')} – möjligt språkbyte {name(switch[0])} → {name(switch[1])} (två avsnitt i följd).")
    out.append("Språkbyten säger inget säkert om vilka som förstår språket eller varför språket valdes.")
    return out
