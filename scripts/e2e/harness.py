"""Building blocks for unattended Freefall e2e runs (see run_case.py).

Input routes (recorded in every result as `input_path`):
  typed               text entered in Freefall's own command box, submitted with Return
  recorded_virtual    synthesized speech played into ZoomAudioDevice, a loopback
                      device Freefall Development has selected as its microphone
  recorded_acoustic   synthesized speech played on the default speakers and picked
                      up by the default microphone (the production audio path)
  injected_transcript diagnostic only: text sent as an on-device transcript; never
                      counts as a voice pass

All times are time.monotonic() seconds, the clock the brain trace (`m`) and the
Mac client's VoiceTrace (`m`) use, so the three line up without conversion.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import observer  # noqa: E402

WORK = Path("/tmp/freefall-e2e")
SPEECH = WORK / "speech"
AX = str(WORK / "ax")
VOICE = os.environ.get("FREEFALL_E2E_VOICE", "Samantha")
ZOOM_INDEX = os.environ.get("FREEFALL_E2E_ZOOM_INDEX", "5")  # ffmpeg audiotoolbox index of ZoomAudioDevice
BRAIN_TRACE = Path.home() / "Library/Logs/Freefall/trace"
APP_TRACE = Path.home() / "Library/Logs/Freefall Development/voice.jsonl"
APP = "Freefall Development"


def now() -> float:
    return time.monotonic()


# ------------------------------------------------------------------ speech
def speech_file(phrase: str) -> Path:
    SPEECH.mkdir(parents=True, exist_ok=True)
    safe = "".join(c if c.isalnum() else "_" for c in phrase.lower())[:60]
    wav = SPEECH / f"{safe}.wav"
    if not wav.exists():
        aiff = SPEECH / f"{safe}.aiff"
        subprocess.run(["say", "-v", VOICE, "-o", str(aiff), phrase], check=True)
        # 0.25 s of lead-in silence so a device wake-up never clips the first word.
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-t", "0.25",
                        "-i", "anullsrc=r=48000:cl=stereo", "-i", str(aiff), "-filter_complex",
                        "[1:a]aresample=48000,aformat=channel_layouts=stereo[s];[0:a][s]concat=n=2:v=0:a=1",
                        str(wav)], check=True)
        aiff.unlink(missing_ok=True)
    return wav


def duration(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True).stdout.strip()
    return float(out or 0)


def play(phrase: str, route: str) -> dict:
    """Play a synthesized phrase on the route; returns monotonic start/end of the audio."""
    wav = speech_file(phrase)
    start = now()
    if route == "recorded_virtual":
        # Also on the speakers (default output) so the person nearby hears what Freefall is
        # told. Freefall listens only to the virtual device, so this never reaches it twice.
        monitor = subprocess.Popen(["afplay", str(wav)]) if os.environ.get("FREEFALL_E2E_MONITOR", "1") == "1" else None
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-re", "-i", str(wav), "-f", "audiotoolbox",
                        "-audio_device_index", ZOOM_INDEX, "-"], check=True)
        if monitor:
            monitor.wait(timeout=30)
    elif route == "recorded_acoustic":
        subprocess.run(["afplay", str(wav)], check=True)
    else:
        raise ValueError(route)
    end = now()
    return {"phrase": phrase, "route": route, "audio_start_m": round(start, 4), "audio_end_m": round(end, 4),
            "speech_end_m": round(end - 0.05, 4), "wav_s": round(duration(wav), 3)}


# ----------------------------------------------------------------- Freefall UI
def ax(*args: str) -> str:
    return subprocess.run([AX, *args], capture_output=True, text=True, timeout=20).stdout.strip()


def ax_focus() -> dict:
    try:
        return json.loads(ax("focus"))
    except ValueError:
        return {}


# ------------------------------------------------------------------ observer
def page_state(page: str = "feedback.html") -> dict:
    st = asyncio.run(observer.cdp_eval(observer.STATE_JS, page))
    m = now()
    st["m"] = m
    # performance.now() (ms) of this page mapped to monotonic seconds.
    st["perf_to_m"] = m - st["perfNow"] / 1000.0
    st["front"] = observer.front()
    return st


def page_eval(expr: str, page: str = "feedback.html"):
    return asyncio.run(observer.cdp_eval(expr, page))


def front_browser() -> None:
    """Drive mode acts on what the user is looking at: put the test browser in front (observer setup).
    Also closes Freefall's floating command box if a typed case left it open (it floats above every app)."""
    subprocess.run([AX, "closewin", APP, "Freefall command box"], capture_output=True)
    # `activate` is refused as focus stealing on macOS 26; System Events (Accessibility) may set it.
    subprocess.run(["osascript", "-e", 'tell application "System Events" to set frontmost of process "Google Chrome for Testing" to true'],
                   capture_output=True)
    time.sleep(0.4)


def reset_page(page: str = "feedback.html") -> None:
    front_browser()
    asyncio.run(observer.cdp_eval(observer.RESET_JS, page))


def watch_page(seconds: float, page: str = "feedback.html", interval: float = 0.1) -> list:
    async def go():
        out = []
        t_end = now() + seconds
        while now() < t_end:
            v = await observer.cdp_eval("[scrollY, document.getElementById('pane') ? document.getElementById('pane').scrollTop : null]", page)
            out.append([round(now(), 3), v[0], v[1]])
            await asyncio.sleep(interval)
        return out
    return asyncio.run(go())


def page_events_m(st: dict, key: str) -> list:
    """The page's own event log entries (performance.now ms) as monotonic seconds."""
    off = st["perf_to_m"]
    return [[round(off + e[0] / 1000.0, 4), *e[1:]] for e in (st.get("log") or {}).get(key, []) or []]


# ------------------------------------------------------------------- traces
def trace_window(t0: float, t1: float) -> list[dict]:
    rows = []
    files = sorted(BRAIN_TRACE.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)[-3:]
    for f in files:
        for line in f.read_text(errors="replace").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if t0 <= r.get("m", 0) <= t1:
                r["src"] = "brain"
                rows.append(r)
    if APP_TRACE.exists():
        for line in APP_TRACE.read_text(errors="replace").splitlines()[-3000:]:
            try:
                r = json.loads(line)
                m = float(r.get("m", "nan"))
            except (ValueError, TypeError):
                continue
            if t0 <= m <= t1:
                r["m"] = m
                r["stage"] = r.pop("event", None)
                r["src"] = "app"
                rows.append(r)
    return sorted(rows, key=lambda r: r["m"])


def stages(rows: list[dict], name: str) -> list[dict]:
    return [r for r in rows if r.get("stage") == name]


def first(rows: list[dict], name: str):
    s = stages(rows, name)
    return s[0] if s else None


# ------------------------------------------------------------------ results
def write_result(path: Path, rec: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
