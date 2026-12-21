"""The pooled httpx client must not cross event loops.

`_http.client()` pools one AsyncClient per base URL for the whole process.
The CLI runs several `asyncio.run()` blocks (doctor --ping, bench --provider),
so a client created in one loop used to be handed to the next loop, where
httpx fails with "Event loop is closed" before sending anything.
"""

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from freefall.config import realtime_ws_url
from freefall.providers._http import _origin, aclose_all, client, post_json, sse_json, trusts_env


def test_trusts_env_is_false_only_for_loopback():
    assert not trusts_env("http://127.0.0.1:11434/v1")
    assert not trusts_env("http://[::1]:8080/v1")
    assert trusts_env("https://api.openai.com/v1")
    assert trusts_env("https://localhost.example.com/v1")


def test_realtime_url_maps_http_and_encodes_the_model():
    assert realtime_ws_url("https://api.openai.com/v1", "gpt-realtime") == (
        "wss://api.openai.com/v1/realtime?model=gpt-realtime"
    )
    assert realtime_ws_url("HTTP://127.0.0.1:9/v1", "a/b c") == "ws://127.0.0.1:9/v1/realtime?model=a%2Fb+c"
    assert realtime_ws_url("wss://already.example/v1", "m").startswith("wss://already.example/v1/realtime?")


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        self.rfile.read(int(self.headers.get("content-length", 0)))
        body = b'{"ok": true}'
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def test_only_loopback_clients_ignore_environment():
    async def check():
        try:
            for host in ("localhost", "127.0.0.2", "[::1]"):
                origin = _origin(f"http://{host}:8080/v1/chat?model=test")
                assert origin == f"http://{host}:8080"
                assert not client(origin).trust_env
            assert client("https://localhost.example.com/v1").trust_env
        finally:
            await aclose_all()

    asyncio.run(check())


def test_loopback_skips_proxy_but_remote_still_uses_it(monkeypatch):
    class Handler(_Handler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("content-length", 0)))
            # A proxy sees an absolute URL; the origin sees just the path.
            body = b'{"proxy":true}' if self.path.startswith("http://") else b'{"proxy":false}'
            if self.path.endswith("/stream"):
                body = b"data: " + body + b"\n\n"
            self.send_response(200)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        local = f"http://127.0.0.1:{server.server_port}"
        for key in ("NO_PROXY", "no_proxy"):
            monkeypatch.delenv(key, raising=False)
        monkeypatch.setenv("http_proxy", local)

        async def check():
            try:
                assert await post_json(local + "/chat", headers={}, payload={}) == {"proxy": False}
                remote = "http://model.invalid/chat"
                assert await post_json(remote, headers={}, payload={}) == {"proxy": True}
                events = sse_json(local + "/stream", headers={}, payload={}, base_url=local)
                assert [event async for event in events] == [{"proxy": False}]
            finally:
                await aclose_all()

        try:
            asyncio.run(check())
        finally:
            server.shutdown()


def test_pooled_client_is_not_reused_across_event_loops():
    with ThreadingHTTPServer(("127.0.0.1", 0), _Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}/v1/chat"

        async def call(previous=None):
            current = client(_origin(url))
            assert current is not previous
            assert await post_json(url, headers={}, payload={"q": 1}) == {"ok": True}
            return current

        try:
            with asyncio.Runner() as first, asyncio.Runner() as second:
                original = None
                try:
                    original = first.run(call())
                    second.run(call(original))
                finally:
                    # The second lookup replaces the cache entry. Keep the
                    # first loop alive until it can close its displaced client.
                    if original is not None:
                        first.run(original.aclose())
                    first.run(aclose_all())
                    second.run(aclose_all())
        finally:
            server.shutdown()


def test_loopback_forms_that_skip_the_proxy():
    from freefall.config import _is_loopback, ws_proxy

    # IPv4-mapped IPv6 and a fully qualified "localhost." are this Mac too.
    for host in (
        "localhost",
        "LOCALHOST.",
        "localhost.",
        "127.0.0.1",
        "127.9.9.9",
        "::1",
        "[::1]",
        "::ffff:127.0.0.1",
        "[::ffff:127.0.0.1]",
    ):
        assert _is_loopback(host), host
    for host in ("", None, "localhost.example.com", "10.0.0.1", "::ffff:10.0.0.1", "8.8.8.8", "example.com."):
        assert not _is_loopback(host), host
    assert ws_proxy("wss://[::ffff:127.0.0.1]:9/v1") is None
    assert ws_proxy("wss://localhost.:9/v1") is None
    assert ws_proxy("wss://api.example/v1") is True

    # httpx clients follow the same rule: no proxy for these hosts.
    async def check():
        try:
            assert not client("http://[::ffff:127.0.0.1]:8080").trust_env
            assert not client("http://localhost.:8080").trust_env
        finally:
            await aclose_all()

    asyncio.run(check())


def test_a_changed_proxy_gets_a_new_remote_client(monkeypatch):
    # Upstream #980, #1049: httpx fixes the proxy when the client is made, so
    # the pooled client kept sending through a proxy that had gone away.
    from freefall.providers import _http

    proxies = {"https": "http://127.0.0.1:9001"}
    monkeypatch.setattr(_http, "getproxies", lambda: dict(proxies))

    async def check():
        remote = "https://api.example.com"
        local = "http://127.0.0.1:11434"
        first, first_local = client(remote), client(local)
        assert client(remote) is first  # unchanged settings keep the pool
        proxies["https"] = "http://127.0.0.1:9002"
        second = client(remote)
        assert second is not first and not first.is_closed  # a stream may still use it
        assert client(local) is first_local  # loopback never uses a proxy
        await aclose_all()
        assert first.is_closed and second.is_closed and first_local.is_closed

    asyncio.run(check())


def test_the_user_agent_names_the_package_version():
    """Upstream #1967: it was fixed at freefall/0.1."""
    from freefall import __version__
    from freefall.providers._http import USER_AGENT

    assert USER_AGENT == f"freefall/{__version__}"


def test_live_realtime_backend_handshakes_with_a_cleartext_loopback_server():
    # A loopback http:// base URL passes check_base_url; the backend must dial ws:// without a TLS context.
    import json

    from websockets.asyncio.server import serve

    from freefall.live.openai import OpenAIRealtimeBackend

    async def run():
        got = []

        async def handler(ws):
            got.append((ws.request.path, json.loads(await ws.recv())["type"]))

        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            backend = OpenAIRealtimeBackend("m x", api_key="k", base_url=f"HTTP://127.0.0.1:{port}/v1")
            await backend.connect("sys", [])
            await backend._cm.__aexit__(None, None, None)
        return got

    assert asyncio.run(run()) == [("/v1/realtime?model=m+x", "session.update")]
