"""Release metadata checks, so the MCP Registry publish doesn't fail after PyPI already went out."""

import json
import re
from pathlib import Path

import flowmusic_cli

ROOT = Path(__file__).resolve().parent.parent


def _pyproject_version() -> str:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    return re.search(r'^version = "([^"]+)"', text, re.M).group(1)


def test_server_json_fits_registry_limits():
    server = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    assert len(server["description"]) <= 100  # registry rejects longer (422)
    assert server["name"] == "io.github.JvanLeeuwen4/flowmusic-cli"


def test_versions_match():
    version = _pyproject_version()
    server = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert flowmusic_cli.__version__ == version
    assert server["version"] == version
    assert all(p["version"] == version for p in server["packages"])
    assert plugin["version"] == version


def test_readme_has_registry_marker():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "mcp-name: io.github.JvanLeeuwen4/flowmusic-cli" in readme
