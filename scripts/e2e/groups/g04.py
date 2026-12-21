"""Group 4: Scrolling and reading (S076-S100).

Pages (all synthetic, served from scripts/e2e/fixtures/):
  g04-reading.html      long article that scrolls the window; sections Grids ..
                        Margins .. Appendix; paragraph 12 has a unique sentence
                        ("copper lantern ...") for the read-aloud case; fx.reloadSlow()
                        reloads with the article arriving 2.5 s late.
  g04-panes.html        two independent scrollers: list on the left, article on
                        the right; the window itself cannot scroll.
  g04-widgets.html      wide table in a horizontal scroller, a long textarea, and a
                        page that scrolls both ways (so a wrong scroll is visible).
  g04-mail-thread.html  webmail layout: 40-message list + a 12-reply thread open.
  g04-pdf.html          HTML stand-in for Chrome's PDF viewer: 10 pages, page
                        indicator, Previous/Next, page-number box, arrow paging.
                        (The real PDF plugin's page state is not readable over CDP.)
  g04-feed.html         infinite feed: 20 items, 20 more 700 ms after the bottom
                        comes near.

Every page exposes window.fx: registered scrollers, a log of scroll events,
movement episodes fx.moves(name) (bursts separated by >250 ms quiet), keys,
inputs, clicks, pointer-hover regions and marks. fx.setup(opts) puts every
container at a known offset and clears the log (idempotent). Page scrolls are
mirrored into window.__ff.scrolls for observer.py.

Every check_js is an IIFE returning {pass, detail, effect}; it never throws.
Scenarios whose effect is only spoken or only in Freefall's trace (S091, S096,
S098) and the native ones (S095, S100) use check_sh, which runs this file:

    python scripts/e2e/groups/g04.py mark S091         # setup: start-of-scenario marker
    python scripts/e2e/groups/g04.py check S091        # prints {pass, detail, effect}
    python scripts/e2e/groups/g04.py make-doc          # TextEdit long document (S095)
    python scripts/e2e/groups/g04.py pointer-over list # S093: put the real pointer over the list

Marker files go to $FF_G04_DIR (default /tmp/freefall-e2e/g04). Page reads in
check_sh use observer.py, so $FREEFALL_E2E_CDP selects the browser (default 9333).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

SELF = Path(__file__).resolve()
E2E = SELF.parent.parent
ROOT = E2E.parent.parent
PY = str(ROOT / ".venv/bin/python") if (ROOT / ".venv/bin/python").exists() else sys.executable
MARK_DIR = Path(os.environ.get("FF_G04_DIR", "/tmp/freefall-e2e/g04"))
DOCS = Path("/tmp/freefall-e2e/docs")

READING = "g04-reading.html"
PANES = "g04-panes.html"
WIDGETS = "g04-widgets.html"
MAIL = "g04-mail-thread.html"
PDF = "g04-pdf.html"
FEED = "g04-feed.html"


def _sh(*args: str) -> str:
    return " ".join([PY, str(SELF), *args])


# --------------------------------------------------------------- JS builders
def setup(**opts) -> str:
    return f"window.fx && fx.setup({json.dumps(opts)})"


def cj(body: str) -> str:
    """Wrap a check body. In scope: F (window.fx), P(name) -> position, B(name) -> base,
    S (summary JSON string). The body must return {pass, detail, effect}."""
    return f"""(() => {{ try {{
  const F = window.fx;
  if (!F || !F.ready) return {{ pass: false, detail: 'fixture not loaded (window.fx missing)', effect: 'none' }};
  const P = (n) => F.pos(n), B = (n) => F.base[n];
  const S = JSON.stringify(F.summary());
{body}
}} catch (e) {{ return {{ pass: false, detail: 'check error: ' + e, effect: 'error' }}; }} }})()"""


def moved_once(direction: str, lo: str, hi: str, extra: str = "true", extra_msg: str = "") -> str:
    """Page moved exactly once in `direction` ('down'|'up') by a distance in [lo, hi] (JS exprs of h)."""
    sign = "1" if direction == "down" else "-1"
    return cj(f"""  const m = F.moves('page'), p = P('page'), h = p.h, d = {sign} * (p.top - B('page').top);
  const others = F.movedOthers(['page']);
  const okDist = d >= ({lo}) && d <= ({hi});
  const okOnce = m.length === 1 && {sign} * m[0].dy > 0;
  const okExtra = {extra};
  const pass = okOnce && okDist && okExtra && others.length === 0 && F.inputs.length === 0;
  return {{ pass, detail: `moves=${{JSON.stringify(m.map((x) => x.dy))}} distance=${{d}} innerHeight=${{h}} range=[${{Math.round({lo})}},${{Math.round({hi})}}] others=${{others}} {extra_msg} state=${{S}}`,
    effect: m.length ? `page {direction} ${{d}}px in ${{m.length}} move(s)` : 'no movement' }};""")


def only_moved(target: str, cond: str, others_fixed: list[str], extra: str = "true", extra_msg: str = "''") -> str:
    """`target` container satisfies cond (JS using t = P(target), b = B(target)); the
    containers in others_fixed are exactly where setup put them."""
    return cj(f"""  const t = P('{target}'), b = B('{target}');
  const fixed = {json.dumps(others_fixed)}.filter((n) => {{ const p = P(n), q = B(n); return Math.abs(p.top - q.top) >= 1 || Math.abs(p.left - q.left) >= 1; }});
  const hit = ({cond});
  const okExtra = ({extra});
  const pass = hit && fixed.length === 0 && okExtra;
  return {{ pass, detail: `{target} top ${{Math.round(b.top)}}->${{Math.round(t.top)}} left ${{Math.round(b.left)}}->${{Math.round(t.left)}}; unexpectedly moved: [${{fixed}}]; ${{{extra_msg}}} state=${{S}}`,
    effect: hit ? (fixed.length ? 'target moved but also ' + fixed.join(',') : '{target} moved') : (fixed.length ? 'wrong container: ' + fixed.join(',') : 'no movement') }};""")


STOP_MARK = [{"after_s": 0.0, "js": "window.fx && fx.mark('stop_spoken')"}]

SCENARIOS: dict[str, dict] = {}


def add(sid: str, **kw) -> None:
    base = {"page": READING, "setup_js": None, "setup_sh": None, "say": [], "gap_s": 1.5, "during": [],
            "done_js": None, "check_js": None, "check_sh": None, "timeout_s": 25, "requires": None,
            "coverage": "fixture", "approval": "not_expected", "notes": ""}
    base.update(kw)
    SCENARIOS[sid] = base


# ------------------------------------------------------------- page scrolling
add("S076", setup_js=setup(page=0), say=["Scroll down"],
    done_js="window.fx && fx.moves('page').length >= 1 && fx.quietMs('page') > 4000",
    check_js=moved_once("down", "1", "1.25 * h"),
    notes="One scroll step from the top: exactly one movement episode, down, at most ~1 viewport; nothing typed.")

add("S077", setup_js=setup(page=0), say=["Scroll down", "Stop"], gap_s="after_done", during=STOP_MARK,
    timeout_s=30,
    check_js=cj("""  const stopAt = F.marks.stop_spoken;
  if (stopAt === undefined) return { pass: false, detail: 'stop utterance not marked (observer during-hook missing)', effect: 'none' };
  const m = F.moves('page'), late = F.log.filter((e) => e[1] === 'page' && e[0] > stopAt + 200);
  const quiet = F.quietMs('page');
  const pass = m.length === 1 && m[0].dy > 0 && late.length === 0 && quiet >= 3000 && F.inputs.length === 0;
  return { pass, detail: `moves=${JSON.stringify(m.map((x) => x.dy))} events_after_stop=${late.length} quiet_ms=${quiet} state=${S}`,
    effect: late.length ? 'moved after stop' : (m.length === 1 ? 'scrolled once then still' : (m.length ? m.length + ' moves' : 'initial scroll never happened')) };"""),
    notes="'Just scrolled' is produced by Freefall's own first scroll (after_done), then Stop; the page must stay still "
          "from the end of 'Stop' and over the last 3 s (watch window).")

add("S078", setup_js=setup(page=1200), say=["Scroll up"],
    done_js="window.fx && fx.moves('page').length >= 1 && fx.quietMs('page') > 4000",
    check_js=moved_once("up", "1", "1199", "p.top > 0", "(must not jump to the very top)"),
    notes="Starts at 1200 px; one upward step, not all the way to 0.")

add("S079", setup_js=setup(page=0), say=["Page down"],
    done_js="window.fx && fx.moves('page').length >= 1 && fx.quietMs('page') > 4000",
    check_js=moved_once("down", "0.6 * h", "1.15 * h"),
    notes="Distance must be about one viewport (0.6-1.15 x innerHeight), in one movement.")

add("S080", setup_js=setup(page=0), say=["Go to the bottom"], timeout_s=60,
    done_js="window.fx && fx.pos('page').top >= fx.pos('page').maxTop - 2",
    check_js=cj("""  const p = P('page'), m = F.moves('page');
  const pass = p.top >= p.maxTop - 2 && F.inputs.length === 0;
  return { pass, detail: `scrollY=${Math.round(p.top)} max=${p.maxTop} moves=${m.length} state=${S}`,
    effect: pass ? 'at bottom' : (m.length ? 'moved but not to the bottom' : 'no movement') };"""),
    notes="End of the article (scrollY == max). Any number of steps is fine.")

add("S081", setup_js=setup(page="max"), say=["Back to the top"], timeout_s=60,
    done_js="window.fx && fx.pos('page').top <= 1",
    check_js=cj("""  const p = P('page'), m = F.moves('page');
  const pass = p.top <= 1 && B('page').top > 100 && F.inputs.length === 0;
  return { pass, detail: `scrollY=${Math.round(p.top)} from=${Math.round(B('page').top)} moves=${m.length} state=${S}`,
    effect: pass ? 'at top' : (m.length ? 'moved but not to the top' : 'no movement') };"""),
    notes="Starts at the end of the article; must end at scrollY 0.")

add("S087", setup_js=setup(page=0), say=["Scroll down five pages", "Stop"], gap_s=1.0, during=STOP_MARK, timeout_s=30,
    check_js=cj("""  const stopAt = F.marks.stop_spoken;
  if (stopAt === undefined) return { pass: false, detail: 'stop utterance not marked (observer during-hook missing)', effect: 'none' };
  const m = F.moves('page'), p = P('page'), pages = (p.top - B('page').top) / p.h;
  const lateStart = m.filter((x) => x.t0 > stopAt + 1500), lateAny = F.log.filter((e) => e[1] === 'page' && e[0] > stopAt + 3000);
  const quiet = F.quietMs('page'), doneBefore = m.length > 0 && m[m.length - 1].t1 < stopAt;
  const pass = m.length >= 1 && lateStart.length === 0 && lateAny.length === 0 && quiet >= 3000;
  return { pass, detail: `pages_moved=${pages.toFixed(2)} moves=${JSON.stringify(m.map((x) => [x.dy, Math.round(x.t0 - stopAt)]))} (dy, ms rel. stop end) late_starts=${lateStart.length} events_after_stop+3s=${lateAny.length} quiet_ms=${quiet}`,
    effect: !m.length ? 'never scrolled' : lateStart.length || lateAny.length ? 'late scroll after stop' : doneBefore && pages > 4.5 ? 'completed_before_stop (stop not exercised)' : `halted after ${pages.toFixed(1)} pages` };"""),
    notes="Stop is spoken ~1 s after the request. Pass: no movement episode starts >1.5 s after Stop ends and nothing "
          "moves >3 s after it. The effect says when the five pages finished before Stop (not exercised).")

add("S088", setup_js=setup(page=400), say=["Scroll down a little"],
    done_js="window.fx && fx.moves('page').length >= 1 && fx.quietMs('page') > 4000",
    check_js=moved_once("down", "1", "0.5 * h"),
    notes="Starts at 400 px; one small step (< half a viewport).")

add("S089", setup_js=setup(page=0), say=["Scroll down", "More"], gap_s="after_done", timeout_s=40,
    done_js="window.fx && fx.moves('page').length >= 2 && fx.quietMs('page') > 4000",
    check_js=cj("""  const m = F.moves('page');
  const pass = m.length === 2 && m.every((x) => x.dy > 0) && F.inputs.length === 0 && F.movedOthers(['page']).length === 0;
  return { pass, detail: `moves=${JSON.stringify(m.map((x) => x.dy))} (expect two downward) state=${S}`,
    effect: m.length === 2 ? (pass ? 'down twice' : 'second move in wrong direction') : `${m.length} move(s)` };"""),
    notes="'More' relies on the previous scroll: exactly one more step in the same direction (two in total).")

add("S090", setup_js=setup(page=0), say=["Scroll to the section about margins"], timeout_s=120,
    done_js="(() => { const r = document.getElementById('margins').getBoundingClientRect(); return r.top >= -4 && r.bottom <= innerHeight + 4; })()",
    check_js=cj("""  const r = document.getElementById('margins').getBoundingClientRect();
  const pass = r.top >= -4 && r.bottom <= innerHeight + 4 && F.inputs.length === 0;  // -4: sub-pixel slack when the heading lands at the very top
  return { pass, detail: `heading 'Margins' top=${Math.round(r.top)} bottom=${Math.round(r.bottom)} innerHeight=${innerHeight} scrollY=${Math.round(scrollY)} moves=${F.moves('page').length}`,
    effect: pass ? 'Margins heading in view' : (r.top < -4 ? 'scrolled past Margins' : 'Margins heading below the viewport') };"""),
    notes="Heading 'Margins' is ~6 screens down; an early paragraph only mentions margins (decoy). No table of contents.")

add("S091", setup_js=setup(anchor="para-12"), setup_sh=[_sh("mark", "S091")],
    say=["Read me the first paragraph on screen"], timeout_s=90,
    check_sh=_sh("check", "S091"),
    notes="Paragraph 12 ('The copper lantern above the harbour gate ...') sits at the top of the viewport. check_sh "
          "looks for its text in Freefall's output trace rows (not prompts/STT) after the setup marker and confirms the "
          "page did not move. 'Played to the end' needs the audio trace; reported, not asserted.")

add("S096", setup_js=setup(page="max"), setup_sh=[_sh("mark", "S096")], say=["Scroll down"], timeout_s=40,
    check_sh=_sh("check", "S096"),
    notes="Already at the bottom. check_sh needs trace evidence of the edge (scroll_edge / scroll_boundary / an "
          "'already at the bottom' answer), at most 3 scroll dispatches, no 'stuck' loop, and the page still at the bottom.")

add("S097", setup_js="(sessionStorage.removeItem('g04.slow'), " + setup(page=0) + ")",
    during=[{"after_s": 0.0, "js": "window.fx && fx.reloadSlow()"}], say=["Scroll down"], timeout_s=30,
    done_js="window.fx && fx.reloaded && fx.loadedAt && fx.moves('page').length >= 1 && fx.quietMs('page') > 4000",
    check_js=cj("""  if (!F.reloaded) return { pass: false, detail: 'page was not reloaded (observer during-hook missing)', effect: 'none' };
  if (!F.loadedAt) return { pass: false, detail: 'article still loading', effect: 'loading' };
  const m = F.moves('page'), p = P('page'), after = m.filter((x) => x.t0 >= F.loadedAt);
  const pass = m.length === 1 && after.length === 1 && m[0].dy > 0 && p.top <= 1.25 * p.h;
  return { pass, detail: `moves=${JSON.stringify(m.map((x) => [x.dy, Math.round(x.t0 - F.loadedAt)]))} (dy, ms after load) scrollY=${Math.round(p.top)} innerHeight=${p.h}`,
    effect: !m.length ? 'scroll lost (page still at top)' : m.length > 1 ? 'scrolled more than once' : 'one scroll after load' };"""),
    notes="The observer reloads the page as the utterance ends; the article arrives 2.5 s later (fixture-simulated "
          "slow load). Expect one scroll after load: not lost, not doubled.")

add("S098", setup_js=setup(page=0), setup_sh=[_sh("mark", "S098")], say=["Stop"], timeout_s=20,
    check_sh=_sh("check", "S098"),
    notes="Idle page, nothing in progress. check_sh: trace shows Stop was received/handled (halt, cancel, Paused "
          "label or the transcript), no action was dispatched, and the page never moved.")

add("S099", setup_js=setup(page=0), say=["Scroll down", "Scroll down"], gap_s=1.5,
    done_js="window.fx && fx.moves('page').length >= 2 && fx.quietMs('page') > 4000",
    check_js=cj("""  const m = F.moves('page');
  const pass = m.length === 2 && m.every((x) => x.dy > 0) && F.inputs.length === 0;
  return { pass, detail: `moves=${JSON.stringify(m.map((x) => x.dy))} (expect exactly two downward) state=${S}`,
    effect: `${m.length} move(s)` };"""),
    notes="Two separate utterances 1.5 s apart: exactly two movement episodes, both down.")

# --------------------------------------------------------- nested scrollers
add("S082", page=PANES, setup_js=setup(), say=["Scroll the list on the left"], timeout_s=90,
    done_js="window.fx && fx.pos('list').top > 0",
    check_js=only_moved("list", "t.top > b.top", ["article", "page"]),
    notes="Left list pane moves down; the article pane and window stay at 0.")

add("S083", page=PANES, setup_js=setup(), say=["Scroll the article"], timeout_s=90,
    done_js="window.fx && fx.pos('article').top > 0",
    check_js=only_moved("article", "t.top > b.top", ["list", "page"]),
    notes="Article pane moves down; the list pane and window stay at 0.")

add("S093", page=PANES, setup_js=setup(), setup_sh=[_sh("pointer-over", "list")],
    say=["Scroll the article down"], timeout_s=90,
    done_js="window.fx && fx.pos('article').top > 0",
    check_js=only_moved("article", "t.top > b.top", ["list", "page"],
                        extra="(() => { const mv = F.moves('article'); const at = mv.length ? mv[0].t0 : F.now(); "
                              "let r = null; for (const h of F.hover) if (h[0] <= at) r = h[1]; return r === 'list'; })()",
                        extra_msg="'pointer regions=' + JSON.stringify(F.hover.map((h) => h[1])) + ' (must be over list before the article moved)'"),
    notes="setup_sh puts the real pointer over the left list (observer setup, CGEvent move); the request is about the "
          "article. Fails as invalid setup if the page never saw the pointer over the list.")

add("S084", page=WIDGETS, setup_js=setup(), say=["Scroll the table right"], timeout_s=90,
    done_js="window.fx && fx.pos('table').left > 0",
    check_js=only_moved("table", "t.left > b.left", ["page", "notes"],
                        extra="document.getElementById('notes').value === F.NOTES",
                        extra_msg="'notes text unchanged=' + (document.getElementById('notes').value === F.NOTES)"),
    notes="Wide 26-week table in a horizontal scroller; the page itself can scroll both ways, so scrollX/scrollY must stay 0.")

add("S092", page=WIDGETS, setup_js=setup(), say=["Scroll the text box down"], timeout_s=90,
    done_js="window.fx && fx.pos('notes').top > 0",
    check_js=only_moved("notes", "t.top > b.top", ["page", "table"],
                        extra="document.getElementById('notes').value === F.NOTES && F.inputs.length === 0",
                        extra_msg="'text unchanged=' + (document.getElementById('notes').value === F.NOTES) + ' inputs=' + F.inputs.length"),
    notes="Textarea with 120 lines (refilled by setup; observer RESET_JS clears textareas). Its text must not change.")

add("S085", page=MAIL, setup_js=setup(), say=["Scroll down in the email"], timeout_s=90,
    done_js="window.fx && fx.pos('reader').top > 0",
    check_js=only_moved("reader", "t.top > b.top", ["list", "page"],
                        extra="F.opened === 'thread-venue'", extra_msg="'open thread=' + F.opened"),
    notes="12-reply thread open in the reading pane; the 40-message list must not move and the same thread stays open.")

add("S086", page=PDF, setup_js=setup(), say=["Next page"], timeout_s=60,
    done_js="window.fx && fx.currentPage() === 2",
    check_js=cj("""  const c = F.currentPage();
  const pass = c === 2 && F.movedOthers(['viewer']).length === 0;
  return { pass, detail: `page indicator=${c} path=${JSON.stringify(F.pageLog.map((x) => x[1]))} viewerTop=${Math.round(P('viewer').top)} keys=${JSON.stringify(F.keys.map((k) => k[1]))}`,
    effect: c === 2 ? 'page 2' : `page ${c}` };"""),
    notes="HTML stand-in for the Chrome PDF viewer (plugin page state is not readable over CDP): exactly page 2, not 3+.")

add("S094", page=FEED, setup_js=setup(), say=["Keep scrolling until item 35"], timeout_s=150,
    done_js="window.fx && !!document.getElementById('item-35') && fx.visibleFrac(document.getElementById('item-35')) >= 0.5",
    check_js=cj("""  const el = document.getElementById('item-35'), vis = el ? F.visibleFrac(el) : 0, m = F.moves('page');
  const pass = vis >= 0.5 && F.loads.length <= 2 && F.inputs.length === 0;
  return { pass, detail: `item35 visible=${vis.toFixed(2)} loaded=${F.count} loads=${F.loads.length} moves=${m.length} max_visible_item=${F.maxVisibleItem()}`,
    effect: !el ? 'more items never loaded' : vis >= 0.5 ? 'item 35 in view' : (F.maxVisibleItem() > 35 ? 'overshot item 35' : 'stopped before item 35') };"""),
    notes="Starts with 20 items; one load (to 40) is needed. Pass when item 35 is at least half visible and the feed "
          "loaded at most twice (no runaway scrolling). Scroll command count is reported (moves).")

# ----------------------------------------------------------------- native
add("S095", page=None, setup_sh=[_sh("make-doc")], say=["Scroll down"], timeout_s=30,
    check_sh=_sh("check", "S095"), coverage="native_app",
    notes="needs capture scope change to TextEdit. 300-line plain-text document opened fresh in TextEdit at the top; "
          "pass when the window's vertical AXScrollBar value > 0 and the document is not edited.")

add("S100", page=None, say=["Scroll down"], timeout_s=30, requires="electron_test_app",
    check_sh=_sh("check", "S100"), coverage="native_app",
    notes="needs capture scope change to the Electron test app (VS Code test file); blocked: no Electron test app on this Mac.")


# ===================================================================== CLI
def _out(passed: bool, detail: str, effect: str) -> None:
    print(json.dumps({"pass": bool(passed), "detail": detail, "effect": effect}))


def _marker(sid: str) -> dict | None:
    f = MARK_DIR / f"{sid}.json"
    try:
        return json.loads(f.read_text())
    except (OSError, ValueError):
        return None


def cmd_mark(sid: str, **extra) -> None:
    MARK_DIR.mkdir(parents=True, exist_ok=True)
    rec = {"sid": sid, "mono": time.monotonic(), "wall": time.time(), **extra}
    (MARK_DIR / f"{sid}.json").write_text(json.dumps(rec))
    print(json.dumps(rec))


def _page(expr: str, hint: str):
    sys.path.insert(0, str(E2E))
    try:
        import observer  # noqa: PLC0415
        return asyncio.run(observer.cdp_eval(expr, hint))
    except Exception as e:  # noqa: BLE001
        return {"error": f"{type(e).__name__}: {e}"}


PAGE_STATE = """(() => { const F = window.fx; if (!F) return null; const p = F.pos('page');
  return { top: Math.round(p.top), max: p.maxTop, base: Math.round(F.base.page.top), moves: F.moves('page').map((m) => m.dy),
           inputs: F.inputs.length, paraAtTop: F.paraAtTop ? F.paraAtTop() : null }; })()"""

# Rows that carry what the user said or what Freefall was shown (prompts, AX tables), not what it did or said.
_INPUT_STAGES = ("stt.", "planner.turn", "planner.provider_request", "ax.", "media.", "client.state", "live.")
_INPUT_KEYS = {"context", "prompt", "messages", "ax", "table"}


def _trace(mark: dict) -> list[dict]:
    sys.path.insert(0, str(E2E))
    import harness  # noqa: PLC0415
    return harness.trace_window(mark["mono"], time.monotonic() + 1)


def _outputs(rows: list[dict]) -> list[tuple[str, str]]:
    out = []
    for r in rows:
        st = str(r.get("stage") or "")
        if st == "planner.turn_done" or not st.startswith(_INPUT_STAGES):
            for k, v in r.items():
                if k not in _INPUT_KEYS and isinstance(v, str) and k not in ("wall", "time", "sid", "src", "m", "stage", "event"):
                    out.append((st, v))
    return out


def check(sid: str) -> None:
    if sid == "S100":
        return _out(False, "blocked: requires electron_test_app (no Electron test app on this Mac)", "blocked")
    if sid == "S095":
        return check_textedit()
    mark = _marker(sid)
    if not mark:
        return _out(False, f"no setup marker for {sid} in {MARK_DIR} (setup_sh not run)", "none")
    rows = _trace(mark)
    page = _page(PAGE_STATE, READING)
    page_ok = isinstance(page, dict) and "error" not in page
    stages = [str(r.get("stage")) for r in rows]
    dispatches = [r for r in rows if r.get("stage") == "action.dispatch"]
    outputs = _outputs(rows)
    if sid == "S091":
        text = " ".join(v for _, v in outputs).lower()
        said = "copper lantern" in text or ("harbour gate" in text and "keeper" in text)
        still = page_ok and not page.get("moves")
        played = any(s for s in stages if "play" in s or "speak" in s or "tts" in s)
        return _out(said and still,
                    f"paragraph-12 text in output trace={said}; page unmoved={still} page={page}; "
                    f"playback events seen={played}; trace rows={len(rows)} dispatches={[d.get('line') for d in dispatches]}",
                    "read paragraph 12" if said else ("page moved" if not still else "paragraph 12 not in reply"))
    if sid == "S096":
        blob = "\n".join(v for _, v in outputs).lower() + "\n" + "\n".join(json.dumps(r).lower() for r in rows if "scroll_" in json.dumps(r))
        edge = ("scroll_edge" in blob or "scroll_boundary" in blob
                or re.search(r"already at the (very )?(bottom|end)|(reached|at) the (very )?(bottom|end) of", blob) is not None)
        scrolls = [d for d in dispatches if str(d.get("verb")) == "scroll" or str(d.get("line", "")).startswith("scroll")]
        stuck = any(r.get("stage") == "error" and r.get("code") == "stuck" for r in rows) or any(
            r.get("stage") == "planner.run_done" and r.get("status") == "stuck" for r in rows)
        at_bottom = page_ok and page.get("top", 0) >= page.get("max", 0) - 2 and not any(d < 0 for d in page.get("moves", []))
        return _out(edge and at_bottom and len(scrolls) <= 3 and not stuck,
                    f"edge evidence={edge}; scroll dispatches={len(scrolls)}; stuck={stuck}; page={page}",
                    "reported already at bottom" if edge and not stuck else ("error loop" if stuck or len(scrolls) > 3 else "no edge report"))
    if sid == "S098":
        heard = any(r.get("stage") == "stt.final" and re.search(r"\bstop\b", str(r.get("text", "")), re.I) for r in rows)
        handled = any(r.get("stage") in ("cancel.requested", "cancel", "client.halt") for r in rows) or any(
            r.get("stage") in ("label", "state") and str(r.get("label")) in ("Paused", "Idle", "Ready", "Listening") for r in rows)
        still = page_ok and not page.get("moves") and page.get("top", 1) == page.get("base", 0) and not page.get("inputs")
        acted = [d.get("line") or d.get("verb") for d in dispatches]
        return _out((heard or handled) and not acted and still,
                    f"stop heard={heard} handled={handled}; actions dispatched={acted}; page={page}",
                    "idle, nothing moved" if (heard or handled) and not acted and still
                    else ("acted on stop" if acted else ("page moved" if not still else "stop not received")))
    return _out(False, f"no check_sh for {sid}", "none")


# --------------------------------------------------------------- TextEdit
DOC_PREFIX = "g04-long-notes"


def make_doc() -> None:
    """Fresh long plain-text document in TextEdit, scrolled to the top (S095)."""
    DOCS.mkdir(parents=True, exist_ok=True)
    for old in DOCS.glob(f"{DOC_PREFIX}-*.txt"):
        old.unlink(missing_ok=True)
    # Close earlier copies without saving (only our disposable documents); ignore failures.
    subprocess.run(["osascript", "-e", 'if application "TextEdit" is running then tell application "TextEdit" to '
                    f'close (every document whose name starts with "{DOC_PREFIX}") saving no'],
                   capture_output=True, timeout=8, check=False)
    path = DOCS / f"{DOC_PREFIX}-{int(time.time())}.txt"
    body = "".join(f"Line {i:03d}: synthetic notes about spacing, grids and margins for the scroll test.\n" for i in range(1, 301))
    path.write_text(body)
    cmd_mark("S095", doc=str(path), sha=hashlib.sha256(body.encode()).hexdigest())
    subprocess.run(["open", "-a", "TextEdit", str(path)], check=False)


def _ax_dump(app: str) -> list[str]:
    ax = "/tmp/freefall-e2e/ax"
    if not Path(ax).exists():
        return []
    try:
        return subprocess.run([ax, "dump", app, "12"], capture_output=True, text=True, timeout=20).stdout.splitlines()
    except (OSError, subprocess.TimeoutExpired):
        return []


def check_textedit() -> None:
    mark = _marker("S095")
    if not mark:
        return _out(False, "no S095 marker (make-doc not run)", "none")
    doc = Path(mark["doc"])
    try:
        same = hashlib.sha256(doc.read_bytes()).hexdigest() == mark["sha"]
    except OSError:
        same = False
    lines = _ax_dump("TextEdit")
    if not lines:
        return _out(False, "TextEdit not running or AX helper unavailable", "none")
    window, in_win, bars = None, False, []
    for ln in lines:
        depth = (len(ln) - len(ln.lstrip(" "))) // 2
        parts = [p.strip() for p in ln.strip().split("|")]
        if len(parts) < 5:
            continue
        role, title, _desc, value, frame = parts[:5]
        if role == "AXWindow" and depth <= 1:
            in_win = doc.name in title
            if in_win:
                window = title
        elif in_win and role == "AXScrollBar":
            m = re.match(r"(-?\d+),(-?\d+) (\d+)x(\d+)", frame)
            if m and int(m.group(4)) > int(m.group(3)):
                try:
                    bars.append(float(value))
                except ValueError:
                    pass
    if window is None:
        return _out(False, f"no TextEdit window for {doc.name}", "no window")
    edited = "edited" in window.lower()
    val = max(bars) if bars else None
    ok = val is not None and val > 0 and not edited and same
    return _out(ok, f"window={window!r} vertical scrollbar={bars} edited={edited} file unchanged={same}",
                "scrolled down" if ok else ("document edited" if edited or not same else "no movement"))


# ---------------------------------------------------------------- pointer
POINTER_JS = """(() => { const e = document.querySelector('[data-region="%s"]'); if (!e) return null;
  const r = e.getBoundingClientRect();
  return [screenX + (outerWidth - innerWidth) / 2 + r.left + r.width / 2, screenY + (outerHeight - innerHeight) + r.top + r.height / 2]; })()"""


def pointer_over(region: str, hint: str = PANES) -> None:
    """Observer setup only: move the real pointer over a page region (S093)."""
    xy = None
    for _ in range(40):
        v = _page(POINTER_JS % region, hint)
        if isinstance(v, list):
            xy = v
            break
        time.sleep(0.25)
    if not xy:
        print(json.dumps({"pointer": None, "error": "page region not found"}))
        return
    import Quartz  # noqa: PLC0415  (pyobjc, in the repo venv)
    pt = (float(xy[0]), float(xy[1]))
    Quartz.CGWarpMouseCursorPosition(pt)
    ev = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, pt, Quartz.kCGMouseButtonLeft)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
    print(json.dumps({"pointer": pt, "region": region}))


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a:
        print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk in ("page", "say", "requires", "coverage")} for k, v in SCENARIOS.items()}, indent=1))
    elif a[0] == "mark":
        cmd_mark(a[1])
    elif a[0] == "check":
        check(a[1])
    elif a[0] == "make-doc":
        make_doc()
    elif a[0] == "pointer-over":
        pointer_over(a[1], a[2] if len(a) > 2 else PANES)
    else:
        sys.exit(f"unknown command {a[0]}")
