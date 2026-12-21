"""Pointer lane: the move threshold must compare against the last sent point.

A step smaller than MOVE_MIN_PX is dropped on purpose, but the pointer only
moves when a `move` line is sent. Remembering a dropped step as the new
reference makes every later small step look small too, so slow motion never
reaches the target.
"""

import pytest

from freefall.point.gestures import Gesture, Lane
from freefall.point.wire import Rect


def test_small_moves_accumulate_instead_of_being_lost():
    lane = Lane(Rect(0, 0, 300, 200))
    sent = []
    for i in range(11):  # eleven 2-px steps: 20 px of real motion
        sent += lane.lines(Gesture("move", i * 2 / 300, 0.5))
    assert sent == ["move 0 100", "move 4 100", "move 8 100", "move 12 100", "move 16 100", "move 20 100"]
    assert lane.cursor == (20, 100)


def test_jitter_around_the_last_sent_point_is_still_dropped():
    lane = Lane(Rect(0, 0, 300, 200))
    assert lane.lines(Gesture("move", 0.5, 0.5)) == ["move 150 100"]
    assert lane.lines(Gesture("move", 0.5033, 0.5)) == []  # 1 px
    assert lane.lines(Gesture("move", 0.5, 0.5)) == []  # back to the sent point
    assert lane.cursor == (150, 100)


def test_a_move_back_after_a_click_or_scroll_is_sent():
    # The pointer is where the last click, double, right click or scroll
    # went, so moving back to the previous point is a real move (#298).
    for kind in ("click", "double", "right", "scroll"):
        lane = Lane(Rect(0, 0, 300, 200))
        assert lane.lines(Gesture("move", 0, 0.5)) == ["move 0 100"]
        assert lane.lines(Gesture(kind, 0.5, 0.5, ticks=1 if kind == "scroll" else 0))
        assert lane.lines(Gesture("move", 0, 0.5)) == ["move 0 100"], kind


@pytest.mark.parametrize("kind", ["click", "double", "right", "scroll"])
def test_a_move_back_after_a_press_or_scroll_is_sent(kind):
    # Upstream #452, #1865, #2299: a click, double, right click or scroll puts
    # the pointer at its point, so a move back is measured from there.
    lane = Lane(Rect(0, 0, 300, 200))
    assert lane.lines(Gesture("move", 0, 0.5)) == ["move 0 100"]
    assert lane.lines(Gesture(kind, 0.5, 0.5, ticks=1))
    assert lane.cursor == (150, 100)
    assert lane.lines(Gesture("move", 0, 0.5)) == ["move 0 100"]
