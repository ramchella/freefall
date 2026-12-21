"""Resolve a spoken target ("the search field", "the second result") to a point.

Order, cheapest first:
1. the accessibility tree from the client (zero model cost, a few ms);
2. a grounding model on the newest frame (configurable: Gemini computer use,
   any vision model through a provider spec, or a local MLX/LM Studio server
   through `openai-compatible:` / `lmstudio:`).

The live model never sends raw coordinates it is unsure of: it names the
target and this module finds it.
"""

from __future__ import annotations

import asyncio
import re
import time
import unicodedata
from dataclasses import dataclass, replace
from typing import Any, Awaitable, Callable

from ..capture.ring import FrameRing
from ..commands import POINTER, Command, parse_line
from ..config import split_spec
from ..elements import ElementStore, ElementTable
from ..providers.base import Message, verify_visible
from ..types import Frame

TEXT_ROLES = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"}
BUTTON_ROLES = {
    "AXButton",
    "AXMenuButton",
    "AXPopUpButton",
    "AXLink",
    "AXCheckBox",
    "AXRadioButton",
    "AXTab",
    "AXMenuItem",
}
ROLE_WORDS: dict[str, set[str]] = {
    "field": TEXT_ROLES,
    "box": TEXT_ROLES,
    "input": TEXT_ROLES,
    "textbox": TEXT_ROLES,
    "searchbox": TEXT_ROLES,
    "bar": TEXT_ROLES,
    "button": BUTTON_ROLES,
    "link": {"AXLink"},
    "checkbox": {"AXCheckBox"},
    "tab": {"AXTab", "AXRadioButton"},
    "menu": {"AXMenuItem", "AXMenuButton", "AXPopUpButton", "AXMenuBarItem"},
}
ORDINALS = {
    "first": 1,
    "1st": 1,
    "second": 2,
    "2nd": 2,
    "third": 3,
    "3rd": 3,
    "fourth": 4,
    "4th": 4,
    "fifth": 5,
    "5th": 5,
    "sixth": 6,
    "6th": 6,
    "seventh": 7,
    "7th": 7,
    "eighth": 8,
    "8th": 8,
    "ninth": 9,
    "9th": 9,
    "tenth": 10,
    "10th": 10,
    "last": -1,
}
STOP = {
    "the",
    "a",
    "an",
    "on",
    "in",
    "of",
    "to",
    "at",
    "for",
    "please",
    "that",
    "this",
    "it",
    "one",
    "item",
    "element",
    "named",
    "called",
    "labeled",
    "with",
    "list",
    "page",
    "screen",
    "window",
    "click",
    "open",
    "press",
    "tap",
}
INTERACTIVE = (
    TEXT_ROLES | BUTTON_ROLES | {"AXCell", "AXRow", "AXMenuBarItem", "AXDisclosureTriangle", "AXImage", "AXStaticText"}
)


def words(text: str) -> list[str]:
    # NFC so a decomposed accent ("Cafe" + U+0301) is one letter, and a
    # combining mark (a Hindi vowel sign) continues a word instead of
    # splitting it: otherwise "दीन" and "दिन" both read as "द", "न".
    text = unicodedata.normalize("NFC", text.casefold())
    out = []
    start = 0
    for i, c in enumerate(text + " "):  # Flush the last word at the trailing space.
        # A mark can continue a word but cannot start one.
        if c.isalnum() or (not c.isascii() and i > start and unicodedata.category(c).startswith("M")):
            continue
        if i > start:
            w = text[start:i]
            # Keep stop words whole: "this" depluralised to "thi" would slip past
            # the STOP filter and prefix-match a control such as "Think".
            stem = w not in STOP and len(w) > 3 and w.endswith("s") and not w.endswith("ss")
            out.append(w[:-1] if stem else w)
        start = i + 1
    return out


@dataclass
class Found:
    x: int
    y: int
    label: str
    via: str  # "ax" | "grounder:<name>"
    ms: float
    score: float = 1.0
    role: str = ""
    query: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"x": self.x, "y": self.y, "label": self.label, "via": self.via, "ms": round(self.ms, 1)}


def candidate_text(c: dict) -> str:
    return " ".join(str(c.get(k) or "") for k in ("title", "label", "placeholder", "id", "value"))


def describe(c: dict) -> str:
    name = next((c[k] for k in ("title", "label", "placeholder", "id") if c.get(k)), "")
    return f"{c.get('role', '')} '{name}'".strip()


def placed(c: dict) -> bool:
    """Whether `Resolver._found` can turn this row into a point.

    `_found` reads `c["x"]`, `c["y"]`, `c["w"]` and `c["h"]` with no default
    and does arithmetic on all four, so every one has to be there and be a
    real number. A bool is an int in Python and is not a coordinate. A zero
    or negative size is a row that is not on screen.
    """
    for k in ("x", "y", "w", "h"):
        v = c.get(k)
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            return False
    return c["w"] > 0 and c["h"] > 0


def score_candidate(target_words: list[str], roles: set[str] | None, c: dict) -> float:
    cw = set(words(candidate_text(c)))
    if not target_words:
        s = 0.6 if roles else 0.0
    else:
        hit = 0
        for w in target_words:
            if w in cw:
                hit += 1
            elif w.isdecimal():
                # "Invoice 12" must not select "Invoice 123" or another invoice by name alone.
                return 0.0
            elif any(x.startswith(w) or w.startswith(x) for x in cw if len(x) > 2):
                hit += 1
        s = hit / len(target_words)
    role = c.get("role", "")
    if roles:
        s = s + 0.3 if role in roles else s * 0.5
    if role == "AXStaticText":
        s *= 0.8
    elif role not in INTERACTIVE:
        s *= 0.6
    # A row that cannot be placed is no use, however well its text matches.
    # Scoring one as though it had a positive size let a geometry-less
    # duplicate beat the laid-out copy.
    if not placed(c):
        s = 0.0
    return min(s, 1.0)


def _content(toks: list[str], keep: list[str] | None = None) -> list[str]:
    """The words that name a control, without filler, ordinals or role words."""
    return [t for t in toks if (keep and t in keep) or (t not in STOP and t not in ORDINALS and t not in ROLE_WORDS)]


def _named(c: dict, content: list[str]) -> bool:
    """Whether a visible name (not an identifier or value) is exactly `content`."""
    return any(
        _content(words(name), content) == content
        for name in (c.get(k) for k in ("title", "label", "placeholder"))
        if isinstance(name, str)
    )

SCROLLERS = {"AXGroup", "AXScrollArea", "AXList", "AXOutline", "AXTable"}


def match_scroller(target: str, candidates: list[dict]) -> tuple[dict, float] | None:
    """The named container to scroll for a description: the best-matching
    pane, region or list, and of equal matches the innermost (smallest), which
    is the one that scrolls ("Changelog pane" inside the "Changelog" section).
    A heading of the same name is no scroll target: the wheel there moves the
    page. None when no named container matches."""
    toks = [t for t in words(target) if t not in STOP and t not in ORDINALS and t not in ROLE_WORDS]
    if not toks:
        return None
    boxes = [c for c in candidates if c.get("role") in SCROLLERS and (c.get("label") or c.get("title"))]
    scored = [(score_candidate(toks, None, c), c) for c in boxes]
    scored = [(s, c) for s, c in scored if s >= 0.5]
    if not scored:
        return None
    best = max(s for s, _ in scored)
    winners = [c for s, c in scored if s == best]
    return min(winners, key=lambda c: c.get("w", 0) * c.get("h", 0)), best


def match_ax(
    target: str, candidates: list[dict], threshold: float = 0.5, *, require_unique: bool = False
) -> tuple[dict, float] | None:
    """Best AX candidate for a description, with ordinals ("second result")."""
    # "Text box" describes the role; it need not contain the word
    # "text" in its accessible name (for example, a field named "Message").
    target = re.sub(r"\btext[ -]+(?:box|field|area|input)\b", "field", target, flags=re.I)
    toks = words(target)
    ordinal = next((ORDINALS[t] for t in toks if t in ORDINALS), None)
    roles: set[str] | None = None
    for t in toks:
        if t in ROLE_WORDS:
            roles = (roles or set()) | ROLE_WORDS[t]
    content = _content(toks)
    if roles == TEXT_ROLES:
        candidates = [c for c in candidates if c.get("role") in TEXT_ROLES]
        if not content and "to" in toks:
            content = ["to"]  # the conventional recipient field label
    scored = [(score_candidate(content, roles, c), c) for c in candidates]
    scored = [(s, c) for s, c in scored if s > 0]
    if not scored:
        return None
    best = max(s for s, _ in scored)
    if best < threshold:
        return None
    if ordinal is None:
        # Prefer the control in the active sheet or menu. Equally good
        # controls at different locations need the chooser or a screenshot.
        rank = max((s, bool(c.get("layer"))) for s, c in scored)
        winners = [c for s, c in scored if (s, bool(c.get("layer"))) == rank]
        if content and len(winners) > 1:
            # "Save As" scores as high as "Save" for "Save button": prefer the
            # control whose visible name is exactly what was said.
            winners = [c for c in winners if _named(c, content)] or winners
        if require_unique and len({(c.get("x"), c.get("y"), c.get("w"), c.get("h")) for c in winners}) != 1:
            return None
        if roles == TEXT_ROLES and len(winners) > 1:
            return None
        return min(winners, key=lambda c: c.get("y", 0)), rank[0]
    # Ordinals: among good matches, keep the most common role (rows of
    # results rather than the heading that also says "results"), then count
    # in reading order.
    group = [(s, c) for s, c in scored if s >= best - 0.15]
    counts: dict[str, int] = {}
    for _, c in group:
        counts[c.get("role", "")] = counts.get(c.get("role", ""), 0) + 1
    role = max(counts, key=lambda r: (counts[r], r in INTERACTIVE and r != "AXStaticText"))
    group = sorted(
        (c for _, c in group if c.get("role", "") == role), key=lambda c: (round(c.get("y", 0) / 8), c.get("x", 0))
    )
    if not group:
        return None
    i = len(group) - 1 if ordinal == -1 else ordinal - 1
    if i >= len(group):
        return None
    return group[i], best


class ProviderGrounder:
    """Ask a vision model for one `click X Y` line on the newest frame.

    Works with `gemini-computer-use:<model>` (native computer-use actions on
    a 0-999 grid, mapped back to frame pixels by the adapter), any provider
    that takes images, and local servers (MLX via `mlx_vlm.server` or LM
    Studio) through `openai-compatible:` / `lmstudio:` specs.
    """

    def __init__(self, spec: str, config):
        from ..providers import get_provider

        self.spec = spec
        if split_spec(spec)[0] in ("chatgpt", "codex") and config.grounder_codex_effort:
            config = replace(config, codex_effort=config.grounder_codex_effort)
        self.provider = get_provider(spec, config)
        self.name = spec
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0

    async def verify(self, question: str, frame: Frame) -> str | None:
        return await verify_visible(self.provider, question, frame)

    async def locate(self, target: str, frame: Frame) -> tuple[int, int] | None:
        from ..commands import GRID, NORM1000, coordinate_space, grid_to_frame

        grid = coordinate_space(self.provider) == NORM1000  # e.g. Gemini models point on a 0-1000 grid
        units = (
            f"on a 0-{GRID} grid (0 0 top-left, {GRID} {GRID} bottom-right)"
            if grid
            else f"in screenshot pixels (the screenshot is {frame.width}x{frame.height})"
        )
        prompt = (
            f"Click the center of: {target}.\n"
            f'Reply with exactly one line `click X Y` {units}, or `say "not found"` if it is not visible.'
        )
        msgs = [
            Message("system", "You are a GUI grounding model. Output one command line only."),
            Message("user", prompt),
        ]
        text = ""
        self.calls += 1
        async for chunk in self.provider.stream(msgs, images=[frame], max_tokens=200):
            text += chunk
        t = getattr(self.provider, "timing", None)
        self.input_tokens += getattr(t, "input_tokens", 0) or 0
        self.output_tokens += getattr(t, "output_tokens", 0) or 0
        for line in text.splitlines():
            if grid:
                p = parse_line(line, width=GRID + 1, height=GRID + 1)
                p = grid_to_frame(p, frame.width, frame.height) if isinstance(p, Command) else p
            else:
                p = parse_line(line, width=frame.width, height=frame.height)
            if isinstance(p, Command) and p.verb in POINTER and "x" in p.args:
                if p.verb == "scroll":
                    # A scroll anchor (Gemini's scroll_document uses the screen
                    # centre) is not the target, and any point after it refers
                    # to a screen we have not seen.
                    return None
                return int(p.args["x"]), int(p.args["y"])
        return None


AxQuery = Callable[[], Awaitable[list[dict] | None]]
AX_POLL_S = 0.25


class Resolver:
    """Tiers: AX fuzzy match (free, ms) -> a choice question over the numbered
    AX table (Decisions API, text only) -> pixel grounder on the frame."""

    def __init__(
        self,
        ax_query: AxQuery | None,
        grounder: ProviderGrounder | None,
        frame: Callable[[], Frame | None],
        chooser=None,
        max_choices: int = 40,
        *,
        elements: ElementStore | None = None,
        ring: FrameRing | None = None,
    ):
        self.ax_query = ax_query
        self.elements = elements
        self.ring = ring  # a changed frame wakes a pending AX retry
        self.grounder = grounder
        self.frame = frame
        self.chooser = chooser  # a Decider; None disables the choice tier
        self.max_choices = max_choices
        self.stats = {"ax": 0, "ax_choice": 0, "grounder": 0, "miss": 0}

    def _found(self, c: dict, via: str, t0: float, score: float) -> Found:
        return Found(
            int(c["x"] + c["w"] / 2),
            int(c["y"] + c["h"] / 2),
            describe(c),
            via,
            (time.perf_counter() - t0) * 1000,
            score,
            c.get("role", ""),
        )

    async def _choose(self, target: str, cands: list[dict]) -> dict | None:
        from ..decide.base import Question

        # The same rule as the scorer: this tier returns its answer through
        # `_found` too, and a row the question offers can be the one chosen.
        # Checking the size alone let a row with a width and a height but no
        # x or y be offered, picked, and then raise KeyError out of `find`.
        usable = [c for c in cands if placed(c)][: self.max_choices]
        if not usable:
            return None
        # Reading order, numbered, so "second" and "below X" are answerable.
        usable.sort(key=lambda c: (round(c.get("y", 0) / 8), c.get("x", 0)))
        options = [
            f"{i + 1}. {describe(c)}" + (f" = {c['value'][:40]!r}" if c.get("value") else "")
            for i, c in enumerate(usable)
        ]
        options.append("none of these")
        q = Question(
            name="target",
            kind="choice",
            instructions=f"Elements of the app on screen, in reading order (top to bottom). Which one does the user mean by: {target!r}?",
            options=options,
        )
        try:
            async with asyncio.timeout(6):
                answers = await self.chooser.decide([q])
        except Exception:
            return None
        a = answers[0] if answers else None
        if a is None or not a.choice or a.choice == "none of these":
            return None
        p = (a.probabilities or {}).get(a.choice, a.confidence if a.confidence is not None else 1.0)
        if p is not None and p < 0.4:
            return None
        return usable[options.index(a.choice)] if a.choice in options else None

    async def _matching_table(self, target: str, previous: ElementTable | None) -> None:
        while True:
            previous = await self.elements.next_table(previous)
            if match_ax(target, list(previous.elements.values()), require_unique=self.grounder is not None):
                return

    async def _wait_for_retry(self, target: str, previous: ElementTable | None, delay: float, seq: int) -> None:
        """Wait up to `delay` for a reason to query AX again: a pushed table
        that matches (never act on its coordinates) or a changed screen frame
        after `seq` (public #71: the control usually appears with the frame,
        so the retry runs then instead of at the end of a fixed delay)."""
        waits = []
        if self.elements is not None:
            waits.append(self._matching_table(target, previous))
        if self.ring is not None:
            waits.append(self.ring.wait_for(lambda f: f.seq > seq and f.changed, timeout=delay))
        if not waits:
            await asyncio.sleep(delay)
            return
        tasks = [asyncio.ensure_future(w) for w in waits]
        try:
            # The table can be truncated or the client may not push one: the delay still bounds the wait.
            await asyncio.wait(tasks, timeout=delay, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def find(self, target: str, *, wait_s: float = 1.5, scroll: bool = False) -> Found | None:
        """AX first (retrying briefly: the element may be about to appear),
        then the grounder. `scroll`: a named pane or list is preferred, the
        innermost one, over a heading or label that shares its name."""
        t0 = time.perf_counter()
        deadline = t0 + wait_s
        cands: list[dict] | None = None
        while self.ax_query is not None:
            # A table can arrive while the client is answering ax.query.
            previous = self.elements.latest if self.elements is not None else None
            seq = self.ring.seq if self.ring is not None else 0  # a frame during the query wakes the retry
            cands = await self.ax_query()
            if cands is None:  # client cannot answer AX queries
                break
            m = match_scroller(target, cands) if scroll else None
            m = m or match_ax(target, cands, require_unique=self.grounder is not None)
            if m:
                c, s = m
                self.stats["ax"] += 1
                return self._found(c, "ax", t0, s)
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                break
            await self._wait_for_retry(target, previous, min(AX_POLL_S, remaining), seq)
        if cands and self.chooser is not None and self.chooser.name != "local":
            c = await self._choose(target, cands)
            if c is not None:
                self.stats["ax_choice"] += 1
                return self._found(c, "ax+choice", t0, 0.8)
        return await self.find_visually(target, started=t0)

    async def find_visually(self, target: str, *, started: float | None = None) -> Found | None:
        t0 = time.perf_counter() if started is None else started
        frame = self.frame()
        if self.grounder is not None and frame is not None:
            try:
                async with asyncio.timeout(15):
                    pt = await self.grounder.locate(target, frame)
            except Exception:
                pt = None
            if pt:
                self.stats["grounder"] += 1
                return Found(
                    pt[0], pt[1], target, f"grounder:{self.grounder.name}", (time.perf_counter() - t0) * 1000, 0.7
                )
        self.stats["miss"] += 1
        return None
