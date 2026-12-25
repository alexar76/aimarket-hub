"""The numbers of a published listing are checked before they are stored.

`validate_manifest` checked the price and passed `p50_latency_ms`, `success_rate_30d` and
`trust_score` through `int()` / `float()`. `"success_rate_30d": "inf"` was accepted and
stored; the signed manifest then answered 500 for every reader (the JSON response refuses
a non-finite float), and stayed that way until the row was rewritten by hand. Peer hubs
read that manifest: after their verification bound they drop this hub's catalogue.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aimarket_hub.api import create_app
from aimarket_hub.config import HubConfig
from aimarket_hub.database import HubDatabase
from aimarket_hub.publish import MAX_DECLARED_LATENCY_MS, validate_manifest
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

@pytest.fixture(autouse=True)
def _local_invoke_url_allowed(monkeypatch):
    """MANIFEST names a loopback provider, as tests/test_publish.py does."""
    monkeypatch.setenv("AIMARKET_ALLOW_LOCAL_PUBLISH", "1")


BAD = [
    ("success_rate_30d", "inf"), ("success_rate_30d", "-inf"), ("success_rate_30d", "nan"),
    ("success_rate_30d", float("inf")), ("success_rate_30d", 1.01), ("success_rate_30d", -0.1),
    ("success_rate_30d", "high"), ("success_rate_30d", True), ("success_rate_30d", [0.9]),
    ("p50_latency_ms", "inf"), ("p50_latency_ms", float("nan")), ("p50_latency_ms", -1),
    ("p50_latency_ms", MAX_DECLARED_LATENCY_MS + 1), ("p50_latency_ms", "soon"),
    ("p50_latency_ms", {"ms": 5}), ("p50_latency_ms", False),
    ("trust_score", "inf"), ("trust_score", 2), ("trust_score", -1), ("trust_score", "best"),
    ("price_per_call_usd", "inf"), ("price_per_call_usd", float("nan")), ("price_per_call_usd", -0.01),
    ("price_per_call_usd", 1000.5), ("price_per_call_usd", True), ("price_per_call_usd", [1]),
    ("price_per_call_usd", "free"),
]


@pytest.mark.parametrize("key,value", BAD, ids=[f"{k}={v!r}" for k, v in BAD])
def test_a_number_that_cannot_be_what_it_names_is_refused_as_a_value_error(key, value):
    """ValueError is what the route turns into 400; TypeError or OverflowError became 500."""
    with pytest.raises(ValueError, match=key):
        validate_manifest({**MANIFEST, key: value})


def test_absent_and_null_numbers_take_the_defaults():
    cap = validate_manifest({k: v for k, v in MANIFEST.items() if k != "price_per_call_usd"})
    assert (cap.price_per_call_usd, cap.p50_latency_ms, cap.success_rate_30d) == (0.01, 200, 0.99)
    cap = validate_manifest({**MANIFEST, "p50_latency_ms": None, "success_rate_30d": None})
    assert (cap.p50_latency_ms, cap.success_rate_30d) == (200, 0.99)


def test_numbers_inside_the_ranges_are_kept_and_numeric_strings_still_read():
    cap = validate_manifest({**MANIFEST, "p50_latency_ms": "850", "success_rate_30d": "0.5",
                             "price_per_call_usd": "1000"})
    assert (cap.price_per_call_usd, cap.p50_latency_ms, cap.success_rate_30d) == (1000.0, 850, 0.5)
    cap = validate_manifest({**MANIFEST, "p50_latency_ms": 0, "success_rate_30d": 0, "price_per_call_usd": 0})
    assert (cap.price_per_call_usd, cap.p50_latency_ms, cap.success_rate_30d) == (0.0, 0, 0.0)
    cap = validate_manifest({**MANIFEST, "p50_latency_ms": MAX_DECLARED_LATENCY_MS, "success_rate_30d": 1})
    assert (cap.p50_latency_ms, cap.success_rate_30d) == (MAX_DECLARED_LATENCY_MS, 1.0)
    assert isinstance(cap.p50_latency_ms, int)


@pytest.fixture
def hub(monkeypatch):
    monkeypatch.setenv("AIMARKET_PUBLISH_TOKEN", TOKEN)
    monkeypatch.setenv("AIMARKET_ADMIN_TOKEN", TOKEN)
    monkeypatch.setenv("AIMARKET_ALLOW_LOCAL_PUBLISH", "1")
    monkeypatch.setenv("AIMARKET_SUPPLY_SECURITY_RELAXED", "1")
    monkeypatch.setenv("AIMARKET_SUPPLY_REQUIRE_RESPONSE_SIG", "0")
    monkeypatch.setenv("AIFACTORY_CRYPTO_ENABLED", "0")
    with tempfile.TemporaryDirectory() as tmp:
        config = HubConfig()
        config.db_path = str(Path(tmp) / "test.db")
        config.signing_key_path = str(Path(tmp) / "key")
        db = HubDatabase(config.db_path)
        app = create_app(config=config, db=db, signer=Signer(config.signing_key_path))
        with TestClient(app) as client:
            yield client, db


@pytest.mark.parametrize("key,value", [("success_rate_30d", "inf"), ("p50_latency_ms", "inf"),
                                       ("success_rate_30d", None), ("price_per_call_usd", [1])])
def test_the_route_answers_400_or_stores_a_usable_row_and_the_manifest_stays_up(hub, key, value):
    client, _ = hub
    assert client.get("/ai-market/v2/manifest").status_code == 200
    answer = client.post("/ai-market/v2/supply/register", json={**MANIFEST, key: value}, headers=HEADERS)
    if value is None:
        assert answer.status_code == 200, answer.text
    else:
        assert answer.status_code == 400, answer.text
        assert key in answer.json()["detail"]
    manifest = client.get("/ai-market/v2/manifest")
    assert manifest.status_code == 200, manifest.text


@pytest.mark.parametrize("stored", [float("inf"), float("-inf"), None, "0.9x"])
def test_a_bad_number_already_in_a_row_does_not_take_the_manifest_down(hub, stored):
    """What an older hub accepted is still in the table after the upgrade."""
    client, db = hub
    assert client.post("/ai-market/v2/supply/register", json=MANIFEST, headers=HEADERS).status_code == 200
    db._conn.execute(
        "UPDATE capabilities SET success_rate_30d=?, p50_latency_ms=? WHERE capability_id=?",
        (stored, stored, "greet@v1"),
    )
    db._conn.commit()
    manifest = client.get("/ai-market/v2/manifest")
    assert manifest.status_code == 200, manifest.text
    tool = next(t for t in manifest.json()["tools"] if t.get("capability_id") == "greet@v1"
                or t.get("name", "").startswith("greet"))
    assert tool["success_rate_30d"] == 0.97 and tool["p50_latency_ms"] == 3000
    assert client.get("/ai-market/v2/search", params={"q": "hello"}).status_code == 200
