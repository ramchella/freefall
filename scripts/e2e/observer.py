"""Independent observer for Freefall end-to-end reliability runs.

It never acts for Freefall. It sets up a dedicated Chrome for Testing
instance (its own throwaway profile, separate from the user's Chrome), serves
the synthetic fixture pages on loopback, and reads state back through the
DevTools protocol: scroll offset, focused element, field values, and the
page's own event log (scroll, wheel, focus, input timestamps).

    python scripts/e2e/observer.py launch            # start server + browser
    python scripts/e2e/observer.py state             # JSON snapshot of the page
    python scripts/e2e/observer.py reset             # reload, scroll 0, clear fields
    python scripts/e2e/observer.py watch --seconds 5 # sample scrollY every 50 ms
    python scripts/e2e/observer.py front             # frontmost macOS app (lsappinfo)
    python scripts/e2e/observer.py quit

Everything binds to 127.0.0.1. Nothing leaves the machine.
"""

from __future__ import annotations

import argparse
import asyncio
import glob
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
STATE_DIR = Path(os.environ.get("FREEFALL_E2E_DIR", "/tmp/freefall-e2e"))
CDP_PORT = int(os.environ.get("FREEFALL_E2E_CDP", "9333"))
HTTP_PORT = int(os.environ.get("FREEFALL_E2E_HTTP", "8931"))
PAGE = os.environ.get("FREEFALL_E2E_PAGE", "feedback.html")


def chrome_binary() -> str:
    hits = sorted(
        glob.glob(
            os.path.expanduser(
                "~/Library/Caches/ms-playwright/chromium-*/chrome-mac*/Google Chrome for Testing.app"
                "/Contents/MacOS/Google Chrome for Testing"
            )
        )
    )
    if not hits:
        sys.exit("Chrome for Testing not found (npx playwright install chromium)")
    return hits[-1]


def launch(page: str) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    pids = {}
    http = subprocess.Popen(
        [sys.executable, "-m", "http.server", str(HTTP_PORT), "--bind", "127.0.0.1", "--directory", str(FIXTURES)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    pids["http"] = http.pid
    profile = STATE_DIR / "chrome-profile"
    chrome = subprocess.Popen(
        [
            chrome_binary(),
            f"--user-data-dir={profile}",
            f"--remote-debugging-port={CDP_PORT}",
            "--remote-allow-origins=http://127.0.0.1",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-features=Translate,AutofillServerCommunication",
            "--window-position=80,60",
            "--window-size=1100,860",
            "--force-renderer-accessibility",
            f"http://127.0.0.1:{HTTP_PORT}/{page}",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    pids["chrome"] = chrome.pid
    (STATE_DIR / "pids.json").write_text(json.dumps(pids))
    for _ in range(100):
        try:
            targets()
            break
        except Exception:
            time.sleep(0.1)
    print(json.dumps({"launched": pids, "url": f"http://127.0.0.1:{HTTP_PORT}/{page}"}))


def quit_all() -> None:
    p = STATE_DIR / "pids.json"
    if not p.exists():
        return
    for pid in json.loads(p.read_text()).values():
        try:
            os.killpg(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    p.unlink()


def targets() -> list[dict]:
    with urllib.request.urlopen(f"http://127.0.0.1:{CDP_PORT}/json/list", timeout=2) as r:
        return [t for t in json.load(r) if t.get("type") == "page"]


async def cdp_eval(expr: str, page_hint: str | None = None):
    import websockets

    pages = targets()
    page = next((t for t in pages if page_hint and page_hint in t.get("url", "")), pages[0])
    async with websockets.connect(page["webSocketDebuggerUrl"], max_size=2**24, open_timeout=3) as ws:
        await ws.send(
            json.dumps(
                {"id": 1, "method": "Runtime.evaluate", "params": {"expression": expr, "returnByValue": True}}
            )
        )
        while True:
            msg = json.loads(await asyncio.wait_for(ws.recv(), 5))
            if msg.get("id") == 1:
                res = msg.get("result", {}).get("result", {})
                return res.get("value")


STATE_JS = r"""
(() => {
  const ae = document.activeElement;
  const fields = {};
  for (const el of document.querySelectorAll('input[type=text], textarea')) fields[el.id] = el.value;
  return {
    url: location.href,
    scrollY: Math.round(scrollY * 10) / 10,
    scrollX: Math.round(scrollX * 10) / 10,
    paneY: document.getElementById('pane') ? document.getElementById('pane').scrollTop : null,
    maxScrollY: document.documentElement.scrollHeight - innerHeight,
    active: ae ? (ae.id || ae.tagName) : null,
    hasFocus: document.hasFocus(),
    visibility: document.visibilityState,
    fields,
    log: window.__ff || null,
    perfNow: performance.now(),
    devicePixelRatio: devicePixelRatio,
    inner: [innerWidth, innerHeight],
    screenXY: [screenX, screenY],
  };
})()
"""

RESET_JS = r"""
(() => {
  for (const el of document.querySelectorAll('input[type=text], textarea')) el.value = '';
  document.activeElement && document.activeElement.blur && document.activeElement.blur();
  scrollTo(0, 0);
  const pane = document.getElementById('pane'); if (pane) pane.scrollTop = 0;
  if (window.mail && window.mail.reset) window.mail.reset();
  window.__ff = { scrolls: [], focus: [], inputs: [], keys: 0 };
  return true;
})()
"""


def front() -> dict:
    asn = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True).stdout.strip()
    info = subprocess.run(["lsappinfo", "info", "-only", "name", asn], capture_output=True, text=True).stdout.strip()
    bid = subprocess.run(["lsappinfo", "info", "-only", "bundleid", asn], capture_output=True, text=True).stdout.strip()
    return {"asn": asn, "name": info, "bundle": bid}


async def watch(seconds: float, interval: float = 0.05) -> list:
    samples = []
    t0 = time.monotonic()
    while time.monotonic() - t0 < seconds:
        y = await cdp_eval("scrollY")
        samples.append([round(time.monotonic() - t0, 3), y])
        await asyncio.sleep(interval)
    return samples


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["launch", "state", "reset", "watch", "front", "quit", "eval"])
    ap.add_argument("--page", default=PAGE)
    ap.add_argument("--seconds", type=float, default=5)
    ap.add_argument("--expr", default="")
    a = ap.parse_args()
    if a.cmd == "launch":
        launch(a.page)
    elif a.cmd == "quit":
        quit_all()
    elif a.cmd == "front":
        print(json.dumps(front()))
    elif a.cmd == "state":
        st = asyncio.run(cdp_eval(STATE_JS, a.page))
        st["observed_at_monotonic"] = time.monotonic()
        st["front"] = front()
        print(json.dumps(st))
    elif a.cmd == "reset":
        print(json.dumps(asyncio.run(cdp_eval(RESET_JS, a.page))))
    elif a.cmd == "watch":
        print(json.dumps(asyncio.run(watch(a.seconds))))
    elif a.cmd == "eval":
        print(json.dumps(asyncio.run(cdp_eval(a.expr, a.page))))


if __name__ == "__main__":
    main()
