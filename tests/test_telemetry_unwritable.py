"""A session log that cannot be written turns itself off instead of failing
the session (upstream #1956): the app starts the brain with cwd "/", where
the default relative runs dir cannot be created."""

import os
import stat

from freefall.clock import SessionClock
from freefall.config import Config
from freefall.server.session import Session
from freefall.telemetry import Telemetry


def _locked(tmp_path):
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(stat.S_IRUSR | stat.S_IXUSR)  # read-only, like "/" for a relative "runs"
    return locked


def test_unwritable_runs_dir_disables_the_log(tmp_path, capsys):
    locked = _locked(tmp_path)
    try:
        tele = Telemetry(locked / "runs", SessionClock(), session_id="s1")
        assert not tele.enabled and tele.path is None
        tele.event("interrupt")  # no-op, no exception
        tele.close()
        err = capsys.readouterr().err
        assert "session log off" in err and str(locked) not in err
    finally:
        locked.chmod(stat.S_IRWXU)


def test_a_session_starts_when_its_log_cannot_be_written(tmp_path):
    locked = _locked(tmp_path)
    try:
        s = Session(Config(provider="fake", decider="fake", log_sessions=True, runs_dir=str(locked / "runs")))
        assert s.telemetry is not None and not s.telemetry.enabled
    finally:
        locked.chmod(stat.S_IRWXU)


def test_writable_runs_dir_still_logs(tmp_path):
    tele = Telemetry(tmp_path / "runs", SessionClock(), session_id="s2")
    tele.event("interrupt")
    tele.close()
    assert tele.path is not None and os.path.getsize(tele.path) > 0
