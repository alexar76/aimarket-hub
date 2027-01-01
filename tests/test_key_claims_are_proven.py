"""A public key is printed on its owner's page. Repeating it proves nothing.

Audit of 2026-12-25, two findings about discovery documents (`/.well-known/ai-market.json`):

* A row moved to another address, or was deleted as an alias of a known hub, because the
  `signer_public_key` text on two pages was equal. Both now ask for a signature by that key.
* Who the x402 bridge pays, and whether a routing fee is due, was read from a document whose
  signature nobody checked.
"""

from __future__ import annotations

import asyncio

import pytest

from aimarket_hub import crawler as crawler_mod
from aimarket_hub import federation_assay, peer_routing
from aimarket_hub.config import HubConfig
from aimarket_hub.crawler import Crawler
from aimarket_hub.database import HubDatabase
from aimarket_hub.models import Peer
from aimarket_hub.signing import Signer, pqc_available

OLD, NEW = "https://old-name.example", "https://new-name.example"
PAYEE, THIEF = "0x" + "aa" * 20, "0x" + "bb" * 20
pqc_only = pytest.mark.skipif(not pqc_available(), reason="dilithium-py not installed")


@pytest.fixture(autouse=True)
def _fresh_routing_cache():
    names = ("_peer_endpoint_cache", "_peer_seller_direct", "_peer_bills_x402", "_peer_x402_payees",
             "_peers_seen_signing")
    for name in names:
        getattr(peer_routing, name).clear()
    yield
    for name in names:
        getattr(peer_routing, name).clear()


class _Resp:
    status_code = 200

    def __init__(self, doc):
        self._doc = doc

    def json(self):
        return self._doc


def _well_known(signer: Signer, home: str, *, signed: bool = True, **extra) -> dict:
    doc = {"name": "Hub", "protocol_versions": ["v2"], "manifest_url": f"{home}/ai-market/v2/manifest",
           "signer_public_key": signer.public_key_b64, "capabilities_count": 0, **extra}
    if signed:
        doc["signature"] = signer.sign_object(doc)
    return doc


# ── a hub that moved ─────────────────────────────────────────────────────────────────────


def _crawl(tmp_path, monkeypatch, pages: dict[str, dict], *, key: str):
    """One crawl of OLD, an approved peer pinned to `key`; `pages` is what each address serves."""
    config = HubConfig()
    config.db_path = str(tmp_path / "hub.db")
    config.signing_key_path = str(tmp_path / "self")
    db = HubDatabase(config.db_path)
    db.upsert_peer(Peer(url=OLD, name="Old", public_key=key, trusted=True,
                        well_known_url=f"{OLD}/.well-known/ai-market.json"), status="active")
    crawler = Crawler(config=config, db=db, signer=Signer(tmp_path / "self"))

    async def safe_get(url, *a, **kw):
        for base, doc in pages.items():
            if url == f"{base}/.well-known/ai-market.json":
                return _Resp(doc)
        raise RuntimeError(f"not served: {url}")

    monkeypatch.setattr(crawler, "_safe_get", safe_get)
    monkeypatch.setattr(crawler_mod, "_url_is_safe", lambda u: True)
    asyncio.run(crawler._crawl_one(f"{OLD}/.well-known/ai-market.json", 0, "seed"))
    return db


def test_a_hub_that_signs_at_both_names_moves_and_keeps_its_trust(tmp_path, monkeypatch):
    hub = Signer(tmp_path / "hub")
    db = _crawl(tmp_path, monkeypatch, {OLD: _well_known(hub, NEW), NEW: _well_known(hub, NEW)},
                key=hub.public_key_b64)
    assert db.get_peer(OLD) is None
    moved = db.get_peer(NEW)
    assert moved.trusted and moved.status == "active" and moved.public_key == hub.public_key_b64


@pytest.mark.parametrize("case", ["old_unsigned", "new_unsigned", "both_unsigned", "new_forged", "new_names_another"])
def test_a_copied_key_does_not_move_an_approved_peer(tmp_path, monkeypatch, case):
    hub, thief = Signer(tmp_path / "hub"), Signer(tmp_path / "thief")
    old = _well_known(hub, NEW, signed=case not in ("old_unsigned", "both_unsigned"))
    new = _well_known(hub, NEW, signed=case not in ("new_unsigned", "both_unsigned"))
    if case == "new_forged":                       # the copied key, signed by somebody else
        new["signature"] = thief.sign_object({k: v for k, v in new.items() if k != "signature"})
    if case == "new_names_another":                # a genuine page of that hub, served elsewhere
        new = _well_known(hub, "https://third.example")
    db = _crawl(tmp_path, monkeypatch, {OLD: old, NEW: new}, key=hub.public_key_b64)
    assert db.get_peer(NEW) is None, "trust went to an address that proved nothing"
    assert db.get_peer(OLD) is not None and db.get_peer(OLD).trusted


# ── an address that says it is a known hub ───────────────────────────────────────────────


def _assay(tmp_path, monkeypatch, doc: dict, known_key: str):
    monkeypatch.setattr(federation_assay, "_url_is_safe", lambda u: True, raising=False)
    db = HubDatabase(str(tmp_path / "assay.db"))
    db.upsert_peer(Peer(url="https://known.example", name="Known", public_key=known_key, trusted=True), status="active")
    db.upsert_peer(Peer(url=NEW, name="Newcomer", trusted=False), status="pending")

    async def get_json(url):
        if url.endswith("ai-market.json"):
            return doc
        raise RuntimeError("nothing else is served")

    async def post_json(*_a):
        raise AssertionError("nothing to probe")

    dossier = asyncio.run(federation_assay.run_assay(
        NEW, config=HubConfig(), db=db, signer=Signer(tmp_path / "self"), get_json=get_json,
        post_json=post_json, crawl_on_admit=False))
    return db, dossier


def test_only_a_signature_makes_an_address_an_alias(tmp_path, monkeypatch):
    hub = Signer(tmp_path / "hub")
    db, dossier = _assay(tmp_path, monkeypatch, _well_known(hub, NEW), hub.public_key_b64)
    assert dossier["verdict"] == "alias" and db.get_peer(NEW) is None


def test_a_copied_key_is_reported_and_the_row_stays(tmp_path, monkeypatch):
    hub = Signer(tmp_path / "hub")
    db, dossier = _assay(tmp_path, monkeypatch, _well_known(hub, NEW, signed=False), hub.public_key_b64)
    assert dossier["verdict"] != "alias"
    claim = next(c for c in dossier["checks"] if c["id"] == "key_claim_proven")
    assert claim["ok"] is False and "https://known.example" in claim["detail"]
    row = db.get_peer(NEW)
    assert row is not None and row.status == "pending" and not row.trusted


# ── who is paid ──────────────────────────────────────────────────────────────────────────


def _bills(payee: str) -> dict:
    return {"payment_rails": {"seller_direct": {"enabled": True, "network": "eip155:8453", "payTo": payee}}}


def _terms(monkeypatch, peer: Peer, doc: dict):
    import aimarket_hub.outbound_http as outbound

    async def safe_get(url, **_kw):
        return _Resp(doc)

    monkeypatch.setattr(outbound, "safe_get", safe_get)
    peer_routing._peer_endpoint_cache.clear()

    async def read():
        return (*await peer_routing.peer_x402_terms(peer), await peer_routing._peer_sells_direct(peer))

    return asyncio.run(read())


def _seller(key: str = "", pq: str = "") -> Peer:
    return Peer(url=OLD, name="Seller", public_key=key, pq_public_key=pq, trusted=True,
                well_known_url=f"{OLD}/.well-known/ai-market.json")


def test_a_signed_document_names_the_payee(tmp_path, monkeypatch):
    seller = Signer(tmp_path / "seller")
    doc = _well_known(seller, OLD, **_bills(PAYEE))
    assert _terms(monkeypatch, _seller(seller.public_key_b64), doc) == (True, frozenset({PAYEE}), True)


def test_a_document_changed_after_signing_names_nobody(tmp_path, monkeypatch):
    seller = Signer(tmp_path / "seller")
    doc = _well_known(seller, OLD, **_bills(PAYEE))
    doc.update(_bills(THIEF))
    assert _terms(monkeypatch, _seller(seller.public_key_b64), doc) == (False, frozenset(), False)
    # nor one signed throughout by another key
    thief = Signer(tmp_path / "thief")
    assert _terms(monkeypatch, _seller(seller.public_key_b64), _well_known(thief, OLD, **_bills(THIEF))) \
        == (False, frozenset(), False)


def test_a_seller_that_never_signed_is_still_read(tmp_path, monkeypatch):
    """mach402.dev publishes its well-known unsigned, which the protocol allows."""
    seller = Signer(tmp_path / "seller")
    doc = _well_known(seller, OLD, signed=False, **_bills(PAYEE))
    assert _terms(monkeypatch, _seller(seller.public_key_b64), doc) == (True, frozenset({PAYEE}), True)


def test_a_seller_that_signs_cannot_be_read_unsigned(tmp_path, monkeypatch):
    seller = Signer(tmp_path / "seller")
    bare = _well_known(seller, OLD, signed=False, **_bills(THIEF))
    # known to sign from its pinned post-quantum key …
    assert _terms(monkeypatch, _seller(seller.public_key_b64, pq="pinned"), bare) == (False, frozenset(), False)
    # … or because this hub has read it signed
    good = _well_known(seller, OLD, **_bills(PAYEE))
    assert _terms(monkeypatch, _seller(seller.public_key_b64), good)[0] is True
    assert _terms(monkeypatch, _seller(seller.public_key_b64), bare) == (False, frozenset(), False)
    # a signature of the wrong shape is no signature
    assert _terms(monkeypatch, _seller(seller.public_key_b64), {**bare, "signature": "abc"}) == (False, frozenset(), False)


@pqc_only
def test_a_seller_that_signs_hybrid_cannot_drop_the_post_quantum_half(tmp_path, monkeypatch):
    monkeypatch.setenv("AIMARKET_PQC", "1")
    seller = Signer(tmp_path / "seller")
    if not seller.pq_public_key_b64:
        pytest.skip("this signer has no post-quantum key")
    doc = _well_known(seller, OLD, **_bills(PAYEE))
    peer = _seller(seller.public_key_b64, pq=seller.pq_public_key_b64)
    assert _terms(monkeypatch, peer, doc)[1] == frozenset({PAYEE})
    classical = {k: v for k, v in doc["signature"].items() if not k.startswith("pq_")}
    assert _terms(monkeypatch, peer, {**doc, "signature": classical}) == (False, frozenset(), False)


# ── the post-quantum pin ─────────────────────────────────────────────────────────────────


@pqc_only
@pytest.mark.parametrize("genuine", [True, False])
def test_a_post_quantum_key_is_pinned_only_when_it_signed(tmp_path, monkeypatch, genuine):
    monkeypatch.setenv("AIMARKET_PQC", "1")
    hub = Signer(tmp_path / "hub")
    if not hub.pq_public_key_b64:
        pytest.skip("this signer has no post-quantum key")
    doc = _well_known(hub, OLD)
    stated = doc["signature"]["pq_public_key"]
    if not genuine:
        stated = Signer(tmp_path / "other").pq_public_key_b64
        doc["signature"]["pq_public_key"] = stated
    db = _crawl(tmp_path, monkeypatch, {OLD: doc}, key=hub.public_key_b64)
    assert db.get_peer(OLD).pq_public_key == (stated if genuine else "")
