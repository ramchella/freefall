"""freefall bench (capture): argument checks, medians and provider probe exit status."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from freefall import cli
from freefall.capture import backends, displays


@pytest.mark.parametrize(
    "argv, flag",
    [
        (["bench", "-n", "0"], "-n"),
        (["bench", "-n", "-2"], "-n"),
        (["bench", "--provider", "fake:demo", "--provider-n", "0"], "--provider-n"),
    ],
)
def test_capture_benchmark_rejects_empty_work_before_setup(monkeypatch, capsys, argv, flag):
    def unexpected_config(_):
        pytest.fail("empty benchmarks must stop before configuration or capture")

    monkeypatch.setattr(cli, "_config_from_args", unexpected_config)
    assert cli.main(argv) == 2
    assert f"{flag} must be at least 1" in capsys.readouterr().err


def _fixture_capture(monkeypatch, tmp_path):
    config = tmp_path / "freefall.toml"
    config.write_text("", encoding="utf-8")
    frame = Image.new("RGB", (16, 12), "orange")
    monkeypatch.setattr(displays, "pick_display", lambda _: object())
    monkeypatch.setattr(backends, "make_backend", lambda *_: SimpleNamespace(name="fixture", grab=lambda *_: frame))
    return config


def test_an_even_sample_count_reports_the_true_median(monkeypatch, tmp_path, capsys):
    config = _fixture_capture(monkeypatch, tmp_path)
    sizes = iter([1024, 3072])
    from freefall.capture import gate

    monkeypatch.setattr(gate, "encode_jpeg", lambda *_: b"x" * next(sizes))
    assert cli.main(["bench", "-n", "2", "--config", str(config)]) == 0
    assert capsys.readouterr().out.splitlines()[0].endswith(", 2 KB")
