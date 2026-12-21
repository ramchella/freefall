"""Upstream #1272: doctor --ping had no overall deadline. httpx's read timeout
is per read, so a peer that keeps sending SSE heartbeats (or slow tokens) kept
`freefall doctor --ping` waiting forever."""

import asyncio
from types import SimpleNamespace

from freefall import cli, providers
from freefall.config import Config


def test_doctor_ping_gives_up_on_a_stream_that_never_ends(monkeypatch):
    closed = []

    async def stream(*args, **kwargs):
        try:
            while True:  # a reply that keeps trickling and never finishes
                await asyncio.sleep(0.005)
                yield ""
        finally:
            closed.append(True)

    monkeypatch.setattr(cli, "DOCTOR_PING_TIMEOUT_S", 0.05)
    monkeypatch.setattr(providers, "get_provider", lambda *_: SimpleNamespace(stream=stream))
    ok, message = asyncio.run(asyncio.wait_for(cli._doctor_ping("fake", Config()), 5))
    assert not ok and "ping timed out" in message
    assert closed  # the stream (and its HTTP response) is closed, not left open


def test_doctor_ping_keeps_ordinary_results(monkeypatch):
    async def stream(*args, **kwargs):
        yield "ok"

    monkeypatch.setattr(providers, "get_provider", lambda *_: SimpleNamespace(stream=stream))
    ok, message = asyncio.run(cli._doctor_ping("fake", Config()))
    assert ok and "reply 'ok'" in message


def test_benchmark_ping_is_not_limited_by_the_doctor_deadline(monkeypatch):
    async def stream(*args, **kwargs):
        await asyncio.sleep(0.02)
        yield "ok"

    monkeypatch.setattr(cli, "DOCTOR_PING_TIMEOUT_S", 0.001)
    monkeypatch.setattr(providers, "get_provider", lambda *_: SimpleNamespace(stream=stream))
    ok, message = asyncio.run(cli._ping("fake", Config()))
    assert ok and "reply 'ok'" in message
