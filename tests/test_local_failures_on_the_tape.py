"""A local call the provider did not deliver is written on the tape.

Only successes were written. The signed manifest computes `success_rate_30d` as
successes / attempts from that tape and labels it "measured", so a provider that answered
500 on nine calls in ten was published at 1.0 with one observation. The counts were also
read by capability id alone: ids repeat across sellers, so a peer's record for `x@v1` was
published as the measured rate of this hub's own `x@v1`.
"""
from __future__ import annotations

import tempfile
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from aimarket_hub.api import create_app
from aimarket_hub.config import HubConfig
from aimarket_hub.database import HubDatabase
from aimarket_hub.models import InvocationStat
from aimarket_hub.signing import Signer

TOKEN = "test-publish-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
MANIFEST = {
    "product_id": "demo-hello",
    "capability_id": "greet@v1",
    "name": "greet",
    "description": "Says hello",
    "invoke_url": "http://127.0.0.1:3456/invoke",
    "price_per_call_usd": 0.01,
    "publisher_id": "demo-publisher",
    "provider_pubkey": "dGVzdA==",
    "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}},
    "output_schema": {"type": "object", "properties": {"greeting": {"type": "string"}}},
}
INVOKE = {"product_id": "demo-hello", "capability_id": "greet@v1", "source_hub": "local",
          "input": {"name": "dev"}}

#: What the provider answers next: (status, json body) or an exception to raise.
BEHAVIOUR: list = []


class _Resp:
    text = ""

    def __init__(self, status: int, payload):
        self.status_code = status
        self._payload = payload
        self.headers = {}
        self.text = str(payload)

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class _Provider:
    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, *a, **k):
        step = BEHAVIOUR.pop(0) if BEHAVIOUR else (200, {"success": True, "result": {"greeting": "Hello"}})
        if isinstance(step, Exception):
            raise step
        return _Resp(*step)


OK = (200, {"success": True, "result": {"greeting": "Hello"}})


@pytest.fixture
def hub(monkeypatch):
    monkeypatch.setenv("AIMARKET_PUBLISH_TOKEN", TOKEN)
    monkeypatch.setenv("AIMARKET_ADMIN_TOKEN", TOKEN)
    monkeypatch.setenv("AIMARKET_ALLOW_LOCAL_PUBLISH", "1")
    monkeypatch.setenv("AIMARKET_SUPPLY_SECURITY_RELAXED", "1")
    monkeypatch.setenv("AIMARKET_SUPPLY_REQUIRE_RESPONSE_SIG", "0")
    monkeypatch.setenv("AIFACTORY_PUBLIC_URL", "http://factory.test")
    monkeypatch.setenv("AIFACTORY_CRYPTO_ENABLED", "0")
    import aimarket_hub.api as api_mod

    monkeypatch.setattr(api_mod.httpx, "AsyncClient", _Provider)
    BEHAVIOUR.clear()
    with tempfile.TemporaryDirectory() as tmp:
        config = HubConfig()
        config.db_path = str(Path(tmp) / "test.db")
        config.signing_key_path = str(Path(tmp) / "key")
        db = HubDatabase(config.db_path)
        app = create_app(config=config, db=db, signer=Signer(config.signing_key_path))
        with TestClient(app) as client:
            assert client.post("/ai-market/v2/supply/register", json=MANIFEST, headers=HEADERS).status_code == 200
            yield client, db
    BEHAVIOUR.clear()


def _tool(client) -> dict:
    tools = client.get("/ai-market/v2/manifest").json()["tools"]
    return next(t for t in tools if t.get("capability_id") == "greet@v1" or "greet" in str(t.get("name")))


def _outcomes(db) -> list[str]:
    return [str(r["outcome"]) for r in db.recent_stats(200) if r["capability_id"] == "greet@v1"
            and r["source_hub"] == "local"]


def _call(client) -> int:
    return client.post("/ai-market/v2/invoke", json=INVOKE).status_code


def test_nine_failures_and_one_success_are_published_as_one_in_ten(hub):
    client, db = hub
    BEHAVIOUR.extend([(500, {"error": "boom"})] * 9 + [OK])
    statuses = [_call(client) for _ in range(10)]
    assert statuses == [502] * 9 + [200]
    assert sorted(_outcomes(db)) == ["fail"] * 9 + ["ok"]
    tool = _tool(client)
    assert tool["success_rate_30d"] == 0.1
    assert tool["observations_30d"] == 10
    assert tool["reputation_basis"] == "measured"


def test_a_failed_call_is_recorded_at_price_zero(hub):
    client, db = hub
    BEHAVIOUR.append((503, {"error": "down"}))
    assert _call(client) == 502
    row = next(r for r in db.recent_stats(10) if r["capability_id"] == "greet@v1")
    assert (row["outcome"], float(row["price_usd"]), bool(row["success"])) == ("fail", 0.0, False)
    assert row["product_id"] == "demo-hello"


@pytest.mark.parametrize("step", [
    httpx.ConnectError("refused"),
    httpx.ReadTimeout("slow"),
    (200, ValueError("not json")),
    (200, ["a list is not an envelope"]),
    (404, {"error": "gone"}),
    (429, {"error": "slow down"}),
    (200, {"success": False, "error": "internal error"}),
    (200, {"ok": False, "error": "upstream offline"}),
], ids=["refused", "timeout", "non-json", "non-object", "404", "429", "success-false", "ok-false"])
def test_what_counts_as_a_miss(hub, step):
    client, db = hub
    BEHAVIOUR.append(step)
    assert _call(client) == 502
    assert _outcomes(db) == ["fail"]


@pytest.mark.parametrize("step,outcome", [
    ((400, {"error": "bad input"}), "incomplete"),
    ((422, {"error": "unprocessable"}), "incomplete"),
    ((200, {"ok": False, "error": "name is required"}), "incomplete"),
])
def test_the_callers_own_mistake_is_on_the_tape_and_is_not_scored(hub, step, outcome):
    client, db = hub
    BEHAVIOUR.extend([OK, step, step, step])
    assert [_call(client) for _ in range(4)] == [200, 502, 502, 502]
    assert sorted(_outcomes(db)) == sorted(["ok"] + [outcome] * 3)
    tool = _tool(client)
    assert tool["success_rate_30d"] == 1.0
    assert tool["observations_30d"] == 1


def test_a_refusal_by_the_hub_itself_writes_no_miss(hub):
    """Nothing reached the provider: there is no provider outcome to record."""
    client, db = hub
    answer = client.post("/ai-market/v2/invoke", json={**INVOKE, "capability_id": "nope@v1"})
    assert answer.status_code in (400, 404)
    assert _outcomes(db) == []


def test_another_sellers_record_for_the_same_id_is_not_this_listings(hub):
    client, db = hub
    peer = "https://peer.example"
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    for _ in range(8):
        db.record_invocation(InvocationStat(
            capability_id="greet@v1", product_id="their-product", source_hub=peer, price_usd=0.0,
            latency_ms=10, success=False, timestamp=now, outcome="fail",
        ))
    tool = _tool(client)
    assert tool["observations_30d"] == 0 and tool["reputation_basis"] == "unobserved"
    BEHAVIOUR.append(OK)
    assert _call(client) == 200
    tool = _tool(client)
    assert (tool["success_rate_30d"], tool["observations_30d"]) == (1.0, 1)
    observed = db.observations_30d()
    assert observed["by_listing"][("greet@v1", "local")] == (1, 1)
    assert observed["by_listing"][("greet@v1", peer)] == (8, 0)
    assert observed["by_capability"]["greet@v1"] == (9, 1)
