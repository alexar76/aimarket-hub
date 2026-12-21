"""ARD 1.0 conformance: what the hub serves, checked against the specification's own schemas.

The schemas are vendored, unchanged, in docs/ard-conformance/ard-1.0/ (ards-project/ard-spec at
26273d71, 2026-12-17): ``ard-entry.schema.json`` (JSON Schema, authoritative for entries and the
well-known document), ``ard.cddl`` with ``ai-catalog.cddl`` (CDDL), ``ard.openapi.yaml``.

* Every entry the hub serves, in its well-known document, in its nested capabilities catalogue,
  in search results and in list items, validates against ``ArdEntry``; the well-known document
  validates against ``ArdManifest``. A search result keeps ``score`` and ``source`` beside the
  entry's terms (§5.3.2), so it is validated with those two removed.
* The same documents validate against the CDDL when the reference Ruby tool is installed
  (``gem install --user-install cddl``); otherwise that test is skipped. The tool cannot process
  the grammar as published (a group choice inside an unwrapped group), so the check uses the
  equivalent form docs/ard-conformance/checkable_grammar.py writes.

``docs/ard-conformance/make_samples.py`` writes the same responses to ``samples/`` and
``check.sh`` runs the CDDL check on them by hand.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from aimarket_hub import ai_catalog, ard
from aimarket_hub.api import create_app
from aimarket_hub.config import HubConfig
from aimarket_hub.database import HubDatabase
from aimarket_hub.models import Capability
from aimarket_hub.signing import Signer

SCHEMAS = Path(__file__).resolve().parent.parent / "docs" / "ard-conformance" / "ard-1.0"
HUB = "https://hub.example.com"


def responses(client) -> dict[str, object]:
    """The ARD documents a client reads from a hub, by sample name (make_samples.py writes these)."""
    search_request = {"query": {"text": "weather forecast for a city",
                                "filter": {"$.trustManifests[*].contributor": ["did:web:hub.example.com"]}},
                      "federation": "auto", "pageSize": 2}
    out: dict[str, object] = {
        "well-known": json.loads(client.get(ard.WELL_KNOWN_PATH).content),
        "capabilities": json.loads(client.get(ai_catalog.CAPABILITIES_PATH).content),
        "agents": client.get(ard.REGISTRY_PATH + "/agents", params={"pageSize": 2}).json(),
        "search-request": search_request,
        "search-response": client.post(ard.REGISTRY_PATH + "/search", json=search_request).json(),
        "explore-request": {"resultType": {"facets": [{"field": "type"}, {"field": "publisher"}]}},
    }
    out["explore-response"] = client.post(ard.REGISTRY_PATH + "/explore", json=out["explore-request"]).json()
    out["error"] = client.post(ard.REGISTRY_PATH + "/search", json={"query": {}}).json()
    return out


def build_hub(tmp: Path, monkeypatch=None):
    env = {"AIMARKET_AUTO_CRAWL": "0", "AIMARKET_FEDERATION_ASSAY": "0"}
    for key, value in env.items():
        if monkeypatch is not None:
            monkeypatch.setenv(key, value)
        else:
            os.environ[key] = value
    config = HubConfig()
    config.hub_url = HUB
    config.hub_name = "Example Hub"
    config.db_path = str(tmp / "hub.db")
    config.signing_key_path = str(tmp / "hub.key")
    db = HubDatabase(config.db_path)
    for cap_id, product, name, description in (
        ("weather.now@v1", "weather", "Weather now", "Current weather for a city: temperature and wind."),
        ("weather.forecast@v1", "weather", "Forecast", "A three-day weather forecast for a city."),
        ("fx.rate@v1", "fx", "FX rate", "Foreign exchange rate between two currencies."),
    ):
        db.upsert_capability(Capability(
            capability_id=cap_id, product_id=product, name=name, description=description,
            price_per_call_usd=0.01, trust_score=0.5, invoke_url=f"https://provider.example/{cap_id}",
            input_schema={"type": "object", "properties": {"city": {"type": "string"}}},
        ))
    return TestClient(create_app(config=config, db=db, signer=Signer(config.signing_key_path))), db


@pytest.fixture(scope="module")
def served(tmp_path_factory):
    monkeypatch = pytest.MonkeyPatch()
    client, db = build_hub(tmp_path_factory.mktemp("hub"), monkeypatch)
    try:
        with client:
            yield responses(client)
    finally:
        db.close()
        monkeypatch.undo()


def _validator(definition: str) -> Draft202012Validator:
    schema = json.loads((SCHEMAS / "ard-entry.schema.json").read_text(encoding="utf-8"))
    return Draft202012Validator({**schema, "$ref": f"#/$defs/{definition}"})


def _errors(validator: Draft202012Validator, instance) -> list[str]:
    return [f"{'/'.join(map(str, e.absolute_path))}: {e.message}" for e in validator.iter_errors(instance)]


def test_well_known_and_nested_documents_validate_as_ard_manifests(served):
    manifest = _validator("ArdManifest")
    for name in ("well-known", "capabilities"):
        assert _errors(manifest, served[name]) == [], name
        assert served[name]["entries"]


def test_every_entry_validates_as_an_ard_entry(served):
    entry = _validator("ArdEntry")
    entries = [*served["well-known"]["entries"], *served["capabilities"]["entries"], *served["agents"]["items"],
               *({k: v for k, v in r.items() if k not in ("score", "source")}
                 for r in served["search-response"]["results"])]
    assert served["search-response"]["results"], "the search sample returns results"
    for item in entries:
        assert _errors(entry, item) == [], item["identifier"]
        assert ard.urn_publisher(item["identifier"]) or item["identifier"].startswith(HUB), item["identifier"]


def test_a_broken_entry_is_refused_by_the_same_schema(served):
    entry = _validator("ArdEntry")
    sample = json.loads(json.dumps(served["agents"]["items"][0]))
    both = {**sample, "data": {}}
    assert _errors(entry, both), "url and data together"
    no_contributor = json.loads(json.dumps(sample))
    del no_contributor["trustManifests"][0]["contributor"]
    assert _errors(entry, no_contributor), "a manifest without contributor"
    extra = json.loads(json.dumps(sample))
    extra["trustManifests"][0]["identity"] = "did:web:x"
    assert _errors(entry, extra), "a trust manifest is a closed map"


def _cddl() -> str | None:
    for candidate in (os.environ.get("CDDL_RB"), shutil.which("cddl"),
                      *map(str, Path.home().glob(".gem/ruby/*/bin/cddl"))):
        if candidate and Path(candidate).exists():
            return candidate
    return None


def grammar(start: str) -> str:
    """ard.cddl and ai-catalog.cddl in the form the Ruby tool processes (checkable_grammar.py)."""
    spec = importlib.util.spec_from_file_location("checkable_grammar", SCHEMAS.parent / "checkable_grammar.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.checkable(SCHEMAS, start)


#: sample name → the CDDL rule it must match
CDDL_RULES = {
    "well-known": "ard-manifest",
    "capabilities": "ard-manifest",
    "agents": "list-response",
    "search-request": "search-request",
    "search-response": "search-response",
    "explore-request": "explore-request",
    "explore-response": "explore-response",
    "error": "error-response",
}


@pytest.mark.skipif(_cddl() is None, reason="the CDDL tool is not installed (gem install --user-install cddl)")
@pytest.mark.parametrize("name", sorted(CDDL_RULES))
def test_responses_validate_against_the_cddl(served, name, tmp_path):
    rules = tmp_path / "ard.cddl"
    rules.write_text(grammar(CDDL_RULES[name]), encoding="utf-8")
    instance = tmp_path / "instance.json"
    instance.write_text(json.dumps(served[name]), encoding="utf-8")
    result = subprocess.run([_cddl(), str(rules), "validate", str(instance)], capture_output=True, text=True,
                            timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(_cddl() is None, reason="the CDDL tool is not installed (gem install --user-install cddl)")
def test_the_cddl_check_refuses_a_score_of_101(served, tmp_path):
    rules = tmp_path / "ard.cddl"
    rules.write_text(grammar("search-response"), encoding="utf-8")
    broken = json.loads(json.dumps(served["search-response"]))
    broken["results"][0]["score"] = 101
    instance = tmp_path / "instance.json"
    instance.write_text(json.dumps(broken), encoding="utf-8")
    result = subprocess.run([_cddl(), str(rules), "validate", str(instance)], capture_output=True, text=True,
                            timeout=120)
    assert result.returncode != 0
