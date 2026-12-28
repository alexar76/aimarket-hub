"""server.json, the hub's MCP registry entry, names the release it is published with.

The file was left at 3.23.0 through six release preparations, 3.23.1 to 3.26.0 (found
2026-12-21): a registry publish from that tree would have listed the hub under an old number.
"""
from __future__ import annotations

import base64
import hashlib
import json
import tomllib
from pathlib import Path
from types import SimpleNamespace

import aimarket_hub
from aimarket_hub import mcp_gateway
from aimarket_hub.rfc8785 import canonicalize

ROOT = Path(__file__).resolve().parents[1]


def test_the_registry_manifest_carries_the_package_version():
    manifest = json.loads((ROOT / "server.json").read_text())
    packaged = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    assert manifest["version"] == packaged == aimarket_hub.__version__


def _tool_set_digest(tools: list[dict]) -> str:
    """mcp-tool-set-digest/1: the contract members of every tool, sorted by name, in RFC 8785 form."""
    entries = []
    for tool in tools:
        entry = {"name": tool["name"], "description": tool["description"], "inputSchema": tool["inputSchema"]}
        if isinstance(tool.get("outputSchema"), dict):
            entry["outputSchema"] = tool["outputSchema"]
        entries.append(entry)
    entries.sort(key=lambda entry: entry["name"].encode("utf-16-be"))
    return "sha256-" + base64.b64encode(hashlib.sha256(canonicalize(entries)).digest()).decode()


def test_the_registry_manifest_declares_the_tool_sets_the_hub_serves(monkeypatch):
    """The declaration still named the lists from before every parameter got a description
    (2026-12-25), so HISTOR showed this hub as serving a set it had not declared (found 2026-12-27).
    On a failure put the digest and count printed here into server.json before the entry is published."""
    monkeypatch.setattr("aimarket_hub.sandbox_trials.sandbox_enabled", lambda: True)
    paid = SimpleNamespace(price_per_call_usd=0.01)
    keyless = [*mcp_gateway.TOOLS,
               *(mcp_gateway._direct_tool_definition(spec, paid) for spec in mcp_gateway.DIRECT_TOOLS)]
    with_key = [*keyless, mcp_gateway.ACCOUNT_TOOL]

    manifest = json.loads((ROOT / "server.json").read_text())
    provided = manifest["_meta"]["io.modelcontextprotocol.registry/publisher-provided"]
    declared = provided["dev.modelmarket.histor/tool-sets"]

    assert declared["mtl"] == "1"
    assert [(row["digest"], row["count"]) for row in declared["sets"]] == [
        (_tool_set_digest(tools), len(tools)) for tools in (keyless, with_key)]
