"""A planner whose replies hold no line to run (prose only, or every line
rejected by the parser) ran nothing, like the refused lines of public #1226,
but was never counted: the run used every turn and ended as max_turns
(upstream #2030). Such a turn now counts toward the same streak, and the run
stops as stuck after REFUSED_TURNS_LIMIT turns in a row. A turn of only say
or wait lines stays neutral.

No model or OS input: the real Brain with a fake planner and the dry-run backend.
"""

import asyncio

import pytest
from test_brain import make

from freefall.brain import RunResult
from freefall.brain.loop import REFUSED_TURNS_LIMIT, UNREAD_STUCK
from freefall.server.session import failure_message

PROSE = "The page is still loading, so I will look again.\n"
REJECTED = 'type "' + "x" * 2001 + '"\npress return\n'  # over the length limit: rejected, the rest skipped


@pytest.mark.parametrize("reply", [PROSE, REJECTED])
def test_replies_with_no_line_to_run_stop_as_stuck(reply):
    brain, provider, backend, _ = make(reply, max_turns=8)
    result = asyncio.run(brain.run("search for shoes"))
    assert result.status == "stuck" and len(provider.calls) == REFUSED_TURNS_LIMIT < 8
    assert result.error.startswith(UNREAD_STUCK)
    assert backend.posted == []
    message = failure_message(result)
    assert "no line Freefall could run" in message and "x" * 20 not in message


def test_a_turn_with_a_line_resets_the_count():
    script = [PROSE, PROSE, "click 10 10\n", PROSE, PROSE, 'done "ok"\n']
    brain, provider, _, _ = make(script, max_turns=8)
    result = asyncio.run(brain.run("search for shoes"))
    assert result.status == "done" and len(provider.calls) == 6


def test_say_only_turns_stay_neutral():
    brain, provider, _, _ = make('say "still looking"\n', max_turns=5)
    result = asyncio.run(brain.run("search for shoes"))
    assert result.status != "stuck"


def test_failure_message_for_mixed_turns():
    from freefall.brain.loop import MIXED_STUCK

    text = failure_message(RunResult("stuck", error=f"{MIXED_STUCK} in 3 turns in a row, so nothing ran"))
    assert "refused or could not be read" in text
