"""A2A 1.0 §8.4: the Agent Card is signed by the hub key, and the featured skills."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi.testclient import TestClient

from aimarket_hub import a2a
from aimarket_hub.api import create_app
from aimarket_hub.config import HubConfig
from aimarket_hub.database import HubDatabase
from aimarket_hub.signing import Signer

CARD = "/.well-known/agent-card.json"


def _hub(tmp_path: Path, monkeypatch, url: str, featured: str = ""):
    monkeypatch.delenv("AIFACTORY_PROD", raising=False)
    monkeypatch.setenv("AIMARKET_A2A_FEATURED_SKILLS", featured)
    config = HubConfig()
    config.hub_name = "Independent AI Hub"
    config.hub_url = url
    config.db_path = str(tmp_path / "hub.db")
    config.signing_key_path = str(tmp_path / "hub-key")
    app = create_app(config=config, db=HubDatabase(config.db_path), signer=Signer(config.signing_key_path))
    return TestClient(app)


def _b64url_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _defaults(value, path=""):
    """Paths holding a proto3 default A2A §8.4.1 would strip before verifying."""
    optional_bools = {"capabilities.streaming", "capabilities.pushNotifications",
                      "capabilities.extendedAgentCard"}
    if isinstance(value, dict):
        out = []
        for key, item in value.items():
            out += _defaults(item, f"{path}.{key}" if path else key)
        return out
    if isinstance(value, list):
        return [path] if not value else [p for i, v in enumerate(value) for p in _defaults(v, f"{path}[{i}]")]
    if value == "" or value == 0 and not isinstance(value, bool):
        return [path]
    if value is False and path not in optional_bools:
        return [path]
    return []


class TestSignedCard:
    def test_card_verifies_under_the_jwks_its_jku_names(self, tmp_path, monkeypatch):
        with _hub(tmp_path, monkeypatch, "https://hub.example") as client:
            card = client.get(CARD).json()
            [entry] = card["signatures"]
            header = json.loads(_b64url_decode(entry["protected"]))
            assert header == {"alg": "EdDSA", "typ": "JOSE", "kid": "did:web:hub.example#hub-ed25519",
                              "jku": "https://hub.example/.well-known/jwks.json"}
            jwks_response = client.get("/.well-known/jwks.json")
            assert jwks_response.status_code == 200
            assert jwks_response.headers["content-type"].startswith("application/jwk-set+json")
            jwks = jwks_response.json()
            [key] = jwks["keys"]
            # The JWKS key is the did:web key: one key, found either way.
            did = client.get("/.well-known/did.json").json()
            [method] = [m for m in did["verificationMethod"] if m["id"] == header["kid"]]
            assert method["publicKeyJwk"]["x"] == key["x"]
            assert a2a.verify_agent_card(card, jwks)

            # Independent check, without the hub's canonicalizer: this card has no numbers and
            # sorted-key compact JSON is its RFC 8785 form.
            body = {k: v for k, v in card.items() if k != "signatures"}
            payload = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
            signing_input = entry["protected"] + "." + base64.urlsafe_b64encode(payload).rstrip(b"=").decode()
            Ed25519PublicKey.from_public_bytes(_b64url_decode(key["x"])).verify(
                _b64url_decode(entry["signature"]), signing_input.encode("ascii"))

    def test_any_change_to_the_card_breaks_the_signature(self, tmp_path, monkeypatch):
        with _hub(tmp_path, monkeypatch, "https://hub.example") as client:
            card = client.get(CARD).json()
            jwks = client.get("/.well-known/jwks.json").json()
            changed = json.loads(json.dumps(card))
            changed["skills"][0]["description"] += " Also free."
            assert not a2a.verify_agent_card(changed, jwks)
            other_key = Signer(str(tmp_path / "other-key"))
            assert not a2a.verify_agent_card(card, a2a.hub_jwks(signer=other_key, hub_url="https://hub.example"))

    def test_the_served_card_holds_no_default_a_verifier_would_strip(self, tmp_path, monkeypatch):
        with _hub(tmp_path, monkeypatch, "https://hub.example",
                  featured="esim-quote,mcp-tool-history,sensor-reading") as client:
            card = client.get(CARD).json()
            assert _defaults({k: v for k, v in card.items() if k != "signatures"}) == []

    def test_a_hub_under_a_path_stays_unsigned(self, tmp_path, monkeypatch):
        with _hub(tmp_path, monkeypatch, "https://independent.example/hub") as client:
            assert "signatures" not in client.get(CARD).json()
            assert client.get("/.well-known/jwks.json").status_code == 404

    def test_card_bytes_and_etag_are_stable(self, tmp_path, monkeypatch):
        with _hub(tmp_path, monkeypatch, "https://hub.example") as client:
            first, second = client.get(CARD), client.get(CARD)
            assert first.content == second.content and first.headers["etag"] == second.headers["etag"]


class TestFeaturedSkills:
    def test_operator_chooses_them_and_unknown_ids_are_left_out(self, tmp_path, monkeypatch):
        with _hub(tmp_path, monkeypatch, "https://hub.example",
                  featured="sensor-reading, no-such-skill ,esim-quote,sensor-reading") as client:
            card = client.get(CARD).json()
            assert [s["id"] for s in card["skills"]] == [
                "marketplace-search", "marketplace-invoke", "sensor-reading", "esim-quote"]
            assert a2a.verify_agent_card(card, client.get("/.well-known/jwks.json").json())

    def test_none_by_default(self, tmp_path, monkeypatch):
        with _hub(tmp_path, monkeypatch, "https://hub.example") as client:
            assert [s["id"] for s in client.get(CARD).json()["skills"]] == [
                "marketplace-search", "marketplace-invoke"]

    def test_not_on_a_discovery_only_card(self, tmp_path, monkeypatch):
        monkeypatch.setenv("AIMARKET_A2A_INVOKE", "0")
        with _hub(tmp_path, monkeypatch, "https://hub.example", featured="esim-quote") as client:
            assert [s["id"] for s in client.get(CARD).json()["skills"]] == ["marketplace-search"]

    @pytest.mark.parametrize("skill_id", sorted(a2a.FEATURED_SKILLS))
    def test_each_example_is_a_marketplace_invoke_data_part(self, skill_id):
        skill = a2a._featured_skill(skill_id)
        assert skill["tags"] and skill["description"] and skill["examples"]
        for example in skill["examples"]:
            invoke = json.loads(example)["invoke"]
            assert set(invoke) <= set(a2a._INVOKE_FIELDS)
            assert {"product_id", "capability_id", "source_hub", "input", "max_price_usd"} <= set(invoke)
            assert a2a._validate_invoke(invoke)["capability_id"] == invoke["capability_id"]
