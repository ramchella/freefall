"""An empty MCP --http address is an argument error, not a silent stdio start (upstream #2318)."""

from unittest.mock import Mock

import pytest

from freefall import cli, mcp


@pytest.mark.parametrize("args", [("--http", ""), ("--http=",), ("--http", "  ")])
def test_mcp_with_an_empty_http_address_builds_neither_transport(monkeypatch, args):
    build = Mock()
    monkeypatch.setattr(mcp, "build", build)
    with pytest.raises(SystemExit) as exc:
        cli.main(["mcp", *args])
    assert exc.value.code == 2
    build.assert_not_called()


def test_mcp_without_http_starts_stdio(monkeypatch):
    build = Mock()
    monkeypatch.setattr(mcp, "build", build)
    cli.main(["mcp"])
    build.return_value.run.assert_called_once_with()
