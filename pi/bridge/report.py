"""
Gör en sessionslogg begriplig: en kort rapport på vanlig svenska.

1. sammandrag() räknar ihop loggen på Pi:n (gratis, lämnar aldrig Pi:n).
2. Finns en moln-nyckel får den billigaste modellen skriva om sammandraget till
   löpande text. Bara siffror och känsloord skickas – inga bilder, inget ljud,
   inga ord från samtalet. Utan nyckel sparas sammandraget som det är.

Rapporten sparas bredvid loggen som session_....rapport.txt
"""
from __future__ import annotations

import json
import logging
import math
import threading
from collections import Counter, defaultdict
from pathlib import Path

from . import conversation, languages, pets, layouts, diagnostics

log = logging.getLogger("pi_bridge")

PROMPT = """Du får ett sammandrag av en automatisk känsloanalys av ett möte eller samtal.
Skriv en kort rapport på enkel, naturlig svenska (högst 200 ord) för en lekman:
hur stämningen var, när den ändrades, vad som märktes hos varje person och eventuella varningar.
Använd bara uppgifterna nedan och hitta inte på orsaker eller händelser.
Skriv "verkade", inte "var": det är tolkningar av miner och tonläge. Uttala dig inte om
attraktion, romantik, hälsa eller personlighet. Ingen rubrikformatering.

Sammandrag:
"""


def _mood(v: float) -> str:
    return ("tydligt positiv" if v > 0.4 else "ganska positiv" if v > 0.15 else
            "neutral" if v > -0.15 else "lite negativ" if v > -0.4 else "tydligt negativ")


EXPERIMENT_HEADING = "Experimentell intresseanalys – positiva ansiktsuttryck"


def _expression_section(ticks: list[dict]) -> list[str]:
    observations: dict[int, list[dict]] = defaultdict(list)
    for row in ticks:
        for pid, signal in row.get("attraction", []):
            score = signal.get("score")
            if pid != 0 and isinstance(score, (int, float)) and math.isfinite(score) and 0 <= score <= 0.55:
                observations[pid].append(signal)
    lines = [
        EXPERIMENT_HEADING,
        "Index 0–0,55: 0,30 vid valens över 0,2 och 0,25 vid modellklassning glad. "
        "Vikterna är experimentella, inte validerade; indexet mäter inte attraktion, avsikter eller samtycke.",
    ]
    for pid, samples in sorted(observations.items()):
        n = len(samples)
        if n < 5:
            lines.append(f"Person {pid}: för litet underlag ({n} loggade observationer).")
            continue
        mean = sum(x["score"] for x in samples) / n
        positive = sum(x.get("positive_valence") is True for x in samples)
        happy = sum(x.get("happy_class") is True for x in samples)
        lines.append(f"Person {pid}: medelindex {mean:.2f} av 0,55 ({n} loggade observationer); "
                     f"positiv valens {positive}/{n}, klassad som glad {happy}/{n}.")
    if not observations:
        lines.append("Inget tillförlitligt individuellt underlag (t.ex. värmekamera, publikläge "
                     "eller osäkra modellresultat).")
    return lines


def summarize_log(path: Path) -> str | None:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    ticks = [r for r in rows if "n" in r and "t" in r]
    speech = [r for r in rows if r.get("type") == "speech"]
    events = [r for r in rows if r.get("type") == "event" and r.get("kind") not in ("started", "stopped", "enrolled")]
    start = next((r for r in rows if r.get("type") == "start"), {})
    if not start.get("local_test") and not ticks and not speech and not start.get("layout") and not start.get("conversation") and not start.get("pets") and start.get("attraction") is not True:
        return None
    stop = next((r for r in rows if r.get("type") == "stop"), {})
    out = [f"Start: {start.get('time', '?').replace('T', ' ')}. Läge: {start.get('mode', '?')}. "
           f"Längd: {stop.get('minutes', '?')} minuter."]
    if ticks and start.get("camera") != "off":
        out.append(f"Antal personer i bild: som mest {max(r['n'] for r in ticks)}.")

    with_v = [r for r in ticks if "v" in r]
    if with_v:
        mean = sum(r["v"] for r in with_v) / len(with_v)
        out.append(f"Stämningen totalt: {_mood(mean)} ({mean:+.2f} på skalan -1 till +1).")
        parts = min(6, max(1, len(with_v) // 30))
        size = len(with_v) // parts
        for i in range(parts):
            chunk = with_v[i * size:] if i == parts - 1 else with_v[i * size:(i + 1) * size]
            v = sum(r["v"] for r in chunk) / len(chunk)
            common = Counter(r["d"] for r in chunk).most_common(2)
            out.append(f"  {chunk[0]['t'][:5]}–{chunk[-1]['t'][:5]}: {_mood(v)}, mest "
                       + " och ".join(k for k, _ in common))

    feelings: dict[int, Counter] = defaultdict(Counter)
    nuances: dict[int, Counter] = defaultdict(Counter)
    for r in ticks:
        for p in r.get("p", []):
            if p[1]:
                feelings[p[0]][p[1]] += 1
        for pid, names in r.get("x", []):
            nuances[pid].update(names)
    for pid, c in sorted(feelings.items()):
        total = sum(c.values())
        if total < 5:
            continue
        who = "Du" if pid == 0 else f"Person {pid}"
        line = f"{who}: " + ", ".join(f"{k} {v / total:.0%}" for k, v in c.most_common(3))
        if nuances[pid]:
            line += ". Nyanser som märktes: " + ", ".join(
                f"{k} ({v / total:.0%} av tiden)" for k, v in nuances[pid].most_common(4))
        out.append(line)

    if speech:
        tones = Counter(r.get("tone") for r in speech if r.get("tone"))
        out.append(f"Tal: {len(speech)} yttranden. Tonläge: " +
                   ", ".join(f"{k} {v}" for k, v in tones.most_common(4)) + ".")
    speakers = stop.get("speakers") or []
    if not speakers and any(r.get("speaker_id") for r in speech):
        # Recovery for interrupted sessions without a stop row: no unverified face links.
        by_voice = defaultdict(lambda: {"seconds": 0.0, "utterances": 0})
        for row in speech:
            key = row.get("speaker_id")
            if not key:
                continue
            v = by_voice[key]
            v["label"] = row.get("speaker_label", key)
            v["seconds"] += row.get("voiced_seconds", row.get("duration")) or 0
            v["utterances"] += 1
        total = sum(v["seconds"] for v in by_voice.values())
        speakers = [{**v, "share": v["seconds"] / total if total else 0} for v in by_voice.values()]
    if speakers:
        out.append("Röster under sessionen (uppskattad analyserad taltid):")
        for voice in speakers:
            who = voice.get("label", "Okänd talare")
            face = voice.get("face_id")
            if face is not None and face != 0:
                who += f" · kopplad till Person {face} (uppskattning)"
            if voice.get("observations") == 1:
                who += " · preliminär röstprofil"
            out.append(f"  {who}: {voice.get('seconds', 0):.1f} s ({voice.get('share', 0):.0%}), "
                       f"{voice.get('utterances', 0)} yttranden.")
        out.append("Okända/blandade röster redovisas separat. Taltid avser analyserade ljudavsnitt, "
                   "inte exakt taltid; överlappande tal kan inte särskiljas säkert.")
    if stop.get("talk_share") is not None:
        out.append(f"Din andel av taltiden: {stop['talk_share']:.0%}.")
    for pid, rel in (stop.get("relations") or {}).items():
        bits = [f"{label} {rel[k]:+.2f}" for k, label in
                (("reaction", "reaktion när du pratat"), ("mirroring", "spegling av ditt humör"))
                if isinstance(rel.get(k), (int, float))]
        if bits:
            out.append(f"Person {pid} mot dig: " + ", ".join(bits) + " (-1 till +1).")
    if events:
        out.append("Händelser:")
        out += [f"  {e.get('clock', '')[:5]} {e.get('title', '')}" for e in events[:25]]
    if start.get("layout"):
        out.extend(["", *layouts.section(start["layout"])])
    if start.get("pets") is True:
        out.extend(["", *pets.section([r for r in rows if r.get("type") == "pet_sample"])])
    if start.get("local_test"):
        windows = [r for r in rows if r.get("type") == "audio_window"]
        out.extend(["", *diagnostics.section(ticks, windows, stop)])
        out.extend(["", "Lokalt helhetstest – endast observerbara signaler.",
                    "Talarantal per fönster, inte unika personer under hela sessionen."])
        if start.get("camera") == "off":
            out.append("Kamera avsiktligt avstängd – inga bildmått.")
        for r in windows:
            out.append(f"  {r['from_s']} s: {r['speakers']} talargrupper, uppskattat överlapp {r['overlap_s']} s, ljud: {r['sounds']}")
            if "sherpa_threads" in r:
                out.append(f"    Sherpa: {r['sherpa_threads']} trådar, {r.get('sherpa_s')} s.")
            for name, source in (r.get("model_sources") or {}).items():
                out.append(f"    Källa {name}: {source}")
            for seg in r.get("segments", []):
                out.append(f"    Sherpa +{seg['start']}–{seg['end']} s, talargrupp {seg['speaker']}.")
            for m in r.get("speaker_metrics", []):
                if "speaker" in m:
                    out.append(f"    Grova akustiska mått (ej facit) grupp {m['speaker']}: {m}")
            for ev in r.get("sound_events", []):
                if "at" in ev and "score" in ev:
                    out.append(f"    YAMNet +{ev['at']} s: {ev['label']}, råpoäng {ev['score']} (ej sannolikhet).")
            d = r.get("prosody_diagnostics") or {}
            if d:
                out.append(f"    Prosodilabb: {d.get('status')}, {d.get('sampled_seconds', 0)} s urval. Återanvända modeller: {d.get('models_reused', False)}.")
                for name, m in d.get("models", {}).items():
                    out.append(f"      {name}: RTF {m.get('rtf')}, tonande ramar {m.get('voiced_frames', 0)}, fel {m.get('error') or '–'}")
                for w in d.get("windows", []):
                    pitches = ", ".join(f"{n}: {m.get('median_hz')} Hz" if not m.get('error') else f"{n}: fel" for n,m in w.get("models", {}).items())
                    out.append(f"      +{w['from_s']}–{w['to_s']} s, grupp {w['speaker']}, RMS {w['rms_dbfs']} dBFS; {pitches}")
                    for pair, a in w.get("agreement", {}).items():
                        out.append(f"        {pair}: {a['within_50_cents_pct']} % inom 50 cent (n={a['both_voiced']}); tonande/otonande {a['voicing_agree_pct']} % (n={a['shared_frames']}).")
        out.append(f"Färdiga fönster: {len(windows)}. Överhoppade: {(stop.get('live_acoustic') or {}).get('dropped', 0)}.")
    lang = languages.section(speech)
    if lang:
        out.extend(["", *lang])
    if start.get("attraction") is True:
        out.extend(["", *_expression_section(ticks)])
    if start.get("conversation") is True:
        result = next((r for r in rows if r.get("type") == "conversation"), {})
        out.extend(["", *conversation.section(speech, result, start.get("attraction") is True)])
    return "\n".join(out)


class ReportWriter:
    def __init__(self, cfg, cloud):
        self.cfg, self.cloud = cfg, cloud
        self._lock = threading.Lock()
        self._pending = set()

    def pending(self, path):
        return path.resolve() in self._pending

    def write(self, log_path: Path) -> Path | None:
        """Skapar (eller skriver om) rapporten. Kan ta några sekunder vid molnanrop."""
        with self._lock:
            digest = summarize_log(log_path)
            if digest is None:
                return None
            text = None
            # Never send any material from an explicitly local test to a cloud report.
            try:
                with log_path.open(encoding="utf-8") as f:
                    is_local = bool(json.loads(f.readline()).get("local_test"))
            except (OSError, ValueError):
                is_local = True
            if self.cfg.report_cloud and not is_local:
                # Experimentdelen skrivs lokalt och skickas aldrig som extra underlag.
                cloud_digest = digest.split("\n" + EXPERIMENT_HEADING, 1)[0]
                cloud_digest = cloud_digest.split("\n" + conversation.HEADING, 1)[0]
                cloud_digest = cloud_digest.split("\n" + languages.HEADING, 1)[0]
                cloud_digest = cloud_digest.split("\n" + pets.HEADING, 1)[0]
                cloud_digest = cloud_digest.split("\n" + layouts.HEADING, 1)[0]
                cloud_lines = []
                in_voice_section = False
                for line in cloud_digest.splitlines():
                    if line.startswith("Röster under sessionen"):
                        in_voice_section = True
                    elif in_voice_section and line.startswith("Okända/blandade röster"):
                        in_voice_section = False
                    elif not in_voice_section:
                        cloud_lines.append(line)
                text = self.cloud.write_text(PROMPT + "\n".join(cloud_lines)[:6000], max_tokens=600)
            body = (text.strip() + "\n\n----- Underlag -----\n" + digest) if text else digest
            out = log_path.with_suffix(".rapport.txt")
            out.write_text(body + "\n", encoding="utf-8-sig")
            log.info("Rapport sparad: %s (%s)", out.name, "moln" if text else "lokal")
            return out

    def write_later(self, log_path: Path | None, context=None) -> None:
        if not log_path:
            return

        self._pending.add(log_path.resolve())

        def run():
            try:
                if context:
                    result = context.finish()
                    # Append to the original closed session only, never the active recorder.
                    with log_path.open("r+", encoding="utf-8") as fh:
                        fh.seek(0, 2)
                        fh.write(json.dumps(result, ensure_ascii=False) + "\n")
                self.write(log_path)
            except Exception:  # noqa: BLE001
                log.exception("Kunde inte skriva rapporten")
            finally:
                self._pending.discard(log_path.resolve())

        threading.Thread(target=run, name="rapport", daemon=False).start()
