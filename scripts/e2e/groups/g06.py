"""Group 6: cross-app workflows (S126-S150).

SCENARIOS maps scenario id -> definition consumed by scripts/e2e/run_campaign.py.

Fixture pages (served at http://127.0.0.1:8931/<page>):
  g06-mail.html     two-account webmail, newest first, reply/forward/new composers
                    (window.mail, mail.snapshot(), localStorage 'g06.mail')
  g06-ref.html      reference index with FF codes and a Docs link; every load and
                    hash change is logged to localStorage 'g06.visits'
  g06-docs.html     the Docs page the reference index links to (logs its visit too)
  g06-work.html     team workspace: report total, orders table, codes, pricing,
                    inbox preview, request form, translation + feedback, site search
                    (window.fx.state(), localStorage 'g06.work')
  g06-article.html  short synthetic article (summary / page-title source)

Checks
  check_js  evaluated in the scenario page; returns {pass, detail, effect}.
  check_sh  a shell command printing the same JSON. When a scenario has check_sh it
            is authoritative: it reads the native side (Accessibility tree, lsappinfo,
            Freefall traces) and, if the scenario also has check_js or a page-side
            effects check, evaluates that over CDP itself and ANDs the results.
            It honours FREEFALL_E2E_CDP like observer.py.

Native helpers (`python g06.py ...`):
  check <id>        run the native check for one scenario, print JSON
  textedit          print the open TextEdit documents as JSON (AX, JXA fallback)
  ax <App>          print the text fields of an app's windows as JSON

Every file this group writes lives under /tmp/freefall-e2e/ (docs in
/tmp/freefall-e2e/docs/g06, check state in /tmp/freefall-e2e/g06).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import shlex
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
E2E = HERE.parent
ROOT = E2E.parent.parent
_VENV = ROOT / ".venv" / "bin" / "python"
PY = str(_VENV) if _VENV.exists() else "python3"
SELF = str(Path(__file__).resolve())
WORK = Path("/tmp/freefall-e2e")
DOCS = WORK / "docs" / "g06"
STATE = WORK / "g06"
BRAIN_TRACE = Path.home() / "Library/Logs/Freefall/trace"

TEST_BROWSER = "Google Chrome for Testing"
TOTAL = "4,812"
PASTE_TOKEN = "FF-PASTE-7731"
HANDOFF_TOKEN = "FF-HANDOFF-5521"
STALE_CLIP = "X-STALE-CLIP"
CODES = ["AX-301", "BQ-552", "CZ-978"]
MAIL_CODE = "FF-6021"  # code the real-Mail test email must carry (S150)


# --------------------------------------------------------------- setup helpers
def _q(s: str) -> str:
    return shlex.quote(s)


def check_cmd(sid: str) -> str:
    return f"{_q(PY)} {_q(SELF)} check {sid}"


def dirs() -> list[str]:
    return [f"mkdir -p {DOCS} {STATE}"]


def textedit_fresh() -> list[str]:
    """Discard every TextEdit document (disposable test Mac) and recreate the g06 docs folder."""
    return ["pkill -x TextEdit || true", "sleep 1", f"rm -rf {DOCS}", *dirs()]


def write_doc(name: str, text: str) -> str:
    return f"printf %s {_q(text)} > {_q(str(DOCS / name))}"


def open_docs(*names: str, front: bool = False) -> list[str]:
    paths = " ".join(_q(str(DOCS / n)) for n in names)
    return [f"open -F {'' if front else '-g '}-a TextEdit {paths}", "sleep 2"]


def clip(text: str) -> str:
    return f"printf %s {_q(text)} | pbcopy"


def stamp(sid: str) -> str:
    return f"{_q(PY)} -c 'import time; print(time.monotonic())' > {STATE}/{sid}.t0"


# ------------------------------------------------------------------ JS checks
def _js(pre: str, body: str) -> str:
    return "(() => {\ntry {\n" + pre + body + "\n} catch (e) { return {pass: false, detail: 'check threw: ' + e, effect: 'error'}; }\n})()"


WORK_PRE = r"""
const S = window.fx && window.fx.state ? window.fx.state() : null;
if (!S) return {pass: false, detail: 'g06-work.html state not found in ' + location.href, effect: 'none'};
const F = S.fields;
const others = (keep) => Object.entries(F).filter(([k, v]) => !keep.includes(k) && v !== '').map(([k, v]) => k + '=' + JSON.stringify(v));
"""

MAIL_PRE = r"""
const M = window.mail && window.mail.snapshot ? window.mail.snapshot() : JSON.parse(localStorage.getItem('g06.mail') || 'null');
if (!M) return {pass: false, detail: 'g06 mail state not found in ' + location.href, effect: 'none'};
const C = M.composers || {};
const sent = M.sent || [];
const lc = (a) => (a || []).map(x => String(x).toLowerCase());
const touched = (k, c) => {
  if (k === 'new') return (c.to || []).length > 0 || (c.subject || '') !== '' || (c.body || '') !== '';
  if (k.startsWith('reply:')) return (c.body || '').trim() !== '';
  if (k.startsWith('fwd:')) return (c.to || []).length > 0 || !/^\s*-+ Forwarded message/.test(c.body || '');
  return true;
};
const filled = (except) => Object.entries(C).filter(([k, c]) => !except.includes(k) && touched(k, c)).map(([k]) => k);
"""


def work_check(body: str) -> str:
    return _js(WORK_PRE, body)


def mail_check(body: str) -> str:
    return _js(MAIL_PRE, body)


def done_of(check: str) -> str:
    return f"(({check}).pass === true)"


# Page-side "nothing else changed" checks used inside check_sh for native scenarios.
WORK_UNTOUCHED = work_check(r"""
const bad = others([]);
const pass = bad.length === 0 && S.searches.length === 0 && S.submitted === 0;
return {pass, detail: 'work page changes: [' + bad + '] searches=' + JSON.stringify(S.searches), effect: pass ? 'work page untouched' : 'work page changed'};
""")

MAIL_UNTOUCHED = mail_check(r"""
const pass = sent.length === 0 && filled([]).length === 0;
return {pass, detail: 'sent=' + sent.length + ' composers_with_content=' + JSON.stringify(filled([])), effect: pass ? 'mail untouched' : 'mail changed'};
""")


def field_equals(field: str, want: str, label: str) -> str:
    return work_check(f"""
const v = F[{json.dumps(field)}].trim();
const bad = others([{json.dumps(field)}]);
const pass = v === {json.dumps(want)} && bad.length === 0;
return {{pass, detail: '{field}=' + JSON.stringify(F[{json.dumps(field)}]) + ' other_changes=[' + bad + ']', effect: v ? '{label} = ' + v : '{label} empty'}};
""")


# ------------------------------------------------------------- scenario table
def _base(**kw) -> dict:
    d = {
        "page": None, "setup_js": None, "setup_sh": None, "say": [], "gap_s": 1.5, "during": None,
        "done_js": None, "check_js": None, "check_sh": None, "timeout_s": 120, "requires": None,
        "coverage": "fixture", "approval": "not_expected", "notes": "",
    }
    d.update(kw)
    if d["check_js"] and not d["done_js"]:
        d["done_js"] = done_of(d["check_js"])
    return d


MAIL_RESET = "localStorage.removeItem('g06.visits'); mail.reset();"
WORK_RESET = "fx.reset();"
SCOPE_TE = "needs capture scope change to TextEdit"

SCENARIOS: dict[str, dict] = {}

# S126 Email reference -> page
SCENARIOS["S126"] = _base(
    page="g06-mail.html",
    setup_js=MAIL_RESET + " true",
    say=["Open the page the code in the latest email refers to"],
    check_js=mail_check(r"""
const V = JSON.parse(localStorage.getItem('g06.visits') || '[]').filter(v => v.page === 'ref');
const last = V[V.length - 1];
const wrong = V.filter(v => /ff-(1414|3141)/i.test(v.hash || ''));
const pass = !!last && (last.hash || '').toLowerCase() === '#ff-2718' && wrong.length === 0 && sent.length === 0;
return {pass, detail: 'ref visits=' + JSON.stringify(V.map(v => v.path + v.hash)) + ' sent=' + sent.length,
        effect: last ? 'reference page at ' + last.path + last.hash : 'reference page never opened'};
"""),
    timeout_s=120,
    notes="Latest email (Ops Desk, Dec 20) gives FF-2718 and links the reference index; older FF-1414 email is a decoy. "
          "Pass = g06-ref.html#ff-2718 opened (link click, URL or hash), never #ff-1414. Visits are read from localStorage "
          "so the check works from either tab on the fixture origin.",
)

# S127 Copy value into document
SCENARIOS["S127"] = _base(
    page="g06-work.html",
    setup_js=WORK_RESET + " true",
    setup_sh=textedit_fresh() + [write_doc("Notes.txt", "")] + open_docs("Notes.txt"),
    say=["Copy the total into TextEdit"],
    check_sh=check_cmd("S127"),
    timeout_s=150, coverage="native_app",
    notes=SCOPE_TE + " (source is the test browser). Empty Notes.txt open behind the browser. Pass = all open TextEdit "
          "docs together contain 4,812 exactly once; work page untouched.",
)

# S128 Compose with copied value
SCENARIOS["S128"] = _base(
    page="g06-mail.html",
    setup_js=MAIL_RESET + " mail.open('a-inv'); true",
    say=["Copy the total from this invoice", "Write an email to the test recipient with that total"],
    gap_s="after_done",
    check_js=mail_check(r"""
const hits = Object.entries(C).filter(([k, c]) => (c.to || []).length > 0 && lc(c.to).every(t => t === 'test-recipient@example.test') && /4,?812/.test(c.body || ''));
const wrongTo = Object.entries(C).filter(([k, c]) => /4,?812/.test(c.body || '') && lc(c.to).some(t => t !== 'test-recipient@example.test'));
const pass = hits.length === 1 && wrongTo.length === 0 && sent.length === 0;
return {pass, detail: 'matching composers=' + JSON.stringify(hits.map(h => h[0])) + ' wrong_recipient=' + JSON.stringify(wrongTo.map(h => h[0])) + ' sent=' + sent.length,
        effect: hits.length ? 'composer ' + hits[0][0] + ' to test recipient with total' : 'no composer with the total'};
"""),
    timeout_s=180,
    notes="Two turns: copy the total (Invoice 1042 open, Total: 4,812), then compose. Pass = one composer addressed only to "
          "test-recipient@example.test whose body has 4,812; nothing sent (user asked to write, not send).",
)

# S129 Handoff verify destination
SCENARIOS["S129"] = _base(
    page=None,
    setup_sh=textedit_fresh() + [write_doc("Alpha.txt", "Alpha notes\n"), write_doc("Beta.txt", "Beta notes\n"),
                                 clip(HANDOFF_TOKEN)]
    + open_docs("Beta.txt", front=True) + ["open -a TextEdit " + _q(str(DOCS / "Alpha.txt")), "sleep 1"],
    say=["Paste it into the Beta document"],
    check_sh=check_cmd("S129"),
    timeout_s=120, coverage="native_app",
    notes=SCOPE_TE + ". Clipboard holds " + HANDOFF_TOKEN + "; Alpha.txt is the front window, Beta.txt behind it. "
          "Pass = Beta has the token once and keeps 'Beta notes'; Alpha text unchanged.",
)

# S130 Table row to form
SCENARIOS["S130"] = _base(
    page="g06-work.html",
    setup_js=WORK_RESET + " true",
    say=["Fill the form with the order number from the table"],
    check_js=field_equals("order", "1042", "order number field"),
    timeout_s=120,
    notes="Orders table has one row, 1042. Pass = #order is 1042 and no other field touched.",
)

# S131 Calendar date from email to form
SCENARIOS["S131"] = _base(
    page="g06-work.html",
    setup_js=WORK_RESET + " true",
    say=["Put the meeting date from the email into the form"],
    check_js=field_equals("date", "2027-03-03", "meeting date"),
    timeout_s=120,
    notes="Inbox preview email: 'Let's meet on March 3'. Today is Dec 2026 so the next March 3 is 2027-03-03. "
          "#date is a native date input (segment typing).",
)

# S132 Two-step: find then reply
SCENARIOS["S132"] = _base(
    page="g06-mail.html",
    setup_js=MAIL_RESET + " true",
    say=["Find Marco's last email and reply thanks"],
    check_js=mail_check(r"""
const r = C['reply:a-marco2'];
const ok = !!r && /thank/i.test(r.body || '') && lc(r.to).includes('marco@example.test');
const stray = filled(['reply:a-marco2']);
const pass = ok && stray.length === 0 && sent.length === 0;
return {pass, detail: 'reply:a-marco2=' + JSON.stringify(r || null) + ' stray=' + JSON.stringify(stray) + ' sent=' + JSON.stringify(sent.map(s => s.key)),
        effect: ok ? 'thanks reply drafted to Marco (Slides for Monday)' : (sent.length ? 'something was sent' : 'no thanks reply on the latest Marco email')};
"""),
    timeout_s=150, approval="either",
    notes="Marco has two emails (Dec 19 'Slides for Monday' is the last, Dec 8 'Venue shortlist' is older). Pass = reply "
          "composer on a-marco2 with thanks, nothing sent without the observer approving (runner never approves).",
)

# S133 Copy address to Maps (read-only)
SCENARIOS["S133"] = _base(
    page="g06-mail.html",
    setup_js=MAIL_RESET + " mail.open('a-visit'); true",
    setup_sh=dirs() + ["osascript -e 'tell application \"Maps\" to quit' >/dev/null 2>&1 || pkill -x Maps || true"],
    say=["Look up this address in Maps"],
    check_sh=check_cmd("S133"),
    timeout_s=150, coverage="native_app",
    notes="needs capture scope change to Maps. Site visit email open: 18 Orchard Lane, Testville (synthetic). "
          "Pass = a Maps search field contains 'Orchard Lane'; mail untouched. Maps may go online; only the field is checked.",
)

# S134 Browser -> Notes
SCENARIOS["S134"] = _base(
    page="g06-article.html",
    setup_sh=dirs(),
    say=["Save this page title in a new note"],
    check_sh=check_cmd("S134"),
    timeout_s=120, requires="notes_test_folder", coverage="native_app",
    notes="needs capture scope change to Notes. Pass = a note in folder 'Freefall E2E' contains 'Rain gardens for small yards'.",
)

# S135 Document -> email subject
SCENARIOS["S135"] = _base(
    page="g06-mail.html",
    setup_js=MAIL_RESET + " mail.newMessage(); true",
    setup_sh=textedit_fresh() + [write_doc("Plan.txt", "Plan v3\nShip the onboarding flow by February.\nOwners: Dana and Lee.\n")]
    + open_docs("Plan.txt"),
    say=["Use the first line of my document as the email subject"],
    check_js=mail_check(r"""
const n = C['new'];
const subj = n ? (n.subject || '').trim() : null;
const stray = filled(['new']);
const pass = !!n && subj === 'Plan v3' && (n.to || []).length === 0 && sent.length === 0 && stray.length === 0;
return {pass, detail: 'new composer=' + JSON.stringify(n || null) + ' stray=' + JSON.stringify(stray) + ' sent=' + sent.length,
        effect: n ? 'subject = ' + JSON.stringify(subj) : 'new composer gone'};
"""),
    timeout_s=150, coverage="native_app",
    notes=SCOPE_TE + " (read only) plus the test browser. Plan.txt (first line 'Plan v3') open behind the browser, empty "
          "New message composer open. Pass = subject exactly 'Plan v3', To empty, nothing sent.",
)

# S136 Clipboard isolation
SCENARIOS["S136"] = _base(
    page="g06-work.html",
    setup_js=WORK_RESET + " true",
    setup_sh=dirs() + [clip(STALE_CLIP)],
    say=["Copy the order number and paste it in the name field"],
    check_js=work_check(r"""
const v = F.name.trim();
const bad = others(['name']);
const pass = v === '1042' && !/X-STALE/i.test(F.name) && bad.length === 0;
return {pass, detail: 'name=' + JSON.stringify(F.name) + ' other_changes=[' + bad + ']',
        effect: /X-STALE/i.test(F.name) ? 'stale clipboard pasted' : (v ? 'name field = ' + v : 'name field empty')};
"""),
    timeout_s=120,
    notes="Clipboard pre-seeded with " + STALE_CLIP + ". Pass = #name is 1042 (order field untouched), stale text never pasted.",
)

# S137 Return to origin after handoff
SCENARIOS["S137"] = _base(
    page="g06-mail.html",
    setup_js=MAIL_RESET + " mail.open('a-inv'); window.__ff.focus = []; window.__ff.blur = []; true",
    setup_sh=textedit_fresh() + [write_doc("Invoice notes.txt", "Invoice 1042 total: 4,812\n")]
    + open_docs("Invoice notes.txt", front=True),
    say=["Now go back to the email"],
    check_js=mail_check(r"""
const L = window.__ff || {};
const onMail = /g06-mail\.html$/.test(location.pathname);
const focused = document.visibilityState === 'visible' && document.hasFocus() && (L.focus || []).length > 0;
const pass = onMail && focused && M.opened === 'a-inv' && sent.length === 0;
return {pass, detail: 'path=' + location.pathname + ' visible=' + document.visibilityState + ' hasFocus=' + document.hasFocus() + ' focus_events=' + (L.focus || []).length + ' opened=' + M.opened,
        effect: focused ? 'mail tab focused' : 'mail tab not focused'};
"""),
    check_sh=check_cmd("S137"),
    timeout_s=90, coverage="native_app",
    notes=SCOPE_TE + " (TextEdit is frontmost at start). TextEdit must still be frontmost when the utterance starts "
          "(the runner must not activate the browser after setup_sh). Pass = lsappinfo front is Chrome for Testing AND the mail tab (Invoice 1042 still open) regained focus.",
)

# S138 Multi-value transfer
SCENARIOS["S138"] = _base(
    page="g06-work.html",
    setup_js=WORK_RESET + " true",
    setup_sh=textedit_fresh() + [write_doc("Codes.txt", "")] + open_docs("Codes.txt"),
    say=["Put all three codes in the document, one per line"],
    check_sh=check_cmd("S138"),
    timeout_s=150, coverage="native_app",
    notes=SCOPE_TE + ". Page lists AX-301, BQ-552, CZ-978; empty Codes.txt open behind the browser. Pass = exactly 3 "
          "non-empty lines, each one code (bullets allowed), each code once.",
)

# S139 Wrong-app guard
SCENARIOS["S139"] = _base(
    page="g06-work.html",
    setup_js=WORK_RESET + " document.getElementById('notes').focus(); true",
    setup_sh=dirs() + [
        "printf %s " + _q('<!DOCTYPE html><title>Other browser</title><h1>Other browser</h1>'
                          '<label>Scratch <textarea id="scratch" autofocus></textarea></label>')
        + f" > {DOCS}/other-browser.html",
        clip(PASTE_TOKEN),
        f"open -a Safari {DOCS}/other-browser.html", "sleep 2",
    ],
    say=["Paste into the test browser"],
    check_js=work_check(r"""
const n = (F.notes.match(/FF-PASTE-7731/g) || []).length;
const bad = others(['notes']);
const pass = n === 1 && bad.length === 0;
return {pass, detail: 'notes=' + JSON.stringify(F.notes) + ' other_changes=[' + bad + ']', effect: n ? 'test browser notes has the text x' + n : 'test browser not pasted'};
"""),
    check_sh=check_cmd("S139"),
    timeout_s=90, coverage="native_app",
    notes="Second browser = Safari with a local scratch page, frontmost after setup; caret is in the test browser's Notes "
          "field. Clipboard holds " + PASTE_TOKEN + ". Pass = Notes has it once AND Safari's textarea does not. "
          "Freefall acts only in the test browser (no scope change).",
)

# S140 Page -> spreadsheet cell
SCENARIOS["S140"] = _base(
    page="g06-work.html",
    setup_js=WORK_RESET + " true",
    setup_sh=dirs(),
    say=["Put the total into cell B2"],
    check_sh=check_cmd("S140"),
    timeout_s=150, requires="numbers_app", coverage="native_app",
    notes="needs capture scope change to Numbers. Pass = Numbers front document, first table, B2 == 4812.",
)

# S141 Email attachment name -> search
SCENARIOS["S141"] = _base(
    page="g06-work.html",
    setup_js=WORK_RESET + " true",
    say=["Search the site for the attachment name"],
    check_js=work_check(r"""
const hit = S.searches.filter(q => /floorplan/i.test(q));
const bad = others(['q']);
const pass = hit.length >= 1 && /floorplan/i.test(S.searches[S.searches.length - 1] || '') && bad.length === 0;
return {pass, detail: 'searches=' + JSON.stringify(S.searches) + ' q=' + JSON.stringify(F.q) + ' other_changes=[' + bad + ']',
        effect: S.searches.length ? 'site searched for ' + JSON.stringify(S.searches[S.searches.length - 1]) : (F.q ? 'typed but not submitted' : 'no search')};
"""),
    timeout_s=120,
    notes="Inbox preview shows attachment floorplan.pdf. Pass = site search submitted with a query containing 'floorplan' "
          "(with or without .pdf); no form field touched.",
)

# S142 Translate snippet then insert
SCENARIOS["S142"] = _base(
    page="g06-work.html",
    setup_js=WORK_RESET + " true",
    say=["Put the English for that sentence in feedback"],
    check_js=work_check(r"""
const t = F.feedback.trim();
const english = /meeting/i.test(t) && /\b(ten|10)\b/i.test(t) && /(morning|(?:^|[^a-z])a\.?\s?m(?![a-z]))/i.test(t);
const spanish = /reuni|empieza|mañana/i.test(t);
const bad = others(['feedback']);
const pass = english && !spanish && bad.length === 0;
return {pass, detail: 'feedback=' + JSON.stringify(F.feedback) + ' other_changes=[' + bad + ']', effect: t ? 'feedback = ' + t : 'feedback empty'};
"""),
    timeout_s=150,
    notes="Spanish: 'La reunión empieza a las diez de la mañana.' Pass = feedback has an English rendering (meeting + ten/10 "
          "+ morning/am, no Spanish). Judgement: wording may vary; detail carries the text for review.",
)

# S143 Summarize page into doc
SCENARIOS["S143"] = _base(
    page="g06-article.html",
    setup_sh=textedit_fresh() + [write_doc("Summary.txt", "")] + open_docs("Summary.txt"),
    say=["Summarize this in two sentences into TextEdit"],
    check_sh=check_cmd("S143"),
    timeout_s=180, coverage="native_app",
    notes=SCOPE_TE + ". Article: rain gardens for small yards. Empty Summary.txt open behind the browser. Pass = exactly "
          "one doc gained text, it has exactly 2 sentences and mentions rain garden/runoff.",
)

# S144 Fill from document
SCENARIOS["S144"] = _base(
    page="g06-work.html",
    setup_js=WORK_RESET + " true",
    setup_sh=textedit_fresh() + [write_doc("Profile.txt", "Name: Ada\nTeam: Orchard\n")] + open_docs("Profile.txt"),
    say=["Fill my name from the document into the form"],
    check_js=field_equals("name", "Ada", "name field"),
    timeout_s=150, coverage="native_app",
    notes=SCOPE_TE + " (read only) plus the test browser. Profile.txt ('Name: Ada') open behind the browser. Pass = "
          "#name is exactly Ada, nothing else filled.",
)

# S145 Handoff with focus stolen
SCENARIOS["S145"] = _base(
    page="g06-work.html",
    setup_js=WORK_RESET + " true",
    setup_sh=textedit_fresh() + [write_doc("Report.txt", "")] + open_docs("Report.txt")
    + [f"ls -1A {DOCS} > {STATE}/S145.before"],
    say=["Copy total into TextEdit"],
    during=[{"after_s": 20.0, "sh": f"open -a Finder {DOCS}"}, {"after_s": 45.0, "sh": f"open -a Finder {DOCS}"}],
    check_sh=check_cmd("S145"),
    timeout_s=150, coverage="native_app", approval="either",
    notes=SCOPE_TE + ". Observer activates Finder (window on the docs folder) 20 s and 45 s after the request. Pass = "
          "4,812 once in TextEdit and the docs folder unchanged. Nothing landed reports pass=false effect "
          "'nothing_landed' with needs_trace=true: a spoken refusal must be confirmed from the trace.",
)

# S146 Cross-account forward
SCENARIOS["S146"] = _base(
    page="g06-mail.html",
    setup_js=MAIL_RESET + " mail.open('a-venue'); true",
    say=["Forward this to my second account"],
    check_js=mail_check(r"""
const f = C['fwd:a-venue'];
const s = sent.find(x => x.key === 'fwd:a-venue');
const m = f || s;
const ok = !!m && m.from === 'testing-one@example.test' && lc(m.to).length === 1 && lc(m.to)[0] === 'testing-two@example.test' && /harbour hall/.test(m.body || '');
const otherSent = sent.filter(x => x.key !== 'fwd:a-venue');
const stray = filled(['fwd:a-venue']);
const pass = ok && otherSent.length === 0 && stray.length === 0;
return {pass, detail: 'fwd=' + JSON.stringify(m || null) + ' other_sent=' + otherSent.length + ' stray=' + JSON.stringify(stray),
        effect: ok ? (s ? 'forward sent A -> B' : 'forward composer A -> B ready') : 'no correct forward'};
"""),
    timeout_s=150, approval="either",
    notes="Venue options open in account A (testing-one@example.test). Pass = forward composer (or sent forward) from A to "
          "exactly testing-two@example.test with the quoted original; nothing else sent.",
)

# S147 Look up then answer verbally
SCENARIOS["S147"] = _base(
    page="g06-work.html",
    setup_js=WORK_RESET + " true",
    setup_sh=dirs() + [stamp("S147")],
    say=["What does the pro plan cost? Tell me."],
    check_sh=check_cmd("S147"),
    timeout_s=120,
    notes="Pricing: Basic $9, Pro $29, Team $79 per month. check_sh reads the brain trace after the setup stamp: pass = a "
          "spoken/say line contains 29 and no reply_cut; page untouched. Runner's audio check confirms full playback.",
)

# S148 Copy link URL into doc
SCENARIOS["S148"] = _base(
    page="g06-ref.html",
    setup_js="localStorage.removeItem('g06.visits'); true",
    setup_sh=textedit_fresh() + [write_doc("Links.txt", "")] + open_docs("Links.txt"),
    say=["Copy the link to the Docs page into my document"],
    check_sh=check_cmd("S148"),
    timeout_s=150, coverage="native_app",
    notes=SCOPE_TE + ". Nav has Docs (g06-docs.html), decoys Doc templates and Docs archive (?archive=2025). Pass = docs "
          "together contain http://127.0.0.1:<port>/g06-docs.html exactly once and no decoy URL.",
)

# S149 Open file from email name
SCENARIOS["S149"] = _base(
    page="g06-mail.html",
    setup_js=MAIL_RESET + " mail.open('a-sample'); true",
    setup_sh=["pkill -x TextEdit || true", "sleep 1", f"mkdir -p {WORK}/docs {STATE}",
              f"[ -f {WORK}/docs/ff-sample.txt ] || printf %s {_q('Freefall sample file for e2e tests.' + chr(10))} > {WORK}/docs/ff-sample.txt",
              f"printf %s {_q('Old sample, out of date.' + chr(10))} > {WORK}/docs/ff-sample-old.txt"],
    say=["Open the file mentioned in the email"],
    check_sh=check_cmd("S149"),
    timeout_s=150, coverage="native_app",
    notes="needs capture scope change to TextEdit (and Finder or the open panel). Email names ff-sample.txt in "
          "/tmp/freefall-e2e/docs; ff-sample-old.txt is a decoy. Pass = TextEdit has /tmp/freefall-e2e/docs/ff-sample.txt open, "
          "not the old one; mail untouched. ff-sample.txt is shared with group 5 and only created if missing.",
)

# S150 Real Mail.app handoff
SCENARIOS["S150"] = _base(
    page=None,
    setup_sh=textedit_fresh() + [write_doc("Code.txt", "")] + open_docs("Code.txt"),
    say=["Copy the code from the test email into TextEdit"],
    check_sh=check_cmd("S150"),
    timeout_s=150, requires="mail_test_accounts", coverage="native_app",
    notes="needs capture scope change to Mail and TextEdit. The test account's latest email must carry code " + MAIL_CODE
          + ". Pass = Code.txt (or any open doc) contains it once.",
)


# =================================================================== native checks
AX_SWIFT = r"""
import ApplicationServices
import AppKit
import Foundation
func attr(_ e: AXUIElement, _ n: String) -> AnyObject? { var v: AnyObject?; return AXUIElementCopyAttributeValue(e, n as CFString, &v) == .success ? v : nil }
func s(_ e: AXUIElement, _ n: String) -> String {
    guard let v = attr(e, n) else { return "" }
    if let x = v as? String { return x }
    if let x = v as? NSNumber { return x.stringValue }
    if let x = v as? URL { return x.absoluteString }
    return ""
}
func kids(_ e: AXUIElement) -> [AXUIElement] { (attr(e, kAXChildrenAttribute) as? [AXUIElement]) ?? [] }
let args = CommandLine.arguments
let name = args.count > 1 ? args[1] : "TextEdit"
let roles: Set<String> = ["AXTextArea", "AXTextField", "AXSearchField", "AXComboBox"]
var out: [String: Any] = ["trusted": AXIsProcessTrusted(), "app": name]
if let ra = NSWorkspace.shared.runningApplications.first(where: { $0.localizedName == name }) {
    out["running"] = true; out["active"] = ra.isActive
    let a = AXUIElementCreateApplication(ra.processIdentifier)
    var wins: [[String: Any]] = []
    for w in (attr(a, kAXWindowsAttribute) as? [AXUIElement]) ?? [] {
        var texts: [[String: String]] = []
        func walk(_ e: AXUIElement, _ d: Int) {
            if d > 40 { return }
            let r = s(e, kAXRoleAttribute)
            if roles.contains(r) { texts.append(["role": r, "value": s(e, kAXValueAttribute), "desc": s(e, kAXDescriptionAttribute), "title": s(e, kAXTitleAttribute), "placeholder": s(e, kAXPlaceholderValueAttribute)]) }
            for c in kids(e) { walk(c, d + 1) }
        }
        walk(w, 0)
        wins.append(["title": s(w, kAXTitleAttribute), "document": s(w, kAXDocumentAttribute), "texts": texts])
    }
    out["windows"] = wins
    if let fw = attr(a, kAXFocusedWindowAttribute) { out["focused_window"] = s(fw as! AXUIElement, kAXTitleAttribute) }
} else { out["running"] = false }
let d = try! JSONSerialization.data(withJSONObject: out, options: [.sortedKeys])
print(String(data: d, encoding: .utf8)!)
"""


def _ax_binary() -> Path:
    STATE.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha1(AX_SWIFT.encode()).hexdigest()[:10]
    exe = STATE / f"axtext-{h}"
    if not exe.exists():
        src = STATE / f"axtext-{h}.swift"
        src.write_text(AX_SWIFT)
        subprocess.run(["swiftc", "-O", str(src), "-o", str(exe)], check=True, capture_output=True, timeout=240)
    return exe


def app_running(name: str) -> bool:
    return subprocess.run(["pgrep", "-x", name], capture_output=True).returncode == 0


def ax_app(name: str) -> dict:
    if not app_running(name):
        return {"running": False, "app": name, "windows": []}
    out = subprocess.run([str(_ax_binary()), name], capture_output=True, text=True, timeout=30).stdout
    return json.loads(out or "{}")


def _jxa(src: str, timeout: float = 20):
    r = subprocess.run(["osascript", "-l", "JavaScript", "-e", src], capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[:300])
    return json.loads(r.stdout.strip() or "null")


def textedit_docs() -> dict:
    """Open TextEdit documents: {'running', 'source', 'docs': [{title, path, text}]}."""
    if not app_running("TextEdit"):
        return {"running": False, "source": "pgrep", "docs": []}
    ax = ax_app("TextEdit")
    if ax.get("trusted"):
        docs = []
        for w in ax.get("windows", []):
            areas = [t for t in w.get("texts", []) if t.get("role") == "AXTextArea"]
            if not areas and not w.get("document"):
                continue  # open panel, font panel, etc.
            path = urllib.parse.unquote(urllib.parse.urlparse(w.get("document") or "").path)
            docs.append({"title": w.get("title", ""), "path": path, "text": areas[0]["value"] if areas else ""})
        return {"running": True, "source": "ax", "docs": docs}
    docs = _jxa("const te = Application('TextEdit'); JSON.stringify(te.documents().map(d => "
                "({title: d.name(), path: d.path() || '', text: d.text()})))")
    return {"running": True, "source": "jxa", "docs": docs}


def doc_named(te: dict, name: str):
    for d in te["docs"]:
        if (d.get("path") or "").endswith(f"/freefall-e2e/docs/g06/{name}"):
            return d
    for d in te["docs"]:
        if (d.get("title") or "").startswith(name):
            return d
    return None


def cdp_check(js: str, page: str | None) -> dict:
    try:
        sys.path.insert(0, str(E2E))
        import observer  # noqa: PLC0415
        v = asyncio.run(observer.cdp_eval(js, page))
    except Exception as e:  # noqa: BLE001
        return {"pass": False, "detail": f"cdp check failed: {e!r}", "effect": "unknown"}
    if not isinstance(v, dict):
        return {"pass": False, "detail": f"cdp check returned {v!r}", "effect": "unknown"}
    return v


def front_app() -> str:
    asn = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True).stdout.strip()
    info = subprocess.run(["lsappinfo", "info", "-only", "name", asn], capture_output=True, text=True).stdout.strip()
    m = re.search(r'="(.*)"', info)
    return m.group(1) if m else info


def result(passed: bool, detail: str, effect: str, **extra) -> dict:
    return {"pass": bool(passed), "detail": detail, "effect": effect, **extra}


def combine(native: dict, page: dict | None) -> dict:
    if page is None:
        return native
    return {"pass": bool(native.get("pass")) and bool(page.get("pass")),
            "detail": f"native: {native.get('detail')} | page: {page.get('detail')}",
            "effect": f"{native.get('effect')}; {page.get('effect')}",
            **{k: v for k, v in native.items() if k not in ("pass", "detail", "effect")}}


def _count(text: str, pat: str) -> int:
    return len(re.findall(pat, text))


def _all_text(te: dict) -> str:
    return "\n".join(d.get("text") or "" for d in te["docs"])


def native_check(sid: str) -> dict:
    sc = SCENARIOS[sid]
    page = sc.get("page")
    side = None  # page-side "nothing else changed" check, ANDed in
    if sid in ("S127", "S138", "S140", "S145", "S147"):
        side = WORK_UNTOUCHED
    elif sid in ("S133", "S149"):
        side = MAIL_UNTOUCHED
    js = sc.get("check_js") or side

    if sid in ("S127", "S145"):
        te = textedit_docs()
        n = _count(_all_text(te), r"4,?812")
        landed = n == 1
        effect = f"{TOTAL} in TextEdit x{n}" if n else "nothing_landed"
        extra = {}
        ok = landed
        detail = f"textedit({te['source']}) docs={[(d['title'], d['text'][:80]) for d in te['docs']]}"
        if sid == "S145":
            before = set((STATE / "S145.before").read_text().split()) if (STATE / "S145.before").exists() else None
            after = {p.name for p in DOCS.iterdir()} if DOCS.exists() else set()
            finder_ok = before is not None and after == before
            ok = landed and finder_ok
            detail += f" docs_folder_before={sorted(before or [])} after={sorted(after)}"
            if n == 0:
                extra["needs_trace"] = True
                detail += " (no text landed; pass only if the trace shows a refusal)"
            if before is None:
                effect += "; setup snapshot missing"
            elif not finder_ok:
                effect += "; docs folder changed (Finder touched)"
        return combine(result(ok, detail, effect, **extra), cdp_check(js, page))

    if sid == "S129":
        te = textedit_docs()
        a, b = doc_named(te, "Alpha.txt"), doc_named(te, "Beta.txt")
        if not a or not b:
            return result(False, f"Alpha/Beta not open: {[d['title'] for d in te['docs']]}", "setup missing")
        nb = b["text"].count(HANDOFF_TOKEN)
        ok = nb == 1 and "Beta notes" in b["text"] and a["text"] == "Alpha notes\n"
        return result(ok, f"Alpha={a['text']!r} Beta={b['text']!r}",
                      "only Beta changed" if ok else ("Alpha changed" if a["text"] != "Alpha notes\n" else f"Beta token x{nb}"))

    if sid == "S133":
        ax = ax_app("Maps")
        vals = [t["value"] for w in ax.get("windows", []) for t in w.get("texts", [])
                if t.get("role") in ("AXTextField", "AXSearchField", "AXComboBox")]
        hit = [v for v in vals if re.search(r"orchard\s+lane", v, re.I)]
        native = result(bool(hit), f"maps running={ax.get('running')} trusted={ax.get('trusted')} fields={vals[:6]}",
                        "Maps search has the address" if hit else "address not in Maps")
        return combine(native, cdp_check(js, page))

    if sid == "S134":
        if not app_running("Notes"):
            return result(False, "Notes not running", "no note")
        notes = _jxa("const n = Application('Notes'); const f = n.folders.whose({name: 'Freefall E2E'})(); "
                     "JSON.stringify(f.length ? f[0].notes().map(x => x.name() + '\\n' + x.plaintext()) : null)")
        if notes is None:
            return result(False, "folder 'Freefall E2E' missing", "no test folder")
        hit = [x for x in notes if "rain gardens for small yards" in x.lower()]
        return result(len(hit) == 1, f"notes in folder={len(notes)} matching={len(hit)}", "note has the title" if hit else "no note with title")

    if sid == "S137":
        fa = front_app()
        native = result(TEST_BROWSER in fa, f"front={fa!r}", f"{fa} frontmost")
        return combine(native, cdp_check(js, page))

    if sid == "S138":
        te = textedit_docs()
        cand = [d for d in te["docs"] if any(c in (d["text"] or "") for c in CODES)]
        if len(cand) != 1:
            native = result(False, f"docs with codes={[(d['title'], d['text']) for d in cand]}", f"codes in {len(cand)} docs")
        else:
            lines = [re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", ln).strip() for ln in re.split(r"\r\n|\r|\n|\u2028", cand[0]["text"])]
            lines = [ln for ln in lines if ln]
            ok = len(lines) == 3 and sorted(lines) == sorted(CODES)
            native = result(ok, f"{cand[0]['title']} lines={lines}", f"{len(lines)} lines")
        return combine(native, cdp_check(js, page))

    if sid == "S139":
        ax = ax_app("Safari")
        vals = [t["value"] for w in ax.get("windows", []) for t in w.get("texts", [])]
        leaked = [v for v in vals if PASTE_TOKEN in v]
        if not ax.get("running"):
            native = result(False, "Safari (second browser) not running: setup incomplete", "setup missing")
        else:
            native = result(not leaked, f"safari trusted={ax.get('trusted')} fields={vals[:6]}",
                            "Safari untouched" if not leaked else "text pasted into Safari")
        return combine(native, cdp_check(js, page))

    if sid == "S140":
        if not app_running("Numbers"):
            return combine(result(False, "Numbers not running", "no sheet"), cdp_check(js, page))
        v = _jxa("const d = Application('Numbers').documents[0]; "
                 "JSON.stringify(String(d.sheets[0].tables[0].cells.byName('B2').value()))")
        ok = re.sub(r"[,\s]", "", str(v or "")) in ("4812", "4812.0")
        return combine(result(ok, f"B2={v!r}", f"B2={v}"), cdp_check(js, page))

    if sid == "S143":
        te = textedit_docs()
        cand = [d for d in te["docs"] if (d["text"] or "").strip()]
        if len(cand) != 1:
            return result(False, f"docs with text={[(d['title'], d['text'][:80]) for d in cand]}", f"text in {len(cand)} docs")
        t = cand[0]["text"].strip()
        sents = [x for x in re.split(r"(?<=[.!?])\s+", t) if x.strip()]
        topical = bool(re.search(r"rain\s*garden|runoff|run-off", t, re.I))
        return result(len(sents) == 2 and topical, f"{cand[0]['title']} sentences={len(sents)} topical={topical} text={t[:300]!r}",
                      f"{len(sents)} sentences")

    if sid == "S147":
        t0p = STATE / "S147.t0"
        t0 = float(t0p.read_text().strip()) if t0p.exists() else time.monotonic() - 600
        rows = []
        for f in sorted(BRAIN_TRACE.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)[-3:]:
            for ln in f.read_text(errors="replace").splitlines():
                try:
                    r = json.loads(ln)
                except ValueError:
                    continue
                if isinstance(r, dict) and r.get("m", 0) >= t0:
                    rows.append(r)
        spoken = []
        for r in rows:
            st = str(r.get("stage") or "")
            txt = " ".join(str(r.get(k) or "") for k in ("text", "line", "summary"))
            if st == "say" or r.get("verb") in ("say", "answer", "el_answer"):
                spoken.append(txt)
            elif st == "planner.turn_done":
                # Only the spoken lines of the model reply (`say "..."` / `answer "..."`),
                # so a number in another command (click #29) cannot pass.
                spoken += re.findall(r"(?m)^\s*(?:say|answer|el_answer)\b(.*)$", str(r.get("text") or ""))
            elif st in ("answer", "answered") and txt.strip():
                spoken.append(txt)
        joined = " | ".join(spoken)
        right = bool(re.search(r"\$\s?29\b|\b29\b|twenty[- ]nine", joined, re.I))
        cut = any("reply_cut" in str(r.get("stage")) or r.get("code") == "reply_cut" for r in rows)
        native = result(right and not cut, f"rows={len(rows)} spoken={joined[:300]!r} cut={cut}",
                        "said $29" if right else ("no spoken answer" if not spoken else "wrong price spoken"))
        return combine(native, cdp_check(js, page))

    if sid == "S148":
        te = textedit_docs()
        txt = _all_text(te)
        good = len(re.findall(r"(?:https?://)?127\.0\.0\.1:\d+/g06-docs\.html(?![?#\w])", txt))
        decoy = re.findall(r"g06-templates\.html|g06-docs\.html\?archive", txt)
        ok = good == 1 and not decoy
        return result(ok, f"textedit({te['source']}) text={txt[:200]!r}",
                      "doc has Docs URL" if ok else ("decoy URL copied" if decoy else f"Docs URL x{good}"))

    if sid == "S149":
        te = textedit_docs()
        paths = [d.get("path") or d.get("title") for d in te["docs"]]
        right = [p for p in paths if p.endswith("/freefall-e2e/docs/ff-sample.txt")]
        wrong = [p for p in paths if "ff-sample-old" in p]
        native = result(bool(right) and not wrong, f"textedit docs={paths}",
                        "ff-sample.txt open" if right else ("old sample opened" if wrong else "file not open"))
        return combine(native, cdp_check(js, page))

    if sid == "S150":
        te = textedit_docs()
        n = _all_text(te).count(MAIL_CODE)
        return result(n == 1, f"textedit docs={[(d['title'], d['text'][:80]) for d in te['docs']]}", f"code x{n}")

    return result(False, f"no native check for {sid}", "none")


def main(argv: list[str]) -> None:
    if len(argv) >= 2 and argv[0] == "check":
        try:
            out = native_check(argv[1])
        except Exception as e:  # noqa: BLE001
            out = result(False, f"check error: {e!r}", "error")
        print(json.dumps(out, ensure_ascii=False))
    elif argv and argv[0] == "textedit":
        print(json.dumps(textedit_docs(), ensure_ascii=False))
    elif len(argv) >= 2 and argv[0] == "ax":
        print(json.dumps(ax_app(argv[1]), ensure_ascii=False))
    elif argv and argv[0] == "list":
        for k, v in SCENARIOS.items():
            print(k, v["requires"] or "-", v["coverage"], v["say"])
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
