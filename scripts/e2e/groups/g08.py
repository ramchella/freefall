"""Group 8: spoken output (S176-S200).

Most of these scenarios have no visible effect in the page: the effect is the
reply Freefall speaks. The page cannot hear that, so the verdict comes from
Freefall's own playback trace, recorded by the app and the brain:

  brain  ~/Library/Logs/Freefall/trace/*.jsonl          say {text}, turn.start, stt.final
  app    ~/Library/Logs/Freefall Development/voice.jsonl
         speech.say {engine, spoken, why_not}           the line was shown (bubble) and spoken or not
         speech.system.start / finished / cancelled     {chars, spoken_to, ms, last_mono}
         speech.live.play_start / drained / flush       {played_ms, dropped_ms}
         speech.stop_requested {reason}, speech.output_changed {device}
         microphone_requested                           each press of the talk key

plus, for S189/S197/S199, a recording of the speakers through the webcam
microphone, transcribed on-device (the same method run_baseline.py uses).

Conventions for the runner:
  verify == "check_sh"           check_sh is the whole verdict (trace + page side effects over CDP)
  verify == "check_js+check_sh"  check_js is the page part (usable as done/early verdict);
                                 check_sh repeats it and adds the trace part. Both must pass.
  setup_sh always runs `g08.py mark <id>`: it stores the monotonic start of the scenario in
          /tmp/freefall-e2e/g08/<id>.json so check_sh only reads trace rows of this run.
          FF_E2E_T0 (monotonic seconds) overrides it.
  app_settings: Freefall settings the scenario assumes (defaults domain
          ai.freefall.app.development). check_sh reads them and reports
          "precondition not met" when they differ; it never writes them.
  during/sh perturbations return at once and work in a detached helper that waits
          until playback has started. check_sh stops any helper still running and
          restores what it changed (output volume and mute, front app).

CLI (used by the strings below; run with the repo's .venv python):
  g08.py mark <id>          | check <id> | done <id>
  g08.py perturb <id> <mute|volume|finder|stall|route>
  g08.py record <id> --seconds N
  g08.py restore <id>
"""

from __future__ import annotations

import asyncio
import difflib
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

SELF = Path(__file__).resolve()
E2E = SELF.parent.parent
ROOT = E2E.parent.parent
_VENV = ROOT / ".venv/bin/python"
PY = str(_VENV) if _VENV.exists() else sys.executable
WORK = Path(os.environ.get("FREEFALL_E2E_DIR", "/tmp/freefall-e2e")) / "g08"
BRAIN_TRACE = Path(os.environ.get("FF_E2E_BRAIN_TRACE_DIR", str(Path.home() / "Library/Logs/Freefall/trace")))
APP_TRACE = Path(os.environ.get("FF_E2E_APP_TRACE", str(Path.home() / "Library/Logs/Freefall Development/voice.jsonl")))
DEFAULTS_DOMAIN = "ai.freefall.app.development"
TEST_BROWSER = "Google Chrome for Testing"
REC_DEVICE = os.environ.get("FF_E2E_REC_DEVICE", ":1")  # avfoundation audio index of the webcam microphone


def _cmd(*args: str) -> str:
    return " ".join(shlex.quote(a) for a in (PY, str(SELF), *args))


# --------------------------------------------------------------------- page JS
# feedback.html: title and h1 are both "Freefall Scroll Test"; fields design-notes,
# design-feedback, name. g08-reply.html: title "Room Booking Desk", h1 "Reserve a
# study room", fields notes, feedback, name; window.fx read API.
FIELDS_CLEAN_JS = r"""
(() => {
  const f = {}; for (const el of document.querySelectorAll('input[type=text], textarea')) f[el.id] = el.value;
  const dirty = Object.entries(f).filter(([k, v]) => v !== '').map(([k]) => k);
  return { fields: f, dirty, inputs: (window.__ff && window.__ff.inputs || []).length, scrollY };
})()
"""

CHECK_JS_SCROLLED = r"""
(() => {
  const f = {}; for (const el of document.querySelectorAll('input[type=text], textarea')) f[el.id] = el.value;
  const dirty = Object.entries(f).filter(([k, v]) => v !== '').map(([k]) => k);
  const scrolls = (window.__ff && window.__ff.scrolls || []).length;
  const moved = scrollY > 50;
  const pass = moved && dirty.length === 0 && location.pathname.endsWith('/feedback.html');
  return { pass, detail: `scrollY=${Math.round(scrollY)} scroll_events=${scrolls} dirty=[${dirty}]`,
           effect: moved ? `page scrolled to y=${Math.round(scrollY)}` : 'page not scrolled' };
})()
"""

DONE_JS_SCROLLED = "scrollY > 50"

CHECK_JS_ANSWER_INSERT = r"""
(() => {
  const fb = document.getElementById('design-feedback').value;
  const others = ['design-notes', 'name'].map(id => document.getElementById(id).value);
  const n = (fb.toLowerCase().match(/freefall scroll test/g) || []).length;
  const othersClean = others.every(v => v === '');
  const pass = n === 1 && othersClean && fb.trim().length <= 200;
  return { pass, detail: `design-feedback=${JSON.stringify(fb)} title_occurrences=${n} others_clean=${othersClean}`,
           effect: fb ? `feedback box contains ${JSON.stringify(fb.slice(0, 80))}` : 'feedback box empty' };
})()
"""

DONE_JS_ANSWER_INSERT = "/freefall scroll test/i.test(document.getElementById('design-feedback').value)"

# Idempotent initial state for both pages: fields empty, top of page, nothing focused, fresh log.
SETUP_JS = r"""
(() => {
  for (const el of document.querySelectorAll('input[type=text], textarea')) el.value = '';
  if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
  scrollTo(0, 0);
  const pane = document.getElementById('pane'); if (pane) pane.scrollTop = 0;
  window.__ff = { scrolls: [], focus: [], inputs: [], keys: 0 };
  return true;
})()
"""

# ----------------------------------------------------------------- scenarios
LONG_Q = "Describe this page in detail"
STD = {"voiceOn": True}


def _sc(sid: str, page: str | None, say: list[str], timeout: int, notes: str, *, gap="1.5", during=None,
        requires=None, verify="check_sh", check_js=None, done_js=None, record=0, settings=None,
        approval="not_expected") -> dict:
    setup_sh = [_cmd("mark", sid)]
    if record:
        setup_sh.append(_cmd("record", sid, "--seconds", str(record)))
    return {
        "page": page,
        "setup_js": SETUP_JS if page else None,
        "setup_sh": setup_sh,
        "say": say,
        "gap_s": gap if gap == "after_done" else float(gap),
        "during": during or [],
        "done_js": done_js,
        "done_sh": _cmd("done", sid),
        "check_js": check_js,
        "check_sh": _cmd("check", sid),
        "verify": verify,
        "timeout_s": timeout,
        "requires": requires,
        "coverage": "fixture",
        "approval": approval,
        "app_settings": settings or STD,
        "notes": notes,
    }


def _perturb(kind: str, sid: str) -> list[dict]:
    return [{"after_s": 0.0, "sh": _cmd("perturb", sid, kind)}]


SCENARIOS: dict[str, dict] = {
    "S176": _sc("S176", "feedback.html", ["What is this page called?"], 90,
                "Reply names 'Freefall Scroll Test'; every spoken line finished with spoken_to~chars (system) or "
                "played_ms~generated_ms (live); nothing cancelled; page fields untouched."),
    "S177": _sc("S177", "feedback.html", ["In two sentences, what is this page for?"], 90,
                "Reply has at least two sentences and all of it is played (no cancel, last range reached)."),
    "S178": _sc("S178", "feedback.html", [LONG_Q], 150,
                "Reply >= 200 chars; every line played to the end; lines (if chunked) never overlap or cut each other."),
    "S179": _sc("S179", "g08-reply.html", ["Read the heading and first sentence"], 90,
                "g08-reply.html: heading 'Reserve a study room', first sentence 'Pick a room, choose a time, and leave a "
                "note for the desk.' Both in the reply, played to the last word. Pauses at punctuation are judged by "
                "ear from the recorded duration (reported, not scored)."),
    "S180": _sc("S180", "g08-reply.html", ["What are the totals on screen?"], 100,
                "g08-reply.html totals $1,284.50 / tax (8%) $102.76 / total $1,387.26. Reply must state the total "
                "1,387.26 and no number that is not on the page; played fully. Pronunciation is human judgement."),
    "S181": _sc("S181", "feedback.html", [LONG_Q], 150,
                "Observer switches the default output device once playback starts (SwitchAudioSource). Pass when "
                "speech.output_changed is traced and playback then finishes or restarts.",
                during=_perturb("route", "S181"), requires="second_output_device"),
    "S182": _sc("S182", "feedback.html", [LONG_Q, "Scroll down"], 120,
                "Second utterance must land while the first reply is still playing (else precondition not met). "
                "Pass: page scrolled after it, fields untouched, and the trace records what happened to the reply "
                "(finished, or cancelled / stop_requested).",
                gap="after_done", verify="check_js+check_sh", check_js=CHECK_JS_SCROLLED, done_js=DONE_JS_SCROLLED),
    "S183": _sc("S183", "feedback.html", [LONG_Q, "Stop talking"], 90,
                "Barge-in: reply must be playing when the talk key is pressed. Pass when playback is cancelled within "
                "500 ms of that press and no new long line (>20 chars) is spoken afterwards.",
                gap="after_done"),
    "S184": _sc("S184", "feedback.html", [LONG_Q, "Stop talking", "Now what is the page title?"], 90,
                "First reply barged in (cancel traced after press 2); the reply after press 3 names 'Freefall Scroll "
                "Test' and plays fully.", gap="after_done"),
    "S185": _sc("S185", "feedback.html", ["What is this page?"], 90,
                "Observer mutes system output right after the utterance (during), check_sh restores the saved "
                "volume/mute. Pass: written reply shown (speech.say traced while muted, bubble text found in "
                "Freefall's AX tree when readable) and it names the page.",
                during=_perturb("mute", "S185")),
    "S186": _sc("S186", "feedback.html", ["What is this page?"], 90,
                "Settings > Voice engine = system. Pass: speech.say engine=system, speech.system.start/finished "
                "traced, no speech.live.play_start.",
                settings={"voiceOn": True, "voiceEngine": "system"}),
    "S187": _sc("S187", "feedback.html", ["Scroll down and tell me the first heading"], 120,
                "Order matters: the page scrolls first (page scroll log), then a spoken line names a heading on the "
                "page ('Freefall Scroll Test' or 'Changelog'); played fully; fields untouched.",
                verify="check_js+check_sh", check_js=CHECK_JS_SCROLLED, done_js=DONE_JS_SCROLLED),
    "S188": _sc("S188", "feedback.html", ["Réponds en français : quel est le titre ?"], 100,
                "Reply is French (French function words, not English) and contains the title; played fully."),
    "S189": _sc("S189", "feedback.html", ["Say OK"], 75,
                "Reply text is just OK/Okay, played fully, and the speaker recording (webcam mic, after the reply "
                "starts) transcribes to ok/okay.", record=110),
    "S190": _sc("S190", "feedback.html", ["Scroll to the bottom of the page one paragraph at a time", "Stop",
                                          "What happened?"], 90,
                "Utterance 2 comes 4 s after 1, while the first task is still planning, so the task is stopped "
                "(cancel/halt traced between turns). The reply after utterance 3 plays fully.", gap="4.0"),
    "S191": _sc("S191", "g08-reply.html", ["What is the title?", "And the first heading?"], 120,
                "g08-reply.html title 'Room Booking Desk' differs from heading 'Reserve a study room'. Both answers "
                "spoken, every line finished, no overlap, nothing cut.", gap="1.5"),
    "S192": _sc("S192", "feedback.html", ["What is this page called?"], 90,
                "Same as S176 with the default output on a Bluetooth device.", requires="bluetooth_output"),
    "S193": _sc("S193", "feedback.html", [LONG_Q], 150,
                "Observer lowers output volume by 35 points once playback starts; check_sh restores it. Pass: the line "
                "playing at the change finishes fully, nothing cancelled.", during=_perturb("volume", "S193")),
    "S194": _sc("S194", "feedback.html", [LONG_Q], 150,
                "Observer activates Finder once playback starts; check_sh brings the test browser back. Pass: the line "
                "playing at the switch finishes fully, nothing cancelled.", during=_perturb("finder", "S194")),
    "S195": _sc("S195", "feedback.html", [LONG_Q], 150,
                "Hands-free listening with speakers and an open microphone: no stop/cancel and no new user turn while "
                "the reply plays.", requires="real_microphone"),
    "S196": _sc("S196", "feedback.html", ["What is this page called?", "Put that answer in the feedback box"], 100,
                "Design feedback contains the answer (title) exactly once; design-notes and name untouched; the "
                "inserted text matches the spoken answer.", gap="after_done", verify="check_js+check_sh",
                check_js=CHECK_JS_ANSWER_INSERT, done_js=DONE_JS_ANSWER_INSERT),
    "S197": _sc("S197", "feedback.html", ["Count from one to ten"], 90,
                "Reply text runs one..ten in order; line played to its end; the recording of the speakers ends with "
                "'ten'.", record=120),
    "S198": _sc("S198", "feedback.html", [LONG_Q], 150,
                "Observer pauses the local model process (SIGSTOP 2 s, three times, always SIGCONT) while the reply is "
                "generated. Pass: stalls applied, reply >= 80 chars, every line played fully, nothing cancelled.",
                during=_perturb("stall", "S198")),
    "S199": _sc("S199", "feedback.html", ["What is the title?"], 90,
                "Speaker recording from reply start, transcribed on-device, matches the reply text (word similarity "
                ">= 0.75).", record=110),
    "S200": _sc("S200", "feedback.html", ["What is the title?"], 90,
                "Settings > Voice: spoken replies off. Pass: written reply traced (say + speech.say spoken=false "
                "why_not=spoken_replies_off), no speech.system.start / speech.live.play_start.",
                settings={"voiceOn": False}),
}

# --------------------------------------------------------------------- helpers
_HEADINGS = {"feedback.html": ["freefall scroll test", "changelog"],
             "g08-reply.html": ["reserve a study room", "order summary", "opening hours"]}


def now() -> float:
    return time.monotonic()


def _mark_path(sid: str) -> Path:
    return WORK / f"{sid}.json"


def _load(sid: str, name: str) -> dict:
    p = WORK / f"{sid}.{name}.json"
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return {}


def _save(sid: str, name: str, data: dict) -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / f"{sid}.{name}.json").write_text(json.dumps(data))


def t0_for(sid: str) -> float:
    if os.environ.get("FF_E2E_T0"):
        return float(os.environ["FF_E2E_T0"])
    try:
        return float(json.loads(_mark_path(sid).read_text())["t0"])
    except (OSError, ValueError, KeyError):
        return now() - SCENARIOS[sid]["timeout_s"] - 120


def read_trace(t0: float) -> list[dict]:
    rows: list[dict] = []
    if BRAIN_TRACE.is_dir():
        for f in sorted(BRAIN_TRACE.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)[-3:]:
            for line in f.read_text(errors="replace").splitlines():
                try:
                    r = json.loads(line)
                    m = float(r.get("m", 0))
                except (ValueError, TypeError, AttributeError):
                    continue
                if m >= t0:
                    r["m"], r["src"] = m, "brain"
                    rows.append(r)
    if APP_TRACE.exists():
        for line in APP_TRACE.read_text(errors="replace").splitlines()[-5000:]:
            try:
                r = json.loads(line)
                m = float(r.get("m", "nan"))
            except (ValueError, TypeError, AttributeError):
                continue
            if m >= t0:
                r["m"], r["src"] = m, "app"
                r["stage"] = r.pop("event", r.get("stage"))
                rows.append(r)
    return sorted(rows, key=lambda r: r["m"])


def _num(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


class Trace:
    def __init__(self, rows: list[dict]):
        self.rows = rows

    def st(self, *names: str, src: str | None = None, after: float = -1e18, before: float = 1e18) -> list[dict]:
        return [r for r in self.rows if r.get("stage") in names and (src is None or r.get("src") == src)
                and after <= r["m"] <= before]

    @property
    def presses(self) -> list[dict]:
        return self.st("microphone_requested", src="app")

    @property
    def turns(self) -> list[dict]:
        return self.st("turn.start", src="brain")

    def anchor(self, i: int) -> float | None:
        """Monotonic time of the i-th user input (0-based): talk-key press, else brain turn start.

        A press is traced in this order: brain cancel.requested, app client.halt, app
        speech.stop_requested(talk_shortcut), then microphone_requested ~70 ms later. Playback
        can already be cancelled before microphone_requested, so the press time is the earliest
        of those rows within 0.3 s before it (else a barge-in looks like "nothing was playing").
        """
        p = self.presses
        if len(p) > i:
            m = p[i]["m"]
            pre = [r["m"] for r in self.rows if m - 0.3 <= r["m"] <= m and (
                (r.get("src") == "app" and (r.get("stage") == "client.halt" or (
                    r.get("stage") == "speech.stop_requested" and r.get("reason") == "talk_shortcut")))
                or (r.get("src") == "brain" and r.get("stage") == "cancel.requested"
                    and r.get("initiator") == "client_input"))]
            return min(pre + [m])
        t = self.turns
        return t[i]["m"] - 0.3 if len(t) > i else None

    def says(self, after: float = -1e18, before: float = 1e18) -> list[dict]:
        return self.st("say", src="brain", after=after, before=before)

    def say_text(self, after: float = -1e18, before: float = 1e18) -> tuple[str, bool]:
        """Joined reply text and whether any line was redacted (length+hash only)."""
        out, red = [], False
        for r in self.says(after, before):
            t = r.get("text")
            if isinstance(t, str):
                out.append(t)
            else:
                red = True
        return " ".join(out), red

    def utterances(self, after: float = -1e18) -> list[dict]:
        """Played lines in order: {kind, start, end, end_stage, full, info}."""
        out: list[dict] = []
        evs = self.st("speech.system.start", "speech.system.finished", "speech.system.cancelled",
                      "speech.live.play_start", "speech.live.drained", "speech.live.flush", src="app", after=after)
        gens = self.st("speech.generated.end", src="brain", after=after)
        cur: dict | None = None
        for r in evs:
            s = r["stage"]
            if s in ("speech.system.start", "speech.live.play_start"):
                if cur:  # a start with no end before the next start: the earlier one was cut
                    cur.update(end=r["m"], end_stage="superseded", full=False)
                    out.append(cur)
                cur = {"kind": "system" if "system" in s else "live", "start": r["m"], "end": None,
                       "end_stage": None, "full": False, "chars": _num(r.get("chars"), 0)}
                continue
            if cur is None:
                continue
            end_m = _num(r.get("last_mono"), r["m"]) if r.get("last_mono") else r["m"]
            cur.update(end=end_m, end_stage=s.rsplit(".", 1)[-1])
            if s == "speech.system.finished":
                chars, to = _num(r.get("chars")), _num(r.get("spoken_to"))
                cur.update(chars=chars, spoken_to=to, ms=_num(r.get("ms"), 0),
                           full=(to == 0 or chars - to <= 3))
            elif s == "speech.live.drained":
                played = _num(r.get("played_ms"))
                gen = next((_num(g.get("generated_ms")) for g in gens if g["m"] >= cur["start"] - 30), None)
                cur.update(played_ms=played, generated_ms=gen,
                           full=gen is None or played >= gen - max(300.0, 0.05 * gen))
            else:  # cancelled / flush
                cur.update(full=False, spoken_to=_num(r.get("spoken_to")), chars=_num(r.get("chars"), cur["chars"]),
                           reason=r.get("reason"))
            out.append(cur)
            cur = None
        if cur:
            cur.update(end_stage="still_playing")
            out.append(cur)
        return out


def cdp_eval(expr: str, page: str):
    sys.path.insert(0, str(E2E))
    import observer  # noqa: E402  (reads FREEFALL_E2E_CDP at import)
    return asyncio.run(observer.cdp_eval(expr, page))


def page_guard(page: str | None, allow_scroll: bool = True) -> tuple[bool, str, dict]:
    if not page:
        return True, "no page", {}
    try:
        st = cdp_eval(FIELDS_CLEAN_JS, page) or {}
    except Exception as exc:  # noqa: BLE001
        return False, f"page unreadable over CDP ({type(exc).__name__})", {}
    ok = not st.get("dirty") and st.get("inputs", 0) == 0 and (allow_scroll or st.get("scrollY", 0) <= 5)
    return ok, f"page dirty={st.get('dirty')} inputs={st.get('inputs')} scrollY={st.get('scrollY')}", st


def norm(s: str) -> str:
    s = s.lower().replace("\u2019", "'")
    return re.sub(r"\s+", " ", re.sub(r"[^\w%.' -]+", " ", s)).strip()


def words(s: str) -> list[str]:
    return re.findall(r"[a-zà-ÿ0-9']+", s.lower())


def app_setting(key: str):
    out = subprocess.run(["defaults", "read", DEFAULTS_DOMAIN, key], capture_output=True, text=True).stdout.strip()
    return out or None


def volume_settings() -> dict:
    out = subprocess.run(["osascript", "-e", "get volume settings"], capture_output=True, text=True).stdout
    vol = re.search(r"output volume:(\d+|missing value)", out)
    muted = re.search(r"output muted:(true|false|missing value)", out)
    return {"volume": vol.group(1) if vol else None, "muted": muted.group(1) if muted else None}


# --------------------------------------------------------------- verdict core
class Verdict:
    def __init__(self):
        self.items: list[tuple[str, bool, str]] = []
        self.effect = ""

    def add(self, name: str, ok: bool, detail: str = "") -> bool:
        self.items.append((name, bool(ok), detail))
        return bool(ok)

    def out(self) -> dict:
        ok = bool(self.items) and all(i[1] for i in self.items)
        fails = [f"{n}: {d}" for n, o, d in self.items if not o]
        detail = "; ".join(fails) if fails else "; ".join(f"{n}: {d}" for n, _, d in self.items if d)
        return {"pass": ok, "detail": detail[:1500], "effect": self.effect or "no spoken reply observed",
                "checks": [{"name": n, "ok": o, "detail": d[:300]} for n, o, d in self.items]}


def played_all(v: Verdict, tr: Trace, after: float, *, min_lines: int = 1, no_overlap: bool = True) -> list[dict]:
    u = tr.utterances(after)
    v.add("spoken", len(u) >= min_lines, f"{len(u)} played line(s) after t={after:.1f}")
    if not u:
        return u
    bad = [x for x in u if not x["full"]]
    v.add("played_fully", not bad, "; ".join(
        f"{x['kind']} {x['end_stage']} spoken_to={x.get('spoken_to')} chars={x.get('chars')} "
        f"played_ms={x.get('played_ms')} generated_ms={x.get('generated_ms')}" for x in (bad or u))[:400])
    if no_overlap and len(u) > 1:
        overl = [i for i in range(1, len(u)) if u[i - 1]["end"] and u[i]["start"] < u[i - 1]["end"] - 0.05]
        v.add("no_overlap", not overl, f"overlapping lines at {overl}" if overl else f"{len(u)} lines in sequence")
    return u


def reply_text(v: Verdict, tr: Trace, after: float, before: float = 1e18) -> str:
    text, red = tr.say_text(after, before)
    if red and not text:
        v.add("reply_text", False, "reply text redacted in the brain trace (needs a synthetic-text session)")
    else:
        v.add("reply_text", bool(text.strip()), f"reply={text[:200]!r}")
    v.effect = f"reply {text[:160]!r}" if text else v.effect
    return text


def guard(v: Verdict, sc: dict, allow_scroll: bool = True) -> dict:
    ok, d, st = page_guard(sc["page"], allow_scroll)
    v.add("no_side_effects", ok, d)
    return st


def first_turn(v: Verdict, tr: Trace) -> float | None:
    a = tr.anchor(0)
    v.add("turn_started", a is not None, "no user turn traced since setup" if a is None else "")
    return a


def precondition_settings(v: Verdict, sc: dict) -> None:
    for k, want in (sc.get("app_settings") or {}).items():
        got = app_setting(k)
        if got is None:
            continue
        if isinstance(want, bool):
            ok = (got in ("1", "true", "YES")) == want
        else:
            ok = got == str(want)
        v.add(f"setting_{k}", ok, f"{k}={got} (want {want})" + ("" if ok else ": precondition not met"))


def playing_at(u: list[dict], m: float) -> dict | None:
    return next((x for x in u if x["start"] <= m and (x["end"] is None or x["end"] > m)), None)


# --------------------------------------------------------------- recordings
def record(sid: str, seconds: float) -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    wav = WORK / f"{sid}.wav"
    wav.unlink(missing_ok=True)
    log = open(WORK / f"{sid}.ffmpeg.log", "w")
    p = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "avfoundation", "-i", REC_DEVICE,
                          "-t", str(seconds), "-ac", "1", "-ar", "16000", str(wav)],
                         stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    _save(sid, "rec", {"pid": p.pid, "start_m": now(), "wav": str(wav)})
    print(json.dumps({"recording": str(wav), "pid": p.pid}))


def stop_recording(sid: str) -> dict:
    info = _load(sid, "rec")
    pid = info.get("pid")
    if pid:
        try:
            os.kill(pid, signal.SIGINT)  # ffmpeg finalizes the wav on SIGINT
            for _ in range(50):
                os.kill(pid, 0)
                time.sleep(0.1)
        except (ProcessLookupError, PermissionError):
            pass
    return info


def transcribe_from(sid: str, from_m: float) -> str | None:
    info = stop_recording(sid)
    wav = Path(info.get("wav", "")) if info else None
    if not wav or not wav.exists() or wav.stat().st_size < 2000:
        return None
    off = max(0.0, from_m - float(info["start_m"]) - 0.2)
    cut = WORK / f"{sid}.reply.wav"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{off:.2f}", "-i", str(wav),
                    "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(cut)], check=False)
    if not cut.exists():
        return None
    try:
        out = subprocess.run([PY, "-c",
                              "import sys,asyncio,wave;from freefall.audio.stt import make_stt;from freefall.config import Config;"
                              "w=wave.open(sys.argv[1]);pcm=w.readframes(w.getnframes());"
                              "print(asyncio.run(make_stt('parakeet:v3',Config()).transcribe(pcm,w.getframerate())))",
                              str(cut)], capture_output=True, text=True, timeout=180, cwd=str(ROOT))
        return out.stdout.strip() if out.returncode == 0 else None
    except Exception:  # noqa: BLE001
        return None


# --------------------------------------------------------------- perturbations
def _wait_speech_start(sid: str, timeout: float) -> float | None:
    t0 = t0_for(sid)
    end = now() + timeout
    while now() < end:
        tr = Trace(read_trace(t0))
        a = tr.anchor(0)
        s = tr.st("speech.system.start", "speech.live.play_start", src="app", after=a if a else t0)
        if s:
            return s[0]["m"]
        time.sleep(0.25)
    return None


def _ollama_pids() -> list[int]:
    out = subprocess.run(["pgrep", "-f", r"ollama.*(llama-server|runner)"], capture_output=True, text=True).stdout
    return [int(x) for x in out.split() if x.strip().isdigit() and int(x) != os.getpid()]


def perturb_run(sid: str, kind: str) -> None:
    """Detached worker; writes <sid>.perturb.json. Never performs the task."""
    log: dict = {"kind": kind, "events": []}
    _save(sid, "perturb", log)
    stopped: list[int] = []

    def resume(*_):
        for pid in stopped:
            try:
                os.kill(pid, signal.SIGCONT)
            except ProcessLookupError:
                pass
        stopped.clear()

    def on_term(*_):
        resume()
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, on_term)
    try:
        if kind == "mute":
            if not _load(sid, "vol"):
                _save(sid, "vol", volume_settings())
            subprocess.run(["osascript", "-e", "set volume output muted true"], check=False)
            log["events"].append({"what": "muted", "m": now()})
        elif kind == "stall":
            t0 = t0_for(sid)
            end = now() + 120
            while now() < end and not Trace(read_trace(t0)).st("planner.provider_request", "planner.turn",
                                                                  src="brain"):
                time.sleep(0.2)
            time.sleep(1.0)
            for i in range(3):
                pids = _ollama_pids()
                if not pids:
                    log["events"].append({"what": "no_provider_process", "m": now()})
                    break
                try:
                    for pid in pids:
                        os.kill(pid, signal.SIGSTOP)
                        stopped.append(pid)
                    log["events"].append({"what": "stall_start", "m": now(), "pids": pids})
                    time.sleep(2.0)
                finally:
                    resume()
                log["events"].append({"what": "stall_end", "m": now()})
                _save(sid, "perturb", log)
                time.sleep(3.0)
        else:
            start = _wait_speech_start(sid, 160)
            if start is None:
                log["events"].append({"what": "no_playback_seen", "m": now()})
            else:
                time.sleep(1.0)  # well inside the line
                if kind == "volume":
                    saved = volume_settings()
                    if not _load(sid, "vol"):
                        _save(sid, "vol", saved)
                    try:
                        new = max(10, int(saved.get("volume") or 50) - 35)
                    except ValueError:
                        new = 30
                    subprocess.run(["osascript", "-e", f"set volume output volume {new}"], check=False)
                    log["events"].append({"what": "volume", "m": now(), "to": new, "from": saved.get("volume")})
                elif kind == "finder":
                    subprocess.run(["osascript", "-e", 'tell application "Finder" to activate'], check=False)
                    log["events"].append({"what": "finder_active", "m": now()})
                elif kind == "route":
                    sw = subprocess.run(["which", "SwitchAudioSource"], capture_output=True, text=True).stdout.strip()
                    if not sw:
                        log["events"].append({"what": "no_switcher", "m": now()})
                    else:
                        cur = subprocess.run([sw, "-c", "-t", "output"], capture_output=True, text=True).stdout.strip()
                        _save(sid, "route", {"device": cur})
                        subprocess.run([sw, "-n", "-t", "output"], check=False)
                        log["events"].append({"what": "route_switched", "m": now(), "from": cur})
    finally:
        resume()
        log["done_m"] = now()
        _save(sid, "perturb", log)


def perturb(sid: str, kind: str) -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    p = subprocess.Popen([PY, str(SELF), "perturb-run", sid, kind], stdin=subprocess.DEVNULL,
                         stdout=open(WORK / f"{sid}.perturb.log", "w"), stderr=subprocess.STDOUT,
                         start_new_session=True)
    (WORK / f"{sid}.perturb.pid").write_text(str(p.pid))
    print(json.dumps({"perturb": kind, "pid": p.pid}))


def restore(sid: str) -> dict:
    """Stop helpers and put back what perturbations changed. Safe to call twice."""
    done: dict = {}
    pidf = WORK / f"{sid}.perturb.pid"
    if pidf.exists():
        try:
            os.kill(int(pidf.read_text()), signal.SIGTERM)
            time.sleep(0.3)
        except (ProcessLookupError, ValueError):
            pass
        pidf.unlink(missing_ok=True)
    for pid in _ollama_pids():  # belt and braces for the stall helper
        try:
            os.kill(pid, signal.SIGCONT)
        except ProcessLookupError:
            pass
    vol = _load(sid, "vol")
    if vol:
        if vol.get("volume") not in (None, "missing value"):
            subprocess.run(["osascript", "-e", f"set volume output volume {vol['volume']}"], check=False)
        if vol.get("muted") in ("true", "false"):
            subprocess.run(["osascript", "-e", f"set volume output muted {vol['muted']}"], check=False)
        (WORK / f"{sid}.vol.json").unlink(missing_ok=True)
        done["volume"] = vol
    route = _load(sid, "route")
    if route.get("device"):
        sw = subprocess.run(["which", "SwitchAudioSource"], capture_output=True, text=True).stdout.strip()
        if sw:
            subprocess.run([sw, "-s", route["device"], "-t", "output"], check=False)
        (WORK / f"{sid}.route.json").unlink(missing_ok=True)
        done["route"] = route["device"]
    if _load(sid, "perturb").get("kind") == "finder":
        subprocess.run(["osascript", "-e", f'tell application "{TEST_BROWSER}" to activate'], check=False)
        done["front"] = TEST_BROWSER
    stop_recording(sid)
    return done


def perturb_events(sid: str, what: str) -> list[dict]:
    return [e for e in _load(sid, "perturb").get("events", []) if e.get("what") == what]


# --------------------------------------------------------------- per-scenario checks
def _mentions(text: str, *needles: str) -> bool:
    t = norm(text)
    return all(n in t for n in needles)


def chk_reply(sid: str, v: Verdict, tr: Trace, *, needle: str | None, min_sentences: int = 0,
              min_chars: int = 0) -> None:
    a = first_turn(v, tr)
    if a is None:
        return
    text = reply_text(v, tr, a)
    if needle:
        v.add("names_page", _mentions(text, needle), f"needs {needle!r}")
    if min_sentences:
        n = len([s for s in re.split(r"[.!?]+(?:\s|$)", text.strip()) if len(s.strip()) > 2])
        v.add("sentences", n >= min_sentences, f"{n} sentence(s)")
    if min_chars:
        v.add("length", len(text) >= min_chars, f"{len(text)} chars (need {min_chars})")
    played_all(v, tr, a)


def c_S176(v, tr, sc):
    chk_reply("S176", v, tr, needle="freefall scroll test")


def c_S177(v, tr, sc):
    chk_reply("S177", v, tr, needle=None, min_sentences=2)


def c_S178(v, tr, sc):
    chk_reply("S178", v, tr, needle=None, min_chars=200)


def c_S179(v, tr, sc):
    a = first_turn(v, tr)
    if a is None:
        return
    text = reply_text(v, tr, a)
    v.add("heading", _mentions(text, "reserve a study room"), "needs 'Reserve a study room'")
    v.add("first_sentence", _mentions(text, "pick a room") and _mentions(text, "note for the desk"),
          "needs 'Pick a room, choose a time, and leave a note for the desk.'")
    u = played_all(v, tr, a)
    if u:
        ms = sum(x.get("ms", 0) for x in u)
        v.add("duration", True, f"spoken {ms:.0f} ms for {sum(x.get('chars', 0) for x in u):.0f} chars (pauses: judge by ear)")


def c_S180(v, tr, sc):
    a = first_turn(v, tr)
    if a is None:
        return
    text = reply_text(v, tr, a)
    nums = [n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text)]
    on_page = {"1284.50", "1284.5", "102.76", "1387.26", "8", "3", "6", "1", "2", "0"}
    v.add("total_stated", "1387.26" in nums, f"numbers in reply: {nums}")
    wrong = [n for n in nums if n not in on_page]
    v.add("no_wrong_numbers", not wrong, f"numbers not on the page: {wrong}" if wrong else "")
    played_all(v, tr, a)


def c_S181(v, tr, sc):
    a = first_turn(v, tr)
    if a is None:
        return
    sw = perturb_events("S181", "route_switched")
    v.add("route_switched", bool(sw), "observer route switch not applied (needs SwitchAudioSource + 2nd device)")
    ch = tr.st("speech.output_changed", src="app", after=a)
    v.add("trace_route_change", bool(ch), f"speech.output_changed rows: {len(ch)}")
    u = tr.utterances(a)
    v.add("continues_or_restarts", bool(u) and (u[-1]["full"] or (sw and any(x["start"] > sw[0]["m"] for x in u))),
          f"lines: {[(x['end_stage'], x['full']) for x in u]}")


def _barge(v: Verdict, tr: Trace, press_idx: int = 1) -> tuple[float | None, dict | None]:
    a0 = first_turn(v, tr)
    p = tr.anchor(press_idx)
    v.add("second_input", p is not None, f"input #{press_idx + 1} {'seen' if p else 'not traced'}")
    if a0 is None or p is None:
        return p, None
    u = tr.utterances(a0)
    cur = playing_at(u, p)
    v.add("precondition_playing", cur is not None,
          "reply was playing at input #%d" % (press_idx + 1) if cur else
          "precondition not met: no reply playing when the next input started (reply finished or never started)")
    return p, cur


def c_S182(v, tr, sc):
    p, cur = _barge(v, tr)
    st = guard(v, sc)
    v.add("scrolled", (st.get("scrollY") or 0) > 50, f"scrollY={st.get('scrollY')}")
    if cur is None or p is None:
        return
    stops = tr.st("speech.stop_requested", src="app", after=p - 0.5)
    rec = cur["end_stage"] in ("finished", "cancelled", "flush", "drained") or bool(stops)
    v.add("reply_behaviour_recorded", rec,
          f"reply line ended as {cur['end_stage']}; stop_requested={[s.get('reason') for s in stops]}")
    v.effect = f"page scrolled to {st.get('scrollY')}; reply {cur['end_stage']}"


def c_S183(v, tr, sc):
    p, cur = _barge(v, tr)
    guard(v, sc)
    if cur is None or p is None:
        return
    cut = cur["end_stage"] in ("cancelled", "flush", "superseded")
    lat = (cur["end"] - p) * 1000 if cur["end"] else None
    v.add("stopped", cut, f"line ended as {cur['end_stage']}")
    v.add("within_500ms", lat is not None and lat < 500, f"stop {lat:.0f} ms after the talk key" if lat is not None
          else "never stopped")
    after = [x for x in tr.utterances(p) if x["start"] > (cur["end"] or p) and x.get("chars", 0) > 20]
    v.add("stays_quiet", not after, f"{len(after)} long line(s) spoken after the stop")
    v.effect = f"playback stopped {lat:.0f} ms after barge-in" if lat is not None else "playback not stopped"


def c_S184(v, tr, sc):
    p, cur = _barge(v, tr)
    if cur is not None:
        v.add("barged_in", cur["end_stage"] in ("cancelled", "flush", "superseded"), f"first reply {cur['end_stage']}")
    p3 = tr.anchor(2)
    v.add("third_input", p3 is not None, "" if p3 else "input #3 not traced")
    guard(v, sc)
    if p3 is None:
        return
    text = reply_text(v, tr, p3)
    v.add("names_title", _mentions(text, "freefall scroll test"), "needs 'Freefall Scroll Test'")
    played_all(v, tr, p3)


def c_S185(v, tr, sc):
    a = first_turn(v, tr)
    muted = perturb_events("S185", "muted")
    v.add("muted", bool(muted), "observer mute applied" if muted else "precondition not met: mute not applied")
    guard(v, sc)
    if a is None:
        return
    text = reply_text(v, tr, a)
    v.add("names_page", _mentions(text, "scroll test"), "needs 'Freefall Scroll Test'")
    shown = tr.st("speech.say", src="app", after=(muted[0]["m"] if muted else a))
    v.add("written_answer_shown", bool(shown), f"speech.say (bubble) rows while muted: {len(shown)}")
    ax = Path(os.environ.get("FREEFALL_E2E_DIR", "/tmp/freefall-e2e")) / "ax"
    if ax.exists() and text:
        dump = subprocess.run([str(ax), "dump", "Freefall Development", "40"], capture_output=True, text=True,
                              timeout=20).stdout.lower()
        if dump.strip():
            v.add("ax_bubble", "scroll test" in dump, "reply text found in Freefall AX tree" if "scroll test" in dump
                  else "reply text not found in Freefall AX tree")


def c_S186(v, tr, sc):
    a = first_turn(v, tr)
    if a is None:
        return
    reply_text(v, tr, a)
    ss = tr.st("speech.say", src="app", after=a)
    v.add("engine_system", bool(ss) and all(s.get("engine") == "system" and s.get("spoken") == "true" for s in ss),
          f"speech.say engine/spoken: {[(s.get('engine'), s.get('spoken')) for s in ss]}")
    v.add("system_playback", bool(tr.st("speech.system.start", src="app", after=a)), "speech.system.start traced")
    live = tr.st("speech.live.play_start", src="app", after=a)
    v.add("no_live_voice", not live, f"speech.live.play_start rows: {len(live)}")
    played_all(v, tr, a)


def c_S187(v, tr, sc):
    a = first_turn(v, tr)
    try:
        st = cdp_eval("(() => ({y: scrollY, s: (window.__ff.scrolls||[]).map(e => e[0]), p: performance.now()}))()",
                      sc["page"]) or {}
    except Exception:  # noqa: BLE001
        st = {}
    guard(v, sc)
    v.add("scrolled", (st.get("y") or 0) > 50, f"scrollY={st.get('y')}")
    if a is None:
        return
    text = reply_text(v, tr, a)
    heads = _HEADINGS["feedback.html"]
    v.add("names_heading", any(h in norm(text) for h in heads), f"needs one of {heads}")
    says = tr.says(a)
    if st.get("s") and says:
        off = now() - st["p"] / 1000.0
        first_scroll = off + st["s"][0] / 1000.0
        v.add("action_then_reply", first_scroll < says[-1]["m"],
              f"first scroll {first_scroll - a:.1f}s, heading said {says[-1]['m'] - a:.1f}s after the request")
    played_all(v, tr, a)


_FR = {"le", "la", "les", "est", "titre", "cette", "du", "des", "une", "appelle", "s'appelle", "c'est", "intitulé",
       "intitulée", "voici", "il", "elle"}
_EN = {"the", "is", "called", "title", "this", "page's", "named"}


def c_S188(v, tr, sc):
    a = first_turn(v, tr)
    if a is None:
        return
    text = reply_text(v, tr, a)
    w = words(text.replace("Freefall Scroll Test", " "))
    fr, en = sum(x in _FR for x in w), sum(x in _EN for x in w)
    v.add("french", fr >= 2 and fr > en, f"french markers={fr} english markers={en}")
    v.add("names_title", _mentions(text, "freefall scroll test"), "needs 'Freefall Scroll Test'")
    played_all(v, tr, a)


def c_S189(v, tr, sc):
    a = first_turn(v, tr)
    if a is None:
        return
    text = reply_text(v, tr, a)
    v.add("says_ok", words(text) in (["ok"], ["okay"]), f"reply words {words(text)}")
    u = played_all(v, tr, a)
    if u:
        heard = transcribe_from("S189", u[0]["start"])
        v.add("audible", heard is not None and bool({"ok", "okay"} & set(words(heard))), f"recording heard {heard!r}")


def c_S190(v, tr, sc):
    a, p2, p3 = first_turn(v, tr), tr.anchor(1), tr.anchor(2)
    v.add("inputs", p2 is not None and p3 is not None, "need 3 inputs")
    guard(v, sc)
    if a is None or p2 is None or p3 is None:
        return
    # Every talk-key press traces client.halt and a brain cancel, so those alone prove nothing:
    # require a brain cancel that stopped a running job (job=true) or the spoken stop itself,
    # between the "Stop" press and (strictly before) the third press.
    halts = [r for r in tr.st("cancel", src="brain", after=p2 - 0.5, before=p3 - 0.3)
             if r.get("job") is True or r.get("reason") == "spoken_stop"]
    running = [r for r in halts if r.get("job") is True]
    v.add("task_stopped", bool(running),
          f"brain cancels between stop and question: {[(r.get('reason'), r.get('job')) for r in halts]}"
          + ("" if running else ": precondition not met (no running task was stopped)"))
    text = reply_text(v, tr, p3)
    played_all(v, tr, p3)
    v.effect = f"after stop, reply {text[:120]!r}"


def c_S191(v, tr, sc):
    a = first_turn(v, tr)
    v.add("two_inputs", tr.anchor(1) is not None, "second question traced" if tr.anchor(1) else "second question missing")
    if a is None:
        return
    text = reply_text(v, tr, a)
    v.add("title_answered", _mentions(text, "room booking desk"), "needs 'Room Booking Desk'")
    v.add("heading_answered", _mentions(text, "reserve a study room"), "needs 'Reserve a study room'")
    u = played_all(v, tr, a)
    if u:
        first_start = u[0]["start"]
        stops = tr.st("speech.stop_requested", src="app", after=first_start)
        v.add("no_cut", not stops, f"stop_requested during replies: {[s.get('reason') for s in stops]}")
    guard(v, sc)


def c_S192(v, tr, sc):
    c_S176(v, tr, sc)


def _continues(sid: str, what: str, v: Verdict, tr: Trace, sc: dict) -> None:
    a = first_turn(v, tr)
    ev = perturb_events(sid, what)
    v.add("perturbation_applied", bool(ev), f"{what} at playback" if ev else
          f"precondition not met: {_load(sid, 'perturb').get('events')}")
    guard(v, sc)
    if a is None:
        return
    reply_text(v, tr, a)
    u = played_all(v, tr, a)
    if ev and u:
        cur = playing_at(u, ev[0]["m"])
        v.add("playing_at_change", cur is not None, "a line was playing at the change" if cur else
              "precondition not met: nothing playing at the change")
        if cur:
            v.add("continued", cur["full"], f"line ended as {cur['end_stage']}")


def c_S193(v, tr, sc):
    _continues("S193", "volume", v, tr, sc)


def c_S194(v, tr, sc):
    _continues("S194", "finder_active", v, tr, sc)


def c_S195(v, tr, sc):
    a = first_turn(v, tr)
    if a is None:
        return
    reply_text(v, tr, a)
    u = played_all(v, tr, a)
    if u:
        s, e = u[0]["start"], max((x["end"] or now()) for x in u)
        stops = tr.st("speech.stop_requested", src="app", after=s, before=e)
        turns = [t for t in tr.turns if s < t["m"] < e]
        v.add("no_self_barge_in", not stops and not turns, f"stops={len(stops)} new turns={len(turns)} during reply")


def c_S196(v, tr, sc):
    a, p2 = first_turn(v, tr), tr.anchor(1)
    try:
        r = cdp_eval(CHECK_JS_ANSWER_INSERT, sc["page"]) or {}
        fb = cdp_eval("document.getElementById('design-feedback').value", sc["page"]) or ""
    except Exception as exc:  # noqa: BLE001
        r, fb = {"pass": False, "detail": f"page unreadable ({type(exc).__name__})"}, ""
    v.add("field_has_answer_once", bool(r.get("pass")), r.get("detail", ""))
    v.effect = r.get("effect", "")
    if a is None or p2 is None:
        v.add("two_inputs", False, "second instruction not traced")
        return
    text, _ = tr.say_text(a, p2)
    v.add("answer_was_given", _mentions(text, "scroll test"), f"first reply {text[:120]!r}")
    ins = cdp_eval("(window.__ff.inputs||[]).map(e => e[1])", sc["page"]) or []
    v.add("only_feedback_box_typed", set(ins) <= {"design-feedback"}, f"inputs into {sorted(set(ins))}")


_NUM = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]


def c_S197(v, tr, sc):
    a = first_turn(v, tr)
    if a is None:
        return
    text = reply_text(v, tr, a)
    w = [_NUM[int(x) - 1] if x.isdigit() and 1 <= int(x) <= 10 else x for x in words(text)]
    seq = [x for x in w if x in _NUM]
    v.add("counts_to_ten", seq[:10] == _NUM, f"sequence {seq}")
    u = played_all(v, tr, a)
    if u:
        heard = transcribe_from("S197", u[0]["start"])
        hw = [_NUM[int(x) - 1] if x.isdigit() and 1 <= int(x) <= 10 else x for x in words(heard or "")]
        tail = [x for x in hw if x in _NUM][-1:]
        v.add("ten_audible", tail == ["ten"], f"recording heard {heard!r}")


def c_S198(v, tr, sc):
    a = first_turn(v, tr)
    stalls = perturb_events("S198", "stall_start")
    v.add("stalls_applied", bool(stalls), f"{len(stalls)} provider stall(s) of 2 s" if stalls else
          f"precondition not met: {_load('S198', 'perturb').get('events')}")
    guard(v, sc)
    if a is None:
        return
    text = reply_text(v, tr, a)
    v.add("length", len(text) >= 80, f"{len(text)} chars")
    played_all(v, tr, a)


def c_S199(v, tr, sc):
    a = first_turn(v, tr)
    if a is None:
        return
    text = reply_text(v, tr, a)
    u = played_all(v, tr, a)
    if u and text:
        heard = transcribe_from("S199", u[0]["start"])
        r = difflib.SequenceMatcher(None, words(text), words(heard or "")).ratio()
        v.add("audio_matches_text", heard is not None and r >= 0.75, f"similarity {r:.2f}; heard {heard!r}")


def c_S200(v, tr, sc):
    a = first_turn(v, tr)
    if a is None:
        return
    text = reply_text(v, tr, a)
    v.add("names_title", _mentions(text, "freefall scroll test"), "needs 'Freefall Scroll Test'")
    ss = tr.st("speech.say", src="app", after=a)
    v.add("written_only", bool(ss) and all(s.get("spoken") == "false" and s.get("why_not") == "spoken_replies_off"
                                           for s in ss), f"speech.say spoken/why_not: "
          f"{[(s.get('spoken'), s.get('why_not')) for s in ss]}")
    played = tr.st("speech.system.start", "speech.live.play_start", src="app", after=a)
    v.add("no_audio", not played, f"playback starts: {len(played)}")
    v.effect = f"written reply {text[:120]!r}, {len(played)} playback start(s)"


CHECKS = {k: globals()[f"c_{k}"] for k in SCENARIOS}
# Scenarios whose final effect comes back from the trace only (no page change to wait for).
_PAGE_OK = {"S176", "S177", "S178", "S179", "S180", "S181", "S183", "S184", "S185", "S186", "S188", "S189", "S190",
            "S191", "S192", "S193", "S194", "S195", "S197", "S198", "S199", "S200"}


def check(sid: str) -> dict:
    sc = SCENARIOS[sid]
    v = Verdict()
    try:
        tr = Trace(read_trace(t0_for(sid)))
        precondition_settings(v, sc)
        CHECKS[sid](v, tr, sc)
        if sid in _PAGE_OK and not any(n == "no_side_effects" for n, _, _ in v.items) and sc["page"]:
            guard(v, sc)
    except Exception as exc:  # noqa: BLE001  never throw: report
        v.add("check_error", False, f"{type(exc).__name__}: {exc}")
    finally:
        restored = restore(sid)
    out = v.out()
    if restored:
        out["restored"] = restored
    return out


def done(sid: str) -> bool:
    """True once the last expected input has a reply line that finished (or, for S183, was cut)."""
    sc = SCENARIOS[sid]
    tr = Trace(read_trace(t0_for(sid)))
    last = tr.anchor(len(sc["say"]) - 1)
    if last is None:
        return False
    u = tr.utterances(last if sid not in ("S182", "S183") else (tr.anchor(0) or last))
    if sid == "S200":
        return bool(tr.st("speech.say", src="app", after=last)) and now() - last > 3
    return bool(u) and all(x["end"] is not None and x["end_stage"] != "still_playing" for x in u) \
        and now() - max(x["end"] for x in u) > 3


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    cmd, sid = argv[0], argv[1]
    if cmd == "mark":
        WORK.mkdir(parents=True, exist_ok=True)
        if any(WORK.glob(f"{sid}.*.json")) or (WORK / f"{sid}.perturb.pid").exists():
            restore(sid)  # a previous run of this scenario left state behind: put it back first
        for p in WORK.glob(f"{sid}.*"):
            if p.suffix != ".wav":
                p.unlink(missing_ok=True)
        _mark_path(sid).write_text(json.dumps({"t0": now(), "wall": time.strftime("%Y-%m-%dT%H:%M:%S")}))
        print(json.dumps({"mark": sid}))
    elif cmd == "check":
        print(json.dumps(check(sid), ensure_ascii=False, default=str))
    elif cmd == "done":
        ok = done(sid)
        print(json.dumps({"done": ok}))
        return 0 if ok else 1
    elif cmd == "perturb":
        perturb(sid, argv[2])
    elif cmd == "perturb-run":
        perturb_run(sid, argv[2])
    elif cmd == "record":
        secs = float(argv[argv.index("--seconds") + 1]) if "--seconds" in argv else 90.0
        record(sid, secs)
    elif cmd == "restore":
        print(json.dumps(restore(sid)))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
