"""Live `check` sent together with `act` judges a frame taken after the
action, never the screen from before it (upstream #329, #2363)."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from freefall.config import Config
from freefall.decide import Answer
from freefall.live.agent import LiveAgent
from freefall.live.fake import FakeLiveBackend
from freefall.server.session import Session
from freefall.types import Frame

from test_live import jpeg


@pytest.fixture
def check_agent():
    session = Session(Config(provider="fake:scripted", decider="fake"))
    now = [1.0]
    session.clock.now = lambda: now[0]
    verifier = Mock(decide=AsyncMock(return_value=[Answer("check", "predicate", probability=0.9)]))
    yield LiveAgent(session, FakeLiveBackend(), None, verifier), now
    session.tasks.close()


@pytest.mark.parametrize("earlier_action", [False, True])
def test_live_check_waits_for_an_action_sent_with_it(check_agent, earlier_action):
    async def run():
        agent, now = check_agent
        ring = agent.s.ring
        ring.push(Frame(jpeg(16, 16), 16, 16, 0.5))
        if earlier_action:
            agent.last_act_t = 0.4  # a frame after an earlier action is already there
        acted = asyncio.Event()

        async def act(lines, **_):
            await acted.wait()
            return ["press enter (ok)"]

        agent.s.live_act = act
        # One provider message: act, then check. The act holds its lock first.
        action = asyncio.ensure_future(agent.tool_act(["press enter"]))
        await asyncio.sleep(0)
        check = asyncio.ensure_future(agent.tool_check())
        await asyncio.sleep(0.05)
        ring.push(Frame(jpeg(16, 16), 16, 16, 0.9))  # taken while the action runs
        await asyncio.sleep(0.05)
        acted.set()
        assert (await action)["ok"]
        now[0] = 1.2
        after = ring.push(Frame(jpeg(16, 16), 16, 16, 1.2))
        result = await check
        assert result["answer"] == "yes", result
        assert agent.decider.decide.await_args.kwargs["images"] == [after]

    asyncio.run(run())
