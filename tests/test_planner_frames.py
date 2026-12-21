"""The planner, its element table and its screen-change watcher must all
start from the frame the planner is shown (upstream #781)."""

import asyncio

from freefall.decide.fake import FakeDecider
from freefall.elements import ElementStore, ElementTable
from freefall.types import Frame
from test_brain import DISPLAY, make

W, H = 1280, 831
DIALOG = [440, 300, 400, 200]  # a third of the window's middle: never a small change


def _brain(script, **cfg):
    decider = FakeDecider({"risk": 0, "step_done": 0.9, "needs_replan": 0.9})
    brain, provider, backend, _ = make(script, decider=decider, **cfg)
    store = brain.elements = ElementStore()
    store.put(ElementTable("t1", 1, W, H, {}))
    images: list[list[bytes]] = []
    stream = provider.stream

    def record(messages, **kw):
        images.append([f.jpeg for f in kw["images"]])
        return stream(messages, **kw)

    provider.stream = record
    return brain, provider, decider, store, images


def _during_first_wait(brain, store, update):
    """Run `update` while the first turn waits for the frame's table."""
    wait = store.wait_for

    async def wait_for(seq, w, h, **kw):
        if seq == 1:
            update()
        return await wait(seq, w, h, **kw)

    store.wait_for = wait_for


def _push(brain, seq, jpeg, rect=DIALOG):
    f = Frame(jpeg, W, H, brain.clock.now(), display=DISPLAY, changed=True)
    f.meta.update(changed_rect=rect)
    brain.ring.push(f, seq=seq)


def test_a_frame_and_its_table_that_arrive_during_the_wait_are_planned_on_together():
    # Before: the planner saw frame 1 with the table read for frame 2, so the
    # element places it read did not match the picture.
    brain, provider, _, store, images = _brain('done "ok"\n', max_turns=1, verify_done=False)

    def update():
        _push(brain, 2, b"\xff\xd8two")
        store.put(ElementTable("t2", 2, W, H, {}))

    _during_first_wait(brain, store, update)
    asyncio.run(brain.run("test"))
    assert images[0][-1] == b"\xff\xd8two"
    assert brain.table.frame_seq == 2


def test_a_frame_without_its_table_yet_keeps_the_shown_pair():
    brain, provider, _, store, images = _brain('done "ok"\n', max_turns=1, verify_done=False)
    _during_first_wait(brain, store, lambda: _push(brain, 2, b"\xff\xd8two"))
    asyncio.run(brain.run("test"))
    assert images[0][-1] == b"\xff\xd8jpeg"
    assert brain.table.frame_seq == 1


def test_a_change_after_the_shown_frame_and_before_the_request_is_checked():
    # A dialog drawn while the planner's request was being built: the plan
    # was made on the frame before it, so the watcher asks about it. Before,
    # it took the dialog frame as its starting point and never looked.
    brain, provider, decider, store, images = _brain(
        ['wait 50\nwait 50\nwait 50\ndone "ok"\n'], max_turns=1, verify_done=False, replan_check=True, delay=0.1
    )
    _during_first_wait(brain, store, lambda: _push(brain, 2, b"\xff\xd8dialog"))
    asyncio.run(brain.run("test"))
    assert images[0][-1] == b"\xff\xd8jpeg"  # no table for frame 2 yet: frame 1 is planned on
    asked = [c for c in decider.calls if "needs_replan" in c["questions"]]
    assert asked and asked[0]["images"] == 1
    assert brain.interrupted.is_set() or any("changed unexpectedly" in f for f in brain.feedback)
