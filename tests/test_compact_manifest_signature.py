"""The compact manifest form (spec §7.3.2.1): a bare base64 string over the WHOLE manifest.

Machina (mach402.dev), the one outside implementation of the hub protocol that kept knocking,
signs its manifest as a bare base64 Ed25519 string over the manifest without `signature`, keys
sorted, compact separators — the canonical our own `/.well-known/ai-market.json` is signed with —
and advertises the key as `signer_public_key`. From 2026-10-19 to 2026-12-04 every assay refused
it on the shape. These tests pin what is accepted now and what still is not.
"""

from __future__ import annotations

import asyncio
import pathlib
import tempfile
import time

import pytest

from aimarket_hub.config import HubConfig
from aimarket_hub.database import HubDatabase
from aimarket_hub.federation_assay import _why_unsigned, run_assay
from aimarket_hub.signing import Signer
from aimarket_hub.validator import _basic_manifest_check, validate_manifest

STRANGER = "https://stranger.example"


@pytest.fixture
def peer() -> Signer:
    return Signer(str(pathlib.Path(tempfile.mkdtemp()) / "peer-key"))


def compact_manifest(peer: Signer, **extra) -> dict:
    """A manifest shaped like Machina's: x402 tools served at their own URL, compact signature."""
    manifest = {
        "protocol_version": "v2",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "hub": STRANGER,
        "signer_public_key": peer.public_key_b64,
        "tools": [{
            "name": "scan_python",
            "description": "POST /scan/python -- scan Python for secrets and injection. Price $0.020/call.",
            "endpoint": f"{STRANGER}/scan/python",
            "method": "POST",
            "price_usd": 0.02,
            "payment": "x402/seller_direct",
            "input_schema": {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"]},
        }],
        **extra,
    }
    manifest["signature"] = peer.sign_canonical(Signer.object_canonical(manifest))
    return manifest


def test_the_compact_form_verifies_under_the_advertised_key(peer):
    manifest = compact_manifest(peer)
    assert isinstance(manifest["signature"], str)
    assert peer.verify_manifest_signature(manifest, peer.public_key_b64) is True


def test_every_field_of_the_manifest_is_covered(peer):
    manifest = compact_manifest(peer)
    for change in ({"price_usd": 0.0}, {"endpoint": "https://elsewhere.example/scan"}):
        tampered = {**manifest, "tools": [{**manifest["tools"][0], **change}]}
        assert peer.verify_manifest_signature(tampered, peer.public_key_b64) is False
    assert peer.verify_manifest_signature({**manifest, "hub": "https://x.example"}, peer.public_key_b64) is False
    assert peer.verify_manifest_signature({**manifest, "generated_at": "2020-01-01T00:00:00Z"},
                                          peer.public_key_b64) is False


def test_another_key_or_no_key_does_not_verify(peer):
    manifest = compact_manifest(peer)
    other = Signer(str(pathlib.Path(tempfile.mkdtemp()) / "other"))
    assert peer.verify_manifest_signature(manifest, other.public_key_b64) is False
    assert peer.verify_manifest_signature(manifest, "") is False


def test_a_bare_string_over_the_five_field_canonical_is_still_refused(peer):
    """negative/manifest-signature-bare-string.json: right bytes over §7.3.2, wrong shape."""
    manifest = compact_manifest(peer)
    manifest["signature"] = peer.sign_canonical(peer.manifest_canonical(manifest))
    assert peer.verify_manifest_signature(manifest, peer.public_key_b64) is False
    why = _why_unsigned(peer, manifest, peer.public_key_b64)
    assert "does not verify over the whole manifest" in why and "§7.3.2.1" in why


def test_no_downgrade_where_post_quantum_is_pinned_or_required(peer, monkeypatch):
    manifest = compact_manifest(peer)
    assert peer.verify_manifest_signature(manifest, peer.public_key_b64, "pinned-ml-dsa-key") is False
    monkeypatch.setenv("AIMARKET_PQC_REQUIRE", "1")
    monkeypatch.setattr("aimarket_hub.signing._PQ_LIB", True, raising=False)
    assert peer.verify_manifest_signature(manifest, peer.public_key_b64) is False
    assert "carries no ML-DSA" in _why_unsigned(peer, manifest, peer.public_key_b64)


def test_the_object_form_is_unchanged(peer):
    manifest = compact_manifest(peer)
    manifest["signature"] = peer.sign_manifest(manifest)
    assert peer.verify_manifest_signature(manifest, peer.public_key_b64) is True
    # An object whose value is over the whole document is not the compact form: it stays refused.
    manifest["signature"] = {"algorithm": "ed25519", "public_key": peer.public_key_b64,
                             "value": peer.sign_canonical(Signer.object_canonical(manifest))}
    assert peer.verify_manifest_signature(manifest, peer.public_key_b64) is False


def test_the_schema_and_the_fallback_check_take_the_string(peer):
    manifest = compact_manifest(peer)
    assert validate_manifest(manifest) == []
    assert _basic_manifest_check(manifest) == []
    assert validate_manifest({**manifest, "signature": ""}) != []
    assert validate_manifest({**manifest, "signature": 7}) != []
    assert "signature is required" in _basic_manifest_check({**manifest, "signature": ""})


def test_the_assay_admits_a_compact_manifest(tmp_path, peer, monkeypatch):
    import aimarket_hub.crawler as crawler

    monkeypatch.setattr(crawler, "_url_is_safe", lambda url: url.startswith("https://"))
    db = HubDatabase(tmp_path / "hub.db")
    signer = Signer(str(tmp_path / "key"))
    config = HubConfig()
    config.db_path = str(tmp_path / "hub.db")
    manifest = compact_manifest(peer)
    well_known = {
        "name": "Stranger", "protocol_versions": ["v1", "v2"], "hub_url": STRANGER,
        "manifest_url": f"{STRANGER}/ai-market/v2/manifest", "signer_public_key": peer.public_key_b64,
        "payment_configured": True,
    }

    async def get_json(url):
        return well_known if url.endswith("ai-market.json") else manifest

    async def post_json(_url, _body, _headers):
        return {"http_status": 402, "json": {"x402Version": 1, "accepts": []}, "bytes": 40}

    dossier = asyncio.run(run_assay(STRANGER, config=config, db=db, signer=signer,
                                    get_json=get_json, post_json=post_json, crawl_on_admit=False))
    checks = {c["id"]: c for c in dossier["checks"]}
    assert checks["manifest_schema"]["ok"] is True, checks["manifest_schema"]
    assert checks["manifest_signed"]["ok"] is True, checks["manifest_signed"]
    assert checks["manifest_fresh"]["ok"] is True
