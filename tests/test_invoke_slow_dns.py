"""A provider whose name resolves too slowly is a 502, never this hub's own 500.

The outbound guard resolves a provider's name with a deadline and four slots (dns_limits.py). Past
the deadline it raises DNSCheckTimeout: a TimeoutError, so neither httpx's errors nor the guard's
own ValueError, and both invoke branches let it through as a 500. With every slot taken it raises
DNSCheckBusy, a ValueError, which the federated branch answered with 400 "unsafe outbound URL".
The guard is real here; only the resolver under it is slow.
"""
from __future__ import annotations

import threading

import httpx
import pytest
from fastapi.testclient import TestClient

from aimarket_hub import crawler, credits, dns_limits
from aimarket_hub.models import Capability
from tests import test_federated_resale_audit_2026_11_11 as resale
from tests.test_federated_misc_audit_2026_11_11 import PEER, _build

PRICE = 0.01
FEDERATED = {"product_id": "prod-x", "capability_id": "cap.x@v1", "source_hub": PEER, "input": {}}
LOCAL = {"product_id": "loc-x", "capability_id": "loc.x@v1", "source_hub": "local", "input": {}}


@pytest.fixture
def hub(tmp_path, monkeypatch):
    app, db, config = _build(tmp_path, monkeypatch, price=PRICE, bps="0", credits=True)
    # This hub sells the peer's capability from its own account there, so the buyer's hold is real.
    monkeypatch.setattr(config, "peer_api_key", lambda _url: "aimk_key")
    db.upsert_capability(Capability(
        capability_id="loc.x@v1", product_id="loc-x", name="x", price_per_call_usd=PRICE,
        source_hub="local", invoke_url="https://provider.example.com/invoke", trust_score=0.9))
    monkeypatch.setattr(dns_limits, "_slots", threading.BoundedSemaphore(4))
    monkeypatch.setattr(dns_limits, "DEFAULT_DNS_TIMEOUT_S", 0.05)
    # A server's client sees a 500; the test client would re-raise the exception instead.
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client, db


@pytest.fixture
def slow_resolver(monkeypatch):
    release, asked = threading.Event(), []

    def slow(url):
        asked.append(url)
        release.wait(5)
        return True

    monkeypatch.setattr(crawler, "_url_is_safe", slow)
    yield asked
    release.set()


def _buy(client, db, body):
    ledger = credits.CreditsLedger(db._conn)
    made = ledger.create_account("buyer", grant_usd=1.0, grant_note=credits.OPERATOR_GRANT_NOTE)
    answer = client.post("/ai-market/v2/invoke", headers={"X-API-Key": made["api_key"]}, json=body)
    return answer, ledger.balance(made["account_id"])


def _holds(db):
    return [row["status"] for row in db._conn.execute("SELECT status FROM credit_holds").fetchall()]


def _tape(db):
    return [row["outcome"] for row in db._conn.execute("SELECT outcome FROM invocation_stats").fetchall()]


@pytest.mark.parametrize("body", [FEDERATED, LOCAL], ids=["federated", "local"])
def test_a_slow_name_is_an_unreachable_provider_and_costs_nothing(hub, slow_resolver, body):
    client, db = hub
    answer, balance = _buy(client, db, body)
    assert slow_resolver, "the call never reached the resolver"
    assert answer.status_code == 502, answer.text
    assert "Provider unreachable" in answer.text
    assert balance == pytest.approx(1.0) and _holds(db) == ["released"]
    assert _tape(db) == ["fail"]


@pytest.mark.parametrize("body", [FEDERATED, LOCAL], ids=["federated", "local"])
def test_no_free_resolver_slot_is_not_the_buyers_bad_request(hub, monkeypatch, body):
    client, db = hub
    monkeypatch.setattr(dns_limits, "_slots", threading.Semaphore(0))
    answer, balance = _buy(client, db, body)
    assert answer.status_code == 502, answer.text
    assert balance == pytest.approx(1.0) and _holds(db) == ["released"]


def test_a_full_resolver_is_not_written_on_the_peers_record(hub, monkeypatch):
    client, db = hub
    monkeypatch.setattr(dns_limits, "_slots", threading.Semaphore(0))
    _buy(client, db, FEDERATED)
    assert _tape(db) == []


def test_an_unsafe_address_is_still_refused_as_such(hub, monkeypatch):
    client, db = hub
    monkeypatch.setattr(crawler, "_url_is_safe", lambda _url: False)
    answer, balance = _buy(client, db, FEDERATED)
    assert answer.status_code == 400 and "unsafe outbound URL" in answer.text
    assert balance == pytest.approx(1.0)


def test_a_slow_name_on_the_second_ask_of_a_resale_is_a_502(tmp_path, monkeypatch):
    """The first ask timed out on the wire; the repeat under the same key meets slow DNS."""
    import aimarket_hub.outbound_http as outbound

    router, _up, _signup, _calls = resale._setup(
        tmp_path, monkeypatch, upstream_price=PRICE, router_catalogue_price=PRICE)
    asks = [httpx.ReadTimeout("no answer"), dns_limits.DNSCheckTimeout("slow")]

    async def post(url, **kw):
        raise asks.pop(0)

    monkeypatch.setattr(outbound, "safe_post", post)
    answer = resale._invoke(router, resale._buyer(router, 1.0))
    assert answer.status_code == 502, answer.text
    assert asks == []
