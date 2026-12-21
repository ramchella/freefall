import asyncio

import httpx
import pytest

from freefall.providers import _http
from freefall.providers.base import Message, ProviderError
from freefall.providers.openai_compatible import OpenAICompatibleProvider


def collect(monkeypatch, body: str) -> list[str]:
    async def stream():
        transport = httpx.MockTransport(lambda _: httpx.Response(200, text=body))
        async with httpx.AsyncClient(transport=transport) as client:
            monkeypatch.setattr(_http, "client", lambda base_url: client)
            provider = OpenAICompatibleProvider("test", None, "https://example.invalid")
            return [s async for s in provider.stream([Message("user", "hello")])]

    return asyncio.run(stream())


def test_comments_alone_are_not_stream_data(monkeypatch):
    with pytest.raises(ProviderError, match="sent no stream events"):
        collect(monkeypatch, ": keepalive\n\n")


def test_stream_can_finish_without_text(monkeypatch):
    assert collect(monkeypatch, "data: [DONE]\n\n") == []
    assert collect(monkeypatch, ': keepalive\n\ndata: {"usage": {"prompt_tokens": 7}}\n\n') == []


def test_multiline_event_keeps_nested_data_and_ignores_comments(monkeypatch):
    body = (
        "event: message\r\n"
        'data: {"choices": [\r\n'
        ": keepalive\r\n"
        'data: {"delta": {"content": "hello"}}\r\n'
        "data:]}\r\n\r\n"
        "data: [DONE]\r\n\r\n"
        'data: {"choices": [{"delta": {"content": "ignored"}}]}\r\n\r\n'
    )
    assert collect(monkeypatch, body) == ["hello"]


def test_blank_line_discards_incomplete_event_and_eof_keeps_last_event(monkeypatch):
    body = 'data: {"choices":\n\ndata: {"choices":\ndata: [{"delta": {"content": "last"}}]}'
    assert collect(monkeypatch, body) == ["last"]


def test_single_line_events_without_blank_separators(monkeypatch):
    body = (
        'data: {"choices": [{"delta": {"content": "one"}}]}\n'
        'data: {"choices": [{"delta": {"content": "two"}}]}\n'
        "data: [DONE]\n"
    )
    assert collect(monkeypatch, body) == ["one", "two"]


def test_bad_line_does_not_hide_next_complete_object(monkeypatch):
    body = 'data: not-json\ndata: {"choices": [{"delta": {"content": "ok"}}]}\n\n'
    assert collect(monkeypatch, body) == ["ok"]


LS, PS, NEL = "\u2028", "\u2029", "\u0085"


def test_raw_unicode_line_separators_inside_json_keep_the_event(monkeypatch):
    # Upstream #2167, #475: aiter_lines split at these, so the delta was dropped.
    body = (
        'data: {"choices": [{"delta": {"content": "a' + LS + "b" + PS + "c" + NEL + 'd"}}]}\n\n'
        'data: {"choices": [{"delta": {"content": "ok"}}]}\n\ndata: [DONE]\n\n'
    )
    assert collect(monkeypatch, body) == ["a" + LS + "b" + PS + "c" + NEL + "d", "ok"]


def test_sse_lines_split_only_at_cr_lf_and_crlf_even_across_chunks():
    class Chunked:
        def __init__(self, chunks):
            self.chunks = chunks

        async def aiter_text(self):
            for chunk in self.chunks:
                yield chunk

    async def lines(chunks):
        return [line async for line in _http.sse_lines(Chunked(chunks))]

    assert asyncio.run(lines(["data: a\r", "\ndata: b\r\rdata: c\n", "\n", "data: d" + LS + "e"])) == [
        "data: a",
        "data: b",
        "",
        "data: c",
        "",
        "data: d" + LS + "e",
    ]
    assert asyncio.run(lines(["x\r", "", "\ny\r\n\r\n"])) == ["x", "y", ""]
