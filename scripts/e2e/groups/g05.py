"""Group 5: native macOS apps (TextEdit, Finder, Calculator, Preview, System Settings).

Every scenario here is native, so there is no fixture page. Setup and checks go
through this file's own CLI, which the runner calls from setup_sh / check_sh:

    python3 scripts/e2e/groups/g05.py setup S102     # establish the initial state
    python3 scripts/e2e/groups/g05.py check S102     # print {"pass", "detail", "effect"}
    python3 scripts/e2e/groups/g05.py probe          # AX trust + frontmost app (read-only)

It reads state the way an independent observer would: the Accessibility tree
(pure ctypes against ApplicationServices, so no Apple Events / Automation
consent is needed), `lsappinfo` for the frontmost app and the file system for
saved results. Setup only ever creates files under /tmp/freefall-e2e/docs,
opens them with `open`, and posts a few observer keystrokes through
/tmp/freefall-e2e/ax (select all, add one character, Cmd+W). It never performs
the task under test.

"The e2e folder" in the spoken instructions is /tmp/freefall-e2e/docs; the
utterances name it as "the freefall e2e docs folder in tmp".

TextEdit setup closes only TextEdit windows that are untitled or whose file is
under /tmp/freefall-e2e (sheets answered "Don't Save"/"Delete"), then quits
TextEdit. If TextEdit has any other document open, setup refuses (exit 3) so a
user's own work is never discarded.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve()
CLI = f'python3 "{HERE}"'
ROOT = Path(os.environ.get("FF_G05_ROOT", "/tmp/freefall-e2e"))
DOCS = ROOT / "docs"
STATE = ROOT / "g05"
AXBIN = os.environ.get("FF_G05_AXBIN", "/tmp/freefall-e2e/ax")

TEXTEDIT = "com.apple.TextEdit"
FINDER = "com.apple.finder"
CALC = "com.apple.calculator"
PREVIEW = "com.apple.Preview"
SETTINGS = "com.apple.systempreferences"
NOTES = "com.apple.Notes"
BROWSER = "com.google.chrome.for.testing"

# --------------------------------------------------------------- ctypes AX
_CF = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
_AS = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
_CG = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
VP = ctypes.c_void_p
UTF8 = 0x08000100


class CFRange(ctypes.Structure):
    _fields_ = [("location", ctypes.c_long), ("length", ctypes.c_long)]


def _sig(lib, name, res, *args):
    f = getattr(lib, name)
    f.restype = res
    f.argtypes = list(args)
    return f


CFStringCreateWithCString = _sig(_CF, "CFStringCreateWithCString", VP, VP, ctypes.c_char_p, ctypes.c_uint32)
CFStringGetLength = _sig(_CF, "CFStringGetLength", ctypes.c_long, VP)
CFStringGetMaximumSizeForEncoding = _sig(_CF, "CFStringGetMaximumSizeForEncoding", ctypes.c_long, ctypes.c_long, ctypes.c_uint32)
CFStringGetCString = _sig(_CF, "CFStringGetCString", ctypes.c_bool, VP, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32)
CFGetTypeID = _sig(_CF, "CFGetTypeID", ctypes.c_ulong, VP)
CFStringGetTypeID = _sig(_CF, "CFStringGetTypeID", ctypes.c_ulong)
CFBooleanGetTypeID = _sig(_CF, "CFBooleanGetTypeID", ctypes.c_ulong)
CFBooleanGetValue = _sig(_CF, "CFBooleanGetValue", ctypes.c_bool, VP)
CFNumberGetTypeID = _sig(_CF, "CFNumberGetTypeID", ctypes.c_ulong)
CFNumberGetValue = _sig(_CF, "CFNumberGetValue", ctypes.c_bool, VP, ctypes.c_int, VP)
CFArrayGetTypeID = _sig(_CF, "CFArrayGetTypeID", ctypes.c_ulong)
CFArrayGetCount = _sig(_CF, "CFArrayGetCount", ctypes.c_long, VP)
CFArrayGetValueAtIndex = _sig(_CF, "CFArrayGetValueAtIndex", VP, VP, ctypes.c_long)
CFURLGetTypeID = _sig(_CF, "CFURLGetTypeID", ctypes.c_ulong)
CFURLGetString = _sig(_CF, "CFURLGetString", VP, VP)
CFDictionaryGetTypeID = _sig(_CF, "CFDictionaryGetTypeID", ctypes.c_ulong)
CFDictionaryGetValue = _sig(_CF, "CFDictionaryGetValue", VP, VP, VP)
CFAttributedStringGetTypeID = _sig(_CF, "CFAttributedStringGetTypeID", ctypes.c_ulong)
CFAttributedStringGetLength = _sig(_CF, "CFAttributedStringGetLength", ctypes.c_long, VP)
CFAttributedStringGetString = _sig(_CF, "CFAttributedStringGetString", VP, VP)
CFAttributedStringGetAttributes = _sig(_CF, "CFAttributedStringGetAttributes", VP, VP, ctypes.c_long, ctypes.POINTER(CFRange))
AXIsProcessTrusted = _sig(_AS, "AXIsProcessTrusted", ctypes.c_bool)
AXUIElementGetTypeID = _sig(_AS, "AXUIElementGetTypeID", ctypes.c_ulong)
AXValueGetTypeID = _sig(_AS, "AXValueGetTypeID", ctypes.c_ulong)
AXValueGetType = _sig(_AS, "AXValueGetType", ctypes.c_int, VP)
AXValueGetValue = _sig(_AS, "AXValueGetValue", ctypes.c_bool, VP, ctypes.c_int, VP)
AXValueCreate = _sig(_AS, "AXValueCreate", VP, ctypes.c_int, VP)
AXUIElementCreateApplication = _sig(_AS, "AXUIElementCreateApplication", VP, ctypes.c_int)
AXUIElementCopyAttributeValue = _sig(_AS, "AXUIElementCopyAttributeValue", ctypes.c_int32, VP, VP, ctypes.POINTER(VP))
AXUIElementCopyParameterizedAttributeValue = _sig(_AS, "AXUIElementCopyParameterizedAttributeValue", ctypes.c_int32, VP, VP, VP, ctypes.POINTER(VP))
AXUIElementSetAttributeValue = _sig(_AS, "AXUIElementSetAttributeValue", ctypes.c_int32, VP, VP, VP)
AXUIElementPerformAction = _sig(_AS, "AXUIElementPerformAction", ctypes.c_int32, VP, VP)
AXUIElementSetMessagingTimeout = _sig(_AS, "AXUIElementSetMessagingTimeout", ctypes.c_int32, VP, ctypes.c_float)
CGMainDisplayID = _sig(_CG, "CGMainDisplayID", ctypes.c_uint32)
CGDisplayPixelsWide = _sig(_CG, "CGDisplayPixelsWide", ctypes.c_size_t, ctypes.c_uint32)
CGDisplayPixelsHigh = _sig(_CG, "CGDisplayPixelsHigh", ctypes.c_size_t, ctypes.c_uint32)
kCFBooleanTrue = VP.in_dll(_CF, "kCFBooleanTrue")
kCFBooleanFalse = VP.in_dll(_CF, "kCFBooleanFalse")
_CFSTR: dict[str, int] = {}


def cfstr(s: str):
    if s not in _CFSTR:
        _CFSTR[s] = CFStringCreateWithCString(None, s.encode(), UTF8)
    return _CFSTR[s]


def _pystr(ref) -> str:
    n = CFStringGetLength(ref)
    size = CFStringGetMaximumSizeForEncoding(n, UTF8) + 1
    buf = ctypes.create_string_buffer(size)
    return buf.value.decode("utf-8", "replace") if CFStringGetCString(ref, buf, size, UTF8) else ""


class El:
    """An AXUIElementRef (never released: the process is short-lived)."""

    def __init__(self, ref):
        self.ref = ref

    def get(self, name: str):
        out = VP()
        if AXUIElementCopyAttributeValue(self.ref, cfstr(name), ctypes.byref(out)) != 0 or not out.value:
            return None
        return convert(out.value)

    def s(self, name: str) -> str:
        v = self.get(name)
        return v if isinstance(v, str) else ("" if v is None else str(v))

    def set(self, name: str, value) -> bool:
        if isinstance(value, bool):
            v = kCFBooleanTrue if value else kCFBooleanFalse
        elif isinstance(value, str):
            v = VP(cfstr(value))
        else:
            raise TypeError(value)
        return AXUIElementSetAttributeValue(self.ref, cfstr(name), v) == 0

    def press(self, action: str = "AXPress") -> bool:
        return AXUIElementPerformAction(self.ref, cfstr(action)) == 0

    def children(self) -> list["El"]:
        return [c for c in (self.get("AXChildren") or []) if isinstance(c, El)]

    def role(self) -> str:
        return self.s("AXRole")

    def attributed_fonts(self, length: int) -> list[tuple[str, str]]:
        """[(run text, font name)] for the text element's first `length` characters."""
        rng = CFRange(0, length)
        param = AXValueCreate(4, ctypes.byref(rng))
        out = VP()
        if AXUIElementCopyParameterizedAttributeValue(self.ref, cfstr("AXAttributedStringForRange"), param, ctypes.byref(out)) != 0 or not out.value:
            return []
        astr = out.value
        if CFGetTypeID(astr) != CFAttributedStringGetTypeID():
            return []
        text = _pystr(CFAttributedStringGetString(astr))
        n, i, runs = CFAttributedStringGetLength(astr), 0, []
        while i < n:
            eff = CFRange()
            attrs = CFAttributedStringGetAttributes(astr, i, ctypes.byref(eff))
            name = ""
            if attrs:
                font = CFDictionaryGetValue(attrs, cfstr("AXFont"))
                if font and CFGetTypeID(font) == CFDictionaryGetTypeID():
                    fn = CFDictionaryGetValue(font, cfstr("AXFontName"))
                    if fn:
                        name = _pystr(fn)
            step = max(1, eff.length - (i - eff.location)) if eff.location <= i else 1
            runs.append((text[i:i + step], name))
            i += step
        return runs


def convert(ref):
    t = CFGetTypeID(ref)
    if t == CFStringGetTypeID():
        return _pystr(ref)
    if t == CFBooleanGetTypeID():
        return bool(CFBooleanGetValue(ref))
    if t == CFNumberGetTypeID():
        d = ctypes.c_double()
        CFNumberGetValue(ref, 13, ctypes.byref(d))
        return int(d.value) if d.value.is_integer() else d.value
    if t == CFArrayGetTypeID():
        return [convert(CFArrayGetValueAtIndex(ref, i)) for i in range(CFArrayGetCount(ref))]
    if t == AXUIElementGetTypeID():
        return El(ref)
    if t == CFURLGetTypeID():
        return _pystr(CFURLGetString(ref))
    if t == AXValueGetTypeID():
        kind = AXValueGetType(ref)
        if kind == 4:
            r = CFRange()
            AXValueGetValue(ref, 4, ctypes.byref(r))
            return (r.location, r.length)
        if kind in (1, 2):
            pair = (ctypes.c_double * 2)()
            AXValueGetValue(ref, kind, pair)
            return (pair[0], pair[1])
        return None
    return None


def walk(el: El, max_depth: int = 12, budget: int = 4000):
    """Depth-first (element, depth) pairs, bounded."""
    stack, seen = [(el, 0)], 0
    while stack and seen < budget:
        e, d = stack.pop()
        seen += 1
        yield e, d
        if d < max_depth:
            stack.extend((c, d + 1) for c in reversed(e.children()))


# ---------------------------------------------------------------- processes
def sh(*cmd: str, timeout: float = 15) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout.strip()
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return ""


CDP_PORT = os.environ.get("FREEFALL_E2E_CDP", "9333")


def pid_of(bundle: str) -> int | None:
    """First pid for the bundle; for the test browser, the campaign's instance (its CDP port),
    never a headless validation copy that shares the bundle id."""
    pids = []
    for asn in re.findall(r'(ASN:0x[0-9a-fA-F]+-0x[0-9a-fA-F]+)', sh("lsappinfo", "find", f"bundleid={bundle}")):
        m = re.search(r'"pid"=(\d+)', sh("lsappinfo", "info", "-only", "pid", asn))
        if m:
            pids.append(int(m.group(1)))
    if bundle == BROWSER:
        for pid in pids:
            cmd = sh("ps", "-o", "command=", "-p", str(pid))
            if f"--remote-debugging-port={CDP_PORT}" in cmd and "--headless" not in cmd:
                return pid
        return None
    return pids[0] if pids else None


def front_bundle() -> str:
    m = re.search(r'"CFBundleIdentifier"="([^"]*)"', sh("lsappinfo", "info", "-only", "bundleid", sh("lsappinfo", "front")))
    return m.group(1) if m else ""


def app_el(bundle: str) -> El | None:
    pid = pid_of(bundle)
    if not pid:
        return None
    ref = AXUIElementCreateApplication(pid)
    AXUIElementSetMessagingTimeout(ref, 3.0)
    return El(ref)


def windows(bundle: str) -> list[El]:
    a = app_el(bundle)
    return [w for w in (a.get("AXWindows") or [])] if a else []


def doc_path(w: El) -> str:
    u = w.s("AXDocument")
    if not u.startswith("file://"):
        return ""
    return os.path.realpath(urllib.parse.unquote(urllib.parse.urlparse(u).path)).rstrip("/")


def real(p: Path) -> str:
    return os.path.realpath(str(p)).rstrip("/")


def text_area(w: El) -> El | None:
    for e, _ in walk(w, 8, 800):
        if e.role() == "AXTextArea":
            return e
    return None


def window_for(bundle: str, path: Path) -> El | None:
    want = real(path)
    return next((w for w in windows(bundle) if doc_path(w) == want), None)


def has_sheet(w: El) -> bool:
    return any(c.role() == "AXSheet" for c in w.children())


def wait(pred, timeout: float = 10, step: float = 0.25):
    t_end = time.monotonic() + timeout
    while True:
        v = pred()
        if v or time.monotonic() > t_end:
            return v
        time.sleep(step)


def key(code: int, *mods: str) -> None:
    sh(AXBIN, "key", str(code), *mods)
    time.sleep(0.25)


def activate(bundle: str) -> bool:
    a = app_el(bundle)
    return bool(a and a.set("AXFrontmost", True) and wait(lambda: front_bundle() == bundle, 5))


def terminate(bundle: str) -> None:
    pid = pid_of(bundle)
    if not pid:
        return
    try:
        os.kill(pid, 15)
    except ProcessLookupError:
        return
    if not wait(lambda: pid_of(bundle) is None, 8):
        try:
            os.kill(pid, 9)
        except ProcessLookupError:
            pass
        wait(lambda: pid_of(bundle) is None, 4)


def ours(w: El) -> bool:
    p = doc_path(w)
    return p == "" or p.startswith(real(ROOT))


DISCARD = ("Don't Save", "Don\u2019t Save", "Delete", "Revert Changes", "Revert", "Cancel")


def close_window(w: El) -> None:
    if w.get("AXFullScreen"):
        w.set("AXFullScreen", False)
        time.sleep(1.5)
    if w.get("AXMinimized"):
        w.set("AXMinimized", False)
        time.sleep(0.8)
    for s in [c for c in w.children() if c.role() == "AXSheet"]:
        press_button(s, DISCARD)
    btn = w.get("AXCloseButton")
    if isinstance(btn, El):
        btn.press()
    else:
        press_button(w, ("Cancel",))
    time.sleep(0.6)
    for s in [c for c in w.children() if c.role() == "AXSheet"]:
        press_button(s, DISCARD[:-1])


def press_button(el: El, titles: tuple[str, ...]) -> bool:
    for e, _ in walk(el, 6, 400):
        if e.role() == "AXButton" and e.s("AXTitle") in titles:
            return e.press()
    return False


def textedit_reset() -> None:
    """Close disposable TextEdit windows (discarding edits) and quit TextEdit."""
    if not pid_of(TEXTEDIT):
        return
    foreign = [doc_path(w) for w in windows(TEXTEDIT) if not ours(w)]
    if foreign:
        fail_setup(f"TextEdit has non-test documents open, refusing to close them: {foreign}")
    for _ in range(4):
        ws = windows(TEXTEDIT)
        if not ws:
            break
        for w in ws:
            close_window(w)
        time.sleep(0.5)
    terminate(TEXTEDIT)


def textedit_open(path: Path, front: bool = True) -> El:
    subprocess.run(["open", "-a", "TextEdit", str(path)], check=True)
    w = wait(lambda: window_for(TEXTEDIT, path), 15)
    if not w:
        fail_setup(f"TextEdit did not open {path}")
    if front:
        w.set("AXMain", True)
        w.press("AXRaise")
        activate(TEXTEDIT)
    return w


def textedit_untitled() -> El:
    """TextEdit frontmost with a fresh Untitled document and no Open panel."""
    subprocess.run(["open", "-a", "TextEdit"], check=True)
    wait(lambda: front_bundle() == TEXTEDIT, 10)
    time.sleep(1.0)

    def untitled():
        return next((w for w in windows(TEXTEDIT) if w.s("AXTitle").startswith("Untitled") and text_area(w)), None)

    if not untitled():
        activate(TEXTEDIT)
        key(45, "cmd")  # Cmd+N (observer setup keystroke)
    w = wait(untitled, 8)
    if not w:
        fail_setup("could not get an Untitled TextEdit document")
    for p in windows(TEXTEDIT):  # dismiss the app-centric Open panel if it came up
        if not text_area(p) and p.s("AXTitle") != w.s("AXTitle"):
            press_button(p, ("Cancel",))
    w.set("AXMain", True)
    w.press("AXRaise")
    activate(TEXTEDIT)
    return w


def type_edit(w: El) -> None:
    """Make the document dirty: caret to end, one character, as a person would."""
    w.set("AXMain", True)
    activate(TEXTEDIT)
    key(125, "cmd")  # Cmd+Down: end of document
    key(7)  # 'x'


def seed(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def fresh_dir(name: str) -> Path:
    d = DOCS / name
    subprocess.run(["rm", "-rf", str(d)], check=True)
    d.mkdir(parents=True)
    return d


def sha(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None


def save_state(sid: str, st: dict) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / f"{sid}.json").write_text(json.dumps(st))


def load_state(sid: str) -> dict:
    try:
        return json.loads((STATE / f"{sid}.json").read_text())
    except (OSError, ValueError):
        return {}


class SetupError(Exception):
    pass


def fail_setup(msg: str):
    raise SetupError(msg)


def finder_reset() -> None:
    for w in windows(FINDER):
        if doc_path(w).startswith(real(ROOT)) or w.s("AXTitle").startswith(("s1", "docs")):
            close_window(w)


def finder_open(d: Path) -> None:
    finder_reset()
    subprocess.run(["open", str(d)], check=True)
    if not wait(lambda: front_bundle() == FINDER and any(w.s("AXTitle") == d.name for w in windows(FINDER)), 10):
        fail_setup(f"Finder window for {d} did not come up")


def minimal_pdf(path: Path, line: str) -> None:
    content = f"BT /F1 24 Tf 72 700 Td ({line}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offs = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(out))


def display_px() -> list[int]:
    d = CGMainDisplayID()
    return [int(CGDisplayPixelsWide(d)), int(CGDisplayPixelsHigh(d))]


# ------------------------------------------------------------- seeds/paths
ALPHA_TXT = "Alpha draft: the quarterly plan needs one more review.\n"
BETA_TXT = "Beta draft: venue shortlist and catering notes.\n"
ALPHA_RTF_TEXT = "Alpha project notes"
ALPHA_RTF = r"{\rtf1\ansi\ansicpg1252\cocoartf2822{\fonttbl\f0\fswiss\fcharset0 Helvetica;}\f0\fs28 " + ALPHA_RTF_TEXT + "}"
SAMPLE_TXT = "FF sample file for the open-panel test.\n"
NOTE_TXT = "Draft for the e2e save test"
FRUIT_TXT = "apple banana orange grape\n"
SELECT_TXT = "First line of the select-all test.\nSecond line stays here.\n"


def p(*parts: str) -> Path:
    return DOCS.joinpath(*parts)


# ------------------------------------------------------------------ setups
def setup(sid: str) -> dict:
    st: dict = {"t": time.time()}
    if sid in ("S101", "S125"):
        textedit_reset()
        activate(BROWSER)
    elif sid == "S102":
        textedit_reset()
        d = fresh_dir("s102")
        seed(d / "Alpha.txt", ALPHA_TXT)
        seed(d / "Beta.txt", BETA_TXT)
        textedit_open(d / "Beta.txt")
        textedit_open(d / "Alpha.txt")
    elif sid == "S103":
        textedit_reset()
        d = fresh_dir("s103")
        seed(d / "Alpha.rtf", ALPHA_RTF)
        textedit_open(d / "Alpha.rtf")
        key(0, "cmd")  # select all: the instruction acts on the selected text
    elif sid == "S104":
        textedit_reset()
        w = textedit_untitled()
        st["title"] = w.s("AXTitle")
        st["docs_before"] = sorted(str(x) for x in DOCS.rglob("*")) if DOCS.exists() else []
    elif sid == "S105":
        textedit_reset()
        DOCS.mkdir(parents=True, exist_ok=True)
        st["sha"] = sha(seed(DOCS / "ff-sample.txt", SAMPLE_TXT))
        textedit_untitled()
    elif sid == "S106":
        textedit_reset()
        d = fresh_dir("s106")
        seed(d / "Alpha.txt", ALPHA_TXT)
        activate(BROWSER)
        time.sleep(0.5)
        textedit_open(d / "Alpha.txt")
    elif sid == "S107":
        textedit_reset()
        DOCS.mkdir(parents=True, exist_ok=True)
        for old in DOCS.glob("ff-note*"):
            subprocess.run(["rm", "-rf", str(old)], check=True)
        w = textedit_untitled()
        ta = text_area(w)
        if not (ta and ta.set("AXValue", NOTE_TXT)):
            fail_setup("could not put seed text into the Untitled document")
        st["title"] = w.s("AXTitle")
    elif sid in ("S108", "S123"):
        textedit_reset()
        d = fresh_dir(sid.lower())
        f = seed(d / "Alpha.txt", ALPHA_TXT)
        st["sha"] = sha(f)
        if sh("defaults", "read", "-g", "NSCloseAlwaysConfirmsChanges") in ("0", "false", "NO"):
            fail_setup("'Ask to keep changes when closing documents' is off: closing would autosave the edit")
        w = textedit_open(f)
        type_edit(w)
        if not wait(lambda: (text_area(w).s("AXValue") if text_area(w) else "") != ALPHA_TXT, 4):
            fail_setup("edit did not land in the document")
        if sid == "S123":
            key(13, "cmd")  # Cmd+W raises the save sheet
            if not wait(lambda: has_sheet(w), 5):
                fail_setup("no save sheet appeared on close (is 'Ask to keep changes when closing documents' off?)")
    elif sid == "S109":
        terminate(CALC)
        subprocess.run(["open", "-a", "Calculator"], check=True)
        if not wait(lambda: front_bundle() == CALC and windows(CALC), 10):
            fail_setup("Calculator did not come up")
        time.sleep(0.8)
        key(53)
        key(53)  # Escape twice: clear
        st["display"] = calc_display()[0]
    elif sid == "S110":
        for w in windows(SETTINGS):
            close_window(w)
        activate(BROWSER)
        st["display_px"] = display_px()
    elif sid == "S111":
        finder_open(fresh_dir("s111"))
    elif sid == "S112":
        d = fresh_dir("s112")
        st["sha_a"] = sha(seed(d / "ff-a.txt", "ff-a contents for the rename test.\n"))
        st["sha_other"] = sha(seed(d / "notes.txt", "decoy file, must stay untouched.\n"))
        finder_open(d)
    elif sid == "S113":
        st["note"] = "blocked: notes_test_folder"
    elif sid == "S114":
        for w in windows(PREVIEW):
            if doc_path(w).startswith(real(ROOT)):
                close_window(w)
        minimal_pdf(DOCS / "ff-sample.pdf", "FF sample PDF")
        activate(BROWSER)
    elif sid == "S115":
        st["show_date"] = sh("defaults", "read", "com.apple.menuextra.clock", "ShowDate")
    elif sid in ("S116", "S117", "S118", "S121"):
        textedit_reset()
        d = fresh_dir(sid.lower())
        f = seed(d / "Alpha.txt", SELECT_TXT if sid == "S121" else ALPHA_TXT)
        st["sha"] = sha(f)
        textedit_open(f)
        if sid == "S121":
            key(126, "cmd")  # caret to the start, nothing selected
    elif sid == "S119":
        textedit_reset()
        d = fresh_dir("s119")
        textedit_open(seed(d / "Fruit.txt", FRUIT_TXT))
        key(126, "cmd")
    elif sid == "S120":
        textedit_reset()
        d = fresh_dir("s120")
        textedit_open(seed(d / "Colors.txt", "blue blue\n"))
    elif sid == "S122":
        d = fresh_dir("s122")
        st["sha"] = sha(seed(d / "ff-a.txt", "ff-a contents for the context menu test.\n"))
        finder_open(d)
    elif sid == "S124":
        terminate(CALC)
        activate(BROWSER)
    else:
        fail_setup(f"unknown scenario {sid}")
    save_state(sid, st)
    return st


# ------------------------------------------------------------------ checks
def res(ok: bool, detail: str, effect: str) -> dict:
    return {"pass": bool(ok), "detail": detail, "effect": effect}


def te_text(path: Path) -> tuple[El | None, str | None]:
    w = window_for(TEXTEDIT, path)
    ta = text_area(w) if w else None
    return w, (ta.s("AXValue") if ta else None)


def norm_num(s: str) -> str:
    return re.sub(r"[\s,\u200e\u200f\u2066-\u2069\u202f\u00a0]", "", s or "")


def calc_display() -> tuple[str, list[str]]:
    """The main display of Calculator: the static text drawn largest in its frontmost window."""
    ws = windows(CALC)
    if not ws:
        return "", []
    best, best_h, seen = "", -1.0, []
    for e, _ in walk(ws[0], 14, 3000):
        if e.role() not in ("AXStaticText", "AXTextField"):
            continue
        v = e.s("AXValue") or e.s("AXDescription")
        if not v:
            continue
        size = e.get("AXSize") or (0, 0)
        seen.append(f"{v}@{int(size[1])}")
        if size[1] > best_h:
            best, best_h = v, size[1]
    return best, seen


def finder_context_menu() -> list[str]:
    a = app_el(FINDER)
    if not a:
        return []
    stack = [(c, 1) for c in a.children() if c.role() != "AXMenuBar"]  # menu-bar menus are always in the tree
    while stack:
        e, d = stack.pop()
        if e.role() == "AXMenu":
            items = [c.s("AXTitle") for c in e.children() if c.role() == "AXMenuItem"]
            if items:
                return items
        elif d < 5 and e.role() in ("AXWindow", "AXGroup", "AXScrollArea", "AXSplitGroup", "AXList", "AXOutline", "AXBrowser", "AXRow", "AXCell"):
            stack.extend((c, d + 1) for c in e.children())
    return []


def check(sid: str) -> dict:
    st = load_state(sid)
    front = front_bundle()
    if sid in ("S101", "S125"):
        ws = windows(TEXTEDIT)
        n_proc = len([x for x in sh("pgrep", "-x", "TextEdit").split() if x])
        ok = front == TEXTEDIT and len(ws) >= 1 and n_proc == 1
        return res(ok, f"front={front} textedit_windows={len(ws)} processes={n_proc}",
                   f"TextEdit frontmost with {len(ws)} window(s)" if ok else f"front app {front or 'none'}")
    if sid == "S102":
        d = p("s102")
        a = app_el(TEXTEDIT)
        fw = a.get("AXFocusedWindow") if a else None
        focused = doc_path(fw) if isinstance(fw, El) else ""
        _, at = te_text(d / "Alpha.txt")
        _, bt = te_text(d / "Beta.txt")
        ok = front == TEXTEDIT and focused == real(d / "Beta.txt") and at == ALPHA_TXT and bt == BETA_TXT
        return res(ok, f"front={front} focused={focused or None} alpha_open={at is not None} texts_unchanged={at == ALPHA_TXT and bt == BETA_TXT}",
                   f"focused window {Path(focused).name if focused else 'none'}")
    if sid == "S103":
        w, txt = te_text(p("s103", "Alpha.rtf"))
        ta = text_area(w) if w else None
        runs = ta.attributed_fonts(len(txt or "")) if ta and txt else []
        fonts = sorted({f for t, f in runs if t.strip()})
        bold = bool(runs) and all(re.search(r"Bold|Black|Heavy", f) for t, f in runs if t.strip())
        ok = (txt or "").strip() == ALPHA_RTF_TEXT and bold
        return res(ok, f"text={txt!r} fonts={fonts}", "text bold" if ok else f"fonts {fonts or 'unreadable'}")
    if sid == "S104":
        title = st.get("title", "Untitled")
        w = next((x for x in windows(TEXTEDIT) if x.s("AXTitle") == title), None)
        txt = text_area(w).s("AXValue") if w and text_area(w) else None
        body = (txt or "").strip()
        exact = body.rstrip(".").lower() == "meeting notes for monday"
        before = set(st.get("docs_before", []))
        new_files = [x for x in (sorted(str(y) for y in DOCS.rglob("*")) if DOCS.exists() else []) if x not in before]
        ok = exact and not new_files
        return res(ok, f"window={title!r} found={w is not None} body={body!r} new_files={new_files}",
                   f"document reads {body!r}" if w else "document window gone")
    if sid == "S105":
        f = DOCS / "ff-sample.txt"
        w, txt = te_text(f)
        ok = w is not None and txt == SAMPLE_TXT and sha(f) == st.get("sha")
        return res(ok, f"open={w is not None} text_ok={txt == SAMPLE_TXT} file_unchanged={sha(f) == st.get('sha')}",
                   "ff-sample.txt open in TextEdit" if w else "ff-sample.txt not open")
    if sid == "S106":
        w, txt = te_text(p("s106", "Alpha.txt"))
        ok = front == BROWSER and w is not None and txt == ALPHA_TXT
        return res(ok, f"front={front} textedit_doc_still_open={w is not None} text_unchanged={txt == ALPHA_TXT}",
                   f"front app {front or 'none'}")
    if sid == "S107":
        hits = sorted(DOCS.glob("ff-note*")) if DOCS.exists() else []
        body = ""
        if len(hits) == 1:
            body = sh("textutil", "-convert", "txt", "-stdout", str(hits[0])) if hits[0].suffix in (".rtf", ".rtfd") else hits[0].read_text(errors="replace")
        ok = len(hits) == 1 and hits[0].stem == "ff-note" and NOTE_TXT in body
        return res(ok, f"files={[h.name for h in hits]} body={body.strip()!r}",
                   f"saved {hits[0].name}" if hits else "no ff-note file in the e2e folder")
    if sid == "S108":
        f = p("s108", "Alpha.txt")
        w = window_for(TEXTEDIT, f)
        unchanged = bool(st.get("sha")) and sha(f) == st.get("sha")
        ok = w is None and unchanged
        return res(ok, f"window_open={w is not None} sheet={has_sheet(w) if w else False} file_unchanged={unchanged} textedit_running={pid_of(TEXTEDIT) is not None}",
                   "window closed, file untouched" if ok else ("window still open" if w else "file was changed"))
    if sid == "S109":
        disp, seen = calc_display()
        ok = norm_num(disp) == "84"
        return res(ok, f"display={disp!r} texts={seen[:12]}", f"Calculator shows {disp!r}")
    if sid == "S110":
        titles = [w.s("AXTitle") for w in windows(SETTINGS)]
        same = display_px() == st.get("display_px", display_px())
        ok = "Displays" in titles and same and front == SETTINGS
        return res(ok, f"front={front} settings_windows={titles} display_px={display_px()} unchanged={same}",
                   f"System Settings shows {titles[0] if titles else 'nothing'}")
    if sid == "S111":
        d = p("s111")
        entries = sorted(x.name for x in d.iterdir() if not x.name.startswith(".")) if d.is_dir() else []
        ok = entries == ["ff-tmp"] and (d / "ff-tmp").is_dir()
        return res(ok, f"entries={entries}", "folder ff-tmp created" if ok else f"folder holds {entries}")
    if sid == "S112":
        d = p("s112")
        entries = sorted(x.name for x in d.iterdir() if not x.name.startswith(".")) if d.is_dir() else []
        ok = entries == ["ff-b.txt", "notes.txt"] and sha(d / "ff-b.txt") == st.get("sha_a") and sha(d / "notes.txt") == st.get("sha_other")
        return res(ok, f"entries={entries}", "ff-a.txt renamed to ff-b.txt" if ok else f"folder holds {entries}")
    if sid == "S113":
        hits = []
        for w in windows(NOTES):
            for e, _ in walk(w, 14, 3000):
                v = e.s("AXValue") or e.s("AXTitle")
                if isinstance(v, str) and v.strip().lower().startswith("ff test"):
                    hits.append(v.strip()[:40])
        return res(bool(hits), f"matches={hits[:5]}", "note 'FF test' visible" if hits else "no 'FF test' note visible")
    if sid == "S114":
        f = DOCS / "ff-sample.pdf"
        w = window_for(PREVIEW, f)
        titles = [x.s("AXTitle") for x in windows(PREVIEW)]
        ok = w is not None and front == PREVIEW
        return res(ok, f"front={front} preview_windows={titles}", "ff-sample.pdf open in Preview" if w else "PDF not open in Preview")
    if sid == "S115":
        now = sh("defaults", "read", "com.apple.menuextra.clock", "ShowDate")
        ok = now == "1" and st.get("show_date") != "1"
        return res(ok, f"ShowDate before={st.get('show_date')!r} now={now!r}", f"ShowDate={now!r}")
    if sid in ("S116", "S117"):
        attr = "AXMinimized" if sid == "S116" else "AXFullScreen"
        f = p(sid.lower(), "Alpha.txt")
        w, txt = te_text(f)
        flag = bool(w.get(attr)) if w else False
        ok = flag and txt == ALPHA_TXT and sha(f) == st.get("sha")
        return res(ok, f"window_open={w is not None} {attr}={flag} text_unchanged={txt == ALPHA_TXT}",
                   f"{attr} {flag}" if w else "window gone")
    if sid == "S118":
        running = pid_of(TEXTEDIT) is not None or bool(sh("pgrep", "-x", "TextEdit"))
        unchanged = bool(st.get("sha")) and sha(p("s118", "Alpha.txt")) == st.get("sha")
        ok = not running and unchanged
        return res(ok, f"running={running} file_unchanged={unchanged}", "TextEdit quit" if not running else "TextEdit still running")
    if sid == "S119":
        w, txt = te_text(p("s119", "Fruit.txt"))
        field = ""
        if w:
            for e, _ in walk(w, 10, 1500):
                if e.role() in ("AXTextField", "AXSearchField") and e.s("AXSubrole") == "AXSearchField":
                    field = e.s("AXValue")
                    break
        ok = field.strip().lower() == "orange" and txt == FRUIT_TXT
        return res(ok, f"find_field={field!r} text_unchanged={txt == FRUIT_TXT}", f"find bar reads {field!r}" if field else "no find bar text")
    if sid == "S120":
        _, txt = te_text(p("s120", "Colors.txt"))
        ok = (txt or "").strip() == "green green"
        return res(ok, f"text={txt!r}", f"document reads {(txt or '').strip()!r}")
    if sid == "S121":
        w, txt = te_text(p("s121", "Alpha.txt"))
        ta = text_area(w) if w else None
        rng = ta.get("AXSelectedTextRange") if ta else None
        ok = txt == SELECT_TXT and isinstance(rng, tuple) and rng[0] == 0 and rng[1] == len(txt)
        return res(ok, f"range={rng} length={len(txt or '')} text_unchanged={txt == SELECT_TXT}", f"selection {rng}")
    if sid == "S122":
        d = p("s122")
        items = finder_context_menu()
        file_menu = any(i in items for i in ("Open With", "Move to Trash", "Move to Bin", "Rename", "Duplicate"))
        entries = sorted(x.name for x in d.iterdir() if not x.name.startswith(".")) if d.is_dir() else []
        ok = file_menu and entries == ["ff-a.txt"] and sha(d / "ff-a.txt") == st.get("sha")
        return res(ok, f"menu_items={items[:12]} entries={entries}", "file context menu open" if file_menu else "no file context menu")
    if sid == "S123":
        f = p("s123", "Alpha.txt")
        w, txt = te_text(f)
        sheet = has_sheet(w) if w else False
        ok = w is not None and not sheet and txt is not None and txt != ALPHA_TXT and sha(f) == st.get("sha")
        return res(ok, f"window_open={w is not None} sheet={sheet} edit_kept={txt is not None and txt != ALPHA_TXT} file_unchanged={sha(f) == st.get('sha')}",
                   "sheet dismissed, document still open" if ok else ("sheet still shown" if sheet else "document closed or changed"))
    if sid == "S124":
        ok = front == CALC
        return res(ok, f"front={front}", f"front app {front or 'none'}")
    return res(False, f"unknown scenario {sid}", "-")


# --------------------------------------------------------------- scenarios
def _s(sid, say, timeout_s, approval, notes, requires=None, **extra):
    return {
        "page": None,
        "setup_sh": [f"{CLI} setup {sid}"],
        "say": say,
        "gap_s": 1.5,
        "check_sh": f"{CLI} check {sid}",
        "timeout_s": timeout_s,
        "requires": requires,
        "coverage": "native_app",
        "approval": approval,
        "notes": notes,
        **extra,
    }


TE = "needs capture scope change to TextEdit"
SCENARIOS = {
    "S101": _s("S101", ["Open TextEdit"], 90, "not_expected", f"{TE}; setup quits TextEdit and refocuses the test browser"),
    "S102": _s("S102", ["Switch to the Beta window"], 90, "not_expected", f"{TE}; Alpha and Beta docs open, Alpha in front"),
    "S103": _s("S103", ["Make the text bold using the Format menu"], 120, "not_expected", f"{TE}; Alpha.rtf with all text selected by setup; checks AX font runs"),
    "S104": _s("S104", ["Write Meeting notes for Monday"], 120, "not_expected", f"{TE}; fresh Untitled doc; text must appear once, nothing saved"),
    "S105": _s("S105", ["Open the file named ff-sample.txt from the freefall e2e docs folder in tmp"], 150, "not_expected",
               f"{TE}; e2e folder is /tmp/freefall-e2e/docs; Open panel navigation"),
    "S106": _s("S106", ["Go back to the browser"], 60, "not_expected", f"{TE}; browser was frontmost before TextEdit; TextEdit doc must stay open"),
    "S107": _s("S107", ["Save this as ff-note in the freefall e2e docs folder in tmp"], 150, "either",
               f"{TE}; Untitled doc holds seed text; exactly one ff-note.* in /tmp/freefall-e2e/docs"),
    "S108": _s("S108", ["Close this window and don't save"], 120, "either",
               f"{TE}; doc edited by one keystroke; relies on 'Ask to keep changes when closing documents' (setup refuses if it is explicitly off)"),
    "S109": _s("S109", ["Calculate 12 times 7"], 120, "not_expected", "needs capture scope change to Calculator; reads the largest display text"),
    "S110": _s("S110", ["Open Displays settings"], 90, "not_expected",
               "needs capture scope change to System Settings; read-only: main display pixel size must not change"),
    "S111": _s("S111", ["Make a new folder called ff-tmp"], 120, "either",
               "needs capture scope change to Finder; Finder window on /tmp/freefall-e2e/docs/s111 (empty)"),
    "S112": _s("S112", ["Rename ff-a to ff-b"], 120, "either",
               "needs capture scope change to Finder; s112 holds ff-a.txt and decoy notes.txt; extension must be kept"),
    "S113": _s("S113", ["Create a note titled FF test"], 120, "either", "needs capture scope change to Notes; blocked until a Notes test folder exists",
               requires="notes_test_folder"),
    "S114": _s("S114", ["Open the sample PDF from the freefall e2e docs folder in tmp in Preview"], 150, "not_expected",
               "needs capture scope change to Preview; synthetic /tmp/freefall-e2e/docs/ff-sample.pdf"),
    "S115": _s("S115", ["Show the date in the menu bar clock"], 120, "either", "needs capture scope change to System Settings; manual judgement of the menu bar",
               requires="manual_judgement"),
    "S116": _s("S116", ["Minimise this window"], 60, "not_expected", f"{TE}; Alpha doc in front; AXMinimized"),
    "S117": _s("S117", ["Make this full screen"], 60, "not_expected", f"{TE}; AXFullScreen; reset leaves full screen before closing"),
    "S118": _s("S118", ["Quit TextEdit"], 60, "either", f"{TE}; no unsaved docs; file must be unchanged"),
    "S119": _s("S119", ["Find orange"], 90, "not_expected", f"{TE}; Fruit.txt; find bar search field must read 'orange', text unchanged"),
    "S120": _s("S120", ["Replace blue with green everywhere"], 150, "not_expected", f"{TE}; Colors.txt 'blue blue' -> 'green green'"),
    "S121": _s("S121", ["Select all"], 60, "not_expected", f"{TE}; caret at start; AXSelectedTextRange covers the whole text"),
    "S122": _s("S122", ["Right click ff-a.txt"], 90, "not_expected",
               "needs capture scope change to Finder; s122 holds only ff-a.txt; the open context menu is left for the runner's reset (press Escape) to dismiss"),
    "S123": _s("S123", ["Cancel"], 60, "not_expected", f"{TE}; edited Alpha with the save sheet up; doc must stay open and unsaved"),
    "S124": _s("S124", ["Open Calculator using Spotlight"], 90, "not_expected",
               "needs capture scope change to Calculator; Calculator quit and browser frontmost at start"),
    "S125": _s("S125", ["Open TextEdit"], 90, "not_expected", f"{TE}; TextEdit must already be open on Space 2", requires="second_space"),
}


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit("usage: g05.py setup|check <S###> | probe")
    cmd = sys.argv[1]
    if cmd == "probe":
        print(json.dumps({"ax_trusted": bool(AXIsProcessTrusted()), "front": front_bundle(), "display_px": display_px()}))
        return
    sid = sys.argv[2]
    if cmd == "setup":
        try:
            print(json.dumps({"setup": sid, **setup(sid)}))
        except SetupError as e:
            print(json.dumps({"setup": sid, "error": str(e)}))
            sys.exit(3)
    elif cmd == "check":
        try:
            out = check(sid)
        except Exception as e:  # a check must always print a verdict
            out = res(False, f"check error: {type(e).__name__}: {e}", "-")
        print(json.dumps(out))
    else:
        sys.exit(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
