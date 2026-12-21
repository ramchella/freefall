"""A prompt is drawn on the terminal, not into a redirected stdout (upstream #1435).

With `freefall run --live > log` the `[y/N]` and "Type 'live'" prompts went
into the log: the person at the terminal saw nothing to answer, and the
confirmation ran out its deadline. A prompt now goes to stdout when it is a
terminal, else to stderr when that is one, else to stdout.
"""

from __future__ import annotations

import io
import os
import select
import subprocess
import sys
import time
from pathlib import Path

import pytest

from freefall.safety import terminal

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="pseudo-terminals are POSIX")
SRC = str(Path(__file__).resolve().parents[1] / "src")


def test_a_prompt_with_no_terminal_still_goes_to_stdout(monkeypatch):
    log = io.StringIO()
    monkeypatch.setattr(sys, "stdin", io.StringIO("y\n"))
    monkeypatch.setattr(sys, "stdout", log)
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    assert terminal.ask_line("[y/N] ") == "y"
    assert "[y/N] " in log.getvalue()


def test_the_prompt_choice_never_raises_on_a_stream_without_isatty(monkeypatch):
    class Bare:
        def write(self, text: str) -> int:
            return len(text)

        def flush(self) -> None:
            return None

    bare = Bare()
    monkeypatch.setattr(sys, "stdout", bare)
    monkeypatch.setattr(sys, "stderr", bare)
    assert terminal.prompt_stream() is bare


@posix_only
@pytest.mark.parametrize("timeout", [None, 5.0])
def test_a_prompt_does_not_go_into_a_redirected_stdout(timeout):
    """stdout is a pipe, the terminal is on stdin and stderr: the question
    reaches the terminal, not the pipe, with and without a deadline."""
    in_master, in_slave = os.openpty()
    err_master, err_slave = os.openpty()
    out_read, out_write = os.pipe()
    script = f"import sys\nfrom freefall.safety import terminal\nprint(terminal.ask_line('q? ', {timeout!r}))\n"
    child = subprocess.Popen(
        [sys.executable, "-c", script],
        stdin=in_slave,
        stdout=out_write,
        stderr=err_slave,
        close_fds=True,
        env={**os.environ, "PYTHONPATH": SRC},
    )
    os.close(in_slave)
    os.close(err_slave)
    os.close(out_write)
    seen = b""
    try:
        deadline = time.monotonic() + 10
        while b"q? " not in seen and time.monotonic() < deadline:
            if select.select([err_master], [], [], 0.1)[0]:
                seen += os.read(err_master, 1024)
        os.write(in_master, b"y\n")
        child.wait(timeout=20)
        with os.fdopen(out_read, "rb") as pipe:
            out = pipe.read()
    finally:
        os.close(in_master)
        os.close(err_master)
    assert b"q? " in seen, "the prompt never reached the terminal"
    assert out.strip() == b"y" and b"q? " not in out, out
