"""A client's held report (client.state `held`) lists a held mouse button as
mouse_<button> after the keys. Copied raw into the brain's held keys, it made
release_all raise KeyError('mouse_left') at the end of a run (upstream #2582)."""

import asyncio

from freefall.act.events import HeldState, release_all, sync_held
from freefall.act.keys import KEY_CODES

from test_server import client


def test_a_reported_mouse_button_is_a_button_not_a_key():
    held = sync_held(HeldState(), ["shift", "mouse_left"])
    assert held.keys == ["shift"] and held.button == "left"
    evs = release_all(held)
    assert [(e.kind, e.key or e.button) for e in evs] == [("mouse_up", "left"), ("key_up", "shift")]


def test_aliases_are_canonical_and_unknown_names_are_dropped():
    held = sync_held(HeldState(), ["ctrl", "s", "hyper", "mouse_extra"])
    assert held.keys == ["control", "s"] and held.button is None
    assert [(e.key, e.keycode) for e in release_all(held)] == [("s", KEY_CODES["s"]), ("control", KEY_CODES["control"])]


def test_a_report_without_a_button_keeps_the_tracked_one():
    held = sync_held(HeldState(keys=["shift"], button="left"), [])
    assert held.keys == [] and held.button == "left"


def test_a_session_brain_built_while_a_drag_is_held_releases_without_error():
    async def run():
        async with client("background", confirmations=False) as (_ws, session):
            session.state["held"] = ["shift", "mouse_left"]
            brain = session.brain()
            evs = brain.executor.release_all()
            assert {(e.kind, e.key or e.button) for e in evs} >= {("mouse_up", "left"), ("key_up", "shift")}

    asyncio.run(run())
