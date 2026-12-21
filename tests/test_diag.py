"""The opt-in flight recorder (diag.py): ids that join, redaction, stuck snapshots."""

import json
import time

import pytest

from freefall.diag import Diag


@pytest.fixture(autouse=True)
def _no_settings_file(tmp_path, monkeypatch):
    """Never this Mac's diagnostics.json (an e2e campaign turns text on there)."""
    monkeypatch.setattr("freefall.diag._SETTINGS", tmp_path / "no-settings.json")


def _rows(d: Diag) -> list[dict]:
    d._fh.flush()
    return [json.loads(x) for x in d.path.read_text().splitlines()]


def test_off_by_default_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEFALL_DIAG_DIR", str(tmp_path))
    monkeypatch.delenv("FREEFALL_DIAG", raising=False)
    monkeypatch.setattr("freefall.diag._SETTINGS", tmp_path / "none.json")
    d = Diag("s_off")
    d.inbound("input.text.append", {"text": "scroll down"})
    d.ev("anything")
    assert not d.enabled and list(tmp_path.iterdir()) == []


def test_turn_and_action_ids_join_and_text_is_redacted(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEFALL_DIAG_DIR", str(tmp_path))
    monkeypatch.setenv("FREEFALL_DIAG", "1")
    monkeypatch.delenv("FREEFALL_DIAG_TEXT", raising=False)
    d = Diag("s_join")
    d.inbound("input.text.append", {"text": "Type my secret sk-abcdefghijklmnop"})
    d.outbound("computer.commands", {"cmds": [{"cmd_id": "c_1", "line": "type hello", "frame_seq": 3, "mode": "background"}]})
    d.new_turn("typed")  # a later turn must not steal c_1's turn
    d.inbound("computer.command.results", {"results": [{"cmd_id": "c_1", "ok": True, "via": "ax"}]})
    rows = _rows(d)
    start = next(r for r in rows if r["stage"] == "turn.start")
    assert start["turn"] == "t1" and start["source"] == "typed"
    assert "secret" not in json.dumps(rows) and "sk-" not in json.dumps(rows)
    dispatch = next(r for r in rows if r["stage"] == "action.dispatch")
    ack = next(r for r in rows if r["stage"] == "action.ack")
    assert dispatch["act"] == ack["act"] == "c_1"
    assert dispatch["turn"] == ack["turn"] == "t1"
    assert dispatch["verb"] == "type" and "hello" not in json.dumps(dispatch)
    assert all(isinstance(r["m"], float) for r in rows)


def test_stuck_snapshot_names_an_unanswered_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEFALL_DIAG_DIR", str(tmp_path))
    monkeypatch.setenv("FREEFALL_DIAG", "1")
    d = Diag("s_stuck")
    d.new_turn("live_speech")
    d.request_started("k1", "confirm.request", {"cmd_id": "c_7"})
    d.pending["k1"]["t"] -= 10
    snap = d.snapshot()
    assert snap["waiting_for"] == "approval" and snap["waited_ms"] >= 10_000
    assert snap["outstanding"][0]["act"] == "c_7"
    assert not Diag.stalled(snap)  # the user is answering: not a stall yet
    d.pending["k1"]["t"] -= 30
    assert Diag.stalled(d.snapshot())
    d.request_finished("k1", "answered")
    d.job_running = lambda: True
    d.last_stage = ("planner.provider_request", time.monotonic() - 8)
    snap = d.snapshot()
    assert snap["waiting_for"] == "provider_or_planner" and snap["waited_ms"] >= 8000


# ------------------------------------------------------------ session level
import asyncio  # noqa: E402

from freefall.brain import RunResult  # noqa: E402
from freefall.config import Config  # noqa: E402
from freefall.server import session as session_mod  # noqa: E402
from freefall.server.session import Session  # noqa: E402

VOICED = b"\x00\x10\x00\xf0" * 8000  # speech-like PCM16, not silence


def _session(tmp_path, monkeypatch) -> Session:
    monkeypatch.setenv("FREEFALL_DIAG_DIR", str(tmp_path))
    monkeypatch.setenv("FREEFALL_DIAG", "1")
    monkeypatch.delenv("FREEFALL_DIAG_TEXT", raising=False)
    s = Session(Config(provider="fake:scripted", decider="local", risk_check="off"))
    s.mode = "dry-run"
    return s


def _typed(text: str, replay: bool = False) -> str:
    return json.dumps({"type": "input.text.append", "data": {"text": text, "replay": replay}})


def test_actions_belong_to_the_task_that_sent_them_not_the_newest_turn(tmp_path, monkeypatch):
    """A real trace: t25 was refused as busy, and t24's still-running task's
    `press #16` actions were labelled t25. (A new request from the user now
    supersedes their own task; a History replay is still refused, so it stands
    in for the refused turn here.)"""

    async def run():
        s = _session(tmp_path, monkeypatch)
        release = asyncio.Event()

        async def plan_request(brain, text):
            await release.wait()
            return RunResult("done", summary="sent", turns=1, commands=1)

        s.plan_request = plan_request
        await s.receive(_typed("write a note to bob"))  # t1 starts a task
        await asyncio.sleep(0)
        task = s.current
        with pytest.raises(ValueError, match="Say stop first"):
            await s.receive(_typed("reply to alice", replay=True))  # t2: refused, t1's task still runs
        # t1's task keeps planning and acting after t2 arrived.
        planner = s.brain(planning=True)
        planner.diag_task = task
        planner._log("provider_request", turn=3, provider="fake:scripted")
        await s.emit("computer.safety.started", cmd_id="c_16")
        await s.emit("computer.commands", cmds=[{"cmd_id": "c_16", "line": "press #16", "frame_seq": 1}])
        await s.receive(json.dumps({"type": "computer.command.results",
                                    "data": {"results": [{"cmd_id": "c_16", "ok": True}]}}))
        release.set()
        await s.job
        await s.close()
        return s, task

    s, task = asyncio.run(run())
    rows = _rows_closed(s)
    refused = [r for r in rows if r["stage"] == "turn.refused"]
    assert len(refused) == 1 and refused[0]["turn"] == "t2"
    assert refused[0]["reason"] == "busy" and refused[0]["running_task"] == task
    assert refused[0]["running_turn"] == "t1"
    stages = ("gate.started", "action.dispatch", "action.ack", "planner.provider_request")
    owned = [r for r in rows if r["stage"] in stages]
    assert len(owned) == 4
    assert all(r["turn"] == "t1" and r["task"] == task for r in owned), owned
    assert next(r for r in owned if r["stage"] == "planner.provider_request")["planner_turn"] == 3
    starts = [r for r in rows if r["stage"] == "task.start"]
    assert [(r["turn"], r["task"]) for r in starts] == [("t1", task)]


def _rows_closed(s: Session) -> list[dict]:
    return [json.loads(x) for x in s.diag.path.read_text().splitlines()]


class _Says:
    def __init__(self, text):
        self.text = text

    async def transcribe(self, pcm, rate):
        return self.text


class _Early:
    async def take(self):
        return "open notes please"


def test_each_accepted_utterance_logs_one_transcript_with_its_source(tmp_path, monkeypatch):
    monkeypatch.setattr(session_mod, "make_stt", lambda *_a, **_k: _Says("open mail please"))

    async def run():
        s = _session(tmp_path, monkeypatch)
        started = []

        async def start(text, user=False, pointer=None):
            started.append(text)

        s.start = start
        s.diag.new_turn("push_to_talk")  # t1
        s.diag.new_turn("typed")  # t2 arrives while t1 is transcribed
        await s.listen(VOICED, diag_turn="t1")  # full transcription
        await s.listen(VOICED, _Early())  # the early transcript, taken at release
        await s.heard("open safari please")  # the app's on-device transcript
        await s.close()
        return s, started

    s, started = asyncio.run(run())
    assert started == ["open mail please", "open notes please", "open safari please"]
    rows = _rows_closed(s)
    finals = [r for r in rows if r["stage"] == "stt.final"]
    assert [r["source"] for r in finals] == ["full", "early", "on_device"]
    assert finals[0]["turn"] == "t1" and finals[1]["turn"] == "t2"
    assert all(isinstance(r["ms"], int) for r in finals)
    assert all(r["text"]["chars"] > 0 for r in finals)  # redacted: length and hash
    assert "please" not in json.dumps(rows)


def test_every_task_ends_once_with_status_and_who_stopped_it(tmp_path, monkeypatch):
    async def run():
        s = _session(tmp_path, monkeypatch)
        release = asyncio.Event()

        async def plan_request(brain, text):
            if text.startswith("wait"):
                await release.wait()
            return RunResult("done", summary="sent", turns=2, commands=3)

        s.plan_request = plan_request
        await s.receive(_typed("write a note to bob"))
        first = s.current
        await s.job
        await s.receive(_typed("wait for the reply"))
        second = s.current
        await asyncio.sleep(0)
        await s.receive(json.dumps({"type": "computer.input.nack", "data": {"scope": "escape"}}))
        await s.close()
        return s, first, second

    s, first, second = asyncio.run(run())
    ends = [r for r in _rows_closed(s) if r["stage"] == "task.end"]
    assert [r["task"] for r in ends] == [first, second]
    done, stopped = ends
    assert done["status"] == "done" and done["turns"] == 2 and done["commands"] == 3 and done["turn"] == "t1"
    assert stopped["status"] == "stopped" and stopped["stopped_by"] == "client_input_escape"
    assert stopped["turn"] == "t2" and isinstance(stopped["ms"], int)


def test_a_held_turn_applies_only_to_its_own_coroutine(tmp_path, monkeypatch):
    """Review: for_turn() must not relabel events from other coroutines that run
    while a push to talk is transcribed."""
    monkeypatch.setenv("FREEFALL_DIAG_DIR", str(tmp_path))
    monkeypatch.setenv("FREEFALL_DIAG", "1")
    d = Diag("s_ctx")
    d.new_turn("push_to_talk")  # t1
    gate = asyncio.Event()

    async def transcribing():
        with d.for_turn("t1"):
            await gate.wait()
            d.ev("stt.final", source="full")

    async def other():
        d.new_turn("typed")  # t2 arrives meanwhile
        d.ev("route", route="planner")
        gate.set()

    async def both():
        await asyncio.gather(transcribing(), other())

    asyncio.run(both())
    rows = _rows(d)
    assert next(r for r in rows if r["stage"] == "route")["turn"] == "t2"
    assert next(r for r in rows if r["stage"] == "stt.final")["turn"] == "t1"
