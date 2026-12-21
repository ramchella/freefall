"""The opt-in flight recorder (diag.py): ids that join, redaction, stuck snapshots."""

import json
import time

from freefall.diag import Diag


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
    d.request_finished("k1", "answered")
    d.job_running = lambda: True
    d.last_stage = ("planner.provider_request", time.monotonic() - 8)
    snap = d.snapshot()
    assert snap["waiting_for"] == "provider_or_planner" and snap["waited_ms"] >= 8000
