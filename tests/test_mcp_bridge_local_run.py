"""The app answering a call does not cancel the bridge's running dry run (upstream #2630).

With no brain, the MCP bridge runs tasks in a dry-run Session of its own. When
the app later answers a query, that session used to be closed at once, which
stopped its active job and left the caller's task id unknown everywhere.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import freefall.mcp as mcp


def app_replies(monkeypatch, payload=b'{"value": []}\n'):
    reader = SimpleNamespace(readline=AsyncMock(return_value=payload))
    writer = Mock(drain=AsyncMock())
    monkeypatch.setattr(mcp, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(mcp, "socket_path", lambda _: "unused-control-endpoint")
    monkeypatch.setattr(asyncio, "open_unix_connection", AsyncMock(return_value=(reader, writer)))
    return writer


def local_session(busy, known_ids=()):
    return Mock(
        turn_busy=Mock(return_value=busy),
        tasks=Mock(get=Mock(side_effect=lambda i: object() if i in known_ids else None)),
        call=AsyncMock(return_value={"id": 7, "outcome": "completed"}),
        close=AsyncMock(),
    )


def test_an_app_reply_leaves_a_running_local_task_alone(monkeypatch):
    async def run():
        app_replies(monkeypatch)
        bridge = mcp.Bridge()
        bridge.local = local = local_session(busy=True)
        assert await bridge.call("tasks") == []
        local.close.assert_not_called()
        assert bridge.local is local

    asyncio.run(run())


def test_an_app_reply_closes_an_idle_local_session(monkeypatch):
    async def run():
        app_replies(monkeypatch)
        bridge = mcp.Bridge()
        bridge.local = local = local_session(busy=False)
        assert await bridge.call("tasks") == []
        local.close.assert_awaited_once()
        assert bridge.local is None

    asyncio.run(run())


def test_a_local_task_id_is_answered_locally_after_the_app_connects(monkeypatch):
    async def run():
        writer = app_replies(monkeypatch, b'{"error": "unknown task: not started in this app session"}\n')
        bridge = mcp.Bridge()
        bridge.local = local = local_session(busy=False, known_ids={7})
        assert await bridge.call("task_status", id=7) == {"id": 7, "outcome": "completed"}
        local.call.assert_awaited_once_with("task_status", id=7)
        writer.write.assert_not_called()

    asyncio.run(run())


def test_an_id_the_local_session_does_not_know_goes_to_the_app(monkeypatch):
    async def run():
        writer = app_replies(monkeypatch, b'{"value": {"id": 9, "outcome": null}}\n')
        bridge = mcp.Bridge()
        bridge.local = local_session(busy=True, known_ids={7})
        assert await bridge.call("task_status", id=9) == {"id": 9, "outcome": None}
        writer.write.assert_called_once()

    asyncio.run(run())
