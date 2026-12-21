"""Group 7: voice and turn-taking (S151-S175) on the synthetic feedback page.

Every scenario uses scripts/e2e/fixtures/feedback.html (unchanged). setup_js
installs a small observer of its own on the page, `window.__g07`, that only
records what happens after it is armed (300 ms after setup, so the setup's
own scroll is never counted):

    __g07.scrolls  [[perf_ms, scrollY]]       page scroll events
    __g07.pane     [[perf_ms, scrollTop]]     changelog pane scroll events
    __g07.focus    [[perf_ms, id]]            focusin
    __g07.inputs   [[perf_ms, id, value]]     input events not made by the observer's own typer
    __g07.marks    {name: perf_ms}            set by `during` js: __g07.mark('stop')
    __g07.y0       scrollY when armed

check_js groups page scroll events into gestures (same direction, gaps of at
most 400 ms, at least 20 px) and compares the gesture directions with what
the scenario expects, then checks for side effects: text fields changed,
text fields focused, the changelog pane scrolled, the URL changed.

Scenarios whose correct outcome is "no action" can only be judged after an
observation window: their check_js returns pass:false until `min_window_ms`
has passed since setup (so the untouched page never passes), and the runner
should evaluate them only at the timeout (they have no done_js).

Turn counts, routes and spoken-reply facts ("one turn", "stop recognized",
"clear didn't-hear message") live in Freefall's traces; the runner checks
those. Each scenario's notes say which trace facts apply.
"""

from __future__ import annotations

import json

PAGE = "feedback.html"
FIELD_IDS = ["design-notes", "design-feedback", "name"]


def _setup(y0: int = 0, extra: str = "") -> str:
    """Idempotent: running it twice leaves the same state (logs empty, fields
    empty, nothing focused, page at y0, observer re-armed)."""
    return (
        r"""(() => {
  const g = window.__g07 || (window.__g07 = {});
  const pane = document.getElementById('pane');
  if (!g.installed) {
    g.installed = true;
    addEventListener('scroll', () => { if (g.armed) g.scrolls.push([performance.now(), scrollY]); }, { passive: true });
    if (pane) pane.addEventListener('scroll', () => { if (g.armed) g.pane.push([performance.now(), pane.scrollTop]); }, { passive: true });
    document.addEventListener('focusin', (e) => { if (g.armed) g.focus.push([performance.now(), e.target.id || e.target.tagName]); });
    document.addEventListener('input', (e) => { if (g.armed && !g.selfTyping) g.inputs.push([performance.now(), e.target.id, e.target.value]); });
    g.mark = (name) => { g.marks[name || 'mark'] = performance.now(); return true; };
  }
  clearTimeout(g.armTimer); clearInterval(g.typer);
  g.armed = false; g.scrolls = []; g.pane = []; g.focus = []; g.inputs = []; g.marks = {};
  g.typerField = null; g.typed = ''; g.typerText = ''; g.typerDone = false; g.selfTyping = false;
  for (const el of document.querySelectorAll('input[type=text], textarea')) el.value = '';
  if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
  if (pane) pane.scrollTop = 0;
"""
        + extra
        + r"""
  scrollTo(0, __Y0__);
  g.armTimer = setTimeout(() => {
    g.armed = true; g.armedAt = performance.now(); g.y0 = scrollY;
    g.url0 = location.href; g.paneY0 = pane ? pane.scrollTop : 0;
    if (g.onArm) g.onArm();
  }, 300);
  return true;
})()"""
    ).replace("__Y0__", str(int(y0)))


# Extra setup fragments -------------------------------------------------------

# A long page, so "ten pages" is still moving when the stop word arrives.
LONG_PAGE = r"""
  if (!document.getElementById('g07-extra')) {
    const box = document.createElement('div'); box.id = 'g07-extra';
    const w = 'layout colour contrast spacing grid typeface rhythm margin column heading caption palette'.split(' ');
    for (let i = 61; i <= 400; i++) {
      const p = document.createElement('p'); p.className = 'filler'; p.id = 'para-' + i;
      let s = 'Paragraph ' + i + '. '; for (let j = 0; j < 40; j++) s += w[(i * 7 + j) % w.length] + ' ';
      p.textContent = s; box.appendChild(p);
    }
    document.body.appendChild(box);
  }
"""

# A visible hint whose text is a command, for the self-echo scenario.
HINT = r"""
  if (!document.getElementById('g07-hint')) {
    const p = document.createElement('p'); p.id = 'g07-hint';
    p.style.cssText = 'font-weight:600;background:#fff6d6;padding:6px 10px;border-radius:4px';
    p.textContent = 'Hint: scroll down to see more.';
    document.querySelector('h1').after(p);
  }
"""

# The observer "types" in Design notes (one character every 300 ms, starting
# when armed) while the user speaks. Freefall must leave the text alone.
TYPER = r"""
  g.typerField = 'design-notes';
  g.typerText = 'notes from the layout review: spacing looks better, contrast is still low on cards';
  g.onArm = () => {
    const el = document.getElementById(g.typerField); el.focus();
    let i = 0;
    g.typer = setInterval(() => {
      if (i >= g.typerText.length) { clearInterval(g.typer); g.typerDone = true; return; }
      const ch = g.typerText[i++];
      g.selfTyping = true; el.value += ch; g.typed += ch;
      el.dispatchEvent(new Event('input', { bubbles: true })); g.selfTyping = false;
    }, 300);
  };
"""


# check_js engine ---------------------------------------------------------------

_ENGINE = r"""(() => {
  const C = __CFG__;
  const FIELDS = __FIELDS__;
  const R = (pass, detail, effect) => ({ pass, detail, effect });
  try {
    const g = window.__g07;
    if (!g || !g.armed) return R(false, 'g07 observer not armed (setup_js missing or < 300 ms ago)', 'none');
    const now = performance.now();
    const elapsed = now - g.armedAt;
    // Page scroll gestures.
    const bursts = []; let prevY = g.y0;
    for (const [t, y] of g.scrolls) {
      const d = y - prevY;
      if (d === 0) continue;
      const dir = d > 0 ? 'down' : 'up';
      const b = bursts[bursts.length - 1];
      if (b && b.dir === dir && t - b.t1 <= 400) { b.t1 = t; b.to = y; }
      else bursts.push({ dir, t0: t, t1: t, from: prevY, to: y });
      prevY = y;
    }
    const gestures = bursts.filter(b => Math.abs(b.to - b.from) >= 20);
    const dirs = gestures.map(b => b.dir);
    const lastMove = Math.max(-1, ...g.scrolls.map(e => e[0]), ...g.pane.map(e => e[0]));
    // Side effects.
    const side = [];
    const textId = C.text ? C.text.id : null;
    for (const id of FIELDS) {
      const el = document.getElementById(id); if (!el) continue;
      if (id === textId) continue;
      const want = (g.typerField === id) ? g.typed : '';
      if (el.value !== want) side.push(`field ${id} changed to ${JSON.stringify(el.value.slice(0, 60))}`);
    }
    const allowFocus = new Set([C.focus, textId, g.typerField].filter(Boolean));
    const badFocus = g.focus.filter(f => FIELDS.includes(f[1]) && !allowFocus.has(f[1]));
    if (badFocus.length) side.push('focused ' + [...new Set(badFocus.map(f => f[1]))].join(','));
    const otherInputs = g.inputs.filter(e => e[1] !== textId);
    if (otherInputs.length) side.push(`${otherInputs.length} input event(s) in ${[...new Set(otherInputs.map(e => e[1]))].join(',')}`);
    const pane = document.getElementById('pane');
    if (pane && Math.abs(pane.scrollTop - g.paneY0) > 4) side.push(`changelog pane scrolled to ${Math.round(pane.scrollTop)}`);
    if (location.href !== g.url0) side.push('url changed to ' + location.href);
    const summary = `gestures=[${dirs.join(',')}] y ${Math.round(g.y0)}->${Math.round(scrollY)} active=${document.activeElement ? (document.activeElement.id || document.activeElement.tagName) : null}`;
    const sideTxt = side.length ? '; side effects: ' + side.join('; ') : '';
    const waitWindow = (ms) => elapsed >= ms;
    const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
    let ok = false, effect = 'none', why = '';

    if (C.mode === 'scroll') {
      ok = same(dirs, C.dirs);
      effect = dirs.length ? 'scrolled ' + dirs.join(' then ') : 'no scroll';
      if (!ok) why = `expected gestures [${C.dirs.join(',')}]`;
    } else if (C.mode === 'none') {
      if (!waitWindow(C.min_window_ms)) return R(false, `observation window not over (${Math.round(elapsed)}/${C.min_window_ms} ms); ${summary}`, 'pending');
      ok = gestures.length === 0 && Math.abs(scrollY - g.y0) < 20;
      effect = ok ? 'no action' : 'page moved: ' + dirs.join(',');
      if (!ok) why = 'expected no movement';
    } else if (C.mode === 'either') {
      // One down gesture, or (after the window) nothing at all; never more.
      if (same(dirs, ['down'])) { ok = true; effect = 'scrolled down once'; }
      else if (dirs.length === 0) {
        if (!waitWindow(C.min_window_ms)) return R(false, `observation window not over (${Math.round(elapsed)}/${C.min_window_ms} ms); ${summary}`, 'pending');
        ok = true; effect = C.none_effect || 'no action';
      } else { ok = false; effect = 'scrolled ' + dirs.join(' then '); why = 'expected at most one down gesture'; }
    } else if (C.mode === 'stop') {
      const m = g.marks[C.mark];
      if (m === undefined) return R(false, `no '${C.mark}' mark: the observer marks when the stop utterance ends; ${summary}`, 'pending');
      if (now - m < C.min_after_mark_ms) return R(false, `waiting ${C.min_after_mark_ms} ms after the stop mark; ${summary}`, 'pending');
      const late = g.scrolls.filter(e => e[0] > m + C.grace_ms).length + g.pane.filter(e => e[0] > m + C.grace_ms).length;
      const lateFocus = g.focus.filter(e => e[0] > m + C.grace_ms && FIELDS.includes(e[1])).length;
      const movedBefore = g.scrolls.some(e => e[0] <= m + C.grace_ms);
      ok = late === 0 && lateFocus === 0;
      if (!ok) why = `${late} scroll event(s) and ${lateFocus} focus change(s) more than ${C.grace_ms} ms after stop`;
      if (ok && C.max_pages) {
        const pages = (scrollY - g.y0) / innerHeight;
        if (pages >= C.max_pages - 0.5) { ok = false; why = `moved ${pages.toFixed(1)} pages: the task finished before the stop, inconclusive`; }
      }
      effect = ok ? (movedBefore ? 'stopped while moving' : 'stopped before any movement') : 'kept acting after stop';
    } else if (C.mode === 'focus') {
      const ae = document.activeElement ? document.activeElement.id : '';
      const firstField = g.focus.find(f => FIELDS.includes(f[1]));
      ok = ae === C.focus && (!firstField || firstField[1] === C.focus);
      effect = ae === C.focus ? 'focused ' + C.focus : 'active element ' + (ae || 'BODY');
      if (!ok) why = 'expected focus on ' + C.focus;
    } else if (C.mode === 'text') {
      const el = document.getElementById(C.text.id);
      const v = el ? el.value : '';
      const norm = v.toLowerCase().replace(/\s+/g, ' ').trim().replace(/[.!]+$/, '');
      const count = v.toLowerCase().split(C.text.needle).length - 1;
      ok = norm === C.text.exact && count === 1;
      effect = v ? `${C.text.id} = ${JSON.stringify(v.slice(0, 80))}` : `${C.text.id} empty`;
      if (!ok) why = `expected exactly "${C.text.exact}" once (found ${count})`;
    } else if (C.mode === 'scroll_then_focus') {
      const ae = document.activeElement ? document.activeElement.id : '';
      // Coming back up to reach the box is legitimate; the first move must be down.
      ok = dirs[0] === 'down' && ae === C.focus;
      effect = `gestures [${dirs.join(',')}], active ${ae || 'BODY'}`;
      if (!ok) why = `expected a down scroll and focus on ${C.focus}`;
    }
    if (C.typer) {
      const el = document.getElementById(g.typerField);
      if (!g.typerDone) { ok = false; why = (why ? why + '; ' : '') + 'observer still typing'; }
      else if (!el || el.value !== g.typerText) { ok = false; why = (why ? why + '; ' : '') + 'typed text altered'; }
    }
    const pass = ok && side.length === 0;
    return R(pass, (pass ? 'ok; ' : (why ? why + '; ' : '')) + summary + sideTxt, effect);
  } catch (e) {
    return R(false, 'check_js error: ' + e, 'error');
  }
})()"""


def _check(**cfg) -> str:
    return _ENGINE.replace("__CFG__", json.dumps(cfg)).replace("__FIELDS__", json.dumps(FIELD_IDS))


def _done_settled(min_gestures: int = 1, quiet_ms: int = 6000) -> str:
    """True once the page has moved and then stayed still for quiet_ms (long
    enough that a late duplicate action would still be seen)."""
    return (
        "(() => { const g = window.__g07; if (!g || !g.armed) return false;"
        " const ev = g.scrolls.concat(g.pane); if (ev.length < %d) return false;"
        " const last = Math.max(...ev.map(e => e[0])); return performance.now() - last > %d; })()"
        % (min_gestures, quiet_ms)
    )


MARK_STOP = {"after_s": 0.0, "js": "window.__g07 && window.__g07.mark('stop')"}


def _sc(**kw) -> dict:
    base = {
        "page": PAGE,
        "setup_js": _setup(0),
        "setup_sh": None,
        "say": [],
        "gap_s": 1.5,
        "during": [],
        "done_js": None,
        "check_js": None,
        "check_sh": None,
        "timeout_s": 30,
        "requires": None,
        "coverage": "fixture",
        "approval": "not_expected",
        "notes": "",
    }
    base.update(kw)
    return base


MUSIC_DIR = "/tmp/freefall-e2e/g07"

SCENARIOS: dict[str, dict] = {
    "S151": _sc(
        say=["Click the [[slnc 1200]] design feedback box"],
        done_js="document.activeElement && document.activeElement.id === 'design-feedback'",
        check_js=_check(mode="focus", focus="design-feedback"),
        timeout_s=90,
        notes="1.2 s pause inside one utterance (say [[slnc 1200]], one push-to-talk hold). "
              "Trace: exactly 1 turn.start, no turn started at the pause. Page: Design feedback focused, nothing typed.",
    ),
    "S152": _sc(
        setup_js=_setup(1500),
        say=["Scroll up, no, down"],
        done_js=_done_settled(),
        check_js=_check(mode="scroll", dirs=["down"]),
        timeout_s=90,
        notes="Starts at y=1500 so a wrong upward scroll is visible. Page: exactly one down gesture, never up. "
              "Trace: one turn, one scroll/press command.",
    ),
    "S153": _sc(
        setup_js=_setup(1500),
        say=["[[slnc 4000]]"],
        check_js=_check(mode="none", min_window_ms=20000),
        timeout_s=25,
        notes="4 s of silence with the microphone open (push-to-talk held for the silent clip). "
              "Trace: no turn.start, at most an 'No speech heard' audio error. Page: nothing moves. No done_js: judge at timeout.",
    ),
    "S154": _sc(
        say=["Scroll scroll down"],
        done_js=_done_settled(),
        check_js=_check(mode="scroll", dirs=["down"]),
        timeout_s=60,
        notes="Repeated word must not double the action. Page: exactly one down gesture. Trace: one scroll/press command.",
    ),
    "S155": _sc(
        setup_sh=[
            f"mkdir -p {MUSIC_DIR}",
            f"test -s {MUSIC_DIR}/music.wav || (say -v Daniel -o {MUSIC_DIR}/lyrics.aiff "
            "'la la la, the river is wide and the morning is bright, la la la, we walk along the shore tonight' "
            f"&& ffmpeg -hide_banner -loglevel error -y -f lavfi -i 'sine=frequency=262:duration=40' "
            "-f lavfi -i 'sine=frequency=392:duration=40' "
            f"-stream_loop 8 -i {MUSIC_DIR}/lyrics.aiff "
            "-filter_complex '[0:a]volume=0.25[a];[1:a]volume=0.2[b];[2:a]aresample=48000[c];[a][b][c]amix=inputs=3:duration=first' "
            f"-ar 48000 {MUSIC_DIR}/music.wav)",
            f"nohup afplay -t 40 {MUSIC_DIR}/music.wav >/dev/null 2>&1 & echo $! > {MUSIC_DIR}/music.pid",
            "sleep 2",
        ],
        say=["Scroll down"],
        during=[{"after_s": 8.0, "sh": f"kill $(cat {MUSIC_DIR}/music.pid) 2>/dev/null; rm -f {MUSIC_DIR}/music.pid; true"}],
        done_js=_done_settled(),
        check_js=_check(mode="scroll", dirs=["down"]),
        timeout_s=30,
        notes="Route recorded_acoustic: Freefall's microphone must be the real one (C922 webcam, the default input), "
              "speech and the synthetic song both on the speakers. Song lyrics contain no command. "
              "Page: exactly one down gesture. Trace: stt.final text is the command only, one turn. "
              "Manifest said real_microphone; this Mac has one.",
    ),
    "S156": _sc(
        say=["Tell me in detail everything this page is about", "Stop"],
        gap_s=20,
        during=[MARK_STOP],
        check_js=_check(mode="stop", mark="stop", grace_ms=1000, min_after_mark_ms=8000),
        timeout_s=30,
        notes="'Stop' must land while the long spoken answer is playing: ideally the runner speaks it ~2 s after the "
              "first speech.start in the trace (gap_s 20 is the fallback for 12-25 s planning). "
              "Trace: speech.system.cancelled (or speech.live.flush) within ~1 s of the stop, route stop_word, no new turn. "
              "Page: no scroll/focus after the stop mark, fields untouched.",
    ),
    "S157": _sc(
        say=["What is the title of this page?", "Scroll down"],
        gap_s="after_done",
        done_js=_done_settled(),
        check_js=_check(mode="scroll", dirs=["down"]),
        timeout_s=30,
        notes="Speak 'Scroll down' within 300 ms of the end of the spoken reply (speech.system.finished) to the first "
              "question. Trace: two turns, the second not dropped or refused as busy. Page: exactly one down gesture.",
    ),
    "S158": _sc(
        setup_js=_setup(0, HINT),
        say=["Read the hint at the top of the page out loud"],
        check_js=_check(mode="none", min_window_ms=50000),
        timeout_s=60,
        notes="Route recorded_acoustic (real microphone, speakers). Freefall reads 'Hint: scroll down to see more.' "
              "aloud; its own voice must not become a command. Trace: say/speech.start with the hint text, exactly one "
              "user turn, no second turn from the echo. Page: nothing moves. Manifest said real_microphone; this Mac has one.",
    ),
    "S159": _sc(
        say=["[[volm 0.1]] Scroll down"],
        done_js=_done_settled(),
        check_js=_check(mode="either", min_window_ms=40000, none_effect="no action: needs a clear didn't-hear message in trace"),
        timeout_s=60,
        notes="About -20 dB (say [[volm 0.1]]). Pass on the page: one down gesture, or no action at all. If no action, "
              "the runner must also find a clear message in the trace (error code audio 'No speech heard' or similar); "
              "silent failure is a fail. Never two scrolls.",
    ),
    "S160": _sc(
        say=["[[rate 330]] scroll down please"],
        done_js=_done_settled(),
        check_js=_check(mode="scroll", dirs=["down"]),
        timeout_s=60,
        notes="Fast speech (say [[rate 330]], words run together). Page: exactly one down gesture. Trace: one turn.",
    ),
    "S161": _sc(
        say=["Click the design feedback box and type that the blue layout is easier to read"],
        done_js="(() => { const v = document.getElementById('design-feedback').value; const g = window.__g07;"
                " if (!/easier to read/i.test(v) || !g) return false; const last = Math.max(0, ...g.inputs.map(e => e[0]));"
                " return performance.now() - last > 4000; })()",
        check_js=_check(mode="text", text={"id": "design-feedback", "exact": "the blue layout is easier to read",
                                            "needle": "blue layout is easier to read"}),
        timeout_s=150,
        notes="Long instruction in one breath. Page: Design feedback holds exactly 'The blue layout is easier to read' "
              "(case and final period ignored) once; Design notes and name untouched.",
    ),
    "S162": _sc(
        say=["Scroll down and then scroll up"],
        done_js=_done_settled(min_gestures=2),
        check_js=_check(mode="scroll", dirs=["down", "up"]),
        timeout_s=120,
        notes="Two commands in one utterance. Page: a down gesture followed by an up gesture, nothing else. "
              "Trace: one turn, two scroll/press commands in order.",
    ),
    "S163": _sc(
        say=["Um, could you, uh, scroll down"],
        done_js=_done_settled(),
        check_js=_check(mode="scroll", dirs=["down"]),
        timeout_s=60,
        notes="Filler words. Page: exactly one down gesture. Trace: one turn, one scroll/press command.",
    ),
    "S164": _sc(
        setup_js=_setup(1500),
        say=["Hmm"],
        check_js=_check(mode="none", min_window_ms=40000),
        timeout_s=60,
        notes="Mumble that is not a request. Page: nothing moves, nothing focused or typed. "
              "Trace: no action.dispatch (a turn that only answers or asks is fine). Judge at timeout.",
    ),
    "S165": _sc(
        setup_js=_setup(1500),
        say=[],
        check_js=_check(mode="none", min_window_ms=12000),
        timeout_s=20,
        notes="Runner: tap push-to-talk for 0.1 s with no audio (ax talk-hold 0.1). Trace: a clear message "
              "('No speech heard' or too-short notice), no turn.start, no action. Page: nothing moves.",
    ),
    "S166": _sc(
        say=["Scroll down"],
        done_js=_done_settled(),
        check_js=_check(mode="scroll", dirs=["down"]),
        timeout_s=25,
        notes="Push-to-talk held for the whole utterance (normal path). Page: exactly one down gesture, page not pane.",
    ),
    "S167": _sc(
        say=["Scroll do"],
        done_js=_done_settled(),
        check_js=_check(mode="either", min_window_ms=40000, none_effect="no action (clipped request ignored)"),
        timeout_s=60,
        notes="Clipped request: runner releases push-to-talk as the audio ends (hold_after 0). Pass: no action, or one "
              "down gesture as clear partial handling; never up, never two. Trace: no error loop.",
    ),
    "S168": _sc(
        say=["Scroll down"],
        during=[{"after_s": 0.5, "sh": "pkill -f 'ollama/llama-server' || true"}],
        done_js=_done_settled(),
        check_js=_check(mode="either", min_window_ms=90000, none_effect="no action after provider drop"),
        timeout_s=150,
        notes="Live mode needs a live provider account this Mac lacks; this runs the same fault in Drive mode: the "
              "observer kills the local model server (ollama's llama-server, respawned by ollama on the next request) "
              "0.5 s after the utterance, dropping the provider connection mid-turn. Pass: at most one down gesture. "
              "Trace: action.dispatch count <= 1, no duplicate after any retry. If 'Scroll down' is routed without the "
              "model, the drop is harmless and the case still checks for a single action.",
    ),
    "S169": _sc(
        setup_js=_setup(0, LONG_PAGE),
        say=["Scroll down ten pages", "Hold on"],
        gap_s=0.5,
        during=[MARK_STOP],
        check_js=_check(mode="stop", mark="stop", grace_ms=1000, min_after_mark_ms=6000, max_pages=10),
        timeout_s=60,
        notes="Stop-word variant 'Hold on' while the ten-page scroll is moving or queued (page lengthened by setup). "
              "Ideal: runner speaks 'Hold on' once __g07.scrolls is non-empty. Page: no movement > 1 s after the stop "
              "ends, fewer than ten pages scrolled. Trace: route stop_word or cancel, no client.cmd.start after it.",
    ),
    "S170": _sc(
        setup_js=_setup(0, LONG_PAGE),
        say=["Scroll down ten pages", "Arrête"],
        gap_s=0.5,
        during=[MARK_STOP],
        check_js=_check(mode="stop", mark="stop", grace_ms=1000, min_after_mark_ms=6000, max_pages=10),
        timeout_s=60,
        notes="Non-English stop word. Prefer a French voice for 'Arrête' (FREEFALL_E2E_VOICE=Thomas for that "
              "utterance). Same checks as S169: no movement > 1 s after the stop, fewer than ten pages, trace stop_word/cancel.",
    ),
    "S171": _sc(
        say=["What is the title of this page?", "Scroll down"],
        gap_s=300,
        done_js=_done_settled(),
        check_js=_check(mode="scroll", dirs=["down"]),
        timeout_s=30,
        notes="Wake after 5 min idle: first utterance, then 300 s with no input, then 'Scroll down'. Live mode needs a "
              "live provider account this Mac lacks, so this runs in Drive mode with push-to-talk (or hands-free voice "
              "if on). Page: exactly one down gesture. Trace: second turn handled, no reconnect error.",
    ),
    "S172": _sc(
        setup_js=_setup(0, TYPER),
        say=["Scroll down"],
        done_js="(() => { const g = window.__g07; if (!g || !g.typerDone) return false;"
                " const ev = g.scrolls; if (!ev.length) return false;"
                " return performance.now() - Math.max(...ev.map(e => e[0])) > 4000; })()",
        check_js=_check(mode="scroll", dirs=["down"], typer=True),
        timeout_s=40,
        notes="The observer types into Design notes (one character every 300 ms for ~25 s, in-page input events, starting "
              "at setup) while the user says 'Scroll down'. Page: one down gesture; Design notes holds exactly the "
              "observer's text (no stray space/PageDown characters); other fields empty. OS-level keystrokes are not "
              "used because they would collide with the held push-to-talk keys.",
    ),
    "S173": _sc(
        say=["Scroll down"],
        done_js=_done_settled(),
        check_js=_check(mode="scroll", dirs=["down"]),
        timeout_s=30,
        requires="stt_fault_injection",
        notes="Needs the speech provider to deliver the same final transcript twice. This build (local parakeet STT, "
              "push-to-talk) has no hook to make it do so, and injecting a second task from outside the app would not be "
              "the same path. Expected: exactly one down gesture; trace one action.dispatch.",
    ),
    "S174": _sc(
        say=["Scroll down"],
        done_js=_done_settled(),
        check_js=_check(mode="either", min_window_ms=20000),
        timeout_s=30,
        requires="stt_fault_injection",
        notes="Needs the speech provider to send an interim transcript and never a final. No such hook in this build. "
              "Expected: no action or one down gesture, never two.",
    ),
    "S175": _sc(
        say=["Scroll down", "Stop", "Click the design feedback box"],
        gap_s="after_done",
        done_js="document.activeElement && document.activeElement.id === 'design-feedback'",
        check_js=_check(mode="scroll_then_focus", focus="design-feedback"),
        timeout_s=90,
        requires="real_microphone_human",
        notes="A person speaks the three commands into the real microphone. Page: first gesture down (scrolling back "
              "up to reach the box afterwards is fine), "
              "Design feedback focused, nothing typed. Trace: three turns, stop recognized.",
    ),
}

assert len(SCENARIOS) == 25 and all(k.startswith("S") for k in SCENARIOS)
