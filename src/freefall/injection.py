"""Invisible carrier characters in text that reaches the planner prompt.

`scrub` removes characters that cannot be seen but can carry instructions or
data across a boundary: the Unicode tag block (U+E0000-E007F), variation
selectors (U+FE00-FE0F, U+E0100-E01EF), zero-width characters (U+200B-U+200F,
U+2060-U+2064, BOM U+FEFF) and the bidi controls (U+202A-U+202E,
U+2066-U+2069). OWASP LLM01 lists these as carriers to strip at ingest.

elements._clean_text already drops the format (Cf) characters, but variation
selectors are printable (Mn) and pass; it is mirrored by the Rust line parser
and a parity fixture, so the prompt path scrubs instead.
"""

from __future__ import annotations

__all__ = ["scrub", "is_invisible"]

# Kept explicit rather than "all of category Cf": soft hyphen and the like are
# handled by the printable filter where they are.
_INVISIBLE = (
    (0xE0000, 0xE007F),  # tag block
    (0xFE00, 0xFE0F),  # variation selectors 1-16
    (0xE0100, 0xE01EF),  # variation selectors supplement
    (0x200B, 0x200F),  # zero-width space/joiners, LRM/RLM
    (0x2060, 0x2064),  # word joiner, invisible operators
    (0x202A, 0x202E),  # bidi embeddings and overrides
    (0x2066, 0x2069),  # bidi isolates
    (0xFEFF, 0xFEFF),  # zero-width no-break space (BOM)
)


def is_invisible(ch: str) -> bool:
    """True for a character that cannot be seen but can carry data."""
    cp = ord(ch)
    return any(lo <= cp <= hi for lo, hi in _INVISIBLE)


def scrub(text: str) -> str:
    """Drop invisible carrier characters, map every other control character
    to a space, collapse whitespace."""
    if not isinstance(text, str):
        text = str(text)
    out = []
    for ch in text:
        if is_invisible(ch):
            continue
        out.append(ch if ch.isprintable() else " ")
    return " ".join("".join(out).split())
