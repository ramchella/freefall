"""Typed text reaches the client whole: every `unicode` event fits its limit.

CGEventKeyboardSetUnicodeString takes at most 20 UTF-16 units (TYPE_CHUNK).
plan_events sliced the text every 20 code points, so 20 emoji became one
40-unit event that the Mac truncates or mistypes (upstream #219, #1543). It
could also end one event with a CR and start the next with its LF, which the
Windows backend types as two Returns for one line break (upstream #1659).
"""

from __future__ import annotations

from freefall.act.events import TYPE_CHUNK, HeldState, plan_events, type_chunks
from freefall.commands import Command


def typed(text: str) -> list[str]:
    evs = plan_events(Command("type", {"text": text}, raw=""), None, HeldState())
    return [e.text for e in evs if e.kind == "unicode"]


def units(chunk: str) -> int:
    return len(chunk.encode("utf-16-le")) // 2


def test_every_chunk_fits_the_clients_utf16_limit():
    text = "\U0001f600" * 20 + "é" * 21 + "x"
    chunks = typed(text)
    assert "".join(chunks) == text
    assert all(units(c) <= TYPE_CHUNK for c in chunks), [units(c) for c in chunks]


def test_ascii_text_is_chunked_as_before():
    assert [len(c) for c in typed("a" * 45)] == [TYPE_CHUNK, TYPE_CHUNK, 5]


def test_a_crlf_is_never_split_across_events():
    for pad in range(TYPE_CHUNK - 2, TYPE_CHUNK + 1):
        text = "x" * pad + "\r\nnext"
        chunks = type_chunks(text)
        assert "".join(chunks) == text
        assert all(units(c) <= TYPE_CHUNK for c in chunks)
        assert not any(c.endswith("\r") for c in chunks[:-1]), chunks
        assert not any(c.startswith("\n") for c in chunks[1:]), chunks
