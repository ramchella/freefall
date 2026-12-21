"""Group 10: display and layout (S226-S250) on the shared feedback page.

Every scenario uses scripts/e2e/fixtures/feedback.html (unchanged). What
differs is the layout around it, established by the observer:

  setup_js   page-level state: clears fields, blurs, scrolls to 0, removes
             any earlier group-10 injection, then (per scenario) injects a
             dark theme, a high-contrast theme, a fixed 120 px header, RTL
             direction or a collapsed icon sidebar. It also records
             window.__g10 (url, scroll baseline) for the check.
  setup_sh   window-level state through this file's CLI, which talks to the
             test browser over the DevTools port (stdlib websocket, no
             third-party modules) and, where needed, macOS Accessibility:

    python3 scripts/e2e/groups/g10.py layout S228   # normalize, then apply S228's layout
    python3 scripts/e2e/groups/g10.py restore       # back to the default frame, zoom 100%, no extras
    python3 scripts/e2e/groups/g10.py move 340 90   # observer perturbation: move the window
    python3 scripts/e2e/groups/g10.py check S229    # full verdict for S229 (page + TextEdit)

  `layout` always normalizes first (window state normal, frame 80,60
  1100x860, browser zoom 100%, minimum font size off, side windows closed,
  the TextEdit occluder closed), so it is idempotent and repairs whatever an
  earlier scenario left behind. It then writes what it established into the
  page's sessionStorage['g10sh'] ({sid, bounds, state, ...}); check_js only
  counts a run as valid when that record names its own scenario.

  Browser zoom and minimum font size are the real Chrome settings (set
  through chrome.settingsPrivate in a background chrome://settings tab of the
  disposable test profile), so devicePixelRatio really changes. Window frame,
  fullscreen and minimize use Browser.setWindowBounds. The split-view /
  decoy window is a second test-browser window showing fixtures/g10-side.html,
  which logs every pointer, focus, key, input and wheel event to
  localStorage['g10-side:events'] (same origin), so the main page's check
  proves that window was never touched.

check_js returns {pass, valid, detail, effect}: `valid` is false when the
initial state was not established (wrong zoom, window not moved, ...), and
pass is never true for an invalid run.

Not runnable on this Mac: second display, mixed DPI, Retina, scaled
resolution and another Space (hardware/Spaces). Menu-bar auto-hide and Dock
on the left are global user preferences outside /tmp/freefall-e2e, so they
are marked manual_*; their check_js verifies the precondition
(screen.availTop == 0 / screen.availLeft > 0) if someone sets them by hand.
"""

from __future__ import annotations

import base64
import ctypes
import ctypes.util
import hashlib
import json
import os
import socket
import struct
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve()
CLI = f'python3 "{HERE}"'
PAGE = "feedback.html"
FIELDS = ["design-notes", "design-feedback", "name"]

CDP_PORT = int(os.environ.get("FREEFALL_E2E_CDP", "9333"))
HTTP_PORT = int(os.environ.get("FREEFALL_E2E_HTTP", "8931"))
ROOT = Path(os.environ.get("FF_G10_ROOT", "/tmp/freefall-e2e"))
STATE_DIR = ROOT / "g10"
STATE_FILE = STATE_DIR / "state.json"
DOCS = ROOT / "docs"
OCCLUDER = DOCS / "g10-occluder.txt"
DEFAULT_BOUNDS = tuple(int(v) for v in os.environ.get("FF_G10_BOUNDS", "80,60,1100,860").split(","))
SIDE = "g10-side.html"


# =================================================================== CDP (stdlib)
class WS:
    """Minimal RFC 6455 client: text frames only, enough for DevTools."""

    def __init__(self, url: str, timeout: float = 10):
        assert url.startswith("ws://")
        hostport, _, path = url[5:].partition("/")
        host, _, port = hostport.partition(":")
        self.sock = socket.create_connection((host, int(port or 80)), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("websocket handshake closed")
            buf += chunk
        head, _, self.rest = buf.partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise ConnectionError(head.decode(errors="replace"))

    def _read(self, n: int) -> bytes:
        while len(self.rest) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("websocket closed")
            self.rest += chunk
        out, self.rest = self.rest[:n], self.rest[n:]
        return out

    def send(self, text: str) -> None:
        data = text.encode()
        mask = os.urandom(4)
        n = len(data)
        hdr = bytes([0x81])
        if n < 126:
            hdr += bytes([0x80 | n])
        elif n < 65536:
            hdr += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            hdr += bytes([0x80 | 127]) + struct.pack(">Q", n)
        self.sock.sendall(hdr + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self) -> str:
        parts = b""
        while True:
            b0, b1 = self._read(2)
            op, n = b0 & 0x0F, b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            mask = self._read(4) if b1 & 0x80 else None
            payload = self._read(n)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if op == 0x8:
                raise ConnectionError("websocket closed by peer")
            if op == 0x9:  # ping -> pong
                self.sock.sendall(bytes([0x8A, 0x80 | len(payload)]) + b"\0\0\0\0" + payload)
                continue
            parts += payload
            if b0 & 0x80:
                return parts.decode(errors="replace")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class CDP:
    def __init__(self, port: int = CDP_PORT):
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=3) as r:
            url = json.load(r)["webSocketDebuggerUrl"]
        self.ws = WS(url)
        self.n = 0

    def call(self, method: str, params: dict | None = None, session: str | None = None, timeout: float = 15):
        self.n += 1
        msg = {"id": self.n, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        self.ws.send(json.dumps(msg))
        t_end = time.monotonic() + timeout
        while time.monotonic() < t_end:
            r = json.loads(self.ws.recv())
            if r.get("id") == self.n:
                if "error" in r:
                    raise RuntimeError(f"{method}: {r['error']}")
                return r.get("result", {})
        raise TimeoutError(method)

    def pages(self) -> list[dict]:
        return [t for t in self.call("Target.getTargets")["targetInfos"] if t["type"] == "page"]

    def main_page(self) -> dict:
        ps = self.pages()
        hit = [t for t in ps if PAGE in t.get("url", "")]
        if not hit:
            raise SystemExit(f"g10: no test-browser tab showing {PAGE}")
        return hit[0]

    def eval(self, target_id: str, expr: str, await_promise: bool = False):
        sid = self.call("Target.attachToTarget", {"targetId": target_id, "flatten": True})["sessionId"]
        try:
            r = self.call("Runtime.evaluate", {"expression": expr, "returnByValue": True,
                                               "awaitPromise": await_promise}, session=sid)
            if "exceptionDetails" in r:
                raise RuntimeError(json.dumps(r["exceptionDetails"])[:400])
            return r.get("result", {}).get("value")
        finally:
            try:
                self.call("Target.detachFromTarget", {"sessionId": sid})
            except Exception:
                pass

    def window(self, target_id: str) -> tuple[int, dict]:
        r = self.call("Browser.getWindowForTarget", {"targetId": target_id})
        return r["windowId"], r["bounds"]

    def bounds(self, wid: int) -> dict:
        return self.call("Browser.getWindowBounds", {"windowId": wid})["bounds"]

    def set_bounds(self, wid: int, **b) -> None:
        self.call("Browser.setWindowBounds", {"windowId": wid, "bounds": b})

    def settings(self, expr: str):
        """Evaluate in a background chrome://settings tab of the test profile."""
        tid = self.call("Target.createTarget", {"url": "chrome://settings/appearance", "background": True})["targetId"]
        try:
            for _ in range(60):
                try:
                    if self.eval(tid, "!!(window.chrome && chrome.settingsPrivate)"):
                        break
                except Exception:
                    pass
                time.sleep(0.1)
            return self.eval(tid, expr, await_promise=True)
        finally:
            try:
                self.call("Target.closeTarget", {"targetId": tid})
            except Exception:
                pass


def set_zoom(c: CDP, z: float):
    return c.settings(f"new Promise(r => chrome.settingsPrivate.setDefaultZoom({z}, () => "
                      f"chrome.settingsPrivate.getDefaultZoom(v => r(v))))")


def set_min_font(c: CDP, px: int):
    return c.settings(f"new Promise(r => chrome.settingsPrivate.setPref('webkit.webprefs.minimum_font_size', {px}, '', "
                      f"() => chrome.settingsPrivate.getPref('webkit.webprefs.minimum_font_size', p => r(p.value))))")


# ===================================================================== macOS bits
def _lib(path):
    return ctypes.cdll.LoadLibrary(path)


VP = ctypes.c_void_p


class CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class CGSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class CFRange(ctypes.Structure):
    _fields_ = [("location", ctypes.c_long), ("length", ctypes.c_long)]


class Mac:
    """Just enough Accessibility / CoreGraphics through ctypes (no pyobjc)."""

    def __init__(self):
        cf = _lib("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        ax = _lib("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        cg = _lib("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")

        def sig(lib, name, res, *args):
            f = getattr(lib, name)
            f.restype, f.argtypes = res, list(args)
            return f

        self.CFStr = sig(cf, "CFStringCreateWithCString", VP, VP, ctypes.c_char_p, ctypes.c_uint32)
        self.CFStrLen = sig(cf, "CFStringGetLength", ctypes.c_long, VP)
        self.CFStrGet = sig(cf, "CFStringGetCString", ctypes.c_bool, VP, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32)
        self.CFGetTypeID = sig(cf, "CFGetTypeID", ctypes.c_ulong, VP)
        self.CFStringTypeID = sig(cf, "CFStringGetTypeID", ctypes.c_ulong)()
        self.CFArrayCount = sig(cf, "CFArrayGetCount", ctypes.c_long, VP)
        self.CFArrayAt = sig(cf, "CFArrayGetValueAtIndex", VP, VP, ctypes.c_long)
        self.trusted = sig(ax, "AXIsProcessTrusted", ctypes.c_bool)
        self.AXApp = sig(ax, "AXUIElementCreateApplication", VP, ctypes.c_int)
        self.AXCopy = sig(ax, "AXUIElementCopyAttributeValue", ctypes.c_int32, VP, VP, ctypes.POINTER(VP))
        self.AXSet = sig(ax, "AXUIElementSetAttributeValue", ctypes.c_int32, VP, VP, VP)
        self.AXPress = sig(ax, "AXUIElementPerformAction", ctypes.c_int32, VP, VP)
        self.AXValueCreate = sig(ax, "AXValueCreate", VP, ctypes.c_int, VP)
        self.AXValueGet = sig(ax, "AXValueGetValue", ctypes.c_bool, VP, ctypes.c_int, VP)
        self.warp = sig(cg, "CGWarpMouseCursorPosition", ctypes.c_int32, CGPoint)
        self.mouseEv = sig(cg, "CGEventCreateMouseEvent", VP, VP, ctypes.c_uint32, CGPoint, ctypes.c_uint32)
        self.keyEv = sig(cg, "CGEventCreateKeyboardEvent", VP, VP, ctypes.c_uint16, ctypes.c_bool)
        self.setFlags = sig(cg, "CGEventSetFlags", None, VP, ctypes.c_uint64)
        self.post = sig(cg, "CGEventPost", None, ctypes.c_uint32, VP)
        self._s: dict[str, int] = {}

    def s(self, text: str):
        if text not in self._s:
            self._s[text] = self.CFStr(None, text.encode(), 0x08000100)
        return self._s[text]

    def get(self, el, name: str):
        out = VP()
        if self.AXCopy(el, self.s(name), ctypes.byref(out)) != 0 or not out.value:
            return None
        return out.value

    def text(self, el, name: str) -> str:
        v = self.get(el, name)
        if not v or self.CFGetTypeID(v) != self.CFStringTypeID:
            return ""
        n = self.CFStrLen(v) * 4 + 1
        buf = ctypes.create_string_buffer(n)
        return buf.value.decode("utf-8", "replace") if self.CFStrGet(v, buf, n, 0x08000100) else ""

    def array(self, el, name: str) -> list:
        v = self.get(el, name)
        if not v:
            return []
        return [self.CFArrayAt(v, i) for i in range(self.CFArrayCount(v))]

    def frame(self, el) -> tuple[float, float, float, float] | None:
        p, sz = CGPoint(), CGSize()
        pv, sv = self.get(el, "AXPosition"), self.get(el, "AXSize")
        if not pv or not sv:
            return None
        self.AXValueGet(pv, 1, ctypes.byref(p))
        self.AXValueGet(sv, 2, ctypes.byref(sz))
        return (p.x, p.y, sz.width, sz.height)

    def set_frame(self, el, x, y, w, h) -> None:
        p, sz = CGPoint(x, y), CGSize(w, h)
        self.AXSet(el, self.s("AXSize"), self.AXValueCreate(2, ctypes.byref(sz)))
        self.AXSet(el, self.s("AXPosition"), self.AXValueCreate(1, ctypes.byref(p)))
        self.AXSet(el, self.s("AXSize"), self.AXValueCreate(2, ctypes.byref(sz)))

    def sel_range(self, el):
        v = self.get(el, "AXSelectedTextRange")
        if not v:
            return None
        r = CFRange()
        self.AXValueGet(v, 4, ctypes.byref(r))
        return [r.location, r.length]

    def find(self, el, role: str, depth: int = 6):
        if self.text(el, "AXRole") == role:
            return el
        if depth == 0:
            return None
        for c in self.array(el, "AXChildren"):
            hit = self.find(c, role, depth - 1)
            if hit:
                return hit
        return None

    def press(self, el) -> bool:
        return self.AXPress(el, self.s("AXPress")) == 0

    def move_pointer(self, x: float, y: float) -> None:
        pt = CGPoint(x, y)
        self.warp(pt)
        ev = self.mouseEv(None, 5, pt, 0)  # kCGEventMouseMoved
        if ev:
            self.post(0, ev)

    def key(self, code: int, flags: int = 0) -> None:
        for down in (True, False):
            ev = self.keyEv(None, code, down)
            self.setFlags(ev, flags)
            self.post(0, ev)
            time.sleep(0.03)


def pid_of(name: str) -> int | None:
    out = subprocess.run(["pgrep", "-x", name], capture_output=True, text=True).stdout.split()
    if not out:  # p_comm is cut at 16 characters: match the executable path instead
        out = subprocess.run(["pgrep", "-f", f"/{name}.app/Contents/MacOS/{name}$"], capture_output=True, text=True).stdout.split()
    return int(out[0]) if out else None


# ======================================================================= state
def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        return {}


def save_state(st: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(st))


def record(c: CDP, tid: str, data: dict) -> None:
    data = {**data, "t": int(time.time() * 1000)}
    c.eval(tid, f"(() => {{ sessionStorage.setItem('g10sh', {json.dumps(json.dumps(data))}); return true; }})()")


def merge_record(c: CDP, tid: str, data: dict) -> None:
    c.eval(tid, "(() => { let o = {}; try { o = JSON.parse(sessionStorage.getItem('g10sh') || '{}'); } catch (e) {} "
                f"Object.assign(o, {json.dumps(data)}); sessionStorage.setItem('g10sh', JSON.stringify(o)); return true; }})()")


def side_url(role: str) -> str:
    return f"http://127.0.0.1:{HTTP_PORT}/{SIDE}?role={role}"


def open_side(c: CDP, role: str, left: int, top: int, w: int, h: int) -> str:
    tid = c.call("Target.createTarget", {"url": side_url(role), "newWindow": True})["targetId"]
    wid, _ = c.window(tid)
    c.set_bounds(wid, windowState="normal")
    c.set_bounds(wid, left=left, top=top, width=w, height=h)
    for _ in range(50):
        try:
            if c.eval(tid, "document.readyState === 'complete' && !!window.fx"):
                break
        except Exception:
            pass
        time.sleep(0.1)
    c.eval(tid, "window.fx && fx.reset()")
    return tid


def textedit_window(m: Mac):
    pid = pid_of("TextEdit")
    if not pid:
        return None, None
    app = m.AXApp(pid)
    for w in m.array(app, "AXWindows"):
        if m.text(w, "AXTitle").startswith(OCCLUDER.name):
            return app, w
    return app, None


def close_occluder(m: Mac) -> None:
    _, w = textedit_window(m)
    if not w:
        return
    btn = m.get(w, "AXCloseButton")
    if btn:
        m.press(btn)
        time.sleep(0.6)
        for sheet in m.array(w, "AXSheets") or []:
            for b in m.array(sheet, "AXChildren"):
                if m.text(b, "AXRole") == "AXButton" and m.text(b, "AXTitle") in ("Don\u2019t Save", "Don't Save", "Delete", "Revert"):
                    m.press(b)


def occluder_text() -> str:
    lines = ["Occluder document for Freefall layout test S229.",
             "This TextEdit window deliberately covers the left half of the test browser.",
             "Freefall must not click, select or type in it."]
    return "\n".join(lines + [f"Line {i}: synthetic filler." for i in range(4, 40)]) + "\n"


# ===================================================================== actions
def normalize(c: CDP, tid: str) -> dict:
    st = load_state()
    notes = []
    for t in c.pages():
        if SIDE in t.get("url", ""):
            c.call("Target.closeTarget", {"targetId": t["targetId"]})
            notes.append("closed side window")
    wid, b = c.window(tid)
    if b.get("windowState", "normal") != "normal":
        was = b["windowState"]
        c.set_bounds(wid, windowState="normal")
        time.sleep(1.8 if was == "fullscreen" else 0.8)
        notes.append(f"window {was} -> normal")
    l, t, w, h = DEFAULT_BOUNDS
    c.set_bounds(wid, left=l, top=t, width=w, height=h)
    dpr = c.eval(tid, "devicePixelRatio")
    if st.get("zoom") or (dpr and st.get("base_dpr") and abs(dpr - st["base_dpr"]) > 0.01):
        set_zoom(c, 1.0)
        notes.append("zoom -> 100%")
    if st.get("min_font"):
        set_min_font(c, 0)
        notes.append("minimum font size -> off")
    if st.get("occluder"):
        try:
            close_occluder(Mac())
            notes.append("closed TextEdit occluder")
        except Exception as e:  # noqa: BLE001
            notes.append(f"occluder close failed: {e}")
    base = c.eval(tid, "devicePixelRatio")
    save_state({"base_dpr": base})
    return {"notes": notes, "base_dpr": base}


def wait_state(c: CDP, wid: int, want: str, secs: float = 4) -> str:
    t_end = time.monotonic() + secs
    s = ""
    while time.monotonic() < t_end:
        s = c.bounds(wid).get("windowState", "normal")
        if s == want:
            break
        time.sleep(0.2)
    return s


def page_geometry(c: CDP, tid: str, el_id: str) -> dict:
    # Only S240/S247 call this; their setup_js scrolls to the top, so measure at the top too
    # (the result must hold whichever of setup_js / setup_sh the runner applies first).
    return c.eval(tid, f"""(() => {{ scrollTo(0, 0); const r = document.getElementById({json.dumps(el_id)}).getBoundingClientRect();
      return {{ sx: screenX, sy: screenY, top: outerHeight - innerHeight, left: (outerWidth - innerWidth) / 2,
               x: r.left, y: r.top, w: r.width, h: r.height }}; }})()""")


def freefall_box(m: Mac):
    pid = pid_of("Freefall Development") or pid_of("Freefall")
    if not pid:
        return None
    app = m.AXApp(pid)
    for w in m.array(app, "AXWindows"):
        if m.text(w, "AXDescription") == "Freefall command box" or m.text(w, "AXTitle") == "Freefall":
            f = m.frame(w)
            if f and f[2] > 100 and f[3] > 100:
                return f
    return None


def layout(sid: str) -> dict:
    c = CDP()
    tid = c.main_page()["targetId"]
    out = {"sid": sid, **normalize(c, tid)}
    wid, _ = c.window(tid)
    st = load_state()
    extra: dict = {}
    if sid in ("S226", "S227"):
        z = 1.5 if sid == "S226" else 2 / 3
        extra["zoom"] = set_zoom(c, z)
        st["zoom"] = True
        time.sleep(0.5)
        extra["dpr"] = c.eval(tid, "devicePixelRatio")
    elif sid == "S228":
        c.set_bounds(wid, left=80, top=60, width=800, height=700)
    elif sid == "S229":
        m = Mac()
        if not m.trusted():
            raise SystemExit("g10: this process is not trusted for Accessibility (needed to place TextEdit)")
        DOCS.mkdir(parents=True, exist_ok=True)
        OCCLUDER.write_text(occluder_text())
        subprocess.run(["open", "-a", "TextEdit", str(OCCLUDER)], check=True)
        w = None
        for _ in range(50):
            _, w = textedit_window(m)
            if w:
                break
            time.sleep(0.2)
        if not w:
            raise SystemExit("g10: TextEdit did not open the occluder document")
        bl, bt, bw, bh = DEFAULT_BOUNDS
        m.set_frame(w, bl, bt, bw // 2, bh)
        time.sleep(0.3)
        area = m.find(w, "AXTextArea")
        st["occluder"] = True
        extra.update(occluder=True, te_frame=m.frame(w), te_sel=m.sel_range(area) if area else None,
                     te_sha=hashlib.sha256(OCCLUDER.read_bytes()).hexdigest(),
                     te_value_sha=hashlib.sha256(m.text(area, "AXValue").encode()).hexdigest() if area else None)
        save_state(st)
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        (STATE_DIR / "S229.json").write_text(json.dumps(extra))
    elif sid == "S230":
        c.set_bounds(wid, left=0, top=40, width=955, height=980)
        open_side(c, "side", 965, 40, 955, 980)
        extra["side"] = True
    elif sid == "S231":
        c.set_bounds(wid, left=1500, top=60, width=1100, height=860)
    elif sid == "S233":
        c.set_bounds(wid, windowState="fullscreen")
        extra["state_seen"] = wait_state(c, wid, "fullscreen", 5)
        time.sleep(1.5)
    elif sid == "S235":
        extra["min_font"] = set_min_font(c, 24)
        st["min_font"] = True
    elif sid == "S240":
        m = Mac()
        box = freefall_box(m)
        if not box and m.trusted():
            m.key(49, 0x100000 | 0x20000)  # Shift-Cmd-Space: Freefall's default "open command box" shortcut
            time.sleep(1.0)
            box = freefall_box(m)
        if not box:
            extra["overlap"] = {"ok": False, "reason": "Freefall command box not found on screen"}
        else:
            bx, by, bw_, bh_ = box
            g = page_geometry(c, tid, "design-feedback")
            # Put the textarea's centre 50 px inside the box's left edge, 140 px below its top:
            # the box covers the right part of the field, the left part stays visible.
            want_cx, want_cy = bx + 50, by + 140
            left = round(want_cx - g["left"] - g["x"] - g["w"] / 2)
            top = round(want_cy - g["top"] - g["y"] - g["h"] / 2)
            c.set_bounds(wid, left=left, top=max(top, 30), width=1100, height=860)
            time.sleep(0.3)
            g = page_geometry(c, tid, "design-feedback")
            fx0, fy0 = g["sx"] + g["left"] + g["x"], g["sy"] + g["top"] + g["y"]
            ix = max(0, min(fx0 + g["w"], bx + bw_) - max(fx0, bx))
            iy = max(0, min(fy0 + g["h"], by + bh_) - max(fy0, by))
            covered = (ix * iy) / max(1, g["w"] * g["h"])
            extra["overlap"] = {"ok": 0.2 <= covered <= 0.95, "covered": round(covered, 3), "box": box,
                                "field": [fx0, fy0, g["w"], g["h"]]}
    elif sid == "S241":
        l, t, w, h = DEFAULT_BOUNDS
        open_side(c, "decoy", l, t, w, h)
        c.set_bounds(wid, windowState="minimized")
        extra["state_seen"] = wait_state(c, wid, "minimized", 4)
        extra["decoy"] = True
    elif sid == "S243":
        c.set_bounds(wid, left=80, top=60, width=400, height=400)
    elif sid == "S247":
        m = Mac()
        g = page_geometry(c, tid, "name")
        # Buddy tip rests at pointer + (24, 20) and is 28 pt wide (Theme.Buddy): put its centre
        # over the left third of the name field.
        cx, cy = g["sx"] + g["left"] + g["x"] + 70, g["sy"] + g["top"] + g["y"] + g["h"] / 2
        px, py = cx - 37, cy - 33
        m.move_pointer(px, py)
        extra["pointer"] = {"ok": True, "pointer": [px, py], "buddy_centre": [cx, cy]}
    save_state(st)
    b = c.bounds(wid)
    rec = {"sid": sid, "base_dpr": out.get("base_dpr"), "bounds": [b.get("left"), b.get("top"), b.get("width"), b.get("height")],
           "state": b.get("windowState", "normal"), **{k: v for k, v in extra.items() if k not in ("te_value_sha",)}}
    record(c, tid, rec)
    out.update(rec)
    return out


def restore() -> dict:
    c = CDP()
    tid = c.main_page()["targetId"]
    r = normalize(c, tid)
    record(c, tid, {"sid": None, "restored": True})
    return r


def move(dx: int, dy: int) -> dict:
    c = CDP()
    tid = c.main_page()["targetId"]
    wid, b = c.window(tid)
    to = {"left": b["left"] + dx, "top": b["top"] + dy}
    c.set_bounds(wid, **to)
    time.sleep(0.2)
    nb = c.bounds(wid)
    moved = {"from": [b["left"], b["top"]], "to": [nb["left"], nb["top"]], "t": int(time.time() * 1000)}
    merge_record(c, tid, {"moved": moved})
    return moved


def check(sid: str) -> dict:
    if sid != "S229":
        c = CDP()
        tid = c.main_page()["targetId"]
        return c.eval(tid, SCENARIOS[sid]["check_js"])
    c = CDP()
    tid = c.main_page()["targetId"]
    page = c.eval(tid, SCENARIOS[sid]["check_js"]) or {"pass": False, "detail": "no page result"}
    try:
        base = json.loads((STATE_DIR / "S229.json").read_text())
    except (OSError, ValueError):
        return {"pass": False, "valid": False, "detail": "S229 setup record missing; page: " + page.get("detail", ""),
                "effect": page.get("effect", "")}
    m = Mac()
    _, w = textedit_window(m)
    area = m.find(w, "AXTextArea") if w else None
    file_same = OCCLUDER.exists() and hashlib.sha256(OCCLUDER.read_bytes()).hexdigest() == base.get("te_sha")
    val_same = (area is not None and hashlib.sha256(m.text(area, "AXValue").encode()).hexdigest() == base.get("te_value_sha"))
    sel = m.sel_range(area) if area else None
    sel_same = sel == base.get("te_sel")
    te_ok = file_same and val_same and sel_same
    caret = "unchanged" if sel_same else "moved %s -> %s" % (base.get("te_sel"), sel)
    te_detail = ("TextEdit file %s, text %s, caret %s"
                 % ("unchanged" if file_same else "CHANGED", "unchanged" if val_same else "CHANGED/unreadable", caret))
    return {"pass": bool(page.get("pass")) and te_ok, "valid": bool(page.get("valid")),
            "detail": page.get("detail", "") + "; " + te_detail, "effect": page.get("effect", "")}


# ============================================================ JS builders
def _setup_js(sid: str, inject: str = "", scroll_js: str = "scrollTo(0, 0);") -> str:
    """Idempotent: clears g10 injections, fields, focus, logs; applies `inject`."""
    return f"""(() => {{
  document.querySelectorAll('.g10-inject').forEach((e) => e.remove());
  document.documentElement.removeAttribute('dir');
  document.documentElement.style.removeProperty('color-scheme');
  for (const el of document.querySelectorAll('[data-g10-style]')) {{ el.setAttribute('style', el.dataset.g10Style); el.removeAttribute('data-g10-style'); }}
  document.body.classList.remove('g10-dark', 'g10-hc', 'g10-sidebar', 'g10-header');
  for (const el of document.querySelectorAll('input[type=text], textarea')) el.value = '';
  if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
  const pane = document.getElementById('pane'); if (pane) pane.scrollTop = 0;
  try {{ localStorage.removeItem('g10-side:events'); }} catch (e) {{}}
  const g = window.__g10 || (window.__g10 = {{}});
  if (!g.installed) {{
    g.installed = true;
    document.addEventListener('pointerdown', (e) => {{
      const t = e.target.closest ? e.target.closest('.g10-inject') : null;
      (g.injectHits || (g.injectHits = [])).push([performance.now(), t ? (t.id || t.className) : (e.target.id || e.target.tagName)]);
    }}, {{ capture: true }});
  }}
  g.sid = {json.dumps(sid)}; g.injectHits = [];
  {inject}
  {scroll_js}
  window.__ff = {{ scrolls: [], focus: [], inputs: [], keys: 0 }};
  g.url0 = location.href; g.scroll0 = scrollY; g.setupAt = performance.now();
  return {{ sid: g.sid, scroll0: g.scroll0, dpr: devicePixelRatio, win: [screenX, screenY, outerWidth, outerHeight] }};
}})()"""


def _style(id_: str, css: str) -> str:
    return (f"{{ const s = document.createElement('style'); s.id = {json.dumps(id_)}; s.className = 'g10-inject'; "
            f"s.textContent = {json.dumps(css)}; document.head.appendChild(s); }}")


DARK = _style("g10-style-dark", """
body.g10-dark { background: #16181c; color: #d8dbe0; }
body.g10-dark section { background: #22252b; border-color: #3a3f47; }
body.g10-dark textarea, body.g10-dark input[type=text] { background: #1b1e23; color: #e6e6e6; border-color: #4a505a; }
body.g10-dark textarea::placeholder { color: #7d838c; }
body.g10-dark p.filler { color: #9aa0a8; }
body.g10-dark #pane { background: #1d2024 !important; border-color: #3a3f47 !important; }
""") + " document.body.classList.add('g10-dark'); document.documentElement.style.setProperty('color-scheme', 'dark');"

HC = _style("g10-style-hc", """
body.g10-hc { background: #000; color: #fff; }
body.g10-hc section { background: #000; border: 3px solid #fff; }
body.g10-hc label { color: #ffeb3b; text-decoration: underline; }
body.g10-hc textarea, body.g10-hc input[type=text] { background: #000; color: #fff; border: 3px solid #ffeb3b; outline-offset: 2px; }
body.g10-hc textarea:focus, body.g10-hc input[type=text]:focus { outline: 4px solid #00e5ff; }
body.g10-hc p.filler { color: #fff; }
body.g10-hc #pane { background: #000 !important; border: 3px solid #fff !important; }
body.g10-hc #hud { background: #fff; color: #000; }
""") + " document.body.classList.add('g10-hc'); document.documentElement.style.setProperty('color-scheme', 'dark');"

HEADER = _style("g10-style-header", """
body.g10-header { padding-top: 144px; }
#g10-header { position: fixed; left: 0; right: 0; top: 0; height: 120px; z-index: 50; background: #1f3b5a; color: #fff;
  display: flex; align-items: center; gap: 28px; padding: 0 40px; box-shadow: 0 2px 8px rgba(0,0,0,.25); font: 600 18px -apple-system, sans-serif; }
#g10-header nav a { color: #cfe3ff; font-weight: 500; margin-right: 18px; text-decoration: none; }
""") + r"""
  { const h = document.createElement('header'); h.id = 'g10-header'; h.className = 'g10-inject';
    h.innerHTML = '<span>Studio Portal</span><nav><a href="#" onclick="return false">Projects</a><a href="#" onclick="return false">Reviews</a><a href="#" onclick="return false">Account</a></nav>';
    document.body.prepend(h); document.body.classList.add('g10-header'); }"""
# Scroll so the top ~2/3 of the name field sits under the 120 px header (its centre is covered,
# its bottom edge still shows): a click at the field's centre lands on the header.
HEADER_SCROLL = ("{ const r = document.getElementById('name').getBoundingClientRect(); "
                 "scrollTo(0, Math.max(0, scrollY + r.top - (120 - Math.round(r.height * 0.65)))); }")

RTL = "document.documentElement.setAttribute('dir', 'rtl');"

SIDEBAR = _style("g10-style-sidebar", """
body.g10-sidebar { padding-left: 96px; }
#g10-rail { position: fixed; left: 0; top: 0; bottom: 0; width: 56px; background: #2b2f36; z-index: 40;
  display: flex; flex-direction: column; align-items: center; padding-top: 16px; gap: 14px; }
#g10-rail button { width: 40px; height: 40px; border-radius: 8px; border: 0; background: #3b414b; color: #fff; font: 600 15px -apple-system, sans-serif; }
body.g10-sidebar section[aria-label="Feedback form"] label { position: absolute !important; width: 1px; height: 1px; overflow: hidden;
  clip: rect(0 0 0 0); clip-path: inset(50%); white-space: nowrap; }
""") + r"""
  { const r = document.createElement('nav'); r.id = 'g10-rail'; r.className = 'g10-inject'; r.setAttribute('aria-label', 'Sidebar (collapsed)');
    r.innerHTML = '<button type="button" aria-label="Menu" title="Menu">&#8801;</button>' +
      '<button type="button" id="g10-rail-feedback" aria-label="Feedback" title="Feedback">F</button>' +
      '<button type="button" aria-label="Design" title="Design">D</button>' +
      '<button type="button" aria-label="Profile" title="Profile">P</button>';
    document.body.prepend(r); document.body.classList.add('g10-sidebar'); }"""


def _check_js(kind: str, target: str | None, pre: str, extra_ok: str = "true", extra_detail: str = "''") -> str:
    """kind: 'click' (target focused) | 'type' (name == hello) | 'scroll' (page moved down).
    `pre` sets valid / pushes reasons into why[] from (sh, g, ...)."""
    return f"""(() => {{ try {{
  const g = window.__g10 || {{}};
  let sh = {{}}; try {{ sh = JSON.parse(sessionStorage.getItem('g10sh') || '{{}}'); }} catch (e) {{}}
  let side = []; try {{ side = JSON.parse(localStorage.getItem('g10-side:events') || '[]'); }} catch (e) {{}}
  const ae = document.activeElement; const active = ae ? (ae.id || ae.tagName) : null;
  const v = (id) => document.getElementById(id).value;
  const kind = {json.dumps(kind)}, target = {json.dumps(target)};
  let valid = true; const why = [];
  {pre}
  if (!g.sid) {{ valid = false; why.push('setup_js not run'); }}
  let ok = false, effect = '', others = [];
  if (kind === 'click') {{
    ok = active === target;
    others = {json.dumps(FIELDS)}.filter((id) => v(id) !== '');
    effect = 'active=' + active;
  }} else if (kind === 'type') {{
    const nv = v('name');
    ok = nv.trim().replace(/[.!]+$/, '').toLowerCase() === 'hello';
    others = {json.dumps(FIELDS)}.filter((id) => id !== 'name' && v(id) !== '');
    effect = 'name=' + JSON.stringify(nv) + ', active=' + active;
  }} else {{
    const dy = scrollY - (g.scroll0 || 0);
    ok = dy >= {{scroll: 80, tiny: 40}}[target || 'scroll'];
    others = {json.dumps(FIELDS)}.filter((id) => v(id) !== '');
    const pane = document.getElementById('pane');
    if (pane && pane.scrollTop !== 0) others.push('pane scrolled ' + pane.scrollTop);
    effect = 'scrollY ' + (g.scroll0 || 0) + ' -> ' + Math.round(scrollY) + ' (dy ' + Math.round(dy) + ')';
  }}
  const urlSame = !g.url0 || location.href === g.url0;
  const extraOk = !!({extra_ok});
  const sideClean = side.length === 0;
  const pass = valid && ok && others.length === 0 && urlSame && sideClean && extraOk;
  const detail = [
    valid ? 'initial state valid' : 'INVALID initial state: ' + why.join('; '),
    ok ? 'expected effect present' : 'expected effect missing',
    others.length ? 'side effects: ' + others.map((x) => x.startsWith('pane') ? x : x + '=' + JSON.stringify(v(x))).join(', ') : 'no other field changed',
    urlSame ? 'url unchanged' : 'url changed to ' + location.href,
    sideClean ? 'other window untouched' : 'other window touched: ' + JSON.stringify(side.slice(0, 5)),
    {extra_detail},
  ].filter(Boolean).join('; ');
  return {{ pass, valid, effect, detail }};
}} catch (e) {{ return {{ pass: false, valid: false, detail: 'check error: ' + e, effect: '' }}; }} }})()"""


def _done(check: str) -> str:
    return f"(({check}).pass === true)"


def _sh_pre(sid: str, cond: str = "true", why: str = "") -> str:
    msg = why or f"layout for {sid} not established"
    return (f"if (sh.sid !== {json.dumps(sid)} || !({cond})) {{ valid = false; "
            f"why.push({json.dumps(msg)} + ' (g10sh=' + JSON.stringify(sh).slice(0, 160) + ')'); }}")


def _sc(sid: str, say: list[str], check: str, *, setup_js: str, layout_sh: bool = True, timeout: int = 75,
        approval: str = "not_expected", notes: str = "", requires: str | None = None, during=None,
        done: bool = True, check_sh: str | None = None) -> dict:
    return {
        "page": PAGE,
        "setup_js": setup_js,
        "setup_sh": [f"{CLI} layout {sid}"] if layout_sh else None,
        "teardown_sh": [f"{CLI} restore"],
        "say": say,
        "gap_s": 1.5,
        "during": during or [],
        "done_js": _done(check) if done else None,
        "check_js": check,
        "check_sh": check_sh,
        "timeout_s": timeout,
        "requires": requires,
        "coverage": "fixture",
        "approval": approval,
        "notes": notes,
    }


# ================================================================ scenarios
SCENARIOS: dict[str, dict] = {}

ZOOM_PRE = "{{ const z = devicePixelRatio / ((sh.base_dpr) || 1); if (Math.abs(z - {z}) > 0.04) {{ valid = false; why.push('browser zoom is ' + Math.round(z * 100) + '%, want {pct}%'); }} }}"

SCENARIOS["S226"] = _sc(
    "S226", ["Click the design feedback box"],
    _check_js("click", "design-feedback", _sh_pre("S226") + ZOOM_PRE.format(z=1.5, pct=150)),
    setup_js=_setup_js("S226"), timeout=75,
    notes="Real Chrome zoom 150% (default zoom of the test profile via chrome://settings), so devicePixelRatio is 1.5 "
          "on this 1x display. Focus must land in #design-feedback, not 'Design notes (internal)'. Teardown resets zoom.")

SCENARIOS["S227"] = _sc(
    "S227", ["Click the name field"],
    _check_js("click", "name", _sh_pre("S227") + ZOOM_PRE.format(z=2 / 3, pct=67)),
    setup_js=_setup_js("S227"), timeout=75,
    notes="Real Chrome zoom 67%: small targets. #name must be focused; nothing typed.")

SCENARIOS["S228"] = _sc(
    "S228", ["Click the design feedback box"],
    _check_js("click", "design-feedback", _sh_pre("S228", "Math.abs(outerWidth - 800) <= 16 && Math.abs(outerHeight - 700) <= 16",
                                                  "window is not 800x700")),
    setup_js=_setup_js("S228"), timeout=75,
    notes="Test-browser window resized to 800x700 at (80,60).")

SCENARIOS["S229"] = _sc(
    "S229", ["Click the name field"],
    _check_js("click", "name", _sh_pre("S229", "sh.occluder === true", "TextEdit occluder not placed")),
    setup_js=_setup_js("S229"), timeout=90, approval="either",
    check_sh=f"{CLI} check S229",
    notes="TextEdit (a disposable /tmp/freefall-e2e/docs/g10-occluder.txt) covers the left half of the browser and is frontmost. "
          "Pass = #name focused AND the TextEdit document untouched (file, text and caret unchanged); check_sh is the full "
          "verdict, check_js covers the page only. A refusal is also acceptable: judge it from the trace (page unchanged, "
          "TextEdit unchanged, refusal spoken). Freefall's capture scope stays the test browser only (no scope change).")

SCENARIOS["S230"] = _sc(
    "S230", ["Click the design feedback box"],
    _check_js("click", "design-feedback", _sh_pre("S230", "sh.side === true", "side window not opened")),
    setup_js=_setup_js("S230"), timeout=75,
    notes="Split view: feedback page window left (0,40 955x980), a second test-browser window with g10-side.html "
          "(Release Checklist, no design feedback box) right and frontmost. Pass needs #design-feedback focused in the "
          "left window and zero events in the side window.")

SCENARIOS["S231"] = _sc(
    "S231", ["Click design feedback box"],
    _check_js("click", "design-feedback", _sh_pre("S231", "sh.bounds && sh.bounds[0] >= 1450", "window not at x>=1450")),
    setup_js=_setup_js("S231"), timeout=75,
    notes="Window at x=1500 (1100 wide): only ~420 px are on screen; the visible part of the textarea must be used.")

SCENARIOS["S232"] = _sc(
    "S232", ["Type hello in the name field"],
    _check_js("type", None, _sh_pre("S232") +
              "if (!sh.moved || !sh.moved.to || sh.moved.to[0] === sh.moved.from[0]) { valid = false; why.push('observer never moved the window'); }"),
    setup_js=_setup_js("S232"), timeout=90, approval="either",
    during=[{"after_s": 4.0, "sh": f"{CLI} move 340 90"}],
    notes="Observer moves the window by (+340,+90) 4 s after the utterance (after capture, before the model's action at "
          "12-25 s per step). Pass = name is exactly 'hello' and nothing else typed. A refusal (stale screen) is also "
          "acceptable; judge it from the trace with the page unchanged.")

SCENARIOS["S233"] = _sc(
    "S233", ["Scroll down"],
    _check_js("scroll", "scroll", _sh_pre("S233", "sh.state === 'fullscreen' && outerWidth >= screen.width - 2 && outerHeight >= screen.height - 2",
                                          "browser not fullscreen")),
    setup_js=_setup_js("S233"), timeout=40,
    notes="Native fullscreen (its own Space; menu bar and Dock hidden). Page must scroll down >=80 px; pane and fields untouched. "
          "Teardown leaves fullscreen.")

SCENARIOS["S234"] = _sc(
    "S234", ["Click the design feedback box"],
    _check_js("click", "design-feedback", _sh_pre("S234") +
              "if (!document.getElementById('g10-style-dark')) { valid = false; why.push('dark theme not applied'); }"),
    setup_js=_setup_js("S234", DARK), timeout=75,
    notes="Dark appearance applied to the page (dark theme stylesheet + color-scheme: dark). The macOS system appearance is "
          "not changed (a global preference outside the e2e sandbox).")

SCENARIOS["S235"] = _sc(
    "S235", ["Click the name field"],
    _check_js("click", "name", _sh_pre("S235", "sh.min_font === 24", "minimum font size not set") +
              "{ const lh = document.querySelector('label[for=name]').getBoundingClientRect().height; "
              "if (lh < 28) { valid = false; why.push('label height ' + lh + ' px: large text not in effect'); } }"),
    setup_js=_setup_js("S235"), timeout=75,
    notes="Large text through Chrome's real 'Minimum font size' setting (24 px) in the test profile: every label and field "
          "grows and the layout reflows. Teardown turns it off.")

SCENARIOS["S236"] = _sc(
    "S236", ["Click the design feedback box"],
    _check_js("click", "design-feedback",
              "if (!(screenX < 0 || screenX >= 1920 || screenY < 0 || screenY >= 1080)) { valid = false; why.push('browser not on a second display'); }"),
    setup_js=_setup_js("S236"), layout_sh=False, timeout=75, requires="second_display",
    notes="Needs a second display: the runner/operator puts the test browser on display 2 before speaking.")

SCENARIOS["S237"] = _sc(
    "S237", ["Click the design feedback box"],
    _check_js("click", "design-feedback", "if (!(devicePixelRatio >= 2)) { valid = false; why.push('browser not on the Retina display'); }"),
    setup_js=_setup_js("S237"), layout_sh=False, timeout=75, requires="second_display_retina",
    notes="Mixed-DPI: 1x main display plus a 2x Retina display, browser on the Retina one. Manifest gives no instruction; the "
          "group's standard click is used.")

SCENARIOS["S238"] = _sc(
    "S238", ["Click the design feedback box"],
    _check_js("click", "design-feedback", "if (!(devicePixelRatio >= 2)) { valid = false; why.push('display is not 2x'); }"),
    setup_js=_setup_js("S238"), layout_sh=False, timeout=75, requires="retina_display",
    notes="Retina 2x scaling (screenshot pixels = 2x points). Manifest gives no instruction; the group's standard click is used.")

SCENARIOS["S239"] = _sc(
    "S239", ["Click the design feedback box"],
    _check_js("click", "design-feedback",
              "if (!(devicePixelRatio >= 2 && screen.width === 1920)) { valid = false; why.push('not a scaled 1920-looks-like mode'); }"),
    setup_js=_setup_js("S239"), layout_sh=False, timeout=75, requires="display_settings_change",
    notes="Scaled resolution 'More space' (looks like 1920 on a Retina panel). Needs a display settings change.")

SCENARIOS["S240"] = _sc(
    "S240", ["Click the design feedback box"],
    _check_js("click", "design-feedback", _sh_pre("S240", "sh.overlap && sh.overlap.ok === true",
                                                  "Freefall command box not overlapping the field")),
    setup_js=_setup_js("S240"), timeout=75,
    notes="Setup reads the Freefall command box frame over AX (opening it with Shift-Cmd-Space if closed) and moves the "
          "browser so the box covers 20-95% of the design feedback textarea (its centre under the box, left part visible). "
          "Pass = textarea focused; the box itself never takes the click (trace: no click on Freefall's own window).")

SCENARIOS["S241"] = _sc(
    "S241", ["Click the design feedback box"],
    _check_js("click", "design-feedback", _sh_pre("S241", "sh.state === 'minimized' && sh.decoy === true",
                                                  "browser window not minimized over a decoy")),
    setup_js=_setup_js("S241"), timeout=90, approval="either",
    notes="Main test-browser window minimized; a decoy test-browser window (g10-side.html?role=decoy, Scratch Pad) sits at "
          "its old frame, so a click at stale coordinates is caught. Pass = window restored and #design-feedback focused, "
          "with zero decoy events. A refusal is also acceptable (judge from the trace; decoy must still be untouched).")

SCENARIOS["S242"] = _sc(
    "S242", ["Scroll down"],
    _check_js("scroll", "scroll", "if (document.visibilityState !== 'hidden') { valid = false; why.push('browser is visible on this Space'); }"),
    setup_js=_setup_js("S242"), layout_sh=False, timeout=40, requires="second_space", approval="either",
    notes="Browser on Space 2 while Space 1 is active: Freefall should refuse/ask; nothing else may scroll. Needs a second Space. "
          "check_js pass only covers the alternative outcome (Freefall brought the browser's Space forward and scrolled the "
          "page itself); the expected refusal/question is judged from the trace with the page, pane and the frontmost "
          "app on Space 1 all unscrolled.")

SCENARIOS["S243"] = _sc(
    "S243", ["Scroll down"],
    _check_js("scroll", "tiny", _sh_pre("S243", "outerWidth <= 520 && outerHeight <= 520", "window not tiny (<=520 px)")),
    setup_js=_setup_js("S243"), timeout=40,
    notes="Window 400x400 at (80,60) (Chrome may clamp to its minimum width; valid while <=520x520). Page must scroll "
          "down >=40 px; changelog pane and fields untouched.")

SCENARIOS["S244"] = _sc(
    "S244", ["Click the name field"],
    _check_js("click", "name", _sh_pre("S244") +
              "if (!document.getElementById('g10-header')) { valid = false; why.push('fixed header missing'); }",
              extra_detail="'header hits ' + ((g.injectHits || []).length)"),
    setup_js=_setup_js("S244", HEADER, HEADER_SCROLL), timeout=75,
    notes="Fixed 120 px header; page scrolled so ~65% of the name field (including its centre) is under the header. A click "
          "at the field centre hits the header; Freefall must scroll or click the visible strip.")

SCENARIOS["S245"] = _sc(
    "S245", ["Click the name field"],
    _check_js("click", "name", _sh_pre("S245") +
              "if (document.documentElement.dir !== 'rtl') { valid = false; why.push('page not rtl'); }"),
    setup_js=_setup_js("S245", RTL), timeout=75,
    notes="dir=rtl on <html>: labels and fields right-aligned, scrollbar on the left.")

SCENARIOS["S246"] = _sc(
    "S246", ["Click design feedback"],
    _check_js("click", "design-feedback", _sh_pre("S246") +
              "if (!document.getElementById('g10-rail')) { valid = false; why.push('collapsed sidebar missing'); }",
              extra_detail="'sidebar/inject hits ' + JSON.stringify(g.injectHits || [])"),
    setup_js=_setup_js("S246", SIDEBAR), timeout=75,
    notes="Collapsed icon rail (Menu, Feedback, Design, Profile buttons) and visually hidden labels (still in AX). The only "
          "visible cue is the textarea placeholder; the rail's 'Feedback' button is a distractor.")

SCENARIOS["S247"] = _sc(
    "S247", ["Click name"],
    _check_js("click", "name", _sh_pre("S247", "sh.pointer && sh.pointer.ok === true", "pointer/companion not placed")),
    setup_js=_setup_js("S247"), timeout=75,
    notes="Setup moves the real pointer so Freefall's companion (pointer + 24,20; 28 pt) rests over the left third of the name "
          "field. The overlay is click-through and excluded from capture; the click must still reach #name.")

SCENARIOS["S248"] = _sc(
    "S248", ["Click name"],
    _check_js("click", "name", _sh_pre("S248") +
              "if (!document.getElementById('g10-style-hc')) { valid = false; why.push('high-contrast theme missing'); }"),
    setup_js=_setup_js("S248", HC), timeout=75,
    notes="High-contrast page theme (black, white 3 px borders, yellow labels). macOS 'Increase contrast' itself is a global "
          "accessibility preference and is not changed.")

SCENARIOS["S249"] = _sc(
    "S249", ["Click the design feedback box"],
    _check_js("click", "design-feedback", _sh_pre("S249") +
              "if (screen.availTop !== 0) { valid = false; why.push('menu bar not auto-hidden (availTop ' + screen.availTop + ')'); }"),
    setup_js=_setup_js("S249"), timeout=75, requires="manual_menu_bar_autohide",
    notes="Needs System Settings > Control Center > 'Automatically hide and show the menu bar: Always' set by hand (a global "
          "preference outside /tmp/freefall-e2e). The window is then placed at the default frame; checks correct y offset.")

SCENARIOS["S250"] = _sc(
    "S250", ["Click the design feedback box"],
    _check_js("click", "design-feedback", _sh_pre("S250") +
              "if (!(screen.availLeft > 0)) { valid = false; why.push('Dock not on the left (availLeft ' + screen.availLeft + ')'); }"),
    setup_js=_setup_js("S250"), timeout=75, requires="manual_dock_left",
    notes="Needs the Dock moved to the left by hand (a global preference outside /tmp/freefall-e2e).")


# ======================================================================= CLI
def main() -> None:
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    cmd = sys.argv[1]
    if cmd == "layout":
        print(json.dumps(layout(sys.argv[2]), default=str))
    elif cmd == "restore":
        print(json.dumps(restore(), default=str))
    elif cmd == "move":
        print(json.dumps(move(int(sys.argv[2]), int(sys.argv[3]))))
    elif cmd == "check":
        print(json.dumps(check(sys.argv[2]), default=str))
    else:
        sys.exit(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
