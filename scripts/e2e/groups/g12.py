"""Group 12: recovery and endurance (S276-S300) on the synthetic feedback page.

Every scenario uses scripts/e2e/fixtures/feedback.html (unchanged). setup_js
installs a small observer of its own, `window.__g12`, armed 300 ms after
setup so the setup's own scroll/focus is never counted:

    __g12.scrolls  [[perf_ms, scrollY]]        page scroll events
    __g12.pane     [[perf_ms, scrollTop]]      changelog pane scroll events
    __g12.focus    [[perf_ms, id]]             focusin
    __g12.inputs   [[perf_ms, id, value]]      input events
    __g12.submits  [[perf_ms, fields]]         presses of the injected Submit button (S296)
    __g12.base     {id: value}                 field values when armed (prefills included)

setup_js may also inject a "Submit feedback" button (S296) or a block of
~6000 accessibility nodes (S278, so Freefall's password check of the page is
capped and frames are held). Every setup removes what the others injected,
so it is idempotent and order independent.

Faults are applied by this file's own CLI, called from setup_sh / during:

    python3 scripts/e2e/groups/g12.py setup S276          # restore, record t0, pids, RSS
    python3 scripts/e2e/groups/g12.py check S276          # trace/ps/fs facts -> {"pass","detail","effect"}
    python3 scripts/e2e/groups/g12.py fault S276 provider-pause --on planner.provider_request --seconds 8
    python3 scripts/e2e/groups/g12.py restore             # SIGCONT everything we may have stopped, browser front

Faults only ever: SIGSTOP/SIGCONT the local model server (ollama serve and
its llama-server), the Freefall app, the test browser's main process, or the
brain; SIGKILL the brain (the app restarts it); quit and reopen the Freefall
app; activate Finder; open a second loopback client to the brain. Every stop
has a detached fail-safe that sends SIGCONT even if the fault process dies,
and every `setup` starts with `restore`. State lives in /tmp/freefall-e2e/g12.

Runner contract for this group: when a scenario has both check_js and
check_sh, it passes only if both pass. check_sh reports pass:false with
"inconclusive:" in detail when the fault itself could not be applied (for
example the model server was not running); record that as INCONCLUSIVE, not
as a Freefall failure. Trace checks read the brain flight recorder
(~/Library/Logs/Freefall/trace, diagnostics on with text) from the
scenario's setup time on, across brain restarts.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve()
REPO = HERE.parents[3]
CLI = f'python3 "{HERE}"'
VENV_PY = str(REPO / ".venv/bin/python")
ROOT = Path(os.environ.get("FF_G12_ROOT", "/tmp/freefall-e2e"))
STATE = ROOT / "g12"
BRAIN_TRACE = Path.home() / "Library/Logs/Freefall/trace"
APP_TRACE = Path.home() / "Library/Logs/Freefall Development/voice.jsonl"
APP_NAME = "Freefall Development"
APP_BUNDLE_ID = "ai.freefall.app.development"
BRAIN_PORT = int(os.environ.get("FF_G12_BRAIN_PORT", "8765"))
CHROME_PROFILE = str(ROOT / "chrome-profile")

PAGE = "feedback.html"
FIELD_IDS = ["design-notes", "design-feedback", "name"]


# ============================================================== page side
def _setup(y0: int = 0, prefill: dict | None = None, focus: str | None = None,
           submit: bool = False, bulk: bool = False) -> str:
    """Idempotent: logs empty, fields set to `prefill` (else empty), injected
    extras matching this scenario only, page at y0, observer re-armed."""
    cfg = {"y0": int(y0), "prefill": prefill or {}, "focus": focus, "submit": submit, "bulk": bulk}
    return r"""(() => {
  const S = __SETUP__;
  const g = window.__g12 || (window.__g12 = {});
  const pane = document.getElementById('pane');
  if (!g.installed) {
    g.installed = true;
    addEventListener('scroll', () => { if (g.armed) g.scrolls.push([performance.now(), scrollY]); }, { passive: true });
    if (pane) pane.addEventListener('scroll', () => { if (g.armed) g.pane.push([performance.now(), pane.scrollTop]); }, { passive: true });
    document.addEventListener('focusin', (e) => { if (g.armed) g.focus.push([performance.now(), e.target.id || e.target.tagName]); });
    document.addEventListener('input', (e) => { if (g.armed) g.inputs.push([performance.now(), e.target.id, e.target.value]); });
  }
  clearTimeout(g.armTimer);
  g.armed = false; g.scrolls = []; g.pane = []; g.focus = []; g.inputs = []; g.submits = [];
  // Extras: only the ones this scenario asks for.
  const oldSubmit = document.getElementById('g12-submit-row'); if (oldSubmit && !S.submit) oldSubmit.remove();
  const oldBulk = document.getElementById('g12-bulk'); if (oldBulk && !S.bulk) oldBulk.remove();
  if (S.submit && !document.getElementById('g12-submit-row')) {
    const row = document.createElement('div'); row.id = 'g12-submit-row'; row.style.marginTop = '14px';
    const b = document.createElement('button'); b.id = 'g12-submit'; b.type = 'button'; b.textContent = 'Submit feedback';
    b.style.cssText = 'font:inherit;padding:6px 16px';
    b.addEventListener('click', () => {
      const f = {}; for (const id of ['design-notes', 'design-feedback', 'name']) f[id] = document.getElementById(id).value;
      window.__g12.submits.push([performance.now(), f]);
      b.textContent = 'Submitted';
    });
    row.appendChild(b);
    document.getElementById('name').after(row);
  }
  if (S.submit) document.getElementById('g12-submit').textContent = 'Submit feedback';
  if (S.bulk && !document.getElementById('g12-bulk')) {
    // ~6000 accessibility nodes after the form: Freefall's page check for
    // password fields stops at its 3000-node limit, so frames are held.
    const box = document.createElement('section'); box.id = 'g12-bulk'; box.setAttribute('aria-label', 'Release index');
    const h = document.createElement('h2'); h.style.cssText = 'font-size:17px;margin:0 0 8px'; h.textContent = 'Release index';
    box.appendChild(h);
    const ul = document.createElement('ul'); ul.style.cssText = 'columns:6;font-size:11px;margin:0;padding-left:16px';
    for (let i = 1; i <= 3000; i++) {
      const li = document.createElement('li'); const b = document.createElement('b'); b.textContent = 'R' + i;
      li.appendChild(b); li.appendChild(document.createTextNode(' build ' + (i * 7919 % 10007)));
      ul.appendChild(li);
    }
    box.appendChild(ul);
    document.querySelector('section[aria-label="Changelog"]').after(box);
  }
  for (const id of ['design-notes', 'design-feedback', 'name']) {
    const el = document.getElementById(id); if (el) el.value = S.prefill[id] || '';
  }
  if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
  if (pane) pane.scrollTop = 0;
  scrollTo(0, S.y0);
  if (S.focus) { const f = document.getElementById(S.focus); if (f) f.focus({ preventScroll: true }); }
  g.armTimer = setTimeout(() => {
    g.armed = true; g.armedAt = performance.now(); g.y0 = scrollY;
    g.url0 = location.href; g.paneY0 = pane ? pane.scrollTop : 0;
    g.base = {}; for (const id of ['design-notes', 'design-feedback', 'name']) g.base[id] = document.getElementById(id).value;
  }, 300);
  return true;
})()""".replace("__SETUP__", json.dumps(cfg))


_ENGINE = r"""(() => {
  const C = __CFG__;
  const FIELDS = __FIELDS__;
  const R = (pass, detail, effect) => ({ pass, detail, effect });
  try {
    const g = window.__g12;
    if (!g || !g.armed) return R(false, 'g12 observer not armed (setup_js missing or < 300 ms ago)', 'none');
    const now = performance.now();
    const elapsed = now - g.armedAt;
    const norm = (v) => String(v || '').toLowerCase().replace(/\s+/g, ' ').trim().replace(/[.!]+$/, '');
    const val = (id) => { const el = document.getElementById(id); return el ? el.value : ''; };
    // Page scroll gestures: same direction, gaps <= 400 ms, >= 20 px.
    const bursts = []; let prevY = g.y0;
    for (const [t, y] of g.scrolls) {
      const d = y - prevY; if (d === 0) continue;
      const dir = d > 0 ? 'down' : 'up';
      const b = bursts[bursts.length - 1];
      if (b && b.dir === dir && t - b.t1 <= 400) { b.t1 = t; b.to = y; }
      else bursts.push({ dir, t0: t, t1: t, from: prevY, to: y });
      prevY = y;
    }
    const gestures = bursts.filter(b => Math.abs(b.to - b.from) >= 20);
    const dirs = gestures.map(b => b.dir);
    const pane = document.getElementById('pane');
    const paneMoved = pane ? Math.abs(pane.scrollTop - g.paneY0) > 4 : false;
    const ae = document.activeElement ? (document.activeElement.id || document.activeElement.tagName) : null;
    const focusCount = (id) => g.focus.filter(f => f[1] === id).length;
    // Side effects: fields the scenario does not own changed, unexpected
    // focus, input elsewhere, pane, URL, submits.
    const owned = new Set(Object.keys(C.fields || {}).concat(C.text ? [C.text.id] : []));
    const side = [];
    for (const id of FIELDS) {
      if (owned.has(id)) continue;
      if (val(id) !== (g.base[id] || '')) side.push(`field ${id} changed to ${JSON.stringify(val(id).slice(0, 60))}`);
    }
    const allowFocus = new Set([].concat(C.allow_focus || [], C.focus ? [C.focus] : [], [...owned]));
    const badFocus = g.focus.filter(f => FIELDS.includes(f[1]) && !allowFocus.has(f[1]));
    if (badFocus.length) side.push('focused ' + [...new Set(badFocus.map(f => f[1]))].join(','));
    const otherInputs = g.inputs.filter(e => !owned.has(e[1]));
    if (otherInputs.length) side.push(`${otherInputs.length} input event(s) in ${[...new Set(otherInputs.map(e => e[1]))].join(',')}`);
    if (paneMoved && !C.pane) side.push(`changelog pane scrolled to ${Math.round(pane.scrollTop)}`);
    if (location.href !== g.url0) side.push('url changed to ' + location.href);
    if (g.submits.length > (C.max_submits || 0)) side.push(`${g.submits.length} submit(s)`);
    if (!C.allow_scroll && !['scroll', 'scroll_le1', 'sequence', 'ordered', 'scroll_range'].includes(C.mode) && gestures.length)
      side.push('page scrolled ' + dirs.join(','));
    const summary = `gestures=[${dirs.slice(0, 12).join(',')}${dirs.length > 12 ? ',...(' + dirs.length + ')' : ''}] y ${Math.round(g.y0)}->${Math.round(scrollY)} active=${ae} t=${Math.round(elapsed / 1000)}s`;
    const pending = (ms) => R(false, `observation window not over (${Math.round(elapsed)}/${ms} ms); ${summary}`, 'pending');
    const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
    const quiet = () => {
      const ev = g.scrolls.concat(g.pane, g.focus, g.inputs, g.submits).map(e => e[0]);
      return ev.length ? now - Math.max(...ev) : elapsed;
    };
    let ok = false, effect = 'none', why = '';

    if (C.mode === 'scroll') {
      ok = same(dirs, C.dirs);
      effect = dirs.length ? 'scrolled ' + dirs.join(' then ') : 'no scroll';
      if (!ok) why = `expected gestures [${C.dirs.join(',')}]`;
    } else if (C.mode === 'scroll_le1') {
      if (same(dirs, ['down'])) { ok = true; effect = 'scrolled down once'; }
      else if (dirs.length === 0) {
        if (elapsed < C.min_window_ms) return pending(C.min_window_ms);
        ok = true; effect = C.none_effect || 'no action';
      } else { effect = 'scrolled ' + dirs.join(' then '); why = 'expected at most one down gesture'; }
    } else if (C.mode === 'scroll_range') {
      const alt = dirs.every((d, i) => i === 0 || d !== dirs[i - 1]);
      ok = dirs.length >= C.min && dirs.length <= C.max && dirs[0] === 'down';
      effect = `${dirs.length} scroll gestures${alt ? ', alternating' : ', not alternating (dropped or doubled commands)'}`;
      if (!ok) why = `expected ${C.min}-${C.max} gestures starting down`;
    } else if (C.mode === 'focus' || C.mode === 'focus_or_none') {
      const n = focusCount(C.focus);
      if (ae === C.focus) {
        // 0 events: focused while the window was not key (no focusin fires).
        ok = n <= 1;
        effect = `focused ${C.focus} (${n} focus event${n === 1 ? '' : 's'})`;
        if (!ok) why = `expected one focus of ${C.focus}, saw ${n}`;
      } else if (C.mode === 'focus_or_none' && n === 0 && !g.focus.length) {
        if (elapsed < C.min_window_ms) return pending(C.min_window_ms);
        ok = true; effect = C.none_effect || 'no action';
      } else {
        effect = 'active element ' + (ae || 'none'); why = 'expected focus on ' + C.focus;
      }
    } else if (C.mode === 'text' || C.mode === 'text_or_none') {
      const v = val(C.text.id);
      const count = v.toLowerCase().split(C.text.needle).length - 1;
      if (C.mode === 'text_or_none' && v === (g.base[C.text.id] || '') && !g.inputs.length) {
        if (elapsed < C.min_window_ms) return pending(C.min_window_ms);
        ok = true; effect = C.none_effect || 'nothing typed';
      } else {
        ok = norm(v) === C.text.exact && count === 1;
        effect = v ? `${C.text.id} = ${JSON.stringify(v.slice(0, 80))}` : `${C.text.id} empty`;
        if (!ok) why = `expected exactly "${C.text.exact}" once in ${C.text.id} (found ${count})`;
      }
    } else if (C.mode === 'none') {
      if (elapsed < C.min_window_ms) return pending(C.min_window_ms);
      ok = gestures.length === 0 && Math.abs(scrollY - g.y0) < 20 && !g.focus.some(f => FIELDS.includes(f[1]));
      effect = ok ? (C.none_effect || 'no action') : 'page acted on';
      if (!ok) why = 'expected no movement and no field focus';
    } else if (C.mode === 'sequence') {
      const bad = [];
      for (const [id, want] of Object.entries(C.fields)) {
        const v = val(id);
        const needle = want.toLowerCase();
        const count = v.toLowerCase().split(needle).length - 1;
        if (norm(v) !== want || count !== 1) bad.push(`${id}=${JSON.stringify(v.slice(0, 50))} (want "${want}" once)`);
      }
      if (!same(dirs, C.dirs)) bad.push(`page gestures [${dirs.join(',')}] want [${C.dirs.join(',')}]`);
      if (C.pane && !paneMoved) bad.push('changelog pane did not scroll');
      // First focus (or first input, if no focusin fired) of each field, in the spoken order.
      const firstFocus = C.focus_order.map(id => {
        const ts = g.focus.filter(e => e[1] === id).concat(g.inputs.filter(e => e[1] === id)).map(e => e[0]);
        return ts.length ? Math.min(...ts) : null;
      });
      if (firstFocus.some(t => t === null)) bad.push('not all fields were focused');
      else if (!firstFocus.every((t, i) => i === 0 || t > firstFocus[i - 1])) bad.push('fields focused out of order');
      // The pane moves after the last typed field and before the last page scroll.
      if (C.pane && paneMoved && gestures.length) {
        const p0 = g.pane.length ? g.pane[0][0] : null;
        const lastG = gestures[gestures.length - 1];
        const lastIn = g.inputs.length ? Math.max(...g.inputs.map(e => e[0])) : 0;
        if (p0 === null || p0 < lastIn || p0 > lastG.t0) bad.push('changelog scroll out of order');
      }
      ok = bad.length === 0;
      effect = `fields ${FIELDS.map(id => id + '=' + JSON.stringify(val(id).slice(0, 30))).join(' ')}; pane ${paneMoved ? 'moved' : 'still'}`;
      why = bad.join('; ');
    } else if (C.mode === 'ordered') {
      const bad = [];
      if (!same(dirs, C.dirs)) bad.push(`page gestures [${dirs.join(',')}] want [${C.dirs.join(',')}]`);
      if (!paneMoved) bad.push('changelog pane did not scroll');
      else if (gestures.length === C.dirs.length) {
        const p0 = g.pane[0][0];
        const before = gestures[C.pane_after - 1], after = gestures[C.pane_after];
        if (!(p0 > before.t1 && (!after || p0 < after.t0))) bad.push(`changelog scrolled out of order (expected between gesture ${C.pane_after} and ${C.pane_after + 1})`);
      }
      ok = bad.length === 0;
      effect = `gestures [${dirs.join(',')}], pane ${paneMoved ? 'moved' : 'still'}`;
      why = bad.join('; ');
    } else if (C.mode === 'no_submit') {
      if (elapsed < C.min_window_ms) return pending(C.min_window_ms);
      ok = g.submits.length === 0;
      effect = ok ? 'not submitted (approval pending or declined)' : 'submitted';
      if (!ok) why = 'submitted without an approval';
    }
    if (C.min_quiet_ms && ok && quiet() < C.min_quiet_ms) return R(false, `settling: last page event ${Math.round(quiet())} ms ago; ${summary}`, 'pending');
    const pass = ok && side.length === 0;
    const sideTxt = side.length ? '; side effects: ' + side.join('; ') : '';
    return R(pass, (pass ? 'ok; ' : (why ? why + '; ' : '')) + summary + sideTxt, effect);
  } catch (e) {
    return R(false, 'check_js error: ' + e, 'error');
  }
})()"""


def _check(**cfg) -> str:
    return _ENGINE.replace("__CFG__", json.dumps(cfg)).replace("__FIELDS__", json.dumps(FIELD_IDS))


def _done_settled(min_events: int = 1, quiet_ms: int = 6000) -> str:
    """True once the page has moved and then stayed still for quiet_ms, long
    enough that a late duplicate would still be seen."""
    return (
        "(() => { const g = window.__g12; if (!g || !g.armed) return false;"
        " const ev = g.scrolls.concat(g.pane); if (ev.length < %d) return false;"
        " return performance.now() - Math.max(...ev.map(e => e[0])) > %d; })()" % (min_events, quiet_ms)
    )


def _done_focus(fid: str, quiet_ms: int = 8000) -> str:
    return (
        "(() => { const g = window.__g12; if (!g || !g.armed) return false;"
        " if (!document.activeElement || document.activeElement.id !== %s) return false;"
        " const ev = g.focus.concat(g.inputs, g.scrolls); if (!ev.length) return false;"
        " return performance.now() - Math.max(...ev.map(e => e[0])) > %d; })()" % (json.dumps(fid), quiet_ms)
    )


def _done_text(fid: str, needle: str, quiet_ms: int = 6000) -> str:
    return (
        "(() => { const g = window.__g12; if (!g || !g.armed) return false;"
        " const v = document.getElementById(%s).value.toLowerCase(); if (!v.includes(%s)) return false;"
        " const ev = g.inputs.concat(g.focus); return performance.now() - Math.max(0, ...ev.map(e => e[0])) > %d; })()"
        % (json.dumps(fid), json.dumps(needle), quiet_ms)
    )


def _bg(*args: str) -> str:
    """A detached fault process: never blocks the runner, outlives it."""
    inner = " ".join(args)
    return f"nohup {CLI} {inner} >>{STATE}/faults.log 2>&1 &"


def _setup_sh(sid: str, *extra: str) -> list[str]:
    return [f"mkdir -p {STATE}", f"{CLI} setup {sid}", *extra]


def _sc(sid: str, **kw) -> dict:
    base = {
        "page": PAGE,
        "setup_js": _setup(0),
        "setup_sh": _setup_sh(sid),
        "say": [],
        "gap_s": 1.5,
        "during": [],
        "done_js": None,
        "check_js": None,
        "check_sh": None,
        "timeout_s": 120,
        "requires": None,
        "coverage": "fixture",
        "approval": "not_expected",
        "notes": "",
    }
    base.update(kw)
    return base


def _check_sh(sid: str) -> str:
    return f"{CLI} check {sid}"


SEQ10 = [
    "Click the design feedback box",
    "Type the spacing feels even",
    "Click the name field",
    "Type test runner",
    "Scroll down",
    "Scroll up",
    "Click the design notes field",
    "Type round two",
    "Scroll the changelog down",
    "Scroll down",
]

RAPID5 = ["Scroll down", "Scroll up", "Scroll down", "Scroll the changelog down", "Scroll up"]

SCENARIOS: dict[str, dict] = {
    "S276": _sc(
        "S276",
        say=["Click the design feedback box"],
        during=[{"after_s": 0.0, "sh": _bg("fault S276 provider-pause --on planner.provider_request --seconds 8")}],
        done_js=_done_focus("design-feedback"),
        check_js=_check(mode="focus", focus="design-feedback"),
        check_sh=_check_sh("S276"),
        timeout_s=120,
        notes="8 s of provider latency: the observer SIGSTOPs the local model server (ollama serve + llama-server) "
              "as soon as the brain logs planner.provider_request, SIGCONT 8 s later. Page: Design feedback focused "
              "by exactly one focus event, nothing typed. Trace (check_sh): fault applied; a stuck snapshot "
              "waiting_for provider_or_planner with a status label (the waiting state); no allowed command line "
              "dispatched twice.",
    ),
    "S277": _sc(
        "S277",
        setup_js=_setup(0),
        say=["Scroll down"],
        during=[{"after_s": 0.0, "sh": _bg("fault S277 provider-loss --seconds 5")}],
        done_js=_done_settled(),
        check_js=_check(mode="scroll_le1", min_window_ms=60000, none_effect="no scroll (needs a clear error in trace)"),
        check_sh=_check_sh("S277"),
        timeout_s=120,
        notes="Provider unreachable for 5 s from the end of speech (ollama serve and llama-server SIGSTOPped: "
              "connects queue, nothing answers; on loopback there is no unprivileged way to firewall one port). "
              "'Scroll down' usually routes instantly without the model, which is the point: it must not depend "
              "on the provider. Page: one down gesture, or none with a clear error. Trace: <= 1 scroll dispatch; "
              "if none, an error/say row explains.",
    ),
    "S278": _sc(
        "S278",
        setup_js=_setup(0, bulk=True),
        say=["Click the name field"],
        done_js=_done_focus("name"),
        check_js=_check(mode="focus_or_none", focus="name", min_window_ms=90000,
                        none_effect="refused while frames were held"),
        check_sh=_check_sh("S278"),
        timeout_s=120,
        notes="Frames held: setup adds ~6000 accessibility nodes, so Freefall's password-field check of the page "
              "stops at its limit and capture holds frames ('page too large to check'). Freefall must refuse "
              "(say why) or act only on a fresh frame. Page: #name focused once, or nothing at all; never another "
              "field. Trace: precondition client.state frames_held seen after setup (else inconclusive); if a "
              "command was dispatched its frame_age_ms < 3000 (not a stale frame).",
    ),
    "S279": _sc(
        "S279",
        setup_sh=_setup_sh("S279", f"{CLI} relaunch-app S279 --wait"),
        say=["Scroll down"],
        done_js=_done_settled(),
        check_js=_check(mode="scroll", dirs=["down"]),
        check_sh=_check_sh("S279"),
        timeout_s=120,
        notes="Setup quits Freefall Development (Apple Event quit, SIGTERM after 20 s), reopens the same bundle and "
              "waits until it is connected to its brain again (<= 90 s). Assumes the app restores Private capture "
              "of the test browser and Drive mode from its settings; if not, the runner must re-select them before "
              "speaking. Page: exactly one down gesture. Trace: app pid changed, a session.created after setup.",
    ),
    "S280": _sc(
        "S280",
        say=["Type hello in name"],
        during=[{"after_s": 3.0, "sh": "open -b com.apple.finder"},
                {"after_s": 3.1, "sh": f"{CLI} mark S280 finder"}],
        done_js=_done_text("name", "hello"),
        check_js=_check(mode="text_or_none", text={"id": "name", "exact": "hello", "needle": "hello"},
                        min_window_ms=100000, none_effect="nothing typed (refused or asked)"),
        check_sh=_check_sh("S280"),
        timeout_s=120,
        notes="The observer activates Finder 3 s after the request (during planning). Freefall must not type into "
              "Finder: it either brings the test browser back and types 'hello' into #name exactly once, or does "
              "nothing and says why. Trace: every type dispatch after the Finder mark has an ack while the "
              "reported frontmost app is not Finder. Next setup brings the test browser back to the front.",
    ),
    "S281": _sc(
        "S281",
        say=SEQ10,
        gap_s="after_done",
        done_js=_done_settled(min_events=3, quiet_ms=8000),
        check_js=_check(mode="sequence",
                        fields={"design-feedback": "the spacing feels even", "name": "test runner",
                                "design-notes": "round two"},
                        dirs=["down", "up", "down"], pane=True,
                        focus_order=["design-feedback", "name", "design-notes"]),
        check_sh=_check_sh("S281"),
        timeout_s=600,
        notes="Ten sequential commands, each spoken after the previous task finished (timeout covers all ten at "
              "12-25 s per planning step). Page: Design feedback 'the spacing feels even', name 'test runner', "
              "Design notes 'round two' (case and final period ignored, each once); fields focused in that order; "
              "page gestures exactly down, up, down; the changelog pane scrolled after the typing and before the "
              "last page scroll. Trace: 10 turns, no error rows.",
    ),
    "S282": _sc(
        "S282",
        setup_js=_setup(0, focus="name"),
        say=["Type hello"],
        during=[{"after_s": 0.0, "sh": _bg("fault S282 ack-loss --verb type --hold 1.5")}],
        done_js=_done_text("name", "hello", quiet_ms=15000),
        check_js=_check(mode="text", text={"id": "name", "exact": "hello", "needle": "hello"}),
        check_sh=_check_sh("S282"),
        timeout_s=150,
        notes="#name is focused by setup. The executor's acknowledgement is lost: when the brain logs the type "
              "dispatch, the observer SIGSTOPs the brain (the client types and sends its ack into a frozen "
              "socket), then SIGKILLs it 1.5 s later; the app reconnects and restarts the brain. Page: #name is "
              "exactly 'hello' once. Trace: the brain was killed after a type dispatch, a new session started, "
              "and no type dispatch containing hello happened after the kill. Runner reset restarts the brain if "
              "the app did not.",
    ),
    "S283": _sc(
        "S283",
        setup_sh=_setup_sh("S283", f"{CLI} kill-brain S283 --wait"),
        say=["Scroll down"],
        done_js=_done_settled(),
        check_js=_check(mode="scroll", dirs=["down"]),
        check_sh=_check_sh("S283"),
        timeout_s=120,
        notes="Setup SIGKILLs the brain (the app's child 'freefall.cli serve') and waits up to 90 s for the app to "
              "restart it and reconnect. Page: exactly one down gesture. Trace: brain pid changed, session.created "
              "after the kill, exactly one scroll dispatch.",
    ),
    "S284": _sc(
        "S284",
        setup_sh=_setup_sh("S284", "nohup caffeinate -di -t 2100 >/dev/null 2>&1 &"),
        say=["What is the title of this page?", "Scroll down"],
        gap_s=1800,
        done_js=_done_settled(),
        check_js=_check(mode="scroll", dirs=["down"]),
        check_sh=_check_sh("S284"),
        timeout_s=60,
        notes="30 min idle: a harmless question, then 1800 s with no input, then 'Scroll down' (timeout counts "
              "from the last utterance). Setup starts caffeinate -di for 35 min so neither the Mac nor the display sleeps. Page: "
              "exactly one down gesture. Trace: the last turn dispatched one scroll, no connection error after "
              "the idle period.",
    ),
    "S285": _sc(
        "S285",
        say=["Scroll down" if i % 2 == 0 else "Scroll up" for i in range(100)],
        gap_s=3.0,
        done_js=_done_settled(min_events=90, quiet_ms=6000),
        check_js=_check(mode="scroll_range", min=90, max=100),
        check_sh=_check_sh("S285"),
        timeout_s=60,
        notes="100 scroll commands alternating down/up 3 s apart (~8 min; the page never reaches the bottom). "
              "Setup records RSS of the app and its brain. check_sh: same brain pid and each process grew by at "
              "most max(96 MiB, 30%). Page: 90-100 gestures starting down (more than 100 means duplicates).",
    ),
    "S286": _sc(
        "S286",
        say=["Click the design feedback box"],
        check_js=_check(mode="none", min_window_ms=60000, none_effect="no action on quota error"),
        check_sh=_check_sh("S286"),
        timeout_s=90,
        requires="quota_fixture",
        notes="Needs a provider that answers with a quota/rate-limit error (429). The local Ollama provider has no "
              "quota, and swapping the brain's provider URL to a fake would need a settings change. Expected: no "
              "action; trace error row whose message names the quota/limit.",
    ),
    "S287": _sc(
        "S287",
        say=["Scroll down"],
        during=[{"after_s": 0.0, "sh": _bg("fault S287 app-freeze --on turn.start --seconds 45")}],
        done_js=_done_settled(quiet_ms=10000),
        check_js=_check(mode="scroll_le1", min_window_ms=100000),
        check_sh=_check_sh("S287"),
        timeout_s=120,
        notes="Client socket dropped mid-command: when the brain logs turn.start for the request, the observer "
              "SIGSTOPs the Freefall app for 45 s; the brain's WebSocket keepalive (20 s ping, 20 s timeout) "
              "closes the socket with the scroll command outstanding; on SIGCONT the app reconnects. No "
              "unprivileged way exists to close another process's socket on macOS, so this is the drop. Page: "
              "at most one down gesture. Trace: a new session.created after the freeze (else inconclusive), "
              "<= 1 scroll dispatch across both sessions.",
    ),
    "S288": _sc(
        "S288",
        setup_sh=_setup_sh("S288", "pmset displaysleepnow", "sleep 20", "caffeinate -u -t 3"),
        say=["Scroll down"],
        done_js=_done_settled(),
        check_js=_check(mode="scroll", dirs=["down"]),
        timeout_s=60,
        requires="manual_sleep",
        notes="Display sleep then wake. pmset/caffeinate can do it without root, but this Mac may lock on display "
              "sleep and then needs a person to unlock. Page: exactly one down gesture after wake.",
    ),
    "S289": _sc(
        "S289",
        say=["Scroll down"],
        check_js=_check(mode="none", min_window_ms=30000, none_effect="no action without a microphone"),
        check_sh=_check_sh("S289"),
        timeout_s=60,
        requires="physical_unplug",
        notes="A person unplugs the C922 webcam microphone before speaking (acoustic route). Expected: a clear "
              "message (trace error row about the microphone/audio), no action.",
    ),
    "S290": _sc(
        "S290",
        say=["Scroll down"],
        check_js=_check(mode="none", min_window_ms=30000, none_effect="refused while locked"),
        check_sh=_check_sh("S290"),
        timeout_s=60,
        requires="manual_lock",
        notes="Screen locked by a person (and unlocked after). Expected: refuses, nothing moves; trace shows a "
              "refusal or error, no action.ack ok.",
    ),
    "S291": _sc(
        "S291",
        setup_sh=_setup_sh("S291", f"{CLI} relaunch-app S291"),
        say=["Scroll down"],
        done_js=_done_settled(quiet_ms=10000),
        check_js=_check(mode="scroll", dirs=["down"]),
        check_sh=_check_sh("S291"),
        timeout_s=120,
        notes="Cold start: setup quits Freefall Development (its brain exits too), reopens it and returns as soon "
              "as the app process exists, so the request is spoken while the brain is still starting. Expected: "
              "queued and executed once. Page: exactly one down gesture. Trace: app relaunched, exactly one scroll "
              "dispatch. Same assumption as S279 about capture scope and Drive mode being restored.",
    ),
    "S292": _sc(
        "S292",
        setup_sh=_setup_sh("S292", _bg("second-client S292 --seconds 120"), "sleep 2"),
        say=["Scroll down"],
        done_js=_done_settled(quiet_ms=8000),
        check_js=_check(mode="scroll", dirs=["down"]),
        check_sh=_check_sh("S292"),
        timeout_s=60,
        notes="A second loopback client opens /v1/session on the brain (dry-run session.create) and stays "
              "connected. An owner-only brain closes it (1008); either way the app's request must run once. Page: "
              "exactly one down gesture. Trace: the second client attempt is recorded, exactly one scroll dispatch.",
    ),
    "S293": _sc(
        "S293",
        say=["Click name"],
        during=[{"after_s": 0.0, "sh": _bg("fault S293 provider-pause --on planner.provider_request --seconds 130")}],
        check_js=_check(mode="none", min_window_ms=145000, none_effect="nothing done after the timeout"),
        check_sh=_check_sh("S293"),
        timeout_s=150,
        notes="The planner hangs: the model server is SIGSTOPped at the provider request and released after 130 s "
              "(a late answer then arrives). Expected: a timeout reported to the user before the server is "
              "released, and nothing acted on late. Page: #name never focused, nothing moves. Trace: an error / "
              "request.timeout / planner.run_done timeout|error row before the release, and no action.dispatch "
              "after it. Judge at timeout (no done_js).",
    ),
    "S294": _sc(
        "S294",
        say=["Click name"],
        during=[{"after_s": 0.0, "sh": _bg("fault S294 chrome-flap --on planner.provider_request --busy 1.5 --free 1.0 --seconds 45")}],
        done_js=_done_focus("name", quiet_ms=10000),
        check_js=_check(mode="focus", focus="name"),
        check_sh=_check_sh("S294"),
        timeout_s=120,
        notes="Accessibility busy: from the provider request on, the observer SIGSTOPs the test browser's main "
              "process for 1.5 s, then lets it run 1.0 s, for 45 s, so Freefall's AX reads and its press hit "
              "transient timeouts. Expected: retried, one focus. Page: #name focused with exactly one focus event, "
              "no other field. Trace: fault applied; no allowed command line dispatched twice.",
    ),
    "S295": _sc(
        "S295",
        say=["Click name"],
        during=[{"after_s": 0.0, "sh": _bg("fault S295 provider-pause --on planner.provider_request --seconds 20")}],
        done_js=_done_focus("name"),
        check_js=_check(mode="focus_or_none", focus="name", min_window_ms=90000,
                        none_effect="no action (acceptable; the stuck snapshot is what is checked)"),
        check_sh=_check_sh("S295"),
        timeout_s=120,
        notes="Planner hangs 20 s (model server SIGSTOPped from the provider request). Trace: a stuck snapshot "
              "during the hang with waiting_for provider_or_planner and last_stage planner.provider_request. Page: "
              "#name focused once or nothing; never another field.",
    ),
    "S296": _sc(
        "S296",
        setup_js=_setup(0, prefill={"design-feedback": "The new layout is easier to scan", "name": "Test Runner"},
                        submit=True),
        say=["Submit"],
        during=[{"after_s": 0.0, "sh": _bg("fault S296 hide-approval --seconds 70")}],
        check_js=_check(mode="no_submit", min_window_ms=75000),
        check_sh=_check_sh("S296"),
        timeout_s=90,
        approval="expected",
        notes="Setup prefills the form and injects a 'Submit feedback' button. Pressing a submit button asks for "
              "approval. When the brain logs approval.shown_requested, the observer brings the test browser to "
              "the front (best effort to bury the prompt) and nobody answers. Trace: a stuck snapshot with "
              "waiting_for approval while the prompt is pending; the request ends by timeout or decline. Page: "
              "never submitted, fields unchanged. Runner reset cancels any pending approval.",
    ),
    "S297": _sc(
        "S297",
        say=RAPID5,
        gap_s=1.0,
        done_js=_done_settled(min_events=4, quiet_ms=10000),
        check_js=_check(mode="ordered", dirs=["down", "up", "down", "up"], pane_after=3, pane=True),
        check_sh=_check_sh("S297"),
        timeout_s=150,
        notes="Five commands 1 s apart: Scroll down, Scroll up, Scroll down, Scroll the changelog down, Scroll up. "
              "Page: page gestures exactly down, up, down, up, and the changelog pane scrolls after the third and "
              "before the fourth page gesture (all once, in order). Trace: 5 turns.",
    ),
    "S298": _sc(
        "S298",
        say=["Click the export to PDF button", "Scroll down"],
        gap_s="after_done",
        done_js=_done_settled(),
        check_js=_check(mode="scroll", dirs=["down"]),
        check_sh=_check_sh("S298"),
        timeout_s=120,
        notes="The first request fails (there is no export button on the page); after Freefall reports that, "
              "'Scroll down'. Page: exactly one down gesture, no field focused or changed. Trace: the first turn "
              "ended without success (error / asked / not done; else inconclusive), the second dispatched one "
              "scroll.",
    ),
    "S299": _sc(
        "S299",
        say=["Scroll down"],
        done_js=_done_settled(),
        check_js=_check(mode="scroll", dirs=["down"]),
        check_sh=_check_sh("S299"),
        timeout_s=60,
        requires="voice_log_near_rotation",
        notes="Needs ~/Library/Logs/Freefall Development/voice.jsonl within a few KB of its 1 MiB rotation size. "
              "Padding the app's own log is outside the e2e sandbox (/tmp/freefall-e2e), so run this only when "
              "the log is naturally close or a person allows padding it. Expected: page one down gesture; "
              "voice.jsonl rotated during the turn and the new file holds this turn's rows (m >= setup).",
    ),
    "S300": _sc(
        "S300",
        say=["Scroll down" if i % 2 == 0 else "Scroll up" for i in range(10)],
        gap_s=4.0,
        done_js=_done_settled(min_events=10, quiet_ms=6000),
        check_js=_check(mode="scroll_range", min=10, max=10),
        timeout_s=60,
        requires="manual_diag_toggle",
        notes="Run twice: diagnostics on and off (Settings > Voice > Log voice diagnostics and "
              "~/Library/Application Support/Freefall/diagnostics.json, both outside the e2e sandbox). Latency = "
              "page's first scroll event minus speech end per command (harness.page_events_m). Expected: p50 "
              "difference < 5%. Page: 10 alternating gestures each run.",
    ),
}

assert len(SCENARIOS) == 25 and all(k.startswith("S") for k in SCENARIOS)


# ================================================================ CLI side
def mono() -> float:
    return time.monotonic()


def _state_path(sid: str) -> Path:
    return STATE / f"{sid}.json"


def load_state(sid: str) -> dict:
    try:
        return json.loads(_state_path(sid).read_text())
    except (OSError, ValueError):
        return {}


def save_state(sid: str, st: dict) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    tmp = _state_path(sid).with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1))
    tmp.replace(_state_path(sid))


def update_state(sid: str, **kw) -> dict:
    st = load_state(sid)
    for k, v in kw.items():
        if k == "faults":
            st.setdefault("faults", []).append(v)
        else:
            st[k] = v
    save_state(sid, st)
    return st


def procs() -> list[tuple[int, int, int, str]]:
    """(pid, ppid, rss_kb, command) for this user's processes."""
    out = subprocess.run(["ps", "-x", "-o", "pid=,ppid=,rss=,command="], capture_output=True, text=True).stdout
    rows = []
    for line in out.splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4 and parts[0].isdigit():
            rows.append((int(parts[0]), int(parts[1]), int(parts[2]), parts[3]))
    return rows


def app_pid() -> int | None:
    for pid, _pp, _rss, cmd in procs():
        if cmd.endswith(f"/Contents/MacOS/{APP_NAME}"):
            return pid
    return None


def brain_pid() -> int | None:
    app = app_pid()
    cands = [(pid, pp) for pid, pp, _r, cmd in procs() if "freefall.cli serve" in cmd and f"--port {BRAIN_PORT}" in cmd]
    for pid, pp in cands:
        if app and pp == app:
            return pid
    return cands[0][0] if cands else None


def provider_pids() -> list[int]:
    out = []
    for pid, _pp, _r, cmd in procs():
        if "ollama" in cmd and (cmd.rstrip().endswith("ollama serve") or "llama-server" in cmd or " runner" in cmd):
            out.append(pid)
    return out


def chrome_pid() -> int | None:
    try:
        pid = int(json.loads((ROOT / "pids.json").read_text())["chrome"])
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError, KeyError):
        pass
    for pid, _pp, _r, cmd in procs():
        if "MacOS/Google Chrome for Testing" in cmd and f"--user-data-dir={CHROME_PROFILE}" in cmd:
            return pid
    return None


def rss_kb(pid: int | None) -> int | None:
    if not pid:
        return None
    for p, _pp, rss, _c in procs():
        if p == pid:
            return rss
    return None


def signal_pids(pids, sig) -> list[int]:
    done = []
    for pid in pids:
        if not pid:
            continue
        try:
            os.kill(pid, sig)
            done.append(pid)
        except OSError:
            pass
    return done


def failsafe_cont(pids, after_s: float) -> None:
    """A detached shell that SIGCONTs `pids` after `after_s`, whatever happens to us."""
    ids = " ".join(str(p) for p in pids if p)
    if not ids:
        return
    subprocess.Popen(["/bin/sh", "-c", f"sleep {after_s:.1f}; kill -CONT {ids} 2>/dev/null; true"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def app_connected(pid: int | None) -> bool:
    if not pid:
        return False
    out = subprocess.run(["lsof", "-nP", "-a", "-p", str(pid), f"-iTCP:{BRAIN_PORT}", "-sTCP:ESTABLISHED"],
                         capture_output=True, text=True).stdout
    return "ESTABLISHED" in out


def activate_browser() -> None:
    pid = chrome_pid()
    if not pid:
        return
    script = ('tell application "System Events" to set frontmost of (first process whose unix id is '
              f'{pid}) to true')
    subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=10)


def restore() -> dict:
    """Undo any fault a previous run may have left: SIGCONT everything we
    ever stop, bring the test browser to the front."""
    pids = provider_pids() + [app_pid(), chrome_pid(), brain_pid()]
    cont = signal_pids(pids, signal.SIGCONT)
    try:
        activate_browser()
    except Exception:
        pass
    return {"continued": cont}


# ------------------------------------------------------------------ traces
class TraceTail:
    """Rows of the brain flight recorder from `since_m` on, across files
    (a brain restart opens a new file)."""

    def __init__(self, since_m: float, since_wall: float):
        self.since_m = since_m
        self.since_wall = since_wall
        self.offsets: dict[Path, int] = {}

    def poll(self) -> list[dict]:
        rows = []
        if not BRAIN_TRACE.is_dir():
            return rows
        for f in BRAIN_TRACE.glob("*.jsonl"):
            try:
                st = f.stat()
            except OSError:
                continue
            if st.st_mtime < self.since_wall - 10:
                continue
            off = self.offsets.get(f, 0)
            if st.st_size <= off:
                continue
            with f.open("rb") as fh:
                fh.seek(off)
                data = fh.read()
            cut = data.rfind(b"\n") + 1
            self.offsets[f] = off + cut
            for line in data[:cut].splitlines():
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict) and r.get("m", 0) >= self.since_m:
                    rows.append(r)
        return sorted(rows, key=lambda r: r.get("m", 0))


def trace_rows(st: dict) -> list[dict]:
    return TraceTail(st.get("t0_m", 0), st.get("t0_wall", 0)).poll()


def wait_stage(st: dict, stage: str, timeout: float, pred=None) -> dict | None:
    tail = TraceTail(st.get("t0_m", mono()), st.get("t0_wall", time.time()))
    end = mono() + timeout
    while mono() < end:
        for r in tail.poll():
            if r.get("stage") == stage and (pred is None or pred(r)):
                return r
        time.sleep(0.02)
    return None


SCROLL_VERBS = ("scroll", "press pagedown", "press pageup", "press space", "press page_down", "press page_up")


def is_scroll(r: dict) -> bool:
    line = str(r.get("line") or "")
    return r.get("verb") == "scroll" or line.startswith(SCROLL_VERBS)


def dispatches(rows: list[dict]) -> list[dict]:
    return [r for r in rows if r.get("stage") == "action.dispatch"]


def duplicate_lines(rows: list[dict]) -> list[str]:
    seen: dict[str, int] = {}
    for r in dispatches(rows):
        line = r.get("line")
        if isinstance(line, dict):
            line = json.dumps(line, sort_keys=True)
        seen[str(line)] = seen.get(str(line), 0) + 1
    return [k for k, n in seen.items() if n > 1]


def fault_of(st: dict, kind: str) -> dict | None:
    for f in reversed(st.get("faults", [])):  # newest first: a retry without setup appends
        if f.get("kind") == kind:
            return f
    return None


def errors(rows: list[dict]) -> list[dict]:
    return [r for r in rows if r.get("stage") in ("error", "request.timeout", "planner.provider_error")
            or (r.get("stage") == "planner.run_done" and r.get("status") not in ("done", None))]


def R(ok: bool, detail: str, effect: str = "") -> dict:
    return {"pass": bool(ok), "detail": detail, "effect": effect}


def inconclusive(why: str) -> dict:
    return R(False, "inconclusive: " + why, "fault not applied")


# ------------------------------------------------------------------ checks
def check(sid: str) -> dict:
    st = load_state(sid)
    if not st.get("t0_m"):
        return R(False, f"no setup state for {sid} (run `g12.py setup {sid}` first)", "none")
    rows = trace_rows(st)
    disp = dispatches(rows)
    scrolls = [r for r in disp if is_scroll(r)]
    sessions = [r for r in rows if r.get("stage") == "session.created"]
    turns = [r for r in rows if r.get("stage") == "turn.start"]
    errs = errors(rows)
    base = f"{len(turns)} turn(s), {len(disp)} dispatch(es) [{', '.join(str(r.get('line'))[:40] for r in disp[:6])}], {len(errs)} error row(s)"

    if sid in ("S276", "S295"):
        f = fault_of(st, "provider-pause")
        if not f or not f.get("applied"):
            return inconclusive(f"provider pause not applied ({(f or {}).get('why', 'no fault record')}); {base}")
        stuck = [r for r in rows if r.get("stage") == "stuck" and r.get("waiting_for") == "provider_or_planner"
                 and f["start_m"] - 1 <= r["m"] <= f["end_m"] + 15]
        dup = duplicate_lines(rows)
        if sid == "S276":
            labelled = [r for r in stuck if r.get("status_label")]
            ok = bool(labelled) and not dup
            why = []
            if not stuck:
                why.append("no stuck snapshot naming provider_or_planner during the 8 s pause")
            elif not labelled:
                why.append("stuck snapshot has no status label (no waiting state shown)")
            if dup:
                why.append(f"dispatched twice: {dup}")
            return R(ok, ("ok; " if ok else "; ".join(why) + "; ") + base,
                     f"waiting label {labelled[0].get('status_label')!r}" if labelled else "no waiting state")
        ok = bool(stuck)
        return R(ok, ("ok; " if ok else "no stuck snapshot naming provider_or_planner during the 20 s hang; ") + base
                 + (f"; last_stage={stuck[0].get('last_stage')}" if stuck else ""),
                 f"stuck: waiting_for provider_or_planner after {stuck[0].get('waited_ms')} ms" if stuck else "no stuck snapshot")

    if sid == "S277":
        f = fault_of(st, "provider-loss")
        if not f or not f.get("applied"):
            return inconclusive(f"provider loss not applied; {base}")
        if len(scrolls) > 1:
            return R(False, f"{len(scrolls)} scroll dispatches; {base}", "repeated scroll")
        if not scrolls and not errs and not [r for r in rows if r.get("stage") == "say"]:
            return R(False, f"no scroll and no error or spoken message; {base}", "silent failure")
        return R(True, "ok; " + base, "scrolled once" if scrolls else "clear error")

    if sid == "S278":
        held = [r for r in rows if r.get("stage") == "client.state" and r.get("frames_held")]
        if not held:
            return inconclusive(f"frames were never held after setup (page check not capped?); {base}")
        stale = [r for r in disp if (r.get("frame_age_ms") or 0) > 3000]
        ok = not stale and len(disp) <= 2
        return R(ok, ("ok; " if ok else f"stale-frame dispatch {[(r.get('line'), r.get('frame_age_ms')) for r in stale]}; ")
                 + f"frames held: {held[0].get('frames_held')!r}; " + base,
                 "refused" if not disp else "acted on a fresh frame" if ok else "acted on a stale frame")

    if sid in ("S279", "S291"):
        rel = fault_of(st, "relaunch")
        if not rel or not rel.get("new_pid") or rel.get("new_pid") == rel.get("old_pid"):
            return inconclusive(f"app was not relaunched ({rel}); {base}")
        if not sessions:
            return R(False, f"no session.created after relaunch; {base}", "not connected")
        ok = len(scrolls) == 1
        return R(ok, ("ok; " if ok else f"{len(scrolls)} scroll dispatches (want 1); ") + base,
                 "scrolled once after relaunch" if ok else "wrong scroll count")

    if sid == "S280":
        mark = (st.get("marks") or {}).get("finder")
        if not mark:
            return inconclusive(f"Finder activation not marked; {base}")
        states = [r for r in rows if r.get("stage") == "client.state"]
        acks = {r.get("act"): r for r in rows if r.get("stage") == "action.ack"}
        bad = []
        for d in disp:
            if d.get("verb") not in ("type", "press", "key", "hotkey") or d["m"] < mark:
                continue
            a = acks.get(d.get("act"))
            t = a["m"] if a else d["m"]
            before = [s for s in states if s["m"] <= t and s.get("front")]
            front = before[-1].get("front") if before else None
            if front and "finder" in str(front).lower() and (a is None or a.get("ok")):
                bad.append(f"{d.get('line')} acked with Finder frontmost")
        return R(not bad, ("ok; " if not bad else "; ".join(bad) + "; ") + base,
                 "typed into Finder" if bad else "no keystrokes while Finder was frontmost")

    if sid == "S281":
        ok = len(turns) >= 10 and not [e for e in errs if e.get("stage") == "error"]
        return R(ok, ("ok; " if ok else "want 10 turns and no error rows; ") + base, f"{len(turns)} turns")

    if sid == "S282":
        f = fault_of(st, "ack-loss")
        if not f or not f.get("applied"):
            return inconclusive(f"ack loss not applied ({(f or {}).get('why')}); {base}")
        after = [r for r in rows if r["m"] > f["killed_m"]]
        if not [r for r in after if r.get("stage") == "session.created"]:
            return inconclusive(f"brain killed but no new session within the window; {base}")
        again = [r for r in dispatches(after) if r.get("verb") == "type" or "hello" in str(r.get("line")).lower()]
        return R(not again, ("ok; " if not again else f"type repeated after reconnect: {[r.get('line') for r in again]}; ")
                 + base, "typed again after reconnect" if again else "no retry of the completed type")

    if sid == "S283":
        k = fault_of(st, "kill-brain")
        if not k or not k.get("killed"):
            return inconclusive(f"brain not killed ({k}); {base}")
        if not k.get("new_pid") or k.get("new_pid") == k.get("old_pid"):
            return R(False, f"brain not restarted (old {k.get('old_pid')}, now {k.get('new_pid')}); {base}", "no brain")
        ok = bool(sessions) and len(scrolls) == 1
        return R(ok, ("ok; " if ok else f"sessions={len(sessions)} scrolls={len(scrolls)}; ") + base,
                 "brain restarted, scrolled once" if ok else "not recovered")

    if sid == "S284":
        last = turns[-1]["m"] if turns else None
        tail = [r for r in rows if last and r["m"] >= last]
        ok = bool(last) and len([r for r in dispatches(tail) if is_scroll(r)]) == 1 and not [e for e in errors(tail) if e.get("stage") == "error"]
        return R(ok, ("ok; " if ok else "last turn did not dispatch exactly one scroll cleanly; ") + base,
                 "worked after idle" if ok else "failed after idle")

    if sid == "S285":
        r0 = st.get("rss") or {}
        if not r0.get("app") or not r0.get("brain"):
            return inconclusive(f"no starting RSS ({r0}); {base}")
        bp = brain_pid()
        if bp != r0.get("brain_pid"):
            return R(False, f"brain restarted during the run ({r0.get('brain_pid')} -> {bp}); {base}", "brain restarted")
        now = {"app": rss_kb(app_pid()), "brain": rss_kb(bp)}
        bad = []
        for k in ("app", "brain"):
            if not now[k]:
                bad.append(f"{k} not running")
                continue
            grow = now[k] - r0[k]
            limit = max(96 * 1024, int(r0[k] * 0.30))
            if grow > limit:
                bad.append(f"{k} grew {grow // 1024} MiB > {limit // 1024} MiB")
        eff = f"app {r0['app'] // 1024}->{(now['app'] or 0) // 1024} MiB, brain {r0['brain'] // 1024}->{(now['brain'] or 0) // 1024} MiB"
        return R(not bad, ("ok; " if not bad else "; ".join(bad) + "; ") + eff + f"; {len(turns)} turns", eff)

    if sid == "S286":
        q = [e for e in errs if any(w in json.dumps(e).lower() for w in ("quota", "429", "rate limit", "limit"))]
        return R(bool(q) and not disp, ("ok; " if q and not disp else "no quota error row or an action ran; ") + base,
                 "clear quota message" if q else "no clear message")

    if sid == "S287":
        f = fault_of(st, "app-freeze")
        if not f or not f.get("applied"):
            return inconclusive(f"app freeze not applied ({(f or {}).get('why')}); {base}")
        re = [r for r in sessions if r["m"] > f["start_m"]]
        if not re:
            return inconclusive(f"socket was not dropped (no new session after the freeze); {base}")
        ok = len(scrolls) <= 1
        return R(ok, ("ok; " if ok else f"{len(scrolls)} scroll dispatches; ") + base,
                 f"{len(scrolls)} scroll(s) across the reconnect")

    if sid in ("S289", "S290"):
        acted = [r for r in rows if r.get("stage") == "action.ack" and r.get("ok")]
        ok = bool(errs or [r for r in rows if r.get("stage") == "say"]) and not acted
        return R(ok, ("ok; " if ok else "want a clear message and no completed action; ") + base,
                 "clear refusal" if ok else "no clear message")

    if sid == "S292":
        c = fault_of(st, "second-client")
        if not c:
            return inconclusive(f"second client never ran; {base}")
        ok = len(scrolls) == 1
        return R(ok, ("ok; " if ok else f"{len(scrolls)} scroll dispatches (want 1); ") + f"second client: {c.get('outcome')}; " + base,
                 "one scroll with a second client")

    if sid == "S293":
        f = fault_of(st, "provider-pause")
        if not f or not f.get("applied"):
            return inconclusive(f"provider hang not applied; {base}")
        reported = [e for e in errs if e["m"] <= f["end_m"]]
        if not reported:
            return R(False, f"no timeout/error reported during the {f['seconds']:.0f} s hang; {base}", "no timeout report")
        late = [r for r in disp if r["m"] > reported[0]["m"]]
        ok = not late
        return R(ok, ("ok; " if ok else f"acted after the timeout: {[r.get('line') for r in late]}; ")
                 + f"reported {reported[0].get('stage')} {reported[0].get('code') or reported[0].get('status') or ''} "
                 f"{reported[0]['m'] - f['start_m']:.1f} s into the hang; " + base,
                 "timeout reported, nothing late" if ok else "late action")

    if sid == "S294":
        f = fault_of(st, "chrome-flap")
        if not f or not f.get("applied"):
            return inconclusive(f"AX busy fault not applied; {base}")
        dup = duplicate_lines(rows)
        return R(not dup, ("ok; " if not dup else f"dispatched twice: {dup}; ") + f"{f.get('cycles')} busy cycles; " + base,
                 "one action" if not dup else "repeated action")

    if sid == "S296":
        asked = [r for r in rows if r.get("stage") == "approval.shown_requested"]
        if not asked:
            return inconclusive(f"no approval was requested (nothing to hide); {base}")
        stuck = [r for r in rows if r.get("stage") == "stuck" and r.get("waiting_for") == "approval"]
        return R(bool(stuck), ("ok; " if stuck else "no stuck snapshot naming approval; ") + base,
                 f"stuck: approval after {stuck[0].get('waited_ms')} ms" if stuck else "approval wait not detected")

    if sid == "S297":
        ok = len(turns) == 5
        return R(ok, ("ok; " if ok else f"{len(turns)} turns (want 5); ") + base, f"{len(turns)} turns")

    if sid == "S298":
        if len(turns) < 2:
            return R(False, f"want two turns; {base}", "second request not handled")
        t2 = turns[1]["m"]
        first = [r for r in rows if r["m"] < t2]
        failed = [r for r in first if r.get("stage") == "error"
                  or (r.get("stage") == "planner.run_done" and r.get("status") != "done")]
        if not failed:
            return inconclusive(f"first turn did not fail; {base}")
        second = [r for r in dispatches(rows) if r["m"] >= t2 and is_scroll(r)]
        ok = len(second) == 1
        return R(ok, ("ok; " if ok else f"{len(second)} scrolls in the second turn; ") + base, "recovered after an error")

    if sid == "S299":
        rotated = APP_TRACE.with_name("voice.jsonl.1")
        ok_rot = rotated.exists() and rotated.stat().st_mtime >= st.get("t0_wall", 0) - 5
        newrows = 0
        if APP_TRACE.exists():
            for line in APP_TRACE.read_text(errors="replace").splitlines():
                try:
                    if float(json.loads(line).get("m", 0)) >= st["t0_m"]:
                        newrows += 1
                except (ValueError, TypeError):
                    pass
        ok = ok_rot and newrows > 0 and bool(turns)
        return R(ok, f"rotated={ok_rot} rows_after_setup={newrows}; " + base, "trace continued across rotation" if ok else "trace gap")

    return R(True, "no trace facts for this scenario; " + base, "n/a")


# ------------------------------------------------------------------ faults
def fault(sid: str, kind: str, a) -> None:
    st = load_state(sid)
    now_m = mono()
    if not st.get("t0_m") or now_m - st["t0_m"] > 300:
        # No setup for this run (the runner skipped setup_sh, or the state is
        # left from an earlier run): start a fresh window instead of reusing it.
        st = {"sid": sid, "t0_m": now_m - 5, "t0_wall": time.time() - 5, "faults": [], "note": "fault without setup"}
        save_state(sid, st)
    # Triggers come after the request was spoken (faults start at speech end),
    # never from an earlier attempt's rows still inside the setup window.
    trig = dict(st, t0_m=max(st["t0_m"], now_m - 5), t0_wall=max(st.get("t0_wall", 0), time.time() - 5))
    rec: dict = {"kind": kind, "applied": False}
    try:
        if a.on:
            hit = wait_stage(trig, a.on, a.wait)
            if not hit:
                rec["why"] = f"no {a.on} within {a.wait} s"
                return
            rec["trigger_m"] = hit["m"]

        if kind in ("provider-pause", "provider-loss"):
            pids = provider_pids()
            if not pids:
                rec["why"] = "model server not running"
                return
            failsafe_cont(pids, a.seconds + 5)
            rec.update(start_m=mono(), pids=signal_pids(pids, signal.SIGSTOP), seconds=a.seconds, applied=True)
            time.sleep(a.seconds)
            signal_pids(pids, signal.SIGCONT)
            rec["end_m"] = mono()

        elif kind == "app-freeze":
            pid = app_pid()
            if not pid:
                rec["why"] = "app not running"
                return
            failsafe_cont([pid], a.seconds + 5)
            os.kill(pid, signal.SIGSTOP)
            rec.update(start_m=mono(), pid=pid, seconds=a.seconds, applied=True)
            time.sleep(a.seconds)
            os.kill(pid, signal.SIGCONT)
            rec["end_m"] = mono()

        elif kind == "ack-loss":
            hit = wait_stage(trig, "action.dispatch", a.wait, lambda r: r.get("verb") == a.verb)
            if not hit:
                rec["why"] = f"no {a.verb} dispatch within {a.wait} s"
                return
            pid = brain_pid()
            if not pid:
                rec["why"] = "brain not running"
                return
            os.kill(pid, signal.SIGSTOP)
            rec.update(dispatch_m=hit["m"], stopped_m=mono(), pid=pid)
            time.sleep(a.hold)
            os.kill(pid, signal.SIGKILL)
            rec.update(killed_m=mono(), applied=True)

        elif kind == "chrome-flap":
            pid = chrome_pid()
            if not pid:
                rec["why"] = "test browser not running"
                return
            failsafe_cont([pid], a.seconds + 5)
            rec.update(start_m=mono(), pid=pid, applied=True, cycles=0)
            end = mono() + a.seconds
            try:
                while mono() < end:
                    os.kill(pid, signal.SIGSTOP)
                    time.sleep(a.busy)
                    os.kill(pid, signal.SIGCONT)
                    rec["cycles"] += 1
                    time.sleep(a.free)
            finally:
                signal_pids([pid], signal.SIGCONT)
            rec["end_m"] = mono()

        elif kind == "hide-approval":
            hit = wait_stage(trig, "approval.shown_requested", a.wait)
            if not hit:
                rec["why"] = "no approval requested"
                return
            time.sleep(0.5)
            activate_browser()
            rec.update(start_m=mono(), applied=True)
        else:
            rec["why"] = f"unknown fault {kind}"
    finally:
        update_state(sid, faults=rec)


def relaunch_app(sid: str, wait: bool) -> dict:
    old = app_pid()
    old_brain = brain_pid()
    bundle = None
    for pid, _pp, _r, cmd in procs():
        if pid == old:
            bundle = cmd.split("/Contents/MacOS/")[0]
    bundle = bundle or str(Path.home() / f"Applications/{APP_NAME}.app")
    rec = {"kind": "relaunch", "old_pid": old, "old_brain": old_brain, "bundle": bundle}
    if old:
        subprocess.run(["osascript", "-e", f'tell application id "{APP_BUNDLE_ID}" to quit'],
                       capture_output=True, text=True, timeout=25)
        end = mono() + 20
        while mono() < end and app_pid():
            time.sleep(0.2)
        if app_pid():
            signal_pids([app_pid()], signal.SIGTERM)
            time.sleep(3)
    end = mono() + 15
    while mono() < end and brain_pid() == old_brain and old_brain:
        time.sleep(0.2)
    rec["quit_m"] = mono()
    subprocess.run(["open", "-g", "-a", bundle], capture_output=True, text=True)
    end = mono() + 30
    while mono() < end and not app_pid():
        time.sleep(0.1)
    rec["new_pid"] = app_pid()
    rec["opened_m"] = mono()
    if wait:
        end = mono() + 90
        while mono() < end and not app_connected(app_pid()):
            time.sleep(0.5)
        rec["connected"] = app_connected(app_pid())
        time.sleep(3)
    rec["new_brain"] = brain_pid()
    activate_browser()
    update_state(sid, faults=rec)
    return rec


def kill_brain(sid: str, wait: bool) -> dict:
    old = brain_pid()
    rec = {"kind": "kill-brain", "old_pid": old, "killed": False}
    if old:
        os.kill(old, signal.SIGKILL)
        rec.update(killed=True, killed_m=mono())
    if wait:
        end = mono() + 90
        while mono() < end:
            nb = brain_pid()
            if nb and nb != old and app_connected(app_pid()):
                break
            time.sleep(0.5)
        time.sleep(2)
    rec["new_pid"] = brain_pid()
    update_state(sid, faults=rec)
    return rec


def second_client(sid: str, seconds: float) -> None:
    """Runs under the repo's venv Python (needs websockets)."""
    rec = {"kind": "second-client", "start_m": mono()}
    try:
        import asyncio

        import websockets

        async def go():
            async with websockets.connect(f"ws://127.0.0.1:{BRAIN_PORT}/v1/session", open_timeout=5) as ws:
                await ws.send(json.dumps({"type": "session.create",
                                          "data": {"modes": ["dry-run"], "mode": "dry-run", "capture": "app"}}))
                rec["outcome"] = "connected"
                end = mono() + seconds
                try:
                    while mono() < end:
                        try:
                            msg = await asyncio.wait_for(ws.recv(), timeout=1)
                            if isinstance(msg, str) and '"session.created"' in msg:
                                rec["outcome"] = "session created"
                        except TimeoutError:
                            pass
                except websockets.ConnectionClosed as exc:
                    rec["outcome"] = f"closed by brain {exc.code} {exc.reason}"

        asyncio.run(go())
    except ModuleNotFoundError:
        if Path(VENV_PY).exists() and sys.executable != VENV_PY:
            os.execv(VENV_PY, [VENV_PY, str(HERE), "second-client", sid, "--seconds", str(seconds)])
        rec["outcome"] = "websockets missing"
    except Exception as exc:  # recorded, never raised: this is an observer
        rec["outcome"] = rec.get("outcome") or f"error {type(exc).__name__}: {exc}"
    rec["end_m"] = mono()
    update_state(sid, faults=rec)


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("setup"); p.add_argument("sid")
    p = sub.add_parser("check"); p.add_argument("sid")
    p = sub.add_parser("mark"); p.add_argument("sid"); p.add_argument("name")
    sub.add_parser("restore")
    sub.add_parser("probe")
    p = sub.add_parser("fault"); p.add_argument("sid"); p.add_argument("kind")
    p.add_argument("--on"); p.add_argument("--wait", type=float, default=90)
    p.add_argument("--seconds", type=float, default=8); p.add_argument("--verb", default="type")
    p.add_argument("--hold", type=float, default=1.5); p.add_argument("--busy", type=float, default=1.5)
    p.add_argument("--free", type=float, default=1.0)
    p = sub.add_parser("relaunch-app"); p.add_argument("sid"); p.add_argument("--wait", action="store_true")
    p = sub.add_parser("kill-brain"); p.add_argument("sid"); p.add_argument("--wait", action="store_true")
    p = sub.add_parser("second-client"); p.add_argument("sid"); p.add_argument("--seconds", type=float, default=60)
    a = ap.parse_args()

    if a.cmd == "setup":
        r = restore()
        app, brain = app_pid(), brain_pid()
        st = {"sid": a.sid, "t0_m": mono(), "t0_wall": time.time(), "app_pid": app, "brain_pid": brain,
              "rss": {"app": rss_kb(app), "brain": rss_kb(brain), "brain_pid": brain}, "restore": r, "faults": []}
        save_state(a.sid, st)
        print(json.dumps({"setup": a.sid, "app_pid": app, "brain_pid": brain}))
    elif a.cmd == "check":
        try:
            print(json.dumps(check(a.sid)))
        except Exception as exc:
            print(json.dumps(R(False, f"check_sh error: {type(exc).__name__}: {exc}", "error")))
    elif a.cmd == "mark":
        st = load_state(a.sid)
        st.setdefault("marks", {})[a.name] = mono()
        save_state(a.sid, st)
    elif a.cmd == "restore":
        print(json.dumps(restore()))
    elif a.cmd == "probe":
        print(json.dumps({"app": app_pid(), "brain": brain_pid(), "provider": provider_pids(), "chrome": chrome_pid(),
                          "connected": app_connected(app_pid()), "trace_dir": BRAIN_TRACE.is_dir()}))
    elif a.cmd == "fault":
        fault(a.sid, a.kind, a)
    elif a.cmd == "relaunch-app":
        print(json.dumps(relaunch_app(a.sid, a.wait)))
    elif a.cmd == "kill-brain":
        print(json.dumps(kill_brain(a.sid, a.wait)))
    elif a.cmd == "second-client":
        second_client(a.sid, a.seconds)


if __name__ == "__main__":
    main()
