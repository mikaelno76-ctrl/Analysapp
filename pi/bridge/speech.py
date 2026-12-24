"""
Tal till text (lokalt, Whisper via faster-whisper) och en snabb tolkning av orden.

Textanalysen är medvetet enkel och lokal: en svensk ordlista med positiva och
negativa ord, nekationer ("inte bra") och förstärkare ("jättebra"). När den är
osäker – eller när orden och tonen säger olika saker (möjlig ironi) – kan
moln-AI:n tillfrågas med bara den korta texten.

Hela texten sparas aldrig i loggarna, bara analysen och några nyckelord.
"""
from __future__ import annotations

from dataclasses import dataclass
import logging
import re
import threading
import time

import numpy as np

log = logging.getLogger("pi_bridge")


@dataclass(frozen=True)
class Transcript:
    text: str = ""
    language: str | None = None
    probability: float | None = None
    automatic: bool = False


class Transcriber:
    """Laddar Whisper i bakgrunden; tills den är klar ger transcribe() tom text."""

    def __init__(self, model: str, compute_type: str = "int8", threads: int = 2, language: str = "sv"):
        self.model_name, self.language = model, language
        self._args = (model, compute_type, threads)
        self.model = None
        self.error: str | None = None
        self.loading = True
        self._last_try = time.monotonic()
        threading.Thread(target=self._load, args=self._args, daemon=True).start()

    def retry_if_needed(self) -> None:
        """Misslyckades laddningen (t.ex. inget internet vid start)? Försök igen var 5:e minut."""
        if self.model or self.loading or time.monotonic() - self._last_try < 300:
            return
        self.loading, self._last_try = True, time.monotonic()
        threading.Thread(target=self._load, args=self._args, daemon=True).start()

    def _load(self, model, compute_type, threads):
        try:
            from faster_whisper import WhisperModel
            self.model = WhisperModel(model, device="cpu", compute_type=compute_type, cpu_threads=threads)
            log.info("Tal till text klar: %s", model)
        except Exception as e:  # noqa: BLE001
            self.error = str(e)[:200]
            log.error("Tal till text kunde inte laddas (%s) – bara tonläge analyseras", e)
        finally:
            self.loading = False

    @property
    def ready(self) -> bool:
        return self.model is not None

    def transcribe(self, pcm: np.ndarray) -> str:
        return self.transcribe_with_language(pcm).text

    def transcribe_with_language(self, pcm: np.ndarray) -> Transcript:
        if not self.model:
            return Transcript()
        automatic = self.language == "auto"
        segments, info = self.model.transcribe(
            pcm, language=None if automatic else self.language, beam_size=1, vad_filter=False,
            condition_on_previous_text=False, without_timestamps=True)
        text = " ".join(s.text.strip() for s in segments
                        if getattr(s, "avg_logprob", 0) >= -1.2 and
                        getattr(s, "no_speech_prob", 0) < .6).strip()
        return Transcript(text, info.language, info.language_probability if automatic else None, automatic)

    def status(self) -> dict:
        return {"model": self.model_name, "ready": self.ready, "loading": self.loading, "error": self.error, "automatic": self.language == "auto"}


# --------------------------------------------------------------- ordlistor

# Ordstammar – matchar början av ord ("glad" träffar glad, gladare, gladast).
POSITIVE = """bra jättebra toppen super kul roligt rolig glad gilla älsk tack härlig fantastisk
underbar perfekt utmärkt grym grymt snygg fin fint trevlig skön skönt nöjd lycklig lyckad
smart klok bäst bättre intressant spännande kanon absolut gärna ja visst precis rätt
hjälpsam vänlig varm lugn tryggt trygg stolt glädje framgång vinn lösning möjlighet
uppskatt beundr imponer gött najs fett""".split()
NEGATIVE = """dålig dåligt sämre sämst tråkig tråkigt ledsen arg förbannad irriter jobbig jobbigt
hemsk hemskt fel problem orolig oro rädd stress tröt trött besvik sur hat hata skit
värdelös dum idiot fruktansvärd katastrof misslyck förlor svår svårt tung tungt ont
ångest skam skäm pinsam orättvis falsk ljug lögn klag kritik tyvärr synd nej aldrig
konflikt bråk meningslös less trist hopplös""".split()
NEGATIONS = {"inte", "ej", "aldrig", "inga", "ingen", "inget", "knappast", "icke"}
INTENSIFIERS = {"väldigt", "jätte", "så", "otroligt", "riktigt", "super", "extremt", "verkligen",
                "helt", "mycket", "sjukt", "galet", "fruktansvärt"}
STOPWORDS = set("""och i att det som en på är av för med till den har de inte om ett han men
var jag sig från vi så kan man när år säger hon under också efter eller nu sin där vid mot
ska skulle kommer ut får bara då sina två vara alla andra mycket ju hur här honom dem utan
vad blir varit eftersom vilket sedan sitt någon något dig mig du jo ja nej okej typ liksom
alltså asså vet tror tycker känns kanske lite bra mer bli just finns gör gjorde hade
detta denna dessa oss era ert din ditt mina mitt min hans hennes deras""".split())

_WORD = re.compile(r"[a-zåäöéü]+", re.I)


def analyze_text(text: str) -> dict:
    """Snabb lokal tolkning: sentiment -1..1, säkerhet, nyckelord, fråga/utrop."""
    words = [w.lower() for w in _WORD.findall(text)]
    score, hits, negate, boost = 0.0, 0, 0, 1.0
    for w in words:
        if w in NEGATIONS:
            negate = 3
            continue
        if w in INTENSIFIERS or w.startswith("jätte"):
            boost = 1.6
            if w in INTENSIFIERS:
                continue
        val = 0.0
        if any(w.startswith(p) for p in POSITIVE):
            val = 1.0
        elif any(w.startswith(n) for n in NEGATIVE):
            val = -1.0
        if val:
            if negate:
                val = -val * 0.8
            score += val * boost
            hits += 1
        negate = max(0, negate - 1)
        boost = 1.0
    sentiment = float(np.tanh(score / 2.0)) if hits else 0.0
    confidence = min(1.0, hits / max(3.0, len(words) / 4)) if words else 0.0
    counts: dict[str, int] = {}
    for w in words:
        if len(w) > 3 and w not in STOPWORDS:
            counts[w] = counts.get(w, 0) + 1
    keywords = [w for w, _ in sorted(counts.items(), key=lambda kv: (-kv[1], -len(kv[0])))[:5]]
    return {
        "sentiment": round(sentiment, 2),
        "confidence": round(confidence, 2),
        "words": len(words),
        "hits": hits,
        "keywords": keywords,
        "question": text.strip().endswith("?"),
        "exclamation": text.strip().endswith("!"),
    }
