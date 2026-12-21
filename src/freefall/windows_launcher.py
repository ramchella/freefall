"""The task prompt of the Windows Start menu entry (freefall.cmd).

freefall.cmd used to read each task with cmd.exe's `set /p` and run
`"%CLIENT%" --text "!TASK!"`. Both steps changed what the user typed:

- `set /p` returns at most 1023 characters per Enter from a real console and
  leaves the rest in the input buffer, so a long task ran as two tasks, the
  second one a fragment (public #1292).
- A task ending in a backslash escaped the closing quote of `--text`, so
  `open C:\\` reached the client as `open C:"`; quotes were dropped; and a
  line of quotes, spaces or tabs ran the client with an empty task (public
  #1061).

The bundled Python (the one that runs the brain, so no new program ships)
reads whole lines of any length and starts the client with an argument list:
subprocess quotes it for CommandLineToArgvW, so the client gets each line
exactly as typed. Blank lines ask again. The client runs in its default mode,
dry-run, as before.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from typing import TextIO

PROMPT = "What should Freefall do? "

# The client gives up on a task after 30 s unless told otherwise, while the
# brain lets a task run for max_seconds (120 s by default). Wait longer than
# the brain so a long task ends on the brain's own limit, with its message,
# not on a client disconnect (upstream #1386).
TASK_SECONDS = 180


def client_argv(client: str, task: str) -> list[str]:
    """The client's arguments for one task: no --mode, so dry-run."""
    return [client, "--seconds", str(TASK_SECONDS), "--text", task]


def run_client(argv: list[str], *, inherit_stdin: bool) -> int:
    # From a console the client shares it, as under cmd.exe. Redirected input
    # stays with this loop, so the client cannot read queued tasks.
    stdin = None if inherit_stdin else subprocess.DEVNULL
    return subprocess.run(argv, stdin=stdin, check=False).returncode


def prompt_loop(
    client: str,
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    run: Callable[[list[str]], int] | None = None,
) -> int:
    """Ask for tasks until end of input (0) or Ctrl+C (130), running each
    non-blank line as one `--text` task."""
    stdin = sys.stdin if stdin is None else stdin
    stdout = sys.stdout if stdout is None else stdout
    stderr = sys.stderr if stderr is None else stderr
    if run is None:
        isatty = getattr(stdin, "isatty", None)
        inherit = bool(isatty and isatty())

        def run(argv: list[str]) -> int:
            return run_client(argv, inherit_stdin=inherit)

    while True:
        try:
            stdout.write(PROMPT)
            stdout.flush()
            line = stdin.readline()
            if not line:
                return 0
            # Only the line end goes: spaces, tabs, quotes and backslashes
            # are part of the task. A blank line (as the client sees it,
            # trim().is_empty()) asks again.
            task = line.rstrip("\r\n")
            if not task.strip():
                continue
            try:
                run(client_argv(client, task))
            except (OSError, ValueError) as e:
                # Too long for a Windows command line, or a NUL in it: say so
                # and ask again; never split the task.
                stderr.write(f"error: could not run the task: {e}\n")
                stderr.flush()
            stdout.write("\n")
            stdout.flush()
        except KeyboardInterrupt:
            stdout.write("\n")
            stdout.flush()
            return 130


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1 or not args[0]:
        sys.stderr.write("usage: python -m freefall.windows_launcher CLIENT\n")
        return 2
    return prompt_loop(args[0])


if __name__ == "__main__":
    raise SystemExit(main())
