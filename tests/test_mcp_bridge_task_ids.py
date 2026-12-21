"""Task ids from the MCP bridge's own session never repeat (upstream #1993).

With no brain answering, the bridge runs a dry-run Session of its own. It drops
that session whenever the app answers a call, and a new MCP server process
starts with none. Each new local session counted task ids from 1 again, so a
client polling the id of a finished task got the next local task's status.
The bridge now gives its sessions one counter from the brain's per-process id
blocks, so an old id is an unknown task instead.

Offline: the control endpoint points at a missing file, which is how the
bridge sees "no brain" on every platform.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

import freefall.mcp as mcp
from freefall.config import Config
from ws_test_server import socket_dir


@pytest.fixture
def no_brain(monkeypatch):
    with socket_dir() as tmp:  # short path: a Unix socket path has a length limit
        monkeypatch.setattr(mcp, "socket_path", lambda port: Path(tmp) / "no-brain")
        monkeypatch.setattr(mcp, "load_config", lambda: Config(provider="fake", decider="fake", stt="fake:search"))
        yield


async def _status(bridge, task_id):
    try:
        return await bridge.call("task_status", id=task_id)
    except ValueError as exc:
        return {"error": str(exc)}


async def _finished_task(bridge) -> int:
    await bridge.call("tasks")  # no brain: the bridge opens its own session
    task = bridge.local.tasks.add("Open the report", activate=True)
    bridge.local.tasks.done(task.id)
    return task.id


@pytest.mark.parametrize("between", ["app answered once", "mcp server restart"])
def test_an_old_local_task_id_never_answers_for_the_next_local_task(no_brain, between):
    async def run():
        bridge = mcp.Bridge()
        first = await _finished_task(bridge)
        # The app answering a call closes the bridge's session; a restarted
        # MCP server is a new Bridge.
        await bridge.close()
        if between == "mcp server restart":
            bridge = mcp.Bridge()
        await bridge.call("tasks")
        nxt = bridge.local.tasks.add("Open the report", activate=True)
        old = await _status(bridge, first)
        mine = await _status(bridge, nxt.id)
        await bridge.close()
        return first, nxt.id, old, mine

    first, nxt, old, mine = asyncio.run(run())
    assert nxt != first
    assert "unknown task" in old.get("error", ""), old
    assert mine["task_id"] == nxt and mine["state"] == "active"


def test_the_same_local_session_still_answers_for_its_own_task(no_brain):
    async def run():
        bridge = mcp.Bridge()
        first = await _finished_task(bridge)
        seen = await _status(bridge, first)
        await bridge.close()
        return first, seen

    first, seen = asyncio.run(run())
    assert seen["task_id"] == first and seen["outcome"] == "completed"
