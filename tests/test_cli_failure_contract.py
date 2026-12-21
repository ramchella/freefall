"""How `freefall run` reports a configuration mistake: one `error:` line on
stderr and exit 2, never a traceback (upstream #1444, #348)."""

from __future__ import annotations

from freefall.cli import main


def test_an_unknown_provider_is_an_error_not_a_traceback(tmp_path, capsys):
    code = main(["run", "--text", "x", "--no-tap", "--provider", "bogus:y", "--runs-dir", str(tmp_path / "runs")])
    assert code == 2
    err = capsys.readouterr().err
    assert err.startswith("error: unknown provider vendor 'bogus'")
    assert "Traceback" not in err


def test_a_provider_spec_without_a_model_is_an_error(tmp_path, capsys):
    code = main(["run", "--text", "x", "--no-tap", "--provider", "openai:", "--runs-dir", str(tmp_path / "runs")])
    assert code == 2
    err = capsys.readouterr().err
    assert err.startswith("error: provider spec 'openai:' needs a model")
    assert "Traceback" not in err


def test_a_runs_dir_that_cannot_be_created_is_an_error(tmp_path, capsys):
    blocker = tmp_path / "a-file"
    blocker.write_text("not a directory", encoding="utf-8")
    code = main(["run", "--text", "x", "--no-tap", "--provider", "fake:x", "--runs-dir", str(blocker / "runs")])
    assert code == 2
    err = capsys.readouterr().err
    assert err.startswith("error: cannot write the run log in")
    assert "Traceback" not in err
