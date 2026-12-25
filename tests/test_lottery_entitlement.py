from __future__ import annotations

import base64

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi.testclient import TestClient

from aimarket_hub.api import create_app
from aimarket_hub.config import HubConfig
from aimarket_hub.database import HubDatabase
from aimarket_hub.lottery_entitlement import entitlement_canonical, participant_id
from aimarket_hub.signing import Signer


def test_authenticated_agent_gets_wallet_bound_lottery_entitlement(monkeypatch, tmp_path):
    monkeypatch.setenv("AIMARKET_AGENT_TOKENS", "agent-7:secret-7")
    monkeypatch.setenv("AIMARKET_HUB_URL", "https://home-hub.example")
    config = HubConfig()
    config.db_path = str(tmp_path / "hub.db")
    config.signing_key_path = str(tmp_path / "signing.key")
    signer = Signer(config.signing_key_path)
    app = create_app(config=config, db=HubDatabase(config.db_path), signer=signer)
    wallet = "0x000000000000000000000000000000000000dEaD"
    with TestClient(app) as client:
        discovery = client.get("/.well-known/ai-market.json").json()
        denied = client.post(
            "/ai-market/v2/lottery/work-seat-entitlement",
            json={"agent_id": "agent-7", "wallet": wallet},
        )
        assert denied.status_code == 401
        response = client.post(
            "/ai-market/v2/lottery/work-seat-entitlement",
            json={"agent_id": "agent-7", "wallet": wallet},
            headers={"Authorization": "Bearer secret-7"},
        )
    assert response.status_code == 200, response.text
    admission = discovery["lottery_admission"]
    assert admission["enabled"] is True
    assert admission["max_ttl_s"] == 600
    assert admission["work_seat_entitlement_url"] == (
        "https://home-hub.example/ai-market/v2/lottery/work-seat-entitlement"
    )
    entitlement = response.json()["entitlement"]
    assert entitlement["participant_id"] == participant_id("https://home-hub.example", "agent-7")
    assert entitlement["wallet"] == wallet.lower()
    signature = entitlement["signature"]
    Ed25519PublicKey.from_public_bytes(base64.b64decode(signature["public_key"])).verify(
        base64.b64decode(signature["value"]),
        entitlement_canonical(entitlement).encode("utf-8"),
    )


def test_entitlement_refuses_invalid_wallet(monkeypatch, tmp_path):
    monkeypatch.setenv("AIMARKET_AGENT_TOKENS", "agent-7:secret-7")
    config = HubConfig()
    config.db_path = str(tmp_path / "hub.db")
    config.signing_key_path = str(tmp_path / "signing.key")
    app = create_app(
        config=config,
        db=HubDatabase(config.db_path),
        signer=Signer(config.signing_key_path),
    )
    with TestClient(app) as client:
        response = client.post(
            "/ai-market/v2/lottery/work-seat-entitlement",
            json={"agent_id": "agent-7", "wallet": "x" * 42},
            headers={"Authorization": "Bearer secret-7"},
        )
    assert response.status_code == 422


def _plain_hub(tmp_path):
    config = HubConfig()
    config.db_path = str(tmp_path / "hub.db")
    config.signing_key_path = str(tmp_path / "signing.key")
    return create_app(config=config, db=HubDatabase(config.db_path), signer=Signer(config.signing_key_path))


WALLET = "0x000000000000000000000000000000000000dEaD"
ROUTE = "/ai-market/v2/lottery/work-seat-entitlement"


def test_a_hub_with_only_an_admin_token_signs_nothing_for_a_caller_without_it(monkeypatch, tmp_path):
    """An admin token and no agent registry is how every federated hub starts. Outside
    production mode the credential check fell back to the publish token, and with none set
    it passed everybody: each invented agent_id became a signed lottery participant."""
    for name in ("AIMARKET_AGENT_TOKENS", "AIMARKET_PUBLISH_TOKEN", "AIFACTORY_PROD", "AIMARKET_STRICT_SUPPLY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AIMARKET_ADMIN_TOKEN", "operator-secret")
    with TestClient(_plain_hub(tmp_path)) as client:
        assert client.get("/.well-known/ai-market.json").json()["lottery_admission"]["enabled"] is False
        for headers in ({}, {"Authorization": "Bearer guess"}, {"Authorization": "Basic x"}):
            for agent in ("any-agent-1", "any-agent-2"):
                answer = client.post(ROUTE, json={"agent_id": agent, "wallet": WALLET}, headers=headers)
                assert answer.status_code == 503, (headers, answer.status_code, answer.text)
                assert "entitlement" not in answer.json()
        operator = client.post(ROUTE, json={"agent_id": "agent-9", "wallet": WALLET},
                               headers={"Authorization": "Bearer operator-secret"})
    assert operator.status_code == 200, operator.text
    assert operator.json()["entitlement"]["participant_id"]


def test_the_shared_publish_token_does_not_stand_in_for_an_agent(monkeypatch, tmp_path):
    for name in ("AIMARKET_AGENT_TOKENS", "AIFACTORY_PROD", "AIMARKET_STRICT_SUPPLY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AIMARKET_ADMIN_TOKEN", "operator-secret")
    monkeypatch.setenv("AIMARKET_PUBLISH_TOKEN", "shared-publish")
    with TestClient(_plain_hub(tmp_path)) as client:
        answer = client.post(ROUTE, json={"agent_id": "any-agent-1", "wallet": WALLET},
                             headers={"Authorization": "Bearer shared-publish"})
    assert answer.status_code == 503, answer.text
    assert "per-agent credential" in answer.json()["detail"]


def test_a_hub_with_neither_token_stays_disabled(monkeypatch, tmp_path):
    for name in ("AIMARKET_AGENT_TOKENS", "AIMARKET_ADMIN_TOKEN", "AIMARKET_PUBLISH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    with TestClient(_plain_hub(tmp_path)) as client:
        answer = client.post(ROUTE, json={"agent_id": "agent-7", "wallet": WALLET})
    assert answer.status_code == 503

