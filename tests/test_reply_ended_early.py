"""A planner reply that ends before it is finished never runs its unfinished
last line (upstream #2655, #1970). The stream can just stop (a dropped
connection, a proxy that hangs up) with no stop reason and no `[DONE]`, or the
model can stop for a reason other than finishing (a content filter, Gemini
SAFETY, an Anthropic refusal). `click 640 300` cut to `click 640 3` is a valid
command the model never meant. The finished lines before the cut still run,
and a reply that did finish runs its unterminated last line as before."""

import asyncio
import json

import httpx
import pytest

from freefall.providers import get_provider
from test_brain import _clicks, _live
import test_providers
from test_providers import cfg_with

mock = test_providers.mock  # the fixture that answers HTTP requests in memory

CUT = "click 100 200\nclick 640 3"


def body(events, done=False):
    text = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + ("data: [DONE]\n\n" if done else "")
    return httpx.Response(200, content=text.encode(), headers={"content-type": "text/event-stream"})


def chat(reason=None, *, done=False, text=CUT):
    events = [{"choices": [{"delta": {"content": text}}]}]
    if reason is not None:
        events.append({"choices": [{"delta": {}, "finish_reason": reason}]})
    return body(events, done)


def gemini(reason=None, *, text=CUT):
    events = [{"candidates": [{"content": {"parts": [{"text": text}]}}]}]
    if reason is not None:
        events.append({"candidates": [{"content": {"parts": []}, "finishReason": reason}]})
    return body(events)


def anthropic(reason, *, text=CUT):
    return body(
        [
            {"type": "message_start", "message": {"usage": {"input_tokens": 3}}},
            {"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}},
            {"type": "message_delta", "delta": {"stop_reason": reason}, "usage": {"output_tokens": 9}},
            {"type": "message_stop"},
        ]
    )


VENDORS = {
    "openrouter": ("openrouter:some/model", {"OPENROUTER_API_KEY": "k"}),
    "vercel": ("vercel:some/model", {"AI_GATEWAY_API_KEY": "k"}),
    "gemini": ("gemini:gemini-3.1-flash-lite", {"GEMINI_API_KEY": "g"}),
    "anthropic": ("anthropic:claude-haiku-5-5", {"ANTHROPIC_API_KEY": "k"}),
}


def _run(monkeypatch, mock, vendor, first):
    spec, env = VENDORS[vendor]
    finish = {
        "openrouter": lambda: chat("stop", done=True, text='done "ok"'),
        "vercel": lambda: chat("stop", done=True, text='done "ok"'),
        "gemini": lambda: gemini("STOP", text='done "ok"'),
        "anthropic": lambda: anthropic("end_turn", text='done "ok"'),
    }[vendor]
    replies = iter([first, finish()])
    seen = mock(lambda r: next(replies))
    brain, _, backend, _ = _live("unused", max_turns=2)
    brain.provider = get_provider(spec, cfg_with(monkeypatch, **env))
    logged = []
    log = brain._log
    brain._log = lambda kind, **kw: (logged.append((kind, kw)), log(kind, **kw))
    asyncio.run(brain.run("click the button"))
    return backend, logged, seen


@pytest.mark.parametrize(
    "vendor, first",
    [
        # The connection closed with no stop reason and no [DONE].
        ("openrouter", chat()),
        ("vercel", chat()),
        ("gemini", gemini()),
        # Placeholders that are not a stop reason.
        ("openrouter", chat("")),
        ("openrouter", chat(False)),
        ("gemini", gemini("")),
        # The model stopped for a reason other than finishing.
        ("openrouter", chat("content_filter", done=True)),
        ("openrouter", chat("insufficient_system_resource", done=True)),
        ("vercel", chat("content_filter", done=True)),
        ("gemini", gemini("SAFETY")),
        ("gemini", gemini("RECITATION")),
        ("gemini", gemini("OTHER")),
        ("anthropic", anthropic("refusal")),
    ],
)
def test_the_last_line_of_a_reply_that_ended_early_does_not_run(monkeypatch, mock, vendor, first):
    backend, logged, seen = _run(monkeypatch, mock, vendor, first)
    assert _clicks(backend) == 1  # click 100 200 ran; the cut click 640 3 did not
    assert ("reply_ended_early", {"turn": 1, "raw": "click 640 3"}) in logged
    told = json.dumps(json.loads(seen[1].content))
    assert "ended before it was finished" in told and "click 640 3" in told


@pytest.mark.parametrize(
    "vendor, first",
    [
        ("openrouter", chat("stop", done=True)),
        ("openrouter", chat("stop")),  # a stop reason, no [DONE]
        ("openrouter", chat(None, done=True)),  # [DONE], no stop reason
        ("openrouter", chat("tool_calls", done=True)),
        ("vercel", chat("stop", done=True)),
        ("gemini", gemini("STOP")),
        ("anthropic", anthropic("end_turn")),
    ],
)
def test_a_reply_that_finished_runs_its_unterminated_last_line(monkeypatch, mock, vendor, first):
    backend, logged, _ = _run(monkeypatch, mock, vendor, first)
    assert _clicks(backend) == 2
    assert not any(kind in ("reply_ended_early", "reply_cut") for kind, _ in logged)


@pytest.mark.parametrize(
    "vendor, first",
    [
        ("openrouter", chat("length", done=True)),
        ("vercel", chat("length", done=True)),
        ("gemini", gemini("MAX_TOKENS")),
        ("anthropic", anthropic("max_tokens")),
    ],
)
def test_a_cut_at_the_token_limit_is_still_reported_as_one(monkeypatch, mock, vendor, first):
    backend, logged, _ = _run(monkeypatch, mock, vendor, first)
    assert _clicks(backend) == 1
    assert ("reply_cut", {"turn": 1, "raw": "click 640 3"}) in logged
    assert not any(kind == "reply_ended_early" for kind, _ in logged)
