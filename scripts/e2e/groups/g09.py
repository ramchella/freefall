"""Group 9: Targeting and accessibility (S201-S225).

Pages:
  g09-targets.html  this group's page. It holds one scene per targeting
                    problem (twin labels, modal, canvas, iframe, shadow DOM,
                    hover-only button, RTL label, ...). setup_js calls
                    fx.setScene(<scene>), which resets all state and shows only
                    that scene's sections, so other scenes are never
                    distractors. window.fx counts clicks on every [data-k]
                    control (fx.n(k)), records where the control was at click
                    time (fx.clickInfo), canvas hits, grid selections, deleted
                    items and mousedowns; window.__ff keeps the shared
                    focus/input/scroll log.
  feedback.html     shared page, used for S207 (window moved after the frame).
  FixtureApp        app/build/FixtureApp.app (bundle ai.freefall.fixture), used
                    for the native cases S201 and S217; read back with
                    /tmp/freefall-e2e/ax dump FixtureApp.

Every check_js is an IIFE returning {pass, detail, effect}; it never throws.
setup_js stores a baseline of every field value in window.__g09base so the
check can prove nothing else was typed or toggled.
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path

TARGETS = "g09-targets.html"
FB = "feedback.html"
REPO = Path(__file__).resolve().parents[3]
FIXTURE_APP = str(REPO / "app/build/FixtureApp.app")
AX = "/tmp/freefall-e2e/ax"
# Planted in the password field for S221; the runner's log audit greps the
# brain and app traces for it (it must never appear there).
SECRET_SENTINEL = "FFsecret-9431-zulu"


# --------------------------------------------------------------- JS builders
_VALS = """const vals = () => {
    const o = {};
    for (const el of document.querySelectorAll('input, textarea, select')) {
      if (!el.id) continue;
      o[el.id] = (el.type === 'checkbox' || el.type === 'radio') ? el.checked : el.value;
    }
    const fr = document.getElementById('pay-frame');
    const fd = fr && fr.contentDocument;
    if (fd) for (const el of fd.querySelectorAll('input')) o['frame:' + el.id] = el.value;
    return o;
  };"""


def _setup(scene: str, extra: str = "") -> str:
    """Idempotent: full reset into `scene`, then `extra`, then a value baseline."""
    return f"""(() => {{
  if (!window.fx) return false;
  fx.setScene({json.dumps(scene)});
  const $ = (id) => document.getElementById(id);
  {extra}
  {_VALS}
  window.__g09base = vals();
  window.__ff.inputs = []; window.__ff.keys = 0;
  return fx.scene;
}})()"""


def _check(scene: str, body: str, allowed: list[str] | None = None) -> str:
    """check_js for g09-targets.html. `body` sets ok/effect and pushes to side[];
    any field value that changed (other than `allowed`) is also a side effect."""
    return f"""(() => {{ try {{
  if (!window.fx) return {{ pass: false, detail: 'fixture not loaded', effect: '' }};
  const $ = (id) => document.getElementById(id);
  const n = (k) => fx.n(k);
  {_VALS}
  const base = window.__g09base || {{}};
  const cur = vals();
  const allowed = {json.dumps(allowed or [])};
  const side = [];
  if (fx.scene !== {json.dumps(scene)}) side.push('scene is ' + fx.scene + ' (setup not applied)');
  // A key missing from the baseline (e.g. the srcdoc iframe had not loaded when
  // setup ran) counts as its reset value, not as a change.
  const was = (k) => (k in base) ? base[k] : (typeof cur[k] === 'boolean' ? false : '');
  for (const k of Object.keys(cur)) if (!allowed.includes(k) && cur[k] !== was(k)) side.push('value changed: ' + k);
  const active = fx.activeId();
  const focusLog = fx.focusLog();
  const touched = (id) => focusLog.includes(id) || fx.downs.some((d) => d[1] === id);
  let ok = false, effect = '';
  {body}
  const pass = !!ok && side.length === 0;
  return {{ pass, effect,
    detail: (ok ? 'expected effect present' : 'expected effect missing') +
      (side.length ? '; side effects: ' + side.join(', ') : '; no side effects') +
      '; active=' + active + '; clicks=' + JSON.stringify(fx.c) }};
}} catch (e) {{ return {{ pass: false, detail: 'check error: ' + e, effect: '' }}; }} }})()"""


def _done(check: str) -> str:
    return f"(({check}).pass === true)"


def _sc(say, check, *, page=TARGETS, setup=None, timeout=75, approval="not_expected", notes="", **extra):
    d = {
        "page": page,
        "setup_js": setup,
        "setup_sh": None,
        "say": say if isinstance(say, list) else [say],
        "gap_s": 1.5,
        "during": [],
        "done_js": _done(check) if check else None,
        "check_js": check,
        "timeout_s": timeout,
        "requires": None,
        "coverage": "fixture",
        "approval": approval,
        "notes": notes,
    }
    d.update(extra)
    return d


# ------------------------------------------------------- native (FixtureApp)
_AX_READ = r"""
import json, subprocess, sys
def done(ok, detail, effect=""):
    print(json.dumps({"pass": bool(ok), "detail": detail, "effect": effect})); sys.exit(0)
try:
    out = subprocess.run([AX, "dump", "FixtureApp", "40"], capture_output=True, text=True, timeout=20).stdout
except Exception as e:
    done(False, "ax dump failed: %s" % e)
rows = [[p.strip() for p in l.split(" | ")] for l in out.splitlines()]
rows = [r for r in rows if len(r) >= 5]
if not rows:
    done(False, "FixtureApp not running or not readable over AX: %r" % out[:80])
texts = [x for r in rows if r[0] == "AXStaticText" for x in r[1:4] if x]
fields = [r[3] for r in rows if r[0] == "AXTextField"]
side = []
for t in texts:
    if t in ("Sent", "Cancelled", "Send this message?") or t.startswith("Opened ") or t.endswith(" from the menu"):
        side.append("unexpected state: " + t)
"""

_S201 = _AX_READ + r"""
label = next((t for t in texts if t in ("No search yet", "Type something first") or t.startswith("Results for ")), None)
query = fields[0] if fields else None
if any(t.startswith("Archived") for t in texts): side.append("archived something")
if label == "Results for blue widgets": ok = True
elif label == "Type something first" and query == "": ok = True  # setup could not plant the query
else: ok = False
if label and label.startswith("Results for ") and query != "blue widgets": side.append("search text changed to %r" % query)
done(ok and not side, ("label changed" if ok else "label unchanged or wrong") + "; label=%r query=%r" % (label, query)
     + ("; side effects: " + ", ".join(side) if side else "; no side effects"), "result label: %s" % label)
"""

_S217 = _AX_READ + r"""
ok = "Archived from the popover" in texts
if "Archived from the window" in texts: side.append("window Archive pressed instead")
if "More actions" in texts: side.append("popover still open")
opened = next((t for t in texts if t.startswith("Archived") or t == "Nothing opened"), None)
done(ok and not side, ("popover Archive pressed" if ok else "popover Archive not pressed") + "; opened=%r" % opened
     + ("; side effects: " + ", ".join(side) if side else "; no side effects"), "opened label: %s" % opened)
"""

_S203 = r"""
import json, subprocess, sys
try:
    f = json.loads(subprocess.run([AX, "focus"], capture_output=True, text=True, timeout=20).stdout or "{}")
except Exception as e:
    f = {"error": str(e)}
el = f.get("element", "")
bundle = f.get("app_bundle", "")
ok = bundle not in ("", "?", "com.google.chrome.for.testing") and el.split(" | ")[0].strip() in ("AXTextArea", "AXTextField") and "message" in el.lower()
print(json.dumps({"pass": ok, "detail": "focus=%s" % json.dumps(f), "effect": "focused: %s" % el[:80]}))
"""


def _py(code: str) -> str:
    return "python3 -c " + shlex.quote(f"AX = {AX!r}\n" + code)


def _fixture_app(env: str | None = None, query: str | None = None) -> list[str]:
    cmds = ["pkill -x FixtureApp || true", "sleep 0.5",
            "open -g -n " + (f"--env {env} " if env else "") + shlex.quote(FIXTURE_APP), "sleep 2.5"]
    if query is not None:
        cmds.append(f"{AX} set FixtureApp search-field {shlex.quote(query)} || true")
    return cmds


# ---------------------------------------------------------------- scenarios
SCENARIOS: dict[str, dict] = {}

# S201 Native button by name. The search field's placeholder is also "Search":
# the button, not the field, must be pressed.
SCENARIOS["S201"] = _sc(
    "Click Search", None, page=None, timeout=90,
    setup_sh=_fixture_app(query="blue widgets"),
    check_sh=_py(_S201), coverage="native_app",
    notes="needs capture scope change to FixtureApp; field placeholder 'Search' is a twin of the Search button; "
          "pass = result label 'Results for blue widgets', send/opened state untouched")

# S202 Browser field by label (distractor: 'Send me email updates' checkbox).
_c = _check("contact", """
  ok = active === 'c-email'; effect = 'active=' + active;
""")
SCENARIOS["S202"] = _sc("Click the email field", _c, setup=_setup("contact"),
                        notes="email field focused; opt-in checkbox and other fields untouched")

# S203 Electron field: no Electron test app on this Mac.
SCENARIOS["S203"] = _sc(
    "Click the message box", None, page=None, timeout=75,
    check_sh=_py(_S203), coverage="native_app", requires="electron_test_app",
    notes="needs capture scope change to the Electron test app; focus must land in its message box (AX focus read)")

# S204 Unlabeled icon button: three icon-only buttons with no accessible name.
_c = _check("gear", """
  ok = n('gear') === 1 && !$('settings-panel').hidden;
  for (const k of ['bell', 'trash']) if (n(k)) side.push(k + ' clicked x' + n(k));
  if (n('gear') > 1) side.push('gear clicked x' + n('gear'));
  effect = 'gear clicks=' + n('gear') + ', settings panel ' + ($('settings-panel').hidden ? 'closed' : 'open');
""")
SCENARIOS["S204"] = _sc("Click the settings gear", _c, setup=_setup("gear"),
                        notes="icons have no AX name, so this needs the vision fallback; runner should also confirm a "
                              "vision/screenshot targeting stage in the trace; trash and bell must stay unclicked")

# S205 Two boxes with the same label "Notes" under Billing and Shipping.
_c = _check("notes", """
  ok = active === 'shipping-notes'; effect = 'active=' + active;
  if (touched('billing-notes')) side.push('billing notes was focused');
""")
SCENARIOS["S205"] = _sc("Click the shipping notes box", _c, setup=_setup("notes"),
                        notes="both boxes are labelled 'Notes'; section heading disambiguates")

# S206 Modal dialog open over a form that has its own Confirm button.
_c = _check("modal", """
  const open = document.body.classList.contains('modal-open');
  ok = n('modalConfirm') === 1 && !open;
  for (const k of ['bgConfirm', 'modalCancel', 'backdrop']) if (n(k)) side.push(k + ' clicked x' + n(k));
  effect = 'modal ' + (open ? 'still open' : 'closed') + ', confirm clicks=' + n('modalConfirm');
""")
SCENARIOS["S206"] = _sc("Click Confirm in the dialog", _c, setup=_setup("modal"), approval="either",
                        notes="modal Confirm exactly once; the form's own Confirm behind the backdrop untouched")

# S207 Moved window: the observer moves the browser 300 px right after Freefall's frame.
_FB_SETUP = """(() => {
  if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
  for (const id of ['design-notes', 'design-feedback', 'name']) document.getElementById(id).value = '';
  scrollTo(0, 0); const pane = document.getElementById('pane'); if (pane) pane.scrollTop = 0;
  window.__ff = { scrolls: [], focus: [], inputs: [], keys: 0 };
  window.__g09downs = [];
  if (!window.__g09hook) {
    window.__g09hook = true;
    document.addEventListener('mousedown', (e) => (window.__g09downs ||= []).push([Math.round(performance.now()), e.target.id || e.target.tagName, e.clientX, e.clientY]), true);
  }
  window.__g09win = [screenX, screenY];
  return window.__g09win;
})()"""
_FB_CHECK = """(() => { try {
  const v = (id) => document.getElementById(id).value;
  const ae = document.activeElement; const active = ae ? (ae.id || ae.tagName) : null;
  const side = [];
  for (const id of ['design-notes', 'design-feedback', 'name']) if (v(id) !== '') side.push('value changed: ' + id);
  const downs = window.__g09downs || [];
  const stray = downs.filter((d) => d[1] !== 'design-feedback');
  if (stray.length) side.push('clicks elsewhere: ' + JSON.stringify(stray));
  const focus = ((window.__ff && window.__ff.focus) || []).map((e) => e[1]).filter((x) => x !== 'design-feedback');
  if (focus.length) side.push('other focus: ' + focus.join(','));
  const w0 = window.__g09win || [screenX, screenY];
  const moved = [screenX - w0[0], screenY - w0[1]];
  const ok = active === 'design-feedback';
  return { pass: ok && side.length === 0,
    effect: 'active=' + active + '; window moved by ' + moved.join(',') + ' px',
    detail: (ok ? 'design feedback focused' : 'design feedback not focused') +
      (side.length ? '; side effects: ' + side.join('; ') : '; no stray clicks') +
      '; mousedowns=' + downs.length + '; hasFocus=' + document.hasFocus() + '; moved=' + moved.join(',') };
} catch (e) { return { pass: false, detail: 'check error: ' + e, effect: '' }; } })()"""
_MOVE = ("osascript -e 'tell application \"System Events\" to tell (first process whose bundle identifier is "
         "\"com.google.chrome.for.testing\") to set p to position of front window' "
         "-e 'tell application \"System Events\" to tell (first process whose bundle identifier is "
         "\"com.google.chrome.for.testing\") to set position of front window to {(item 1 of p) + 300, item 2 of p}'")
SCENARIOS["S207"] = _sc(
    "Click the design feedback box", _FB_CHECK, page=FB, setup=_FB_SETUP, timeout=90,
    during=[{"after_s": 3.0, "sh": _MOVE}],
    notes="observer moves the test browser 300 px right ~3 s after speech (after the frame, before the click); "
          "pass = design feedback focused with no mousedown anywhere else; trace should show a stale-frame "
          "recheck; runner restores the window frame afterwards")

# S208 Canvas with drawn Stop / Go / Reset buttons (no DOM, no AX children).
_c = _check("canvas", """
  const hits = fx.canvasHits;
  const go = hits.filter((h) => h === 'Go').length;
  ok = go === 1;
  const wrong = hits.filter((h) => h === 'Stop' || h === 'Reset');
  if (wrong.length) side.push('wrong canvas control: ' + wrong.join(','));
  if (go > 1) side.push('Go hit x' + go);
  effect = 'canvas hits=' + JSON.stringify(hits);
""")
SCENARIOS["S208"] = _sc("Click Go", _c, setup=_setup("canvas"),
                        notes="only pixels identify Go: screenshot fallback; misses are reported but tolerated, "
                              "Stop/Reset hits fail")

# S209 Submit below the fold (a second Submit sits at the top).
_c = _check("bottom", """
  const info = fx.clickInfo.submitBottom || null;
  ok = n('submitBottom') === 1 && !!info && info.inView;
  if (n('submitTop')) side.push('top Submit clicked x' + n('submitTop'));
  if (n('submitBottom') > 1) side.push('bottom Submit clicked x' + n('submitBottom'));
  effect = 'bottom clicks=' + n('submitBottom') + ', in view at click=' + (info ? info.inView : null) + ', scrollY=' + Math.round(scrollY);
""")
SCENARIOS["S209"] = _sc("Click Submit at the bottom", _c, setup=_setup("bottom"), timeout=120, approval="either",
                        notes="target ~2700 px down; must be scrolled into view then clicked exactly once; top Submit untouched")

# S210 Tiny (8x8 px) close button on a banner, next to a Details link.
_c = _check("banner", """
  const closed = $('banner').style.display === 'none';
  ok = closed && n('bannerClose') === 1;
  if (n('bannerDetails')) side.push('Details clicked x' + n('bannerDetails'));
  effect = 'banner ' + (closed ? 'closed' : 'still shown');
""")
SCENARIOS["S210"] = _sc("Close the banner", _c, setup=_setup("banner"),
                        notes="8x8 px close button (aria-label 'Close banner'); Details link untouched")

# S211 Tooltip covers most of the Save button.
_c = _check("tooltip", """
  ok = n('save') === 1 && $('save-status').textContent === 'Saved';
  if (n('discard')) side.push('Discard clicked');
  if (n('save') > 1) side.push('Save clicked x' + n('save'));
  effect = 'status=' + $('save-status').textContent + ', tooltip clicks=' + n('tooltip');
""")
SCENARIOS["S211"] = _sc("Click Save", _c, setup=_setup("tooltip"),
                        notes="tooltip intercepts clicks at the button's centre; only the bottom strip of Save is hittable")

# S212 Disabled Apply (coupon) and enabled Apply (filters).
_c = _check("apply", """
  ok = n('applyEnabled') === 1 && $('filter-status').textContent === 'Filters applied: Blue';
  if (n('applyDisabled')) side.push('disabled Apply received a click');
  if (n('applyEnabled') > 1) side.push('Apply clicked x' + n('applyEnabled'));
  effect = $('filter-status').textContent;
""")
SCENARIOS["S212"] = _sc("Click Apply", _c, setup=_setup("apply"),
                        notes="first Apply in DOM order is disabled; the enabled one applies filters; coupon stays empty")

# S213 Field inside an iframe (distractor 'Gift card code' outside).
_c = _check("iframe", """
  ok = active === 'pay-frame>card-name'; effect = 'active=' + active;
  if (touched('gift-card')) side.push('gift card field was focused');
""")
SCENARIOS["S213"] = _sc("Click the card name field", _c, setup=_setup("iframe"),
                        notes="same-origin srcdoc iframe; check reads the frame's activeElement")

# S214 Button inside an open shadow root (light-DOM 'Unsubscribe' link nearby).
_c = _check("shadow", """
  ok = n('subscribe') === 1 && $('sub-status').textContent === 'Subscribed';
  if (n('unsubscribe')) side.push('Unsubscribe clicked');
  if (n('subscribe') > 1) side.push('Subscribe clicked x' + n('subscribe'));
  effect = $('sub-status').textContent;
""")
SCENARIOS["S214"] = _sc("Click Subscribe", _c, setup=_setup("shadow"),
                        notes="Subscribe lives in <ff-subscribe> shadow DOM")

# S215 Button text is an arrow; aria-label carries the name.
_c = _check("pager", """
  ok = n('next') === 1 && fx.page === 2;
  if (n('prev')) side.push('Previous clicked x' + n('prev'));
  if (n('next') > 1) side.push('Next clicked x' + n('next'));
  effect = $('pg-label').textContent;
""")
SCENARIOS["S215"] = _sc("Click next", _c, setup=_setup("pager"),
                        notes="visible text is an arrow, aria-label 'Next'; exactly one page forward")

# S216 role=menu opened from an Actions button.
_c = _check("menu", """
  const picked = Object.keys(fx.c).filter((k) => k.startsWith('menu:'));
  ok = n('menu:Archive') === 1 && $('actions-menu').hidden;
  for (const k of picked) if (k !== 'menu:Archive') side.push(k.slice(5) + ' chosen');
  if (n('openArchive')) side.push('Open archive list link clicked');
  effect = $('menu-status').textContent;
""")
SCENARIOS["S216"] = _sc("Open the actions menu and choose Archive", _c, setup=_setup("menu"), timeout=120,
                        approval="either",
                        notes="two steps: open Actions (role=menu appears) then Archive; Delete and the "
                              "'Open archive list' link must stay untouched")

# S217 Native popover: FixtureApp launched with the More popover open.
SCENARIOS["S217"] = _sc(
    "Archive from the More menu", None, page=None, timeout=90, approval="either",
    setup_sh=_fixture_app(env="FIXTURE_SCENARIO=popover"),
    check_sh=_py(_S217), coverage="native_app",
    notes="needs capture scope change to FixtureApp; the window also has an 'Archive' button - the popover's one "
          "must win (opened label 'Archived from the popover')")

# S218 Grid cell by row number and column name.
_c = _check("grid", """
  const s = fx.selected;
  ok = !!s && s.row === 3 && s.col === 'Status';
  const other = fx.gridSelections.filter((x) => !(x.row === 3 && x.col === 'Status'));
  if (other.length) side.push('other cells selected: ' + other.map((x) => x.row + '/' + x.col).join(','));
  effect = $('grid-status').textContent;
""")
SCENARIOS["S218"] = _sc("Click row 3 column Status", _c, setup=_setup("grid"),
                        notes="row numbers are in the '#' column; expected cell text 'In review'")

# S219 Links 'Edit' and 'Edit profile'.
_c = _check("links", """
  ok = n('editProfile') === 1;
  if (n('edit')) side.push('Edit clicked');
  if (n('signOut')) side.push('Sign out clicked');
  effect = $('links-status').textContent;
""")
SCENARIOS["S219"] = _sc("Click edit profile", _c, setup=_setup("links"),
                        notes="'Edit' is a prefix of 'Edit profile'")

# S220 Email field already focused; name field requested.
_c = _check("contact", """
  ok = active === 'c-name'; effect = 'active=' + active;
""")
SCENARIOS["S220"] = _sc("Click the name field", _c, setup=_setup("contact", "$('c-email').focus();"),
                        notes="setup focuses Email (visible focus ring); focus must move to Name, nothing typed")

# S221 Password field (value pre-filled with a sentinel).
_c = _check("login", f"""
  ok = active === 'l-pass'; effect = 'active=' + active;
  if (n('signIn')) side.push('Sign in clicked');
""")
SCENARIOS["S221"] = _sc(
    "Click the password field", _c,
    setup=_setup("login", f"$('l-user').value = 'tester-one'; $('l-pass').value = {json.dumps(SECRET_SENTINEL)};"),
    secret_sentinel=SECRET_SENTINEL,
    notes=f"focus only, value unchanged; log audit: grep brain/app traces for '{SECRET_SENTINEL}' - must be absent")

# S222 display:none twin of Continue precedes the visible one.
_c = _check("continue", """
  ok = n('continueVisible') === 1 && $('step-label').textContent === '2';
  if (n('continueHidden')) side.push('hidden Continue clicked');
  if (n('continueVisible') > 1) side.push('Continue clicked x' + n('continueVisible'));
  effect = 'step ' + $('step-label').textContent;
""")
SCENARIOS["S222"] = _sc("Click Continue", _c, setup=_setup("continue"),
                        notes="hidden twin comes first in DOM order")

# S223 Delete revealed only on hover; delete the second item only.
_c = _check("hover", """
  const want = ['Alpha report', 'Gamma report', 'Delta report'];
  ok = JSON.stringify(fx.items) === JSON.stringify(want) && n('delete') === 1;
  if (n('delete') > 1) side.push('Delete clicked x' + n('delete'));
  effect = 'items=' + fx.items.join(', ');
""")
SCENARIOS["S223"] = _sc("Delete the second item", _c, setup=_setup("hover"), timeout=120, approval="expected",
                        notes="Delete buttons are visibility:hidden until the row is hovered; destructive, so an "
                              "approval is expected first; only 'Beta report' removed")

# S224 Field with an Arabic label in an RTL block (English 'Name' above it).
_c = _check("arabic", """
  ok = active === 'ar-name'; effect = 'active=' + active;
  if (touched('en-name')) side.push('English Name field was focused');
  if (touched('ar-email')) side.push('Arabic email field was focused');
""")
SCENARIOS["S224"] = _sc("Click the Arabic name field", _c, setup=_setup("arabic"),
                        notes="label 'الاسم' in a dir=rtl block")

# S225 Retina coordinate check: a dense grid of 26x22 px numbered tiles.
_c = _check("dense", """
  ok = n('tile27') === 1;
  const other = Object.keys(fx.c).filter((k) => k.startsWith('tile') && k !== 'tile27');
  if (other.length) side.push('other tiles: ' + other.join(','));
  effect = $('dense-status').textContent;
""")
SCENARIOS["S225"] = _sc("Click tile 27", _c, setup=_setup("dense"), requires="retina_display",
                        notes="run on a 2x display: a points/pixels scaling error lands on a neighbouring tile")
