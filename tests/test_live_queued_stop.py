"""A Live call queued behind `task stop` in the same provider message is
still answered: Stop cancelled it before its first step (upstream #945)."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from freefall.live.base import LiveEvent

from test_live import local_session


@pytest.mark.parametrize("provider_cancel", [False, True])
def test_live_stop_answers_a_queued_call_unless_the_provider_cancelled_it(provider_cancel):
    async def run():
        s, _ = local_session()
        await s.live_start()
        try:
            agent = s.live
            agent.backend.send_tool_result = send = AsyncMock()
            status = LiveEvent("tool_call", call_id="status", name="task", args={"op": "status"})
            # Two calls in one provider message, with no event-loop turn between them.
            await agent._on_event(LiveEvent("tool_call", call_id="stop", name="task", args={"op": "stop"}))
            await agent._on_event(status)
            if provider_cancel:
                await agent._on_event(LiveEvent("tool_cancel", args={"ids": ["status"]}))
            await asyncio.gather(*agent.tasks, return_exceptions=True)
            replies = {c.args[0]: c.args[2] for c in send.await_args_list}
            assert replies["stop"]["ok"]
            if provider_cancel:
                assert send.await_count == 1
            else:
                assert send.await_count == 2
                assert replies["status"] == {"ok": False, "error": "stopped by the user"}
                await agent._on_event(status)  # delivered again: the same answer, not a rerun
                assert send.await_count == 3
                assert send.await_args.args == ("status", "task", replies["status"])
        finally:
            await s.close()

    asyncio.run(run())


def test_live_stop_finishes_while_a_queued_cancellation_reply_is_stalled(monkeypatch):
    monkeypatch.setattr("freefall.server.session.LIVE_TOOL_STOP_WAIT_S", 0.1)

    async def run():
        s, _ = local_session()
        await s.live_start()
        stalled, release = asyncio.Event(), asyncio.Event()
        replies = asyncio.Queue()

        async def send(call_id, name, result):
            if call_id == "status":
                stalled.set()
                await release.wait()
            replies.put_nowait((call_id, result))

        s.live.backend.send_tool_result = send
        try:
            async with asyncio.timeout(3):
                for op in ("stop", "status"):
                    await s.live._on_event(LiveEvent("tool_call", call_id=op, name="task", args={"op": op}))
                await stalled.wait()
                assert await replies.get() == ("stop", {"ok": True})
                assert not s.stopping
                release.set()
                await asyncio.gather(*s.live.tasks, return_exceptions=True)
                assert replies.get_nowait() == ("status", {"ok": False, "error": "stopped by the user"})
                assert replies.empty()
        finally:
            await s.close()

    asyncio.run(run())


def test_closing_a_session_does_not_reply_to_a_queued_live_call():
    async def run():
        s, _ = local_session()
        await s.live_start()
        s.live.backend.send_tool_result = send = AsyncMock()
        await s.live._on_event(LiveEvent("tool_call", call_id="status", name="task", args={"op": "status"}))
        await s.close()
        send.assert_not_awaited()

    asyncio.run(run())
