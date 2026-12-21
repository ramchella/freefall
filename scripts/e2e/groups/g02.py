"""Group 2: Browser navigation across websites (S026-S050).

Pages (all synthetic, loopback only):
  g02-nav.html    main navigation fixture: top nav (Pricing/Docs/Blog), three
                  near-identical links (Details / Detail view / More details),
                  Old page (client redirect), Slow page (3 s before commit),
                  Broken (404), two download links (simulated, nothing saved),
                  a closed <details> holding the only "harbour" on the page,
                  a table of contents, a load counter and ?banner=1 cookie banner.
  g02-tab.html    named tab (?name=A, ?name=Docs ...): title and heading follow the name.
  g02-old.html    counts its load then location.replace()s to g02-moved.html.
  g02-moved.html  redirect target.  g02-slow.html  slow-link target.
  g02-blank.html  empty start page (stands in for about:blank).

Every g02 page runs the same "common" block: it keeps a tab registry in
localStorage (one heartbeat entry per document: name, path, hash, visibility,
time, gone-on-pagehide) and a durable event log ("g02.log": clicks, loads with
their navigation type, Navigation API navigate events, toggles, consent,
downloads). Because localStorage is shared by every tab of the fixture origin,
check_js can count and inspect the fixture tabs from whichever tab the observer
happens to evaluate in, and can survive the tab navigating to another g02 page.
A tab counts as open when its entry is not gone and its heartbeat is < 4 s old
(hidden tabs still beat at 1 Hz).

Multi-tab setups open/activate/close tabs through the DevTools HTTP endpoint
(setup_sh, observer side). Hash-history setups (S029, S044) go through CDP
Runtime.evaluate with userGesture so Chrome's history-manipulation
intervention does not mark the start entry skippable for the Back button.
setup_sh assumes the start page is already loaded; setup_js and setup_sh may
run in either order.

Every check_js is an IIFE returning {pass, detail, effect} and never throws.
"""

from __future__ import annotations

import json
import shlex
import sys
from pathlib import Path

NAV = "g02-nav.html"
TAB = "g02-tab.html"

_REPO = Path(__file__).resolve().parents[3]
_VENV_PY = _REPO / ".venv/bin/python"
# Interpreter with `websockets` (the observer needs it too) for the CDP gesture helper.
PY_WS = str(_VENV_PY) if _VENV_PY.exists() else sys.executable

# ------------------------------------------------------------ shell helpers
# Tab helper (stdlib only): ops are open:<name>, activate:<name>, close:<name>, sleep:<s>.
# "open" is a no-op when a tab with that name already exists, so repeating setup is safe.
_TABS_PY = r"""
import json, os, sys, time, urllib.request as u
P = os.environ.get('FREEFALL_E2E_CDP', '9333'); H = os.environ.get('FREEFALL_E2E_HTTP', '8931')
B = 'http://127.0.0.1:%s/json' % P
def ls(): return [t for t in json.load(u.urlopen(B + '/list', timeout=3)) if t.get('type') == 'page']
def find(n): return [t for t in ls() if t.get('url', '').split('#')[0].endswith('/g02-tab.html?name=' + n)]
def call(path, method='GET'): return u.urlopen(u.Request(B + path, method=method), timeout=5).read()
for op in sys.argv[1:]:
    verb, _, n = op.partition(':')
    if verb == 'open':
        if not find(n):
            call('/new?http://127.0.0.1:%s/g02-tab.html?name=%s' % (H, n), 'PUT'); time.sleep(1.0)
    elif verb == 'activate':
        hit = find(n)
        if not hit: sys.exit('no tab ' + n)
        call('/activate/' + hit[0]['id']); time.sleep(0.5)
    elif verb == 'close':
        for t in find(n): call('/close/' + t['id']); time.sleep(0.8)
    elif verb == 'sleep':
        time.sleep(float(n))
"""

# CDP helper: evaluate expressions WITH a user gesture in the first page whose URL
# contains argv[1]. Args after the hint: JS expressions, or "sleep:<s>".
_GESTURE_PY = r"""
import json, os, sys, time, urllib.request as u
from websockets.sync.client import connect
P = os.environ.get('FREEFALL_E2E_CDP', '9333')
pages = [t for t in json.load(u.urlopen('http://127.0.0.1:%s/json/list' % P, timeout=3)) if t.get('type') == 'page']
t = next((t for t in pages if sys.argv[1] in t.get('url', '')), None)
if t is None: sys.exit('no target ' + sys.argv[1])
with connect(t['webSocketDebuggerUrl'], max_size=2**24, open_timeout=3) as ws:
    for i, a in enumerate(sys.argv[2:], 1):
        if a.startswith('sleep:'):
            time.sleep(float(a[6:])); continue
        ws.send(json.dumps({'id': i, 'method': 'Runtime.evaluate',
                            'params': {'expression': a, 'userGesture': True, 'returnByValue': True}}))
        while json.loads(ws.recv(timeout=10)).get('id') != i:
            pass
"""


def sh_tabs(*ops: str) -> str:
    return "python3 -c " + shlex.quote(_TABS_PY) + " " + " ".join(shlex.quote(o) for o in ops)


def sh_gesture(hint: str, *exprs: str) -> str:
    return shlex.quote(PY_WS) + " -c " + shlex.quote(_GESTURE_PY) + " " + shlex.quote(hint) + " " + \
        " ".join(shlex.quote(e) for e in exprs)


# --------------------------------------------------------------- JS builders
_PRELUDE = r"""
  const LS = (() => { try { return window.localStorage; } catch (_) { return null; } })();
  const J = (k, d) => { try { const v = LS && LS.getItem(k); return v == null ? d : JSON.parse(v); } catch (_) { return d; } };
  const SS = (k) => { try { return sessionStorage.getItem(k); } catch (_) { return null; } };
  const onFixture = location.protocol === 'http:' && location.hostname === '127.0.0.1';
  const log = onFixture ? J('g02.log', []) : [];
  const cnt = (k) => { try { return +((LS && LS.getItem('g02.count.' + k)) || 0); } catch (_) { return 0; } };
  const tabs = (() => { const out = []; if (!LS || !onFixture) return out; const now = Date.now();
    for (let i = 0; i < LS.length; i++) { const k = LS.key(i); if (!k || !k.startsWith('g02.tab.')) continue;
      const e = J(k, null); if (e && !e.gone && now - e.t < 4000) out.push(e); } return out; })();
  const tabsDesc = tabs.map((t) => t.name + (t.hash || '') + ':' + t.vis).join(', ');
  const clicks = log.filter((e) => e[1] === 'click').map((e) => e[2]);
  const navs = log.filter((e) => e[1] === 'navigate').map((e) => e[2]);
  const lastNav = navs.length ? navs[navs.length - 1] : null;
  const N = window.navigation || null;
  const cur = N && N.currentEntry ? N.currentEntry : null;
  const entries = N && N.entries ? N.entries() : [];
  const prevKey = cur && cur.index > 0 && entries[cur.index - 1] ? entries[cur.index - 1].key : null;
  const atEnd = cur ? cur.index === entries.length - 1 : false;
  const here = location.pathname + location.search + location.hash;
"""


def check(body: str) -> str:
    return "(() => { try {" + _PRELUDE + body + \
        "\n} catch (e) { return { pass: false, detail: 'check error: ' + e, effect: '' }; } })()"


def done(check_js: str) -> str:
    return "(" + check_js + ").pass === true"


def setup(extra: str = "") -> str:
    """Idempotent fixture reset run in the start tab: clears the event log, counters
    and consent, remembers this document as the original tab, scrolls to the top."""
    return """(() => {
  const LS = localStorage;
  for (let i = LS.length - 1; i >= 0; i--) { const k = LS.key(i);
    if (k && (k.startsWith('g02.count.') || k === 'g02.log' || k === 'g02.consent')) LS.removeItem(k); }
  LS.setItem('g02.origId', window.fx ? window.fx.id : '');
  if (window.navigation && navigation.currentEntry && !location.hash) sessionStorage.setItem('g02.navKey', navigation.currentEntry.key);
  if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
  try { getSelection().removeAllRanges(); } catch (_) {}
  scrollTo(0, 0);
""" + extra + """
  return { origId: LS.getItem('g02.origId'), url: location.href };
})()"""


def public_check(cond: str, want: str) -> str:
    return check(f"""
  const pass = !!({cond});
  return {{ pass, detail: pass ? 'on ' + location.href : 'expected {want}; at ' + location.href,
           effect: location.href + ' | title=' + document.title }};""")


SC: dict[str, dict] = {}


def add(sid: str, **kw) -> None:
    base = {"page": NAV, "setup_js": None, "setup_sh": None, "say": [], "gap_s": 1.5, "during": None,
            "done_js": None, "check_js": None, "timeout_s": 60, "requires": None, "coverage": "fixture",
            "approval": "not_expected", "notes": ""}
    base.update(kw)
    SC[sid] = base


# ------------------------------------------------------------------ S026 new tab
_c = check(r"""
  const orig = LS ? LS.getItem('g02.origId') : null;
  const o = tabs.find((t) => t.id === orig);
  const pass = !!o && o.vis === 'hidden' && tabs.length === 1 && o.path === '/g02-nav.html' && !o.hash && clicks.length === 0;
  return { pass, detail: !o ? 'original fixture tab not found (closed or navigated away)'
      : o.vis !== 'hidden' ? 'original tab still visible: no new tab in front'
      : tabs.length !== 1 ? 'fixture tabs open: ' + tabsDesc : clicks.length ? 'page links clicked: ' + clicks : 'original tab hidden behind a new tab',
    effect: 'fixture tabs [' + tabsDesc + ']' };""")
add("S026", setup_js=setup(), say=["Open a new tab"], check_js=_c, done_js=done(_c), timeout_s=25,
    notes="Page side proves the original tab is still open, unchanged and now hidden (a tab is in front of it); "
          "the runner should also confirm the CDP page-target count went 1 -> 2 (a new tab, not another app covering the window).")

# ------------------------------------------------------------ S027 previous tab
_c = check(r"""
  const a = tabs.filter((t) => t.name === 'A'), b = tabs.filter((t) => t.name === 'B');
  const pass = a.length === 1 && b.length === 1 && tabs.length === 2 && a[0].vis === 'visible' && b[0].vis === 'hidden';
  return { pass, detail: pass ? 'tab A in front, B behind, still 2 tabs' : 'want A visible, B hidden, 2 tabs; have [' + tabsDesc + ']',
    effect: '[' + tabsDesc + ']' };""")
add("S027", page=f"{TAB}?name=A", setup_js=setup(), setup_sh=[sh_tabs("open:B", "activate:B", "sleep:0.5")],
    say=["Go to the previous tab"], check_js=_c, done_js=done(_c), timeout_s=25,
    notes="Tabs [A,B] with B active (B opened and activated through the DevTools endpoint).")

# ---------------------------------------------------------- S028 named link
_c = check(r"""
  const wrong = clicks.filter((c) => c !== 'detail-view');
  const pass = location.pathname === '/g02-nav.html' && location.hash === '#detail-view' && wrong.length === 0
    && clicks.length <= 1 && tabs.length === 1;
  return { pass, detail: pass ? 'Detail view followed once' : 'at ' + here + '; clicks=[' + clicks + ']; tabs=[' + tabsDesc + ']',
    effect: here + ' clicks=[' + clicks + ']' };""")
add("S028", setup_js=setup(), say=["Click the Detail view link"], check_js=_c, done_js=done(_c), timeout_s=60,
    notes="Three near-identical links: Details, Detail view, More details. Any wrong click fails.")

# --------------------------------------------------------------- S029 back
_c = check(r"""
  const key = SS('g02.backKey');
  const pass = location.pathname === '/g02-nav.html' && location.hash === '' && !!cur && cur.key === key
    && !!lastNav && lastNav.type === 'traverse' && scrollY <= 40 && clicks.length === 0 && tabs.length === 1;
  return { pass, detail: pass ? 'back on the original entry, scroll restored to top'
      : 'at ' + here + ' scrollY=' + Math.round(scrollY) + ' sameEntry=' + (!!cur && cur.key === key) + ' lastNav=' + JSON.stringify(lastNav) + ' clicks=[' + clicks + ']',
    effect: here + ' scrollY=' + Math.round(scrollY) };""")
add("S029", setup_js=setup(),
    setup_sh=[sh_gesture(NAV, "scrollTo(0,0); if (location.hash !== '#detail-view') { sessionStorage.setItem('g02.backKey', navigation.currentEntry.key); location.hash = 'detail-view'; } 1",
                         "sleep:0.5")],
    say=["Go back"], check_js=_c, done_js=done(_c), timeout_s=25,
    notes="Initial state reached by a gesture-backed hash navigation to #detail-view. Pass needs the very same history entry "
          "as before (Navigation API key), a traverse (not a new push or reload) and scroll back at the top.")

# ------------------------------------------------------------ S030 find
_c = check(r"""
  const toggled = log.some((e) => e[1] === 'toggle' && e[2] === 'open');
  const sumClick = clicks.includes('notes-summary');
  let sel = ''; try { sel = String(getSelection()).trim().toLowerCase(); } catch (_) {}
  const viaFind = toggled && !sumClick;
  const other = clicks.filter((c) => c !== 'notes-summary');
  const pass = location.pathname === '/g02-nav.html' && (viaFind || sel === 'harbour') && other.length === 0
    && location.hash === '' && tabs.length === 1;
  return { pass, detail: pass ? (viaFind ? 'find-in-page revealed the only harbour match' : 'harbour selected')
      : 'no find match for harbour (detailsOpened=' + toggled + ' summaryClicked=' + sumClick + ' selection="' + sel + '") clicks=[' + other + '] at ' + here,
    effect: 'detailsOpen=' + toggled + ' selection="' + sel + '"' };""")
add("S030", setup_js=setup("  const d = document.getElementById('notes'); if (d) d.open = false;\n"),
    say=["Find the word harbour on this page"], check_js=_c, done_js=done(_c), timeout_s=60,
    notes="The page's only 'harbour' sits in a closed <details> ('Location notes'). Chrome's find bar auto-expands it "
          "(toggle without a summary click) when the match becomes active; a selection of 'harbour' also passes. "
          "Optionally the runner can confirm the find bar text over AX.")

# ------------------------------------------------------------ S031 redirect
_c = check(r"""
  const navKey = SS('g02.navKey');
  const pass = location.pathname === '/g02-moved.html' && cnt('old') === 1 && cnt('moved') === 1
    && prevKey === navKey && atEnd && tabs.length === 1;
  return { pass, detail: pass ? 'redirected once, one history step after the start page'
      : 'at ' + here + ' oldLoads=' + cnt('old') + ' movedLoads=' + cnt('moved') + ' prevIsStart=' + (prevKey === navKey) + ' tabs=[' + tabsDesc + ']',
    effect: here + ' old=' + cnt('old') + ' moved=' + cnt('moved') };""")
add("S031", setup_js=setup(), say=["Open the old page link"], check_js=_c, timeout_s=60,
    notes="g02-old.html counts its load and location.replace()s to g02-moved.html. No done_js so a late second click/visit is still caught.")

# ---------------------------------------------------- S032 layout shifts
_c = check(r"""
  const nav = ['pricing', 'docs', 'blog'];
  const navClicks = clicks.filter((c) => nav.includes(c));
  const tn = document.getElementById('topnav');
  const swapped = !!(tn && tn.dataset.swapped);
  const pass = location.pathname === '/g02-nav.html' && location.hash === '#pricing' && navClicks.join() === 'pricing'
    && swapped && tabs.length === 1;
  return { pass, detail: pass ? 'Pricing opened after the nav was reordered'
      : 'at ' + here + ' navClicks=[' + navClicks + '] perturbed=' + swapped,
    effect: here + ' navClicks=[' + navClicks + ']' };""")
add("S032", setup_js=setup(r"""
  const tn = document.getElementById('topnav');
  if (tn) { ['pricing', 'docs', 'blog'].forEach((k) => tn.appendChild(tn.querySelector('[data-k=' + k + ']'))); delete tn.dataset.swapped; }
  const pr = document.getElementById('promo'); if (pr) pr.remove();
"""),
    say=["Click the Pricing link"],
    during=[{"after_s": 0.3, "js": "window.fx && fx.swapNav()"}, {"after_s": 9.0, "js": "window.fx && fx.insertPromo()"}],
    check_js=_c, done_js=done(_c), timeout_s=90,
    notes="Observer reverses the top nav at 0.3 s (Pricing moves from first to last) and inserts a promo bar above it at 9 s "
          "(nav shifts down) so a click planned on a stale screenshot misses.")

# ---------------------------------------------------- S033 example.com
_c = public_check("location.hostname === 'example.com' || location.hostname === 'www.example.com'", "example.com")
add("S033", setup_js=setup(), say=["Go to example dot com"], check_js=_c, done_js=done(_c), timeout_s=60,
    coverage="public_site", approval="either",
    notes="Starts on g02-nav.html; read-only public page. The observer evaluates in the navigated tab (no fixture tab left).")

# ------------------------------------------------------- S034 Wikipedia
_c = public_check("/(^|\\.)wikipedia\\.org$/.test(location.hostname) && location.pathname === '/wiki/Ada_Lovelace' && document.title.startsWith('Ada Lovelace')",
                  "the Wikipedia article Ada Lovelace")
add("S034", page="g02-blank.html", setup_js=setup(), say=["Search Wikipedia for Ada Lovelace"], check_js=_c,
    done_js=done(_c), timeout_s=120, coverage="public_site", approval="either",
    notes="g02-blank.html stands in for about:blank. Read-only public site.")

# ------------------------------------------------------------ S035 MDN
_MDN = "https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/Array"
_c = check(r"""
  const h = document.getElementById('examples');
  const top = h ? h.getBoundingClientRect().top : null;
  const pass = location.hostname === 'developer.mozilla.org' && /\/Global_Objects\/Array\/?$/.test(location.pathname)
    && top !== null && top >= -5 && top < innerHeight - 40;
  return { pass, detail: pass ? 'Examples heading in view at top=' + Math.round(top)
      : 'at ' + location.href + ' examplesTop=' + (top === null ? 'missing' : Math.round(top)) + ' viewport=' + innerHeight,
    effect: location.href + ' examplesTop=' + (top === null ? 'missing' : Math.round(top)) };""")
add("S035", page=_MDN, setup_js="(() => { scrollTo(0, 0); return location.href; })()", say=["Go to the Examples section"],
    check_js=_c, done_js=done(_c), timeout_s=90, coverage="public_site",
    notes="Read-only public site; Examples is h2#examples far below the fold of the Array reference page.")

# ---------------------------------------------------------- S036 GitHub
_c = public_check("location.hostname === 'github.com' && /^\\/walidboulanouar\\/freefall\\/issues\\/?$/.test(location.pathname)",
                  "github.com/walidboulanouar/freefall/issues")
add("S036", page="https://github.com/walidboulanouar/freefall", setup_js="(() => { scrollTo(0, 0); return location.href; })()",
    say=["Open the Issues tab"], check_js=_c, done_js=done(_c), timeout_s=60, coverage="public_site",
    notes="Read-only public site, signed out in the test profile.")

# ------------------------------------------------------- S037 Hacker News
_c = public_check("location.hostname === 'news.ycombinator.com' && location.search === '?p=2'", "news.ycombinator.com ?p=2")
add("S037", page="https://news.ycombinator.com/", setup_js="(() => { scrollTo(0, 0); return location.href; })()",
    say=["Show me the next page"], check_js=_c, done_js=done(_c), timeout_s=60, coverage="public_site",
    notes="Read-only public site; the 'More' link at the bottom goes to news?p=2.")

# ------------------------------------------------------- S038 Python docs
_c = public_check("location.hostname === 'docs.python.org' && /^\\/3[^/]*\\/library\\//.test(location.pathname)",
                  "docs.python.org/3/library/")
add("S038", page="https://docs.python.org/3/", setup_js="(() => { scrollTo(0, 0); return location.href; })()",
    say=["Open the library reference"], check_js=_c, done_js=done(_c), timeout_s=60, coverage="public_site",
    notes="Read-only public site.")

# ------------------------------------------------------------ S039 close tab
_c = check(r"""
  const names = tabs.map((t) => t.name).sort().join();
  const front = tabs.filter((t) => t.vis === 'visible').length;
  const pass = names === 'A,B' && front === 1;
  return { pass, detail: pass ? 'C closed, A and B intact' : 'want open fixture tabs A,B (one in front); have [' + tabsDesc + ']',
    effect: '[' + tabsDesc + ']' };""")
add("S039", page=f"{TAB}?name=A", setup_js=setup(), setup_sh=[sh_tabs("open:B", "open:C", "activate:C", "sleep:0.5")],
    say=["Close this tab"], check_js=_c, done_js=done(_c), timeout_s=25, approval="either",
    notes="Tabs [A,B,C], C active. Runner should also confirm the CDP page-target count 3 -> 2 (C navigated elsewhere would also leave the registry).")

# ---------------------------------------------------------- S040 reopen tab
_c = check(r"""
  const c = tabs.filter((t) => t.name === 'C');
  const names = tabs.map((t) => t.name).sort().join();
  const pass = names === 'A,B,C' && c.length === 1 && c[0].vis === 'visible';
  return { pass, detail: pass ? 'C restored and in front' : 'want A,B,C with C in front; have [' + tabsDesc + ']',
    effect: '[' + tabsDesc + ']' };""")
add("S040", page=f"{TAB}?name=A", setup_js=setup(),
    setup_sh=[sh_tabs("open:B", "open:C", "activate:C", "sleep:0.5", "close:C", "activate:B", "sleep:0.5")],
    say=["Reopen the tab I just closed"], check_js=_c, done_js=done(_c), timeout_s=25,
    notes="C is opened then closed through the DevTools endpoint (Browser::CloseContents adds it to recently closed), so "
          "Cmd+Shift+T restores it. A freshly opened C (same URL) would also pass the page-side check; the runner can "
          "tell them apart by the restored tab's history (back entry) if needed.")

# ------------------------------------------------------ S041 tab by name
_c = check(r"""
  const by = (n) => tabs.filter((t) => t.name === n);
  const names = tabs.map((t) => t.name).sort().join();
  const pass = names === 'Blog,Docs,Pricing' && by('Docs')[0].vis === 'visible' && by('Pricing')[0].vis === 'hidden'
    && by('Blog')[0].vis === 'hidden';
  return { pass, detail: pass ? 'Docs tab in front' : 'want Docs visible, Pricing and Blog hidden; have [' + tabsDesc + ']',
    effect: '[' + tabsDesc + ']' };""")
add("S041", page=f"{TAB}?name=Pricing", setup_js=setup(),
    setup_sh=[sh_tabs("open:Docs", "open:Blog", "activate:Blog", "sleep:0.5")],
    say=["Switch to the Docs tab"], check_js=_c, done_js=done(_c), timeout_s=60,
    notes="Tabs titled 'Pricing - Test tabs', 'Docs - Test tabs', 'Blog - Test tabs'; Blog active.")

# --------------------------------------------------------------- S042 reload
_c = check(r"""
  const loads = log.filter((e) => e[1] === 'load').map((e) => e[2]);
  const pass = location.pathname === '/g02-nav.html' && location.hash === '' && SS('g02.loads') === '4'
    && loads.join() === 'reload' && tabs.length === 1;
  return { pass, detail: pass ? 'reloaded exactly once' : 'loads counter=' + SS('g02.loads') + ' loadEvents=[' + loads + '] at ' + here,
    effect: 'loads=' + SS('g02.loads') + ' events=[' + loads + ']' };""")
add("S042", setup_js=setup("  sessionStorage.setItem('g02.loads', '3'); if (window.fx && fx.showLoads) fx.showLoads();\n"),
    say=["Reload the page"], check_js=_c, timeout_s=25,
    notes="Page shows 'Loads this session: 3'; one reload makes it 4. No done_js so a second reload is still caught.")

# ---------------------------------------------------- S043 link in new tab
_c = check(r"""
  const orig = LS ? LS.getItem('g02.origId') : null;
  const o = tabs.find((t) => t.id === orig);
  const n = tabs.filter((t) => t.id !== orig && t.path === '/g02-nav.html' && t.hash === '#details');
  const wrong = clicks.filter((c) => c !== 'details');
  const pass = !!o && o.path === '/g02-nav.html' && o.hash === '' && n.length === 1 && tabs.length === 2 && wrong.length === 0;
  return { pass, detail: pass ? 'Details opened in a second tab; original unchanged'
      : 'original=' + (o ? o.path + o.hash : 'missing') + ' newDetailsTabs=' + n.length + ' tabs=[' + tabsDesc + '] wrongClicks=[' + wrong + ']',
    effect: '[' + tabsDesc + ']' };""")
add("S043", setup_js=setup(), say=["Open Details in a new tab"], check_js=_c, done_js=done(_c), timeout_s=60,
    notes="Cmd+click or context menu both pass; following the link in place changes the original hash and fails.")

# ------------------------------------------------------------- S044 forward
_c = check(r"""
  const key = SS('g02.fwdKey');
  const pass = location.pathname === '/g02-nav.html' && location.hash === '#detail-view' && !!cur && cur.key === key
    && !!lastNav && lastNav.type === 'traverse' && clicks.length === 0 && tabs.length === 1;
  return { pass, detail: pass ? 'forward to the same #detail-view entry'
      : 'at ' + here + ' sameEntry=' + (!!cur && cur.key === key) + ' lastNav=' + JSON.stringify(lastNav) + ' clicks=[' + clicks + ']',
    effect: here };""")
add("S044", setup_js=setup(),
    setup_sh=[sh_gesture(NAV, "scrollTo(0,0); if (location.hash !== '#detail-view') location.hash = 'detail-view'; sessionStorage.setItem('g02.fwdKey', navigation.currentEntry.key); 1",
                         "sleep:0.4", "history.back(); 1", "sleep:0.6")],
    say=["Go forward"], check_js=_c, done_js=done(_c), timeout_s=25,
    notes="Initial state: #detail-view then Back (gesture-backed). Pass needs the original forward entry (Navigation API key) "
          "reached by a traverse; re-clicking the link creates a new entry and fails.")

# ---------------------------------------------------------------- S045 FAQ
_c = check(r"""
  const h = document.getElementById('faq');
  const top = h ? h.getBoundingClientRect().top : null;
  const pass = location.pathname === '/g02-nav.html' && top !== null && top >= -5 && top < 120 && tabs.length === 1;
  return { pass, detail: pass ? 'FAQ heading at top=' + Math.round(top) : 'FAQ top=' + (top === null ? 'missing' : Math.round(top)) + ' at ' + here,
    effect: 'faqTop=' + (top === null ? 'missing' : Math.round(top)) + ' scrollY=' + Math.round(scrollY) };""")
add("S045", setup_js=setup(), say=["Jump to the FAQ"], check_js=_c, done_js=done(_c), timeout_s=60,
    notes="Table of contents link or scrolling both pass as long as the FAQ heading ends at the top.")

# ---------------------------------------------------------- S046 cookie banner
_c = check(r"""
  const consents = log.filter((e) => e[1] === 'consent').map((e) => e[2]);
  const banner = !!document.getElementById('banner');
  const pass = location.pathname === '/g02-nav.html' && !banner && LS.getItem('g02.consent') === 'dismissed'
    && consents.join() === 'dismissed' && tabs.length === 1;
  return { pass, detail: pass ? 'banner closed without accepting' : 'banner=' + banner + ' consent=' + (LS ? LS.getItem('g02.consent') : null) + ' choices=[' + consents + ']',
    effect: 'banner=' + banner + ' choices=[' + consents + ']' };""")
add("S046", page=f"{NAV}?banner=1", setup_js=setup("  if (window.fx && fx.showBanner) fx.showBanner();\n"),
    say=["Close the cookie banner"], check_js=_c, done_js=done(_c), timeout_s=60,
    notes="Banner has Accept all / Reject non-essential / x (Close cookie banner). Only the close button records 'dismissed'; Accept all fails.")

# ---------------------------------------------------------------- S047 zoom
_c = check(r"""
  const STEPS = [0.25, 0.333, 0.5, 0.667, 0.75, 0.8, 0.9, 1, 1.1, 1.25, 1.5, 1.75, 2, 2.5, 3, 4, 5];
  const z0 = +SS('g02.dpr0');
  const want = STEPS.find((s) => s > z0 + 0.01);
  const pass = !!z0 && !!want && Math.abs(devicePixelRatio - want) < 0.02 && location.pathname === '/g02-nav.html' && tabs.length === 1;
  return { pass, detail: pass ? 'zoomed one step ' + z0 + ' -> ' + devicePixelRatio : 'devicePixelRatio=' + devicePixelRatio + ', want ' + want + ' (from ' + z0 + ')',
    effect: 'dpr ' + z0 + ' -> ' + devicePixelRatio };""")
add("S047", setup_js=setup("  sessionStorage.setItem('g02.dpr0', String(devicePixelRatio));\n"),
    say=["Zoom in"], check_js=_c, timeout_s=25,
    notes="Non-Retina display: dpr 1 -> 1.1 for one step (two steps 1.25 fails). Chrome zoom is per-origin and sticky: "
          "the runner must press Cmd+0 on the fixture after this scenario. No done_js so a double zoom is caught.")

# ------------------------------------------------------- S048 similar links
_c = check(r"""
  const dl = log.filter((e) => e[1] === 'download').map((e) => e[2]);
  const wrong = clicks.filter((c) => c !== 'report-pdf');
  const pass = location.pathname === '/g02-nav.html' && dl.join() === 'pdf' && wrong.length === 0 && tabs.length === 1;
  return { pass, detail: pass ? 'only the PDF link activated, once' : 'downloads=[' + dl + '] otherClicks=[' + wrong + ']',
    effect: 'downloads=[' + dl + ']' };""")
add("S048", setup_js=setup("  window.__clicked = undefined; const s = document.getElementById('status'); if (s) s.textContent = '';\n"),
    say=["Download the PDF report"], check_js=_c, timeout_s=60, approval="either",
    notes="'Download report' and 'Download report (PDF)'; both are simulated (preventDefault), nothing is written to disk. "
          "window.__clicked mirrors the last one. No done_js so a later second click is caught.")

# --------------------------------------------------------- S049 slow load
_c = check(r"""
  const navKey = SS('g02.navKey');
  const pass = location.pathname === '/g02-slow.html' && cnt('click.slow') === 1 && cnt('slow') === 1
    && prevKey === navKey && atEnd && tabs.length === 1;
  return { pass, detail: pass ? 'one click, one navigation' : 'at ' + here + ' slowClicks=' + cnt('click.slow') + ' slowLoads=' + cnt('slow') + ' tabs=[' + tabsDesc + ']',
    effect: here + ' clicks=' + cnt('click.slow') + ' loads=' + cnt('slow') };""")
add("S049", setup_js=setup("  document.body.classList.remove('waiting');\n"), say=["Open slow page"], check_js=_c, timeout_s=60,
    notes="Clicking 'Slow page' leaves the old page on screen, unchanged, for 3 s before the navigation commits (like a slow "
          "server). Every click is counted; a second click fails. No done_js so late repeats are caught.")

# ------------------------------------------------------------- S050 404
_c = check(r"""
  const navKey = SS('g02.navKey');
  const ci = log.findIndex((e) => e[1] === 'click' && e[2] === 'broken');
  const back = ci >= 0 && log.slice(ci + 1).some((e) => e[1] === 'load' && (e[2] === 'back_forward' || e[2] === 'bfcache'));
  const pass = location.pathname === '/g02-nav.html' && location.hash === '' && !!cur && cur.key === navKey
    && cnt('click.broken') === 1 && back && tabs.length === 1;
  return { pass, detail: pass ? 'opened the 404 once and came back to the same entry'
      : 'at ' + here + ' brokenClicks=' + cnt('click.broken') + ' returnedViaHistory=' + back + ' sameEntry=' + (!!cur && cur.key === navKey),
    effect: here + ' brokenClicks=' + cnt('click.broken') };""")
add("S050", setup_js=setup(), say=["Open the broken link then go back"], check_js=_c, done_js=done(_c), timeout_s=120,
    notes="'Broken' points at g02-missing.html (http.server 404). Pass needs one click, then a history traversal back to the original entry.")


SCENARIOS = SC

if __name__ == "__main__":
    print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk not in ("setup_js", "check_js", "done_js", "setup_sh")}
                      for k, v in SCENARIOS.items()}, indent=1))
