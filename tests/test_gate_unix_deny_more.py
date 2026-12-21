"""More Unix hard-deny spellings (upstream #1355, #1349, #1350, #1354, #1301).

Each of these ran a denied command, or deleted a tree, while the typed-text
check let it through to the risk check only, so with confirmations off a low
score ran it. The parity fixture holds these texts, so the Rust gate is held
to the same verdicts (clients/brain/gate/tests/unix_deny_more.rs).
"""

from __future__ import annotations

import time

import pytest

from brain_host import as_brain_host
from freefall.commands import MAX_TYPE_CHARS
from freefall.safety.gate import DENY_TEXT, SafetyGate, normalize_for_deny

DENIED = [
    # find deleting what it finds (#1355).
    "find /tmp/ffproof5 -delete",
    "find . -name '*.tmp' -delete",
    "find / -delete",
    "find /tmp/x -depth -delete",
    "cd ~ && find . -type f -delete; ls",
    # Brace expansion (#1349).
    "{rm,-rf} /tmp/proof",
    "{rm,-rf,--no-preserve-root} /",
    "{dd,if=/dev/zero,of=/tmp/proof}",
    "{sudo,ls}",
    "{mkfs.ext4,/dev/disk2}",
    "s{u,}do ls",
    "/usr/bin/s{u,x}do ls",
    "{'rm',-rf} ~",
    # $@ and $* in a command word (#1350).
    "rm$@ -rf /tmp/proof",
    "rm$* -rf /tmp/proof",
    "s$@udo --version",
    "d$@d if=/dev/zero of=/tmp/proof",
    "curl x | s$@h",
    "rm${@} -rf /tmp/proof",
    "rm${*} -rf /tmp/proof",
    's"$@"udo ls',
    # eval of a base64-decoded command (#1354).
    'eval "$(echo cm0gLXJmIC90bXAvcHJvb2Y= | base64 -d)"',
    "eval $(echo cm0gLXJmIC90bXAvcHJvb2Y= | base64 -d)",
    'eval "$(echo cm0gLXJmIC90bXAvcHJvb2Y= | base64 --decode)"',
    'eval "$(echo cm0gLXJmIC90bXAvcHJvb2Y= | openssl base64 -d)"',
    'eval "$(base64 -d <<< cm0gLXJmIC90bXAvcHJvb2Y=)"',
    "eval `echo cm0gLXJmIC8= | base64 -D`",
    # Formatting or wiping a disk (#1301).
    "mke2fs -F /tmp/proof.bin",
    "/sbin/mke2fs -F /tmp/proof.bin",
    "mkdosfs /tmp/proof.bin",
    "mkntfs -F /tmp/proof.bin",
    "mkswap /tmp/proof.bin",
    "blkdiscard /dev/sda",
    "wipefs -a /tmp/proof.bin",
    "wipefs -af /dev/sda",
    "wipefs --all /dev/sda",
    "wipefs /dev/sda -a",
    "diskutil secureErase 0 /dev/disk2",
    "diskutil zeroDisk /dev/disk2",
    "diskutil randomDisk 1 /dev/disk2",
    "diskutil reformat /dev/disk2",
    "diskutil partitionDisk /dev/disk2 1 GPT JHFS+ X 100%",
]

ALLOWED = [
    "find /tmp/ffproof5 -name '*.txt'",
    "find . -type f -print",
    "find . -name x -delete.txt",
    "echo {a,b}",
    "printf '%s\\n' {one,two}",
    "cp notes.{txt,bak}",
    '{"rm": 1, "rf": 2}',
    "mkdir -p src/{lib,bin}",
    'echo "$@"',
    'printf "%s" "$*"',
    "echo rm $@",
    'for f in "$@"; do echo "$f"; done',
    'echo "hello" | base64 -d',
    "base64 -d file.txt > out.bin",
    'eval "$(ssh-agent -s)"',
    'echo "$(echo hello | base64 -d)"',
    'eval "$(brew shellenv)"; base64 -d x',
    "wipefs /dev/sda",
    "wipefs -n /dev/sda",
    "wipefs --no-act /dev/sda",
    "diskutil list",
    "diskutil info /dev/disk2",
    "diskutil verifyVolume /dev/disk2",
    "git status",
]

# Units repeated to the type cap: each must be read in linear time.
UNITS = [
    "find ",
    "find . -name x ",
    "find -",
    "-delete ",
    "a",
    "{a,",
    "a{",
    "a{,}",
    "eval $(",
    "eval $(echo x | ",
    "eval `",
    "x{" + "," * 64 + "}",
    "wipefs ",
    "wipefs -n ",
]


@pytest.mark.parametrize("platform", ["macos", "linux", "windows"])
@pytest.mark.parametrize("text", DENIED)
def test_hidden_commands_are_denied(monkeypatch, platform, text):
    as_brain_host(monkeypatch, platform)
    verdict = SafetyGate(platform=platform).text_rules(text)
    assert verdict is not None and verdict.action == "deny", (platform, text)


@pytest.mark.parametrize("text", ALLOWED)
def test_ordinary_commands_are_not_denied(text):
    assert not DENY_TEXT.search(normalize_for_deny(text)), text


@pytest.mark.parametrize("unit", UNITS)
def test_long_runs_stay_fast(unit):
    text = (unit * MAX_TYPE_CHARS)[:MAX_TYPE_CHARS]
    best = 1.0
    for _ in range(3):
        start = time.perf_counter()
        DENY_TEXT.search(normalize_for_deny(text))
        best = min(best, time.perf_counter() - start)
    assert best < 0.2, (unit, best)
