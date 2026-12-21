"""Instant commands: a small English grammar matched before any model call.

    open <app or folder>       -> open "<name>"
    scroll up|down [N]         -> scroll X Y 0 DY   (N notches of 3 lines, default 3)
    scroll down a [full] page | page down | scroll up 2 pages | half a page
                               -> scroll X Y 0 DY   (a page is 85% of the frame height)
                                  (whole pages in a background Mac browser: one
                                  press pagedown|pageup per page, browser_page_keys)
    next tab | previous tab    -> press control+tab | press control+shift+tab
    zoom in | zoom out         -> press cmd+= | press cmd+-   (ctrl on Windows and Linux)
    find | open the find bar | go back | go forward | reload | new tab | undo
    (and Spanish: buscar en esta página, atrás, adelante, recargar, nueva pestaña, deshacer)
                               -> press cmd+f | cmd+[ | cmd+] | cmd+r | cmd+t | cmd+z
                                  (ctrl+f, alt+left, alt+right, ctrl+r, ctrl+t, ctrl+z off macOS)
                                  all but undo only in a known browser (is_browser)
    press <key chord>          -> press <chord>
    click | double click | right click   -> at the pointer
    type <text>                -> type "<text>"
    again | a little more      -> within 15 s of a scroll, and no other input
                                  since: the same scroll (a little more: half of it)
    another page | one more page -> the same scroll again within 15 s, else one page down

A match becomes ordinary command lines. The session runs them through the
safety gate and its mode (dry-run, background, drive) exactly like lines a
model wrote. Anything else, including a phrase that only looks like one of
these ("open the settings and turn on dark mode", "type a reply to Anna"),
returns None and goes to the model as before. No model, network or key is
needed for a match.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from pathlib import PureWindowsPath

from .act.keys import command_key, parse_combo
from .platforms import resolve_platform
from .commands import MAX_TYPE_CHARS, quote
from .commands import MAX_OPEN_CHARS as MAX_LINK_CHARS
from .open_links import instant_link, link_error

REPEAT_WINDOW_S = 15.0
NOTCH_PX = 120  # one scroll notch: 3 lines of 40 px in screenshot space
LINE_PX = NOTCH_PX // 3
DEFAULT_NOTCHES = 3
MAX_NOTCHES = 30
MAX_OPEN_CHARS = 60
PAGE_FRACTION = 0.85  # a page: this much of the frame height, so a little context stays
MAX_PAGES = 10
# Between page keys of one request ("scroll down five pages" in a background
# browser, browser_page_keys) and between Live page scrolls: time to see each
# page and to stop before the next.
PAGE_INTERVAL_S = 1.0

# Words that make a phrase a task for the model rather than an instant command.
_TASKY = re.compile(
    r"\b(and|then|in|into|on|onto|to|with|for|from|at|about|after|before|until|so|that|which|if)\b|[,;:!?]", re.I
)
_ARTICLE = re.compile(r"^(a|an|the|my|some|this|that|new)\b", re.I)
# Words that name something on screen, not an app: "open the first Gmail
# message" or "open the result" is a task for the planner (public #1944).
_UI_TARGET = re.compile(
    r"\b(first|second|third|fourth|fifth|last|latest|newest|oldest|top|bottom|unread|"
    r"message|messages|email|emails|thread|threads|inbox|post|link|result|item|row|card|"
    r"menu|sidebar|dialog|modal|dropdown|button|video|report)\b",
    re.I,
)
# App names that are also such words: "open Messages" stays an app launch.
_UI_TARGET_APPS = {"messages"}
_OPEN_NAME = re.compile(r"^[\w .'&+~/-]+$")
_POLITE = re.compile(r"^(?:please\s+|hey\s+freefall[,\s]+|freefall[,\s]+|can you\s+|could you\s+)+", re.I)
# For trailing words (also app, folder and key below), match only the last
# separator and strip the rest. On a miss, \s+ retries at every space in a run.
_PLEASE_SUFFIX = re.compile(r"\splease[.!]*$", re.I)
# The command patterns below match the lowercased request and are compiled
# without re.I on purpose: Unicode case folding lets a dotless "ı" or long "ſ"
# match i and s, so "rıght click" left-clicked and "zoom ın" zoomed out.
_SCROLL = re.compile(
    r"^scroll\s+(up|down)(?:\s+(?:by\s+)?(\d{1,3})(?:\s+(?:times|notches|steps|(lines?)))?|\s+(a\s+(?:little\s+)?bit|a\s+little|a\s+lot|more))?$",
)
_NUM = {"a": 1, "one": 1, "1": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_PAGE_SCROLL = re.compile(
    r"^(?:scroll|go|move)\s+(up|down)\s+(?:by\s+)?"
    r"(?:(half)\s+(?:a\s+|of\s+a\s+)?|(a|one|two|three|four|five|\d{1,2})\s+(?:full\s+|whole\s+|entire\s+)?)"
    r"(?:page|screen)s?$",
)
_PAGE_KEY = re.compile(r"^page\s+(up|down)$")
_ANOTHER_PAGE = re.compile(r"^(?:another|one\s+more|next)\s+(?:full\s+)?(?:page|screen)$|^another(?:\s+one)?$")
_TAB = re.compile(r"^(?:(?:go|switch)\s+to\s+)?(?:the\s+)?(next|previous|prev)\s+tab$")
_ZOOM = re.compile(r"^zoom\s+(in|out)$")
_CLICK = re.compile(r"^(?:(double|right)[\s-]+)?click(?:\s+(?:here|there|it|that))?$")
# Common app shortcuts, English and Spanish, by exact phrasing only: anything
# longer ("find Jev on this page", "go back to the inbox") goes to the model.
# Each is one key chord, so nothing is typed and no text field is involved.
_SHORTCUT_PHRASES = {
    "find": (
        r"find|find\s+(?:on|in)\s+(?:this\s+|the\s+)?page|(?:open|show)\s+(?:the\s+)?find(?:\s+bar)?"
        r"|search\s+(?:on\s+)?(?:this|the)\s+page"
        r"|abr[ea]\s+(?:la\s+)?barra\s+de\s+b[uú]squeda|buscar\s+en\s+(?:la|esta)\s+p[aá]gina"
    ),
    "back": r"(?:go\s+)?back|go\s+back\s+a\s+page|(?:ir\s+)?atr[aá]s|vuelve\s+atr[aá]s|volver(?:\s+atr[aá]s)?|regresar",
    "forward": r"go\s+forward|(?:ir\s+)?adelante|avanzar",  # a bare "forward" could mean an email
    "reload": (
        r"(?:reload|refresh)(?:\s+(?:the|this)\s+page)?"
        r"|(?:recarga|recargar|actualiza|actualizar)(?:\s+(?:la|esta)\s+p[aá]gina)?"
    ),
    "new_tab": r"(?:open\s+)?(?:a\s+)?new\s+tab|(?:abr[ea]\s+)?(?:una\s+)?nueva\s+pesta[nñ]a",
    "undo": r"undo(?:\s+(?:that|it|this))?|deshac(?:er|e)(?:\s+eso)?",
}
_SHORTCUT = re.compile("^(?:" + "|".join(f"(?P<{name}>{rx})" for name, rx in _SHORTCUT_PHRASES.items()) + ")$")
# These keys mean something else outside a browser: cmd+r is Run in Xcode and
# Reply in Mail, cmd+[ outdents in code editors, cmd+t opens the Fonts panel
# in Mail, cmd+f finds in the source, not on a page. They run locally only
# when the app input goes to is a known browser; anywhere else (or when the
# brain does not know the app) the phrase goes to the model. Undo is global.
BROWSER_ONLY = frozenset({"find", "back", "forward", "reload", "new_tab"})
# Browser app names as the clients report them (macOS localizedName, the
# Windows and Linux target's name), lowercased, without ".exe".
_BROWSER_NAMES = frozenset(
    {
        "chrome",
        "msedge",
        "edge",
        "arc",
        "orion",
        "zen",
        "zen browser",
        "duckduckgo",
        "librewolf",
        "tor browser",
        "mullvad browser",
        "waterfox",
        "floorp",
        "vivaldi",
        "sigmaos",
        "dia",
        "comet",
        "thorium",
        "yandex",
        "whale",
        "naver whale",
        "epiphany",
        "gnome web",
        "konqueror",
    }
)
# The Linux client sends the matched --private name, which can be an
# executable name or WM_CLASS (upstream #2465). Matched whole, Linux only.
_LINUX_BROWSER_NAMES = frozenset(
    {"google-chrome", "google-chrome-stable", "chromium-browser", "firefox-esr", "brave-browser", "microsoft-edge"}
)
# Families with channels and editions: "Google Chrome Canary", "Firefox
# Developer Edition", "Safari Technology Preview", "Microsoft Edge Beta".
_BROWSER_FAMILY = (
    r"(?:google\s+chrome|chromium|microsoft\s+edge|mozilla\s+firefox|firefox|safari|brave(?:\s+browser)?|opera)"
)
_BROWSER_DISPLAY_NAME = re.compile(_BROWSER_FAMILY + r"(?:\s.*)?")


def is_browser(app: str | None, *, platform: str | None = None, private_target: bool = False) -> bool:
    """True when `app` (a reported or target app name) is a known web browser."""
    if not isinstance(app, str):
        return False
    windows = resolve_platform(platform) == "windows"
    name = app.lower() if windows and private_target else app.strip().lower()
    if "\\" in name or "/" in name:
        path = PureWindowsPath(name)
        if not windows or not path.is_absolute() or path.suffix != ".exe":
            return False
        name = path.name
    if windows and (private_target or name.endswith(".exe")):
        # Windows --private takes an executable name even when .exe is
        # omitted. "Firefox Installer" and "Firefox Installer.exe" bind
        # the same program. Only display names may include edition suffixes.
        stem = name.removesuffix(".exe")
        # The process resolver preserves spaces in the executable name.
        if " ".join(stem.split()) != stem:
            return False
        return stem in _BROWSER_NAMES or bool(re.fullmatch(_BROWSER_FAMILY, stem))
    if resolve_platform(platform) == "linux" and name in _LINUX_BROWSER_NAMES:
        return True
    name = name.removesuffix(".exe").strip()
    return name in _BROWSER_NAMES or bool(_BROWSER_DISPLAY_NAME.fullmatch(name))


def browser_voice_key(text: str, *, app: str | None, platform: str | None, mode: str) -> str | None:
    """One unambiguous spoken navigation command in a named browser."""
    if not is_browser(app):
        return None
    phrase = text.strip().casefold().rstrip(".!?").strip().removesuffix(" in the browser")
    if phrase in ("scroll down", "scroll up") and mode == "background" and resolve_platform(platform) == "macos":
        return "press pagedown" if phrase == "scroll down" else "press pageup"
    if phrase in (
        "go back",
        "go forward",
        "open a new tab",
        "new tab",
        "next tab",
        "previous tab",
        "switch to the next tab",
        "switch to the previous tab",
    ):
        intent = match(phrase, app=app, platform=platform)
        if intent is not None and intent.kind == "press":
            return "press " + "+".join(intent.keys)
    return None


# How a page-key scroll is remembered in Session.last_scroll (a repeat of it
# is one more page), and the size of one arrow-key step in Chrome.
PAGE_DY = 600
ARROW_PX = 40
MAX_ARROW_STEPS = 15


def browser_page_keys(intent: Intent | None, *, app: str | None, platform: str | None, mode: str) -> list[str] | None:
    """Whole-page scrolls in a named browser in Background mode on macOS as
    page keys: "scroll down five pages" -> five `press pagedown` lines.

    Chrome ignores wheel events posted to its process while it is not
    frontmost: the client acknowledges the scroll and the page stays still
    (observed with "Google Chrome for Testing" in Private capture). Page keys
    move it, as they do for a bare "scroll down" (browser_voice_key). One
    line per page, so the session can pace them and a stop lands between
    pages. Half a page stays a wheel scroll: no key moves half a page
    (PageDown is a whole page, an arrow key one 40 px line). Notch scrolls,
    "again", Drive mode, Windows, Linux and other apps keep their wheel line.
    """
    if intent is None or intent.kind not in ("scroll", "repeat") or not is_browser(app):
        return None
    if mode != "background" or resolve_platform(platform) != "macos":
        return None
    pages = intent.pages
    if intent.kind == "scroll" and pages:
        if pages == int(pages) and 1 <= abs(pages) <= MAX_PAGES:
            return ["press pagedown" if pages > 0 else "press pageup"] * int(abs(pages))
        if abs(pages) >= 1:
            return None
        # Half a page: no key moves half a page, so arrow-key lines of about that length.
        steps = max(1, min(MAX_ARROW_STEPS, round(abs(pages) * PAGE_DY / ARROW_PX)))
        return ["press down" if pages > 0 else "press up"] * steps
    # Notch scrolls ("scroll down", "a little", "3 times") and repeats ("again",
    # "a bit more", "another page" after a scroll) would also be wheel lines,
    # which the background browser ignores just the same. A repeat of a page
    # (last_scroll records a page-key scroll as PAGE_DY) is one page key; any
    # other amount becomes arrow keys, one ~40 px line each (Chrome's step).
    dx, dy = intent.dx, intent.dy
    if intent.kind == "repeat":
        dy = int(math.copysign(max(40, round(abs(dy) * (intent.scale or 1.0))), dy)) if dy else 0
    if dx or not dy:
        return None  # sideways scrolls keep their wheel line
    if abs(dy) >= PAGE_DY:
        return ["press pagedown" if dy > 0 else "press pageup"]
    steps = max(1, min(MAX_ARROW_STEPS, round(abs(dy) / ARROW_PX)))
    return ["press down" if dy > 0 else "press up"] * steps


def _shortcut_keys(name: str, platform: str | None) -> tuple[str, ...]:
    mac = resolve_platform(platform) == "macos"
    if name == "back":
        return ("cmd", "[") if mac else ("alt", "left")
    if name == "forward":
        return ("cmd", "]") if mac else ("alt", "right")
    key = {"find": "f", "reload": "r", "new_tab": "t", "undo": "z"}[name]
    return ("cmd" if mac else "control", key)


_REPEAT = re.compile(
    r"^(?:(again|once\s+more|one\s+more\s+time|keep\s+going|keep\s+scrolling|scroll\s+more|more)"
    r"|((?:a\s+)?(?:little|tiny|bit|wee)(?:\s+bit)?\s+more))$",
)


class InstantError(ValueError):
    """A matched command that cannot run here; the message is for the user."""


@dataclass(frozen=True)
class Intent:
    kind: str  # open | scroll | press | click | type | repeat
    text: str = ""  # open: the name; type: the text
    keys: tuple[str, ...] = ()
    dx: int = 0
    dy: int = 0
    button: str = "left"
    count: int = 1
    scale: float = 1.0  # repeat: 1 = again, 0.5 = a little more
    pages: float = 0.0  # scroll: signed pages (down > 0); plan() turns it into pixels of the frame


def _quoted(s: str) -> str | None:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'“":
        return s[1:-1]
    if len(s) >= 2 and s[0] == "“" and s[-1] == "”":
        return s[1:-1]
    # Curly single quotes (public #1092). match() has already turned ’ into ',
    # so ‘hello’ arrives as ‘hello'.
    if len(s) >= 2 and s[0] == "‘" and s[-1] in "’'":
        return s[1:-1]
    return None


def _task_between_quotes(body: str, mark: str) -> bool:
    """`type "Ada" into "First Name"`: _quoted pairs the first and last mark,
    so the body holds two quoted values and the task words between them.

    Only the gap between the first and last inner mark can separate two
    values; checking every gap would split 'Say "yes" and "no"'. Escapes and
    word apostrophes ("Don't") are ignored for this check only.
    """
    body = re.sub(r"\\.", "", body)
    if mark == "‘":
        body, mark = body.replace("‘", "'").replace("’", "'"), "'"
    if mark == "“":
        body = body.replace("”", mark)
    elif mark == "'":
        body = re.sub(r"(?<=\w)'(?=\w)", "", body)
    _, _, tail = body.partition(mark)
    gap, _, _ = tail.rpartition(mark)
    separators = " ,;:!?"
    return bool(gap and gap[0] in separators and gap.endswith(" ") and _TASKY.match(gap.lstrip(separators)))


def messaging_app(text: str) -> str | None:
    """An explicit app launch before a messaging task. Leave ambiguous requests to the planner."""
    if not isinstance(text, str) or re.search(r"\b(if|unless|before|instead)\b", text, re.I):
        return None
    first = re.match(
        r"^(open\s+[^,;!?\n]+?)[,.]?\s+(?:and(?:\s+then)?|then)\s+"
        r"(?:send|write|compose|draft|message|text)\b", _POLITE.sub("", text.strip()), re.I,
    )
    if first is None:
        return None
    intent = match(first[1])
    if intent and intent.kind == "open" and re.fullmatch(r"[\w -]+(?:\.app)?", intent.text, re.I):
        return intent.text
    return None


def same_app(a: str, b: str) -> bool:
    """Two names for one app: case and a trailing .app do not count."""
    return a.strip().casefold().removesuffix(".app") == b.strip().casefold().removesuffix(".app")


def _repeat(last_scroll, now: float | None, app: str | None) -> tuple[int, int] | None:
    """(dx, dy) of the scroll "again" repeats, or None. A repeat is the same
    scroll in the same app: once another app has input, "again" goes to the
    planner, which looks at the screen. When either side names no app there
    is nothing to compare, and the 15 s window alone decides."""
    if last_scroll is None or now is None:
        return None
    t, dx, dy, *rest = last_scroll
    if not (0 <= now - t <= REPEAT_WINDOW_S and (dx or dy)):
        return None
    was = rest[0] if rest else None
    if isinstance(was, str) and isinstance(app, str) and not same_app(was, app):
        return None
    return dx, dy


def match(
    text: str,
    *,
    last_scroll: tuple[float, int, int] | tuple[float, int, int, str | None] | None = None,
    now: float | None = None,
    platform: str | None = None,
    app: str | None = None,
    private_target: bool = False,
) -> Intent | None:
    """The instant command `text` asks for, or None (send it to the model).

    `last_scroll` is (time, dx, dy[, app]) of the last scroll that ran in
    this session; "again" and "a little more" match only within 15 s of it,
    and only while the same app has input (`_repeat`).
    `platform` (session.create; None: the brain's own OS): zoom uses ctrl off macOS.
    `app` is the app input goes to (the target app, else the frontmost app
    the client reports; None: unknown). Find, back, forward, reload and new
    tab match only when it is a known browser (BROWSER_ONLY).
    `private_target` distinguishes a bound executable from a frontmost app label on Windows.
    """
    if not isinstance(text, str) or "\n" in text.strip() or len(text) > MAX_TYPE_CHARS + 16:
        return None
    # Do this before stripping sentence punctuation: a final dot or ! may
    # belong to the address. Keep multi-part requests on the planner path.
    request = _POLITE.sub("", text.strip())
    if please := _PLEASE_SUFFIX.search(request):
        request = request[: please.start()].rstrip().removesuffix(",")
    if match_open := re.fullmatch(r"open\s+(.+)", request, re.I):
        rest = match_open[1]
        quoted = _quoted(rest)
        if quoted is not None or not any(c.isspace() for c in rest):
            link = instant_link(quoted or rest)
            # A dictated sentence ends in a full stop: "Open Amazon.com."
            # Retry an unquoted bare name without one trailing period, and
            # keep the result only when it is an https link to a host with a
            # real TLD. Quoted addresses and anything with a path, query or
            # fragment keep the period, which may belong to the address.
            # App names win: "Notes." and "Safari.app." are no host, so they
            # stay app names below. The retry runs before accepting a
            # scheme-like reading ("example.org:8443." reads as a scheme).
            if (
                quoted is None
                and rest.endswith(".")
                and not any(c in rest for c in "/#?")
                and (link is None or not link.startswith("https://"))
            ):
                retry = instant_link(rest[:-1])
                if retry is not None and retry.startswith("https://"):
                    link = retry
            if link:
                return Intent("open", text=link)
    sentence = request.replace("’", "'").strip()
    s = sentence.rstrip(" .!").strip()
    if not s:
        return None
    low = s.lower()
    # Split the verb on any whitespace run, not just a literal space: pasted
    # or dictated text may carry a tab or nonbreaking space after the verb
    # ("press\tcmd+t"), which must not send the command to the model (#422).
    verb_match = re.match(r"^(\S+)(?:\s+(.*))?$", s, re.S)
    if verb_match is None:
        return None
    verb = verb_match.group(1).lower()
    rest = (verb_match.group(2) or "").strip()

    # Quoted words are text to act on, never a shortcut ("search 'undo'").
    if not any(q in s for q in "\"'“”‘«»"):
        # Dictation and some keyboards send decomposed accents ("atra" plus a
        # combining acute), which the phrases below never match. Normalise
        # only this copy: the text that gets typed must stay as it was sent.
        m = _SHORTCUT.match(unicodedata.normalize("NFC", low).lstrip("¡¿").strip())
        if m and m.lastgroup:
            if m.lastgroup in BROWSER_ONLY and not is_browser(app, platform=platform, private_target=private_target):
                # Not here, and not as anything else either: "open the find
                # bar" must not become `open "find bar"`.
                return None
            return Intent("press", keys=_shortcut_keys(m.lastgroup, platform))

    if verb == "type" and rest:
        q = _quoted(rest)
        if q is not None:
            if _task_between_quotes(q, rest[0]):
                return None
            body = q
        else:
            # Unquoted: literal text only when it does not read like a task
            # ("type a reply to Anna" goes to the model; quote it to type it).
            body = rest
            if _ARTICLE.match(body) or _TASKY.search(body):
                return None
        if not body or len(body) > MAX_TYPE_CHARS or "\n" in body or not body.isprintable():
            return None
        return Intent("type", text=body)

    if verb == "open" and rest:
        # A quoted name is still a name: open "Safari" opens Safari, as open
        # Safari does (the link branch above already took quoted links).
        unquoted = _quoted(rest)
        if unquoted is not None:
            if unquoted.endswith("."):
                return None  # the stop may belong to an address: open "example.com."
            rest = unquoted
        has_kind = bool(re.search(r"\s(app|application|folder)$", rest, flags=re.I))
        name = re.sub(r"^(the|my)\s+", "", rest, flags=re.I).strip()
        name = re.sub(r"\s(app|application)$", "", name, flags=re.I).strip()
        name = re.sub(r"\sfolder$", "", name, flags=re.I).strip()
        if (
            not name
            or len(name) > MAX_OPEN_CHARS
            or len(name.split()) > 4
            or not _OPEN_NAME.match(name)
            or _ARTICLE.match(name)
            or _TASKY.search(name)
            or (not has_kind and name.lower() not in _UI_TARGET_APPS and _UI_TARGET.search(name))
            or name.lower() in {"tab", "window", "it", "this", "that", "up", "a new tab", "new tab"}
        ):
            return None
        return Intent("open", text=name)

    m = _SCROLL.match(low)
    if m:
        sign = 1 if m.group(1) == "down" else -1
        notches = DEFAULT_NOTCHES
        if m.group(2):
            notches = int(m.group(2))
            if m.group(3):  # "scroll down 2 lines": lines, not notches
                if not 1 <= notches <= MAX_NOTCHES * 3:
                    return None
                return Intent("scroll", dy=sign * notches * LINE_PX)
            if not 1 <= notches <= MAX_NOTCHES:
                return None
        elif m.group(4):
            word = m.group(4)
            notches = 8 if "lot" in word else DEFAULT_NOTCHES if word == "more" else 1
        return Intent("scroll", dy=sign * notches * NOTCH_PX)

    m = _PAGE_SCROLL.match(low)
    if m:
        sign = 1 if m.group(1) == "down" else -1
        if m.group(2):
            return Intent("scroll", pages=sign * 0.5)
        n = _NUM.get(m.group(3)) or int(m.group(3))
        if not 1 <= n <= MAX_PAGES:
            return None
        return Intent("scroll", pages=float(sign * n))

    m = _PAGE_KEY.match(low)
    if m:
        return Intent("scroll", pages=1.0 if m.group(1) == "down" else -1.0)

    if _ANOTHER_PAGE.match(low):
        if (repeat := _repeat(last_scroll, now, app)) is not None:
            return Intent("repeat", dx=repeat[0], dy=repeat[1])
        if low.startswith("another") and "page" not in low and "screen" not in low:
            return None  # a bare "another" means nothing without a scroll just before
        return Intent("scroll", pages=1.0)

    m = _TAB.match(low)
    if m:
        keys = ("control", "tab") if m.group(1) == "next" else ("control", "shift", "tab")
        return Intent("press", keys=keys)

    m = _ZOOM.match(low)
    if m:
        shortcut = "cmd" if resolve_platform(platform) == "macos" else "control"  # ctrl on Windows and Linux
        return Intent("press", keys=(shortcut, "=") if m.group(1) == "in" else (shortcut, "-"))

    if verb == "press" and rest:
        # After a single "+", a "." is the key ("cmd+."), not the end of the sentence.
        if s.endswith("+") and not s.endswith("++"):
            rest += sentence[len(s) :].lstrip()[:1]
        chord = re.sub(r"^(the\s+)", "", rest, flags=re.I)
        chord = re.sub(r"\s(key|keys)$", "", chord, flags=re.I).strip()
        # Spoken spaces separate keys too, but a written "+" stays, so
        # parse_combo tells "ctrl++" (Ctrl and +) from an incomplete "ctrl+".
        keys = parse_combo("+".join("+".join(part.split()) for part in chord.split("+")))
        if keys is None or len(keys) > 5:
            return None
        return Intent("press", keys=tuple(keys))

    m = _CLICK.match(low)
    if m:
        modifier = m.group(1)
        if modifier == "double":
            return Intent("click", count=2)
        if modifier == "right":
            return Intent("click", button="right")
        return Intent("click")

    m = _REPEAT.match(low)
    if m and (repeat := _repeat(last_scroll, now, app)) is not None:
        return Intent("repeat", dx=repeat[0], dy=repeat[1], scale=0.5 if m.group(2) else 1.0)
    return None


def _scaled(v: int, k: float) -> int:
    """`v` times `k`, at least one 40 px line, same direction."""
    if not v:
        return 0
    return int(math.copysign(max(40, round(abs(v) * k)), v))


def plan(intent: Intent, width: int, height: int, pointer: tuple[int, int] | None = None) -> list[str]:
    """Command lines for `intent` on a frame of `width` x `height` pixels.

    `pointer` is the user's pointer in that frame's pixels, or None when it
    is unknown or outside the frame. Scrolls land at the pointer when known
    (the pointer then does not jump), else at the frame centre. A click
    needs the pointer.
    """
    if width <= 0 or height <= 0:
        raise InstantError("no screen frame yet")
    if pointer is not None and not (0 <= pointer[0] < width and 0 <= pointer[1] < height):
        pointer = None
    x, y = pointer if pointer is not None else (width // 2, height // 2)
    k = intent.kind
    if k == "scroll":
        dy = intent.dy
        if intent.pages:
            dy = int(math.copysign(max(NOTCH_PX, round(abs(intent.pages) * height * PAGE_FRACTION)), intent.pages))
        return [f"scroll {x} {y} {intent.dx} {dy}"]
    if k == "repeat":
        return [f"scroll {x} {y} {_scaled(intent.dx, intent.scale)} {_scaled(intent.dy, intent.scale)}"]
    if k == "press":
        # Joining ("cmd", "+") gives "cmd++"; a lone "+" needs its name.
        if intent.keys == ("+",):
            return ["press plus"]
        return ["press " + "+".join(command_key(key) for key in intent.keys)]
    if k == "type":
        return ["type " + quote(intent.text)]
    if k == "open":
        if error := link_error(intent.text):
            raise InstantError(error)
        if len(intent.text) > MAX_LINK_CHARS:
            raise InstantError(f"open address exceeds {MAX_LINK_CHARS} characters")
        return ["open " + quote(intent.text)]
    if k == "click":
        if pointer is None:
            raise InstantError(
                "Point at what to click, then hold the talk keys and say “click”: "
                "the pointer is not over the screen Freefall sees."
            )
        if intent.count == 2:
            return [f"double {x} {y}"]
        return [f"click {x} {y}" + (" right" if intent.button == "right" else "")]
    raise InstantError(f"unknown instant command {k!r}")


def pointer_in_frame(gx: float, gy: float, frame, displays: dict) -> tuple[int, int] | None:
    """Global Quartz point -> pixels of `frame`, or None when outside it.

    A cropped frame (target-app capture) carries `region` [x, y, w, h] in
    global points; a whole-display frame maps through its display's origin
    and size from `session.create`.
    """
    if not (isinstance(gx, (int, float)) and isinstance(gy, (int, float)) and math.isfinite(gx) and math.isfinite(gy)):
        return None
    region = frame.meta.get("region")
    if isinstance(region, list) and len(region) == 4 and all(isinstance(v, (int, float)) for v in region):
        ox, oy, w_pt, h_pt = region
    else:
        d = displays.get(frame.meta.get("display"))
        if not d:
            return None
        try:
            ox, oy = float(d["origin"][0]), float(d["origin"][1])
            w_pt, h_pt = float(d["width_pt"]), float(d["height_pt"])
        except (KeyError, IndexError, TypeError, ValueError):
            return None
    if not (w_pt > 0 and h_pt > 0):
        return None
    lx, ly = gx - ox, gy - oy
    if not (0 <= lx < w_pt and 0 <= ly < h_pt):
        return None
    return int(lx * frame.width / w_pt), int(ly * frame.height / h_pt)
