"""Focus-verified typing. In ClickUp (Electron) every dictated sentence asked
for approval: text with a space counts as pressing whatever has focus, and
with no focus the gate could name, the "focused element is unknown" floor
always asked. A fresh client report of an editable, non-secure text input now
names it for plain typed text (no line break, no control character): that
text runs on the risk score and the other floors, and the verdict says
"focus verified". The planner path also reads focus once more, after the
lines before it ran, before it asks about such a line.

Unchanged and tested here: secure fields, buttons, a line break, a Tab then a
space, a held Cmd, a risky field or dialog name, a high risk score, Return.
No model calls, no network, no OS input.
"""

import asyncio
import json

import pytest

from freefall.commands import parse_line
from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider
from freefall.safety.gate import FOCUS_VERIFIED, UNKNOWN_FOCUS, SafetyGate

from brain_host import as_brain_host
from test_elements import client
from test_server import send

COMMENT = dict(role="AXTextArea", title="Comment")


@pytest.fixture(autouse=True)
def macos_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


async def assess(line, focus=None, risk=0, held=(), **kw):
    gate = SafetyGate(FakeDecider({"risk": risk}), platform="macos")
    return await gate.assess(parse_line(line), None, "Task: write a comment", focus=focus, held=held, **kw)


def verdict(line, focus=None, **kw):
    return asyncio.run(assess(line, focus, **kw))


# ---------------------------------------------------------------- the gate
@pytest.mark.parametrize(
    "focus",
    [
        COMMENT,
        dict(role="AXTextField", title="Task name"),
        dict(role="AXSearchField", title="Search"),
        dict(role="AXComboBox", title="Assignee"),
        dict(role="AXTextArea"),  # an unnamed contenteditable is still a text input
    ],
)
def test_spaced_text_into_a_reported_text_input_runs_and_says_why(focus):
    v = verdict('type "Move the launch to Friday and tell the team"', focus)
    assert v.action == "allow", v
    assert v.reason.startswith(f"{FOCUS_VERIFIED}: typing into "), v.reason


def test_without_a_report_spaced_text_still_asks():
    assert verdict('type "Move the launch"').reason == UNKNOWN_FOCUS


@pytest.mark.parametrize(
    "focus",
    [
        dict(role="AXSecureTextField", title="Password"),
        dict(role="field", title="Subject"),  # Windows / Linux: no secure flag in the report (review)
        dict(role="AXSecureTextField"),
        dict(role="AXTextField", subrole="AXSecureTextField"),
        dict(role="AXButton", title="OK"),
        dict(role="AXButton"),
        dict(role="AXCheckBox", title="Done"),
        dict(role="AXWebArea", title="ClickUp"),
        dict(role="AXGroup"),
        dict(role="AXWindow", title="ClickUp"),
        dict(role="combobox", title="Status"),  # a Windows drop-down list
        dict(role="document", title="Page"),  # a browser page
        dict(role=""),
        "AXTextArea",
        None,
    ],
)
def test_a_report_of_anything_but_an_editable_text_input_still_asks(focus):
    v = verdict('type "yes do it"', focus)
    assert v.action == "confirm" and v.reason == UNKNOWN_FOCUS, v


@pytest.mark.parametrize(
    "line, reason",
    [
        ('type "first line\\nsecond line"', "multiline text presses Return"),
        ('type "Hello Bob\\n"', "multiline text presses Return"),
        ('type "Jev\\t Bob"', UNKNOWN_FOCUS),  # Tab leaves the field; the space presses what took focus
        ('type "Jev\x1b Bob"', UNKNOWN_FOCUS),  # Escape, too
    ],
)
def test_line_breaks_and_tabs_still_ask_with_a_text_input_focused(line, reason):
    v = verdict(line, COMMENT)
    assert v.action == "confirm" and v.reason == reason, v


def test_a_held_cmd_makes_typed_keys_chords_and_still_asks():
    v = verdict('type "a b"', COMMENT, held=("cmd",))
    assert v.action == "confirm", v


@pytest.mark.parametrize(
    "focus",
    [
        dict(role="AXTextField", title="Password"),
        dict(role="AXTextField", title="Payment"),
        dict(role="AXTextField", title="Name", dialog="Delete workspace? This cannot be undone."),
    ],
)
def test_a_risky_field_or_dialog_still_asks(focus):
    v = verdict('type "my words here"', focus)
    assert v.action == "confirm" and v.reason.startswith("target is "), v


def test_a_high_risk_score_still_asks():
    v = verdict('type "yes delete everything"', COMMENT, risk=3)
    assert v.action == "confirm" and v.reason.startswith("risk "), v


@pytest.mark.parametrize("line", ["press return", "press space", "hold return"])
def test_keys_are_not_verified_by_a_text_field_report(line):
    # Space and Return keep their own checks: the brain names the focus for
    # them through `targets`; `focus` verifies typed text only.
    v = verdict(line, COMMENT)
    assert v.action == "confirm" and v.reason == UNKNOWN_FOCUS, v


def test_return_in_a_reported_composer_still_asks():
    v = verdict("press return", COMMENT, targets=[COMMENT])
    assert v.action == "confirm" and "where Return may send" in v.reason, v


def test_without_spaces_nothing_changes():
    v = verdict('type "Friday"', COMMENT)
    assert v.action == "allow" and v.reason == "", v


# ---------------------------------------------------------------- a session
async def replay(monkeypatch, script, focus, *, report_before=True, capability=True):
    """Run a task with the fake planner writing `script` (one turn). The
    client reports `focus` as its ax_focus: at the start (`report_before`)
    and whenever the brain asks it to read focus (ax.query focus_only), each
    report read after the last command that ran. Returns (lines run,
    confirmations, safety reasons); every confirmation is refused."""
    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", json.dumps({"risk": 0.0, "step_done": 1.0}))
    monkeypatch.setattr("freefall.server.dispatch.FOCUS_REPORT_LAG_S", 0.0)
    planner = FakeProvider(script=[script])
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
    ran, asked, reasons = [], [], []
    last = None
    as_brain_host(monkeypatch, "macos")

    def state():
        f = dict(focus, **({"after_cmd": last} if last else {}))
        return dict(held=[], frontmost_app="FixtureApp", pointer=dict(x=1, y=1), ax_focus=f)

    async with client(decider="fake", platform="macos") as (ws, s):
        if capability:
            s.capabilities.add("ax.focus")
        if report_before:
            await send(ws, "client.state", **state())
        await asyncio.sleep(0.05)
        await send(ws, "input.text.append", text="Write the comment in ClickUp")
        async with asyncio.timeout(8):
            while True:
                event = json.loads(await ws.recv())
                kind, data = event["type"], event["data"]
                if kind == "computer.commands":
                    for c in data["cmds"]:
                        ran.append(c["line"])
                        last = c["cmd_id"]
                        await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)])
                elif kind == "ax.query" and data.get("focus_only"):
                    await send(ws, "client.state", **state())
                    await send(ws, "ax.result", query_id=data["query_id"], elements=[])
                elif kind == "computer.safety.finished":
                    reasons.append(data.get("reason"))
                elif kind == "confirm.request":
                    asked.append(data["summary"])
                    await send(ws, "confirm.reply", confirm_id=data["confirm_id"], approved=False)
                elif kind == "task.updated" and data.get("state") in ("done", "failed", "stopped", "cancelled"):
                    return ran, asked, reasons


SENTENCES = 'type "Move the launch to Friday."\ntype " Tell the team in the morning."\ndone "typed"\n'


def test_two_dictated_sentences_into_a_text_area_run_without_asking(monkeypatch):
    # The second line was planned after the first, which may move focus:
    # the report taken before it is stale. Read again once the first ran.
    ran, asked, reasons = asyncio.run(replay(monkeypatch, SENTENCES, COMMENT))
    assert asked == [], asked
    assert ran[:2] == ['type "Move the launch to Friday."', 'type " Tell the team in the morning."'], ran
    verified = [r for r in reasons if r and r.startswith(FOCUS_VERIFIED)]
    assert len(verified) == 2, reasons


@pytest.mark.parametrize(
    "focus",
    [dict(role="AXButton", title="Post"), dict(role="AXSecureTextField", title="Password"), dict(role="AXGroup")],
)
def test_a_fresh_read_of_anything_else_still_asks(monkeypatch, focus):
    ran, asked, _ = asyncio.run(replay(monkeypatch, SENTENCES, focus))
    assert len(asked) >= 1, asked
    assert 'type " Tell the team in the morning."' not in ran, ran


def test_a_client_without_focus_reports_still_asks(monkeypatch):
    ran, asked, _ = asyncio.run(replay(monkeypatch, SENTENCES, COMMENT, report_before=False, capability=False))
    assert asked and asked[0].endswith(f"({UNKNOWN_FOCUS})"), asked
    assert ran == [], ran


def test_focus_counts_only_for_the_app_the_keys_reach():
    """Review: in Background with no target app, keys go to the app under the
    pointer or last clicked, not the front app whose focus the client reports."""
    from types import SimpleNamespace

    from freefall.server.dispatch import SessionBrain

    def reaches(mode, target, private):
        s = SimpleNamespace(mode=mode, target_app=target, private_capture=private)
        return SessionBrain.focus_reaches_keys(SimpleNamespace(executor=SimpleNamespace(s=s)))

    assert reaches("drive", None, False)
    assert reaches("background", "ClickUp", True)
    assert not reaches("background", None, False)
