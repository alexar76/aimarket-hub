"""Disputes over HTTP: a real call, a dispute the buyer signed about it, the operator's outcome."""

from __future__ import annotations

import copy

import pytest
from fastapi.testclient import TestClient

from aimarket_hub import receipt_binding
from aimarket_hub.api import create_app
from aimarket_hub.database import HubDatabase
from aimarket_hub.disputes import DisputeBook, DisputeError, verdict_canonical
from aimarket_hub.models import Peer
from aimarket_hub.oracle_quorum import RulingQuorum
from aimarket_hub.reputation_oracle import Dispute
from aimarket_hub.signing import Signer

from tests.test_federated_invoke import (
    ADMIN_TOKEN, CAP, MCP_ENDPOINT, ORACLE_PEER, _Outbound, _Resp, _add_federated_capability, _build, _factory,
    _wire,
)

DISPUTES = "/ai-market/v2/reputation/disputes"
OPERATOR = {"Authorization": f"Bearer {ADMIN_TOKEN}"}


@pytest.fixture
def hub(tmp_path, monkeypatch):
    app, db, config = _build(tmp_path, monkeypatch, crypto=False)
    _factory(monkeypatch)
    with TestClient(app) as client:
        yield client, db, config


def _call(client) -> dict:
    answer = client.post("/ai-market/v2/invoke", json={**CAP, "source_hub": "local", "input": {"text": "hi"}})
    assert answer.status_code == 200, answer.text
    return answer.json()


def _signed(answer: dict, provider_hub: str, *, buyer: Signer | None = None, **changes) -> dict:
    """The body a buyer sends about this answer."""
    buyer = buyer or Signer()
    fields = {
        "dispute_id": f"d-{answer['receipt']['nonce']}", "invocation_id": answer["receipt"]["nonce"],
        "provider_hub": provider_hub, "consumer_hub": "https://buyer.example", "reason": "the answer is empty",
        "requested_slash_pct": 0.0, "timestamp": "2026-12-31T20:00:00Z", **changes,
    }
    signature = buyer.sign_canonical(Dispute(**fields).canonical())
    return {**fields, "signature": signature, "consumer_pubkey": buyer.public_key_b64,
            "evidence": {"receipt": answer["receipt"], "receipt_binding": answer["receipt_binding"]}}


def _file(client, body, **kwargs):
    return client.post(DISPUTES, json=body, **kwargs)


def _close(client, dispute_id, **body):
    return client.post(f"{DISPUTES}/{dispute_id}/resolve", json=body, headers=OPERATOR)


def _confirmed(client, hub_url) -> int:
    return client.get(f"/ai-market/v2/reputation/{hub_url}").json()["disputes_confirmed"]


# ── the whole way ─────────────────────────────────────────────────────────────


def test_a_dispute_about_a_served_call_is_closed_and_survives_a_restart(hub):
    client, db, config = hub
    answer = _call(client)
    body = _signed(answer, config.hub_url)
    filed = _file(client, body)
    assert filed.status_code == 200, filed.text
    assert filed.json() == {"dispute_id": body["dispute_id"], "status": "recorded", "mode": "consumer_signed"}
    assert _confirmed(client, config.hub_url) == 0  # open: nobody has looked at it yet

    closed = _close(client, body["dispute_id"], outcome="confirmed", ruling_note="the answer was empty")
    assert closed.status_code == 200, closed.text
    assert closed.json()["status"] == "confirmed" and closed.json()["closed_at"]
    assert "slashed_usd" not in closed.json()

    again = create_app(config=config, db=HubDatabase(config.db_path), signer=Signer(config.signing_key_path))
    with TestClient(again) as restarted:
        kept = restarted.get(f"{DISPUTES}/{body['dispute_id']}", headers=OPERATOR).json()
        assert (kept["status"], kept["ruling_note"]) == ("confirmed", "the answer was empty")
        assert (kept["product_id"], kept["capability_id"]) == (CAP["product_id"], CAP["capability_id"])
        assert kept["evidence"] == body["evidence"]
        assert _confirmed(restarted, config.hub_url) == 1
        # The buyer's signature is still good over what is stored.
        stored = Dispute(**{k: kept[k] for k in ("dispute_id", "invocation_id", "provider_hub", "consumer_hub",
                                                 "reason", "requested_slash_pct")}, timestamp=kept["signed_at"])
        assert Signer.verify(kept["consumer_pubkey"], kept["signature"], stored.canonical())


def test_a_dispute_about_a_routed_call_names_the_peer_that_answered(tmp_path, monkeypatch):
    peer = Signer(str(tmp_path / "peer"))
    receipt = {"nonce": "peer-7", "product_id": "prod-x", "capability_id": "cap.x@v1", "price_usd": 0.0,
               "timestamp": "2026-12-31T05:27:40Z", "success": True, "latency_ms": 42}
    receipt["signature"] = {**peer.sign_receipt(receipt), "public_key": peer.public_key_b64}
    app, db, config = _build(tmp_path, monkeypatch, crypto=False)
    db.upsert_peer(Peer(url=ORACLE_PEER, name=ORACLE_PEER, capabilities_count=1, categories=["oracle"], trusted=True,
                        well_known_url=f"{ORACLE_PEER}/.well-known/ai-market.json", public_key=peer.public_key_b64))
    _add_federated_capability(db, ORACLE_PEER, price=0.001)
    _wire(monkeypatch, _Outbound(_Resp(200, {"ok": True, "output": {"reading": 7}, "receipt": receipt}),
                                 well_known={"mcp_endpoint": MCP_ENDPOINT}))
    with TestClient(app) as client:
        answer = client.post("/ai-market/v2/invoke", json={
            "product_id": "prod-x", "capability_id": "cap.x@v1", "source_hub": ORACLE_PEER, "input": {}}).json()
        wrong = _file(client, _signed(answer, config.hub_url))
        assert wrong.status_code == 422 and ORACLE_PEER in wrong.json()["detail"]
        filed = _file(client, _signed(answer, ORACLE_PEER))
        assert filed.status_code == 200, filed.text
        _close(client, filed.json()["dispute_id"], outcome="confirmed")
        assert _confirmed(client, ORACLE_PEER) == 1 and _confirmed(client, ORACLE_PEER + "/") == 1
        assert _confirmed(client, config.hub_url) == 0


@pytest.mark.parametrize("outcome", ["rejected", "withdrawn"])
def test_only_a_confirmed_dispute_counts(hub, outcome):
    client, _db, config = hub
    dispute_id = _file(client, _signed(_call(client), config.hub_url)).json()["dispute_id"]
    assert _close(client, dispute_id, outcome=outcome).json()["status"] == outcome
    assert _confirmed(client, config.hub_url) == 0


def test_closing_touches_no_money_and_publishes_no_slash(hub):
    client, db, config = hub
    dispute_id = _file(client, _signed(_call(client), config.hub_url, requested_slash_pct=0.5)).json()["dispute_id"]
    tables = [r[0] for r in db._conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'").fetchall()]

    def rows():
        return {t: [tuple(r) for r in db._conn.execute(f"SELECT * FROM {t}").fetchall()]
                for t in tables if t != "reputation_disputes"}

    before = rows()
    assert _close(client, dispute_id, outcome="confirmed").status_code == 200
    assert rows() == before
    assert client.get("/ai-market/v2/reputation/slashes").json()["slashes"] == []


# ── what is not taken ─────────────────────────────────────────────────────────


def _forged_binding(answer, config):
    answer["receipt_binding"] = receipt_binding.build(
        answer, input_payload={}, client_nonce=None, hub_url=config.hub_url, signer=Signer())


def _foreign_receipt(answer, config):
    answer["receipt"]["product_id"] = "somebody-else"


def _other_calls_binding(answer, config):
    answer["receipt"]["nonce"] = "another-call"


def _refused_call(answer, config):
    """Signed by the hub itself, which signs its refusals too."""
    hub = Signer(config.signing_key_path)
    refusal = {**answer["receipt"], "success": False, "refunded": True}
    refusal["signature"] = hub.sign_receipt(refusal)
    answer["receipt"] = refusal
    answer["receipt_binding"] = receipt_binding.build(
        answer, input_payload={}, client_nonce=None, hub_url=config.hub_url, signer=hub,
        receipt_signer=hub.public_key_b64)


def _unknown_provider(answer, config):
    stranger, hub = Signer(), Signer(config.signing_key_path)
    answer["receipt"]["signature"] = {**stranger.sign_receipt(answer["receipt"]), "public_key": stranger.public_key_b64}
    answer["receipt_binding"] = receipt_binding.build(
        answer, input_payload={}, client_nonce=None, hub_url=config.hub_url, signer=hub)


@pytest.mark.parametrize("spoil, says", [
    (_forged_binding, "not signed by this hub"),
    (_foreign_receipt, "does not verify"),
    (_other_calls_binding, "another receipt"),
    (_refused_call, "refused or refunded"),
    (_unknown_provider, "no provider known here"),
])
def test_a_dispute_without_proof_of_a_served_call_is_refused(hub, spoil, says):
    client, _db, config = hub
    answer = copy.deepcopy(_call(client))
    spoil(answer, config)
    refused = _file(client, _signed(answer, config.hub_url))
    assert refused.status_code == 422 and says in refused.json()["detail"], refused.text


def test_a_binding_of_another_hub_with_the_same_key_is_not_ours(hub):
    client, _db, config = hub
    answer = _call(client)
    signer = Signer(config.signing_key_path)
    answer["receipt_binding"] = receipt_binding.build(
        answer, input_payload={}, client_nonce=None, hub_url="https://elsewhere.example", signer=signer,
        receipt_signer=signer.public_key_b64)
    assert _file(client, _signed(answer, config.hub_url)).status_code == 422


@pytest.mark.parametrize("evidence", [None, {}, {"receipt": "x", "receipt_binding": []}])
def test_a_dispute_with_no_receipt_says_what_to_send(hub, evidence):
    client, _db, config = hub
    refused = _file(client, {**_signed(_call(client), config.hub_url), "evidence": evidence})
    assert refused.status_code == 422 and "receipt_binding" in refused.json()["detail"]


def test_the_invocation_must_be_the_one_in_the_receipt(hub):
    client, _db, config = hub
    refused = _file(client, _signed(_call(client), config.hub_url, invocation_id="another"))
    assert refused.status_code == 422 and "invocation_id" in refused.json()["detail"]


def test_a_signature_over_other_words_is_refused(hub):
    client, _db, config = hub
    refused = _file(client, {**_signed(_call(client), config.hub_url), "reason": "something else"})
    assert refused.status_code == 400 and "signature" in refused.json()["detail"]


def test_one_call_is_disputed_once_whoever_signs(hub):
    client, _db, config = hub
    answer = _call(client)
    first = _signed(answer, config.hub_url)
    assert _file(client, first).status_code == 200
    assert _file(client, first).status_code == 409
    assert _file(client, _signed(answer, config.hub_url, dispute_id="d-other")).status_code == 409
    # The id is taken as well: another call cannot be filed under it.
    assert _file(client, _signed(_call(client), config.hub_url, dispute_id=first["dispute_id"])).status_code == 409


@pytest.mark.parametrize("changes, status", [
    ({"requested_slash_pct": "lots"}, 400), ({"requested_slash_pct": 7}, 400), ({"requested_slash_pct": True}, 400),
    ({"dispute_id": "x|outcome:confirmed"}, 400), ({"dispute_id": ""}, 400), ({"invocation_id": 5}, 400),
    ({"reason": "a\u0000b"}, 400), ({"reason": "x" * 2_001}, 400), ({"evidence": ["x"]}, 400),
    ({"evidence": {"note": "x" * 40_000}}, 413),
])
def test_a_malformed_dispute_is_named_not_crashed_on(hub, changes, status):
    client, _db, config = hub
    refused = _file(client, {**_signed(_call(client), config.hub_url), **changes})
    assert refused.status_code == status, refused.text


@pytest.mark.parametrize("raw", ['{"note": NaN}', '{"note": "\\ud800"}'])
def test_evidence_that_could_not_be_shown_again_is_refused(hub, raw):
    client, _db, config = hub
    import json
    body = json.dumps({**_signed(_call(client), config.hub_url), "evidence": "@"}).replace('"@"', raw)
    refused = client.post(DISPUTES, content=body, headers={"content-type": "application/json"})
    assert refused.status_code == 400 and "plain JSON" in refused.json()["detail"]


def test_a_full_book_refuses_new_disputes_and_keeps_the_old(hub, monkeypatch):
    client, db, config = hub
    signer = Signer(config.signing_key_path)
    book = DisputeBook(db, signer, config.hub_url)
    book._max_open = 4

    def file(n, price):
        receipt = {"nonce": f"n{n}", "product_id": "p", "capability_id": "c@v1", "price_usd": price,
                   "timestamp": "2026-12-31T00:00:00Z", "success": True, "latency_ms": 1}
        receipt["signature"] = signer.sign_receipt(receipt)
        answer = {"result": {}, "receipt": receipt}
        answer["receipt_binding"] = receipt_binding.build(
            answer, input_payload={}, client_nonce=None, hub_url=config.hub_url, signer=signer,
            receipt_signer=signer.public_key_b64)
        return book.file_by_buyer(Dispute(**_signed(answer, config.hub_url)))

    file(1, 0.0), file(2, 0.0)
    with pytest.raises(DisputeError) as full:
        file(3, 0.0)
    assert full.value.status == 503
    file(4, 0.01), file(5, 0.01)  # the unpaid half is full; one who paid still gets in
    with pytest.raises(DisputeError):
        file(6, 0.01)
    assert book.counts()["open"] == 4 and book.get("d-n1") is not None
    book.close("d-n1", "rejected")
    file(7, 0.01)


# ── the operator ──────────────────────────────────────────────────────────────


OPERATOR_BODY = {"invocation_id": "inv-1", "provider_hub": "https://seller.example", "consumer_hub": "consumer-a",
                 "reason": "bad output"}


def test_the_operator_files_without_a_receipt(hub):
    client, _db, _config = hub
    assert _file(client, OPERATOR_BODY).status_code == 401
    filed = _file(client, OPERATOR_BODY, headers=OPERATOR)
    assert filed.status_code == 200 and filed.json()["mode"] == "hub_operator"
    assert _file(client, {**OPERATOR_BODY, "reason": ""}, headers=OPERATOR).status_code == 400
    assert _close(client, filed.json()["dispute_id"], outcome="confirmed").status_code == 200
    assert _confirmed(client, "https://seller.example") == 1


def test_a_dispute_is_closed_once(hub):
    client, _db, _config = hub
    dispute_id = _file(client, OPERATOR_BODY, headers=OPERATOR).json()["dispute_id"]
    assert _close(client, dispute_id, outcome="rejected", ruling_note="first").status_code == 200
    second = _close(client, dispute_id, outcome="confirmed", ruling_note="second")
    assert second.status_code == 409 and "already closed as rejected" in second.json()["detail"]
    assert client.get(f"{DISPUTES}/{dispute_id}").json()["ruling_note"] == "first"
    assert _close(client, "nope", outcome="rejected").status_code == 404


def test_an_outcome_is_required_and_a_slash_is_refused(hub):
    client, _db, _config = hub
    dispute_id = _file(client, OPERATOR_BODY, headers=OPERATOR).json()["dispute_id"]
    for body, says in (({}, "outcome"), ({"outcome": "open"}, "outcome"), ({"outcome": ["confirmed"]}, "outcome"),
                       ({"outcome": "confirmed", "slash_pct": 0.5}, "moves no money")):
        refused = _close(client, dispute_id, **body)
        assert refused.status_code == 400 and says in refused.json()["detail"], refused.text
    assert client.get(f"{DISPUTES}/{dispute_id}").json()["status"] == "open"


def test_only_the_operator_reads_the_list_and_the_complaint(hub):
    client, _db, config = hub
    dispute_id = _file(client, _signed(_call(client), config.hub_url)).json()["dispute_id"]
    assert client.get(DISPUTES).status_code == 401
    shown = client.get(DISPUTES, headers=OPERATOR).json()
    assert shown["counts"] == {"open": 1, "confirmed": 0, "rejected": 0, "withdrawn": 0}
    assert shown["disputes"][0]["reason"] == "the answer is empty"
    assert client.get(DISPUTES, params={"status": "confirmed"}, headers=OPERATOR).json()["disputes"] == []
    assert client.get(DISPUTES, params={"status": "odd"}, headers=OPERATOR).status_code == 400
    public = client.get(f"{DISPUTES}/{dispute_id}").json()
    assert set(public) == {"dispute_id", "provider_hub", "filed_at", "status", "ruling_note", "closed_at"}
    assert client.get(f"{DISPUTES}/none").status_code == 404


# ── m of n ────────────────────────────────────────────────────────────────────


def test_a_quorum_signs_the_outcome_it_closes_with(hub, tmp_path):
    _client, db, config = hub
    a, b = Signer(str(tmp_path / "a")), Signer(str(tmp_path / "b"))
    book = DisputeBook(db, Signer(config.signing_key_path), config.hub_url,
                       quorum=RulingQuorum(frozenset({a.public_key_b64, b.public_key_b64}), 2))
    dispute_id = book.file_by_operator(Dispute(dispute_id="", **OPERATOR_BODY))["dispute_id"]

    def signed(outcome, hub_url=config.hub_url):
        text = verdict_canonical(hub_url, dispute_id, outcome, "note")
        return [{"pubkey": s.public_key_b64, "sig": s.sign_canonical(text)} for s in (a, b)]

    for signatures in (None, "x", ["x"], signed("confirmed")[:1], signed("rejected"),
                       signed("confirmed", "https://elsewhere.example")):
        with pytest.raises(DisputeError) as short:
            book.close(dispute_id, "confirmed", "note", signatures)
        assert short.value.status == 403
    assert book.close(dispute_id, "confirmed", "note", signed("confirmed"))["status"] == "confirmed"
    assert len(book.get(dispute_id, full=True)["ruling_signatures"]) == 2


def test_the_quorum_route_answers_for_itself(hub):
    """It was declared after /reputation/{hub_url}, which answered in its place with a trust score."""
    client, _db, _config = hub
    assert client.get("/ai-market/v2/reputation/oracle/quorum").json() == {
        "mode": "single_operator", "authorities": 0, "threshold": 1}
