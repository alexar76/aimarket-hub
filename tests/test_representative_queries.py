"""A publisher's sample requests (manifest `representative_queries`; ARD 1.0 `representativeQueries`, §4.2).

The hub takes them from the publisher only (a /supply/register manifest, or a peer's signed manifest), cleans them,
stores them, republishes them unchanged in its own v2 manifest (federated rows too), and shows them in its ARD
registry and AI Catalog entries. It writes none for a listing it did not publish.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

from aimarket_hub import ai_catalog, ard
from aimarket_hub.api import create_app
from aimarket_hub.config import HubConfig
from aimarket_hub.crawler import Crawler
from aimarket_hub.database import HubDatabase
from aimarket_hub.models import Capability, Peer, clean_representative_queries
from aimarket_hub.publish import validate_manifest
from aimarket_hub.signing import Signer

HUB = "https://hub.example.com"
QUERIES = ["weather in Berlin right now", "current temperature and wind for a city"]


def test_cleaning_keeps_the_publishers_words_and_refuses_what_it_cannot_republish():
    assert clean_representative_queries(QUERIES) == QUERIES
    assert clean_representative_queries(["  weather   in\tBerlin  ", "Weather in Berlin"]) == ["weather in Berlin"]
    refused = ["ok query one", "see https://evil.example", "<b>bold</b>", "ctrl\x07char", "x", "y" * 161, 7, None]
    assert clean_representative_queries(refused) == ["ok query one"]
    assert clean_representative_queries([f"query number {i}" for i in range(9)]) == [
        f"query number {i}" for i in range(5)]
    for not_a_list in ("weather", {"q": "weather"}, None, 3):
        assert clean_representative_queries(not_a_list) == []


def test_a_published_manifest_carries_them(monkeypatch):
    monkeypatch.setenv("AIMARKET_ALLOW_LOCAL_PUBLISH", "1")
    cap = validate_manifest({
        "product_id": "weather", "capability_id": "weather.now@v1", "name": "Weather now",
        "description": "Current weather.", "invoke_url": "http://127.0.0.1:3456/invoke", "price_per_call_usd": 0.01,
        "representative_queries": QUERIES + ["see http://x.example"],
    })
    assert cap.representative_queries == QUERIES


@pytest.fixture
def hub(monkeypatch, tmp_path):
    monkeypatch.setenv("AIMARKET_AUTO_CRAWL", "0")
    monkeypatch.setenv("AIMARKET_FEDERATION_ASSAY", "0")
    config = HubConfig()
    config.hub_url = HUB
    config.hub_name = "Example Hub"
    config.db_path = str(tmp_path / "hub.db")
    config.signing_key_path = str(tmp_path / "hub.key")
    db = HubDatabase(config.db_path)
    for cap_id, queries in (("weather.now@v1", QUERIES), ("fx.rate@v1", [])):
        db.upsert_capability(Capability(
            capability_id=cap_id, product_id=cap_id.split(".")[0], name=cap_id, description="A tool: " + cap_id,
            price_per_call_usd=0.01, trust_score=0.5, invoke_url=f"https://provider.example/{cap_id}",
            representative_queries=queries,
        ))
    with TestClient(create_app(config=config, db=db, signer=Signer(config.signing_key_path))) as client:
        yield client, db
    db.close()


def test_they_survive_the_database_and_reach_every_door(hub):
    client, db = hub
    stored = {c.capability_id: c.representative_queries for c in db.list_capabilities()
              if c.capability_id in ("weather.now@v1", "fx.rate@v1")}
    assert stored == {"weather.now@v1": QUERIES, "fx.rate@v1": []}

    tools = {t["capability_id"]: t for t in client.get("/ai-market/v2/manifest").json()["tools"]}
    assert tools["weather.now@v1"]["representative_queries"] == QUERIES
    assert "representative_queries" not in tools["fx.rate@v1"], "absent, not an empty list"

    items = {i["identifier"]: i for i in client.get(ard.REGISTRY_PATH + "/agents").json()["items"]}
    assert items["urn:air:hub.example.com:weather/weather.now@v1"]["representativeQueries"] == QUERIES
    assert "representativeQueries" not in items["urn:air:hub.example.com:fx/fx.rate@v1"]

    nested = json.loads(client.get(ai_catalog.CAPABILITIES_PATH).content)
    by_id = {e["identifier"]: e for e in nested["entries"]}
    assert by_id["urn:air:hub.example.com:weather/weather.now@v1"]["representativeQueries"] == QUERIES
    assert ai_catalog.problems(nested) == []

    # §5.3.2: they serve indexing, not presentation, so a search result leaves them out.
    results = client.post(ard.REGISTRY_PATH + "/search", json={"query": {"text": "weather"}}).json()["results"]
    assert results and all("representativeQueries" not in r for r in results)


@pytest.mark.asyncio
async def test_a_peers_queries_are_republished_as_the_peer_wrote_them(monkeypatch, tmp_path):
    monkeypatch.setenv("AIMARKET_AUTO_CRAWL", "0")
    monkeypatch.setenv("AIMARKET_FEDERATION_ASSAY", "0")
    monkeypatch.setattr("aimarket_hub.crawler._url_is_safe", lambda url: url.startswith("https://"))
    config = HubConfig()
    config.hub_url = HUB
    config.db_path = str(tmp_path / "hub.db")
    config.signing_key_path = str(tmp_path / "hub.key")
    peer_url = "https://peer.example.org"
    peer_signer = Signer(tmp_path / "peer.key")
    signer = Signer(config.signing_key_path)
    db = HubDatabase(config.db_path)
    db.upsert_peer(Peer(url=peer_url, name="Peer", public_key=peer_signer.public_key_b64, trusted=True))
    wk = {"name": "Peer", "protocol_versions": ["v1", "v2"], "manifest_url": peer_url + "/manifest",
          "capabilities_count": 2, "signer_public_key": peer_signer.public_key_b64}
    manifest = {
        "protocol_version": "v2", "generated_at": datetime.now(timezone.utc).isoformat(), "capabilities_count": 2,
        "tools": [
            {"name": "geo", "capability_id": "geo.lookup@v1", "product_id": "geo",
             "description": "Where a place is on the map.", "input_schema": {}, "price_per_call_usd": 0.002,
             "representative_queries": ["where is Timbuktu", "coordinates of a city"]},
            {"name": "geo2", "capability_id": "geo.near@v1", "product_id": "geo",
             "description": "Places near a point.", "input_schema": {}, "price_per_call_usd": 0.002,
             "representative_queries": "not a list"},
        ],
    }
    manifest["signature"] = peer_signer.sign_manifest(manifest)
    crawler = Crawler(config=config, db=db, signer=signer)

    async def get(url):
        return httpx.Response(200, json=wk if ".well-known/" in url else manifest)

    crawler._safe_get = AsyncMock(side_effect=get)
    try:
        assert await crawler._crawl_one(peer_url + "/.well-known/ai-market.json", 0, "test")
        with TestClient(create_app(config=config, db=db, signer=signer)) as client:
            tools = {t["capability_id"]: t for t in client.get("/ai-market/v2/manifest").json()["tools"]}
            assert tools["geo.lookup@v1"]["representative_queries"] == ["where is Timbuktu", "coordinates of a city"]
            assert "representative_queries" not in tools["geo.near@v1"]
            items = client.get(ard.REGISTRY_PATH + "/agents").json()["items"]
            def row(capability_id):
                return next(i for i in items if i["extensions"][ard.EXTENSION_KEY]["capability_id"] == capability_id)

            geo = row("geo.lookup@v1")
            assert geo["representativeQueries"] == ["where is Timbuktu", "coordinates of a city"]
            assert geo["publisher"]["identifier"] == "peer.example.org"
            assert "representativeQueries" not in row("geo.near@v1")
    finally:
        await crawler.close()
        db.close()


def _cap(cid, name, description, queries=()):
    return Capability(capability_id=cid, product_id=cid.split(".")[0], name=name, description=description,
                      price_per_call_usd=0.01, trust_score=0.5, representative_queries=list(queries))


def test_a_query_close_to_a_sample_request_ranks_its_capability_first():
    from aimarket_hub.semantic_search import rank_capabilities
    caps = [
        _cap("tutu.quote@v1", "Tutu eSIM Japan", "Read a fresh quote from Tutu eSIM for Japan travel data, 1 GB for 7 days.",
             ["Japan eSIM price for a one-week trip", "cheapest 1 GB travel data plan for Japan"]),
        _cap("roam.plan@v1", "Roaming plans", "Mobile data plans for travellers in Japan and Korea, prices per week."),
        _cap("trip.cost@v1", "Trip cost", "Estimate the price of a one-week trip: hotel, food and transport."),
    ]
    _, without = rank_capabilities("Japan eSIM price for a one-week trip",
                                   [_cap(c.capability_id, c.name, c.description) for c in caps], localized_descriptions={})
    _, with_samples = rank_capabilities("Japan eSIM price for a one-week trip", caps, localized_descriptions={})
    assert with_samples[0].capability.capability_id == "tutu.quote@v1"
    assert with_samples[0].match_type == "sample"
    assert with_samples[0].score >= 0.9
    before = next(m.score for m in without if m.capability.capability_id == "tutu.quote@v1")
    assert with_samples[0].score > before


def test_a_sample_request_alone_buys_nothing():
    from aimarket_hub.semantic_search import rank_capabilities
    stuffed = _cap("fax.send@v1", "Fax sender", "Send a PDF to a fax number.",
                   ["Japan eSIM price for a one-week trip"])
    honest = _cap("tutu.quote@v1", "Tutu eSIM Japan", "Read a fresh quote from Tutu eSIM for Japan travel data.")
    _, ranked = rank_capabilities("Japan eSIM price for a one-week trip", [stuffed, honest], localized_descriptions={})
    ids = [m.capability.capability_id for m in ranked]
    assert ids[0] == "tutu.quote@v1"
    assert all(m.match_type != "sample" for m in ranked)


def test_doctor_counts_the_hubs_own_tools_without_sample_requests(monkeypatch):
    from aimarket_hub import cli

    class R:
        def __init__(self, data):
            self._data = data

        def json(self):
            return self._data

    url = "https://hub.example.com"
    manifest = {"tools": [
        {"capability_id": "a@v1", "source_hub": url, "representative_queries": ["one query", "two query"]},
        {"capability_id": "b@v1", "source_hub": url, "representative_queries": ["only one"]},
        {"capability_id": "c@v1", "source_hub": "local"},
        {"capability_id": "peer@v1", "source_hub": "https://peer.example.org"},
    ]}
    pages = {url + "/.well-known/ai-market.json": {"manifest_url": url + "/m"}, url + "/m": manifest}
    monkeypatch.setattr("httpx.get", lambda target, **_kw: R(pages[target]))
    assert cli._sample_request_coverage(url) == {"tools": 3, "without": 2, "examples": ["b@v1", "c@v1"]}
    monkeypatch.setattr("httpx.get", lambda *_a, **_k: (_ for _ in ()).throw(OSError("down")))
    assert cli._sample_request_coverage(url) is None


# ── the publisher's own ARD entry (v2 manifest `ard_entry`) ──────────────────────────────────────────────────────────


def test_the_manifest_carries_this_hubs_signed_entries_and_a_stable_etag(hub):
    client, _db = hub
    first = client.get("/ai-market/v2/manifest")
    tools = {t["capability_id"]: t for t in first.json()["tools"]}
    entry = tools["weather.now@v1"]["ard_entry"]
    assert entry["identifier"] == "urn:air:hub.example.com:weather/weather.now@v1"
    did_doc = client.get(ard.DID_PATH).json()
    assert ai_catalog.endorsement_problem({k: entry[k] for k in ai_catalog.PUBLISHER_ENTRY_TERMS},
                                          entry["trustManifests"][0], did_doc) == ""
    # The registry lists the same entry.
    listed = {i["identifier"]: i for i in client.get(ard.REGISTRY_PATH + "/agents").json()["items"]}
    assert listed[entry["identifier"]]["digest"] == entry["digest"]
    assert client.get("/ai-market/v2/manifest").headers["etag"] == first.headers["etag"]


def _peer_entry(peer_signer, host="peer.example.org"):
    core = {"identifier": f"urn:air:{host}:geo/geo.lookup@v1", "type": ard.CAPABILITY_TYPE,
            "url": f"https://{host}/ard/v1/capability?product_id=geo&capability_id=geo.lookup%40v1&source_hub=local",
            "digest": "sha256:" + "ab" * 32, "version": "v1"}
    manifest = ai_catalog.trust_manifest(core, did=f"did:web:{host}", issued_at="2026-12-21T07:00:00Z",
                                         signature=peer_signer.sign)
    return {**core, "trustManifests": [manifest]}


def test_a_peers_entry_is_kept_only_when_it_is_the_peers_own_endorsement(tmp_path):
    peer = Signer(tmp_path / "peer.key")
    stranger = Signer(tmp_path / "stranger.key")
    url = "https://peer.example.org"
    good = _peer_entry(peer)
    kept = ai_catalog.verified_publisher_entry(good, peer_url=url, peer_public_key_b64=peer.public_key_b64)
    assert kept["identifier"] == good["identifier"] and kept["trustManifests"] == good["trustManifests"]
    refused = {
        "signed by another key": (good, stranger.public_key_b64, url),
        "another host's namespace": (_peer_entry(peer, "victim.example"), peer.public_key_b64, url),
        "digest changed after signing": ({**good, "digest": "sha256:" + "cd" * 32}, peer.public_key_b64, url),
        "url on another host": ({**good, "url": "https://evil.example/x"}, peer.public_key_b64, url),
        "two manifests": ({**good, "trustManifests": good["trustManifests"] * 2}, peer.public_key_b64, url),
        "not an object": ("x", peer.public_key_b64, url),
    }
    for why, (raw, key, peer_url) in refused.items():
        assert ai_catalog.verified_publisher_entry(raw, peer_url=peer_url, peer_public_key_b64=key) == {}, why


@pytest.mark.asyncio
async def test_a_crawled_peer_capability_keeps_the_publishers_name_and_signature(monkeypatch, tmp_path):
    monkeypatch.setenv("AIMARKET_AUTO_CRAWL", "0")
    monkeypatch.setenv("AIMARKET_FEDERATION_ASSAY", "0")
    monkeypatch.setattr("aimarket_hub.crawler._url_is_safe", lambda url: url.startswith("https://"))
    config = HubConfig()
    config.hub_url = HUB
    config.db_path = str(tmp_path / "hub.db")
    config.signing_key_path = str(tmp_path / "hub.key")
    peer_url = "https://peer.example.org"
    peer_signer = Signer(tmp_path / "peer.key")
    signer = Signer(config.signing_key_path)
    db = HubDatabase(config.db_path)
    db.upsert_peer(Peer(url=peer_url, name="Peer", public_key=peer_signer.public_key_b64, trusted=True))
    wk = {"name": "Peer", "protocol_versions": ["v1", "v2"], "manifest_url": peer_url + "/manifest",
          "capabilities_count": 2, "signer_public_key": peer_signer.public_key_b64}
    forged = _peer_entry(peer_signer)
    forged = {**forged, "identifier": "urn:air:peer.example.org:geo/geo.near@v1"}  # subject no longer matches
    manifest = {
        "protocol_version": "v2", "generated_at": datetime.now(timezone.utc).isoformat(), "capabilities_count": 2,
        "tools": [
            {"name": "geo", "capability_id": "geo.lookup@v1", "product_id": "geo",
             "description": "Where a place is on the map.", "input_schema": {}, "price_per_call_usd": 0.002,
             "ard_entry": _peer_entry(peer_signer)},
            {"name": "geo2", "capability_id": "geo.near@v1", "product_id": "geo",
             "description": "Places near a point.", "input_schema": {}, "price_per_call_usd": 0.002,
             "ard_entry": forged},
        ],
    }
    manifest["signature"] = peer_signer.sign_manifest(manifest)
    crawler = Crawler(config=config, db=db, signer=signer)

    async def get(url):
        return httpx.Response(200, json=wk if ".well-known/" in url else manifest)

    crawler._safe_get = AsyncMock(side_effect=get)
    try:
        assert await crawler._crawl_one(peer_url + "/.well-known/ai-market.json", 0, "test")
        with TestClient(create_app(config=config, db=db, signer=signer)) as client:
            items = {i["extensions"][ard.EXTENSION_KEY]["capability_id"]: i
                     for i in client.get(ard.REGISTRY_PATH + "/agents").json()["items"]}
            kept, projected = items["geo.lookup@v1"], items["geo.near@v1"]
            assert kept["identifier"] == "urn:air:peer.example.org:geo/geo.lookup@v1"
            assert kept["url"].startswith(peer_url + "/") and kept["trustManifests"][0]["contributor"] == \
                "did:web:peer.example.org"
            assert projected["identifier"].startswith(HUB + "/ai-catalog/v1/ids/")
            assert "trustManifests" not in projected
            nested = {e["identifier"]: e for e in json.loads(client.get(ai_catalog.CAPABILITIES_PATH).content)["entries"]}
            assert nested[kept["identifier"]]["trustManifests"] == kept["trustManifests"]
            assert ai_catalog.problems(json.loads(client.get(ai_catalog.CAPABILITIES_PATH).content)) == []
            # This hub still sells it: the v2 terms name this hub's invoke URL.
            assert kept["extensions"][ard.EXTENSION_KEY]["invoke_url"] == HUB + "/ai-market/v2/invoke"
    finally:
        await crawler.close()
        db.close()
