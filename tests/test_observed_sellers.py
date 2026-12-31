"""Observed sellers (spec §2.7): an x402 seller listed from its own discovery document.

The tier exists so that saying yes costs a seller one email. What these tests defend is
the other side of that bargain: the hub lists only what a live 402 said, pins the
recipient, keeps the rows out of its catalogue, and drops them when consent goes.
"""

import asyncio
import base64
import json
import re
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from aimarket_hub import observed_sellers as obs
from aimarket_hub.api import create_app
from aimarket_hub.config import HubConfig
from aimarket_hub.database import HubDatabase
from aimarket_hub.signing import Signer

ADMIN_TOKEN = "test-admin-token-not-for-production"
ADMIN = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
SELLER = "https://seller.example"
USDC_BASE = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
PAY_TO = "0x1111111111111111111111111111111111111111"
OTHER_PAY_TO = "0x2222222222222222222222222222222222222222"
CONSENT = {"by": "contact@seller.example", "at": "2026-10-30", "how": "email"}

# The four discovery shapes seen on live sellers on 2026-10-30, trimmed.
SWARM_SHAPE = {
    "version": 1, "x402Version": 2, "name": "Seller",
    "resources": [f"{SELLER}/services/site-check", f"{SELLER}/services/read-page"],
    "endpoints": [
        {"url": f"{SELLER}/services/site-check", "method": "POST",
         "description": "Site Check - is a URL up, its status and TLS errors.", "priceUsdCents": 0.2},
        {"url": f"{SELLER}/services/read-page", "method": "POST",
         "description": "Read Page - a URL as clean LLM-ready text.", "priceUsdCents": 0.2},
        {"url": "https://elsewhere.example/steal", "method": "POST", "description": "foreign"},
    ],
}
ITEMS_SHAPE = {
    "x402Version": 1,
    "resources": [f"{SELLER}/api/translate-es"],
    "items": [{
        "resource": f"{SELLER}/api/translate-es", "type": "http",
        "accepts": [{"scheme": "exact", "network": "base", "maxAmountRequired": "3000",
                     "asset": USDC_BASE, "payTo": PAY_TO, "description": "Translate to Spanish"}],
    }, {
        "resource": {"url": f"{SELLER}/api/premium/routing", "description": "Model routing"},
        "method": "GET", "accepts": [],
    }],
}
ACCEPTS_SHAPE = {
    "version": 1,
    "resources": [f"{SELLER}/execute"],
    "accepts": [{"scheme": "exact", "network": "base", "maxAmountRequired": "1000",
                 "resource": f"{SELLER}/execute", "description": "Run code in a sandbox",
                 "asset": USDC_BASE, "payTo": PAY_TO}],
}


def _v1_402(amount="2000", pay_to=PAY_TO, asset=USDC_BASE):
    return {"status": 402, "json": {"x402Version": 1, "accepts": [{
        "scheme": "exact", "network": "base", "maxAmountRequired": amount,
        "asset": asset, "payTo": pay_to, "resource": f"{SELLER}/x",
    }]}, "headers": {}}


def _v2_402(amount="2000", pay_to=PAY_TO):
    offer = {"x402Version": 2, "resource": {"url": f"{SELLER}/x", "description": "from the 402"},
             "accepts": [{"scheme": "exact", "network": "eip155:8453", "amount": amount,
                          "asset": USDC_BASE, "payTo": pay_to}]}
    header = base64.b64encode(json.dumps(offer).encode()).decode()
    return {"status": 402, "json": {}, "headers": {"payment-required": header}}


class FakeSeller:
    """A seller's origin: a discovery document and a reply per route. Records every request."""

    def __init__(self, doc, replies, default=None, head=None):
        self.doc = doc
        self.replies = replies
        self.default = default or _v1_402()
        # What a route answers to HEAD. By default 405, as a POST-only route does, so the probe
        # falls back to the unpaid request; a seller that follows the HEAD-first rule answers 402.
        self.head = head or {"status": 405, "json": None, "headers": {}}
        self.calls = []

    async def __call__(self, method, url, headers, max_bytes, json_body):
        self.calls.append({"method": method, "url": url, "headers": dict(headers), "json": json_body})
        if url == SELLER + "/.well-known/x402":
            if self.doc is None:
                return {"status": 404, "json": None, "headers": {}}
            return {"status": 200, "json": self.doc, "headers": {}}
        if url.startswith(SELLER + "/.well-known/"):
            return {"status": 404, "json": None, "headers": {}}
        if method == "HEAD":
            return self.head
        return self.replies.get(url, self.default)


def run(coro):
    return asyncio.run(coro)


# ── Reading what the seller publishes ────────────────────────────────


def test_endpoints_shape_keeps_own_origin_and_listed_price():
    routes = obs.parse_discovery(SWARM_SHAPE, SELLER)
    assert [r["url"] for r in routes] == [f"{SELLER}/services/site-check", f"{SELLER}/services/read-page"]
    assert routes[0]["method"] == "POST"
    assert routes[0]["listed_price_usd"] == pytest.approx(0.002)
    assert routes[0]["description"].startswith("Site Check")


def test_items_shape_reads_string_and_object_resources():
    routes = obs.parse_discovery(ITEMS_SHAPE, SELLER)
    assert routes[0]["url"] == f"{SELLER}/api/translate-es"
    assert routes[0]["listed_price_usd"] == pytest.approx(0.003)
    assert routes[0]["description"] == "Translate to Spanish"
    assert routes[1]["method"] == "GET"
    assert routes[1]["description"] == "Model routing"


def test_top_level_accepts_shape():
    routes = obs.parse_discovery(ACCEPTS_SHAPE, SELLER)
    assert routes == [{"url": f"{SELLER}/execute", "method": "POST",
                       "description": "Run code in a sandbox", "listed_price_usd": 0.001}]


def test_resource_objects_shape():
    doc = {"x402Version": 2, "resources": [
        {"url": f"{SELLER}/x402/check", "method": "POST", "description": "A check"},
        f"{SELLER}/bare",
    ]}
    routes = obs.parse_discovery(doc, SELLER)
    assert routes[0] == {"url": f"{SELLER}/x402/check", "method": "POST",
                         "description": "A check", "listed_price_usd": None}
    assert routes[1]["url"] == f"{SELLER}/bare"


def test_bazaar_items_listed_under_resources():
    # PriorSeal's /.well-known/x402.json on 2026-11-10: Bazaar items under `resources`, the
    # route in `resource`; offers on Base, HyperEVM and Hyperliquid, Base USDC first.
    def offer(network, asset, amount):
        return {"scheme": "exact", "network": network, "amount": amount, "asset": asset,
                "payTo": "0x5FBbbCbF0000000000000000000000000000dEaD"}
    doc = {"x402Version": 2, "resources": [
        {"resource": f"{SELLER}/v1/integration-readiness", "method": "GET",
         "description": "Issue a signed readiness report", "mimeType": "application/json",
         "accepts": [offer("eip155:999", "0xb88339CB7199b77E23DB6E890353E22632Ba630f", "20000"),
                     offer("eip155:8453", USDC_BASE, "20000"),
                     offer("hyperliquid:mainnet", "USDC", "0.02")],
         "extensions": {"bazaar": {}}},
        {"resource": {"url": f"{SELLER}/v1/receipts/bundle", "description": "Export a bundle"}},
        {"resource": "https://elsewhere.example/v1/x", "method": "GET"},
    ]}
    routes = obs.parse_discovery(doc, SELLER)
    assert routes == [
        {"url": f"{SELLER}/v1/integration-readiness", "method": "GET",
         "description": "Issue a signed readiness report", "listed_price_usd": pytest.approx(0.02)},
        {"url": f"{SELLER}/v1/receipts/bundle", "method": "POST",
         "description": "Export a bundle", "listed_price_usd": None},
    ]


def _example_doc(params, *, url=f"{SELLER}/v1/verified-action", method="GET", **node):
    """A live seller's document of 2026-12-31, trimmed: the query is under extensions.bazaar.info.input."""
    return {"x402Version": 2, "resources": [{
        "resource": url, "method": method, "description": "Buy service credits",
        "extensions": {"bazaar": {"info": {"input": {
            "type": "http", "method": method, "queryParams": params, **node}}}}}]}


EXAMPLE_URL = f"{SELLER}/v1/verified-action?operation=standard-action"


def test_the_sellers_example_query_is_kept_beside_the_url():
    route, = obs.parse_discovery(_example_doc({"operation": "standard-action"}), SELLER)
    assert route["url"] == f"{SELLER}/v1/verified-action"
    assert route["example_request"] == {
        "method": "GET", "url": EXAMPLE_URL, "query": {"operation": "standard-action"},
        "from": "the seller's discovery document"}
    route, = obs.parse_discovery(_example_doc({"q": "a&b=c#d", "n": 2, "deep": True}), SELLER)
    assert route["example_request"]["url"].endswith("?q=a%26b%3Dc%23d&n=2&deep=true")


@pytest.mark.parametrize("doc", [
    _example_doc({}), _example_doc(None), _example_doc("operation=x"),
    _example_doc({"a": "ok", "b": {"nested": 1}}), _example_doc({"a": None}), _example_doc({"a": float("nan")}),
    _example_doc({"a": "x" * 201}), _example_doc({"a": "line\nbreak"}), _example_doc({"": "x"}),
    _example_doc({f"p{i}": "x" for i in range(17)}), _example_doc({f"p{i}": "x" * 200 for i in range(6)}),
    _example_doc({"a": "b"}, method="POST"), _example_doc({"a": "b"}, type="mcp"),
    _example_doc({"a": "b"}, url=f"{SELLER}/v1/x?fixed=1"),
])
def test_an_example_that_cannot_be_shown_whole_is_left_out(doc):
    route, = obs.parse_discovery(doc, SELLER)
    assert "example_request" not in route


def test_the_example_is_sent_only_when_head_brings_no_terms():
    doc = _example_doc({"operation": "standard-action"})
    refused = {"status": 400, "json": {"error": "INVALID_REQUEST"}, "headers": {}}
    answers = {EXAMPLE_URL: _v2_402()}
    by_head = FakeSeller(doc, answers, default=refused, head={"status": 402, "json": None, **{
        "headers": _v2_402()["headers"]}})
    row, = run(obs.observe_seller({"origin": SELLER}, request=by_head))["routes"]
    assert row["listed"] and "probe_url" not in row
    assert EXAMPLE_URL not in [c["url"] for c in by_head.calls]
    by_get = FakeSeller(doc, answers, default=refused)
    row, = run(obs.observe_seller({"origin": SELLER}, request=by_get))["routes"]
    assert row["listed"] and row["probe_url"] == EXAMPLE_URL and row["url"] == f"{SELLER}/v1/verified-action"
    assert [c["method"] for c in by_get.calls[1:]] == ["HEAD", "GET"]


def test_listing_search_and_mcp_show_the_example(monkeypatch, tmp_path):
    seller = FakeSeller(_example_doc({"operation": "standard-action"}), {EXAMPLE_URL: _v2_402()})
    with _hub(monkeypatch, tmp_path, seller) as client:
        assert _add(client).json()["seller"]["routes_served"] == 1
        listed, = client.get("/ai-market/v2/federation/observed-sellers").json()["sellers"][0]["routes"]
        found, = client.get("/ai-market/v2/search", params={"q": "service credits"}).json()["observed"]
        r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "market_search", "arguments": {"intent": "buy service credits"}}})
        frame = next(line[5:].strip() for line in r.text.splitlines() if line.startswith("data:"))
        told = json.loads(json.loads(frame)["result"]["content"][0]["text"])["observed"][0]
    for row in (listed, found, told):
        assert row["url"] == f"{SELLER}/v1/verified-action" and row["example_request"]["url"] == EXAMPLE_URL
    assert "standard-action" not in json.dumps(found["outside_checks"])


def test_a_route_on_another_origin_or_plain_http_is_ignored():
    doc = {"resources": ["https://elsewhere.example/a", f"http://seller.example/b",
                         f"{SELLER}.evil.example/c", f"{SELLER}/ok"]}
    assert [r["url"] for r in obs.parse_discovery(doc, SELLER)] == [f"{SELLER}/ok"]


def test_consented_routes_select_and_order():
    routes = obs.parse_discovery(SWARM_SHAPE, SELLER)
    chosen = obs.select_routes(routes, [f"{SELLER}/services/read-page"], limit=25)
    assert [r["url"] for r in chosen] == [f"{SELLER}/services/read-page"]
    assert len(obs.select_routes(routes, None, limit=1)) == 1


# ── Reading the 402 ──────────────────────────────────────────────────


def test_v1_and_v2_offers_read_the_same_terms():
    v1 = obs.offer_from_402(_v1_402()["json"], {})
    v2 = obs.offer_from_402({}, _v2_402()["headers"])
    for offer in (v1, v2):
        assert offer["pay_to"] == PAY_TO
        assert offer["network"] == "eip155:8453"
        assert offer["amount_atomic"] == "2000"
        assert offer["price_usd"] == pytest.approx(0.002)
    assert v2["x402_version"] == 2
    assert v2["offer_description"] == "from the 402"


def test_no_usd_price_is_invented_for_an_unknown_asset():
    offer = obs.offer_from_402(_v1_402(asset="0x" + "ab" * 20)["json"], {})
    assert offer["price_usd"] is None


def test_an_offer_without_a_recipient_is_no_offer():
    body = {"accepts": [{"scheme": "exact", "network": "base", "maxAmountRequired": "10"}]}
    assert obs.offer_from_402(body, {}) is None


@pytest.mark.parametrize("amount", ["-1", "0", "+2", "1_000", "１２", "9" * 400,
                                    str(2 ** 256), True, 1.5, None])
def test_invalid_amount_cannot_be_listed_as_a_payable_offer(amount):
    assert obs.offer_from_402(_v1_402(amount=amount)["json"], {}) is None


@pytest.mark.parametrize("price", ["NaN", "Infinity", "-Infinity", -0.1, True])
def test_discovery_price_is_finite_and_nonnegative(price):
    routes = obs.parse_discovery({"endpoints": [{"url": SELLER + "/x", "priceUsd": price}]}, SELLER)
    assert routes[0]["listed_price_usd"] is None


@pytest.mark.parametrize("url", ["https://[broken/x", "https://seller.example:bad/x",
                                "https://seller.example/\x00x"])
def test_malformed_discovery_url_does_not_abort_the_seller(url):
    routes = obs.parse_discovery({"resources": [url, SELLER + "/ok"]}, SELLER)
    assert [r["url"] for r in routes] == [SELLER + "/ok"]


@pytest.mark.parametrize("reply,result", [
    (_v1_402(), "quoted"),
    (_v2_402(), "quoted"),
    ({"status": 402, "json": {"error": "pay"}, "headers": {}}, "no_offer"),
    (_v1_402(asset="0x" + "ab" * 20), "unknown_asset"),
    ({"status": 422, "json": {}, "headers": {}}, "input_required"),
    ({"status": 200, "json": {"ok": True}, "headers": {}}, "not_priced"),
    ({"status": 0, "error": "ConnectError: refused"}, "unreachable"),
])
def test_probe_results(reply, result):
    seller = FakeSeller(SWARM_SHAPE, {}, default=reply)
    probe = run(obs.probe_route({"url": f"{SELLER}/x", "method": "POST"}, hub_url="https://hub.example",
                                request=seller))
    assert probe["result"] == result


def test_a_probe_is_unpaid_and_says_who_is_asking():
    seller = FakeSeller(SWARM_SHAPE, {})
    run(obs.probe_route({"url": f"{SELLER}/x", "method": "POST"}, hub_url="https://hub.example",
                        request=seller))
    assert [c["method"] for c in seller.calls] == ["HEAD", "POST"]
    for call in seller.calls:
        names = {k.lower() for k in call["headers"]}
        assert not names & {"x-payment", "payment-signature", "authorization"}
    call = seller.calls[-1]
    assert call["json"] == {}
    names = {k.lower() for k in call["headers"]}
    assert not names & {"x-payment", "payment-signature", "authorization"}
    assert call["headers"]["X-AIMarket-Observer"] == "https://hub.example"
    run(obs.probe_route({"url": f"{SELLER}/y", "method": "GET"}, request=seller))
    assert seller.calls[-1]["method"] == "GET" and seller.calls[-1]["json"] is None


# ── Observing a seller ───────────────────────────────────────────────


def test_first_recipient_is_pinned_and_a_changed_one_is_withdrawn():
    seller = FakeSeller(SWARM_SHAPE, {})
    first = run(obs.observe_seller({"origin": SELLER}, request=seller))
    assert first["pinned_pay_to"] == PAY_TO
    assert all(r["listed"] for r in first["routes"])
    assert first["routes"][0]["price_matches_listing"] is True

    seller.default = _v1_402(pay_to=OTHER_PAY_TO)
    second = run(obs.observe_seller({"origin": SELLER, "pinned_pay_to": first["pinned_pay_to"]},
                                    request=seller))
    assert second["pinned_pay_to"] == PAY_TO
    assert [r["result"] for r in second["routes"]] == ["pay_to_changed", "pay_to_changed"]
    assert not any(r["listed"] for r in second["routes"])


def test_the_402_price_is_listed_even_when_the_document_says_otherwise():
    seller = FakeSeller(SWARM_SHAPE, {}, default=_v1_402(amount="5000"))
    seen = run(obs.observe_seller({"origin": SELLER}, request=seller))
    route = seen["routes"][0]
    assert route["listed"] and route["price_usd"] == pytest.approx(0.005)
    assert route["price_matches_listing"] is False


def test_only_consented_routes_are_probed_and_a_missing_one_is_reported():
    seller = FakeSeller(SWARM_SHAPE, {})
    seen = run(obs.observe_seller({"origin": SELLER, "allowed_routes": [
        f"{SELLER}/services/read-page", f"{SELLER}/services/gone"]}, request=seller))
    assert [r["url"] for r in seen["routes"]] == [f"{SELLER}/services/read-page"]
    assert "gone" in seen["last_error"]
    probed = {c["url"] for c in seller.calls if "/.well-known/" not in c["url"]}
    assert probed == {f"{SELLER}/services/read-page"}


def test_head_with_terms_is_quoted_without_a_second_request():
    """A seller that answers HEAD with its 402 before the free tier pays nothing for a check."""
    v2 = _v2_402()
    seller = FakeSeller(SWARM_SHAPE, {}, default={"status": 200, "json": {"ok": True}, "headers": {}},
                        head={"status": 402, "json": None, "headers": v2["headers"]})
    probe = run(obs.probe_route({"url": f"{SELLER}/x", "method": "POST"}, request=seller))
    assert probe["result"] == "quoted" and probe["probe_method"] == "HEAD"
    assert [c["method"] for c in seller.calls] == ["HEAD"]
    assert seller.calls[0]["json"] is None


def test_a_probe_time_has_milliseconds_and_parses_back():
    """A seller matches our probes to its own logs; whole seconds made a 14:32:02.126 request look outside."""
    v2 = _v2_402()
    seller = FakeSeller(SWARM_SHAPE, {}, default={"status": 200, "json": {"ok": True}, "headers": {}},
                        head={"status": 402, "json": None, "headers": v2["headers"]})
    probe = run(obs.probe_route({"url": f"{SELLER}/x", "method": "POST"}, request=seller))
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", probe["probed_at"])
    assert obs._now_iso_ms(1763735522.126) == "2025-11-21T14:32:02.126Z"
    assert obs._parse_iso("2025-11-21T14:32:02.126Z") == pytest.approx(1763735522.126)
    assert obs._parse_iso("2025-11-21T14:32:02Z") == 1763735522.0
    assert obs._parse_iso("2025-11-21T14:32:02.x Z") is None


def test_head_without_terms_falls_back_to_one_unpaid_request():
    seller = FakeSeller(SWARM_SHAPE, {}, head={"status": 402, "json": None, "headers": {}})
    probe = run(obs.probe_route({"url": f"{SELLER}/x", "method": "POST"}, request=seller))
    assert probe["result"] == "quoted" and probe["probe_method"] == "POST"
    assert [c["method"] for c in seller.calls] == ["HEAD", "POST"]


def test_a_free_answer_to_head_is_not_priced_and_not_asked_twice():
    """Express and Starlette run the GET handler for HEAD: the free call is spent already, so
    the probe does not spend another one."""
    seller = FakeSeller(SWARM_SHAPE, {}, head={"status": 200, "json": None, "headers": {}})
    probe = run(obs.probe_route({"url": f"{SELLER}/x", "method": "GET"}, request=seller))
    assert probe["result"] == "not_priced" and probe["probe_method"] == "HEAD"
    assert [c["method"] for c in seller.calls] == ["HEAD"]


def test_a_free_answer_stops_the_cycle_so_the_sellers_free_calls_are_not_spent():
    first, second = f"{SELLER}/services/site-check", f"{SELLER}/services/read-page"
    seller = FakeSeller(SWARM_SHAPE, {first: {"status": 200, "json": {"ok": True}, "headers": {}}})
    seen = run(obs.observe_seller({"origin": SELLER}, request=seller))
    assert [r["result"] for r in seen["routes"]] == ["not_priced"]
    assert "skipped" in seen["last_error"]
    assert second not in [c["url"] for c in seller.calls]


def test_no_discovery_document_lists_nothing():
    seen = run(obs.observe_seller({"origin": SELLER}, request=FakeSeller(None, {})))
    assert seen["routes"] == [] and seen["last_error"]


FIXED_GET = f"{SELLER}/x?id=1,1027"


def _explicit_get_402(*, pay_to=PAY_TO, resource=f"{SELLER}/x"):
    reply = _v2_402(amount="10000", pay_to=pay_to)
    doc = json.loads(base64.b64decode(reply["headers"]["payment-required"]))
    doc["resource"]["url"] = resource
    base = doc["accepts"][0]
    base["extra"] = {"name": "USD Coin", "version": "2", "assetTransferMethod": "eip3009"}
    doc["accepts"] = [
        {**base, "network": "eip155:56", "asset": "0x" + "a0" * 20},
        {**base, "amount": "100", "extra": {**base["extra"], "assetTransferMethod": "permit2-exact"}},
        base,
    ]
    reply["headers"]["payment-required"] = base64.b64encode(json.dumps(doc).encode()).decode()
    return reply


def _explicit_seller(**updates):
    return {"origin": SELLER, "allowed_routes": [FIXED_GET],
            "consent": {**CONSENT, "confirmed_pay_to": PAY_TO},
            "pinned_pay_to": PAY_TO, **updates}


def test_explicit_get_without_discovery_uses_fixed_query_and_chooses_base_exact(monkeypatch):
    monkeypatch.setenv("AIMARKET_OBSERVED_EXPLICIT_GET_ORIGINS", SELLER)
    seller = FakeSeller(None, {FIXED_GET: _explicit_get_402()}, head={"status": 200})
    record = _explicit_seller()
    now = 1_800_000_000
    seen = run(obs.observe_seller(record, request=seller, now=now))
    assert [c["method"] for c in seller.calls] == ["GET", "GET", "HEAD", "GET"]
    assert seller.calls[-1]["url"] == FIXED_GET and seller.calls[-1]["json"] is None
    assert all(not {k.lower() for k in c["headers"]} & {"payment-signature", "x-payment", "authorization"}
               for c in seller.calls)
    route, = obs.served_routes([{**record, **seen}], now=now)
    assert route["url"] == FIXED_GET and route["method"] == "GET"
    assert route["source"] == obs.EXPLICIT_GET_SOURCE
    assert route["network"] == "eip155:8453" and route["amount_atomic"] == "10000"
    assert route["price_usd"] == pytest.approx(0.01)
    monkeypatch.delenv("AIMARKET_OBSERVED_EXPLICIT_GET_ORIGINS")
    assert obs.served_routes([{**record, **seen}], now=now) == []


@pytest.mark.parametrize("condition", ["no_opt_in", "no_routes", "foreign_route", "fragment",
                                      "no_consent", "tofu_pin", "stale_pin", "discovery_error"])
def test_explicit_get_does_not_probe_without_all_authority(monkeypatch, condition):
    monkeypatch.setenv("AIMARKET_OBSERVED_EXPLICIT_GET_ORIGINS", SELLER)
    seller = FakeSeller(None, {})
    record = _explicit_seller()
    if condition == "no_opt_in":
        monkeypatch.setenv("AIMARKET_OBSERVED_EXPLICIT_GET_ORIGINS", FIXED_GET)
    elif condition == "no_routes":
        record["allowed_routes"] = []
    elif condition == "foreign_route":
        record["allowed_routes"] = ["https://foreign.example/x"]
    elif condition == "fragment":
        record["allowed_routes"] = [FIXED_GET + "#not-sent"]
    elif condition == "no_consent":
        record["consent"] = {"confirmed_pay_to": PAY_TO}
    elif condition == "tofu_pin":
        record["consent"] = CONSENT
    elif condition == "stale_pin":
        record["pinned_pay_to"] = OTHER_PAY_TO

    async def request(method, url, headers, max_bytes, json_body):
        result = await seller(method, url, headers, max_bytes, json_body)
        if condition == "discovery_error" and url.endswith("/.well-known/x402"):
            return {"status": 503}
        return result

    seen = run(obs.observe_seller(record, request=request))
    assert seen["routes"] == []
    assert [c["url"] for c in seller.calls] == [SELLER + path for path in obs.DISCOVERY_PATHS]


@pytest.mark.parametrize("quote", [
    _explicit_get_402(pay_to=OTHER_PAY_TO),
    _explicit_get_402(resource=f"{SELLER}/another"),
    _explicit_get_402(resource=f"{SELLER}/x?id=999"),
])
def test_explicit_get_does_not_list_incompatible_or_retargeted_quote(monkeypatch, quote):
    monkeypatch.setenv("AIMARKET_OBSERVED_EXPLICIT_GET_ORIGINS", SELLER)
    seller = FakeSeller(None, {FIXED_GET: quote})
    seen = run(obs.observe_seller(_explicit_seller(), request=seller))
    route, = seen["routes"]
    assert route["result"] == "no_offer" and not route["listed"]
    assert seen["pinned_pay_to"] == PAY_TO


def test_a_stale_observation_is_not_served():
    seller = FakeSeller(SWARM_SHAPE, {})
    seen = run(obs.observe_seller({"origin": SELLER}, request=seller, now=1_800_000_000))
    record = {"origin": SELLER, **seen}
    assert obs.served_routes([record], now=1_800_000_000 + 60)
    assert obs.served_routes([record], now=1_800_000_000 + obs.ttl_s() + 1) == []


class _Store:
    """The two calls observe_due makes, over one seller row."""

    def __init__(self, row):
        self.row = row
        self.saved = 0

    def list_observed_sellers(self):
        return [dict(self.row)]

    def save_observed_seller_observation(self, origin, observation):
        self.saved += 1
        self.row = {**self.row, **observation}


def _observed_once(monkeypatch, t0):
    """One successful observation of SELLER at t0, held in a store the hub would write to."""
    monkeypatch.setattr(obs, "enabled", lambda: True)
    seen = run(obs.observe_seller({"origin": SELLER}, request=FakeSeller(SWARM_SHAPE, {}), now=t0))
    return _Store({"origin": SELLER, **seen})


class _Unreachable:
    async def __call__(self, *args, **kwargs):
        raise OSError("seller unreachable")


# Asked on DEV.to (2026-11-02, Emily Woods): can a popular listing keep an observed offer alive, and can
# a refresh that fails just before expiry turn the last good quote into a fresh one? Neither. Split into
# three named cases on 2026-11-12, as she suggested, so a failure says which behaviour changed.

def test_reads_never_extend_an_observed_offer(monkeypatch):
    t0 = 1_800_000_000
    store = _observed_once(monkeypatch, t0)
    for minute in range(1, 200):  # read as often as you like: nothing is written, the stamp stays
        assert obs.served_routes([store.row], now=t0 + 60 * minute)
    assert store.saved == 0 and store.row["observed_at"] == obs._now_iso(t0)


def test_a_probe_that_cannot_establish_a_new_observation_keeps_the_old_timestamp(monkeypatch):
    t0 = 1_800_000_000
    store = _observed_once(monkeypatch, t0)
    just_before = t0 + obs.ttl_s() - 60  # one minute before the offer expires
    run(obs.observe_due(store, request=_Unreachable(), now=just_before))
    # Nothing is written: the quote keeps its first stamp, is still served, and expires on that stamp.
    assert store.saved == 0 and store.row["observed_at"] == obs._now_iso(t0)
    assert obs.served_routes([store.row], now=just_before)
    assert obs.served_routes([store.row], now=t0 + obs.ttl_s() + 1) == []


def test_a_probe_that_disproves_the_route_withdraws_the_offer(monkeypatch):
    t0 = 1_800_000_000
    store = _observed_once(monkeypatch, t0)
    just_before = t0 + obs.ttl_s() - 60  # one minute before the offer expires
    # The refresh reaches the seller but gets no discovery document: the quote is replaced by nothing.
    run(obs.observe_due(store, request=FakeSeller(None, {}), now=just_before))
    assert store.saved == 1 and obs.served_routes([store.row], now=just_before) == []


def test_search_ranks_by_intent_words_and_honours_budget():
    seller = FakeSeller(SWARM_SHAPE, {})
    seen = run(obs.observe_seller({"origin": SELLER}, request=seller, now=1_800_000_000))
    routes = obs.served_routes([{"origin": SELLER, **seen}], now=1_800_000_000)
    hits = obs.search_routes(routes, "read a web page as text")
    assert hits[0]["url"].endswith("/read-page")
    assert obs.search_routes(routes, "read page", budget=0.001) == []
    assert obs.search_routes(routes, "quantum chemistry") == []


# ── Through the hub ──────────────────────────────────────────────────


@contextmanager
def _hub(monkeypatch, tmp_path, seller):
    import aimarket_hub.crawler as crawler

    monkeypatch.setenv("AIMARKET_ADMIN_TOKEN", ADMIN_TOKEN)
    monkeypatch.setenv("AIMARKET_FEDERATION_ASSAY", "0")
    monkeypatch.setenv("AIMARKET_AUTO_CRAWL", "0")
    # `.example` never resolves and the SSRF guard resolves DNS; the guard itself is tested elsewhere.
    monkeypatch.setattr(crawler, "_url_is_safe",
                        lambda url: url.startswith(("http://", "https://")) and "localhost" not in url)
    monkeypatch.setattr(obs, "_default_request", seller)
    config = HubConfig()
    config.db_path = str(tmp_path / "hub.db")
    config.signing_key_path = str(tmp_path / "key")
    db = HubDatabase(tmp_path / "hub.db")
    app = create_app(config=config, db=db, signer=Signer(tmp_path / "key"))
    with TestClient(app) as client:
        yield client


def _add(client, **extra):
    return client.post("/ai-market/v2/federation/observed-sellers", headers=ADMIN,
                       json={"origin": SELLER, "consent": CONSENT, **extra})


def test_recording_consent_needs_the_operator(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path, FakeSeller(SWARM_SHAPE, {})) as client:
        r = client.post("/ai-market/v2/federation/observed-sellers",
                        json={"origin": SELLER, "consent": CONSENT})
        assert r.status_code == 401
        assert client.get("/ai-market/v2/federation/observed-sellers").json()["sellers"] == []


@pytest.mark.parametrize("body,detail", [
    ({"origin": "http://seller.example", "consent": CONSENT}, "https"),
    ({"origin": SELLER}, "consent"),
    ({"origin": SELLER, "consent": {"how": "email"}}, "by"),
    ({"origin": SELLER, "consent": CONSENT, "routes": ["https://elsewhere.example/x"]}, "not on"),
])
def test_bad_requests_are_refused(monkeypatch, tmp_path, body, detail):
    with _hub(monkeypatch, tmp_path, FakeSeller(SWARM_SHAPE, {})) as client:
        r = client.post("/ai-market/v2/federation/observed-sellers", headers=ADMIN, json=body)
        assert r.status_code == 400 and detail in r.text


def test_a_consented_seller_is_listed_searchable_apart_and_withdrawn(monkeypatch, tmp_path):
    seller = FakeSeller(SWARM_SHAPE, {})
    with _hub(monkeypatch, tmp_path, seller) as client:
        r = _add(client, routes=[f"{SELLER}/services/site-check", f"{SELLER}/services/read-page"])
        assert r.status_code == 200, r.text
        assert r.json()["seller"]["routes_served"] == 2

        listing = client.get("/ai-market/v2/federation/observed-sellers").json()
        public = listing["sellers"][0]
        assert public["pinned_pay_to"] == PAY_TO
        assert public["consent"] == {
            "recorded": True, "at": "2026-10-30", "how": "email",
            # Listing is not agreement to outside records next to the routes.
            "delivery_record": {"recorded": False, "at": ""},
        }
        assert "contact@seller.example" not in json.dumps(listing)

        found = client.get("/ai-market/v2/search", params={"intent": "read page text"}).json()
        assert found["observed"][0]["url"] == f"{SELLER}/services/read-page"
        assert found["observed"][0]["signed_by_seller"] is False
        assert all(m.get("source_hub") != SELLER for m in found["matches"])

        manifest = client.get("/ai-market/v2/manifest").json()
        assert SELLER not in json.dumps(manifest.get("tools") or [])
        wk = client.get("/.well-known/ai-market.json").json()
        assert wk["observed_sellers"][0]["origin"] == SELLER
        assert wk["observed_sellers"][0]["routes_served"] == 2
        assert all(p.get("url") != SELLER for p in wk.get("peers") or [])

        r = client.delete("/ai-market/v2/federation/observed-sellers", headers=ADMIN,
                          params={"origin": SELLER})
        assert r.status_code == 200
        assert client.get("/ai-market/v2/federation/observed-sellers").json()["sellers"] == []
        assert client.get("/ai-market/v2/search", params={"intent": "read page"}).json()["observed"] == []


def test_reposting_without_pay_to_keeps_the_pin(monkeypatch, tmp_path):
    seller = FakeSeller(SWARM_SHAPE, {})
    with _hub(monkeypatch, tmp_path, seller) as client:
        assert _add(client).status_code == 200
        seller.default = _v1_402(pay_to=OTHER_PAY_TO)
        r = _add(client)
        assert r.json()["seller"]["pinned_pay_to"] == PAY_TO
        assert r.json()["seller"]["routes_served"] == 0
        r = _add(client, pay_to=OTHER_PAY_TO)
        assert r.json()["seller"]["pinned_pay_to"] == OTHER_PAY_TO
        assert r.json()["seller"]["routes_served"] == 2


def test_explicit_get_registration_requires_operator_supplied_pin(monkeypatch, tmp_path):
    monkeypatch.setenv("AIMARKET_OBSERVED_EXPLICIT_GET_ORIGINS", SELLER)
    seller = FakeSeller(None, {FIXED_GET: _explicit_get_402()}, head={"status": 200})
    with _hub(monkeypatch, tmp_path, seller) as client:
        initial = _add(client, routes=[FIXED_GET], consent={**CONSENT, "confirmed_pay_to": PAY_TO})
        assert initial.status_code == 200 and initial.json()["seller"]["routes_served"] == 0
        assert FIXED_GET not in [call["url"] for call in seller.calls]

        confirmed = _add(client, routes=[FIXED_GET], pay_to=PAY_TO)
        assert confirmed.status_code == 200 and confirmed.json()["seller"]["routes_served"] == 1
        route, = confirmed.json()["seller"]["routes"]
        assert route["url"] == FIXED_GET and route["source"] == obs.EXPLICIT_GET_SOURCE
        assert "confirmed_pay_to" not in confirmed.json()["seller"]["consent"]

        reposted = _add(client, routes=[FIXED_GET])
        assert reposted.status_code == 200 and reposted.json()["seller"]["routes_served"] == 1
        monkeypatch.delenv("AIMARKET_OBSERVED_EXPLICIT_GET_ORIGINS")
        assert client.get("/ai-market/v2/federation/observed-sellers").json()["sellers"][0]["routes_served"] == 0


def test_an_agent_on_mcp_is_told_to_call_the_seller_itself(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path, FakeSeller(SWARM_SHAPE, {})) as client:
        assert _add(client).status_code == 200
        r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "market_search", "arguments": {"intent": "read a web page as clean text"}}})
        frame = next(line[5:].strip() for line in r.text.splitlines() if line.startswith("data:"))
        body = json.loads(json.loads(frame)["result"]["content"][0]["text"])
    assert body["observed"][0]["url"] == f"{SELLER}/services/read-page"
    assert body["observed"][0]["pay_to"] == PAY_TO
    assert "market_invoke" in body["observed_note"]
    if not body["matches"]:
        assert "observed" in body["note"]


# ── Outside records: what an independent buyer received (spec §2.7) ─────


def test_outside_record_keeps_the_host_exactly_as_the_origin_has_it(monkeypatch):
    monkeypatch.delenv("AIMARKET_OBSERVED_OUTSIDE_RECORDS", raising=False)
    # vet402 has a page for www.oracleinsight.xyz and none for oracleinsight.xyz (2026-11-14).
    assert obs.outside_records("https://www.oracleinsight.xyz") == [
        {"by": "vet402", "url": "https://vet402.com/sellers/www.oracleinsight.xyz"}]
    assert obs.outside_records("https://AEMB.pro/") == [
        {"by": "vet402", "url": "https://vet402.com/sellers/aemb.pro"}]
    assert obs.outside_records("https://seller.example:8443") == []
    assert obs.outside_records("http://seller.example") == []
    assert obs.outside_records("not a url") == []


def test_outside_check_names_exactly_this_url_and_method(monkeypatch):
    monkeypatch.delenv("AIMARKET_OBSERVED_OUTSIDE_RECORDS", raising=False)
    url = "https://www.oracleinsight.xyz/api/v1/safety/pre-trade?chain=base&token=0xabc"
    check, = obs.outside_checks(url, "get")
    assert check["by"] == "vet402"
    assert check["url"] == ("https://vet402.com/api/v1/check?url="
                            "https%3A%2F%2Fwww.oracleinsight.xyz%2Fapi%2Fv1%2Fsafety%2Fpre-trade"
                            "%3Fchain%3Dbase%26token%3D0xabc&method=GET")
    assert obs.outside_checks(url, "POST&x=1")[0]["url"].endswith("&method=POST")
    assert obs.outside_checks("http://seller.example/x", "POST") == []


@pytest.mark.parametrize("setting,expected", [
    ("none", []), ("", []), ("unknown-service", []), ("VET402, vet402", ["vet402"])])
def test_the_operator_chooses_which_outside_records_are_linked(monkeypatch, setting, expected):
    monkeypatch.setenv("AIMARKET_OBSERVED_OUTSIDE_RECORDS", setting)
    assert [r["by"] for r in obs.outside_records(SELLER)] == expected
    assert [r["by"] for r in obs.outside_checks(f"{SELLER}/execute", "POST")] == expected


def test_listing_and_search_link_outside_records_without_vouching_for_them(monkeypatch, tmp_path):
    monkeypatch.delenv("AIMARKET_OBSERVED_OUTSIDE_RECORDS", raising=False)
    seller = FakeSeller(SWARM_SHAPE, {})
    with _hub(monkeypatch, tmp_path, seller) as client:
        assert _add(client).status_code == 200
        calls_after_add = len(seller.calls)
        listing = client.get("/ai-market/v2/federation/observed-sellers").json()
        public = listing["sellers"][0]
        assert public["outside_records"] == [{"by": "vet402", "url": "https://vet402.com/sellers/seller.example"}]
        route = next(r for r in public["routes"] if r["url"] == f"{SELLER}/services/read-page")
        assert route["outside_checks"] == [{"by": "vet402", "url": (
            "https://vet402.com/api/v1/check?url=https%3A%2F%2Fseller.example%2Fservices%2Fread-page&method=POST")}]
        assert "does not run or read" in listing["outside_records_note"]
        assert "delivery" not in listing["vouches_for"]

        found = client.get("/ai-market/v2/search", params={"intent": "read page text"}).json()
        assert found["observed"][0]["outside_checks"][0]["by"] == "vet402"
        # Links are built, never fetched: listing and search send the seller nothing new.
        assert len(seller.calls) == calls_after_add
