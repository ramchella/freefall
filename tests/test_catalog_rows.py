"""Malformed rows in a fetched model list (upstream #508, #2172).

One row whose `architecture` (OpenRouter) or `modalities` (Vercel) was not an
object raised AttributeError out of parse(), which neither `catalog.load` nor
`freefall models` catches: a traceback, and every good row lost with it. A row
the cache reader rejects (blank id, negative context) was written to the cache
and made the whole saved list unusable. And an answer whose every row was
malformed parsed to an empty list that replaced the last good cache. An answer
with no usable model at all keeps the saved list too (upstream #1387).
"""

import json

import httpx
import pytest

from freefall import catalog
from freefall.cli import main
from freefall.config import Config

CONTEXT = {"openrouter": "context_length", "vercel": "context_window"}
SHAPE = {"openrouter": "architecture", "vercel": "modalities"}


@pytest.fixture(params=["openrouter", "vercel"])
def vendor(request):
    return request.param


def answer(rows):
    # json.dumps writes Infinity as the vendor's JSON parser would read it.
    body = json.dumps({"data": rows}).encode()
    return httpx.MockTransport(lambda _: httpx.Response(200, content=body))


@pytest.mark.parametrize("value", ["wrong", ["wrong"], 3])
def test_one_bad_shape_does_not_lose_the_good_rows(tmp_path, monkeypatch, capsys, vendor, value):
    transport = answer([{"id": "z"}, {"id": "broken", SHAPE[vendor]: value}, {"id": "a"}])
    real = catalog.fetch
    monkeypatch.setattr(catalog, "fetch", lambda url, transport_=None: real(url, transport))
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    config = tmp_path / "config.toml"
    config.write_text("")
    assert main(["models", "--provider", vendor, "--json", "--refresh", "--config", str(config)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["source"] == "network"
    assert [m["id"] for m in result["models"]] == ["a", "z"]


def test_rows_the_cache_would_reject_are_skipped_and_the_cache_stays_usable(tmp_path, vendor):
    cfg = Config(data_dir=str(tmp_path))
    rows = [{"id": "  "}, {"id": "negative", CONTEXT[vendor]: -1}, {"id": "huge", CONTEXT[vendor]: float("inf")}]
    rows.append({"id": "good", CONTEXT[vendor]: 8})
    fresh = catalog.load(vendor, cfg, transport=answer(rows), now=lambda: 1000)
    assert [m.id for m in fresh.models] == ["good"]
    again = catalog.load(vendor, cfg, transport=answer([{"id": "unexpected"}]), now=lambda: 1001)
    assert again.source == "cache" and [m.id for m in again.models] == ["good"]


def test_an_all_malformed_refresh_keeps_the_saved_list_and_date(tmp_path, vendor):
    cfg = Config(data_dir=str(tmp_path))
    path = catalog.cache_path(cfg, vendor)
    catalog.load(vendor, cfg, transport=answer([{"id": "saved", CONTEXT[vendor]: 128}]), now=lambda: 1000)
    before = path.read_bytes()
    bad = answer([{"id": "broken", CONTEXT[vendor]: "N/A"}, {"id": "odd", SHAPE[vendor]: "x"}, {"id": " "}])
    stale = catalog.load(vendor, cfg, refresh=True, transport=bad, now=lambda: 2000)
    assert stale.source.startswith("stale cache") and "malformed" in stale.source
    assert stale.fetched_at == 1000 and [m.id for m in stale.models] == ["saved"]
    assert path.read_bytes() == before


def test_an_all_malformed_answer_without_a_cache_is_an_error(tmp_path, vendor):
    cfg = Config(data_dir=str(tmp_path))
    with pytest.raises(catalog.CatalogError, match="malformed.*no cached copy"):
        catalog.load(vendor, cfg, transport=answer([{"id": "broken", CONTEXT[vendor]: "N/A"}]))
    assert not catalog.cache_path(cfg, vendor).exists()


@pytest.mark.parametrize("empty", [True, False])
def test_an_empty_or_unsupported_answer_keeps_the_saved_list(tmp_path, vendor, empty):
    # Zero usable models is a hiccup, not a catalog (upstream #1387): saved, it
    # would empty the picker for 24 h, so the saved list and its date stay.
    cfg = Config(data_dir=str(tmp_path))
    path = catalog.cache_path(cfg, vendor)
    catalog.load(vendor, cfg, transport=answer([{"id": "old"}]), now=lambda: 1000)
    before = path.read_bytes()
    unsupported = (
        {"id": "images", "architecture": {"output_modalities": ["image"]}}
        if vendor == "openrouter"
        else {"id": "video", "type": "video"}
    )
    stale = catalog.load(vendor, cfg, refresh=True, transport=answer([] if empty else [unsupported]), now=lambda: 2000)
    assert stale.source.startswith("stale cache") and "no models" in stale.source
    assert stale.fetched_at == 1000 and [m.id for m in stale.models] == ["old"]
    assert path.read_bytes() == before


def test_only_a_list_of_names_turns_a_capability_on():
    # upstream #1895: `in` on a table or a string matched keys and substrings.
    [m] = catalog.parse(
        "openrouter",
        {"data": [{"id": "a/b", "architecture": {"input_modalities": {"image": False}}, "supported_parameters": "no-tools"}]},
    )
    assert (m.vision, m.tools) == (False, False)
    [m] = catalog.parse(
        "vercel",
        {"data": [{"id": "a/b", "tags": "no-vision", "modalities": {"input": {"image": False}}, "supported_parameters": "no-tools"}]},
    )
    assert (m.vision, m.tools) == (False, False)
