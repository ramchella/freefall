"""A takeover while a line waits for the gate discards it (upstream #327).

Adapted from upstream PR #327's tests. This fork keeps a timing record for a
skipped line (marked `skipped`), so those shape checks are left out."""

import asyncio

import pytest
from test_brain import make

from freefall.decide.fake import FakeDecider
from freefall.types import Frame


@pytest.mark.parametrize(("action", "risk"), [("click 1 1", 0), ('type "sample"', 4)])
def test_takeover_discards_the_pending_action_and_replans(action, risk):
    async def run():
        checking, resume = asyncio.Event(), asyncio.Event()
        prompts = []

        class Delayed(FakeDecider):
            async def decide(self, questions, **kwargs):
                if questions[0].name == "risk":
                    checking.set()
                    await resume.wait()
                return await super().decide(questions, **kwargs)

        async def confirm(cmd, verdict):
            prompts.append(cmd.verb)
            return True

        scripts = [f'{action}\npress tab\ndone "old"\n', 'done "fresh"\n']
        brain, provider, backend, _ = make(
            scripts, decider=Delayed({"risk": risk, "step_done": 0.99}), dry_run=False, app_response_timeout_s=0.01
        )
        brain.gate.live = True
        brain.gate.confirm = confirm
        provider.chunk = 1000  # all lines queued together
        job = asyncio.create_task(brain.run("fill the field"))
        await asyncio.wait_for(checking.wait(), 1)
        brain.interrupt("user mouse_down")
        frame = brain.ring.newest()
        brain.ring.push(Frame(b"new", frame.width, frame.height, brain.clock.now(), display=frame.display))
        resume.set()
        result = await asyncio.wait_for(job, 2)
        # No prompt for the obsolete line, nothing posted, and no early "done"
        # from the lines skipped after the takeover: the planner runs again.
        assert prompts == [] and backend.posted == []
        assert result.status == "done" and result.summary == "fresh"
        assert all(t.extra.get("skipped") for t in result.timings if t.command != 'done "fresh"')

    asyncio.run(run())


@pytest.mark.parametrize("verify_done", [False, True])
def test_takeover_during_done_check_replans(verify_done):
    async def run():
        brain, provider, backend, _ = make(['done "old"\n', 'done "fresh"\n'], verify_done=verify_done)
        finalize = brain.gate.finalize

        async def interrupted(cmd, verdict):
            result = await finalize(cmd, verdict)
            if cmd.verb == "done" and cmd.args["text"] == "old":
                brain.interrupt("user mouse_down")
                frame = brain.ring.newest()
                brain.ring.push(Frame(b"new", frame.width, frame.height, brain.clock.now(), display=frame.display))
            return result

        brain.gate.finalize = interrupted
        result = await asyncio.wait_for(brain.run("check the result"), 2)
        assert (result.status, result.summary) == ("done", "fresh")
        assert len(provider.calls) == 2 and not backend.posted

    asyncio.run(run())


@pytest.mark.parametrize("when", ["started", "assessment", "finished"])
def test_interrupted_client_batch_stops_without_acting(when):
    from freefall.config import Config
    from freefall.server.session import Session

    async def run():
        session = Session(Config(provider="fake", decider="fake"))
        session.ring.push(Frame(b"test", 80, 60, 0))

        async def emit(kind, **fields):
            if kind == "computer.safety.started" and when == "started":
                brain.interrupt("user input")
            if kind == "computer.safety.finished" and when == "finished":
                brain.interrupt("needs_replan")

        session.emit = emit
        brain = session.brain()
        assess = brain.gate.assess

        async def interrupted(*args, **kwargs):
            verdict = await assess(*args, **kwargs)
            brain.interrupt("needs_replan")
            return verdict

        if when == "assessment":
            brain.gate.assess = interrupted
        # Before the fix the batch raised IndexError reading a timing the
        # skipped first line never recorded.
        await brain.raw(["click 1 1", "press tab"])
        assert brain.executor.backend.posted == []
        assert not brain.killswitch.stopped

    asyncio.run(run())
