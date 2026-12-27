"""Receipt binding (spec §7.3.9) and recomputable provenance digests.

Found by checking our receipts against TensorFeed's AFTA receipts on 2026-10-30
(docs/evidence/tensorfeed-receipts-2026-10-30): theirs signed the request, the response and
the caller's nonce, ours signed none of them; and our routed provenance receipt digested an
answer that kept growing afterwards, so no buyer could recompute its outputDigest.
"""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aimarket_hub import receipt_binding
from aimarket_hub.models import Peer
from aimarket_hub.plugin import PluginRegistry
from aimarket_hub.signing import Signer

from tests.test_federated_invoke import (
    CAP, MCP_ENDPOINT, ORACLE_PEER, _Outbound, _Resp, _add_federated_capability, _add_peer,
    _build, _factory, _fed_invoke, _wire,
)

NONCE = "buyer-nonce-0001"


def _sri(value) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return "sha256-" + base64.b64encode(hashlib.sha256(raw).digest()).decode()


def _provenance_registry(monkeypatch, tmp_path):
    # Only the provenance tests need the plugin; the binding tests run without it (review of
    # 2026-11-11: a module-level importorskip skipped all of them where it was not installed).
    pytest.importorskip("aimarket_provenance")
    from aimarket_provenance.plugin import ProvenancePlugin

    # The plugin keeps its store at a path relative to the working directory.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("AIMARKET_PROVENANCE_KEY_PATH", str(tmp_path / "provenance.key"))
    plugin = ProvenancePlugin()
    # Production starts discovered plugins before their routes are registered; a registry
    # handed to create_app is not started, and the receipt route keeps the store it saw.
    plugin.on_startup(object())
    return PluginRegistry(plugins=[plugin])


def _fetch_awr(client, answer):
    url = answer["provenance_receipt"]["receipt_url"]
    path = url[url.index("/ai-market/"):]
    response = client.get(path)
    assert response.status_code == 200, response.text
    return response.json()


# ── unit ──────────────────────────────────────────────────────────────────────


def test_binding_round_trip_and_every_field_is_load_bearing(tmp_path):
    signer = Signer(str(tmp_path / "k"))
    receipt = {"nonce": "rcpt_1", "signature": {"public_key": signer.public_key_b64}}
    answer = {"success": True, "result": {"x": "é"}, "receipt": receipt}
    binding = receipt_binding.build(answer, input_payload={"q": 1}, client_nonce=NONCE,
                                    hub_url="https://hub.test", signer=signer)
    assert binding["output_member"] == "result"
    assert binding["client_nonce"] == NONCE
    ok = receipt_binding.verify(binding, public_key_b64=signer.public_key_b64, response=answer,
                                input_payload={"q": 1}, client_nonce=NONCE)
    assert ok == {"signature_valid": True, "receipt_matches": True, "output_matches": True,
                  "input_matches": True, "client_nonce_matches": True, "valid": True}

    for field in receipt_binding.BINDING_FIELDS:
        forged = dict(binding)
        forged[field] = "changed"
        assert not receipt_binding.verify(forged, public_key_b64=signer.public_key_b64)["valid"], field

    swapped = dict(answer, result={"x": "e"})
    assert receipt_binding.verify(binding, public_key_b64=signer.public_key_b64,
                                  response=swapped)["output_matches"] is False
    other = Signer(str(tmp_path / "other"))
    assert receipt_binding.verify(binding, public_key_b64=other.public_key_b64)["valid"] is False


@pytest.mark.parametrize("value, ok", [
    ("short", False), ("has space here", False), ("x" * 129, False), ("ok-nonce.1_A", True),
])
def test_client_nonce_format(value, ok):
    nonce, error = receipt_binding.read_client_nonce({"X-Client-Nonce": value})
    assert (nonce == value and error is None) if ok else (nonce is None and error)


def test_afta_header_name_is_accepted():
    assert receipt_binding.read_client_nonce({"X-Agent-Nonce": NONCE}) == (NONCE, None)


# ── local invoke ──────────────────────────────────────────────────────────────


def test_local_answer_binds_input_output_and_nonce_and_digests_reproduce(tmp_path, monkeypatch):
    plugins = _provenance_registry(monkeypatch, tmp_path)
    app, db, config = _build(tmp_path, monkeypatch, crypto=False, plugins=plugins)
    _factory(monkeypatch)
    body = {**CAP, "source_hub": "local", "input": {"text": "hi"}}
    with TestClient(app) as client:
        response = client.post("/ai-market/v2/invoke", json=body, headers={"X-Client-Nonce": NONCE})
        assert response.status_code == 200, response.text
        answer = response.json()
        assert response.headers[receipt_binding.CLIENT_NONCE_ECHO_HEADER] == NONCE

        binding = answer["receipt_binding"]
        assert binding["client_nonce"] == NONCE
        assert binding["receipt_nonce"] == answer["receipt"]["nonce"]
        assert binding["output_sha256"] == receipt_binding.payload_sha256(answer["result"])
        assert binding["input_sha256"] == receipt_binding.payload_sha256(body["input"])

        checked = client.post("/ai-market/v2/receipts/verify", json={
            "receipt": answer["receipt"], "response": answer, "input": body["input"],
            "client_nonce": NONCE,
        }).json()
        assert checked["valid"] is True
        assert checked["binding"]["valid"] is True

        tampered = dict(answer, result={"translated": "adios"})
        bad = client.post("/ai-market/v2/receipts/verify", json={
            "receipt": answer["receipt"], "response": tampered}).json()
        assert bad["binding"]["output_matches"] is False and bad["binding"]["valid"] is False

        awr = _fetch_awr(client, answer)
    subject = awr["credentialSubject"]
    assert subject["outputDigestOf"] == "result"
    assert subject["outputDigest"] == _sri(answer["result"])
    assert subject["inputDigest"] == _sri(body["input"])


def test_a_malformed_client_nonce_is_refused_before_any_work(tmp_path, monkeypatch):
    app, db, config = _build(tmp_path, monkeypatch, crypto=False)
    factory = _factory(monkeypatch)
    with TestClient(app) as client:
        response = client.post("/ai-market/v2/invoke", headers={"X-Client-Nonce": "no"},
                               json={**CAP, "source_hub": "local", "input": {"text": "hi"}})
    assert response.status_code == 400
    assert response.json()["error"] == "client_nonce_invalid"
    assert factory.calls == 0


def test_without_a_client_nonce_the_binding_says_so(tmp_path, monkeypatch):
    app, db, config = _build(tmp_path, monkeypatch, crypto=False)
    _factory(monkeypatch)
    with TestClient(app) as client:
        response = client.post("/ai-market/v2/invoke",
                               json={**CAP, "source_hub": "local", "input": {"text": "hi"}})
    assert response.status_code == 200
    assert response.json()["receipt_binding"]["client_nonce"] is None
    assert receipt_binding.CLIENT_NONCE_ECHO_HEADER not in response.headers


# ── routed invoke ─────────────────────────────────────────────────────────────


def test_routed_answer_digests_reproduce_and_peer_receipt_verifies_by_pinned_key(tmp_path, monkeypatch):
    peer_signer = Signer(str(tmp_path / "peer"))
    peer_receipt = {"nonce": "peer-7", "product_id": "prod-x", "capability_id": "cap.x@v1",
                    "price_usd": 0.0, "timestamp": "2026-10-30T05:27:40Z", "success": True,
                    "latency_ms": 42}
    peer_receipt["signature"] = {**peer_signer.sign_receipt(peer_receipt),
                                 "public_key": peer_signer.public_key_b64}

    plugins = _provenance_registry(monkeypatch, tmp_path)
    app, db, config = _build(tmp_path, monkeypatch, crypto=False, plugins=plugins)
    _add_peer(db, ORACLE_PEER, categories=["oracle"])
    db.upsert_peer(Peer(url=ORACLE_PEER, name=ORACLE_PEER, capabilities_count=1,
                        well_known_url=f"{ORACLE_PEER}/.well-known/ai-market.json",
                        categories=["oracle"], trusted=True, public_key=peer_signer.public_key_b64))
    _add_federated_capability(db, ORACLE_PEER, price=0.001)
    _wire(monkeypatch, _Outbound(
        _Resp(200, {"ok": True, "output": {"reading": 7}, "receipt": peer_receipt}),
        well_known={"mcp_endpoint": MCP_ENDPOINT},
    ))
    with TestClient(app) as client:
        response = client.post("/ai-market/v2/invoke", headers={"X-Agent-Nonce": NONCE}, json={
            "product_id": "prod-x", "capability_id": "cap.x@v1", "source_hub": ORACLE_PEER,
            "input": {"q": "hi"}})
        assert response.status_code == 200, response.text
        answer = response.json()
        binding = answer["receipt_binding"]
        assert binding["output_member"] == "output"
        assert binding["receipt_signer"] == peer_signer.public_key_b64
        assert binding["client_nonce"] == NONCE

        checked = client.post("/ai-market/v2/receipts/verify", json={
            "receipt": answer["receipt"], "response": answer, "input": {"q": "hi"},
            "client_nonce": NONCE}).json()
        assert checked["valid"] is True and checked["signer"] == ORACLE_PEER
        assert checked["binding"]["valid"] is True

        awr = _fetch_awr(client, answer)
    subject = awr["credentialSubject"]
    assert subject["outputDigestOf"] == "output"
    assert subject["outputDigest"] == _sri(answer["output"])
    assert subject["gatewayReceiptDigest"] == _sri(answer["receipt"])


def test_a_receipt_signed_by_an_unpinned_key_does_not_verify(tmp_path, monkeypatch):
    stranger = Signer(str(tmp_path / "stranger"))
    receipt = {"nonce": "s-1", "product_id": "p", "capability_id": "c@v1", "price_usd": 0.0,
               "timestamp": "2026-10-30T00:00:00Z", "success": True, "latency_ms": 1}
    receipt["signature"] = {**stranger.sign_receipt(receipt), "public_key": stranger.public_key_b64}
    app, db, config = _build(tmp_path, monkeypatch, crypto=False)
    with TestClient(app) as client:
        checked = client.post("/ai-market/v2/receipts/verify", json={"receipt": receipt}).json()
    assert checked["valid"] is False and checked["signer"] is None


def test_a_peer_cannot_sign_a_binding_in_another_hubs_name(tmp_path, monkeypatch):
    peer_signer = Signer(str(tmp_path / "peer"))
    receipt = {"nonce": "p-1", "product_id": "p", "capability_id": "c@v1", "price_usd": 0.0,
               "timestamp": "2026-10-30T00:00:00Z", "success": True, "latency_ms": 1}
    receipt["signature"] = {**peer_signer.sign_receipt(receipt), "public_key": peer_signer.public_key_b64}
    answer = {"success": True, "output": {"v": 1}, "receipt": receipt}
    forged = receipt_binding.build(answer, input_payload={}, client_nonce=None,
                                   hub_url="https://someone-else.example", signer=peer_signer)
    app, db, config = _build(tmp_path, monkeypatch, crypto=False)
    db.upsert_peer(Peer(url=ORACLE_PEER, name=ORACLE_PEER, capabilities_count=1, trusted=True,
                        well_known_url=f"{ORACLE_PEER}/.well-known/ai-market.json",
                        public_key=peer_signer.public_key_b64))
    with TestClient(app) as client:
        checked = client.post("/ai-market/v2/receipts/verify", json={
            "receipt": receipt, "receipt_binding": forged, "response": answer}).json()
    assert checked["valid"] is True  # the receipt itself is the peer's and genuine
    assert checked["binding"]["signature_valid"] is True
    assert checked["binding"]["hub_matches"] is False and checked["binding"]["valid"] is False


# ── review of 2026-11-11 ──────────────────────────────────────────────────────

VECTOR = Path(__file__).resolve().parents[2] / "aimarket-protocol" / "test-vectors" / "receipt-binding-signed.json"


def test_the_normative_vector_verifies_with_this_code():
    if not VECTOR.exists():
        pytest.skip("the binding vector lives in the monorepo's aimarket-protocol/")
    vector = json.loads(VECTOR.read_text())
    response = vector["response"]
    binding = response["receipt_binding"]
    assert receipt_binding.binding_canonical(binding) == vector["canonical"]
    nonce = vector["request"]["headers"]["X-Client-Nonce"]
    check = receipt_binding.verify(binding, public_key_b64=vector["public_key"], response=response,
                                   input_payload=vector["request"]["input"], client_nonce=nonce)
    assert check["valid"] is True, check


def _peer_hub_receipt(peer_signer):
    # A hub signs its receipts without naming its key in them (local_delivery `_local_sign_receipt`).
    receipt = {"nonce": "peer-hub-9", "product_id": "prod-x", "capability_id": "cap.x@v1",
               "price_usd": 0.0, "timestamp": "2026-11-11T12:00:00Z", "success": True,
               "latency_ms": 12}
    receipt["signature"] = peer_signer.sign_receipt(receipt)
    assert "public_key" not in receipt["signature"]
    return receipt


def test_a_routed_hub_receipt_is_bound_to_the_peer_that_signed_it_not_to_this_hub(tmp_path, monkeypatch):
    peer_signer = Signer(str(tmp_path / "peer"))
    receipt = _peer_hub_receipt(peer_signer)
    app, db, config = _build(tmp_path, monkeypatch, crypto=False)
    _add_peer(db, ORACLE_PEER, categories=["oracle"])
    db.upsert_peer(Peer(url=ORACLE_PEER, name=ORACLE_PEER, capabilities_count=1,
                        well_known_url=f"{ORACLE_PEER}/.well-known/ai-market.json",
                        categories=["oracle"], trusted=True, public_key=peer_signer.public_key_b64))
    _add_federated_capability(db, ORACLE_PEER, price=0.001)
    _wire(monkeypatch, _Outbound(
        _Resp(200, {"success": True, "result": {"reading": 7}, "receipt": receipt}),
        well_known={"mcp_endpoint": MCP_ENDPOINT},
    ))
    with TestClient(app) as client:
        response = client.post("/ai-market/v2/invoke", headers={"X-Client-Nonce": NONCE}, json={
            "product_id": "prod-x", "capability_id": "cap.x@v1", "source_hub": ORACLE_PEER,
            "input": {"q": "hi"}})
        assert response.status_code == 200, response.text
        answer = response.json()
        binding = answer["receipt_binding"]
        # Not this hub's key: it did not sign the provider's receipt.
        assert binding["receipt_signer"] == peer_signer.public_key_b64
        checked = client.post("/ai-market/v2/receipts/verify", json={
            "receipt": answer["receipt"], "response": answer, "input": {"q": "hi"},
            "client_nonce": NONCE}).json()
    assert checked["valid"] is True and checked["signer"] == ORACLE_PEER
    assert checked["binding"]["names_this_receipt"] is True
    assert checked["binding"]["valid"] is True


def test_a_binding_that_names_the_wrong_signer_does_not_name_this_receipt(tmp_path, monkeypatch):
    peer_signer = Signer(str(tmp_path / "peer"))
    receipt = _peer_hub_receipt(peer_signer)
    app, db, config = _build(tmp_path, monkeypatch, crypto=False)
    db.upsert_peer(Peer(url=ORACLE_PEER, name=ORACLE_PEER, capabilities_count=1, trusted=True,
                        well_known_url=f"{ORACLE_PEER}/.well-known/ai-market.json",
                        public_key=peer_signer.public_key_b64))
    answer = {"success": True, "result": {"reading": 7}, "receipt": receipt}
    hub_signer = Signer(config.signing_key_path)   # the same key the app signs with
    # What the 2026-10-30 code bound: this hub's key as the signer of the peer's receipt.
    wrong = receipt_binding.build(answer, input_payload={}, client_nonce=None,
                                  hub_url=config.hub_url, signer=hub_signer,
                                  receipt_signer=hub_signer.public_key_b64)
    with TestClient(app) as client:
        checked = client.post("/ai-market/v2/receipts/verify", json={
            "receipt": receipt, "receipt_binding": wrong, "response": answer}).json()
    assert checked["binding"]["signature_valid"] is True
    assert checked["binding"]["names_this_receipt"] is False
    assert checked["binding"]["valid"] is False


def test_the_post_quantum_half_of_a_binding_is_pinned(tmp_path):
    hub = Signer(str(tmp_path / "hub"), pqc=True)
    other = Signer(str(tmp_path / "other"), pqc=True)
    if not hub.pq_public_key_b64:
        pytest.skip("ML-DSA-65 is not available here")
    receipt = {"nonce": "r-1", "signature": {"public_key": hub.public_key_b64}}
    answer = {"success": True, "result": {"x": 1}, "receipt": receipt}
    binding = receipt_binding.build(answer, input_payload={}, client_nonce=None,
                                    hub_url="https://hub.test", signer=hub)
    canonical = receipt_binding.binding_canonical(binding)
    forged = dict(binding, signature={**binding["signature"], **other._pq_fields(canonical)})
    assert receipt_binding.verify(binding, public_key_b64=hub.public_key_b64,
                                  pq_public_key_b64=hub.pq_public_key_b64)["signature_valid"] is True
    # Another ML-DSA key over the same bytes: valid only when nothing pins the PQ key.
    assert receipt_binding.verify(forged, public_key_b64=hub.public_key_b64,
                                  pq_public_key_b64=hub.pq_public_key_b64)["signature_valid"] is False


def test_a_routed_answer_without_a_result_member_is_committed_to_whole(tmp_path, monkeypatch):
    plugins = _provenance_registry(monkeypatch, tmp_path)
    peer_signer = Signer(str(tmp_path / "peer"))
    receipt = {"nonce": "peer-8", "product_id": "prod-x", "capability_id": "cap.x@v1",
               "price_usd": 0.0, "timestamp": "2026-11-11T12:00:00Z", "success": True, "latency_ms": 5}
    receipt["signature"] = {**peer_signer.sign_receipt(receipt), "public_key": peer_signer.public_key_b64}
    app, db, config = _build(tmp_path, monkeypatch, crypto=False, plugins=plugins)
    _add_peer(db, ORACLE_PEER, categories=["oracle"])
    db.upsert_peer(Peer(url=ORACLE_PEER, name=ORACLE_PEER, capabilities_count=1,
                        well_known_url=f"{ORACLE_PEER}/.well-known/ai-market.json",
                        categories=["oracle"], trusted=True, public_key=peer_signer.public_key_b64))
    _add_federated_capability(db, ORACLE_PEER, price=0.001)
    _wire(monkeypatch, _Outbound(
        _Resp(200, {"ok": True, "data": {"reading": 7}, "receipt": receipt}),
        well_known={"mcp_endpoint": MCP_ENDPOINT},
    ))
    with TestClient(app) as client:
        response = client.post("/ai-market/v2/invoke", json={
            "product_id": "prod-x", "capability_id": "cap.x@v1", "source_hub": ORACLE_PEER,
            "input": {"q": "hi"}})
        assert response.status_code == 200, response.text
        answer = response.json()
        awr = _fetch_awr(client, answer)
    subject = awr["credentialSubject"]
    assert "outputDigestOf" not in subject       # no member it could name
    assert subject["outputDigest"] != _sri(None)  # and not a digest of nothing


def test_a_browser_buyer_may_send_the_nonce_and_read_its_echo(tmp_path, monkeypatch):
    monkeypatch.setenv("AIMARKET_CORS_ORIGINS", "https://app.example")
    app, db, config = _build(tmp_path, monkeypatch, crypto=False)
    _factory(monkeypatch)
    with TestClient(app) as client:
        pre = client.options("/ai-market/v2/invoke", headers={
            "Origin": "https://app.example", "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-client-nonce"})
        assert pre.status_code == 200, pre.text
        response = client.post("/ai-market/v2/invoke", headers={
            "Origin": "https://app.example", "X-Client-Nonce": NONCE},
            json={**CAP, "source_hub": "local", "input": {"text": "hi"}})
    assert response.status_code == 200, response.text
    exposed = [h.strip().lower() for h in response.headers["access-control-expose-headers"].split(",")]
    assert receipt_binding.CLIENT_NONCE_ECHO_HEADER.lower() in exposed


# ── version 2: the buyer's x402 payment (x402-foundation/x402#2833, 2026-12-14) ─────────────

ORDER_1 = "0x" + "a1" * 32
ORDER_2 = "0x" + "b2" * 32
PAYER = "0x" + "6e" * 20


def _paid(nonce):
    return {"ok": True, "rail": "seller_direct", "nonce": nonce, "payer": PAYER.upper().replace("0X", "0x"),
            "tx_hash": "0x" + "cd" * 32}


def test_a_delivery_from_an_earlier_order_does_not_verify_for_a_second_one(tmp_path):
    """The failure class of x402#2833: the same content, input and parties, delivered for order 1
    and shown for order 2. Version 1 had nothing that told them apart without a client nonce."""
    signer = Signer(str(tmp_path / "k"))
    answer = {"success": True, "result": {"x": 1}, "receipt": {"nonce": "rcpt_1"}}
    order_1 = receipt_binding.build(
        answer, input_payload={"q": 1}, client_nonce=None, hub_url="https://hub.test", signer=signer,
        payment=receipt_binding.x402_payment(_paid(ORDER_1), network="eip155:8453"))
    assert order_1["v"] == 2
    assert order_1["payment"] == {"scheme": "x402", "network": "eip155:8453", "payer": PAYER, "nonce": ORDER_1}

    key = signer.public_key_b64
    same = receipt_binding.verify(order_1, public_key_b64=key, response=answer, input_payload={"q": 1},
                                  payment_nonce=ORDER_1.upper().replace("0X", "0x"))
    assert same["valid"] is True and same["payment_matches"] is True
    other = receipt_binding.verify(order_1, public_key_b64=key, response=answer, input_payload={"q": 1},
                                   payment_nonce=ORDER_2)
    assert other["signature_valid"] is True and other["output_matches"] is True
    assert other["payment_matches"] is False and other["valid"] is False

    # A version 1 binding (no payment) cannot stand in for a paid order either.
    unpaid = receipt_binding.build(answer, input_payload={"q": 1}, client_nonce=None,
                                   hub_url="https://hub.test", signer=signer)
    assert unpaid["v"] == 1 and "payment" not in unpaid
    assert receipt_binding.verify(unpaid, public_key_b64=key, payment_nonce=ORDER_1)["valid"] is False


def test_a_version_2_binding_cannot_be_relabelled_and_every_payment_field_is_signed(tmp_path):
    signer = Signer(str(tmp_path / "k"))
    answer = {"success": True, "result": {"x": 1}, "receipt": {"nonce": "rcpt_1"}}
    binding = receipt_binding.build(
        answer, input_payload={"q": 1}, client_nonce=NONCE, hub_url="https://hub.test", signer=signer,
        payment=receipt_binding.x402_payment(_paid(ORDER_1), network="eip155:8453"))
    key = signer.public_key_b64
    assert receipt_binding.binding_canonical(binding).startswith("receipt_binding:2|")
    assert receipt_binding.verify(binding, public_key_b64=key)["valid"] is True

    as_v1 = {k: v for k, v in binding.items() if k != "payment"} | {"v": 1}
    assert receipt_binding.verify(as_v1, public_key_b64=key)["valid"] is False
    for field in receipt_binding.PAYMENT_FIELDS:
        forged = dict(binding, payment=dict(binding["payment"], **{field: "changed"}))
        assert receipt_binding.verify(forged, public_key_b64=key)["valid"] is False, field
    for field in receipt_binding.BINDING_FIELDS_V2:
        forged = dict(binding, **{field: "changed"})
        assert receipt_binding.verify(forged, public_key_b64=key)["valid"] is False, field


def test_only_an_accepted_x402_payment_is_bound():
    assert receipt_binding.x402_payment(None, network="eip155:8453") is None
    assert receipt_binding.x402_payment({"error": "nope"}, network="eip155:8453") is None
    assert receipt_binding.x402_payment({"ok": True, "nonce": ""}, network="eip155:8453") is None


def test_a_call_paid_over_x402_is_bound_to_its_payment_end_to_end(tmp_path, monkeypatch):
    from tests.test_federated_invoke import _quote_and_pay, _sells_for_x402_env

    _sells_for_x402_env(monkeypatch)
    peer_signer = Signer(str(tmp_path / "peer"))
    app, db, _ = _build(tmp_path, monkeypatch)
    _add_peer(db, ORACLE_PEER, categories=["oracle"])
    db.upsert_peer(Peer(url=ORACLE_PEER, name=ORACLE_PEER, capabilities_count=1,
                        well_known_url=f"{ORACLE_PEER}/.well-known/ai-market.json",
                        categories=["oracle"], trusted=True, public_key=peer_signer.public_key_b64))
    _add_federated_capability(db, ORACLE_PEER, price=0.02)
    _wire(monkeypatch, _Outbound(
        _Resp(200, {"success": True, "result": {"reading": 7}, "receipt": _peer_hub_receipt(peer_signer)}),
        well_known={"mcp_endpoint": MCP_ENDPOINT}))
    body = {"product_id": "prod-x", "capability_id": "cap.x@v1", "source_hub": ORACLE_PEER, "input": {"q": "hi"}}
    with TestClient(app) as client:
        paid = _quote_and_pay(client, monkeypatch, body)
        r = client.post("/ai-market/v2/invoke", headers=paid, json=body)
        assert r.status_code == 200, r.text
        answer = r.json()
        binding = answer["receipt_binding"]
        from aimarket_hub import settle

        nonce = settle.nonce_for_secret(paid["X-Payment-Secret"]).lower()   # the 402's invoice nonce
        assert binding["v"] == 2
        assert binding["payment"]["scheme"] == "x402"
        assert binding["payment"]["nonce"] == nonce
        assert binding["payment"]["payer"] == "0x" + "6e" * 20
        assert binding["client_nonce"] is None   # bound to the order without one

        def check(payment_nonce):
            return client.post("/ai-market/v2/receipts/verify", json={
                "receipt": answer["receipt"], "response": answer, "input": body["input"],
                "payment_nonce": payment_nonce}).json()["binding"]

        assert check(nonce)["valid"] is True
        wrong = check(ORDER_2)
        assert wrong["payment_matches"] is False and wrong["valid"] is False


def _protocol_vector(path: Path) -> dict:
    """A vector from the monorepo's aimarket-protocol/test-vectors. The hub's own repository has
    no such folder, so there the test is skipped; with the folder present a missing file fails."""
    if not path.parent.is_dir():
        pytest.skip("the binding vectors live in the monorepo's aimarket-protocol/")
    return json.loads(path.read_text())


PAID_VECTOR = VECTOR.with_name("receipt-binding-payment-signed.json")


def test_the_version_2_vector_verifies_with_this_code():
    vector = _protocol_vector(PAID_VECTOR)
    binding = vector["response"]["receipt_binding"]
    assert receipt_binding.binding_canonical(binding) == vector["canonical"]
    check = receipt_binding.verify(
        binding, public_key_b64=vector["public_key"], response=vector["response"],
        input_payload=vector["request"]["input"], payment_nonce=vector["request"]["payment_nonce"])
    assert check["valid"] is True and check["payment_matches"] is True


CREDITS_PAIRS = VECTOR.with_name("receipt-binding-credits-pairs.json")


def test_the_prepaid_credit_pairs_verify_and_only_a_buyer_nonce_tells_the_orders_apart():
    """Two credit-paid orders with identical input and output (x402#2833, 2026-12-17). Without a
    client nonce both bindings verify and differ only in fields the hub chose; with one, each matches
    its own order and not the other."""
    vector = _protocol_vector(CREDITS_PAIRS)
    key = vector["public_key"]
    for name, pair in vector["pairs"].items():
        first, second = pair["deliveries"]
        for delivery in (first, second):
            binding = delivery["response"]["receipt_binding"]
            assert binding["v"] == 1 and "payment" not in binding
            assert receipt_binding.binding_canonical(binding) == delivery["canonical"]
            check = receipt_binding.verify(binding, public_key_b64=key, response=delivery["response"],
                                           input_payload=delivery["request"]["input"])
            assert check["valid"] is True, (name, delivery["order"], check)
        a, b = first["response"]["receipt_binding"], second["response"]["receipt_binding"]
        differing = sorted(k for k in receipt_binding.BINDING_FIELDS if a.get(k) != b.get(k))
        assert differing == pair["expected"]["differing_signed_fields"]
        crossed = receipt_binding.verify(a, public_key_b64=key, response=second["response"])
        assert crossed["receipt_matches"] is False
    first, second = vector["pairs"]["distinct_buyer_nonces"]["deliveries"]
    a, b = first["response"]["receipt_binding"], second["response"]["receipt_binding"]
    assert receipt_binding.verify(a, public_key_b64=key, client_nonce=a["client_nonce"])["client_nonce_matches"]
    assert not receipt_binding.verify(a, public_key_b64=key, client_nonce=b["client_nonce"])["client_nonce_matches"]
    assert vector["pairs"]["no_buyer_nonce"]["deliveries"][0]["response"]["receipt_binding"]["client_nonce"] is None


# ── version 3: the binding names what its digests are over (x402-foundation/x402#2833, 2026-12-26) ──

V3_VECTOR = VECTOR.with_name("receipt-binding-v3-signed.json")
FLOATS = {"temperature_c": 21.0, "trend": 1e-07, "sum": 0.1 + 0.2, "\U0001f600": 1, "\ufb33": 2}


def _v3(tmp_path, answer=None, **kwargs):
    signer = Signer(str(tmp_path / "k"))
    answer = answer or {"success": True, "result": FLOATS, "receipt": {"nonce": "rcpt_1"}}
    kwargs.setdefault("client_nonce", NONCE)
    binding = receipt_binding.build(answer, input_payload={"q": 2.0}, hub_url="https://hub.test",
                                    signer=signer, version=3, **kwargs)
    return signer, answer, binding


def test_a_version_3_binding_names_its_canonicalization_and_media_type(tmp_path):
    from aimarket_hub import rfc8785

    signer, answer, binding = _v3(tmp_path)
    assert [k for k in binding if k != "signature"] == list(receipt_binding.BINDING_FIELDS_V3)
    assert binding["v"] == 3 and binding["canonicalization"] == "rfc8785"
    assert binding["output_media_type"] == "application/json"
    assert binding["payment"] is None   # always present; null when the buyer did not pay over x402
    assert binding["output_sha256"] == hashlib.sha256(rfc8785.canonicalize(FLOATS)).hexdigest()
    assert binding["input_sha256"] == hashlib.sha256(b'{"q":2}').hexdigest()

    check = receipt_binding.verify(binding, public_key_b64=signer.public_key_b64, response=answer,
                                   input_payload={"q": 2.0}, client_nonce=NONCE)
    assert check == {"signature_valid": True, "receipt_matches": True, "output_matches": True,
                     "input_matches": True, "client_nonce_matches": True, "valid": True}
    for field in receipt_binding.BINDING_FIELDS_V3:
        forged = dict(binding)
        forged[field] = "changed"
        assert not receipt_binding.verify(forged, public_key_b64=signer.public_key_b64)["valid"], field


def test_a_client_that_parsed_21_point_0_as_21_recomputes_the_version_3_digest(tmp_path):
    """The limit versions 1 and 2 state in the spec: a JavaScript client holds 21 where the hub
    hashed `21.0`. Under RFC 8785 both are the bytes `21`."""
    signer, answer, binding = _v3(tmp_path)
    as_javascript_holds_it = dict(answer, result={**FLOATS, "temperature_c": 21})
    key = signer.public_key_b64
    assert receipt_binding.verify(binding, public_key_b64=key, response=as_javascript_holds_it)["output_matches"]
    assert receipt_binding.verify(binding, public_key_b64=key, input_payload={"q": 2})["input_matches"]
    # The earlier form told them apart, which is why such a client could not check it.
    legacy = receipt_binding.build(answer, input_payload={"q": 2.0}, client_nonce=NONCE,
                                   hub_url="https://hub.test", signer=signer)
    assert legacy["v"] == 1
    assert not receipt_binding.verify(legacy, public_key_b64=key, response=as_javascript_holds_it)["output_matches"]
    # A different value is still a different value.
    edited = dict(answer, result={**FLOATS, "temperature_c": 21.5})
    assert not receipt_binding.verify(binding, public_key_b64=key, response=edited)["output_matches"]


def test_a_version_3_binding_cannot_be_relabelled_as_an_earlier_one(tmp_path):
    signer, answer, binding = _v3(tmp_path, payment=receipt_binding.x402_payment(_paid(ORDER_1), network="eip155:8453"))
    key = signer.public_key_b64
    assert binding["v"] == 3 and binding["payment"]["nonce"] == ORDER_1
    assert receipt_binding.verify(binding, public_key_b64=key, response=answer, payment_nonce=ORDER_1)["valid"]
    assert not receipt_binding.verify(binding, public_key_b64=key, payment_nonce=ORDER_2)["payment_matches"]
    for version in (1, 2, 3.0, True, "3"):
        assert not receipt_binding.verify(dict(binding, v=version), public_key_b64=key)["signature_valid"], version
    without_payment = dict(binding, payment=None)
    assert not receipt_binding.verify(without_payment, public_key_b64=key)["signature_valid"]
    # An unpaid version 3 binding names no payment, so it cannot stand in for a paid order.
    _, _, unpaid = _v3(tmp_path)
    assert receipt_binding.verify(unpaid, public_key_b64=key, payment_nonce=ORDER_1)["payment_matches"] is False


@pytest.mark.parametrize("answer_value, input_value", [
    ({"wei": 10 ** 18 + 1}, {"q": 1}),          # an integer a JavaScript client would not hold
    ({"x": 1}, {"block": 2 ** 53}),
])
def test_a_value_rfc_8785_cannot_carry_gets_the_earlier_form(tmp_path, answer_value, input_value):
    signer = Signer(str(tmp_path / "k"))
    answer = {"success": True, "result": answer_value, "receipt": {"nonce": "rcpt_1"}}
    key = signer.public_key_b64
    unpaid = receipt_binding.build(answer, input_payload=input_value, client_nonce=None,
                                   hub_url="https://hub.test", signer=signer, version=3)
    assert unpaid["v"] == 1 and "canonicalization" not in unpaid and "payment" not in unpaid
    assert receipt_binding.verify(unpaid, public_key_b64=key, response=answer, input_payload=input_value)["valid"]
    paid = receipt_binding.build(answer, input_payload=input_value, client_nonce=None, hub_url="https://hub.test",
                                 signer=signer, version=3,
                                 payment=receipt_binding.x402_payment(_paid(ORDER_1), network="eip155:8453"))
    assert paid["v"] == 2
    assert receipt_binding.verify(paid, public_key_b64=key, response=answer, payment_nonce=ORDER_1)["valid"]


@pytest.mark.parametrize("observed, matches, parameters", [
    ("application/json", True, True),
    ("Application/JSON; charset=UTF-8", True, False),   # reported apart, and `valid` stays true
    (" application/json ;  Charset=\"utf-8\"", True, False),
    ("text/html; charset=utf-8", False, None),
    ("application/problem+json", False, None),
    ("application", False, None),
    ("", False, None),
])
def test_the_observed_media_type_is_compared_by_essence_and_parameters_apart(tmp_path, observed, matches, parameters):
    signer, answer, binding = _v3(tmp_path)
    check = receipt_binding.verify(binding, public_key_b64=signer.public_key_b64, response=answer,
                                   content_type=observed)
    assert check["media_type_matches"] is matches
    assert check.get("media_type_parameters_match") is parameters
    assert check["valid"] is matches


def test_a_media_type_nobody_observed_is_no_row_and_a_binding_without_one_never_matches(tmp_path):
    signer, answer, binding = _v3(tmp_path)
    key = signer.public_key_b64
    unobserved = receipt_binding.verify(binding, public_key_b64=key, response=answer)
    assert "media_type_matches" not in unobserved and "media_type_parameters_match" not in unobserved
    legacy = receipt_binding.build(answer, input_payload={"q": 1}, client_nonce=None,
                                   hub_url="https://hub.test", signer=signer)
    asked = receipt_binding.verify(legacy, public_key_b64=key, response=answer, content_type="application/json")
    assert asked["signature_valid"] and asked["output_matches"]
    assert asked["media_type_matches"] is False and asked["valid"] is False


def test_a_forged_version_3_binding_is_refused_without_an_error(tmp_path):
    signer, answer, binding = _v3(tmp_path)
    key = signer.public_key_b64
    for field, value in (("hub", 2 ** 60), ("timestamp", float("nan")), ("client_nonce", "\ud800"),
                         ("payment", {"nonce": object}), ("receipt_nonce", {1: 2})):
        report = receipt_binding.verify(dict(binding, **{field: value}), public_key_b64=key, response=answer)
        assert report["signature_valid"] is False and report["valid"] is False, field
    # A rule this code does not know: the signature may hold, the digests prove nothing.
    other_rule = receipt_binding.build(answer, input_payload={"q": 2.0}, client_nonce=NONCE,
                                       hub_url="https://hub.test", signer=signer, version=3)
    other_rule["canonicalization"] = "python-json"
    canonical = receipt_binding.binding_canonical(other_rule)
    other_rule["signature"] = {"algorithm": "ed25519", "public_key": key, "value": signer.sign_canonical(canonical)}
    report = receipt_binding.verify(other_rule, public_key_b64=key, response=answer, input_payload={"q": 2.0})
    assert report["signature_valid"] is True
    assert report["output_matches"] is False and report["input_matches"] is False and report["valid"] is False
    # Nor does a digest that cannot be computed equal a digest that is missing.
    hollow = dict(other_rule, input_sha256=None, output_sha256=None)
    report = receipt_binding.verify(hollow, public_key_b64=key, response=answer, input_payload={"q": 2.0})
    assert report["output_matches"] is False and report["input_matches"] is False


def test_which_form_a_request_gets(monkeypatch):
    monkeypatch.delenv(receipt_binding.VERSION_ENV, raising=False)
    wish = receipt_binding.requested_version
    assert wish({}) == 2 and wish({"X-Receipt-Binding-Version": "3"}) == 3
    assert wish({"X-Receipt-Binding-Version": " 3 "}) == 3
    for unknown in ("4", "three", "3.0", "", "-3"):
        assert wish({"X-Receipt-Binding-Version": unknown}) == 2, unknown
    monkeypatch.setenv(receipt_binding.VERSION_ENV, "3")
    assert wish({}) == 3 and wish({"X-Receipt-Binding-Version": "9"}) == 3
    assert wish({"X-Receipt-Binding-Version": "2"}) == 2 and wish({"X-Receipt-Binding-Version": "1"}) == 2
    monkeypatch.setenv(receipt_binding.VERSION_ENV, "banana")
    assert wish({}) == 2


def test_a_buyer_who_asks_gets_version_3_and_the_hub_checks_it_with_the_observed_type(tmp_path, monkeypatch):
    monkeypatch.delenv(receipt_binding.VERSION_ENV, raising=False)
    monkeypatch.setenv("AIMARKET_CORS_ORIGINS", "https://app.example")
    app, db, config = _build(tmp_path, monkeypatch, crypto=False)
    _factory(monkeypatch, payload={"output": {"temperature_c": 21.0, "trend": 1e-07, "city": "Zürich"}})
    body = {**CAP, "source_hub": "local", "input": {"text": "hi", "days": 2.0}}
    with TestClient(app) as client:
        pre = client.options("/ai-market/v2/invoke", headers={
            "Origin": "https://app.example", "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-client-nonce,x-receipt-binding-version"})
        assert pre.status_code == 200, pre.text

        plain = client.post("/ai-market/v2/invoke", json=body).json()["receipt_binding"]
        assert plain["v"] == 1 and "canonicalization" not in plain   # nothing changes for who does not ask

        response = client.post("/ai-market/v2/invoke", json=body, headers={
            "X-Client-Nonce": NONCE, "X-Receipt-Binding-Version": "3"})
        assert response.status_code == 200, response.text
        answer = response.json()
        binding = answer["receipt_binding"]
        assert binding["v"] == 3 and binding["canonicalization"] == "rfc8785"
        assert binding["output_media_type"] == "application/json" and binding["payment"] is None
        # What a JavaScript client computes from the parsed body: JSON.stringify of sorted keys.
        assert binding["output_sha256"] == hashlib.sha256(
            '{"output":{"city":"Zürich","temperature_c":21,"trend":1e-7}}'.encode()).hexdigest()
        # The same answer on the wire spells them the Python way, which the earlier forms hashed.
        assert '"temperature_c":21.0' in response.text and '"trend":1e-07' in response.text
        assert binding["input_sha256"] == hashlib.sha256(b'{"days":2,"text":"hi"}').hexdigest()

        def check(**extra):
            return client.post("/ai-market/v2/receipts/verify", json={
                "receipt": answer["receipt"], "response": answer, "input": body["input"],
                "client_nonce": NONCE, **extra}).json()["binding"]

        seen = check(content_type=response.headers["content-type"])
        assert seen["valid"] is True and seen["media_type_matches"] is True
        assert seen["media_type_parameters_match"] is True
        assert "media_type_matches" not in check()
        html = check(content_type="text/html; charset=utf-8")
        assert html["media_type_matches"] is False and html["valid"] is False
        assert html["signature_valid"] and html["output_matches"]   # the other rows still say what they saw


def test_an_operator_can_make_version_3_the_default_and_a_buyer_can_still_ask_for_the_earlier_form(tmp_path, monkeypatch):
    monkeypatch.setenv(receipt_binding.VERSION_ENV, "3")
    app, db, config = _build(tmp_path, monkeypatch, crypto=False)
    _factory(monkeypatch)
    body = {**CAP, "source_hub": "local", "input": {"text": "hi"}}
    with TestClient(app) as client:
        assert client.post("/ai-market/v2/invoke", json=body).json()["receipt_binding"]["v"] == 3
        earlier = client.post("/ai-market/v2/invoke", json=body,
                              headers={"X-Receipt-Binding-Version": "2"}).json()
        assert earlier["receipt_binding"]["v"] == 1
        assert client.post("/ai-market/v2/receipts/verify", json={
            "receipt": earlier["receipt"], "response": earlier, "input": body["input"]}).json()["binding"]["valid"]


def test_the_version_3_vector_verifies_with_this_code():
    vector = _protocol_vector(V3_VECTOR)
    from aimarket_hub import rfc8785

    for delivery in vector["deliveries"]:
        response, request = delivery["response"], delivery["request"]
        binding = response["receipt_binding"]
        assert binding["v"] == 3
        assert receipt_binding.binding_canonical(binding) == delivery["canonical"]
        check = receipt_binding.verify(
            binding, public_key_b64=vector["public_key"], response=response, input_payload=request["input"],
            client_nonce=request["headers"].get("X-Client-Nonce"), payment_nonce=request.get("payment_nonce"))
        assert check["valid"] is True, (delivery["order"], check)
        for row in vector["media_type_checks"]:
            report = receipt_binding.verify(binding, public_key_b64=vector["public_key"],
                                            content_type=row["observed"])
            for name in ("media_type_matches", "media_type_parameters_match"):
                assert report.get(name) == row.get(name), (row, report)
    first = vector["deliveries"][0]
    assert rfc8785.canonicalize(first["request"]["input"]).decode() == vector["canonical_bytes"]["input"]
    assert rfc8785.canonicalize(first["response"]["result"]).decode() == vector["canonical_bytes"]["output"]
    # The earlier rule spelled the same answer differently, which is what version 3 is for.
    assert json.dumps(first["response"]["result"], sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False) == vector["legacy_output_json"] != vector["canonical_bytes"]["output"]


def test_node_alone_recomputes_the_version_3_vector():
    import shutil
    import subprocess

    _protocol_vector(V3_VECTOR)
    if shutil.which("node") is None:
        pytest.skip("needs node: the check is that another language gets the same bytes")
    run = subprocess.run(["node", str(V3_VECTOR.with_name("verify_binding_v3.mjs"))],
                         capture_output=True, text=True, timeout=60)
    assert run.returncode == 0 and "all checks passed" in run.stdout, run.stdout + run.stderr
    assert "FAIL" not in run.stdout
