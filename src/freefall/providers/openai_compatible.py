"""OpenAI-compatible Chat Completions streaming: Ollama, LM Studio, vLLM, any
server that speaks /v1/chat/completions. OpenRouter subclasses this."""

from __future__ import annotations

import re
from typing import AsyncIterator, Sequence
from urllib.parse import urlsplit

from ..commands import model_space
from ..config import _is_loopback
from ..redact import redact_provider_text
from ._http import sse_json
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec, stream_status

OLLAMA_PORT = 11434
# Thinking off on Ollama. /v1/chat/completions reads `reasoning_effort`
# ("none" turns thinking off; GPT-OSS maps it to "low"); the native /api/chat
# reads `think`. Ollama ignores fields it does not know, so both are sent and
# whichever this Ollama version reads takes effect.
OLLAMA_THINK_OFF = {"reasoning_effort": "none", "think": False}
# Stop reasons that end a reply before the model finished writing it. The
# token limit (`length`) is reported as truncated. DeepSeek ends an
# interrupted generation with insufficient_system_resource or aborted and
# still sends [DONE] (upstream #816).
CUT_REASONS = frozenset({"length", "content_filter", "insufficient_system_resource", "aborted"})


def finish_reason(choice: dict) -> str | None:
    """The choice's stop reason; None for none or a placeholder ("", false)."""
    reason = choice.get("finish_reason")
    return reason if isinstance(reason, str) and reason else None


def mark_finished(timing: StreamTiming, reasons: set[str]) -> None:
    """Whether the reply ended because the model finished: a normal stop
    reason, or [DONE] when the server sends no reason. A stream that just
    stops (no reason, no [DONE]) was cut off on the way."""
    timing.finished = not (reasons & CUT_REASONS) if reasons else timing.sse_done


def temperature_for(model: str) -> float | None:
    """The temperature to send, None to send none. Newer Claude models reject
    `temperature` with HTTP 400, also behind an OpenAI-compatible gateway
    (OpenRouter's anthropic/claude-*); Moonshot's Kimi models accept only 1."""
    leaf = model.rsplit("/", 1)[-1].lower()
    if leaf.startswith("claude"):
        return None
    if leaf.startswith("kimi-"):
        return 1
    return 0.2


# Ollama's context window. A stock install gives a model 4096 tokens on a Mac
# with less than 24 GiB of GPU memory (docs.ollama.com/context-length), and a
# planner turn (system prompt, element table, screenshot, history) is longer,
# so every request fails with HTTP 400 "the prompt is longer than the context
# length currently available to the model". /v1/chat/completions has no field
# for the context size (docs.ollama.com/api/openai-compatibility: "The OpenAI
# API does not have a way of setting the context size"; its request has no
# `options`, so `num_ctx` is dropped), so Freefall cannot ask for more per
# request: the user sets it on the server. OLLAMA_CONTEXT_RECOMMENDED is what
# the fix names; below OLLAMA_CONTEXT_MIN `freefall doctor` warns.
OLLAMA_CONTEXT_RECOMMENDED = 32768
OLLAMA_CONTEXT_MIN = 16384
OLLAMA_CONTEXT_FIX = (
    f"Ollama's context is too small for Freefall: quit Ollama and start it with "
    f"OLLAMA_CONTEXT_LENGTH={OLLAMA_CONTEXT_RECOMMENDED}, or set Context length to "
    f"{OLLAMA_CONTEXT_RECOMMENDED // 1024}k in the Ollama app's settings"
)
# Ollama's wording ("the prompt is longer than the context length currently
# available to the model"), and the "exceeds the context length" form some
# versions and llama.cpp servers use.
_CONTEXT_TOO_SMALL = re.compile(
    r"longer than the context length|exceeds? (the )?(available )?context (length|size)", re.I
)


def ollama_context_error(exc: ProviderError) -> ProviderError | None:
    """The actionable error for Ollama's "prompt is longer than the context
    length" reply, with the server's own words kept after the fix (the fix
    first: the app shows only the first few hundred characters). None for
    any other error. Status and Retry-After are kept for blip_delay."""
    text = str(exc)
    if not _CONTEXT_TOO_SMALL.search(text):
        return None
    return ProviderError(f"{OLLAMA_CONTEXT_FIX} ({text})", status=exc.status, retry_after=exc.retry_after)


def build_payload(model: str, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
    out: list[dict] = [{"role": m.role, "content": m.content} for m in messages]
    if images:
        if not out or out[-1]["role"] != "user":
            out.append({"role": "user", "content": ""})
        text = out[-1]["content"]
        parts: list[dict] = [{"type": "image_url", "image_url": {"url": f.data_url()}} for f in images]
        if text:
            parts.append({"type": "text", "text": text})
        out[-1]["content"] = parts
    payload = {
        "model": model,
        "messages": out,
        "stream": True,
        "max_tokens": max_tokens,
        "stream_options": {"include_usage": True},
    }
    temperature = temperature_for(model)
    if temperature is not None:
        payload["temperature"] = temperature
    return payload


class OpenAICompatibleProvider:
    supports_images = True
    supports_audio_in = False
    vendor = "openai-compatible"

    def __init__(
        self,
        model: str,
        api_key: str | None,
        base_url: str,
        vendor: str | None = None,
        think_off: bool = False,
        reasoning_effort: str = "",
    ):
        if vendor:
            self.vendor = vendor
        # Ollama thinking models spend seconds thinking before the first
        # command line; off unless config keeps it on (is_ollama, create).
        self.think_off = think_off
        # Config reasoning_effort, only from create() below: the OpenRouter,
        # DeepSeek and Vercel subclasses build their own and never send it.
        self.reasoning_effort = reasoning_effort.strip()
        self.model = model
        self.name = f"{self.vendor}:{model}"
        self._key = api_key
        self.base_url = base_url
        self.timing = StreamTiming()
        self.coordinate_space = model_space(model)

    def headers(self) -> dict[str, str]:
        h = {"content-type": "application/json"}
        if self._key:
            h["authorization"] = f"Bearer {self._key}"
        return h

    def payload(self, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
        p = build_payload(self.model, messages, images, max_tokens)
        if self.think_off:
            p.update(OLLAMA_THINK_OFF)
        elif self.reasoning_effort:
            p["reasoning_effort"] = self.reasoning_effort
        return p

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        if not self.base_url:
            raise ProviderError(f"no base URL for {self.vendor}")
        self.timing = StreamTiming()
        reasons: set[str] = set()
        try:
            async for ev in sse_json(
                f"{self.base_url}/chat/completions",
                headers=self.headers(),
                payload=self.payload(messages, images, max_tokens),
                timing=self.timing,
                base_url=self.base_url,
                model_spec=self.name,
            ):
                # Some servers send `"error": null` on every ordinary chunk: only
                # an error value is an error.
                err = ev.get("error")
                if err is not None:
                    msg = err.get("message", "") if isinstance(err, dict) else str(err)
                    raise ProviderError(
                        f"{self.vendor} error: {redact_provider_text(msg)[:200]}",
                        # OpenRouter reports a failed upstream inside the stream.
                        status=stream_status(err.get("code")) if isinstance(err, dict) else None,
                    )
                for choice in ev.get("choices") or []:
                    text = (choice.get("delta") or {}).get("content")
                    if text:
                        self.timing.mark_token()
                        yield text
                    reason = finish_reason(choice)
                    if reason:
                        reasons.add(reason)
                        self.timing.finish_reason = reason
                    if reason == "length":
                        self.timing.truncated = True
                usage = ev.get("usage")
                if isinstance(usage, dict):
                    # A server can report the counts across several chunks: one
                    # that leaves a count out (or null) keeps the one already seen.
                    if usage.get("prompt_tokens") is not None:
                        self.timing.input_tokens = usage["prompt_tokens"]
                    if usage.get("completion_tokens") is not None:
                        self.timing.output_tokens = usage["completion_tokens"]
        except ProviderError as exc:
            # Only Ollama: other compatible servers set their context their
            # own way, and the OLLAMA_CONTEXT_LENGTH fix would mislead there.
            better = ollama_context_error(exc) if is_ollama(self.vendor, self.base_url) else None
            if better is None:
                raise
            raise better from exc
        mark_finished(self.timing, reasons)
        self.timing.mark_done()


def is_ollama(vendor: str, base_url: str) -> bool:
    """The `ollama:` spec, or any compatible spec at Ollama's port on this Mac."""
    if vendor == "ollama":
        return True
    try:
        parts = urlsplit(base_url)
        return parts.port == OLLAMA_PORT and _is_loopback(parts.hostname)
    except ValueError:
        return False


def create(model: str, config, vendor: str = "openai-compatible") -> OpenAICompatibleProvider:
    base_url = config.base_url(vendor)
    think_off = is_ollama(vendor, base_url) and not config.ollama_think(model)
    return OpenAICompatibleProvider(
        model,
        # Each vendor reads only its own key mapping (never another server's key).
        config.api_key(vendor),
        base_url,
        vendor=vendor,
        think_off=think_off,
        reasoning_effort=config.reasoning_effort,
    )
