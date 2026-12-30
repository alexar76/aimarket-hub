"""The 402 of a listing with an output schema states that schema, signed for this payment (x402_output_terms)."""
from __future__ import annotations

import base64
import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from aimarket_hub import x402_offer_receipt as oor
from aimarket_hub import x402_output_terms as terms
from aimarket_hub.models import Capability
from aimarket_hub.signing import Signer

from tests.test_x402_accept import PAY_TO, PRICE, _hub, _invoke

SCHEMA = {"type": "object", "required": ["answer"], "properties": {
    "answer": {"type": "string"}, "score": {"type": "number", "minimum": 0.5, "maximum": 1.0}}}


def _list(client, schema, **changes) -> None:
    fields = {"capability_id": "x.pay@v1", "product_id": "x-pay", "name": "Paid pack", "description": "static",
              "price_per_call_usd": PRICE, "source_hub": "local", "invoke_url": "",
              "prompt_template": json.dumps({"answer": "paid"}), "output_schema": schema}
    client.hub_db.upsert_capability(Capability(**{**fields, **changes}))


def _key(client) -> bytes:
    return base64.b64decode(client.get("/.well-known/agent-marketplace").json()["signer_public_key"])


def _token(body: dict) -> str:
    return body["extensions"][terms.EXTENSION]["info"]["terms"]["signature"]


def test_a_402_states_the_listing_schema_signed_for_this_payment(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path) as client:
        _list(client, SCHEMA)
        r = _invoke(client)
        assert r.status_code == 402
        body = r.json()
        assert body["accepts"][0]["outputSchema"] == SCHEMA
        report = terms.verify(_token(body), _key(client), output_schema=body["accepts"][0]["outputSchema"],
                              payment_nonce=body["nonce"])
        assert report["valid"] and report["schema_matches"] and report["payment_matches"]
        stated = report["terms"]
        assert stated["capabilityId"] == "x.pay@v1" and stated["productId"] == "x-pay"
        assert stated["validUntil"] - stated["issuedAt"] == oor.offer_ttl_s()
        # the schema of the 402 is the one of the signed catalogue
        tool = next(t for t in client.get("/ai-market/v2/manifest").json()["tools"] if t["capability_id"] == "x.pay@v1")
        assert tool["output_schema"] == SCHEMA
        # the offer of the external extension is what its specification says, nothing more
        offer = oor.jws_verify(body["extensions"][oor.EXTENSION]["info"]["offers"][0]["signature"], _key(client))
        assert sorted(offer) == ["amount", "asset", "network", "payTo", "resourceUrl", "scheme", "validUntil", "version"]


def test_the_header_does_not_grow_and_no_secret_is_signed(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path) as client:
        before = _invoke(client).headers["PAYMENT-REQUIRED"]
        _list(client, SCHEMA)
        r = _invoke(client)
        after = r.headers["PAYMENT-REQUIRED"]
        assert len(after) == len(before)
        header = json.loads(base64.b64decode(after))
        assert terms.EXTENSION not in header["extensions"] and oor.EXTENSION in header["extensions"]
        secret = r.json()["payment_secret"]
        assert secret[2:] not in json.dumps(terms.verify(_token(r.json()), _key(client))["terms"])


def test_two_402s_are_two_statements(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path) as client:
        _list(client, SCHEMA)
        first, second = _invoke(client).json(), _invoke(client).json()
        assert first["nonce"] != second["nonce"]
        crossed = terms.verify(_token(first), _key(client), payment_nonce=second["nonce"])
        assert crossed["signature_valid"] and not crossed["payment_matches"] and not crossed["valid"]


@pytest.mark.parametrize("schema, env", [({}, {}), (SCHEMA, {"AIMARKET_X402_OUTPUT_TERMS": "0"})])
def test_nothing_is_stated_without_a_schema_or_when_switched_off(monkeypatch, tmp_path, schema, env):
    with _hub(monkeypatch, tmp_path, **env) as client:
        _list(client, schema)
        r = _invoke(client)
        body = r.json()
        assert r.status_code == 402 and body["nonce"] and body["accepts"][0]["outputSchema"] is None
        assert terms.EXTENSION not in body["extensions"] and oor.EXTENSION in body["extensions"]


def _cap(schema, **changes) -> Capability:
    return Capability(**{"capability_id": "a.b@v1", "product_id": "p", "name": "n", "output_schema": schema, **changes})


def _state(signer, cap):
    return terms.for_listing(signer, cap, resource_url="https://h.example/x", payment_nonce="0x" + "AB" * 32,
                             hub_url="https://h.example", now=1000)


def test_the_digest_is_sha256_of_the_rfc8785_bytes(tmp_path):
    signer = Signer(tmp_path / "k")
    extension, schema = _state(signer, _cap({"b": 1.0, "a": "é"}))
    stated = oor.jws_verify(extension[terms.EXTENSION]["info"]["terms"]["signature"],
                            base64.b64decode(signer.public_key_b64))
    assert stated["outputSchemaSha256"] == hashlib.sha256('{"a":"é","b":1}'.encode()).hexdigest()
    assert schema == {"b": 1.0, "a": "é"} and stated["paymentNonce"] == "0x" + "ab" * 32
    assert stated["sourceHub"] == "https://h.example"


def test_a_federated_listing_names_the_hub_that_wrote_the_schema(tmp_path):
    signer = Signer(tmp_path / "k")
    extension, _ = _state(signer, _cap(SCHEMA, source_hub="https://peer.example"))
    stated = oor.jws_verify(extension[terms.EXTENSION]["info"]["terms"]["signature"],
                            base64.b64decode(signer.public_key_b64))
    assert stated["sourceHub"] == "https://peer.example"


def test_a_long_schema_is_named_by_digest_only(tmp_path):
    signer = Signer(tmp_path / "k")
    long = {"type": "object", "description": "x" * (terms.MAX_SCHEMA_BYTES + 1)}
    extension, schema = _state(signer, _cap(long))
    assert schema is None
    token = extension[terms.EXTENSION]["info"]["terms"]["signature"]
    assert terms.verify(token, base64.b64decode(signer.public_key_b64), output_schema=long)["valid"]


def test_a_schema_outside_i_json_and_a_402_without_a_nonce_state_nothing(tmp_path):
    signer = Signer(tmp_path / "k")
    assert _state(signer, _cap({"maximum": 2 ** 60})) is None
    assert terms.for_listing(signer, _cap(SCHEMA), resource_url="u", payment_nonce="", hub_url="h") is None


def test_verify_refuses_other_schemas_other_keys_and_other_tokens(tmp_path):
    signer, other = Signer(tmp_path / "k"), Signer(tmp_path / "other")
    key = base64.b64decode(signer.public_key_b64)
    token = _state(signer, _cap(SCHEMA))[0][terms.EXTENSION]["info"]["terms"]["signature"]
    assert terms.verify(token, key, output_schema=SCHEMA)["valid"]
    assert not terms.verify(token, key, output_schema={**SCHEMA, "required": ["answer", "score"]})["valid"]
    assert not terms.verify(token, base64.b64decode(other.public_key_b64), output_schema=SCHEMA)["valid"]
    # the hub's offers and receipts are signed by the same key: they are not output terms
    offer = oor.jws_sign(signer, {"version": 1, "resourceUrl": "https://h.example/x", "amount": "1"})
    report = terms.verify(offer, key)
    assert not report["valid"] and report["terms"] is None


def test_a_hub_fee_402_states_no_output(monkeypatch, tmp_path):
    """The routing fee is the hub's own charge: nothing is delivered for it, so nothing is promised."""
    from tests import test_federated_misc_audit_2026_11_11 as fed

    monkeypatch.setenv("AIMARKET_X402_ACCEPT", "1")
    monkeypatch.setenv("AIMARKET_X402_PAY_TO", PAY_TO)
    monkeypatch.setenv("AIMARKET_X402_CHAIN", "base")
    app, db, _config = fed._build(tmp_path, monkeypatch, price=0.5, bps="100")
    db.upsert_capability(Capability(capability_id="cap.x@v1", product_id="prod-x", name="x", price_per_call_usd=0.5,
                                    source_hub=fed.PEER, source_hub_name=fed.PEER, trust_score=0.5,
                                    output_schema=SCHEMA))
    out = fed._Out(price=0.5)
    monkeypatch.setattr(fed.ohttp, "safe_get", out.safe_get)
    monkeypatch.setattr(fed.ohttp, "safe_post", out.safe_post)
    with TestClient(app) as client:
        r = fed._invoke(client, {})
    body = r.json()
    assert r.status_code == 402 and "routing fee" in body["detail"] and body["nonce"], body
    assert body["accepts"][0]["maxAmountRequired"] == "5000"
    assert body["accepts"][0]["outputSchema"] is None
    assert terms.EXTENSION not in body["extensions"]


def test_mcp_keeps_the_statement_and_leaves_the_long_schema_out():
    from aimarket_hub.mcp_gateway import _render_invoke

    answer = {"success": False, "error": "payment_required", "needed": 0.001,
              "accepts": [{"scheme": "exact", "outputSchema": SCHEMA}],
              "extensions": {terms.EXTENSION: {"info": {"terms": {"format": "jws", "signature": "a.b.c"}}}}}

    def render(full):
        return json.loads(_render_invoke(json.loads(json.dumps(answer)), status=402, is_error=True, full=full,
                                         capability_id="c", source_hub="h", list_price=None))

    compact = render(False)
    assert "outputSchema" not in compact["accepts"][0] and compact["accepts"][0]["scheme"] == "exact"
    assert compact["extensions"] == answer["extensions"]
    assert render(True)["accepts"][0]["outputSchema"] == SCHEMA
