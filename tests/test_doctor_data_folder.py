"""`freefall doctor` reports the data folder instead of leaving users to guess.

Each test builds a real folder with a real store in it and reads the lines a
user would see: the folder's privacy and writability, one line per store, and a
store that cannot be read named as such rather than silently skipped.
"""

from __future__ import annotations

import json
import os
import stat
import sys

import pytest

from freefall import datadir
from freefall.app_notes import AppNotes
from freefall.clock import SessionClock
from freefall.telemetry import Telemetry


def joined(lines: list[str]) -> str:
    return "\n".join(lines)


def test_an_empty_folder_says_so(tmp_path):
    text = joined(datadir.report(tmp_path))
    assert str(tmp_path) in text
    assert "nothing stored yet" in text
    assert "private" in text and "writable" in text


def test_every_store_is_listed_with_its_size(tmp_path):
    AppNotes.in_data_dir(tmp_path).add("Mail", "sign with Best, Sam")
    Telemetry(str(tmp_path / "runs"), SessionClock()).close()
    (tmp_path / "catalog").mkdir()
    (tmp_path / "catalog" / "openrouter.json").write_text(json.dumps({"fetched_at": 1, "models": []}))

    text = joined(datadir.report(tmp_path))

    assert "app-notes.json" in text and "per-app notes" in text
    assert "catalog/" in text and "1 saved model list" in text
    assert "runs/" in text and "1 timing log" in text
    assert "B" in text  # a size, not just a name


def test_a_notes_file_that_cannot_be_read_is_named(tmp_path):
    (tmp_path / "app-notes.json").write_text('{"version": 1, "apps": {"Mail": [')
    text = joined(datadir.report(tmp_path))
    assert "app-notes.json" in text
    assert "freefall notes clear" in text


@pytest.mark.parametrize("content", [b"\xff\xfe not utf-8", b"", b"  ", b'{"version": 2, "apps": {}}'])
def test_a_notes_file_the_app_would_reject_is_named(tmp_path, content):
    (tmp_path / "app-notes.json").write_bytes(content)
    text = joined(datadir.report(tmp_path))
    assert "freefall notes clear" in text


def test_a_task_store_that_is_not_a_database_is_named(tmp_path):
    (tmp_path / "tasks.sqlite").write_bytes(b"not a database at all\n" * 40)
    text = joined(datadir.report(tmp_path))
    assert "tasks.sqlite" in text
    assert "cannot be" in text


def test_a_task_store_in_a_folder_with_uri_characters_is_read_in_place(tmp_path):
    import sqlite3

    folder = tmp_path / "a#b?c%41"
    folder.mkdir()
    db = sqlite3.connect(folder / "tasks.sqlite")
    db.execute("CREATE TABLE tasks (id INTEGER)")
    db.commit()
    db.close()
    before = sorted(p.name for p in tmp_path.rglob("*"))

    assert datadir._tasks_problem(folder / "tasks.sqlite") == ""
    assert sorted(p.name for p in tmp_path.rglob("*")) == before


def test_a_catalog_file_that_is_not_json_is_named(tmp_path):
    (tmp_path / "catalog").mkdir()
    (tmp_path / "catalog" / "vercel.json").write_text("<html>proxy</html>")
    text = joined(datadir.report(tmp_path))
    assert "vercel.json" in text and "fetched again" in text


@pytest.mark.skipif(os.name == "nt", reason="POSIX mode bits")
def test_a_folder_other_users_can_read_is_reported_as_shared(tmp_path):
    shared = tmp_path / "data"
    shared.mkdir(mode=0o755)
    os.chmod(shared, 0o755)
    text = joined(datadir.report(shared))
    assert "shared" in text and "other users can read it" in text


# On Windows chmod only sets a folder's read-only attribute, which Windows
# ignores for folders: files can still be created there, so "writable" is right.
@pytest.mark.skipif(os.name == "nt", reason="POSIX mode bits")
@pytest.mark.skipif(
    os.name != "nt" and os.geteuid() == 0,
    reason="root writes through a 0500 folder, so the folder never looks read-only (Docker, some CI runners)",
)
def test_a_folder_that_cannot_be_written_is_reported(tmp_path):
    locked = tmp_path / "data"
    locked.mkdir()
    os.chmod(locked, 0o500)
    try:
        text = joined(datadir.report(locked))
    finally:
        os.chmod(locked, 0o700)
    assert "not writable" in text


def test_a_folder_where_no_file_can_be_created_is_reported(tmp_path, monkeypatch):
    # The check creates a file, so it holds wherever the refusal comes from:
    # access rules on Windows, a read-only or full disk anywhere.
    real_open = os.open

    def refuse(path, *args, **kwargs):
        if os.path.dirname(path) == str(tmp_path):
            raise PermissionError(13, "Access is denied")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", refuse)
    text = joined(datadir.report(tmp_path))
    assert "not writable (Access is denied)" in text


def test_a_runs_folder_that_cannot_be_listed_is_named_not_counted_as_empty(tmp_path, monkeypatch):
    # Simulated so it holds on every OS and for any user: the folder is there,
    # only listing it fails (a runs/ made under sudo, for example).
    Telemetry(str(tmp_path / "runs"), SessionClock())
    runs = tmp_path / "runs"
    real = datadir.Path.iterdir

    def iterdir(self):
        if self == runs:
            raise PermissionError(13, "Permission denied", str(self))
        return real(self)

    monkeypatch.setattr(datadir.Path, "iterdir", iterdir)
    text = joined(datadir.report(tmp_path))
    assert "runs/" in text and "cannot be read (Permission denied)" in text
    assert "timing log(s)" not in text


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="POSIX mode bits, not root")
@pytest.mark.skipif(
    sys.version_info >= (3, 14), reason="Python 3.14+ Path.exists() returns False instead of raising: no crash"
)
def test_a_data_folder_that_cannot_be_read_is_one_line_not_a_traceback(tmp_path):
    locked = tmp_path / "data"
    locked.mkdir()
    os.chmod(locked, 0)
    try:
        text = joined(datadir.report(locked))
    finally:
        os.chmod(locked, 0o700)
    assert str(locked) in text and "cannot be read (Permission denied)" in text
    assert "nothing stored yet" not in text


def test_reporting_writes_nothing(tmp_path):
    AppNotes.in_data_dir(tmp_path).add("Mail", "sign with Best, Sam")
    before = {p.name: p.stat().st_mtime_ns for p in tmp_path.iterdir()}
    mode = stat.S_IMODE(tmp_path.stat().st_mode)
    datadir.report(tmp_path)
    after = {p.name: p.stat().st_mtime_ns for p in tmp_path.iterdir()}
    assert before == after
    assert stat.S_IMODE(tmp_path.stat().st_mode) == mode


def test_app_session_logs_are_counted(tmp_path):
    # upstream #2271: the app names its session logs s_<32 hex> (server/session.py).
    Telemetry(str(tmp_path / "runs"), SessionClock())
    Telemetry(str(tmp_path / "runs"), SessionClock(), session_id="s_" + "0" * 32)
    assert "2 timing log(s)" in joined(datadir.report(tmp_path))
