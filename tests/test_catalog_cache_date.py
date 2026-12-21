"""A saved model list whose date cannot be shown is not a usable cache (upstream #538, #2296).

`_read_cache` checked every row but took `fetched_at` with a bare float(),
which accepts NaN, Infinity and a millisecond timestamp. The date is only
carried forward when the network is down, and then `Catalog.date` raised
(ValueError, OverflowError, or OSError on Windows) outside the error handling
of `freefall models`, so the offline fallback ended in a traceback.
"""

import json

import httpx
import pytest

from freefall import catalog
from freefall.cli import main
from freefall.config import Config

MODEL = {"id": "saved", "name": "Saved", "vision": True, "tools": True, "context": 4096}
BAD_DATES = ["NaN", "Infinity", "-Infinity", "1.7e12", "1e20", "-1e20"]


def saved(tmp_path, fetched_at: str) -> Config:
    cfg = Config(data_dir=str(tmp_path))
    path = catalog.cache_path(cfg, "openrouter")
    path.parent.mkdir(parents=True)
    # json.dumps cannot write these, json.loads reads them back.
    path.write_text(f'{{"fetched_at": {fetched_at}, "models": {json.dumps([MODEL])}}}', encoding="utf-8")
    return cfg


def offline(monkeypatch) -> None:
    real = catalog.fetch
    down = httpx.MockTransport(lambda _: httpx.Response(503))
    monkeypatch.setattr(catalog, "fetch", lambda url, transport=None: real(url, down))


@pytest.mark.parametrize("fetched_at", BAD_DATES)
@pytest.mark.parametrize("as_json", [False, True])
def test_models_offline_with_an_unprintable_cache_date_reports_an_error(
    tmp_path, monkeypatch, capsys, fetched_at, as_json
):
    saved(tmp_path, fetched_at)
    offline(monkeypatch)
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    config = tmp_path / "config.toml"
    config.write_text("")
    args = ["models", "--provider", "openrouter", "--config", str(config)] + (["--json"] if as_json else [])
    assert main(args) == 1
    # --json answers a failure as JSON on stdout; otherwise it is an stderr line.
    captured = capsys.readouterr()
    assert "no cached copy" in (captured.out if as_json else captured.err)


def test_a_good_cache_date_is_still_the_offline_fallback(tmp_path, monkeypatch):
    cfg = saved(tmp_path, "1700000000")
    offline(monkeypatch)
    cat = catalog.load("openrouter", cfg, now=lambda: 1700000000 + catalog.TTL_S + 1)
    assert cat.source.startswith("stale cache") and [m.id for m in cat.models] == ["saved"]
    assert cat.date == "2023-11-14 22:13 UTC"
