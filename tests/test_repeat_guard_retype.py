"""The repeat guard and a retype that changes the screen (upstream #1313).

A field that appends shows new text after every identical `type`, so a
changed screen is no sign of progress for a turn that types: the same typing
turn three times running stops as stuck. Scrolls and Next clicks that keep
changing the screen stay exempt.
"""

import asyncio

import pytest

from freefall.decide.fake import FakeDecider
from test_brain import _clicks, _live, _screen_moves_after_each_action

# step_done has no opinion: a fixed 0.5.
NO_OPINION = FakeDecider({"risk": 0})


def _typed(backend):
    return [e.text for e in backend.posted if e.kind == "unicode"]


@pytest.mark.parametrize("script", ['type "hello"\n', 'write "hello"\n', 'click 400 300\ntype "hello"\n'])
def test_retyping_into_a_field_that_appends_stops_as_stuck(script):
    brain, provider, backend, _ = _live(script, decider=NO_OPINION, max_turns=6)
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("write hello in the note"))
    assert result.status == "stuck" and result.turns == 3 and len(provider.calls) == 3
    assert _typed(backend) == ["hello", "hello"]  # the third copy never ran
    assert "exactly the same actions" in provider.calls[2]["messages"][1].content


@pytest.mark.parametrize("line", ["scroll 640 400 0 500", "click 900 700"])
def test_scrolls_and_next_clicks_that_change_the_screen_keep_running(line):
    brain, provider, backend, _ = _live(line + "\n", decider=NO_OPINION, max_turns=5)
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("finish the setup wizard"))
    assert result.status == "max_turns" and result.turns == 5
    assert _typed(backend) == []
    if line.startswith("click"):
        assert _clicks(backend) == 5
