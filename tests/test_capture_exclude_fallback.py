"""Never drop --exclude-app by using or falling back to mss capture.

mss grabs whole displays. On macOS an explicit `--capture-backend mss`, or an
`auto` pick that fell back to mss because ScreenCaptureKit was unavailable,
used to capture the apps the user asked to hide (e.g. a password manager) and
send them to the model (upstream #316, #1491, #1623).
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from freefall.capture import backends


class StubMSS:
    name = "mss"

    def __init__(self, *a, **k):
        pass


@pytest.fixture(params=["darwin", "linux"])
def posix(monkeypatch, request):
    monkeypatch.setattr(backends, "sys", SimpleNamespace(platform=request.param))
    monkeypatch.setattr(backends, "MSSBackend", StubMSS)


def test_explicit_mss_refuses_excluded_apps(posix):
    with pytest.raises(backends.CaptureError, match="exclude-app"):
        backends.make_backend("mss", ["com.1password.1password"])


def test_auto_never_falls_back_to_mss_with_excluded_apps(posix, monkeypatch):
    monkeypatch.setattr(backends, "SCKBackend", Mock(side_effect=ImportError("no pyobjc")))
    with pytest.raises(backends.CaptureError, match="exclude-app"):
        backends.make_backend("auto", ["com.1password.1password"])


def test_auto_still_falls_back_to_mss_without_exclusions(posix, monkeypatch):
    monkeypatch.setattr(backends, "SCKBackend", Mock(side_effect=ImportError("no pyobjc")))
    assert backends.make_backend("auto", None).name == "mss"
    assert backends.make_backend("mss", []).name == "mss"


def test_sck_without_screenshot_manager_is_unavailable(monkeypatch):
    """macOS 12/13 ship ScreenCaptureKit without SCScreenshotManager."""
    import sys

    monkeypatch.setitem(sys.modules, "ScreenCaptureKit", SimpleNamespace())
    with pytest.raises(backends.CaptureError, match="macOS 14"):
        backends.SCKBackend(["com.1password.1password"])
    monkeypatch.setattr(backends, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(backends, "MSSBackend", StubMSS)
    assert backends.make_backend("auto", None).name == "mss"
    with pytest.raises(backends.CaptureError, match="exclude-app"):
        backends.make_backend("auto", ["com.1password.1password"])
