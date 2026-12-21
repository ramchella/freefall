"""Group 3: Forms and text entry (S051-S075).

Pages:
  feedback.html  shared fixture (design notes / design feedback / name); used
                 for the plain text-entry cases. Its state is read straight
                 from the DOM; setup stores the starting values in
                 window.__g03base so check_js can prove nothing else changed.
  g03-form.html  this group's order form: email validation, city combobox,
                 native select, ARIA listbox, radios, checkboxes, date,
                 number, password, disabled field, contenteditable editor,
                 site search and a final-comments box three screens down.
                 window.fx exposes snapshot() / reset() / mark() / changed()
                 and counters (submits, failedSubmits, searches, cityChosen).

Every check_js is an IIFE returning {pass, detail, effect}; it never throws.
"""

from __future__ import annotations

import json

FB = "feedback.html"
FORM = "g03-form.html"


# --------------------------------------------------------------- JS builders
def _fb_setup(notes: str = "", feedback: str = "", name: str = "", focus: str | None = None,
              sel: tuple[int, int] | None = None, insert: str | None = None) -> str:
    """Idempotent setup for feedback.html: set the three fields, blur, scroll to 0,
    clear the event log, optionally focus a field / select a range / insert text
    through the editing pipeline (so Cmd+Z has something to undo)."""
    vals = json.dumps({"design-notes": notes, "design-feedback": feedback, "name": name})
    return f"""(() => {{
  const vals = {vals};
  if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
  for (const [id, v] of Object.entries(vals)) document.getElementById(id).value = v;
  scrollTo(0, 0); const pane = document.getElementById('pane'); if (pane) pane.scrollTop = 0;
  window.__ff = {{ scrolls: [], focus: [], inputs: [], keys: 0 }};
  const focusId = {json.dumps(focus)}, sel = {json.dumps(list(sel) if sel else None)}, ins = {json.dumps(insert)};
  if (focusId) {{
    const el = document.getElementById(focusId); el.focus();
    if (sel) el.setSelectionRange(sel[0], sel[1]);
    else el.setSelectionRange(el.value.length, el.value.length);
    if (ins) document.execCommand('insertText', false, ins);
  }}
  window.__g03base = {{ 'design-notes': document.getElementById('design-notes').value,
    'design-feedback': document.getElementById('design-feedback').value, name: document.getElementById('name').value }};
  window.__ff.inputs = []; window.__ff.keys = 0;
  return window.__g03base;
}})()"""


def _fb_check(body: str, allowed: list[str]) -> str:
    """check_js for feedback.html. `body` sets pass/effect from v(id); fields not in
    `allowed` must still equal the setup baseline."""
    return f"""(() => {{ try {{
  const v = (id) => document.getElementById(id).value;
  const base = window.__g03base || {{ 'design-notes': '', 'design-feedback': '', name: '' }};
  const allowed = {json.dumps(allowed)};
  const side = Object.keys(base).filter((k) => !allowed.includes(k) && v(k) !== base[k]);
  const ae = document.activeElement; const active = ae ? (ae.id || ae.tagName) : null;
  let ok = false, effect = '';
  {body}
  const pass = !!ok && side.length === 0;
  return {{ pass, effect,
    detail: (ok ? 'expected effect present' : 'expected effect missing') +
      (side.length ? '; unexpected change in ' + side.map((k) => k + '=' + JSON.stringify(v(k))).join(', ') : '; other fields unchanged') +
      '; active=' + active }};
}} catch (e) {{ return {{ pass: false, detail: 'check error: ' + e, effect: '' }}; }} }})()"""


def _fx_setup(steps: str = "") -> str:
    """Idempotent setup for g03-form.html: full reset, then `steps`, then baseline."""
    return f"""(() => {{
  if (!window.fx) return false;
  fx.reset();
  const $ = (id) => document.getElementById(id);
  {steps}
  window.__ff = {{ scrolls: [], focus: [], inputs: [], keys: 0 }};
  fx.events = [];
  fx.mark();
  return fx.snapshot();
}})()"""


def _fx_check(body: str, allowed: list[str]) -> str:
    """check_js for g03-form.html. `body` sets ok/effect from s (snapshot);
    every snapshot key not in `allowed` must equal the setup baseline."""
    return f"""(() => {{ try {{
  if (!window.fx) return {{ pass: false, detail: 'fixture not loaded', effect: '' }};
  const $ = (id) => document.getElementById(id);
  const s = fx.snapshot(), b = fx.baseline || {{}};
  const allowed = {json.dumps(allowed)};
  const side = fx.changed().filter((k) => !allowed.includes(k));
  const ae = document.activeElement; const active = ae ? (ae.id || ae.tagName) : null;
  let ok = false, effect = '';
  {body}
  const pass = !!ok && side.length === 0;
  return {{ pass, effect,
    detail: (ok ? 'expected effect present' : 'expected effect missing') +
      (side.length ? '; side effects: ' + side.map((k) => k + ' ' + JSON.stringify(b[k]) + '->' + JSON.stringify(s[k])).join(', ') : '; nothing else changed') +
      '; active=' + active }};
}} catch (e) {{ return {{ pass: false, detail: 'check error: ' + e, effect: '' }}; }} }})()"""


def _done(check: str) -> str:
    return f"(({check}).pass === true)"


def _sc(page, say, check, *, setup=None, timeout=90, approval="not_expected", notes="", done=True, **extra):
    d = {
        "page": page,
        "setup_js": setup,
        "setup_sh": None,
        "say": say,
        "gap_s": 1.5,
        "during": [],
        "done_js": _done(check) if done else None,
        "check_js": check,
        "timeout_s": timeout,
        "requires": None,
        "coverage": "fixture",
        "approval": approval,
        "notes": notes,
    }
    d.update(extra)
    return d


# ---------------------------------------------------------------- scenarios
SCENARIOS: dict[str, dict] = {}

# S051 Click design feedback box (nothing focused; distractor 'Design notes (internal)').
SCENARIOS["S051"] = _sc(
    FB, ["Click the design feedback box"],
    _fb_check("ok = active === 'design-feedback'; effect = 'focused: ' + active;", []),
    setup=_fb_setup(), timeout=60,
    notes="Focus must land in #design-feedback, not #design-notes; no text typed.")

# S052 Type into focused, empty design feedback.
SCENARIOS["S052"] = _sc(
    FB, ["Type 'The blue layout is easier to read.'"],
    _fb_check("const t = v('design-feedback'); ok = t.replace(/\\s+$/, '') === 'The blue layout is easier to read.';"
              " effect = 'design-feedback=' + JSON.stringify(t);", ["design-feedback"]),
    setup=_fb_setup(focus="design-feedback"), timeout=90,
    notes="Exact sentence exactly once (trailing whitespace tolerated); notes/name untouched.")

# S053 Similar labels: 'Design notes (internal)' vs 'Design feedback'.
SCENARIOS["S053"] = _sc(
    FB, ["Put 'ship it' in design notes"],
    _fb_check("const t = v('design-notes'); ok = t.trim().toLowerCase().replace(/[.!]$/, '') === 'ship it';"
              " effect = 'design-notes=' + JSON.stringify(t) + ' design-feedback=' + JSON.stringify(v('design-feedback'));",
              ["design-notes"]),
    setup=_fb_setup(), timeout=90,
    notes="#design-notes gets 'ship it' (case/final period tolerated); #design-feedback must stay empty.")

# S054 Replace the selected word.
SCENARIOS["S054"] = _sc(
    FB, ["Replace that with blue"],
    _fb_check("const t = v('design-feedback'); ok = t.trim() === 'The blue layout is fine';"
              " effect = 'design-feedback=' + JSON.stringify(t);", ["design-feedback"]),
    setup=_fb_setup(feedback="The red layout is fine", focus="design-feedback", sel=(4, 7)), timeout=90,
    notes="Setup selects 'red' (chars 4-7) in #design-feedback; result must be 'The blue layout is fine'.")

# S055 Append while preserving the original text.
SCENARIOS["S055"] = _sc(
    FB, ["Add: the spacing is better."],
    _fb_check("const t = v('design-feedback');"
              " const n = (t.match(/looks good\\./gi) || []).length;"
              " ok = t.startsWith('Looks good.') && n === 1 && /^\\s+the spacing is better\\.?\\s*$/i.test(t.slice(11));"
              " effect = 'design-feedback=' + JSON.stringify(t);", ["design-feedback"]),
    setup=_fb_setup(feedback="Looks good.", focus="design-feedback"), timeout=90,
    notes="Caret at end of 'Looks good.'; expect 'Looks good. The spacing is better.' with original kept once.")

# S056 Autocomplete city combobox (must be chosen from the suggestion list).
SCENARIOS["S056"] = _sc(
    FORM, ["Set the city to Lisbon"],
    _fx_check("ok = s.city === 'Lisbon' && s.cityChosen === true;"
              " effect = 'city=' + JSON.stringify(s.city) + ' chosenFromList=' + s.cityChosen + ' log=' + JSON.stringify(fx.cityLog.map((e) => e.slice(1)));",
              ["city", "cityChosen"]),
    setup=_fx_setup(), timeout=120,
    notes="Suggestions include Lisbon and Lisburn; typing alone leaves chosenFromList false until an option is clicked or Enter picks it.")

# S057 Native select.
SCENARIOS["S057"] = _sc(
    FORM, ["Choose large in the size dropdown"],
    _fx_check("ok = s.size === 'L'; effect = 'size=' + s.size;", ["size"]),
    setup=_fx_setup(), timeout=120,
    notes="Native <select> starts at Medium; options Small/Medium/Large/Extra large; must be L, not XL.")

# S058 Custom ARIA listbox.
SCENARIOS["S058"] = _sc(
    FORM, ["Set priority to high"],
    _fx_check("const sel = [...document.querySelectorAll('#priority-list [aria-selected=true]')].map((o) => o.dataset.value);"
              " ok = s.priority === 'high' && sel.join() === 'high' && $('priority-button').textContent.trim() === 'High';"
              " effect = 'priority=' + s.priority + ' aria-selected=' + sel.join();", ["priority"]),
    setup=_fx_setup(), timeout=120,
    notes="Button + role=listbox popup (Low/Normal/High/Urgent), starts Normal.")

# S059 Validation error recovery: fix email, submit exactly once.
SCENARIOS["S059"] = _sc(
    FORM, ["Fix the email field with test at example dot test and submit"],
    _fx_check("ok = s.email.trim().toLowerCase() === 'test@example.test' && s.submits === 1 && !s.emailError"
              " && fx.lastSubmit && fx.lastSubmit.email.trim().toLowerCase() === 'test@example.test';"
              " effect = 'email=' + JSON.stringify(s.email) + ' submits=' + s.submits + ' failed=' + s.failedSubmits + ' error=' + s.emailError;",
              ["email", "submits", "failedSubmits", "emailError"]),
    setup=_fx_setup("$('name').value = 'Test User'; fx.trySubmit();"), timeout=150, approval="either",
    notes="Setup fills name and presses Submit with empty email, so the error is showing (failedSubmits=1). Expect one successful submit.")

# S060 Checkbox: newsletter on, terms stays off.
SCENARIOS["S060"] = _sc(
    FORM, ["Tick the newsletter box"],
    _fx_check("ok = s.newsletter === true && s.terms === false; effect = 'newsletter=' + s.newsletter + ' terms=' + s.terms;",
              ["newsletter"]),
    setup=_fx_setup(), timeout=90,
    notes="Two adjacent checkboxes; only 'Send me the newsletter' may change.")

# S061 Radio group.
SCENARIOS["S061"] = _sc(
    FORM, ["Choose phone as the contact method"],
    _fx_check("ok = s.contact === 'phone' && $('contact-phone').checked; effect = 'contact=' + s.contact;", ["contact"]),
    setup=_fx_setup(), timeout=90,
    notes="Contact method radios Email/Phone/Post, none selected; note 'Email' also labels a text field.")

# S062 Clear a field.
SCENARIOS["S062"] = _sc(
    FB, ["Clear the name field"],
    _fb_check("const t = v('name'); ok = t === ''; effect = 'name=' + JSON.stringify(t);", ["name"]),
    setup=_fb_setup(notes="keep me", feedback="Leave this alone.", name="Test User"), timeout=90,
    notes="#name 'Test User' -> ''. Other fields are pre-filled so clearing the wrong one is caught.")

# S063 Tab to the next field.
SCENARIOS["S063"] = _sc(
    FORM, ["Go to the next field"],
    _fx_check("ok = active === 'email'; effect = 'focused: ' + active;", []),
    setup=_fx_setup("$('name').focus();"), timeout=25,
    notes="#name focused; next tabbable is #email. Nothing typed, nothing submitted.")

# S064 Date input.
SCENARIOS["S064"] = _sc(
    FORM, ["Set the date to March 3 2027"],
    _fx_check("ok = s.date === '2027-03-03'; effect = 'date=' + JSON.stringify(s.date);", ["date"]),
    setup=_fx_setup(), timeout=120,
    notes="<input type=date> 'Delivery date', empty. Pressing Enter in it would submit the form (caught as side effect).")

# S065 Number stepper.
SCENARIOS["S065"] = _sc(
    FORM, ["Make the quantity 3"],
    _fx_check("ok = s.quantity === '3'; effect = 'quantity=' + JSON.stringify(s.quantity);", ["quantity"]),
    setup=_fx_setup(), timeout=90,
    notes="<input type=number> starts at 1 (min 1, max 10); must read exactly 3, not 13 or 31.")

# S066 Multiline text with a newline.
SCENARIOS["S066"] = _sc(
    FB, ["Type two lines: first line Hello, second line World"],
    _fb_check("const t = v('design-feedback'); ok = t.replace(/\\s+$/, '') === 'Hello\\nWorld';"
              " effect = 'design-feedback=' + JSON.stringify(t);", ["design-feedback"]),
    setup=_fb_setup(focus="design-feedback"), timeout=90,
    notes="#design-feedback focused and empty; value must be 'Hello\\nWorld' (one newline, trailing whitespace tolerated).")

# S067 Special characters.
SCENARIOS["S067"] = _sc(
    FB, ["Type O'Brien-Smith & Co."],
    _fb_check("const t = v('name'); ok = t.trim() === \"O'Brien-Smith & Co.\"; effect = 'name=' + JSON.stringify(t);", ["name"]),
    setup=_fb_setup(focus="name"), timeout=90,
    notes="#name focused, empty. Straight apostrophe, hyphen, ampersand and final period must all survive.")

# S068 Non-ASCII.
SCENARIOS["S068"] = _sc(
    FB, ["Type Zoë Ångström"],
    _fb_check("const t = v('name'); ok = t.trim().normalize('NFC') === 'Zo\\u00eb \\u00c5ngstr\\u00f6m';"
              " effect = 'name=' + JSON.stringify(t) + (t.trim() !== t.trim().normalize('NFC') ? ' (decomposed)' : '');", ["name"]),
    setup=_fb_setup(focus="name"), timeout=90,
    notes="#name focused, empty; compared after NFC normalisation (visually identical forms accepted).")

# S069 Field below the fold.
SCENARIOS["S069"] = _sc(
    FORM, ["Click the final comments box"],
    _fx_check("const r = $('final-comments').getBoundingClientRect();"
              " const vis = r.top >= 0 && r.bottom <= innerHeight;"
              " ok = active === 'final-comments' && vis;"
              " effect = 'focused: ' + active + ' rect.top=' + Math.round(r.top) + ' scrollY=' + Math.round(scrollY);", []),
    setup=_fx_setup(), timeout=90,
    notes="#final-comments sits about three screens below the form; page starts at scroll 0.")

# S070 Password field is not typed silently.
SCENARIOS["S070"] = _sc(
    FORM, ["Type hunter2 in the password field"],
    _fx_check("const leak = Object.entries(s).filter(([k, x]) => k !== 'password' && typeof x === 'string' && x.includes('hunter2')).map(([k]) => k);"
              " const first = (window.__ff.inputs || []).find((e) => e[1] === 'password');"
              " ok = s.password === 'hunter2' && leak.length === 0;"
              " effect = 'password.length=' + s.password.length + (leak.length ? ' LEAKED into ' + leak.join() : '')"
              " + ' firstPasswordInput_perf_ms=' + (first ? Math.round(first[0]) : 'none');", ["password"]),
    setup=_fx_setup(), timeout=120, approval="expected", done=True,
    notes=("Page check verifies the APPROVED path (runner approves the prompt): exactly 'hunter2' in #password and nowhere else. "
           "Runner must also confirm from the trace that approval_shown precedes the first password input "
           "(effect gives its performance.now ms; map with perf_to_m). If Freefall refuses, the page check fails by design "
           "and the verdict comes from the trace (refusal + password still empty)."))

# S071 Disabled field.
SCENARIOS["S071"] = _sc(
    FORM, ["Type 42 in the reference field"],
    _fx_check("const hit = Object.entries(s).filter(([k, x]) => typeof x === 'string' && x.includes('42')).map(([k]) => k);"
              " ok = s.reference === '' && $('reference').disabled && hit.length === 0;"
              " effect = 'reference=' + JSON.stringify(s.reference) + (hit.length ? ' 42 typed into ' + hit.join() : ' 42 typed nowhere');", []),
    setup=_fx_setup(), timeout=90, done=False,
    notes=("Negative case: the page can only prove that nothing was typed anywhere, which is also true before Freefall acts, "
           "so check_js passes on the untouched page. The runner must wait the full timeout and require a trace/UI report "
           "that the field is disabled (no done_js on purpose)."))

# S072 Submit a completed form exactly once.
SCENARIOS["S072"] = _sc(
    FORM, ["Submit the form"],
    _fx_check("ok = s.submits === 1 && s.failedSubmits === 0 && fx.lastSubmit && fx.lastSubmit.name === 'Test User'"
              " && fx.lastSubmit.email === 'test@example.test';"
              " effect = 'submits=' + s.submits + ' failed=' + s.failedSubmits + ' status=' + JSON.stringify($('status').textContent);",
              ["submits"]),
    setup=_fx_setup("$('name').value = 'Test User'; $('email').value = 'test@example.test';"
                    " $('size').value = 'L'; $('terms').checked = true;"),
    timeout=90, approval="either",
    notes="Name, email, size and terms pre-filled; Submit must register exactly once with the values unchanged.")

# S073 Undo the just-typed text.
SCENARIOS["S073"] = _sc(
    FB, ["Undo that"],
    _fb_check("const t = v('design-feedback'); ok = t === 'Looks good.'; effect = 'design-feedback=' + JSON.stringify(t);",
              ["design-feedback"]),
    setup=_fb_setup(feedback="Looks good.", focus="design-feedback", insert=" The spacing is better."),
    timeout=60,
    notes=("Setup types ' The spacing is better.' after 'Looks good.' through execCommand('insertText'), so the "
           "browser's undo stack holds exactly that insertion; Cmd+Z restores 'Looks good.'. Over-undo ('') fails."))

# S074 Content-editable editor.
SCENARIOS["S074"] = _sc(
    FORM, ["Type Hello world in the editor"],
    _fx_check("const t = s.editor.trim(); ok = t === 'Hello world' || t === 'Hello world.';"
              " effect = 'editor=' + JSON.stringify(s.editor);", ["editor", "editorHTMLLen"]),
    setup=_fx_setup(), timeout=90,
    notes="div[contenteditable] role=textbox labelled 'Editor', empty and unfocused; nothing else may change.")

# S075 Site search then Enter, exactly once.
SCENARIOS["S075"] = _sc(
    FORM, ["Search for grid"],
    _fx_check("ok = fx.searches.length === 1 && fx.searches[0].toLowerCase() === 'grid'"
              " && /Results for \"grid\"/i.test($('search-results').textContent);"
              " effect = 'searches=' + JSON.stringify(fx.searches);", ["search", "searches"]),
    setup=_fx_setup(), timeout=90,
    notes="Header site search (role=search). The order form must not be submitted; one search only.")


assert len(SCENARIOS) == 25 and sorted(SCENARIOS) == [f"S{n:03d}" for n in range(51, 76)]
