"""A newcomer's first free call: which offer search puts first, and a free call a gated provider refuses.

31 December 2026. "current weather in Berlin" was answered first by an offer paid only at its seller's own
door, so a program that took the first match met a 402. The second match, a sensor gateway, had a free
trial on modelmarket.dev alone: four other hubs listed it, sent the free call to the gateway and passed on
its refusal, which names the hub to ask.
"""
from __future__ import annotations

import sqlite3
import threading

import pytest
from fastapi.testclient import TestClient

from aimarket_hub import seller_door
from aimarket_hub.database import HubDatabase
from aimarket_hub.models import Capability, Peer
from aimarket_hub.semantic_search import SearchMatch
from tests.test_federated_invoke import _add_federated_capability, _build, _Resp, _wire

PROVIDER = "https://sensors.example.com"
SELLING_HUB = "https://selling-hub.example.com"
HUB_INVOKE = f"{SELLING_HUB}/ai-market/v2/invoke"
VISITOR = "vis_newcomer_0001"


# ── the first place in search ───────────────────────────────────────────────

def _match(cid, score, *, lexical=0.41, door="", price=0.01, hub="https://a.example"):
    cap = Capability(capability_id=cid, product_id="p", name=cid, price_per_call_usd=price, source_hub=hub,
                     trust_score=0.5, peer_endpoint=door)
    return SearchMatch(capability=cap, score=score, lexical_score=lexical, semantic_score=1.0, quality_score=0.5,
                       match_type="hybrid", matched_concepts=(), matched_terms=())


def _ids(matches):
    return [m.capability.capability_id for m in seller_door.callable_first(matches)]


def test_an_offer_callable_here_goes_first_when_it_fits_as_well():
    door = _match("weather", 0.7776, door="https://s.example/weather")
    rest = [_match("gaia.weather.read@v1", 0.7632), _match("harry.weather.window@v1", 0.7619)]
    assert _ids([door, *rest]) == ["gaia.weather.read@v1", "weather", "harry.weather.window@v1"], \
        "the seller's offer is second, nothing is removed and nobody else moves"


@pytest.mark.parametrize("other", [
    pytest.param(_match("x", 0.7400), id="scores clearly lower"),
    pytest.param(_match("spacewx", 0.7619, lexical=0.25), id="does not hold the same words of the request"),
    pytest.param(_match("also-at-the-door", 0.7700, door="https://t.example/w"), id="is paid at its door too"),
])
def test_the_seller_keeps_the_first_place_otherwise(other):
    door = _match("weather", 0.7776, door="https://s.example/weather")
    assert _ids([door, other]) == ["weather", other.capability.capability_id]


def test_the_rule_asks_how_an_offer_is_paid_and_not_whose_it_is():
    ours = _match("ours", 0.7776, door="https://ours.example/tool", hub="https://ours.example")
    outside = _match("outside", 0.7632, hub="https://stranger.example")
    assert _ids([ours, outside]) == ["outside", "ours"]
    free_at_the_door = _match("free", 0.7776, door="https://s.example/free", price=0.0)
    assert _ids([free_at_the_door, outside]) == ["free", "outside"], "a free tool is callable wherever it answers"
    assert _ids([outside, ours]) == ["outside", "ours"] and _ids([]) == []


def test_search_says_which_offers_are_paid_at_the_sellers_door(tmp_path, monkeypatch):
    app, db, _config = _build(tmp_path, monkeypatch)
    for cid, hub, door in (("weather", "https://door.example.com", "https://door.example.com/weather"),
                           ("gaia.weather.read@v1", PROVIDER, "")):
        db.upsert_peer(Peer(url=hub, name=hub, capabilities_count=1, trusted=True))
        db.upsert_capability(Capability(
            capability_id=cid, product_id="p", name=cid, description="Weather forecast by place name.",
            price_per_call_usd=0.01, source_hub=hub, source_hub_name=hub, trust_score=0.5, peer_endpoint=door))
    with TestClient(app) as client:
        found = client.get("/ai-market/v2/search", params={"q": "current weather in Berlin", "include_stale": True}).json()
    said = {m["capability_id"]: m["paid_at_seller_door"] for m in found["matches"]}
    assert said == {"weather": True, "gaia.weather.read@v1": False}
    assert found["matches"][0]["capability_id"] == "gaia.weather.read@v1"


# ── a free call a gated provider refuses ────────────────────────────────────

def _refusal(**way):
    return _Resp(402, {"ok": False, "error": "payment_required", "detail": "this provider does not take payment itself",
                       "payment_ways": [{"rail": "hub", "hub_url": SELLING_HUB, "invoke_url": HUB_INVOKE,
                                         "source_hub": PROVIDER, **way}]})


def _delivered():
    return _Resp(200, {"ok": True, "success": True, "output": {"reading": {"temperature_c": 6.3}}, "price_usd": 0.0,
                       "latency_ms": 9, "sandbox": {"sandbox": True, "remaining": 4},
                       "receipt": {"nonce": "n1", "price_usd": 0.001}, "routed_via": SELLING_HUB})


class _Net:
    """Answers by address, so the provider and the hub it names can say different things."""

    def __init__(self, answers):
        self.answers, self.posts = answers, []

    async def safe_get(self, url, *, timeout=10.0):
        origin = url.split("/.well-known", 1)[0]
        doc = {"mcp_endpoint": f"{origin}/ai-market/v2/invoke"}
        if origin == SELLING_HUB:
            doc = {"mcp_endpoint": f"{origin}/mcp", "product": "aimarket-hub", "protocol": "aimarket", "type": "hub",
                   "ecosystem": {"product": "aimarket-hub"}, "federation": {"open": True}}
        return _Resp(200, doc)

    async def safe_post(self, url, *, json=None, headers=None, timeout=30.0, invoke=False, oracle_paid=False):
        self.posts.append((url, json, dict(headers or {})))
        return self.answers[url.split("/ai-market", 1)[0]]


def _call(tmp_path, monkeypatch, *, refusal=None, hub_answer=None, hub_peer=None, headers=None):
    for name in ("AIMARKET_SELLS_FOR", "AIMARKET_PEER_API_KEYS", "AIMARKET_PEER_PAYMENT_CHANNEL",
                 "AIMARKET_FEDERATION_VISITOR"):
        monkeypatch.delenv(name, raising=False)
    app, db, _config = _build(tmp_path, monkeypatch)
    db.upsert_peer(Peer(url=PROVIDER, name="sensors", capabilities_count=1, trusted=True,
                        well_known_url=f"{PROVIDER}/.well-known/ai-market.json"))
    if hub_peer is not False:
        db.upsert_peer(Peer(url=SELLING_HUB, name="hub", capabilities_count=1, trusted=True,
                            well_known_url=f"{SELLING_HUB}/.well-known/ai-market.json",
                            public_key="pinned-key" if hub_peer is None else hub_peer.get("public_key", "pinned-key")))
        if (hub_peer or {}).get("status"):
            db._conn.execute("UPDATE peers SET status=? WHERE url=?", (hub_peer["status"], SELLING_HUB))
            db._conn.commit()
    _add_federated_capability(db, PROVIDER, price=0.001)
    net = _wire(monkeypatch, _Net({PROVIDER: refusal or _refusal(), SELLING_HUB: hub_answer or _delivered()}))
    monkeypatch.setattr("aimarket_hub.peer_routing._peer_is_aimarket_hub",
                        lambda doc: doc.get("product") == "aimarket-hub")
    with TestClient(app) as client:
        r = client.post("/ai-market/v2/invoke", headers={"X-AIMarket-Sandbox-Visitor": VISITOR} if headers is None else headers,
                        json={"product_id": "prod-x", "capability_id": "cap.x@v1", "source_hub": PROVIDER,
                              "input": {"city": "Berlin"}})
    return r, net, db


def test_a_refused_free_call_is_asked_at_the_hub_the_provider_names(tmp_path, monkeypatch):
    r, net, _db = _call(tmp_path, monkeypatch)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["output"] == {"reading": {"temperature_c": 6.3}} and body["trial_via"] == SELLING_HUB
    assert body["price_usd"] == 0 and body["sandbox"]["remaining"] == 4
    assert body["routed_via"] != SELLING_HUB, "the caller asked this hub"
    assert [url for url, _, _ in net.posts] == [f"{PROVIDER}/ai-market/v2/invoke", HUB_INVOKE]
    _url, sent, headers = net.posts[1]
    assert sent == {"capability_id": "cap.x@v1", "product_id": "prod-x", "input": {"city": "Berlin"},
                    "source_hub": PROVIDER}
    assert headers["X-AIMarket-Sandbox-Visitor"].startswith("hub-fed-") and VISITOR not in str(headers)
    assert set(headers) <= {"X-AIMarket-Sandbox-Visitor", "X-AIMarket-Routing-Hub", "X-AIMarket-Buyer"}, \
        "nothing that could pay for the call is sent"


@pytest.mark.parametrize("case", [
    pytest.param({"hub_peer": False}, id="an address this hub does not know"),
    pytest.param({"hub_peer": {"status": "pending"}}, id="a peer in quarantine"),
    pytest.param({"hub_peer": {"public_key": ""}}, id="a peer without a pinned key"),
    pytest.param({"refusal": _refusal(source_hub="https://someone-else.example")}, id="an offer of another provider"),
    pytest.param({"refusal": _refusal(rail="x402")}, id="a way that is not a hub"),
    pytest.param({"refusal": _Resp(402, {"error": "payment_required", "payment_ways": "call us"})}, id="a malformed list"),
    pytest.param({"headers": {"X-AIMarket-Sandbox-Visitor": "hub-fed-0123456789abcdef0123"}}, id="a call another hub forwarded"),
])
def test_the_provider_s_402_goes_back_and_nobody_else_is_asked(tmp_path, monkeypatch, case):
    r, net, _db = _call(tmp_path, monkeypatch, **case)
    assert r.status_code == 402, r.text
    assert [url for url, _, _ in net.posts] == [f"{PROVIDER}/ai-market/v2/invoke"]


def test_a_call_that_asked_for_no_trial_is_sent_to_no_other_hub(tmp_path, monkeypatch):
    r, net, _db = _call(tmp_path, monkeypatch, headers={})
    assert r.status_code == 402, r.text
    assert HUB_INVOKE not in [url for url, _, _ in net.posts]


def test_a_refusal_of_the_named_hub_leaves_the_provider_s_402(tmp_path, monkeypatch):
    r, net, _db = _call(tmp_path, monkeypatch, hub_answer=_Resp(402, {"error": "payment_required", "detail": "pay here"}))
    assert r.status_code == 402 and "does not take payment itself" in r.text
    assert len(net.posts) == 2, "asked once"


def test_a_spent_trial_at_the_named_hub_is_said_to_be_spent(tmp_path, monkeypatch):
    r, _net, _db = _call(tmp_path, monkeypatch, hub_answer=_Resp(429, {"error": "trial_quota_exhausted", "detail": "come back"}))
    assert r.status_code == 429 and r.json()["error"] == "trial_quota_exhausted"


# ── a knock note that fails costs nobody anything ───────────────────────────

def _money(db):
    return sqlite3.connect(db._conn.db_path).execute("SELECT COUNT(*) FROM money").fetchone()[0]


@pytest.fixture
def ledger(tmp_path):
    db = HubDatabase(tmp_path / "hub.db")
    db._conn.execute("CREATE TABLE money (id INTEGER PRIMARY KEY, what TEXT)")
    db._conn.commit()
    return db


@pytest.mark.parametrize("contact", ["ops@example.org", "\ud800"], ids=["the note waits and gives up", "text that cannot be stored"])
def test_a_note_never_takes_back_another_thread_s_open_write(ledger, contact):
    """3.29.2 rolled the shared connection back, and the other thread then committed nothing."""
    wrote, go = threading.Event(), threading.Event()

    def request():
        ledger._conn.execute("INSERT INTO money (what) VALUES ('debit')")
        wrote.set()
        go.wait(10)
        ledger._conn.commit()

    other = threading.Thread(target=request)
    other.start()
    wrote.wait(10)
    with pytest.raises((sqlite3.OperationalError, UnicodeEncodeError)):
        ledger.record_knock("https://a.example", "refused", contact=contact)
    assert _money(ledger) == 0, "the note must not commit the other thread's half-done work either"
    go.set()
    other.join()
    assert _money(ledger) == 1
    ledger.record_knock("https://a.example", "refused")
    assert len(ledger.list_knocks()) == 1, "the next note is written"
