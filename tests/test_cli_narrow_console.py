"""A console whose code page has no byte for a character (cp1252 on a
redirected Windows stream) must not end a command in UnicodeEncodeError:
the entry point escapes what the stream cannot encode, for every print."""

from __future__ import annotations

import io
import os
import subprocess
import sys
from pathlib import Path

import pytest

from freefall import catalog, cli


def narrow(monkeypatch, name: str, encoding: str = "cp1252") -> io.BytesIO:
    raw = io.BytesIO()
    monkeypatch.setattr(sys, name, io.TextIOWrapper(raw, encoding=encoding, errors="strict", write_through=True))
    return raw


@pytest.mark.parametrize(("encoding", "expected"), [("cp1252", r"org/\u6a21\u578b"), ("utf-8", "org/模型")])
def test_models_keeps_listing_after_a_unicode_id(monkeypatch, tmp_path, encoding, expected):
    models = [catalog.Model(name, name, True, True) for name in ("org/模型", "org/next")]
    cat = catalog.Catalog("openrouter", models, 1700000000, "cache")
    monkeypatch.setattr(catalog, "load", lambda *a, **kw: cat)
    conf = tmp_path / "c.toml"
    conf.write_text("", encoding="utf-8")
    raw = narrow(monkeypatch, "stdout", encoding)
    assert cli.main(["models", "--config", str(conf), "--provider", "openrouter"]) == 0
    text = raw.getvalue().decode(encoding)
    assert expected in text and "openrouter:org/next" in text


def test_the_entry_point_escapes_on_a_cp1252_stdout(tmp_path):
    """The real process: `python -m freefall.cli` with PYTHONIOENCODING=cp1252,
    the encoding a redirected Windows stream gets. Python gives stdout the
    strict error handler (stderr already escapes), so the provider name the
    refusal repeats used to raise UnicodeEncodeError."""
    src = Path(cli.__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONPATH": str(src)}
    done = subprocess.run(
        [sys.executable, "-m", "freefall.cli", "run", "--live", "--provider", "fake:\u2192", "--text", "hi"],
        capture_output=True,
        env=env,
        cwd=tmp_path,
        timeout=120,
    )
    err = done.stderr.decode("cp1252")
    assert "Traceback" not in err, err
    out = done.stdout.decode("cp1252")
    assert done.returncode == 2 and "refusing --live: fake:\\u2192 is a scripted model" in out
