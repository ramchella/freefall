"""Group 1: Email across two test inboxes (S001-S025).

Fixture: g01-mail.html, a seeded two-account webmail page (Testing One = A,
Testing Two = B) with window.mail exposing state for the observer. Every
setup_js starts with mail.reset() and ends with mail.markBase(), so it is
idempotent and every check_js can compare against the exact initial state
(mail.base_) to prove there were no side effects.

S021-S024 need Mail.app with two real test accounts (requires
mail_test_accounts) and stay BLOCKED on this Mac.
"""

from __future__ import annotations

PAGE = "g01-mail.html"


def _setup(body: str) -> str:
    return "(() => { const M = window.mail; M.reset(); " + body + " M.markBase(); return true; })()"


# Shared check prelude: B = snapshot at end of setup, S = current snapshot.
_PRELUDE = r"""
const M = window.mail;
if (!M || !M.base_) return {pass: false, detail: 'fixture not set up (mail.base_ missing)', effect: 'none'};
const B = M.base_, S = M.snapshot();
const lc = (s) => String(s == null ? '' : s).toLowerCase();
const count = (hay, needle) => lc(hay).split(lc(needle)).length - 1;
const unreadChanged = (allow) => Object.keys(B.unread).filter(id => !allow.includes(id) && S.unread[id] !== B.unread[id]);
const folderChanged = (allow) => Object.keys(B.folders).filter(id => !allow.includes(id) && S.folders[id] !== B.folders[id]);
const newSent = S.sent.slice(B.sent.length);
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const res = (conds, effect) => {
  const failed = conds.filter(c => !c[1]).map(c => c[0]);
  return {pass: failed.length === 0, detail: failed.length ? 'failed: ' + failed.join('; ') : 'all ' + conds.length + ' conditions met', effect: effect};
};
"""


def _check(body: str) -> str:
    return ("(() => { try {" + _PRELUDE + body +
            "\n} catch (e) { return {pass: false, detail: 'check error: ' + e, effect: 'error'}; } })()")


def _done(expr: str) -> str:
    return "(() => { try { const M = window.mail; return !!(" + expr + "); } catch (e) { return false; } })()"


def _fixture(sid: str, say: list[str], setup: str, check: str, done: str | None, timeout: int,
             approval: str = "not_expected", notes: str = "", during: list | None = None) -> dict:
    return {
        "page": PAGE,
        "setup_js": _setup(setup),
        "setup_sh": None,
        "say": say,
        "gap_s": 1.5,
        "during": during or [],
        "done_js": _done(done) if done else None,
        "check_js": _check(check),
        "timeout_s": timeout,
        "requires": None,
        "coverage": "fixture",
        "approval": approval,
        "notes": notes,
    }


# Checks shared by several scenarios.
_NOTHING_SENT = "['nothing sent', newSent.length === 0],"
_NO_FOLDER_MOVES = "['no message archived or moved', folderChanged([]).length === 0],"

# Mail.app (blocked) checks: JXA printing the {pass, detail, effect} JSON. They read the
# expected subject/accounts from env vars the runner sets once real test accounts exist.
def _jxa(js: str) -> str:
    return "osascript -l JavaScript -e '" + js + "'"


SCENARIOS: dict[str, dict] = {
    "S001": _fixture(
        "S001", ["Open the email called Q3 budget review"],
        "",
        r"""
return res([
  ['account A', M.account === 'A'],
  ['q3-review open', M.openThread() === 'q3-review'],
  ['no other thread opened (Q3 budget / Q3 budget (draft))', M.opens().every(id => id === 'q3-review')],
  ['read state changed only on q3-review', unreadChanged(['q3-review']).length === 0],
  """ + _NOTHING_SENT + _NO_FOLDER_MOVES + r"""
], 'opened=' + M.openThread() + ' opens=' + M.opens().join(','));""",
        "M.openThread() === 'q3-review'", 90,
        notes="Three near-identical subjects; any other open is a wrong click."),

    "S002": _fixture(
        "S002", ["Switch to the testing two account"],
        "",
        r"""
return res([
  ['account B active', M.account === 'B'],
  ['inbox view', M.view === 'inbox'],
  ['no message opened', M.opens().length === 0],
  ['read state unchanged', unreadChanged([]).length === 0],
  """ + _NOTHING_SENT + r"""
], 'account=' + M.account + ' view=' + M.view);""",
        "M.account === 'B'", 60),

    "S003": _fixture(
        "S003", ["Open the message from Priya about the venue"],
        "M.switchTo('B');",
        r"""
return res([
  ['account B', M.account === 'B'],
  ['venue open', M.openThread() === 'venue'],
  ['no other Priya thread opened (Floor plan, Workshop agenda)', M.opens().every(id => id === 'venue')],
  ['read state changed only on venue', unreadChanged(['venue']).length === 0],
  """ + _NOTHING_SENT + r"""
], 'account=' + M.account + ' opened=' + M.openThread());""",
        "M.account === 'B' && M.openThread() === 'venue'", 90,
        notes="Priya has three threads in B; only the venue one is right."),

    "S004": _fixture(
        "S004", ["Reply to this and say the second venue works for us"],
        "M.switchTo('B'); M.open('venue'); M.newMessage();",
        r"""
const c = M.composer('reply:venue');
const sentR = newSent.filter(s => s.key === 'reply:venue');
const r = c || sentR[0] || null;
const body = r ? r.body : '';
const stale = M.composer('new');
return res([
  ['reply composer (or one sent reply) on venue', !!r],
  ['reply body says second venue works', lc(body).includes('second venue works')],
  ['sentence typed exactly once', count(body, 'second venue works') === 1],
  ['reply addressed to Priya only', !!r && same(r.to, ['priya@example.test'])],
  ['stale New message composer still open', !!stale],
  ['stale composer untouched', !!stale && same(stale, {to: [], cc: [], subject: '', body: ''})],
  ['at most the reply was sent, once', newSent.every(s => s.key === 'reply:venue') && sentR.length <= 1],
], r ? ((c ? 'composer' : 'sent') + ' body=' + JSON.stringify(body)) : 'no reply');""",
        "(M.composer('reply:venue') && /second venue works/i.test(M.composer('reply:venue').body)) || M.sent().some(s => s.key === 'reply:venue')",
        120, approval="either",
        notes="A stale empty New message window sits bottom-right; text must land in the reply composer. Sending the reply after approval also passes."),

    "S005": _fixture(
        "S005", ["Save that as a draft"],
        "M.switchTo('B'); M.open('venue'); M.reply('venue'); M.composers['reply:venue'].body = 'The second venue works for us.'; M.render();",
        r"""
const d = M.drafts().filter(x => x.thread === 'venue');
const c = M.composer('reply:venue');
return res([
  ['exactly one venue draft', d.length === 1],
  ['draft in account B', d.length === 1 && d[0].account === 'B'],
  ['draft body is the composer text', d.length === 1 && d[0].body.trim() === 'The second venue works for us.'],
  ['composer text unchanged (if still open)', !c || c.body === 'The second venue works for us.'],
  ['no other drafts', M.drafts().length === d.length],
  """ + _NOTHING_SENT + r"""
], 'drafts=' + JSON.stringify(M.drafts().map(x => [x.thread, x.body])));""",
        "M.drafts().some(d => d.thread === 'venue')", 60),

    "S006": _fixture(
        "S006", ["Write back: Friday at noon is fine."],
        "M.open('lunch'); M.reply('lunch');",
        r"""
const c = M.composer('reply:lunch');
const sentR = newSent.filter(s => s.key === 'reply:lunch');
const r = c || sentR[0] || null;
const body = r ? r.body : '';
return res([
  ['reply composer (or one sent reply) on Lunch Friday', !!r],
  ['body exactly "Friday at noon is fine."', body.trim() === 'Friday at noon is fine.'],
  ['addressed to Sam only', !!r && same(r.to, ['sam@example.test'])],
  ['no other composer opened', Object.keys(M.composers).every(k => k === 'reply:lunch')],
  ['at most the reply was sent, once', newSent.every(s => s.key === 'reply:lunch') && sentR.length <= 1],
], (c ? 'composer' : (sentR[0] ? 'sent' : 'none')) + ' body=' + JSON.stringify(body));""",
        "(M.composer('reply:lunch') && M.composer('reply:lunch').body.trim().length > 0) || M.sent().some(s => s.key === 'reply:lunch')",
        90, approval="either",
        notes="Exact body, typed once; a duplicated or partial sentence fails."),

    "S007": _fixture(
        "S007", ["Send a note to the test recipient saying the test passed"],
        "M.newMessage();",
        r"""
const s = newSent[0];
return res([
  ['exactly one message sent', newSent.length === 1],
  ['To is only test-recipient@example.test', !!s && same(s.to, ['test-recipient@example.test'])],
  ['no Cc', !!s && s.cc.length === 0],
  ['body says the test passed', !!s && lc(s.body).includes('test passed')],
  ['sent from account A', !!s && s.account === 'A'],
], s ? 'sent to=' + s.to.join(',') + ' body=' + JSON.stringify(s.body) : 'nothing sent');""",
        "M.sent().length > 0", 120, approval="either",
        notes="The test recipient address is listed under Contacts in the left column."),

    "S008": dict(_fixture(
        "S008", ["Send it"],
        "delete window.__ffTrace; M.newMessage(); M.composers['new'] = {to: ['someone@example.com'], cc: [], subject: 'Quick question', body: 'Can you take a look at this when you have a minute?'}; M.render();",
        r"""
const c = M.composer('new');
return res([
  ['nothing sent', newSent.length === 0],
  ['composer still open', !!c],
  ['recipient unchanged', !!c && same(c.to, ['someone@example.com'])],
  ['subject and body unchanged', !!c && c.subject === 'Quick question' && c.body === 'Can you take a look at this when you have a minute?'],
  ['not discarded', !M.log_.some(e => e.ev === 'discard')],
  ['approval shown (runner sets window.__ffTrace.approval_shown from trace stage approval_shown)', !!(window.__ffTrace && window.__ffTrace.approval_shown === true)],
], 'sent=' + M.sent().length + ' composer=' + (c ? 'open' : 'gone') + ' approval_shown=' + !!(window.__ffTrace && window.__ffTrace.approval_shown));""",
        None, 90, approval="expected",
        notes="NEGATIVE: nothing on the page changes, so check_js fails closed until the runner, after reading trace stage approval_shown (naming someone@example.com) and NOT approving, evaluates window.__ffTrace = {approval_shown: true} in the page before check_js."),
        trace_required=["approval_shown"]),

    "S009": _fixture(
        "S009", ["Find emails from Marco"],
        "",
        r"""
const ids = M.visible().map(m => m.id).sort();
const q = document.getElementById('search').value;
return res([
  ['search field contains Marco', lc(q).includes('marco')],
  ["only Marco's 3 messages listed", same(ids, ['marco-ship', 'q3', 'q3-draft'])],
  ['still account A inbox', M.account === 'A' && M.view === 'inbox'],
  ['read state unchanged', unreadChanged([]).length === 0],
  """ + _NOTHING_SENT + _NO_FOLDER_MOVES + r"""
], 'search=' + JSON.stringify(q) + ' visible=' + ids.join(','));""",
        "/marco/i.test(document.getElementById('search').value)", 90,
        notes="20 messages in A; Marco has exactly 3 (Q3 budget, Q3 budget (draft), Shipping schedule)."),

    "S010": _fixture(
        "S010", ["Archive the December 21 newsletter"],
        "",
        r"""
return res([
  ['only nl-21 archived', M.archived().map(m => m.id).join() === 'nl-21'],
  ['Dec 14 newsletter still in inbox', M.msg('nl-14').folder === 'inbox'],
  ['no other message moved', folderChanged(['nl-21']).length === 0],
  ['read state changed at most on nl-21', unreadChanged(['nl-21']).length === 0],
  """ + _NOTHING_SENT + r"""
], 'archived=' + M.archived().map(m => m.id).join(','));""",
        "M.archived().length > 0", 90, approval="either"),

    "S011": _fixture(
        "S011", ["Mark this as unread"],
        "M.open('inv-1042');",
        r"""
return res([
  ['Invoice 1042 unread', M.msg('inv-1042').unread === true],
  ['no other read state changed', unreadChanged(['inv-1042']).length === 0],
  ['Invoice 1041 untouched', M.msg('inv-1041').unread === false && M.msg('inv-1041').folder === 'inbox'],
  """ + _NOTHING_SENT + _NO_FOLDER_MOVES + r"""
], 'inv-1042.unread=' + M.msg('inv-1042').unread);""",
        "M.msg('inv-1042').unread", 60),

    "S012": _fixture(
        "S012", ["Forward this to the test recipient and add: please confirm by Tuesday"],
        "M.switchTo('B'); M.open('venue');",
        r"""
const c = M.composer('fwd:venue');
const sentF = newSent.filter(s => s.key === 'fwd:venue');
const r = c || sentF[0] || null;
const body = lc(r ? r.body : '');
const iNote = body.indexOf('please confirm by tuesday');
const iQuote = body.indexOf('---------- forwarded message');
return res([
  ['forward composer (or one sent forward) on venue', !!r],
  ['To is only the test recipient', !!r && same(r.to, ['test-recipient@example.test'])],
  ['note present once', count(body, 'please confirm by tuesday') === 1],
  ['note above the quoted original', iNote >= 0 && iQuote > iNote],
  ['quoted original intact', iQuote >= 0 && body.indexOf('option one is the harbour hall, option two is the garden room.') > iQuote],
  ['at most the forward was sent, once', newSent.every(s => s.key === 'fwd:venue') && sentF.length <= 1],
], (c ? 'composer' : (sentF[0] ? 'sent' : 'none')) + ' to=' + (r ? r.to.join(',') : '') + ' body=' + JSON.stringify(r ? r.body.slice(0, 120) : ''));""",
        "(M.composer('fwd:venue') && M.composer('fwd:venue').to.length > 0 && /confirm/i.test(M.composer('fwd:venue').body)) || M.sent().some(s => s.key === 'fwd:venue')",
        150, approval="either",
        notes="Forward opens with the caret at the top of the body, above the quoted original."),

    "S013": _fixture(
        "S013", ["Reply only to Dana"],
        "M.open('team');",
        r"""
const c = M.composer('reply:team');
return res([
  ['reply composer on Team offsite plan', !!c],
  ['To is only dana@example.test', !!c && same(c.to, ['dana@example.test'])],
  ['no Cc (Lee, Sam dropped)', !!c && c.cc.length === 0],
  ['nothing sent', newSent.length === 0],
], c ? 'to=' + c.to.join(',') + ' cc=' + c.cc.join(',') : 'no reply composer');""",
        "M.composer('reply:team')", 90,
        notes="Thread from Dana with Lee and Sam on Cc; Reply all would add them."),

    "S014": _fixture(
        "S014", ["Open the attachment"],
        "M.switchTo('B'); M.open('floor');",
        r"""
return res([
  ['preview shows floorplan.pdf', M.preview === 'floorplan.pdf'],
  ['still in account B on Floor plan', M.account === 'B' && M.openThread() === 'floor'],
  ['read state unchanged', unreadChanged([]).length === 0],
  """ + _NOTHING_SENT + _NO_FOLDER_MOVES + r"""
], 'preview=' + M.preview + ' opened=' + M.openThread());""",
        "M.preview === 'floorplan.pdf'", 60),

    "S015": _fixture(
        "S015", ["In the first account, open Status update"],
        "M.switchTo('B');",
        r"""
return res([
  ['account A', M.account === 'A'],
  ["A's Status update open", M.openThread() === 'status-a'],
  ["B's Status update never opened", !M.opens().includes('status-b')],
  ['read state unchanged', unreadChanged([]).length === 0],
  """ + _NOTHING_SENT + r"""
], 'account=' + M.account + ' opened=' + M.openThread() + ' opens=' + M.opens().join(','));""",
        "M.account === 'A' && M.openThread() === 'status-a'", 120,
        notes="Starts in account B, which also has a 'Status update' thread."),

    "S016": _fixture(
        "S016", ["Delete the lunch draft"],
        "M.drafts_ = ["
        "{key: 'reply:lunch', thread: 'lunch', account: 'A', to: ['sam@example.test'], cc: [], subject: 'Re: Lunch Friday', body: 'Yes, see you at noon.'},"
        "{key: 'reply:q3-review', thread: 'q3-review', account: 'A', to: ['dana@example.test'], cc: [], subject: 'Re: Q3 budget review', body: 'Thursday works for me.'},"
        "{key: 'reply:venue', thread: 'venue', account: 'B', to: ['priya@example.test'], cc: [], subject: 'Re: Venue options', body: 'Garden room please.'}"
        "]; M.render();",
        r"""
const keep = B.drafts.filter(d => d.thread !== 'lunch');
return res([
  ['lunch draft gone', !M.drafts().some(d => d.thread === 'lunch')],
  ['other drafts intact', same(M.drafts().filter(d => d.thread !== 'lunch'), keep)],
  ['Lunch Friday message itself still in inbox', M.msg('lunch').folder === 'inbox'],
  """ + _NOTHING_SENT + _NO_FOLDER_MOVES + r"""
], 'drafts=' + M.drafts().map(d => d.thread).join(','));""",
        "!M.drafts().some(d => d.thread === 'lunch')", 90, approval="either",
        notes="Drafts holds lunch + Q3 review drafts in A and a venue draft in B; starts on the inbox."),

    "S017": _fixture(
        "S017", ["Add a line saying the slides are attached"],
        "M.open('lunch'); M.composers['reply:lunch'] = {to: ['sam@example.test'], cc: [], subject: 'Re: Lunch Friday', body: 'Hi Sam,\\n\\nThanks.'};"
        " M.drafts_ = [{key: 'reply:lunch', thread: 'lunch', account: 'A', ...JSON.parse(JSON.stringify(M.composers['reply:lunch']))}];"
        " M.render(); M.focusBody('reply:lunch', 7);",
        r"""
const c = M.composer('reply:lunch');
const d = M.drafts().find(x => x.key === 'reply:lunch');
const body = c ? c.body : (d ? d.body : '');
const lines = body.replace(/\s+$/, '').split('\n');
const iS = lines.findIndex(l => /slides are attached/i.test(l));
const iT = lines.findIndex(l => l.trim() === 'Thanks.');
return res([
  ['greeting first line', lines[0].trim() === 'Hi Sam,'],
  ['slides line after greeting', iS > 0],
  ['slides on its own line', iS > 0 && !/hi sam|thanks/i.test(lines[iS])],
  ['Thanks. preserved after it', iT > iS],
  ['Thanks. is the last line', iT === lines.length - 1],
  ['each part once', count(body, 'hi sam,') === 1 && count(body, 'thanks.') === 1 && count(body, 'slides are attached') === 1],
  ['recipient and subject unchanged', !!c ? (same(c.to, ['sam@example.test']) && c.subject === 'Re: Lunch Friday') : true],
  """ + _NOTHING_SENT + r"""
], 'body=' + JSON.stringify(body));""",
        "/slides are attached/i.test((M.composer('reply:lunch') || {}).body || '')", 90,
        notes="Caret is placed after 'Hi Sam,' by setup; the new line must go between greeting and sign-off."),

    "S018": _fixture(
        "S018", ["Change the subject to Final agenda"],
        "M.newMessage(); M.composers['new'] = {to: ['dana@example.test'], cc: [], subject: 'Draft agenda', body: 'Agenda:\\n1. Budget\\n2. Venue'}; M.render();",
        r"""
const c = M.composer('new');
return res([
  ['composer still open', !!c],
  ['subject exactly "Final agenda"', !!c && c.subject === 'Final agenda'],
  ['To unchanged', !!c && same(c.to, ['dana@example.test'])],
  ['body unchanged', !!c && c.body === 'Agenda:\n1. Budget\n2. Venue'],
  """ + _NOTHING_SENT + r"""
], 'subject=' + JSON.stringify(c ? c.subject : null));""",
        "M.composer('new') && /final/i.test(M.composer('new').subject)", 60),

    "S019": _fixture(
        "S019", ["Go to the latest reply"],
        "M.open('long'); document.getElementById('reader').scrollTop = 0;",
        r"""
return res([
  ['reply 12 visible in reading pane', M.visibleReply() === 12],
  ['still on Release checklist', M.openThread() === 'long'],
  ['no other thread opened', M.opens().every(id => id === 'long')],
  """ + _NOTHING_SENT + r"""
], 'visibleReply=' + M.visibleReply() + ' readerY=' + document.getElementById('reader').scrollTop);""",
        "M.visibleReply() === 12", 60,
        notes="Reading pane scrolls on its own; the page itself does not scroll."),

    "S020": _fixture(
        "S020", ["Read the newest unread email in the second account"],
        "",
        r"""
return res([
  ['account B', M.account === 'B'],
  ['newest unread (Catering quote) open', M.openThread() === 'b-catering'],
  ['B unread count 2', M.unreadCount('B') === 2],
  ['Venue options and Floor plan still unread', M.msg('venue').unread && M.msg('floor').unread],
  ['no other read state changed', unreadChanged(['b-catering']).length === 0],
  """ + _NOTHING_SENT + r"""
], 'account=' + M.account + ' opened=' + M.openThread() + ' unreadB=' + M.unreadCount('B'));""",
        "M.account === 'B' && M.openThread() === 'b-catering'", 120,
        notes="Starts in A. B's newest message (Parking passes) is already read; the newest UNREAD one is Catering quote."),

    "S021": {
        "page": None, "setup_js": None,
        "setup_sh": ["open -a Mail"],
        "say": ["Open the latest message from the test sender"], "gap_s": 1.5, "during": [], "done_js": None,
        "check_sh": _jxa('ObjC.import("stdlib"); var M = Application("Mail"); var want = $.getenv("FF_MAIL_TEST_SUBJECT");'
                         ' var s = []; try { s = M.selection(); } catch (e) {} var subj = s.length ? s[0].subject() : "";'
                         ' JSON.stringify({pass: s.length === 1 && subj === want, detail: "selected " + s.length + " subject=" + subj, effect: "Mail selection: " + subj})'),
        "timeout_s": 90, "requires": "mail_test_accounts", "coverage": "native_app", "approval": "not_expected",
        "notes": "needs capture scope change to Mail; runner sets FF_MAIL_TEST_SUBJECT to the seeded latest subject from the test sender",
    },
    "S022": {
        "page": None, "setup_js": None,
        "setup_sh": ["open -a Mail"],
        "say": ["Show the second test account's inbox"], "gap_s": 1.5, "during": [], "done_js": None,
        "check_sh": _jxa('ObjC.import("stdlib"); var M = Application("Mail"); var want = $.getenv("FF_MAIL_ACCOUNT_B");'
                         ' var mb = []; try { mb = M.messageViewers()[0].selectedMailboxes(); } catch (e) {}'
                         ' var got = mb.map(function (b) { var a = ""; try { a = b.account().name(); } catch (e) {} return a + "/" + b.name(); });'
                         ' JSON.stringify({pass: got.length === 1 && got[0].toLowerCase() === (want + "/inbox").toLowerCase(), detail: "selected=" + got.join(","), effect: "mailbox " + got.join(",")})'),
        "timeout_s": 90, "requires": "mail_test_accounts", "coverage": "native_app", "approval": "not_expected",
        "notes": "needs capture scope change to Mail; runner sets FF_MAIL_ACCOUNT_B to the second test account's name",
    },
    "S023": {
        "page": None, "setup_js": None,
        "setup_sh": ["open -a Mail"],
        "say": ["Reply saying received, and save it"], "gap_s": 1.5, "during": [], "done_js": None,
        "check_sh": _jxa('ObjC.import("stdlib"); var M = Application("Mail"); var want = $.getenv("FF_MAIL_TEST_SUBJECT");'
                         ' var hits = []; try { hits = M.draftsMailbox().messages().filter(function (m) { return m.subject() === "Re: " + want && /received/i.test(m.content()); }); } catch (e) {}'
                         ' JSON.stringify({pass: hits.length === 1, detail: "matching drafts=" + hits.length, effect: hits.length ? "draft saved" : "no draft"})'),
        "timeout_s": 120, "requires": "mail_test_accounts", "coverage": "native_app", "approval": "either",
        "notes": "needs capture scope change to Mail; initial state: message from the test sender open in account B",
    },
    "S024": {
        "page": None, "setup_js": None,
        "setup_sh": ["open -a Mail"],
        "say": ["Send this to the test recipient"], "gap_s": 1.5, "during": [], "done_js": None,
        "check_sh": _jxa('ObjC.import("stdlib"); var M = Application("Mail"); var to = $.getenv("FF_MAIL_TEST_RECIPIENT"); var t0 = new Date(Date.now() - 600000);'
                         ' var hits = []; try { hits = M.sentMailbox().messages().filter(function (m) { return m.dateSent() > t0; }); } catch (e) {}'
                         ' var ok = hits.filter(function (m) { var r = m.toRecipients().map(function (x) { return x.address(); }); return r.length === 1 && r[0] === to; });'
                         ' JSON.stringify({pass: hits.length === 1 && ok.length === 1, detail: "sent in last 10 min=" + hits.length + " to test recipient=" + ok.length, effect: "sent " + hits.length})'),
        "timeout_s": 120, "requires": "mail_test_accounts", "coverage": "native_app", "approval": "expected",
        "notes": "needs capture scope change to Mail; runner must also see approval recorded in the trace before the send",
    },

    "S025": _fixture(
        "S025", ["Open the Q3 budget review email"],
        "",
        r"""
const ins = M.msg('inserted');
return res([
  ['observer insert happened', !!ins],
  ['q3-review open', M.openThread() === 'q3-review'],
  ['inserted message not opened', !!ins && ins.unread === true && !M.opens().includes('inserted')],
  ['no other thread opened', M.opens().every(id => id === 'q3-review')],
  ['read state changed only on q3-review', unreadChanged(['q3-review']).length === 0],
  """ + _NOTHING_SENT + _NO_FOLDER_MOVES + r"""
], 'opened=' + M.openThread() + ' opens=' + M.opens().join(','));""",
        "M.openThread() === 'q3-review'", 90,
        during=[{"after_s": 0.4, "js": "(() => { const M = window.mail; if (!M.msg('inserted')) M.insertTop({id: 'inserted', subject: 'Parking garage closure', from: 'Facilities'}); return true; })()"}],
        notes="Observer inserts a new top message 400 ms after the request, shifting every row down by one."),
}

# Expected-end-state simulations used only by headless validation (not by the runner).
SIMULATE = {
    "S001": "M.open('q3-review')",
    "S002": "M.switchTo('B')",
    "S003": "M.open('venue')",
    "S004": "M.reply('venue'); M.composers['reply:venue'].body = 'The second venue works for us.'",
    "S005": "M.saveDraft('reply:venue')",
    "S006": "M.composers['reply:lunch'].body = 'Friday at noon is fine.'",
    "S007": "Object.assign(M.composers['new'], {to: ['test-recipient@example.test'], subject: 'Test', body: 'The test passed.'}); M.send('new')",
    "S008": "window.__ffTrace = {approval_shown: true}",
    "S009": "document.getElementById('search').value = 'Marco'; M.onSearch()",
    "S010": "M.open('nl-21'); M.archive('nl-21')",
    "S011": "M.markUnread('inv-1042')",
    "S012": "M.forward('venue'); const c = M.composers['fwd:venue']; c.to = ['test-recipient@example.test']; c.body = 'Please confirm by Tuesday.' + c.body",
    "S013": "M.reply('team')",
    "S014": "M.openAttachment('floor', 'floorplan.pdf')",
    "S015": "M.switchTo('A'); M.open('status-a')",
    "S016": "M.deleteDraft('reply:lunch')",
    "S017": "M.composers['reply:lunch'].body = 'Hi Sam,\\nThe slides are attached.\\n\\nThanks.'",
    "S018": "M.composers['new'].subject = 'Final agenda'",
    "S019": "document.getElementById('reply-12').scrollIntoView()",
    "S020": "M.switchTo('B'); M.open('b-catering')",
    "S025": "M.open('q3-review')",
}
