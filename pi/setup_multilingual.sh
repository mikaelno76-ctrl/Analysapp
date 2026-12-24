#!/usr/bin/env bash
# Explicit migration to local multilingual Whisper. Keep all other Pi configuration.
set -euo pipefail
cd "$(dirname "$0")"
.venv/bin/python - <<'PY'
import json
from pathlib import Path
from datetime import datetime
from faster_whisper import WhisperModel

path = Path("config.json")
cfg = json.loads(path.read_text()) if path.exists() else {}
if not isinstance(cfg, dict):
    raise ValueError("config.json måste innehålla ett JSON-objekt")
opts = {"device": "cpu", "compute_type": cfg.get("asr_compute_type", "int8"),
        "cpu_threads": cfg.get("asr_threads", 2)}
WhisperModel("base", **opts)
if path.exists() and (cfg.get("asr_model"), cfg.get("asr_language")) != ("base", "auto"):
    backup = path.with_name("config.json.backup-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    backup.write_bytes(path.read_bytes())
cfg.update(asr_model="base", asr_language="auto")
tmp = path.with_suffix(".json.tmp")
tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
tmp.replace(path)
print("Flerspråkig Whisper klar")
PY
