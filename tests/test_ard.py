"""The ARD door (aimarket_hub/ard.py, hub_routes/ard.py, docs/ard.md), against ARD 1.0.

What a client that knows only Agentic Resource Discovery 1.0 (ards-project/ard-spec,
spec/ard.md, released 2026-12-17) gets from this hub:

* the well-known document: ``/.well-known/ard.json`` is the hub's AI Catalog document, the same
  bytes as ``/.well-known/ai-catalog.json`` (§5.1), with ``rel="ard"`` and ``rel="ai-catalog"``
  Links on ``HEAD /``;
* identifiers in the form ``urn:air:<publisher>:<name>[:<kind>]`` (Appendix C);
* every digest equals the SHA-256 of the bytes served at the entry's ``url``;
* ``trustManifests`` (§4.5): the contributor is the hub's did:web, which denotes the URN's
  publisher domain, and the signature verifies under the DID document the hub serves;
* lookup: ``POST /search`` (results are entries with ``score`` and ``source``, ``pageToken``),
  JSONPath path keys in the ARD Filter Path Profile, ``POST /explore``, and ``GET /agents``
  (``items``, ``total``, the Appendix A filter expression); errors carry ``errorCode`` and
  ``message``;
* a federated listing is named after the peer that publishes it and goes unsigned.
"""
from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock
from urllib.parse import urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from aimarket_hub import ai_catalog, ard
from aimarket_hub.api import create_app
from aimarket_hub.config import HubConfig
from aimarket_hub.crawler import Crawler
from aimarket_hub.database import HubDatabase
from aimarket_hub.models import Capability, Peer
from aimarket_hub.signing import Signer

HUB = "https://hub.example.com"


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
    signer = Signer(config.signing_key_path)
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
    with TestClient(create_app(config=config, db=db, signer=signer)) as client:
        yield client, signer, db
    db.close()


def _manifest(client):
    response = client.get(ard.WELL_KNOWN_PATH)
    assert response.status_code == 200, response.text
    return response, json.loads(response.content)


def _path(url: str) -> str:
    parsed = urlparse(url)
    return parsed.path + (f"?{parsed.query}" if parsed.query else "")


def _search(client, body):
    return client.post(ard.REGISTRY_PATH + "/search", json=body)


def _did_document(client):
    response = client.get(ard.DID_PATH)
    assert response.status_code == 200
    assert response.headers["content-type"] == ard.DID_MEDIA_TYPE
    return response.json()


def _publisher_manifest(entry):
    """The element of trustManifests whose contributor denotes the URN's publisher (§4.5.1)."""
    publisher = ard.urn_publisher(entry["identifier"])
    found = [m for m in entry.get("trustManifests", []) if m["contributor"] == "did:web:" + publisher]
    assert len(found) == 1, entry
    return found[0]


# ── the well-known document ───────────────────────────────────


def test_well_known_document_is_the_ai_catalog_document(hub):
    client, _signer, _db = hub
    response, document = _manifest(client)
    # §5.1: an application/ai-catalog+json document; a consumer reads both names.
    assert response.headers["content-type"] == "application/ai-catalog+json"
    assert ard.MANIFEST_MEDIA_TYPE == ai_catalog.MEDIA_TYPE
    assert "max-age=" in response.headers["cache-control"]
    assert response.headers["access-control-allow-origin"] == "*"
    assert response.content == client.get(ai_catalog.WELL_KNOWN_PATH).content
    assert document["specVersion"] == ai_catalog.SPEC_VERSION
    assert ai_catalog.problems(document) == []
    types = [e["type"] for e in document["entries"]]
    assert ard.REGISTRY_TYPE in types and ard.MCP_CARD_TYPE in types and ard.A2A_CARD_TYPE in types
    registry = next(e for e in document["entries"] if e["type"] == ard.REGISTRY_TYPE)
    assert registry["url"] == HUB + ard.REGISTRY_PATH
    assert registry["identifier"] == "urn:air:hub.example.com:registry/catalogue"
    for entry in document["entries"]:
        assert ard.urn_publisher(entry["identifier"]) == "hub.example.com"
        assert ("url" in entry) != ("data" in entry), "exactly one of url or data (§4.3)"
        assert "trustManifest" not in entry, "ARD 1.0 names the term trustManifests"
        if "former-identifier" in entry["tags"]:
            assert "representativeQueries" not in entry, "a former name is not a second resource to find"
        else:
            assert 2 <= len(entry["representativeQueries"]) <= 5
    assert sorted(e["identifier"] for e in document["entries"]) == sorted([
        "urn:air:hub.example.com:mcp/gateway", "urn:air:hub.example.com:mcp:gateway",
        "urn:air:hub.example.com:agent/a2a", "urn:air:hub.example.com:catalog/capabilities",
        "urn:air:hub.example.com:registry/catalogue", "urn:air:hub.example.com:index/agent-marketplace"])

    etag = response.headers["etag"]
    assert client.get(ard.WELL_KNOWN_PATH, headers={"If-None-Match": etag}).status_code == 304
    assert client.head(ard.WELL_KNOWN_PATH).status_code == 200
    assert client.get(ard.WELL_KNOWN_PATH).content == response.content


def test_root_carries_both_link_relations(hub):
    client, _signer, _db = hub
    links = client.head("/").headers.get_list("link")
    assert f'<{HUB}{ard.WELL_KNOWN_PATH}>; rel="ard"' in links
    assert f'<{HUB}{ai_catalog.WELL_KNOWN_PATH}>; rel="ai-catalog"' in links
    assert "link" not in {k.lower() for k in client.get("/ai-market/v2/health").headers}


def test_card_digests_pin_the_bytes_the_hub_serves(hub):
    client, _signer, _db = hub
    _response, document = _manifest(client)
    pinned = [e for e in document["entries"] if "digest" in e]
    assert {e["type"] for e in pinned} == {ard.A2A_CARD_TYPE, ard.MCP_CARD_TYPE}
    for entry in pinned:
        served = client.get(_path(entry["url"])).content
        assert entry["digest"] == "sha256:" + hashlib.sha256(served).hexdigest(), entry["url"]
    discovery = next(e for e in document["entries"] if e["type"] == ard.DISCOVERY_DOCUMENT_TYPE)
    assert "digest" not in discovery
    assert client.get(_path(discovery["url"])).status_code == 200


def test_mcp_entry_names_the_server_card_with_a_structured_endpoint(hub):
    client, _signer, _db = hub
    _response, document = _manifest(client)
    mcp = next(e for e in document["entries"] if e["type"] == ard.MCP_CARD_TYPE)
    assert mcp["url"] == HUB + ard.MCP_SERVER_CARD_PATH
    # Appendix C: the namespace moved into the name (3.26.3); "mcp:gateway" reads as name "mcp", kind "gateway".
    assert mcp["identifier"] == "urn:air:hub.example.com:mcp/gateway"
    card = client.get(ard.MCP_SERVER_CARD_PATH).json()
    assert [(r["type"], r["url"]) for r in card["remotes"]] == [("streamable-http", HUB + "/mcp")]
    assert client.get(ard.LEGACY_MCP_CARD_PATH).status_code == 200


def test_the_server_card_keeps_its_former_name_for_clients_that_pin_it(hub):
    """The AID interop tester pins urn:air:<host>:mcp:gateway and wants exactly one entry with it, of
    the server card's type, url and a digest of the bytes served there."""
    client, _signer, _db = hub
    _response, document = _manifest(client)
    current, former = (e for e in document["entries"] if e["type"] == ard.MCP_CARD_TYPE)
    assert [e["identifier"] for e in document["entries"]].count("urn:air:hub.example.com:mcp:gateway") == 1
    assert former["identifier"] == "urn:air:hub.example.com:mcp:gateway"
    assert (former["url"], former["digest"]) == (current["url"], current["digest"])
    assert former["digest"] == ard.digest(client.get(ard.MCP_SERVER_CARD_PATH).content)
    assert former["metadata"] == {"replacedBy": current["identifier"]}
    assert not {"displayName", "description", "version"} & set(former), "the card states them"
    assert "trustManifests" in former, "signed like every entry the hub publishes"


def test_ard_and_ai_catalog_name_the_same_server_card_path():
    assert ai_catalog.SERVER_CARD_PATH == ard.MCP_SERVER_CARD_PATH


# ── trustManifests and did:web ────────────────────────────────


def test_trust_manifests_verify_under_the_served_did_document(hub):
    client, signer, _db = hub
    document = _did_document(client)
    assert document["id"] == "did:web:hub.example.com"
    method = document["verificationMethod"][0]
    assert base64.b64encode(ard.b64url_decode(method["publicKeyJwk"]["x"])).decode() == signer.public_key_b64

    _response, catalogue = _manifest(client)
    signed = [e for e in catalogue["entries"] if "trustManifests" in e]
    assert len(signed) == len(catalogue["entries"]), "every entry the hub publishes carries its publisher manifest"
    for entry in signed:
        manifest = _publisher_manifest(entry)
        assert manifest["signature"]["signer"] == manifest["contributor"], "§4.5.1"
        assert manifest["trustSchema"]["identifier"] == ai_catalog.PROFILE_EDDSA, "§4.5.2: the framework is declared"
        assert set(manifest) <= {"contributor", "subject", "signature", "trustSchema"}, "closed map (§D.1)"
        assert ai_catalog.endorsement_problem(entry, manifest, document) == ""


def test_a_changed_trust_manifest_no_longer_verifies(hub):
    client, _signer, _db = hub
    document = _did_document(client)
    _response, catalogue = _manifest(client)
    entry = next(e for e in catalogue["entries"] if "trustManifests" in e)
    manifest = _publisher_manifest(entry)
    for mutate in (
        lambda m: m["subject"].__setitem__("digest", "sha256:" + "00" * 32),
        lambda m: m["subject"].__setitem__("identifier", "urn:air:evil.example:agent/a2a"),
        lambda m: m.__setitem__("contributor", "did:web:evil.example"),
        lambda m: m["signature"].__setitem__("issuedAt", "2000-01-01T00:00:00Z"),
        lambda m: m["trustSchema"].__setitem__("version", "2"),
    ):
        changed = json.loads(json.dumps(manifest))
        mutate(changed)
        assert ai_catalog.endorsement_problem(entry, changed, document) != ""


def test_no_did_web_off_an_https_origin_root():
    assert ard.did_web("https://hub.example.com") == "did:web:hub.example.com"
    assert ard.did_web("https://hub.example.com/") == "did:web:hub.example.com"
    assert ard.did_web("https://hub.example.com:8443") == "did:web:hub.example.com%3A8443"
    assert ard.did_web("https://example.com/hub") == ""
    assert ard.did_web("http://localhost:9083") == ""


# ── the registry: search ──────────────────────────────────────


def test_search_returns_scored_signed_entries_whose_descriptor_matches_the_digest(hub):
    client, _signer, _db = hub
    document = _did_document(client)
    response = _search(client, {"query": {"text": "weather forecast for a city"}})
    assert response.status_code == 200, response.text
    results = response.json()["results"]
    ids = [r["identifier"] for r in results]
    assert "urn:air:hub.example.com:weather/weather.forecast@v1" in ids
    assert results[0]["score"] >= results[-1]["score"]
    for item in results:
        assert isinstance(item["score"], int) and 0 <= item["score"] <= 100
        assert item["source"] == HUB + ard.REGISTRY_PATH, "§5.3.2: the registry base URL"
        assert item["type"] == ard.CAPABILITY_TYPE
        assert "metadata" not in item, "ARD 1.0 metadata takes scalars; v2 terms go under extensions"
        terms = item["extensions"][ard.EXTENSION_KEY]
        assert terms["price_per_call_usd"] == "0.01", "decimal string, as the AI Catalog door writes it"
        descriptor = client.get(_path(item["url"]))
        assert descriptor.status_code == 200
        assert descriptor.headers["content-type"] == ard.CAPABILITY_TYPE
        assert item["digest"] == "sha256:" + hashlib.sha256(descriptor.content).hexdigest()
        body = json.loads(descriptor.content)
        assert body["identifier"] == item["identifier"]
        assert body["invoke"]["url"] == HUB + "/ai-market/v2/invoke"
        # §5.3.2: a result is an entry, so it carries version and its publisher manifest, and a
        # client verifies the signature on the result it holds.
        assert "version" in item
        result_entry = {k: v for k, v in item.items() if k not in ("score", "source")}
        assert ai_catalog.endorsement_problem(result_entry, _publisher_manifest(item), document) == ""


def test_search_requires_text_and_refuses_what_it_does_not_evaluate(hub):
    client, _signer, _db = hub
    cases = [
        ({"query": {}}, "query.text is required"),
        ({"query": {"text": "weather", "filter": {"okf:regulatoryZone": ["JP"]}}}, "unsupported filter key"),
        ({"query": {"text": "weather", "filter": {"trustManifest.identity": "did:web:x"}}}, "trustManifests"),
        ({"query": {"text": "weather", "filter": {"type": []}}}, "non-empty array"),
        ({"query": {"text": "weather", "filter": {"$": "x"}}}, "bare root"),
        ({"query": {"text": "weather", "filter": {"$..type": "x"}}}, "descendant"),
        ({"query": {"text": "weather", "filter": {"$.trustManifests[0].contributor": "x"}}}, "index or slice"),
        ({"query": {"text": "weather", "filter": {"$.tags[?@ == 'x']": "x"}}}, "filter selector"),
        ({"query": {"text": "weather", "filter": {"$.tags['a','b']": "x"}}}, "several selectors"),
        ({"query": {"text": "weather", "filter": {"$[*].x": "x"}}}, "first segment"),
        ({"query": {"text": "weather", "filter": {"$.": "x"}}}, "not a well-formed"),
        ({"query": {"text": "weather", "@context": 5}}, "@context"),
        ({"query": {"text": "weather"}, "federation": "everywhere"}, "federation must be"),
        ({"query": {"text": "weather"}, "pageSize": -1}, "from 0 to 100"),
        ({"query": {"text": "weather"}, "pageSize": 101}, "from 0 to 100"),
        ({"query": {"text": "weather"}, "pageToken": "not-a-token"}, "not one this registry issued"),
    ]
    for body, detail in cases:
        response = _search(client, body)
        assert response.status_code == 400, body
        assert response.headers["content-type"] == ard.ERROR_MEDIA_TYPE
        error = response.json()
        assert error["errorCode"] == "INVALID_ARGUMENT" and isinstance(error["message"], str)
        assert detail in error["message"], (body, error["message"])
    raw = client.post(ard.REGISTRY_PATH + "/search", content=b"{not json",
                      headers={"Content-Type": "application/json"})
    assert raw.status_code == 400 and raw.json()["errorCode"] == "INVALID_ARGUMENT"


def test_search_pages_are_bound_to_their_query(hub):
    client, _signer, _db = hub
    first = _search(client, {"query": {"text": "weather"}, "pageSize": 1}).json()
    assert len(first["results"]) == 1 and "pageToken" in first and "nextPageToken" not in first
    second = _search(client, {"query": {"text": "weather"}, "pageSize": 1,
                              "pageToken": first["pageToken"]}).json()
    assert second["results"][0]["identifier"] != first["results"][0]["identifier"]
    other = _search(client, {"query": {"text": "exchange rate"}, "pageSize": 1,
                             "pageToken": first["pageToken"]})
    assert other.status_code == 400 and "different query" in other.json()["message"]


def test_search_filters_and_federation_modes(hub):
    client, _signer, _db = hub
    fx = "urn:air:hub.example.com:fx/fx.rate@v1"
    only_fx = _search(client, {"query": {"text": "weather rate", "filter": {"identifier": fx}}}).json()["results"]
    assert [r["identifier"] for r in only_fx] in ([], [fx])
    assert _search(client, {"query": {"text": "weather", "filter": {"identifier": fx.upper()}}}).json()["results"] == [], \
        "identifiers compare case-sensitively (Appendix C)"
    none = _search(client, {"query": {"text": "weather", "filter": {"publisher": "elsewhere.example"}}})
    assert none.json()["results"] == []
    assert _search(client, {"query": {"text": "weather"}, "federation": "referrals"}).json()["referrals"] == []
    assert "referrals" not in _search(client, {"query": {"text": "weather"}, "federation": "none"}).json()
    with_context = _search(client, {"query": {"@context": {"okf": "https://openknowledgeformat.org/ns#"},
                                              "text": "weather"}})
    assert with_context.status_code == 200


def test_search_path_keys(hub):
    client, _signer, _db = hub
    weather = {"query": {"text": "weather"}}
    everything = {r["identifier"] for r in _search(client, weather).json()["results"]}
    assert everything
    for key, value, expect_all in (
        ("$.trustManifests[*].contributor", "did:web:hub.example.com", True),
        ("$['trustManifests'][*]['contributor']", "did:web:hub.example.com", True),
        ("$.trustManifests[*].contributor", "did:web:evil.example", False),
        ("$.extensions['dev.modelmarket.aimarket'].product_id", "weather", None),
        ("$.extensions.*.access_mode", "paid", None),
        ("$.trustManifests", "did:web:hub.example.com", False),  # an array equals no string
    ):
        body = {"query": {"text": "weather", "filter": {key: [value]}}}
        response = _search(client, body)
        assert response.status_code == 200, (key, response.text)
        got = {r["identifier"] for r in response.json()["results"]}
        if expect_all is True:
            assert got == everything, key
        elif expect_all is False:
            assert got == set(), key
        else:
            assert got and got <= everything, key
    product = _search(client, {"query": {"text": "weather", "filter": {
        "$.extensions['dev.modelmarket.aimarket'].product_id": "weather"}}}).json()["results"]
    assert all(":weather/" in r["identifier"] for r in product)


def test_path_parser_follows_rfc_9535_for_the_profile():
    assert ard.parse_path("$.a.b") == [("name", "a"), ("name", "b")]
    assert ard.parse_path("$['okf:taxonomy'][*]") == [("name", "okf:taxonomy"), ("wild", None)]
    assert ard.parse_path('$["a\\u0041"].*') == [("name", "aA"), ("wild", None)]
    assert ard.parse_path("$[ 'a' ]") == [("name", "a")]
    for bad in ("$", "$.", "$.1a", "$['a'", "$['a\\x']", "$['a'].[*]", "a.b", "$.a b"):
        with pytest.raises(ard.ArdError):
            ard.parse_path(bad)


# ── the registry: list and explore ────────────────────────────


def test_agents_lists_items_with_a_total(hub):
    client, _signer, _db = hub
    response = client.get(ard.REGISTRY_PATH + "/agents")
    assert response.status_code == 200
    page = response.json()
    assert set(page) == {"items", "total"}
    ids = [e["identifier"] for e in page["items"]]
    assert ids == sorted(ids) and len(ids) == 3 == page["total"]
    for item in page["items"]:
        assert {"identifier", "type", "url", "version"} <= set(item)
    paged = client.get(ard.REGISTRY_PATH + "/agents", params={"pageSize": 2}).json()
    assert paged["total"] == 3
    rest = client.get(ard.REGISTRY_PATH + "/agents", params={"pageSize": 2, "pageToken": paged["pageToken"]}).json()
    assert [e["identifier"] for e in paged["items"] + rest["items"]] == ids
    assert "pageToken" not in rest


def test_agents_filter_expression(hub):
    client, _signer, _db = hub

    def listed(**params):
        response = client.get(ard.REGISTRY_PATH + "/agents", params=params)
        assert response.status_code == 200, response.text
        return [e["identifier"] for e in response.json()["items"]]

    all_ids = listed()
    weather = [i for i in all_ids if ":weather/" in i]
    assert listed(filter=f"type = '{ard.CAPABILITY_TYPE}'") == all_ids
    assert listed(filter="displayName = 'forecast'") == [i for i in all_ids if "forecast" in i]
    assert listed(filter="publisherId = 'hub.example.com' AND displayName = 'weather'") == \
        [i for i in all_ids if "weather.now" in i]
    assert listed(filter="publisherId = 'elsewhere.example,hub.example.com'") == all_ids, "comma = OR"
    assert listed(filter="publisherId = 'elsewhere.example'") == []
    assert listed(orderBy="identifier DESC") == list(reversed(all_ids))
    tools = {e["identifier"]: e["capabilities"][0]
             for e in client.get(ard.REGISTRY_PATH + "/agents").json()["items"]}
    legacy = client.get(ard.REGISTRY_PATH + "/agents", params=[("capabilities", tools[i]) for i in weather])
    assert [e["identifier"] for e in legacy.json()["items"]] == weather, "repeated term parameter = OR"
    for params, detail in (
        ({"filter": "createdAfter > '2026-01-01'"}, "creation or update time"),
        ({"filter": "color = 'blue'"}, "unsupported filter field"),
        ({"filter": "type"}, "field = 'value'"),
        ({"orderBy": "price"}, "orderBy"),
        ({"color": "blue"}, "unsupported filter key"),
    ):
        response = client.get(ard.REGISTRY_PATH + "/agents", params=params)
        assert response.status_code == 400, params
        assert detail in response.json()["message"], (params, response.json())


def test_explore_counts_facets(hub):
    client, _signer, _db = hub
    response = client.post(ard.REGISTRY_PATH + "/explore", json={
        "resultType": {"facets": [{"field": "type"}, {"field": "publisher", "limit": 1},
                                  {"field": "$.trustManifests[*].contributor"},
                                  {"field": "version", "minCount": 4}]}})
    assert response.status_code == 200, response.text
    facets = response.json()["facets"]
    assert facets["type"]["buckets"] == [{"value": ard.CAPABILITY_TYPE, "count": 3}]
    assert facets["publisher"]["buckets"] == [{"value": "hub.example.com", "count": 3}]
    assert facets["$.trustManifests[*].contributor"]["buckets"] == [{"value": "did:web:hub.example.com", "count": 3}]
    assert facets["version"]["buckets"] == []
    bad = client.post(ard.REGISTRY_PATH + "/explore", json={"resultType": {"facets": [{"field": "price"}]}})
    assert bad.status_code == 400 and bad.json()["errorCode"] == "INVALID_ARGUMENT"


def test_every_registry_error_has_the_ard_shape(hub):
    client, _signer, _db = hub
    wrong_method = client.get(ard.REGISTRY_PATH + "/search")
    assert wrong_method.status_code == 405 and wrong_method.headers["allow"] == "POST"
    assert wrong_method.json() == {"errorCode": "METHOD_NOT_ALLOWED", "message": wrong_method.json()["message"]}
    unknown = client.post(ard.REGISTRY_PATH + "/nothing-here", json={})
    assert unknown.status_code == 404 and set(unknown.json()) == {"errorCode", "message"}
    # The real routes still answer.
    assert client.get(ard.REGISTRY_PATH).status_code == 200
    assert client.post(ard.REGISTRY_PATH + "/search", json={"query": {"text": "weather"}}).status_code == 200


def test_a_failure_inside_a_registry_route_is_a_500_in_the_ard_shape(hub, monkeypatch):
    client, _signer, _db = hub
    monkeypatch.setattr(ard, "matches_filter", lambda *_a, **_k: 1 / 0)
    response = client.post(ard.REGISTRY_PATH + "/search", json={"query": {"text": "weather"}})
    assert response.status_code == 500
    assert response.json() == {"errorCode": "INTERNAL_ERROR", "message": "the registry could not answer this request"}


def test_descriptor_of_an_unknown_capability_is_an_error(hub):
    client, _signer, _db = hub
    response = client.get(ard.REGISTRY_PATH + "/capability",
                          params={"product_id": "nope", "capability_id": "nope@v1"})
    assert response.status_code == 404
    assert response.json()["errorCode"] == "NOT_FOUND"


def test_registry_describes_itself(hub):
    client, _signer, _db = hub
    info = client.get(ard.REGISTRY_PATH).json()
    assert info["spec"] == "ARD 1.0"
    assert info["endpoints"]["search"]["url"] == HUB + ard.REGISTRY_PATH + "/search"
    assert info["signing"]["contributor"] == "did:web:hub.example.com"
    assert info["protocol"] == "aimarket-v2"


# ── names and federated listings ──────────────────────────────


def test_urn_components_cannot_be_split_by_an_odd_id():
    name = ard.urn("Hub.Example.com", "a:b/c", "x y?#")
    assert name == "urn:air:hub.example.com:a%3Ab%2Fc/x%20y%3F%23"
    assert ard.urn_publisher(name) == "hub.example.com"
    assert len(name.split(":")) == 4, "publisher and name; no kind"
    assert ard.urn_publisher("urn:air:acme.com:finance/trader:skill") == "acme.com"
    assert ard.urn_publisher("urn:air:acme.com:a:b:c") == "", "more than three components is invalid"
    assert ard.urn_publisher("URN:AIR:acme.com:x") == "", "urn:air is written in lowercase"


def test_a_federated_listing_is_named_under_this_hub_and_left_unsigned():
    cap = Capability(capability_id="geo.lookup@v1", product_id="geo", name="Geo",
                     description="Where a place is.", source_hub="https://peer.example.org",
                     price_per_call_usd=0.002)
    made = ard.capability_entry(cap, HUB, display_name="Geo lookup", access_mode="paid", tags=["maps"])
    # §4.5.1: this hub is not the publisher, so it does not name the capability in the peer's urn:air namespace.
    assert made.entry["identifier"] == ai_catalog.projected_identifier(HUB, "https://peer.example.org", "geo",
                                                                       "geo.lookup@v1")
    assert made.entry["identifier"].startswith(HUB + "/ai-catalog/v1/ids/")
    assert made.entry["publisher"] == {"identifier": "peer.example.org", "displayName": "peer.example.org",
                                       "identityType": "dns"}
    assert made.source == "https://peer.example.org"
    assert not made.local
    assert made.entry["tags"] == ["maps"]
    assert made.entry["extensions"][ard.EXTENSION_KEY]["price_per_call_usd"] == "0.002"
    descriptor = json.loads(made.descriptor)
    assert descriptor["invoke"]["url"] == HUB + "/ai-market/v2/invoke"
    assert descriptor["invoke"]["body"]["source_hub"] == "https://peer.example.org"


@pytest.mark.asyncio
async def test_a_crawled_peer_listing_reaches_search_unsigned(monkeypatch, tmp_path):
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
          "capabilities_count": 1, "signer_public_key": peer_signer.public_key_b64}
    manifest = {
        "protocol_version": "v2", "generated_at": datetime.now(timezone.utc).isoformat(),
        "capabilities_count": 1,
        "tools": [{"name": "geo", "capability_id": "geo.lookup@v1", "product_id": "geo",
                   "description": "Where a place is on the map.", "input_schema": {},
                   "price_per_call_usd": 0.002}],
    }
    manifest["signature"] = peer_signer.sign_manifest(manifest)
    crawler = Crawler(config=config, db=db, signer=signer)

    async def get(url):
        return httpx.Response(200, json=wk if ".well-known/" in url else manifest)

    crawler._safe_get = AsyncMock(side_effect=get)
    try:
        assert await crawler._crawl_one(peer_url + "/.well-known/ai-market.json", 0, "test")
        with TestClient(create_app(config=config, db=db, signer=signer)) as client:
            results = _search(client, {"query": {"text": "where a place is on the map"}}).json()["results"]
            projected = ai_catalog.projected_identifier(HUB, peer_url, "geo", "geo.lookup@v1")
            geo = next(r for r in results if r["identifier"] == projected)
            assert geo["source"] == HUB + ard.REGISTRY_PATH
            assert geo["publisher"]["identifier"] == "peer.example.org"
            assert "trustManifests" not in geo, "this hub is not the publisher of a peer's listing"
            assert not any(r["identifier"].startswith("urn:air:peer.example.org:") for r in results)
            # The projected identifier resolves (the AI Catalog door redirects it to the descriptor).
            assert client.get(_path(projected), follow_redirects=False).status_code == 303
            descriptor = client.get(_path(geo["url"]))
            assert geo["digest"] == "sha256:" + hashlib.sha256(descriptor.content).hexdigest()
    finally:
        await crawler.close()
        db.close()
