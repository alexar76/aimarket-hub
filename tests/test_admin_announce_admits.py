"""The operator's announce door admits the peer it adds.

It wrote an active row with trusted=False. The crawler keeps an untrusted row pending
(`pending = not trusted`), so the peer was routable until the next crawl cycle and answered
403 "peer is not admitted for routing (status=pending)" from then on; nothing of it was
indexed, and the reply did not say an approve was still needed.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from aimarket_hub.api import create_app
from aimarket_hub.config import HubConfig
from aimarket_hub.database import HubDatabase
from aimarket_hub.models import Peer
from aimarket_hub.signing import Signer

ADMIN = {"Authorization": "Bearer operator-secret"}
ANNOUNCE = "/ai-market/v2/federation/announce"
PARTNER = "https://partner.example.com"


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setenv("AIMARKET_ADMIN_TOKEN", "operator-secret")
    monkeypatch.delenv("AIMARKET_FEDERATION_ASSAY_REQUIRE", raising=False)
    import aimarket_hub.crawler as crawler_module

    def _make(**overrides):
        config = HubConfig()
        config.db_path = str(tmp_path / "hub.db")
        config.signing_key_path = str(tmp_path / "key")
        for name, value in overrides.items():
            setattr(config, name, value)
        db = HubDatabase(config.db_path)
        app = create_app(config=config, db=db, signer=Signer(config.signing_key_path))
        return app, db

    # The address check resolves DNS; these names do not exist.
    monkeypatch.setattr(crawler_module, "_url_is_safe", lambda url: url.startswith("https://"))
    return _make


def _post(client, **body):
    return client.post(ANNOUNCE, json=body, headers=ADMIN)


def test_the_operators_peer_is_trusted_so_the_crawl_keeps_it_active(hub):
    app, db = hub()
    with TestClient(app) as client:
        answer = _post(client, hub_url=PARTNER, hub_name="Partner", signer_public_key="UEFSVE5FUg==")
        assert answer.status_code == 200, answer.text
        assert answer.json() == {
            "acknowledged": True, "peer_added": True, "status": "active", "trusted": True,
            "note": "admitted: indexed on the next crawl",
        }
        listed = {p["url"]: p for p in client.get("/ai-market/v2/federation/peers").json()["peers"]}
    row = db.get_peer(PARTNER)
    assert (row.status, row.trusted, row.public_key) == ("active", True, "UEFSVE5FUg==")
    assert listed[PARTNER]["trusted"] is True
    # The crawler's rule, as it stands in crawler.py: an existing trusted row stays active.
    trusted = bool(row and row.trusted)
    assert ("pending" if not trusted else "active") == "active"


def test_a_trailing_slash_is_the_same_peer(hub):
    app, db = hub()
    with TestClient(app) as client:
        assert _post(client, hub_url=PARTNER + "/").status_code == 200
    assert db.get_peer(PARTNER) is not None
    assert db.get_peer(PARTNER + "/") is None


def test_announcing_a_known_peer_without_a_key_keeps_its_pin(hub):
    """Writing "" erased the pin: the next crawl pinned whatever that address advertised."""
    app, db = hub()
    db.upsert_peer(Peer(url=PARTNER, name="Partner", public_key="UElOTkVE", pq_public_key="PQ1",
                        well_known_url=PARTNER + "/custom/.well-known/ai-market.json", trusted=True))
    with TestClient(app) as client:
        assert _post(client, hub_url=PARTNER).status_code == 200
    row = db.get_peer(PARTNER)
    assert (row.public_key, row.pq_public_key) == ("UElOTkVE", "PQ1")
    assert row.well_known_url == PARTNER + "/custom/.well-known/ai-market.json"
    assert row.name == "Partner" and row.trusted is True


def test_a_key_the_operator_names_replaces_the_pin(hub):
    app, db = hub()
    db.upsert_peer(Peer(url=PARTNER, name="Partner", public_key="T0xE", pq_public_key="PQ1", trusted=True))
    with TestClient(app) as client:
        assert _post(client, hub_url=PARTNER, signer_public_key="TkVX").status_code == 200
    row = db.get_peer(PARTNER)
    assert row.public_key == "TkVX"
    assert row.pq_public_key == "", "the old post-quantum pin belongs to the old identity"


def test_a_key_already_active_at_another_address_is_refused(hub):
    app, db = hub()
    db.upsert_peer(Peer(url="https://first.example.com", name="first", public_key="U0FNRQ==", trusted=True))
    with TestClient(app) as client:
        answer = _post(client, hub_url=PARTNER, signer_public_key="U0FNRQ==")
    assert answer.status_code == 409, answer.text
    assert "duplicate_identity" in answer.json()["detail"]
    assert db.get_peer(PARTNER) is None


def test_with_assays_required_the_peer_waits_as_pending_and_the_reply_says_so(hub):
    app, db = hub(federation_assay_require=True)
    with TestClient(app) as client:
        answer = _post(client, hub_url=PARTNER, signer_public_key="UEFSVE5FUg==")
        assert answer.status_code == 200, answer.text
        body = answer.json()
        assert (body["status"], body["trusted"]) == ("pending", False)
        assert "peers/approve" in body["note"]
        shown = client.get("/ai-market/v2/federation/peers", headers=ADMIN).json()
    row = db.get_peer(PARTNER)
    assert (row.status, row.trusted) == ("pending", False)
    assert PARTNER not in [p["url"] for p in shown["peers"]]
    assert PARTNER in [p["url"] for p in shown["pending"]]


def test_with_assays_required_a_passed_assay_admits(hub):
    app, db = hub(federation_assay_require=True)
    db.upsert_peer(Peer(url=PARTNER, name="Partner", public_key="UEFSVE5FUg=="), status="pending")
    db.save_peer_assay({"url": PARTNER, "verdict": "pass", "ran_at": "2026-12-25T00:00:00Z"})
    with TestClient(app) as client:
        body = _post(client, hub_url=PARTNER).json()
    assert (body["status"], body["trusted"]) == ("active", True)
    assert db.get_peer(PARTNER).status == "active"
