"""The Claude Code plugin manifest and its one-plugin marketplace (``.claude-plugin/``).

The repository root is the plugin root. One version for the package and the plugin; nothing
personal and no hosting address until the owner chooses them.
"""

import json
import re
import tomllib
from pathlib import Path

import fullcast

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / ".claude-plugin" / "plugin.json"
MARKETPLACE = ROOT / ".claude-plugin" / "marketplace.json"


def load(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_plugin_manifest():
    data = load(PLUGIN)
    assert data["name"] == "fullcast"
    assert data["description"]
    license_ = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["license"]
    assert data["license"] == license_
    # components stay in their default folders (agents/, skills/): no path keys to drift
    assert not {"agents", "skills", "commands", "hooks", "mcpServers"} & set(data)


def test_one_version_for_the_package_and_the_plugin():
    assert load(PLUGIN)["version"] == fullcast.__version__
    # the marketplace entry carries no version of its own (the manifest's wins anyway)
    assert "version" not in load(MARKETPLACE)["plugins"][0]


def test_marketplace_lists_this_repository_as_its_one_plugin():
    data = load(MARKETPLACE)
    assert data["name"] == "fullcast-audiobook"
    assert data["owner"]["name"]
    (entry,) = data["plugins"]
    assert entry["name"] == load(PLUGIN)["name"]
    assert entry["source"] == "./"


def test_nothing_personal_and_no_hosting_address():
    for path in (PLUGIN, MARKETPLACE):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"@|https?://", text), path.name
        data = load(path)
        assert not {"author", "homepage", "repository"} & set(data), path.name
        for entry in data.get("plugins", []):
            assert not {"author", "homepage", "repository"} & set(entry), path.name
