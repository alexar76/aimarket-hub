"""One listing with a text member that is not text must not take search down.

Without the protocol schema files (a hub installed from the wheel has none) a peer's manifest
is checked for three top-level members only. A tool with "description": null was indexed as it
was, and from then on every search with words in it raised TypeError: /search?intent=…, the
MCP door, ARD and A2A search all answered 500 until someone removed the row, while a search
with no words still worked and hid the fault from a health check.
"""
from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient

from aimarket_hub import validator
from aimarket_hub.api import create_app
from aimarket_hub.config import HubConfig
from aimarket_hub.crawler import Crawler
from aimarket_hub.database import HubDatabase
from aimarket_hub.models import Capability
from aimarket_hub.semantic_search import rank_capabilities
from aimarket_hub.signing import Signer

PEER = "https://peer.example"


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setenv("AIFACTORY_CRYPTO_ENABLED", "0")
    config = HubConfig()
    config.db_path = str(tmp_path / "hub.db")
    config.signing_key_path = str(tmp_path / "key")
    db = HubDatabase(config.db_path)
    signer = Signer(config.signing_key_path)
    return create_app(config=config, db=db, signer=signer), db, config, signer


@pytest.mark.parametrize("bad", [None, 7, ["a", "list"], {"an": "object"}, True])
@pytest.mark.asyncio
async def test_a_peer_tool_with_a_description_that_is_not_text_is_indexed_as_empty_text(hub, bad):
    _app, db, config, signer = hub
    crawler = Crawler(config=config, db=db, signer=signer)
    try:
        crawler._index_manifest_capabilities({"tools": [
            {"capability_id": "weather.read@v1", "product_id": "p", "name": bad, "description": bad,
             "price_per_call_usd": 0.01, "input_schema": bad, "output_schema": bad},
            {"capability_id": "tides.read@v1", "product_id": "p", "name": "tides", "description": "Tide tables",
             "price_per_call_usd": 0.01},
        ]}, PEER, "Peer")
    finally:
        await crawler.close()
    row = db.get_capability("p", "weather.read@v1", PEER)
    assert row is not None
    kept = bad if isinstance(bad, dict) else {}       # a schema that is an object stays; anything else is {}
    assert (row.description, row.input_schema, row.output_schema) == ("", kept, kept)
    assert isinstance(row.name, str)
    _, matches = rank_capabilities("tide tables", db.list_capabilities(source_hub=PEER))
    assert [m.capability.capability_id for m in matches][:1] == ["tides.read@v1"]


def test_a_null_already_in_a_row_does_not_break_search(hub):
    """What an older hub stored is still in the table after the upgrade."""
    app, db, _config, _signer = hub
    for cid, text in (("weather.read@v1", "Weather"), ("tides.read@v1", "Tide tables")):
        db.upsert_capability(Capability(capability_id=cid, product_id="p", name=cid, description=text,
                                        price_per_call_usd=0.0, source_hub="local", source_hub_name="local",
                                        invoke_url="http://provider.test/invoke", trust_score=0.9))
    db._conn.execute("UPDATE capabilities SET description=NULL WHERE capability_id='weather.read@v1'")
    db._conn.commit()
    assert db.get_capability("p", "weather.read@v1").description == ""
    with TestClient(app) as client:
        found = client.get("/ai-market/v2/search", params={"intent": "tide tables"})
        assert found.status_code == 200, found.text
        browse = client.get("/ai-market/v2/search")
        assert browse.status_code == 200


def test_ranking_reads_a_capability_object_that_holds_none():
    listing = Capability(capability_id="x@v1", product_id="p", name=None, description=None,   # type: ignore[arg-type]
                         price_per_call_usd=0.0, source_hub="local", source_hub_name="local")
    other = Capability(capability_id="tides.read@v1", product_id="p", name="tides", description="Tide tables",
                       price_per_call_usd=0.0, source_hub="local", source_hub_name="local")
    _, matches = rank_capabilities("tide tables", [listing, other])
    assert matches and matches[0].capability.capability_id == "tides.read@v1"


def test_missing_schema_files_are_said_once(monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(validator, "_SCHEMA_DIR", tmp_path / "nowhere")
    monkeypatch.setattr(validator, "_missing_logged", set())
    with caplog.at_level(logging.WARNING, logger=validator.__name__):
        assert validator.validate_manifest({"protocol_version": "v2", "tools": [], "signature": {"value": "x"}}) is not None
        validator.validate_manifest({"protocol_version": "v2", "tools": [], "signature": {"value": "x"}})
        validator.validate_well_known({})
    said = [r.getMessage() for r in caplog.records if "protocol schema" in r.getMessage()]
    assert len(said) == 2 and "manifest.json" in said[0] and "well-known.json" in said[1]
    assert "AIMARKET_SCHEMA_DIR" in said[0]
