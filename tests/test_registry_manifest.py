"""server.json, the hub's MCP registry entry, names the release it is published with.

The file was left at 3.23.0 through six release preparations, 3.23.1 to 3.26.0 (found
2026-12-21): a registry publish from that tree would have listed the hub under an old number.
"""
from __future__ import annotations

import json
import tomllib
from pathlib import Path

import aimarket_hub

ROOT = Path(__file__).resolve().parents[1]


def test_the_registry_manifest_carries_the_package_version():
    manifest = json.loads((ROOT / "server.json").read_text())
    packaged = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    assert manifest["version"] == packaged == aimarket_hub.__version__
