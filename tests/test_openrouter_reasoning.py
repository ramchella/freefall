"""OpenRouter models whose reasoning cannot be turned off.

gemini-3.5-flash-lite, gemini-3.8-flash and the Gemini 4 models answer HTTP 400
"Reasoning is mandatory for this endpoint and cannot be disabled" to the
default `reasoning: {enabled: false}`. The provider retries once at effort
"low" with the reasoning text excluded and room for it in max_tokens, and
keeps that for later turns. No real provider call: a MockTransport answers.
"""

from __future__ import annotations

import asyncio
import json
from unittest.mock import patch

import httpx
import pytest

from freefall.providers.base import Message, ProviderError
from freefall.providers import openrouter
from freefall.providers.openrouter import REASONING_HEADROOM, OpenRouterProvider

MANDATORY = {"error": {"message": "Reasoning is mandatory for this endpoint and cannot be disabled.", "code": 400}}


def sse(text: str) -> httpx.Response:
    events = [
        {"choices": [{"delta": {"content": text}}]},
        {"choices": [], "usage": {"prompt_tokens": 1100, "completion_tokens": 140}},
    ]
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
    return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})


def run(provider, replies, max_tokens=600):
    seen: list[dict] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return replies.pop(0)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))

    async def go():
        out = ""
        async for chunk in provider.stream([Message("user", "go")], max_tokens=max_tokens):
            out += chunk
        return out

    with patch("freefall.providers._http.client", return_value=client):
        return asyncio.run(go()), seen


@pytest.fixture(autouse=True)
def _forget_mandatory_models(monkeypatch):
    monkeypatch.setattr(openrouter, "_reasoning_mandatory_models", set())


def provider(model="google/gemini-3.8-flash"):
    return OpenRouterProvider(model, "sk-or-test", "https://openrouter.ai/api/v1")


def test_reasoning_off_by_default():
    text, (body,) = run(provider("google/gemini-3.1-flash-lite"), [sse("click 1 2")])
    assert text == "click 1 2"
    assert body["reasoning"] == {"enabled": False}
    assert body["max_tokens"] == 600


def test_mandatory_reasoning_retries_once_at_low_effort_with_headroom():
    p = provider()
    text, (first, second) = run(p, [httpx.Response(400, json=MANDATORY), sse("click 745 560")])
    assert text == "click 745 560"
    assert first["reasoning"] == {"enabled": False}
    assert second["reasoning"] == {"effort": "low", "exclude": True}
    assert second["max_tokens"] == 600 + REASONING_HEADROOM
    assert p.timing.output_tokens == 140
    # Later turns go straight to the working request.
    _, (third,) = run(p, [sse("done ok")])
    assert third["reasoning"] == {"effort": "low", "exclude": True}


def test_a_new_provider_for_the_next_task_skips_the_known_refusal():
    # Upstream #2532: every task builds a new provider (server/session.py), so
    # remembering it on the instance alone resent the screen once per task.
    run(provider(), [httpx.Response(400, json=MANDATORY), sse("click 1 2")])
    _, (body,) = run(provider(), [sse("done ok")])
    assert body["reasoning"] == {"effort": "low", "exclude": True}
    assert body["max_tokens"] == 600 + REASONING_HEADROOM
    # Only for that model and endpoint.
    _, (other,) = run(provider("google/gemini-3.1-flash-lite"), [sse("done ok")])
    assert other["reasoning"] == {"enabled": False}
    elsewhere = OpenRouterProvider("google/gemini-3.8-flash", "k", "https://proxy.invalid/v1")
    _, (body,) = run(elsewhere, [sse("done ok")])
    assert body["reasoning"] == {"enabled": False}


def test_other_400s_are_not_retried():
    other = {"error": {"message": "max_tokens is too large", "code": 400}}
    with pytest.raises(ProviderError):
        run(provider(), [httpx.Response(400, json=other)])


def test_a_second_refusal_is_raised_not_looped():
    p = provider()
    with pytest.raises(ProviderError):
        run(p, [httpx.Response(400, json=MANDATORY), httpx.Response(400, json=MANDATORY)])
    assert p.reasoning_required


def test_a_500_mentioning_reasoning_is_not_retried():
    with pytest.raises(ProviderError):
        run(provider(), [httpx.Response(500, json=MANDATORY)])
