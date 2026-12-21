"""Speech-to-text bake-off on the campaign's own utterances (offline, on this Mac).

    .venv/bin/python scripts/e2e/stt_bakeoff.py [--models parakeet:v3,whisper:small,...] [--voices Samantha,Daniel]

Every distinct utterance in scripts/e2e/groups/g*.py is synthesized with each voice
(macOS `say`), converted to the 24 kHz mono PCM16 Freefall's brain receives, and
transcribed by each on-device model through Freefall's own make_stt. Reports word
error rate, exact-match rate (case and punctuation ignored) and latency per model.
Writes benchmarks/reliability/stt_bakeoff.json.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
WORK = Path("/tmp/freefall-e2e/stt")


def utterances() -> list[str]:
    out = []
    for f in sorted((HERE / "groups").glob("g[0-9][0-9].py")):
        spec = importlib.util.spec_from_file_location(f.stem, f)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        for sc in mod.SCENARIOS.values():
            for u in sc.get("say") or []:
                u = re.sub(r"\[\[[^\]]*\]\]", " ", u).strip()  # say(1) markup is not words
                if u and u not in out and len(u) < 160:
                    out.append(u)
    return out


def norm(t: str) -> list[str]:
    return re.sub(r"[^a-z0-9' ]+", " ", t.lower().replace("’", "'")).split()


def wer(ref: list[str], hyp: list[str]) -> float:
    d = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        prev, d[0] = d[0], i
        for j, h in enumerate(hyp, 1):
            cur = d[j]
            d[j] = min(d[j] + 1, d[j - 1] + 1, prev + (r != h))
            prev = cur
    return d[len(hyp)] / max(1, len(ref))


def pcm(text: str, voice: str) -> bytes:
    WORK.mkdir(parents=True, exist_ok=True)
    key = re.sub(r"[^a-z0-9]+", "_", f"{voice}_{text.lower()}")[:90]
    raw = WORK / f"{key}.s16"
    if not raw.exists():
        aiff = WORK / f"{key}.aiff"
        subprocess.run(["say", "-v", voice, "-o", str(aiff), text], check=True)
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(aiff), "-ac", "1", "-ar", "24000",
                        "-f", "s16le", str(raw)], check=True)
        aiff.unlink(missing_ok=True)
    return raw.read_bytes()


async def run(models: list[str], voices: list[str]) -> dict:
    sys.path.insert(0, str(ROOT / "src"))
    from freefall.audio.stt import make_stt
    from freefall.config import Config

    utts = utterances()
    report = {"utterances": len(utts), "voices": voices, "models": {}}
    for spec in models:
        stt = make_stt(spec, Config())
        rows, lat = [], []
        await stt.transcribe(pcm("warm up", voices[0]), 24000)  # load once; cold load reported separately
        for v in voices:
            for u in utts:
                audio = pcm(u, v)
                t0 = time.monotonic()
                try:
                    out = await stt.transcribe(audio, 24000)
                except Exception as exc:  # noqa: BLE001
                    out = f"<error {type(exc).__name__}>"
                lat.append((time.monotonic() - t0) * 1000)
                ref, hyp = norm(u), norm(out or "")
                rows.append({"voice": v, "ref": u, "hyp": out, "wer": round(wer(ref, hyp), 3), "exact": ref == hyp})
        report["models"][spec] = {
            "wer_mean": round(statistics.mean(r["wer"] for r in rows), 4),
            "exact_rate": round(sum(r["exact"] for r in rows) / len(rows), 4),
            "latency_ms_p50": round(statistics.median(lat)),
            "latency_ms_p95": round(sorted(lat)[int(0.95 * (len(lat) - 1))]),
            "n": len(rows),
            "worst": sorted(rows, key=lambda r: -r["wer"])[:8],
        }
        print(spec, {k: v for k, v in report["models"][spec].items() if k != "worst"}, flush=True)
    return report


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default="parakeet:v3,whisper:small,whisper:turbo,canary:180m-flash")
    ap.add_argument("--voices", default="Samantha,Daniel")
    a = ap.parse_args()
    rep = asyncio.run(run(a.models.split(","), a.voices.split(",")))
    out = ROOT / "benchmarks/reliability/stt_bakeoff.json"
    out.write_text(json.dumps(rep, indent=1))
    print("wrote", out)


if __name__ == "__main__":
    main()
