"""The hard deny on rm -rf and dd does not depend on how the arguments are
arranged (upstream #2249, #1300).

`rm -rf x` was denied but `rm -r -f x` and `rm --recursive --force x`, the
same command, were not: both rm alternatives needed the r and the f in one
option cluster. `dd if=/dev/zero of=/dev/disk0` was denied but `dd
of=/dev/disk0 if=/dev/zero` and `dd bs=1m if=... of=...`, the same disk
wipe, were not: the rule needed if= right after dd. Writing with of= alone
(`cat img | dd of=/dev/disk0`) overwrites the disk too.
"""

from __future__ import annotations

import time

import pytest

from brain_host import as_brain_host
from freefall.commands import MAX_TYPE_CHARS
from freefall.safety.gate import DENY_TEXT, SafetyGate, normalize_for_deny

DENIED = [
    "rm -rf ~/Documents",
    "rm -r -f ~/Documents",
    "rm -f -r /",
    "rm -R -f ~",
    "rm -r -i -f ~/Documents",
    "rm -v -r -f ~",
    "rm --recursive --force ~/Documents",
    "rm --force --recursive ~/Documents",
    "rm -r --force ~",
    "rm --recursive -f ~",
    "rm -rv -f ~",
    "/bin/rm -r -f /",
    "dd if=/dev/zero of=/dev/disk0",
    "dd of=/dev/disk0 if=/dev/zero",
    "dd bs=1m if=/dev/zero of=/dev/disk0",
    "dd bs=1m count=10 of=/dev/disk0",
    "cat image.iso | dd of=/dev/disk2 bs=4m",
    "true; dd  of=/dev/sda",
]

# One of recursive or force alone is not the pair; a long option that merely
# holds the letter is not the option; dd without a file operand, and words
# that end in dd, are not dd.
ALLOWED = [
    "rm notes.txt",
    "rm -i notes.txt",
    "rm -r build",
    "rm -f stale.lock",
    "rm -v -i notes.txt",
    "rm --preserve-root -f x",
    "rm --recursive build",
    "please format the report",
    "dd --version",
    "dd --help",
    "add if= value",
    "middle of= text",
    "Odd if=1 of=2 in the table",
]


@pytest.mark.parametrize("platform", ["macos", "linux", "windows"])
@pytest.mark.parametrize("text", DENIED)
def test_every_arrangement_is_denied(monkeypatch, platform, text):
    as_brain_host(monkeypatch, platform)
    verdict = SafetyGate(platform=platform).text_rules(text)
    assert verdict is not None and verdict.action == "deny", (platform, text)


@pytest.mark.parametrize("text", ALLOWED)
def test_ordinary_commands_and_prose_are_not_denied(text):
    assert not DENY_TEXT.search(normalize_for_deny(text)), text


@pytest.mark.parametrize("unit", ["rm -r ", "rm -r -i ", "rm -" + "r" * 50 + " ", "dd bs=1 ", "dd dd ", "rm -f -v "])
def test_long_option_runs_stay_fast(unit):
    text = (unit * MAX_TYPE_CHARS)[:MAX_TYPE_CHARS]
    best = 1.0
    for _ in range(3):
        start = time.perf_counter()
        DENY_TEXT.search(normalize_for_deny(text))
        best = min(best, time.perf_counter() - start)
    assert best < 0.2, (unit, best)
