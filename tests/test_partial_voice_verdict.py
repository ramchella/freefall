"""A step_done verdict on a partial voice request does not end the run once
the final transcript extends that request (upstream #950).

CLI voice mode starts the task from a partial transcript. If the final one
arrives while step_done is judging the partial ("find the travel folder"),
a high score said nothing about the rest ("... and open the newest file"),
yet it ended the run before the planner saw the full request.

No model or OS input: the real Brain with a fake planner and decider.
"""

import asyncio

from freefall.decide.fake import FakeDecider
from test_brain import _clicks, _live, _screen_moves_after_each_action

PARTIAL = "Find the travel folder"
FINAL = "Find the travel folder and open the newest file"


def _finish_speaking_during_first_check(scripts, **cfg):
    holder = {}

    class VoiceDecider(FakeDecider):
        checks = 0

        async def decide(self, questions, **kwargs):
            if questions[0].name == "step_done":
                VoiceDecider.checks += 1
                if VoiceDecider.checks == 1:
                    holder["brain"].add_utterance(FINAL)  # the user finished speaking
            return await super().decide(questions, **kwargs)

    brain, provider, backend, _ = _live(scripts, decider=VoiceDecider({"risk": 0, "step_done": 0.95}), **cfg)
    holder["brain"] = brain
    _screen_moves_after_each_action(brain)
    brain.task_from_partial = True
    result = asyncio.run(brain.run(PARTIAL))
    return brain, provider, result, backend


def test_an_early_verdict_on_the_partial_request_is_not_taken():
    scripts = ["click 100 100\n", "click 200 200\n", 'done "opened"\n']
    brain, provider, result, backend = _finish_speaking_during_first_check(scripts)
    assert brain.task == FINAL
    # The check on the partial request did not end the run: the planner's
    # second turn ran (a check on the full request may end it after that).
    assert result.status == "done" and _clicks(backend) == 2
    assert "full request" in "".join(m.content for m in provider.calls[1]["messages"] if isinstance(m.content, str))


def test_a_done_verdict_on_the_partial_request_is_not_taken():
    scripts = ['click 100 100\ndone "found it"\n', 'click 200 200\ndone "opened"\n']
    brain, provider, result, _ = _finish_speaking_during_first_check(scripts, early_done_threshold=None)
    assert result.status == "done" and len(provider.calls) == 2
    assert result.summary == "opened"
