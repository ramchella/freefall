"""~/.freefall holds the brain's control socket, so it must stay private (0700)."""

import ntpath
import sys

import pytest

from freefall.server import socket_path
from freefall.tasks import TaskStore


def mode(path):
    return path.stat().st_mode & 0o777


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    return tmp_path


def test_task_store_creates_a_private_data_dir(home):
    TaskStore(home / ".freefall" / "tasks.sqlite").close()
    assert mode(home / ".freefall") == 0o700


def test_cli_then_brain_works_on_a_fresh_home(home):
    # Check Windows home resolution even on POSIX runners.
    assert ntpath.expanduser("~") == str(home)
    TaskStore(home / ".freefall" / "tasks.sqlite").close()
    endpoint = "control-8765.json" if sys.platform == "win32" else "control-8765.sock"
    assert socket_path(8765) == home / ".freefall" / endpoint


def test_brain_tightens_a_dir_others_could_only_read(home):
    (home / ".freefall").mkdir(mode=0o755)
    (home / ".freefall").chmod(0o755)
    socket_path(8765)
    assert mode(home / ".freefall") == 0o700


@pytest.mark.parametrize("unsafe", [0o775, 0o777, 0o757])
def test_brain_still_refuses_a_dir_others_could_write(home, unsafe):
    (home / ".freefall").mkdir()
    (home / ".freefall").chmod(unsafe)
    with pytest.raises(PermissionError):
        socket_path(8765)
    assert mode(home / ".freefall") == unsafe


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_the_task_database_is_owner_only(home):
    # Public #1760: tasks.sqlite was created 0644 under the default umask, so
    # other local users could read typed or spoken task text.
    (home / ".freefall").mkdir(mode=0o755)
    (home / ".freefall").chmod(0o755)
    store = TaskStore(home / ".freefall" / "tasks.sqlite")
    store.add("Mail to the accountant")
    store.close()
    assert mode(home / ".freefall" / "tasks.sqlite") == 0o600


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_an_older_world_readable_task_database_is_tightened(home):
    (home / ".freefall").mkdir(mode=0o700)
    TaskStore(home / ".freefall" / "tasks.sqlite").close()
    (home / ".freefall" / "tasks.sqlite").chmod(0o644)
    store = TaskStore(home / ".freefall" / "tasks.sqlite")
    store.add("x")
    assert [t.title for t in store.list()] == ["x"]
    store.close()
    assert mode(home / ".freefall" / "tasks.sqlite") == 0o600
