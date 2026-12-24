"""
Moln-AI som "andra åsikt" när Pi:n är osäker – byggd för att kosta så lite som möjligt:

  * Frågar bara när en person varit osäker i flera sekunder (inte varje bildruta).
  * Samlar upp till 4 osäkra ansikten i EN liten bild (112 px per ansikte) = ett anrop.
  * Kort fråga, kort JSON-svar (några tiotal tokens ut).
  * Spärrar: minst 10 s mellan anrop, samma person max 1 gång/minut, tak per dygn.
  * Skickar bara utklippta ansikten – aldrig hela bilden.
  * Flera leverantörer i kedja: fungerar inte den första provas nästa.

Nycklar läses från miljön (secrets.env): ANTHROPIC_API_KEY, GEMINI_API_KEY, OPENAI_API_KEY.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import queue
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import cv2
import numpy as np

from .config import Config
from .detectors import Face
from .emotion import EMOTIONS, aligned_face
from .nuance import CLOUD_NUANCES

log = logging.getLogger("pi_bridge")

# Molnet svarar på engelska (färre tokens, säkrare tolkning) – vi översätter.
EN_LABELS = ["neutral", "happy", "surprised", "sad", "angry", "disgusted", "fearful", "contemptuous"]
EN_TO_INDEX = {e: i for i, e in enumerate(EN_LABELS)}
ENV_KEYS = {"anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY", "openai": "OPENAI_API_KEY"}


@dataclass
class CloudRequest:
    track_id: int
    face: Face
    local_probs: np.ndarray


@dataclass
class CloudVerdict:
    track_id: int
    emotion_index: int
    confidence: float
    provider: str
    nuance: str | None = None

    @property
    def emotion(self) -> str:
        return EMOTIONS[self.emotion_index]


class CloudAdvisor:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.providers = [p for p in cfg.cloud_providers if os.environ.get(ENV_KEYS.get(p, ""), "").strip()]
        self.enabled = bool(cfg.cloud_enabled and self.providers)
        self._usage_path = Path(cfg.logs_dir) / "cloud_usage.json"
        self.usage = self._load_usage()
        self._context_provider = 0
        self._request_lock = threading.Lock()
        self._jobs: queue.Queue = queue.Queue(maxsize=1)
        self._results: queue.Queue = queue.Queue()
        self._busy = threading.Event()
        self._last_call = 0.0
        self._asked: dict[int, float] = {}       # track_id -> senaste frågan
        if self.enabled:
            threading.Thread(target=self._worker, name="moln", daemon=True).start()
            log.info("Moln-AI aktiv: %s", ", ".join(f"{p} ({cfg.cloud_models.get(p)})" for p in self.providers))
        else:
            log.info("Moln-AI av (ingen API-nyckel i secrets.env)")

    # ---------------------------------------------------------------- publikt

    def status(self) -> dict:
        self._roll_day()
        return {"enabled": self.enabled, "providers": self.providers,
                "models": {p: self.cfg.cloud_models.get(p) for p in self.providers},
                "max_calls_per_day": self.cfg.cloud_max_calls_per_day, **self.usage}

    def reset_session(self) -> None:
        self._asked.clear()

    def maybe_ask(self, frame: np.ndarray, candidates: list[CloudRequest]) -> bool:
        """Anropas från analysloopen med personer som varit osäkra länge nog."""
        if not self.enabled or not candidates or self._busy.is_set():
            return False
        now = time.monotonic()
        if now - self._last_call < self.cfg.cloud_min_interval_s:
            return False
        self._roll_day()
        if self.usage["calls_today"] >= self.cfg.cloud_max_calls_per_day:
            return False
        fresh = [c for c in candidates
                 if now - self._asked.get(c.track_id, -1e9) >= self.cfg.cloud_person_cooldown_s]
        if not fresh:
            return False
        fresh = fresh[: self.cfg.cloud_max_faces_per_call]
        image = self._montage(frame, fresh)
        if image is None:
            return False
        for c in fresh:
            self._asked[c.track_id] = now
        self._last_call = now
        self._busy.set()
        try:
            self._jobs.put_nowait(("faces", image, fresh))
        except queue.Full:
            self._busy.clear()
            return False
        return True

    def take_results(self) -> list[CloudVerdict]:
        out = []
        while True:
            try:
                out.extend(self._results.get_nowait())
            except queue.Empty:
                return out

    # ----------------------------------------------------------- bild + fråga

    def _montage(self, frame: np.ndarray, reqs: list[CloudRequest]) -> bytes | None:
        px = self.cfg.cloud_face_px
        tiles = []
        for i, r in enumerate(reqs, 1):
            crop = aligned_face(frame, r.face, px)
            if crop is None:
                return None
            cv2.rectangle(crop, (0, 0), (18, 18), (0, 0, 0), -1)
            cv2.putText(crop, str(i), (4, 15), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
            tiles.append(crop)
        cols = 1 if len(tiles) == 1 else 2
        while len(tiles) % cols:
            tiles.append(np.zeros_like(tiles[0]))
        rows = [np.hstack(tiles[i:i + cols]) for i in range(0, len(tiles), cols)]
        ok, buf = cv2.imencode(".jpg", np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 80])
        return buf.tobytes() if ok else None

    @staticmethod
    def _prompt(reqs: list[CloudRequest]) -> str:
        hints = []
        for i, r in enumerate(reqs, 1):
            top = np.argsort(r.local_probs)[::-1][:2]
            hints.append(f"{i}: " + "/".join(f"{EN_LABELS[j]} {r.local_probs[j]:.0%}" for j in top))
        return (f"{len(reqs)} numbered face crop(s). For each, choose the facial emotion: "
                f"{', '.join(EN_LABELS)}. Also give the closest nuance x from: {', '.join(CLOUD_NUANCES)}. "
                f"Local model guess: {'; '.join(hints)}. "
                'Reply ONLY JSON: [{"n":1,"e":"happy","c":0.8,"x":"amused"}]')

    @staticmethod
    def parse(text: str, n: int) -> list[tuple[int, int, float, str | None]]:
        """Plockar ut [(nummer, känsloindex, säkerhet)] ur svaret, tål extra text runt JSON."""
        m = re.search(r"\[.*\]", text, re.S)
        if not m:
            return []
        try:
            items = json.loads(m.group(0))
        except json.JSONDecodeError:
            return []
        out = []
        for it in items if isinstance(items, list) else []:
            try:
                num = int(it.get("n"))
                label = str(it.get("e", "")).lower().strip()
                conf = float(it.get("c", 0.6))
            except (TypeError, ValueError, AttributeError):
                continue
            if 1 <= num <= n and label in EN_TO_INDEX:
                out.append((num, EN_TO_INDEX[label], max(0.0, min(1.0, conf)),
                            CLOUD_NUANCES.get(str(it.get("x", "")).lower().strip())))
        return out

    # ------------------------------------------------------------- arbetare

    def _worker(self) -> None:
        while True:
            kind, payload, extra = self._jobs.get()
            try:
                if kind == "faces":
                    self._ask_chain(payload, extra)
                else:
                    self._ask_text_chain(payload, extra)
            finally:
                self._busy.clear()

    # -------------------------------------------------------- text (tal)

    def maybe_ask_text(self, info: dict, callback) -> bool:
        """
        Tolka ett kort yttrande i molnet. info: text, speaker, tone, face. Bara texten
        (oftast 5–30 ord) och några ord om tonläget skickas – aldrig ljudet.
        callback(dict | None) anropas i moln-tråden med {"s", "e", "i"}.
        """
        if not self.enabled or self._busy.is_set():
            return False
        now = time.monotonic()
        if now - self._last_call < self.cfg.cloud_min_interval_s:
            return False
        self._roll_day()
        if self.usage["calls_today"] >= self.cfg.cloud_max_calls_per_day:
            return False
        self._last_call = now
        self._busy.set()
        try:
            self._jobs.put_nowait(("text", info, callback))
        except queue.Full:
            self._busy.clear()
            return False
        return True

    def _ask_text_chain(self, info: dict, callback) -> None:
        prompt = (f"Swedish speech ({info.get('speaker', 'someone')}). Voice tone: {info.get('tone', '?')}. "
                  f"Face: {info.get('face', 'not visible')}. Text: \"{info['text'][:300]}\". "
                  f"Judge the speaker's real feeling. Emotions: {', '.join(EN_LABELS)}. "
                  'Reply ONLY JSON: {"s":<-1..1 sentiment>,"e":"<emotion>","i":<true if ironic/sarcastic>}')
        for provider in self.providers:
            try:
                text = self._invoke(provider, "text", prompt)
            except Exception as e:  # noqa: BLE001
                self.usage["last_error"] = f"{provider}: {e}"[:300]
                log.warning("Moln-AI (text) %s misslyckades: %s", provider, e)
                continue
            m = re.search(r"\{.*\}", text, re.S)
            try:
                d = json.loads(m.group(0)) if m else None
                result = {"s": max(-1.0, min(1.0, float(d.get("s", 0)))),
                          "e": EMOTIONS[EN_TO_INDEX[str(d.get("e", "neutral")).lower()]]
                          if str(d.get("e", "")).lower() in EN_TO_INDEX else None,
                          "i": bool(d.get("i", False)), "provider": provider}
            except (TypeError, ValueError, AttributeError):
                continue
            callback(result)
            return
        callback(None)

    def _invoke(self, provider, method, *args):
        # The previous report can still be running when the next session starts.
        # Serialize the quota check, provider request and accounting off the camera thread.
        with self._request_lock:
            self._roll_day()
            if self.usage["calls_today"] >= self.cfg.cloud_max_calls_per_day:
                return ""
            t0 = time.monotonic()
            text, tin, tout = getattr(self, f"_{method}_{provider}")(*args)
            self._count(provider, tin, tout, time.monotonic() - t0)
            return text

    def ask_context(self, prompt):
        """One provider per batch. Do not copy transcript fragments from errors into logs."""
        if not self.enabled:
            return None
        provider = self.providers[self._context_provider % len(self.providers)]
        try:
            return self._invoke(provider, "text", prompt, 600, True)
        except Exception:
            self._context_provider += 1
            log.warning("Samtalsanalys via %s misslyckades", provider)
            return None

    def write_text(self, prompt: str, max_tokens: int = 600) -> str | None:
        """Löpande text från billigaste tillgängliga modell. Blockerar – kör i egen tråd."""
        if not self.enabled:
            return None
        self._roll_day()
        if self.usage["calls_today"] >= self.cfg.cloud_max_calls_per_day:
            return None
        for provider in self.providers:
            try:
                text = self._invoke(provider, "text", prompt, max_tokens, False)
            except Exception as e:  # noqa: BLE001
                self.usage["last_error"] = f"{provider}: {e}"[:300]
                log.warning("Moln-AI (rapport) %s misslyckades: %s", provider, e)
                continue
            if text.strip():
                return text
        return None

    def _text_anthropic(self, prompt: str, max_tokens: int = 40, as_json: bool = True):
        data = self._post(
            "https://api.anthropic.com/v1/messages",
            {"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01"},
            {"model": self.cfg.cloud_models["anthropic"], "max_tokens": max_tokens,
             "messages": [{"role": "user", "content": prompt}]})
        u = data.get("usage", {})
        return "".join(b.get("text", "") for b in data.get("content", [])), u.get("input_tokens", 0), u.get("output_tokens", 0)

    def _text_gemini(self, prompt: str, max_tokens: int = 40, as_json: bool = True):
        model = self.cfg.cloud_models["gemini"]
        data = self._post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            {"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
            {"contents": [{"parts": [{"text": prompt}]}],
             "generationConfig": {"maxOutputTokens": max(300, max_tokens * 2),
                                  **({"responseMimeType": "application/json"} if as_json else {})}})
        parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        u = data.get("usageMetadata", {})
        return "".join(p.get("text", "") for p in parts), u.get("promptTokenCount", 0), u.get("candidatesTokenCount", 0)

    def _text_openai(self, prompt: str, max_tokens: int = 40, as_json: bool = True):
        body = {"model": self.cfg.cloud_models["openai"], "max_completion_tokens": max(300, max_tokens * 2),
                "reasoning_effort": "minimal", "messages": [{"role": "user", "content": prompt}]}
        headers = {"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"}
        try:
            data = self._post("https://api.openai.com/v1/chat/completions", headers, body)
        except RuntimeError as e:
            if "reasoning_effort" not in str(e):
                raise
            body.pop("reasoning_effort")
            data = self._post("https://api.openai.com/v1/chat/completions", headers, body)
        u = data.get("usage", {})
        return data["choices"][0]["message"].get("content") or "", u.get("prompt_tokens", 0), u.get("completion_tokens", 0)

    def _ask_chain(self, image: bytes, reqs: list[CloudRequest]) -> None:
        b64 = base64.b64encode(image).decode()
        prompt = self._prompt(reqs)
        for provider in self.providers:
            try:
                text = self._invoke(provider, "call", b64, prompt, len(reqs))
            except Exception as e:  # noqa: BLE001
                self.usage["last_error"] = f"{provider}: {e}"[:300]
                log.warning("Moln-AI %s misslyckades: %s", provider, e)
                continue
            parsed = self.parse(text, len(reqs))
            if not parsed:
                log.warning("Moln-AI %s gav oläsbart svar: %.120s", provider, text)
                continue
            self._results.put([CloudVerdict(reqs[num - 1].track_id, idx, conf, provider, nuance)
                               for num, idx, conf, nuance in parsed])
            return

    # ----------------------------------------------------------- leverantörer

    @staticmethod
    def _post(url: str, headers: dict, body: dict) -> dict:
        req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"HTTP {e.code}: {e.read()[:200].decode(errors='replace')}") from e

    def _call_anthropic(self, b64: str, prompt: str, n: int):
        data = self._post(
            "https://api.anthropic.com/v1/messages",
            {"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01"},
            {"model": self.cfg.cloud_models["anthropic"], "max_tokens": 30 + 30 * n,
             "messages": [{"role": "user", "content": [
                 {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64}},
                 {"type": "text", "text": prompt}]}]})
        text = "".join(b.get("text", "") for b in data.get("content", []))
        u = data.get("usage", {})
        return text, u.get("input_tokens", 0), u.get("output_tokens", 0)

    def _call_gemini(self, b64: str, prompt: str, n: int):
        model = self.cfg.cloud_models["gemini"]
        data = self._post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            {"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
            {"contents": [{"parts": [{"inline_data": {"mime_type": "image/jpeg", "data": b64}},
                                     {"text": prompt}]}],
             # Plats för modellens eventuella tankesteg – vi betalar bara för det som används.
             "generationConfig": {"maxOutputTokens": 400, "responseMimeType": "application/json"}})
        parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts)
        u = data.get("usageMetadata", {})
        return text, u.get("promptTokenCount", 0), u.get("candidatesTokenCount", 0)

    def _call_openai(self, b64: str, prompt: str, n: int):
        body = {"model": self.cfg.cloud_models["openai"], "max_completion_tokens": 400,
                "reasoning_effort": "minimal",
                "messages": [{"role": "user", "content": [
                    {"type": "text", "text": prompt},
                    # detail=low: bilden kostar ett fast, litet antal tokens
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}", "detail": "low"}}]}]}
        headers = {"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"}
        try:
            data = self._post("https://api.openai.com/v1/chat/completions", headers, body)
        except RuntimeError as e:
            if "reasoning_effort" not in str(e):
                raise
            body.pop("reasoning_effort")          # modell utan tankesteg
            data = self._post("https://api.openai.com/v1/chat/completions", headers, body)
        text = data["choices"][0]["message"].get("content") or ""
        u = data.get("usage", {})
        return text, u.get("prompt_tokens", 0), u.get("completion_tokens", 0)

    # ------------------------------------------------------------ förbrukning

    def _load_usage(self) -> dict:
        base = {"day": date.today().isoformat(), "calls_today": 0, "tokens_in_today": 0,
                "tokens_out_today": 0, "by_provider": {}, "last_error": None, "last_call": None}
        try:
            saved = json.loads(self._usage_path.read_text())
            if saved.get("day") == base["day"]:
                base.update(saved)
        except (OSError, json.JSONDecodeError):
            pass
        return base

    def _roll_day(self) -> None:
        today = date.today().isoformat()
        if self.usage["day"] != today:
            self.usage.update(day=today, calls_today=0, tokens_in_today=0, tokens_out_today=0, by_provider={})

    def _count(self, provider: str, tin: int, tout: int, seconds: float) -> None:
        self._roll_day()
        u = self.usage
        u["calls_today"] += 1
        u["tokens_in_today"] += int(tin or 0)
        u["tokens_out_today"] += int(tout or 0)
        u["by_provider"][provider] = u["by_provider"].get(provider, 0) + 1
        u["last_call"] = {"provider": provider, "tokens_in": tin, "tokens_out": tout,
                          "seconds": round(seconds, 2), "time": time.strftime("%H:%M:%S")}
        try:
            self._usage_path.parent.mkdir(parents=True, exist_ok=True)
            self._usage_path.write_text(json.dumps(u, ensure_ascii=False))
        except OSError:
            pass
