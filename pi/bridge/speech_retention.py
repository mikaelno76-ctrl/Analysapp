"""Opt-in rolling microphone buffer. Never used for inference or cloud requests."""
from __future__ import annotations

import os
import threading
import wave
from pathlib import Path
import logging

log = logging.getLogger("pi_bridge")
SR = 16000
MAX_BYTES = 180 * SR * 2


class SpeechRetention:
    def __init__(self):
        self.lock = threading.Lock()
        self.enabled = False
        self.buf = bytearray()

    def start(self, enabled=False):
        with self.lock:
            self.buf.clear()
            self.enabled = enabled is True

    def feed(self, pcm):
        if len(pcm) % 2:
            return
        with self.lock:
            if self.enabled:
                self.buf.extend(pcm[-MAX_BYTES:])
                if len(self.buf) > MAX_BYTES:
                    del self.buf[:-MAX_BYTES]

    def finish(self, save=False):
        with self.lock:
            data = bytes(self.buf) if self.enabled and save else b""
            self.enabled = False
            self.buf.clear()
            return data


def private_open(path, mode):
    # Exclusive creation; the existing session file name is unique.
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    return os.fdopen(fd, mode)


def save_session(path: Path, pcm: bytes, transcriber):
    """Write opted-in audio, then use an already-loaded local model for text."""
    if not pcm:
        return
    wav = path.with_suffix(".speech.wav")
    txt = path.with_suffix(".speech.txt")
    try:
        with private_open(wav, "wb") as file, wave.open(file, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(pcm)
    except Exception:
        log.exception("Kunde inte spara samtyckt ljud")
        return

    def work():
        try:
            if transcriber is None or not transcriber.ready:
                raise RuntimeError("Lokal Whisper-modell inte tillgänglig")
            import numpy as np
            x = np.frombuffer(pcm, dtype="<i2").astype(np.float32)/32768
            # Use local loaded model only, no automatic downloads or cloud.
            segments, _ = transcriber.model.transcribe(
                x, language=None if transcriber.language == "auto" else transcriber.language,
                beam_size=1, vad_filter=True, condition_on_previous_text=False)
            lines = [f"[{s.start:.1f}–{s.end:.1f}s] {s.text.strip()}" for s in segments
                     if getattr(s,"avg_logprob",0)>=-1.2 and getattr(s,"no_speech_prob",0)<.6 and s.text.strip()]
            text = "Lokal maskintranskribering; kan innehålla fel. Tider från sparat ljud.\n" + "\n".join(lines)
        except Exception as e:
            text = "Transkribering kunde inte slutföras: "+type(e).__name__
        try:
            with private_open(txt, "w") as f:
                f.write(text+"\n")
        except Exception:
            log.exception("Kunde inte spara samtyckt transkript")
    threading.Thread(target=work, daemon=True, name="lokalt-transkript").start()
