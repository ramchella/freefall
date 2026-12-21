"""A push-to-talk recognizer can take time to close after cancellation."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from freefall.config import Config
from freefall.providers.fake import FakeProvider
from freefall.server.session import HEADER, Session

from test_server import frame


@pytest.mark.parametrize("scope", ["escape", "user-input"])
def test_stop_cancels_the_planner_before_waiting_for_speech_cleanup(monkeypatch, scope):
    async def run():
        planning = asyncio.Event()
        transcribing = asyncio.Event()
        cleaning_up = asyncio.Event()
        settled = asyncio.Event()
        commands = []

        class Planner(FakeProvider):
            async def stream(self, *args, **kwargs):
                planning.set()
                await cleaning_up.wait()
                yield "click 12 20\n"

        async def transcribe(pcm, rate):
            transcribing.set()
            try:
                await asyncio.Future()
            finally:
                # Hold cleanup until the planner exits or sends the late command.
                cleaning_up.set()
                await settled.wait()

        async def send(raw):
            event = json.loads(raw)
            if event["type"] == "computer.commands":
                commands.extend(c["line"] for c in event["data"]["cmds"])
                settled.set()

        monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: Planner())
        monkeypatch.setattr("freefall.server.session.make_stt", lambda *_: SimpleNamespace(transcribe=transcribe))
        session = Session(Config(provider="fake", decider="fake", stt="fake"), ws=SimpleNamespace(send=send))
        try:
            await session.receive(frame())
            task = await session.start("find the calendar", user=True)
            session.job.add_done_callback(lambda _: settled.set())
            await planning.wait()
            await session.receive(HEADER.pack(2, 0.6, 1) + b"\x00\x20" * 2400)
            await session.receive(json.dumps({"type": "input.audio.end", "data": {}}))
            await transcribing.wait()
            nack = {"scope": scope, "cmd_ids": [], "released": ["shift"] if scope == "user-input" else []}
            await session.receive(json.dumps({"type": "computer.input.nack", "data": nack}))

            assert not commands
            assert session.job.done() and session.transcription.done()
            desc = session.describe(session.tasks.get(task["task_id"]))
            assert desc["state"] == "stopped"
            expected = "Stopped: interrupted by user input" if scope == "user-input" else "Stopped by user (Esc)"
            assert desc["notes"] == [expected]
            assert not session.pending and not session.turn_busy()
        finally:
            settled.set()
            await session.close()

    asyncio.run(asyncio.wait_for(run(), 3))


# A new request the user speaks or types while their own task still runs
# supersedes it, the way a person interrupts an assistant (it used to be
# refused: "Speech recognized. Task did not start." and nothing on screen).


async def _events(ws, kinds, until_kind, **fields):
    """Every event of `kinds` up to and including the first `until_kind`
    event whose data has `fields`."""
    seen = []
    async with asyncio.timeout(3):
        while True:
            event = json.loads(await ws.recv())
            data = event["data"]
            if event["type"] in kinds:
                seen.append((event["type"], data))
            if event["type"] == until_kind and fields.items() <= data.items():
                return seen


@pytest.mark.parametrize("how", ["typed", "spoken"])
def test_a_new_request_supersedes_the_users_running_task(how):
    from test_server import ack, client, send, until

    async def run():
        async with client() as (ws, s):
            await send(ws, "input.text.append", text="open the reading list")
            old = (await until(ws, "computer.commands"))["cmds"][0]  # waits for its acknowledgement
            first, job = s.current, s.job
            await send(ws, "input.text.append", text="Type: The blue layout is easier to read.", spoken=how == "spoken")
            kinds = {"computer.label.updated", "task.updated", "error"}
            seen = await _events(ws, kinds, "task.updated", state="active")
            # The stop asks for a frame newer than itself (test_server's
            # test_nack_stops_pending_and_requires_fresh_frame).
            await asyncio.sleep(0.02)
            await ws.send(frame(18))
            assert (await until(ws, "computer.commands"))["cmds"][0]["seq"] == 18
            # The old task was stopped through the usual stop: its job was
            # cancelled and awaited, the app was told "Paused" (it drops queued
            # commands and releases held input), and the task shows stopped.
            assert job.cancelled()
            assert ("computer.label.updated", {"label": "Paused"}) in seen
            assert any(k == "task.updated" and d["task_id"] == first and d["state"] == "stopped" for k, d in seen)
            assert not [d for k, d in seen if k == "error"], seen
            # The new request runs as the user's own task.
            assert s.current != first and s.current in s.user_tasks
            assert s.tasks.get(s.current).title == "Type: The blue layout is easier to read."
            # A late acknowledgement of the old command answers nothing now.
            await ack(ws, old)
            assert not s.job.done()

    asyncio.run(run())


def test_a_waiting_confirmation_is_withdrawn_when_a_new_request_supersedes(monkeypatch):
    from brain_host import as_brain_host
    from test_server import DELETE, client, send, until

    as_brain_host(monkeypatch, "macos")
    # A background task needs a non-scripted planner (see test_server).
    planner = FakeProvider(script=f'{DELETE}\ndone "x"\n')
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")

    async def run():
        async with client("background") as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            await send(ws, "input.text.append", text="delete the selected file")
            old = await until(ws, "confirm.request")
            job = s.job
            await send(ws, "input.text.append", text="delete the other file")
            seen = await _events(ws, {"computer.label.updated"}, "task.updated", state="active")
            await asyncio.sleep(0.02)
            await ws.send(frame(18))
            assert (await until(ws, "confirm.request"))["confirm_id"] != old["confirm_id"]
            assert job.cancelled() and old["confirm_id"] not in s.pending
            # "Paused" leaves the app's waiting state, which answers no.
            assert ("computer.label.updated", {"label": "Paused"}) in seen
            # Approving the withdrawn question afterwards runs nothing.
            await send(ws, "confirm.reply", confirm_id=old["confirm_id"], approved=True)
            assert s.tasks.get(s.current).title == "delete the other file" and not s.job.done()

    asyncio.run(run())


def test_work_the_user_did_not_start_is_not_superseded():
    from test_server import client, send, until

    async def run():
        async with client() as (ws, s):
            await s.start("open the reading list", user=False)  # a Live delegation or MCP client
            await until(ws, "computer.commands")
            job = s.job
            await send(ws, "input.text.append", text="scroll the page")
            typed = await until(ws, "error", code="bad_event")
            await send(ws, "input.text.append", text="scroll the page", spoken=True)
            spoken = await until(ws, "error", code="audio")
            assert not job.done() and s.job is job
            return typed["message"], spoken["message"]

    typed, spoken = asyncio.run(run())
    # What runs and what to do, whole in the app's 40-character overlay
    # (it shows a longer line only as "That did not work").
    assert typed == spoken == "Still on “open the…”. Say stop first."
    assert len(typed) <= 40


@pytest.mark.parametrize(
    "title, message",
    [
        ("open", "Still working on: open. Say stop first."),
        ("Type: The blue layout is easier to read.", "Still on “Type: The…”. Say stop first."),
        ("Supercalifragilistic", "Still working. Say stop first."),
    ],
)
def test_a_history_replay_never_supersedes_and_the_refusal_fits(title, message):
    from test_server import client, send, until

    async def run():
        async with client() as (ws, s):
            await send(ws, "input.text.append", text=title)
            await until(ws, "computer.commands")
            job = s.job
            await send(ws, "input.text.append", text="scroll the page", replay=True)
            refused = (await until(ws, "error", code="bad_event"))["message"]
            assert not job.done() and s.job is job
            return refused

    refused = asyncio.run(run())
    assert refused == message and len(refused) <= 40


def test_typed_stop_stops_the_task_and_starts_nothing():
    from test_server import client, send, until

    async def run():
        async with client() as (ws, s):
            await send(ws, "input.text.append", text="open the reading list")
            await until(ws, "computer.commands")
            first, job = s.current, s.job
            await send(ws, "input.text.append", text="stop")
            await until(ws, "computer.label.updated", label="Paused")
            assert job.cancelled() and s.current is None and not s.turn_busy()
            assert [t.title for t in s.tasks.list()] == ["open the reading list"]  # no task "stop"
            assert s.describe(s.tasks.get(first))["state"] == "stopped"

    asyncio.run(run())


@pytest.mark.parametrize(
    ("scope", "expected"),
    [
        ("user-input", "Stopped: interrupted by user input"),
        ("escape", "Stopped by user (Esc)"),
    ],
)
def test_nack_records_task_note_and_logs_to_stderr(capsys, scope, expected):
    async def run():
        sent = []

        async def send(raw):
            sent.append(json.loads(raw))

        session = Session(Config(provider="fake", decider="fake", stt="fake"), ws=SimpleNamespace(send=send))
        try:
            await session.receive(frame())
            task = await session.start("open settings", user=True)
            await asyncio.sleep(0)
            await session.receive(
                json.dumps({"type": "computer.input.nack", "data": {"scope": scope, "cmd_ids": [], "released": []}})
            )
            stopped_updates = [
                ev["data"]
                for ev in sent
                if ev["type"] == "task.updated"
                and ev["data"]["task_id"] == task["task_id"]
                and ev["data"]["state"] == "stopped"
            ]
            assert stopped_updates and stopped_updates[-1]["notes"] == [expected]
            assert f"task {task['task_id']} stopped: {expected}" in capsys.readouterr().err
        finally:
            await session.close()

    asyncio.run(asyncio.wait_for(run(), 3))
