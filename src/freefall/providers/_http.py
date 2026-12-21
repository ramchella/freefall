"""Small shared HTTP helpers for adapters (httpx only, no vendor SDKs)."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any, AsyncIterator
from urllib.request import getproxies

import httpx

from .. import __version__
from ..config import _is_loopback
from ..redact import redact_provider_text
from .base import ProviderError, StreamTiming, parse_retry_after

DEFAULT_TIMEOUT = httpx.Timeout(connect=10.0, read=60.0, write=30.0, pool=10.0)
# A model server on this computer (Ollama, LM Studio, vLLM...) may need well
# over a minute before its first token on a modest GPU or the CPU, most of it
# reading a large screenshot (public #1225). Nothing is billed and nothing
# leaves the machine, so it gets longer; the task's own time limit
# (max_seconds) still ends a run that takes too long.
LOCAL_TIMEOUT = httpx.Timeout(connect=10.0, read=300.0, write=30.0, pool=10.0)


def timeout_for(url: str) -> httpx.Timeout:
    """LOCAL_TIMEOUT for a loopback server, DEFAULT_TIMEOUT for anything else."""
    try:
        host = httpx.URL(url).host
    except Exception:
        return DEFAULT_TIMEOUT
    return LOCAL_TIMEOUT if host and _is_loopback(host) else DEFAULT_TIMEOUT


USER_AGENT = f"freefall/{__version__}"

# base URL -> (event loop, proxy route, pooled client). An httpx.AsyncClient
# belongs to the loop that first used it (its pool holds loop-owned sockets
# and locks), so a client from a finished loop must never be handed to the
# next one: the CLI runs several asyncio.run() blocks in one process.
_clients: dict[str, tuple[asyncio.AbstractEventLoop, int | None, httpx.AsyncClient]] = {}
# Clients replaced after a proxy change, closed by aclose_all(): a stream may
# still be reading from one when it is replaced.
_retired: list[tuple[asyncio.AbstractEventLoop, httpx.AsyncClient]] = []


def _proxy_route() -> int:
    """A process-local fingerprint of the proxy settings httpx reads when a
    client is made (environment, and on macOS the system proxies). Only the
    hash is kept, never the proxy URL or its credentials."""
    return hash(tuple(sorted(getproxies().items())))


def _origin(url: str) -> str:
    """Keep local and remote pools separate without caching paths or query strings."""
    target = httpx.URL(url)
    return f"{target.scheme}://{target.netloc.decode('ascii')}"


def trusts_env(base_url: str) -> bool:
    """False for a loopback base URL, so HTTP_PROXY cannot carry a local key off this machine."""
    return not _is_loopback(httpx.URL(base_url).host)


def client(base_url: str = "") -> httpx.AsyncClient:
    """One pooled client per base URL, event loop and proxy setting so TLS
    sessions are reused. httpx fixes the proxy when the client is made, so a
    proxy changed while the brain runs (a VPN, System Settings) gets a new
    client instead of failing every later request through the old route."""
    loop = asyncio.get_running_loop()
    trust = trusts_env(base_url)
    route = _proxy_route() if trust else None
    entry = _clients.get(base_url)
    if entry is None or entry[0] is not loop or entry[1] != route or entry[2].is_closed:
        if entry is not None and entry[0] is loop and not entry[2].is_closed:
            _retired.append((loop, entry[2]))
        # Match doctor: a local model should not require NO_PROXY to be reachable.
        c = httpx.AsyncClient(
            timeout=timeout_for(base_url),
            headers={"user-agent": USER_AGENT},
            trust_env=trust,
        )
        _clients[base_url] = (loop, route, c)
    else:
        c = entry[2]
    return c


async def aclose_all() -> None:
    """Close this loop's pooled clients. Clients from another loop cannot be
    closed safely from here; they are dropped and reclaimed by the GC."""
    loop = asyncio.get_running_loop()
    for key in [k for k, (owner, _, _) in _clients.items() if owner is loop]:
        await _clients.pop(key)[2].aclose()
    mine = [c for owner, c in _retired if owner is loop]
    _retired[:] = [(owner, c) for owner, c in _retired if owner is not loop]
    for c in mine:
        await c.aclose()


def _safe_error_text(body: bytes, limit: int = 400) -> str:
    """Error message only, with credentials scrubbed. Drops account ids and
    other echoed fields; keeps the error code when the body has one."""
    text = body.decode("utf-8", "replace")
    try:
        data = json.loads(text)
        err = data.get("error", data) if isinstance(data, dict) else data
        if isinstance(err, list) and err and isinstance(err[0], dict):
            err = err[0].get("error", err[0])
        if isinstance(err, dict):
            text = str(err.get("message") or err.get("type") or err.get("status") or err)
            code = err.get("code") or err.get("status")
            if isinstance(code, (str, int)) and str(code) not in text:
                # After the message, not before: "invalid_api_key: Incorrect..."
                # reads to redact() as "api_key: <value>" and loses a word.
                text = f"{text} ({code})"
        else:
            text = str(err)
    except (ValueError, AttributeError):
        pass
    # Scrub before cutting, so a key is never left half-visible at the limit.
    return redact_provider_text(text)[:limit]


_SSE_EOL = re.compile(r"\r\n|\r|\n")


async def sse_lines(resp: httpx.Response) -> AsyncIterator[str]:
    """The SSE lines of `resp`, split only at CRLF, CR and LF as the SSE format
    says. `aiter_lines` also splits at U+2028, U+2029 and NEL, which models
    send raw inside JSON strings: the event was cut in two and dropped."""
    buffer = ""
    skip_lf = False
    first = True
    async for text in resp.aiter_text():
        if first and text:
            # The stream may begin with a byte order mark, which the SSE
            # format says to drop: it would hide the first `data:` line.
            text = text.removeprefix("\ufeff")
            first = False
        if not text:
            continue
        if skip_lf and text[0] == "\n":
            # The LF of a CRLF split across chunks: the CR already ended the line.
            text = text[1:]
        buffer += text
        skip_lf = buffer.endswith("\r")
        *lines, buffer = _SSE_EOL.split(buffer)
        for line in lines:
            yield line
    if buffer:
        yield buffer


async def _sse_data(resp: httpx.Response, timing: StreamTiming | None = None) -> AsyncIterator[str | None]:
    """Mark event boundaries with None, including a missing final blank line."""
    saw_data = False
    async for line in sse_lines(resp):
        if not line:
            yield None
        elif line.startswith("data:"):
            data = line[5:].strip()
            if not data:
                continue
            saw_data = True
            if data == "[DONE]":
                if timing:
                    timing.sse_done = True
                break
            yield data
    if not saw_data:
        kind = resp.headers.get("content-type", "").split(";")[0] or "no content type"
        raise ProviderError(f"{resp.url.host} sent no stream events (reply type {kind})")
    yield None


def model_not_found_hint(model_spec: str) -> str:
    """After a 404: which model Freefall asked for, and where that name is
    set (public #1276: a config model that was not the one used)."""
    vendor = model_spec.partition(":")[0]
    return (
        f' Freefall asked this server for the model "{model_spec}", from the `provider` setting.'
        " Pick a model the server has: in the app, Settings > Models; in ~/.config/freefall/config.toml,"
        f' provider = "{vendor}:<model name>".'
    )


async def sse_json(
    url: str,
    *,
    headers: dict[str, str],
    payload: dict[str, Any],
    timing: StreamTiming | None = None,
    base_url: str = "",
    model_spec: str = "",
) -> AsyncIterator[dict[str, Any]]:
    """POST `payload` and yield each SSE `data:` JSON object as it arrives.
    `model_spec` ("ollama:qwen2.5vl:7b") is named when the server answers 404."""
    c = client(base_url or _origin(url))
    async with c.stream("POST", url, headers=headers, json=payload) as resp:
        if timing:
            timing.mark_headers()
        if resp.status_code >= 400:
            body = await resp.aread()
            text = f"HTTP {resp.status_code} from {httpx.URL(url).host}: {_safe_error_text(body)}"
            if resp.status_code == 404 and model_spec:
                text += model_not_found_hint(model_spec)
            raise ProviderError(
                text,
                status=resp.status_code,
                retry_after=parse_retry_after(resp.headers.get("retry-after")),
            )
        pending: list[str] = []
        async for data in _sse_data(resp, timing):
            if data is None:
                if not pending:
                    continue
                raw = "\n".join(pending)
                pending.clear()
            elif pending:
                pending.append(data)
                continue
            else:
                # Some compatible servers omit separators between complete objects.
                raw = data
            try:
                event = json.loads(raw)
            except json.JSONDecodeError as exc:
                # Only an incomplete first line can continue after a newline.
                if data is not None and exc.pos == len(raw):
                    pending.append(data)
                continue
            if isinstance(event, dict):
                yield event


async def post_json(
    url: str, *, headers: dict[str, str], payload: dict[str, Any], base_url: str = "", timeout: float | None = None
) -> dict[str, Any]:
    c = client(base_url or _origin(url))
    resp = await c.post(url, headers=headers, json=payload, timeout=timeout or timeout_for(url))
    if resp.status_code >= 400:
        raise ProviderError(
            f"HTTP {resp.status_code} from {httpx.URL(url).host}: {_safe_error_text(resp.content)}",
            status=resp.status_code,
            retry_after=parse_retry_after(resp.headers.get("retry-after")),
        )
    return resp.json()
