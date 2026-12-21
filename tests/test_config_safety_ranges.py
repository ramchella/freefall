"""The safety check's settings are refused outside their documented set or
range, instead of silently weakening it (upstream #1475)."""

import pytest

from freefall.config import ConfigError, load_config


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"risk_threshold": 2}, "risk_threshold must be between 0 and 1"),
        ({"risk_threshold": -0.1}, "risk_threshold must be between 0 and 1"),
        ({"risk_threshold": float("nan")}, "'risk_threshold' must be a finite number"),  # upstream #2141
        ({"risk_check": "sometimes"}, "risk_check must be mutating or off"),
    ],
)
def test_a_documented_range_or_set_is_enforced(overrides, expected):
    with pytest.raises(ConfigError) as exc:
        load_config(overrides=overrides)
    assert expected in str(exc.value)


def test_the_range_error_names_where_to_look(tmp_path):
    path = tmp_path / "freefall.toml"
    path.write_text("risk_threshold = 2\n", encoding="utf-8")
    with pytest.raises(ConfigError) as exc:
        load_config(path)
    assert "FREEFALL_RISK_THRESHOLD" in str(exc.value)


def test_values_in_range_still_load(monkeypatch):
    monkeypatch.setenv("FREEFALL_RISK_CHECK", " Off ")
    cfg = load_config(overrides={"risk_threshold": 1.0})
    assert cfg.risk_check == "off" and cfg.risk_threshold == 1.0
