"""A press on a text field that already has keyboard focus is not run again
turn after turn.

Seen on the Mac app with the local planner (qwen3-vl:4b-instruct, Background
mode): "Click the design feedback box." became `press #16` on the Design
feedback text area. The client focused it (ax-focus) and acked ok, the
brain's focus check came back known, but the planner only ever saw
"press #16 (ok)" and wrote the same press on five turns running. The repeat
guard never fired: the caret blinking in the focused field kept changing the
screen, which reads as progress. The user's next command was refused as busy.
"""

import asyncio
import re

from freefall.act.executor import ExecResult
from freefall.commands import MUTATING
from freefall.decide.fake import FakeDecider
from freefall.elements import ElementStore
from freefall.types import Frame

from test_brain import DISPLAY, _live

W, H = 1280, 831
FIELD = {"n": 16, "role": "AXTextArea", "title": "Design feedback", "x": 40, "y": 300, "w": 600, "h": 120}
SEND = {"n": 17, "role": "AXButton", "title": "Next", "x": 40, "y": 460, "w": 120, "h": 40}
FOCUSED = {"role": "AXTextArea", "title": "Design feedback"}


def _brain(script, focus=FOCUSED, step_done=0.1, blink=True, **cfg):
    """A live brain with an element table, a client that acks element
    lines, a screen that keeps changing (the caret blinks) and `focus` as the
    client's focus report once a press ran."""
    decider = FakeDecider({"risk": 0, "step_done": step_done})
    brain, provider, backend, _ = _live(script, decider=decider, early_done_threshold=None, **cfg)
    brain.elements = ElementStore()
    brain.elements.receive({"table": "e1", "frame_seq": 1 << 20, "frame": [W, H], "elements": [FIELD, SEND]})
    run = brain.executor.execute
    sent: list[str] = []
    pressed = []

    async def execute(cmd, frame):
        if cmd.verb in MUTATING:
            sent.append(cmd.raw)
        if cmd.verb.startswith("el_"):
            pressed.append(cmd)
            res = ExecResult(cmd, posted_t=brain.clock.now())  # the client focused it (ax-focus) and acked ok
        else:
            res = await run(cmd, frame)
        if not blink:
            return res
        # The caret blinks: a changed frame after every line.
        caret = b"\xff\xd8caret" + bytes([brain.ring.seq % 256])
        brain.ring.push(Frame(caret, W, H, brain.ring.newest().t, display=DISPLAY))
        return res

    brain.executor.execute = execute
    brain.client_focus = lambda: (focus if pressed else None)
    return brain, provider, sent


def _told(provider, i):
    return provider.calls[i]["messages"][1].content


def test_the_same_press_on_a_focused_text_field_is_not_resent_and_ends_saying_it_worked():
    brain, provider, sent = _brain("press #16\n", max_turns=6)
    result = asyncio.run(brain.run("Click the design feedback box."))
    assert sent == ["press #16"], sent  # the press ran once, never again
    # Never done by fiat: stopped, saying the click worked.
    assert result.status == "stuck" and result.turns == 3, (result.status, result.turns, result.error)
    assert result.summary == (
        'Clicked: textarea "Design feedback" has keyboard focus. Stopped because the same click kept being planned.'
    )
    # The planner was told, before its second turn, what the press did.
    told = _told(provider, 1)
    assert 'press #16 ran: the app reports keyboard focus is now in textarea "Design feedback"' in told
    assert 'type #16 "text" types into it' in told
    assert "verified" not in _told(provider, 0) and "keyboard focus is now" not in _told(provider, 0)
    # ... and before its third, that the press was skipped and why.
    told = _told(provider, 2)
    assert 'press #16 already moved keyboard focus to textarea "Design feedback"; it was not sent again' in told
    assert "the same actions" not in told  # not the repeat guard's "did not finish the task"


def test_the_user_is_told_the_click_worked_not_that_nothing_progressed():
    from freefall.server.session import failure_message

    brain, provider, sent = _brain("press #16\n", max_turns=6)
    result = asyncio.run(brain.run("Click the design feedback box."))
    assert failure_message(result) == (
        'Clicked: textarea "Design feedback" has keyboard focus. Stopped because the same click kept being planned.'
    )


def test_on_a_still_screen_the_repeat_guard_does_not_call_the_working_click_no_progress():
    # No caret blink: the repeat guard counts the copies too, but the end
    # still says the click worked.
    brain, provider, sent = _brain("press #16\n", blink=False, max_turns=6)
    result = asyncio.run(brain.run("Click the design feedback box."))
    assert sent == ["press #16"], sent
    assert result.status == "stuck" and result.summary.startswith('Clicked: textarea "Design feedback"')


def test_a_multi_step_request_is_not_done_while_the_typing_is_missing():
    # "click ... and type looks good": the planner keeps writing only the
    # press. Its focus is verified, but the text was never typed: not done.
    brain, provider, sent = _brain("press #16\n", max_turns=6)
    result = asyncio.run(brain.run("Click the design feedback box and type looks good."))
    assert sent == ["press #16"], sent
    assert result.status == "stuck" and result.status != "done"


def test_a_done_after_the_skipped_press_still_goes_through_verification():
    # The press again and done, on a screen where the typing is missing:
    # step_done says no, so it is not done; the press is never sent again.
    scripts = ["press #16\n", 'press #16\ndone "typed looks good"\n']
    brain, provider, sent = _brain(scripts, step_done=0.1, max_turns=6)
    result = asyncio.run(brain.run("Click the design feedback box and type looks good."))
    assert sent == ["press #16"], sent
    assert result.status != "done", (result.status, result.summary)
    assert result.status == "stuck" and result.summary.startswith("Clicked:")


def test_a_verified_done_after_the_focus_ends_as_done():
    scripts = ["press #16\n", 'done "clicked the design feedback box"\n']
    brain, provider, sent = _brain(scripts, step_done=0.9, max_turns=6)
    result = asyncio.run(brain.run("Click the design feedback box."))
    assert sent == ["press #16"], sent
    assert result.status == "done" and result.summary == "clicked the design feedback box"


def test_the_next_step_after_the_focus_still_runs():
    # Told the field has focus, the planner repeats the press and types: the
    # press is skipped, the typing runs.
    scripts = ["press #16\n", 'press #16\ntype "looks good"\n', 'done "typed"\n']
    brain, provider, sent = _brain(scripts, step_done=0.9, max_turns=4)
    result = asyncio.run(brain.run("Write looks good in the design feedback box."))
    assert sent == ["press #16", 'type "looks good"'], sent
    assert result.status == "done" and result.summary == "typed"
    told = _told(provider, 2)
    assert 'press #16 (skipped: press #16 already moved keyboard focus to textarea "Design feedback"' in told


def test_a_press_after_focus_moved_away_runs_again():
    # Tab moves focus on; pressing the field again is a real action.
    scripts = ["press #16\n", "press tab\npress #16\n", 'done "x"\n']
    brain, provider, sent = _brain(scripts, step_done=0.9, max_turns=4)
    result = asyncio.run(brain.run("Click the design feedback box."))
    assert sent == ["press #16", "press tab", "press #16"], sent
    assert result.status == "done"


def test_no_matching_focus_report_means_no_skip():
    # The client reports focus somewhere else (or nothing): the press is
    # not known to have landed, so it is neither announced nor skipped.
    for focus in (None, {"role": "AXButton", "title": "Next"}, {"role": "AXTextArea", "title": ""}):
        brain, provider, sent = _brain("press #16\n", focus=focus, max_turns=3)
        result = asyncio.run(brain.run("Click the design feedback box."))
        assert sent == ["press #16"] * 3, (focus, sent)
        assert result.status == "max_turns"
        assert not any("keyboard focus is now" in c["messages"][1].content for c in provider.calls)


def test_a_repeated_button_press_that_changes_the_screen_still_runs():
    # Pressing a button again (a counter's "+", a wizard's Next) is not a
    # focus press: the field guard leaves it alone.
    brain, provider, sent = _brain("press #17\n", focus={"role": "AXButton", "title": "Next"}, max_turns=4)
    result = asyncio.run(brain.run("Go through the wizard."))
    assert sent == ["press #17"] * 4 and result.status == "max_turns"


def test_pressing_tab_again_is_never_a_focus_repeat():
    brain, provider, sent = _brain(["press #16\n", "press tab\n"], max_turns=4)
    result = asyncio.run(brain.run("press tab three times"))
    assert sent == ["press #16", "press tab", "press tab", "press tab"], sent
    assert result.status == "max_turns"


# ------------------------------------------------ through the server, with the client's focus reports
def test_the_server_session_stops_a_focused_field_press_after_one_repeat(monkeypatch, capsys):
    from test_gate_round3 import STATE, lag, run
    from test_server import send

    lag(monkeypatch)
    field = {**FIELD, "x": 4, "y": 30, "w": 80, "h": 20}  # inside the test client's 128x96 frame

    async def focus_lands(ws, c, ran):
        # The client focused the text area (ax-focus) and reports it.
        await asyncio.sleep(0.05)
        await send(ws, "client.state", **STATE, ax_focus=dict(FOCUSED, after_cmd=c["cmd_id"]))

    ran, asked = run(monkeypatch, [field], ["press #16\n"], on_cmd=focus_lands, step_done=0.0, delay_s=0.05)
    # Before: the press ran on two turns and the third copy ended the task
    # as stuck ("the same actions kept repeating"); with a screen that kept
    # changing, on every turn.
    assert ran == ["press #16"] and asked == []
    err = capsys.readouterr().err
    assert "the same actions kept repeating" not in err
    assert "Clicked: textarea" in err and "Stopped because the same click kept being planned." in err
