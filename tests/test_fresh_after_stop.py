"""After Stop, the next action waits for a newer frame. On a coarse clock
(Windows ticks every ~15.6 ms) that frame can carry Stop's own clock reading:
the ring sequence still tells it is newer (upstream #496, #2363)."""

import asyncio

import pytest

from freefall.config import Config
from freefall.server.session import Session

from test_server import client, frame, send, until


def test_nack_then_retry_on_the_same_clock_tick_uses_the_next_frame(monkeypatch):
    async def run():
        async with client() as (ws, s):
            await send(ws, "input.text.append", text="test")
            await until(ws, "computer.commands")
            # The old frame, Stop and a new heartbeat all share a clock tick.
            tick = s.ring.newest().t
            monkeypatch.setattr(s.clock, "now", lambda: tick)
            await send(ws, "computer.input.nack", scope="user-input", cmd_ids=[])
            await until(ws, "task.updated", state="stopped")
            assert not s.pending and s.job.done()
            await send(ws, "input.text.append", text="retry")
            await until(ws, "computer.label.updated", label="Thinking")
            await ws.send(frame(18))
            assert (await until(ws, "computer.commands"))["cmds"][0]["seq"] == 18

    asyncio.run(run())


def test_a_second_stop_on_the_same_tick_requires_another_heartbeat(monkeypatch):
    async def run():
        async with client() as (_, s):
            first = s.ring.newest()
            monkeypatch.setattr(s.clock, "now", lambda: first.t)
            planner = s.brain(planning=True)
            await s.stop(notify=False)
            assert not planner.frame_ready(first)
            waiting = asyncio.create_task(s.fresh())
            await asyncio.sleep(0)
            assert not waiting.done()
            s.media(frame(18))
            assert planner.frame_ready(s.ring.newest())
            # Stop again before the first wait can clear its cutoff.
            await s.stop(notify=False)
            assert not planner.frame_ready(s.ring.newest())
            await asyncio.sleep(0)
            assert not waiting.done()
            s.media(frame(19))
            await asyncio.wait_for(waiting, 1)

    asyncio.run(run())


def test_live_interruption_can_set_a_timestamp_without_running_stop(monkeypatch):
    async def run():
        async with client() as (_, s):
            first = s.ring.newest()
            monkeypatch.setattr(s.clock, "now", lambda: first.t)
            planner = s.brain(planning=True)
            s.fresh_after = s.clock.now()
            assert s.fresh_after == first.t
            assert not planner.frame_ready(first)
            s.media(frame(18))
            assert planner.frame_ready(s.ring.newest())
            await asyncio.wait_for(s.fresh(), 1)
            assert s.fresh_after is None

    asyncio.run(run())


@pytest.mark.parametrize("late", [False, True], ids=["first-frame-zero", "older-time-higher-sequence"])
def test_fresh_frame_after_stop(monkeypatch, late):
    async def run():
        s = Session(Config(provider="fake", decider="fake"))
        try:
            tick = 2.0
            monkeypatch.setattr(s.clock, "now", lambda: tick)
            planner = s.brain(planning=True)
            if late:
                s.media(frame(17))
            await s.stop(notify=False)
            if late:
                tick = 1.0
                s.media(frame(18))
                assert not planner.frame_ready(s.ring.newest())
            waiting = asyncio.create_task(s.fresh())
            await asyncio.sleep(0)
            assert not waiting.done()
            tick = 3.0 if late else 2.0
            s.media(frame(19 if late else 0))
            assert planner.frame_ready(s.ring.newest())
            await asyncio.wait_for(waiting, 1)
            assert s.fresh_after is None
        finally:
            await s.close()

    asyncio.run(run())
