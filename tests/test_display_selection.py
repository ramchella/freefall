"""Which monitor is captured, checked with synthetic displays and no real desktop."""

from unittest.mock import Mock

import pytest
from PIL import Image

from freefall import cli
from freefall.capture import backends, displays
from freefall.config import Config
from freefall.types import DisplayGeometry


@pytest.fixture
def monitors(monkeypatch):
    # OS IDs need not match the main-first positions --display uses.
    main = DisplayGeometry(4, 0, 0, 1920, 1080, 1, True)
    left = DisplayGeometry(1, -1280, 0, 1280, 1024, 1, False)
    monkeypatch.setattr(displays, "list_displays", lambda: [main, left])
    monkeypatch.setattr(displays, "cursor_position", lambda: (-1, 200))
    return main, left


@pytest.fixture
def grabber(monkeypatch):
    backend = Mock()
    backend.name = "fake"
    backend.grab.return_value = Image.new("RGB", (16, 16))
    monkeypatch.setattr(backends, "make_backend", lambda *_: backend)
    return backend


def test_display_numbers_select_main_first(monitors):
    main, left = monitors
    assert displays.pick_display() is left  # 0: under the cursor
    assert displays.pick_display(1) is main
    assert displays.pick_display(2) is left


@pytest.mark.parametrize("index", [3, 99, -1])
def test_unavailable_display_number_is_refused(monitors, index):
    with pytest.raises(ValueError, match=f"--display {index} is unavailable"):
        displays.pick_display(index)


@pytest.mark.parametrize("index", [3, -1])
def test_bench_capture_grabs_nothing_for_an_unavailable_display(monitors, grabber, monkeypatch, capsys, index):
    monkeypatch.setattr(cli, "_config_from_args", lambda args: Config(display=index))

    assert cli.main(["bench", "capture", "-n", "1"]) == 2

    grabber.grab.assert_not_called()
    assert f"--display {index} is unavailable" in capsys.readouterr().err


def test_bench_capture_uses_the_requested_display(monitors, grabber, monkeypatch):
    main, left = monitors
    monkeypatch.setattr(cli, "_config_from_args", lambda args: Config(display=2))
    monkeypatch.setattr(displays, "cursor_position", lambda: pytest.fail("an explicit display ignores the cursor"))

    assert cli.main(["bench", "capture", "-n", "1"]) == 0

    assert grabber.grab.call_args.args[0] is left


def test_no_active_display(monkeypatch):
    monkeypatch.setattr(displays, "list_displays", lambda: [])
    monkeypatch.setattr(displays, "cursor_position", lambda: pytest.fail("no display to query"))
    with pytest.raises(RuntimeError, match="no active display"):
        displays.pick_display(1)
