"""Ollama's default context (4096 tokens on a stock install) is too small for a
planner turn: every request fails with HTTP 400 "the prompt is longer than the
context length". /v1/chat/completions takes no context size, so Freefall names
the fix (OLLAMA_CONTEXT_LENGTH) and `freefall doctor` warns ahead of time."""

import asyncio

import httpx
import pytest

from freefall.cli import ollama_context_check
from freefall.config import Config
from freefall.providers import _http
from freefall.providers.base import Message, ProviderError, blip_delay
from freefall.providers.openai_compatible import OLLAMA_CONTEXT_MIN, OpenAICompatibleProvider

# Ollama 0.40's reply, word for word, to a prompt over its context.
OLLAMA_400 = {
    "error": {
        "message": "the prompt is longer than the context length currently available to the model; "
        "shorten the prompt, adjust the context length in settings, or use a model with a longer "
        "context length",
        "type": "invalid_request_error",
        "param": None,
        "code": None,
    }
}


def failure(monkeypatch, base_url: str, vendor: str, status: int = 400, body=OLLAMA_400) -> ProviderError:
    async def stream():
        transport = httpx.MockTransport(lambda _: httpx.Response(status, json=body))
        async with httpx.AsyncClient(transport=transport) as client:
            monkeypatch.setattr(_http, "client", lambda base_url: client)
            provider = OpenAICompatibleProvider("qwen3-vl:4b-instruct", None, base_url, vendor=vendor)
            return [s async for s in provider.stream([Message("user", "hello")])]

    with pytest.raises(ProviderError) as info:
        asyncio.run(stream())
    return info.value


def test_ollama_context_400_names_the_fix_first(monkeypatch):
    exc = failure(monkeypatch, "http://localhost:11434/v1", "ollama")
    text = str(exc)
    assert text.startswith("Ollama's context is too small for Freefall: quit Ollama and start it with ")
    # The fix survives the 200-character cut the app shows (error_text limit).
    assert "OLLAMA_CONTEXT_LENGTH=32768" in text[:200]
    assert "the Ollama app's settings" in text[:200]
    # The server's own words stay, and the status still says "not a blip".
    assert "HTTP 400 from localhost" in text and "longer than the context length" in text
    assert exc.status == 400
    assert blip_delay(exc) is None


def test_compatible_spec_at_ollamas_port_gets_the_fix_too(monkeypatch):
    exc = failure(monkeypatch, "http://127.0.0.1:11434/v1", "openai-compatible")
    assert "OLLAMA_CONTEXT_LENGTH=" in str(exc)


def test_other_compatible_servers_keep_their_own_error(monkeypatch):
    # LM Studio / vLLM set their context their own way: no Ollama advice there.
    exc = failure(monkeypatch, "http://localhost:1234/v1", "lmstudio")
    assert "OLLAMA_CONTEXT_LENGTH" not in str(exc)
    assert str(exc).startswith("HTTP 400 from localhost")


def test_other_ollama_errors_are_unchanged(monkeypatch):
    exc = failure(monkeypatch, "http://localhost:11434/v1", "ollama", 404, {"error": {"message": "model not found"}})
    assert "OLLAMA_CONTEXT_LENGTH" not in str(exc)
    assert exc.status == 404


def ps_check(monkeypatch, handler, provider_url: str = "") -> str | None:
    monkeypatch.delenv("FREEFALL_OLLAMA_BASE_URL", raising=False)
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    if provider_url:
        monkeypatch.setenv("FREEFALL_OLLAMA_BASE_URL", provider_url)
    return asyncio.run(ollama_context_check(Config(), transport=httpx.MockTransport(handler)))


def test_doctor_warns_when_the_loaded_ollama_context_is_too_small(monkeypatch):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={"models": [{"name": "qwen3-vl:4b-instruct", "context_length": 4096}]})

    fix = ps_check(monkeypatch, handler)
    assert seen == ["http://localhost:11434/api/ps"]
    assert fix is not None
    assert "OLLAMA_CONTEXT_LENGTH=32768" in fix
    assert "qwen3-vl:4b-instruct (4096 tokens)" in fix


def test_doctor_is_quiet_when_the_context_is_big_enough_or_unknown(monkeypatch):
    big = {"models": [{"name": "qwen3-vl:4b-instruct", "context_length": 32768}]}
    assert ps_check(monkeypatch, lambda _: httpx.Response(200, json=big)) is None
    assert OLLAMA_CONTEXT_MIN <= 32768
    # Nothing loaded, an older Ollama without the field, or no answer at all.
    assert ps_check(monkeypatch, lambda _: httpx.Response(200, json={"models": []})) is None
    assert ps_check(monkeypatch, lambda _: httpx.Response(200, json={"models": [{"name": "m"}]})) is None
    assert ps_check(monkeypatch, lambda _: httpx.Response(404, text="404 page not found")) is None

    def down(_request):
        raise httpx.ConnectError("refused")

    assert ps_check(monkeypatch, down) is None


def test_doctor_never_asks_a_remote_ollama(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"asked {request.url}")

    assert ps_check(monkeypatch, handler, "https://ollama.example.com/v1") is None
