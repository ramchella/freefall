"""Exercise doctor through real provider adapters without sending requests."""

import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest

from freefall import cli
from freefall.config import Config
from freefall.providers import gemini
from freefall.providers.base import ProviderError


@pytest.fixture
def doctor(monkeypatch, capsys):
    cfg = Config(provider="gemini:selected", decider="local", key_envs={"gemini": ["TEST_GEMINI_KEY"]})
    monkeypatch.setenv("TEST_GEMINI_KEY", "fixture")
    monkeypatch.setattr(cli, "_config_from_args", lambda args: cfg)
    monkeypatch.setattr(cli, "_perm_checks", lambda: [])
    monkeypatch.setattr(cli, "_local_servers", AsyncMock(return_value=[]))
    monkeypatch.setattr(cli, "_port_open", lambda *args: True)
    monkeypatch.setattr(cli, "app_selection", lambda: (None, None))
    for check in ("pointer_check", "voice_check", "chatgpt_plan_check"):
        monkeypatch.setattr(cli, check, lambda cfg: ("ok", None))

    from freefall.capture import displays

    monkeypatch.setattr(displays, "list_displays", lambda: [])
    monkeypatch.setattr(displays, "cursor_position", lambda: (0, 0))

    def run(*args, parts=None, provider="gemini:selected", fail=False):
        cfg.provider = provider
        calls = []

        async def stream(url, **kwargs):
            calls.append(url.split("/models/")[-1].split(":")[0])
            if fail:
                raise ProviderError("model unavailable")
            yield {"candidates": [{"content": {"parts": parts if parts is not None else [{"text": "ok"}]}}]}

        monkeypatch.setattr(gemini, "sse_json", stream)
        assert cli.main(["doctor", *args]) == 0
        return calls, capsys.readouterr().out

    return run


@pytest.mark.parametrize("provider", ["gemini:selected", "google:selected"])
def test_ping_uses_configured_model_even_with_alias(doctor, provider):
    calls, output = doctor("--ping", provider=provider)
    assert calls == ["selected"]
    assert "All good" in output


@pytest.mark.parametrize("parts", [[], [{"text": "  "}], [{"thought": True, "text": "internal"}]])
def test_empty_or_thought_only_reply_is_not_a_success(doctor, parts):
    _, output = doctor("--ping", parts=parts)
    # The adapter may raise its own empty-reply error instead (Gemini does when
    # nothing came back); either way the ping must fail and reach the summary.
    assert "  gemini:selected" in output and "FAIL" in output
    assert "To fix" in output and "All good" not in output


def test_explicit_pings_replace_defaults_and_failures_reach_summary(doctor):
    calls, output = doctor("--ping", "--ping-spec", "gemini:first", "--ping-spec", "google:second", fail=True)
    assert calls == ["first", "second"]
    assert "model unavailable" in output
    assert "To fix" in output and "All good" not in output


def test_plain_doctor_does_not_ping(doctor):
    assert doctor()[0] == []


@pytest.mark.parametrize(("status", "close_error"), [(200, False), (503, False), (503, True)])
def test_ping_closes_the_provider_client_on_its_own_loop(monkeypatch, status, close_error):
    """Upstream #2586: doctor and bench run each ping in a fresh asyncio.run();
    the pooled client is closed on that loop, and a close error keeps the result."""
    opened, closed = [], []

    def reply(request):
        opened.append(asyncio.get_running_loop())
        return httpx.Response(status, text='data: {"choices":[{"delta":{"content":"ok"}}]}\n\n')

    class Client(httpx.AsyncClient):
        def __init__(self, **kwargs):
            super().__init__(transport=httpx.MockTransport(reply), **kwargs)

        async def aclose(self):
            await super().aclose()
            closed.append(asyncio.get_running_loop())
            if close_error:
                raise httpx.CloseError("connection closed during cleanup")

    monkeypatch.setattr(httpx, "AsyncClient", Client)
    monkeypatch.delenv("FREEFALL_OPENAI_COMPATIBLE_BASE_URL", raising=False)
    cfg = Config(base_urls={"openai-compatible": "http://127.0.0.1:8080/v1"}, key_envs={})
    ok, message = asyncio.run(cli._ping("openai-compatible:fixture", cfg))
    assert ok == (status == 200)
    assert ("first token" if ok else "503") in message
    assert opened and closed == opened[:1]


def test_shared_key_does_not_turn_a_text_ping_into_a_live_session(monkeypatch):
    cfg = Config(provider="gemini-live:voice", key_envs={"gemini": ["TEST_GEMINI_KEY"]})
    monkeypatch.setenv("TEST_GEMINI_KEY", "fixture")
    assert cli._ping_specs(cfg) == [cli.DEFAULT_PING_MODELS["gemini"]]


def test_only_selected_adapter_replaces_its_default(monkeypatch):
    cfg = Config(provider="claude:chosen", key_envs={"anthropic": ["TEST_A"], "gemini": ["TEST_G"]})
    monkeypatch.setenv("TEST_A", "fixture")
    monkeypatch.setenv("TEST_G", "fixture")
    assert cli._ping_specs(cfg) == ["claude:chosen", cli.DEFAULT_PING_MODELS["gemini"]]
    monkeypatch.delenv("TEST_A")
    assert cli._ping_specs(cfg) == [cli.DEFAULT_PING_MODELS["gemini"]]


def test_ping_failure_hides_a_proxy_password(monkeypatch):
    # upstream #1340: a ping failure is scrubbed before doctor prints it.
    import asyncio

    class Boom:
        async def stream(self, *_args, **_kwargs):
            raise RuntimeError("via http://user:s3cret-pass@10.1.2.3:3128/v1")
            yield ""

    monkeypatch.setattr("freefall.providers.get_provider", lambda *_a, **_k: Boom())
    ok, line = asyncio.run(cli._ping("gemini:x", Config()))
    assert not ok and line.startswith("FAIL ") and "s3cret-pass" not in line


def test_ping_retries_with_larger_budget_for_reasoning_models(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    budgets: list[int] = []

    class FakeProvider:
        async def stream(self, messages, *, max_tokens: int = 0, **_kwargs):
            budgets.append(max_tokens)
            if max_tokens <= 20:
                yield ""
                return
            yield "ok"

    monkeypatch.setattr("freefall.providers.get_provider", lambda spec, cfg: FakeProvider())
    ok, msg = asyncio.run(cli._ping("openai-compatible:test", SimpleNamespace()))
    assert ok is True
    assert "reply 'ok'" in msg
    assert "retried 512-token budget" in msg
    assert budgets == [20, 512]


def test_ping_does_not_retry_when_20_token_ping_succeeds(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    budgets: list[int] = []

    class FakeProvider:
        async def stream(self, messages, *, max_tokens: int = 0, **_kwargs):
            budgets.append(max_tokens)
            yield "ok"

    monkeypatch.setattr("freefall.providers.get_provider", lambda spec, cfg: FakeProvider())
    ok, msg = asyncio.run(cli._ping("openai-compatible:test", SimpleNamespace()))
    assert ok is True
    assert budgets == [20]


def test_ping_fails_when_both_budgets_return_empty(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    budgets: list[int] = []

    class FakeProvider:
        async def stream(self, messages, *, max_tokens: int = 0, **_kwargs):
            budgets.append(max_tokens)
            if False:
                yield ""

    monkeypatch.setattr("freefall.providers.get_provider", lambda spec, cfg: FakeProvider())
    ok, msg = asyncio.run(cli._ping("openai-compatible:test", SimpleNamespace()))
    assert ok is False
    assert "512-token ping limit" in msg
    assert budgets == [20, 512]


def test_doctor_shows_the_display_argument_even_when_device_ids_are_reversed(doctor, monkeypatch):
    from freefall.capture import displays
    from freefall.types import DisplayGeometry

    monitors = [
        DisplayGeometry(2, 0, 0, 1920, 1080, 1, is_main=True),
        DisplayGeometry(1, -1280, 0, 1280, 720, 1, is_main=False),
    ]
    monkeypatch.setattr(displays, "list_displays", lambda: monitors)
    _, output = doctor()
    assert "--display 1 (id 2 main): origin (0,0)" in output
    assert "--display 2 (id 1): origin (-1280,0)" in output
    assert displays.pick_display(1) is monitors[0]
    assert displays.pick_display(2) is monitors[1]


def test_ping_failure_scrubs_proxy_password_before_shortening(monkeypatch):
    # upstream #293: a proxy URL's password must not reach doctor output, even
    # when the error is long enough that shortening would split the URL.
    import asyncio

    def fail(*args):
        raise RuntimeError("x" * 130 + " socks5://user:private/long-password@host:9")

    monkeypatch.setattr("freefall.providers.get_provider", fail)
    ok, message = asyncio.run(cli._ping("fake:demo", Config()))
    assert not ok
    # error_text scrubs, then cuts the URL to its scheme and host.
    assert "private" not in message and "long-password" not in message


def test_selected_vercel_model_is_pinged_with_other_keyed_defaults(monkeypatch):
    # Vercel has no default ping model: doctor checks the selected one (upstream #1113).
    cfg = Config(provider="vercel:google/chosen", key_envs={"vercel": ["TEST_V"], "gemini": ["TEST_G"]})
    monkeypatch.setenv("TEST_V", "fixture")
    monkeypatch.setenv("TEST_G", "fixture")
    assert cli._ping_specs(cfg) == [cli.DEFAULT_PING_MODELS["gemini"], "vercel:google/chosen"]
    monkeypatch.delenv("TEST_V")
    assert cli._ping_specs(cfg) == [cli.DEFAULT_PING_MODELS["gemini"]]


@pytest.mark.parametrize("provider", ["vercel:", "gemini:chosen"])
def test_vercel_key_alone_does_not_choose_a_gateway_model(monkeypatch, provider):
    cfg = Config(provider=provider, key_envs={"vercel": ["TEST_V"]})
    monkeypatch.setenv("TEST_V", "fixture")
    assert cli._ping_specs(cfg) == []


@pytest.fixture
def compatible_doctor(monkeypatch, capsys):
    from freefall.providers import openai_compatible

    cfg = Config(
        provider="openai-compatible:gateway-model",
        decider="local",
        key_envs={"openai-compatible": ["TEST_OC_KEY"]},
        base_urls={"openai-compatible": "https://gateway.example/v1"},
    )
    monkeypatch.delenv("FREEFALL_OPENAI_COMPATIBLE_BASE_URL", raising=False)
    monkeypatch.setattr(cli, "_config_from_args", lambda args: cfg)
    monkeypatch.setattr(cli, "_perm_checks", lambda: [])
    monkeypatch.setattr(cli, "_local_servers", AsyncMock(return_value=[]))
    monkeypatch.setattr(cli, "_port_open", lambda *args: True)
    monkeypatch.setattr(cli, "app_selection", lambda: (None, None))
    for check in ("pointer_check", "voice_check", "chatgpt_plan_check"):
        monkeypatch.setattr(cli, check, lambda cfg: ("ok", None))

    from freefall.capture import displays

    monkeypatch.setattr(displays, "list_displays", lambda: [])
    monkeypatch.setattr(displays, "cursor_position", lambda: (0, 0))

    async def stream(url, **kwargs):
        yield {"choices": [{"delta": {"content": "ok"}}]}

    monkeypatch.setattr(openai_compatible, "sse_json", stream)

    def run(*args):
        assert cli.main(["doctor", *args]) == 0
        return capsys.readouterr().out

    return run


def test_keyed_openai_compatible_planner_is_a_usable_model(compatible_doctor, monkeypatch):
    # upstream #864: the key was found but doctor said "needs no key" and "No model is reachable".
    monkeypatch.setenv("TEST_OC_KEY", "fixture")
    output = " ".join(compatible_doctor().split())  # the report wraps to the terminal
    assert "available here (from $TEST_OC_KEY)" in output and "needs no key" not in output
    assert "No model is reachable" not in output


def test_keyless_openai_compatible_planner_counts_after_a_good_ping(compatible_doctor, monkeypatch):
    monkeypatch.delenv("TEST_OC_KEY", raising=False)
    assert "No model is reachable" in compatible_doctor()
    output = compatible_doctor("--ping", "--ping-spec", "openai-compatible:gateway-model")
    assert "No model is reachable" not in output
