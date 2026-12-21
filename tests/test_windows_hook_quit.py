"""Windows input monitor: a WM_QUIT nobody asked for must stop the run.

The hook thread's message loop also ends when something else posts WM_QUIT to
it. The hooks are removed either way, so an unrequested quit has to trip the
kill switch; otherwise the run continues without the Esc-twice listener
(upstream #323). Runs on every platform with the Win32 API faked.
"""

from __future__ import annotations

import ctypes
import sys
import threading
from types import SimpleNamespace

import pytest


@pytest.fixture
def win(monkeypatch):
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 0, raising=False)
    monkeypatch.delitem(sys.modules, "freefall.act.interrupt_win", raising=False)
    import freefall.act.interrupt_win as interrupt_win

    yield interrupt_win
    sys.modules.pop("freefall.act.interrupt_win", None)


@pytest.mark.parametrize("requested", [False, True], ids=["unexpected-quit", "normal-stop"])
def test_hook_message_loop_exit(monkeypatch, win, requested):
    from freefall.act.interrupt import UserInputMonitor
    from freefall.safety.killswitch import KillSwitch

    quit_message = threading.Event()
    removed = []

    def get_message(*_):
        if not quit_message.wait(5):
            raise TimeoutError("missing fake WM_QUIT")
        return 0

    def post_message(thread_id, message, *_):
        assert (thread_id, message) == (42, win.WM_QUIT)
        quit_message.set()
        return True

    user32 = SimpleNamespace(
        PeekMessageW=lambda *_: 0,
        SetWindowsHookExW=lambda kind, *_: kind,
        UnhookWindowsHookEx=removed.append,
        CallNextHookEx=lambda *_: 0,
        GetMessageW=get_message,
        PostThreadMessageW=post_message,
    )
    kernel32 = SimpleNamespace(GetModuleHandleW=lambda _: 1, GetCurrentThreadId=lambda: 42)
    monkeypatch.setattr(win, "_api", lambda: (user32, kernel32))
    monkeypatch.setattr(sys, "platform", "win32")

    ks = KillSwitch()
    mon = UserInputMonitor(ks).start()
    try:
        assert mon.error is None
        if requested:
            mon.stop()
        else:
            quit_message.set()
        mon._thread.join(timeout=2)
        assert not mon._thread.is_alive()
        assert sorted(removed) == [win.WH_KEYBOARD_LL, win.WH_MOUSE_LL]
        if requested:
            assert mon.error is None
            assert not ks.stopped
        else:
            assert ks.stopped
            assert ks.reason == mon.error
            assert "stopped unexpectedly" in mon.error
    finally:
        quit_message.set()
        mon.stop()
