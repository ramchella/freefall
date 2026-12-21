"""Text typed into a field is never blindly typed again in the same task.

Seen on the Mac app (Drive mode, local planner qwen3-vl:4b-instruct, Chrome
for Testing): after "Click the design feedback box", the spoken "Type: The
blue layout is easier to read." ran `type #16 "the blue is easier to read"`
against element table e1 (acked ok via ax-value), and a later planner turn
wrote the same line against table e2, which ran too. The field ended
"the blue is easier to readthe blue is easier to read". The repeat guard
missed it: the caret blinking in the field kept changing the screen, and the
table (so the line's #N) is read anew every turn.
"""

import asyncio

from freefall.act.executor import ExecResult
from freefall.commands import MUTATING
from freefall.decide.fake import FakeDecider
from freefall.elements import ElementStore
from freefall.types import Frame

from test_brain import DISPLAY, _live

W, H = 1280, 831
TEXT = "the blue is easier to read"
FIELD = {"n": 16, "role": "AXTextArea", "title": "Design feedback", "x": 40, "y": 300, "w": 600, "h": 120}
OTHER = {"n": 17, "role": "AXTextField", "title": "Confirm", "x": 40, "y": 460, "w": 600, "h": 30}
NEXT = {"n": 18, "role": "AXButton", "title": "Next", "x": 40, "y": 520, "w": 120, "h": 40}


def _brain(script, *, field_after=None, step_done=0.1, **cfg):
    """A live brain whose client acks element lines and, after each typing,
    pushes a new element table (e2, e3, ...) where the typed field shows
    `field_after(old_value, text)` as its value (None: no value read). The
    screen keeps changing (the caret blinks)."""
    decider = FakeDecider({"risk": 0, "step_done": step_done})
    brain, provider, _, _ = _live(script, decider=decider, early_done_threshold=None, **cfg)
    brain.elements = ElementStore()
    fields = {16: dict(FIELD), 17: dict(OTHER)}
    tables = [0]

    def push():
        tables[0] += 1
        els = [*fields.values(), NEXT]
        brain.elements.receive({"table": f"e{tables[0]}", "frame_seq": 1 << 20, "frame": [W, H], "elements": els})

    push()
    run = brain.executor.execute
    sent: list[str] = []
    focus = [16]

    async def execute(cmd, frame):
        if cmd.verb in MUTATING:
            sent.append(cmd.raw)
        if cmd.verb.startswith("el_"):
            focus[0] = cmd.args["el"]
            res = ExecResult(cmd, posted_t=brain.clock.now())  # acked ok via ax-value
        else:
            res = await run(cmd, frame)
        if cmd.verb in ("type", "el_type"):
            f = fields[focus[0]]
            value = (field_after or (lambda old, t: old + t))(f.get("value", ""), cmd.args["text"])
            f.pop("value", None)
            if value is not None:
                f["value"] = value
            f["h"] += 4  # the text area grows with its text
            push()
        caret = b"\xff\xd8caret" + bytes([brain.ring.seq % 256])
        brain.ring.push(Frame(caret, W, H, brain.ring.newest().t, display=DISPLAY))
        return res

    brain.executor.execute = execute
    return brain, provider, sent, fields


def test_the_same_text_typed_again_against_a_new_table_is_skipped_and_the_task_ends():
    line = f'type #16 "{TEXT}"\n'
    brain, provider, sent, fields = _brain(line, max_turns=6)
    result = asyncio.run(brain.run("Type: The blue layout is easier to read."))
    assert sent == [line.strip()], sent  # typed once, never again
    assert fields[16]["value"] == TEXT
    # Not done by fiat: told once, then stopped truthfully when planned again.
    assert result.status == "stuck" and result.turns == 3, (result.status, result.turns, result.error)
    assert result.summary.startswith("Typed: ")
    assert 'the text is already in textarea "Design feedback"' in result.summary
    assert TEXT not in result.summary  # typed text stays out of the summary, as out of a stuck error
    assert any("the field now contains it" in c for c in brain.confirmed), brain.confirmed


def test_the_planner_is_told_when_it_repeats_the_typing_with_other_lines():
    scripts = [f'type #16 "{TEXT}"\n', f'type #16 "{TEXT}"\npress #18\n', 'done "sent"\n']
    brain, provider, sent, fields = _brain(scripts, step_done=0.9, max_turns=4)
    result = asyncio.run(brain.run("Type the blue is easier to read and press Next"))
    assert sent == [f'type #16 "{TEXT}"', "press #18"], sent
    assert fields[16]["value"] == TEXT
    assert result.status == "done" and result.summary == "sent"
    told = provider.calls[2]["messages"][1].content
    assert f'Already typed "{TEXT}" into textarea "Design feedback"; the field now contains it' in told


def test_a_renumbered_moved_field_is_still_the_same_field():
    # The next table numbers the text area #19 and it sits a few pixels lower.
    brain, provider, sent, fields = _brain([f'type #16 "{TEXT}"\n', f'type #19 "{TEXT}"\n'], max_turns=4)
    moved = dict(FIELD, n=19, y=306, value=TEXT)
    run = brain.executor.execute

    async def execute(cmd, frame):
        res = await run(cmd, frame)
        if cmd.verb == "el_type" and len(sent) == 1:
            brain.elements.receive(
                {"table": "e9", "frame_seq": 1 << 20, "frame": [W, H], "elements": [moved, OTHER, NEXT]}
            )
        return res

    brain.executor.execute = execute
    result = asyncio.run(brain.run("Type: The blue layout is easier to read."))
    assert sent == [f'type #16 "{TEXT}"'], sent
    assert result.status == "stuck" and result.summary.startswith("Typed: "), (result.status, result.error)


def test_a_plain_type_into_the_focused_field_is_not_repeated():
    scripts = [f'press #16\ntype "{TEXT}"\n', f'type "{TEXT}"\n']
    brain, provider, sent, fields = _brain(scripts, max_turns=4)
    result = asyncio.run(brain.run("Type: The blue layout is easier to read."))
    assert sent == ["press #16", f'type "{TEXT}"'], sent  # typed once, never again
    assert fields[16]["value"] == TEXT
    # Told once ("already there"); when the plan then loses where a plain `type` lands,
    # the repeat is refused instead of typed blind, and the task stops saying so.
    assert result.status == "stuck", (result.status, result.error)
    assert result.summary.startswith("Typed: ") or "type it twice" in (result.error or "")


def test_an_unreadable_field_refuses_the_repeat_and_ends_the_task():
    scripts = [f'type #16 "{TEXT}"\n', f'type #16 "{TEXT}"\npress #18\n']
    brain, provider, sent, fields = _brain(scripts, field_after=lambda old, t: None, max_turns=4)
    result = asyncio.run(brain.run("Type: The blue layout is easier to read."))
    assert sent == [f'type #16 "{TEXT}"'], sent  # not retyped, and nothing after it ran
    assert result.status == "stuck" and result.turns == 2, (result.status, result.turns)
    assert "could not be read" in result.error and 'textarea "Design feedback"' in result.error
    assert TEXT not in result.error


def test_a_field_that_no_longer_holds_the_text_is_typed_again():
    # The app cleared the field (or replaced the text): typing it again is
    # what the task needs.
    brain, provider, sent, fields = _brain(
        [f'type #16 "{TEXT}"\n', f'type #16 "{TEXT}"\n', 'done "x"\n'],
        field_after=lambda old, t: "something else" if not old else old + t,
        step_done=0.9,
        max_turns=4,
    )
    result = asyncio.run(brain.run("Type: The blue layout is easier to read."))
    assert sent == [f'type #16 "{TEXT}"'] * 2, sent


def test_different_text_or_another_field_still_runs():
    scripts = [f'type #16 "{TEXT}"\n', 'type #16 " Also bigger."\n', f'type #17 "{TEXT}"\n', 'done "x"\n']
    brain, provider, sent, fields = _brain(scripts, step_done=0.9, max_turns=5)
    result = asyncio.run(brain.run("Fill in the feedback and confirm it"))
    assert sent == [f'type #16 "{TEXT}"', 'type #16 " Also bigger."', f'type #17 "{TEXT}"'], sent
    assert fields[16]["value"] == TEXT + " Also bigger." and fields[17]["value"] == TEXT
    assert result.status == "done"


def test_the_user_asking_for_the_same_text_twice_gets_it_twice():
    scripts = ['type #16 "hello"\n', 'type #16 "hello"\n', 'done "x"\n']
    brain, provider, sent, fields = _brain(scripts, step_done=0.9, max_turns=4)
    result = asyncio.run(brain.run("type hello twice in the design feedback box"))
    assert sent == ['type #16 "hello"'] * 2, sent
    assert fields[16]["value"] == "hellohello"
    assert result.status == "done"


def test_the_same_text_is_not_retyped_blind_when_the_target_becomes_unknown():
    """Review follow-up: after a skip the plan's focus can be gone; a plain `type`
    with an unknown target and text already typed in this task is refused."""
    scripts = [f'press #16\ntype "{TEXT}"\n', f'type "{TEXT}"\n', f'type "{TEXT}"\n', f'type "{TEXT}"\n']
    brain, provider, sent, fields = _brain(scripts, max_turns=5)
    asyncio.run(brain.run("Type: The blue layout is easier to read."))
    assert sent.count(f'type "{TEXT}"') == 1, sent
    assert fields[16]["value"] == TEXT


def test_the_same_text_after_tab_goes_into_the_next_field():
    """Pre-build review: an email and its confirmation (type, Tab, type) are two fields."""
    brain, provider, sent, fields = _brain(['press #16\ntype "a@b.com"\npress tab\ntype "a@b.com"\n'], max_turns=1)
    asyncio.run(brain.run("Fill in the email and confirm it"))
    assert sent.count('type "a@b.com"') == 2, sent
