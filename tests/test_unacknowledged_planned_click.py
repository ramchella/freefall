"""A planned click the app never acknowledged ends the run saying it may have run.

The `act` path already reports that (Session.call), but the planner's own
dispatch is a separate path: SessionBrain._dispatch saw the error as any other
and stopped the run with "command failed or denied", which reads as "nothing
happened" and invites the planner, or the user, to repeat a click that may
already have landed.
"""

import asyncio
from unittest.mock import AsyncMock

import pytest

from freefall.config import Config
from freefall.providers.fake import FakeProvider
from freefall.server.session import Session
from freefall.types import Frame


def make(script, mode="drive"):
    s = Session(Config(provider="fake", decider="fake"), ws=object())
    s.emit = AsyncMock()
    s.modes = {"dry-run", "background", "drive"}
    s.mode = mode
    s.consent = True
    s.ring.push(Frame(b"\xff\xd8jpeg", 64, 40, s.clock.now()))
    sent = []

    async def request(cmd_id, kind, timeout, **kwargs):
        sent.append((cmd_id, kind, kwargs))
        return None  # the app never answers

    s.request = request
    return s, s.brain(model=FakeProvider(script=script)), sent


def test_a_planned_click_that_is_never_acknowledged_stops_the_run_saying_it_may_have_run():
    script = 'click 10 10\nclick 20 20\ndone "x"\n'
    s, brain, sent = make(script)
    result = asyncio.run(brain.run("click it"))

    commands = [entry for entry in sent if entry[1] == "computer.commands"]
    assert len(commands) == 1, [entry[1] for entry in sent]
    assert "may have run" in result.summary, result.summary
    assert "failed or denied" not in result.summary, result.summary

