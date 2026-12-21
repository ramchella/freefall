"""Closing Live waits (briefly) for its cancelled tool calls to let go of the
session, and never answers them on the closed provider socket (upstream #1924)."""

import asyncio

import pytest

from freefall.live.base import LiveEvent
from freefall.types import Frame

from test_live import jpeg, local_session


@pytest.mark.parametrize("disconnect", [False, True])
def test_live_stop_waits_for_a_cancelled_act_to_release_the_turn(disconnect):
    async def run():
        s, _ = local_session()
        s.local = False
        cmd_sent = asyncio.Event()

        async def emit(kind, **data):
            if kind == "computer.commands":
                cmd_sent.set()
            elif kind == "computer.label.updated" and data.get("label") == "Listening":
                await asyncio.sleep(0.02)  # a real socket send in live_act's finally

        s.emit = emit
        await s.live_start()
        agent = s.live
        backend_closed = False
        replies = []

        async def close_backend():
            nonlocal backend_closed
            backend_closed = True

        async def send_tool_result(call_id, name, result):
            replies.append((call_id, name, result))
            if backend_closed:
                raise RuntimeError("WebSocket is not connected")

        agent.backend.close = close_backend
        agent.backend.send_tool_result = send_tool_result
        try:
            async with asyncio.timeout(3):
                await agent._on_event(LiveEvent("tool_call", call_id="c1", name="act", args={"lines": ["wait 100"]}))
                await cmd_sent.wait()
                assert s.acting and s.turn_busy()
                if disconnect:
                    await agent.backend.q.put(LiveEvent("closed"))
                    await agent.loops[0]
                else:
                    await s.live_stop()
                # Right after live_stop the turn is free for the next request.
                assert backend_closed
                assert not s.acting and not s.turn_busy()
                assert not agent.tasks
                s.idle()
                s.ring.push(Frame(jpeg(), 1280, 831, s.clock.now() + 0.1))
                await s.start("scroll down")
                await s.stop(False)
                await asyncio.sleep(0)
                assert replies == []
                assert agent.metrics.errors == []
        finally:
            await s.close()

    asyncio.run(run())


def test_live_close_bounds_the_wait_for_a_stuck_tool(monkeypatch):
    monkeypatch.setattr("freefall.live.agent.TOOL_CLOSE_WAIT_S", 0.15)

    async def run():
        s, _ = local_session()
        await s.live_start()
        agent = s.live
        started, cancelled, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
        backend_closed = asyncio.Event()

        async def stubborn_say(text=""):
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                await release.wait()  # a cleanup that ignores cancellation
                raise

        async def close_backend():
            backend_closed.set()

        agent.tool_say = stubborn_say
        agent.backend.close = close_backend
        try:
            async with asyncio.timeout(3):
                await agent._on_event(LiveEvent("tool_call", call_id="c1", name="say", args={"text": "hi"}))
                await started.wait()
                loop = asyncio.get_running_loop()
                t0 = loop.time()
                await s.live_stop()
                elapsed = loop.time() - t0
                assert cancelled.is_set() and backend_closed.is_set()
                assert 0.1 <= elapsed < 1.0
        finally:
            release.set()
            if agent.tasks:
                await asyncio.gather(*list(agent.tasks), return_exceptions=True)
            await s.close()

    asyncio.run(run())
