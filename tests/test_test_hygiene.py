"""Tests never write to, or read settings from, this computer's real folders."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest


def test_the_flight_recorder_writes_only_under_the_tests_tmp_folder(tmp_path_factory: pytest.TempPathFactory):
    # Several session tests turn the recorder on (client.state
    # voice_diagnostics: true); without the conftest fixture their trace files
    # landed in ~/Library/Logs/Freefall/trace.
    base = tmp_path_factory.getbasetemp().resolve()
    trace = Path(os.environ.get("FREEFALL_DIAG_DIR", str(Path.home() / "Library/Logs/Freefall/trace"))).resolve()
    assert base in trace.parents
    if importlib.util.find_spec("freefall.diag") is None:  # a tree without the recorder
        return
    from freefall import diag

    assert diag.log_dir().resolve() == trace
    # The app's on switch on this computer is never read.
    assert base in diag._SETTINGS.resolve().parents and not diag._SETTINGS.exists()
