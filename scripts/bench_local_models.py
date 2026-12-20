"""Measure local transcription and vision with committed audio and a generated image.

Run in a fresh process with the models already installed. JSON timings include
model loading on the first transcription. CPU time covers the benchmark process
and excludes the separate model server.
"""

import argparse
import asyncio
import ipaddress
import json
import re
import socket
import sys
import time
from io import BytesIO
from pathlib import Path

from PIL import Image

from freefall.audio.stt import make_stt
from freefall.bench_live import read_wav
from freefall.config import load_config
from freefall.providers import get_provider
from freefall.safety.egress import is_local, stt_is_local
from freefall.types import Frame, Message

ROOT = Path(__file__).resolve().parents[1]


def loopback_only(event, args):
    """Limit Python DNS and Internet socket operations for this measurement."""
    if event == "socket.connect":
        if args[0].family not in (socket.AF_INET, socket.AF_INET6):
            return
        host = args[1][0]
    elif event == "socket.getaddrinfo":
        host = args[0]
    else:
        return
    if host is None or host == "localhost":
        return
    try:
        if ipaddress.ip_address(host).is_loopback:
            return
    except ValueError:
        pass
    raise PermissionError("The local benchmark requires a loopback endpoint")


async def measure(config, repeats):
    if not is_local("provider", config.provider, config) or not stt_is_local(config.stt, config):
        raise ValueError("Select a local planner and a local speech recognizer")
    cpu_start = time.process_time()
    recognizer = make_stt(config.stt, config)
    trials = []
    for path, expected in [("voice-bench/scroll.wav", "scroll down"), ("voice/en_stop.wav", "stop")]:
        pcm, rate = read_wav(ROOT / "tests" / "fixtures" / path)
        for _ in range(repeats):
            start = time.perf_counter()
            text = await recognizer.transcribe(pcm, rate)
            trials.append(
                {
                    "phrase": expected,
                    "text": text,
                    "correct": " ".join(re.findall(r"\w+", text.casefold())) == expected,
                    "ms": round(1000 * (time.perf_counter() - start)),
                }
            )

    model = get_provider(config.provider, config)
    image = BytesIO()
    Image.new("RGB", (160, 120), "red").save(image, format="JPEG")
    frame = Frame(image.getvalue(), 160, 120, 0)
    start = time.perf_counter()
    first_ms = None
    reply = ""
    async for text in model.stream(
        [Message("user", "What color fills the image? Answer with one word.")], images=[frame], max_tokens=24
    ):
        if text.strip() and first_ms is None:
            first_ms = round(1000 * (time.perf_counter() - start))
        reply += text
    vision = {
        "text": reply.strip(),
        "correct": re.findall(r"\w+", reply.casefold()) == ["red"],
        "first_token_ms": first_ms,
        "total_ms": round(1000 * (time.perf_counter() - start)),
    }
    return {
        "provider": config.provider,
        "stt": config.stt,
        "speech": trials,
        "vision": vision,
        "process_cpu_seconds": round(time.process_time() - cpu_start, 2),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "docs/profiles/local-lmstudio.toml")
    parser.add_argument("--stt", help="override the profile's local speech model")
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    sys.addaudithook(loopback_only)
    config = load_config(args.config, {"stt": args.stt} if args.stt else {})
    result = asyncio.run(measure(config, args.repeats))
    print(json.dumps(result, indent=2))
    return 0 if result["vision"]["correct"] and all(row["correct"] for row in result["speech"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
