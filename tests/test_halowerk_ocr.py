"""The external OCR pilot uses the seller's quote, attribution and settlement."""

import base64
import hashlib
import json
import sqlite3

import httpx
import pytest
from fastapi.testclient import TestClient

from aimarket_hub import halowerk_ocr
from aimarket_hub.api import create_app
from aimarket_hub.config import HubConfig
from aimarket_hub.database import HubDatabase
from aimarket_hub.external_services import HALOWERK_OCR_ENDPOINT, HALOWERK_OCR_ID
from aimarket_hub.signing import Signer
from aimarket_hub.x402_bridge import NETWORK, USDC
from tests.test_mcp_gateway import _call


def _header(data):
    return base64.b64encode(json.dumps(data).encode()).decode()


def test_halowerk_discovery_and_paid_tracking(tmp_path, monkeypatch):
    monkeypatch.setenv("AIMARKET_X402_ENABLED", "1")
    monkeypatch.setenv("AIMARKET_X402_CHAIN", "base")
    monkeypatch.setenv("AIMARKET_X402_PAY_TO", "0x" + "d" * 40)
    pdf = b"%PDF-1.7 synthetic fixture for the relay unit test"
    digest = hashlib.sha256(pdf).hexdigest()
    data = {"image_base64": base64.b64encode(pdf).decode(), "mime": "application/pdf"}
    offer = {
        "scheme": "exact", "network": NETWORK, "asset": USDC, "payTo": halowerk_ocr.PAYEE,
        "amount": "6000", "extra": {"name": "USD Coin", "version": "2"},
    }
    resource = {"url": HALOWERK_OCR_ENDPOINT}
    requirements = _header({
        "x402Version": 2, "resource": resource, "accepts": [offer],
        "quote": {"file_sha256": digest, "pages_total": 1, "pages_priced": [1]},
    })
    quote_bytes = b'{\n  "error": "payment_required",\n  "price_usd": 0.006\n}'
    payer = "0x" + "a" * 40
    transaction = "0x" + "b" * 64
    signature = {
        "x402Version": 2, "accepted": offer, "resource": resource,
        "payload": {"authorization": {
            "from": payer, "to": halowerk_ocr.PAYEE, "value": "6000", "nonce": "0x" + "c" * 64,
        }},
    }
    receipt = _header({"success": True, "network": NETWORK, "transaction": transaction, "payer": payer})
    result = {
        "document": {"sha256": digest, "pages_processed": [1]},
        "text": "ModelMarket\nSample code: AOB7",
        "blocks": [{"text": "Sample code: AOB7", "confidence": 0.94}],
    }
    result_bytes = json.dumps(result, indent=2).encode()
    seller_calls = []

    async def fetch(body, headers):
        assert json.loads(body) == data
        assert headers["X-HALOWERK-QUELLE"] == "modelmarket"
        seller_calls.append(headers)
        if "Payment-Signature" not in headers:
            return 402, httpx.Headers({"Payment-Required": requirements}), quote_bytes
        return 200, httpx.Headers({"Payment-Response": receipt, "X-Request-ID": "request-1"}), result_bytes

    monkeypatch.setattr(halowerk_ocr, "_fetch", fetch)
    config = HubConfig(hub_url="https://modelmarket.dev", halowerk_ocr_pilot=True, auto_crawl=False)
    db_path = tmp_path / "hub.db"
    app = create_app(config=config, db=HubDatabase(db_path), signer=Signer(tmp_path / "signing-key"))
    with TestClient(app) as client:
        for intent in ("HALOWERK OCR", "extract text from a scanned PDF", "распознай этот PDF"):
            response = client.get("/ai-market/v2/search", params={"intent": intent, "budget": 0.006})
            card, = response.json()["external"]
            assert card["id"] == HALOWERK_OCR_ID
        for filters in ({"intent": "merge PDFs"}, {"intent": "OCR", "budget": 0.005}):
            assert client.get("/ai-market/v2/search", params=filters).json()["external"] == []
        assert card["payment_recipient"] == "provider"
        assert "code_check" in card["input_schema"]["properties"]
        route = card["endpoint"]
        mcp_response = _call(client, "market_search", {"intent": "распознай этот PDF"})["result"]
        mcp_card, = json.loads(mcp_response["content"][0]["text"])["external"]
        assert mcp_card["endpoint"] == f"https://modelmarket.dev{route}"
        operation = client.get("/openapi.json").json()["paths"][route]["post"]
        payload = operation["requestBody"]["content"]["application/json"]
        assert payload["schema"] == card["input_schema"]
        assert base64.b64decode(payload["example"]["image_base64"], validate=True).startswith(b"%PDF-")
        assert operation["x-payment-info"] == {
            "protocols": [{"x402": {}}],
            "price": {"mode": "fixed", "currency": "USD", "amount": "0.006"},
        }
        assert "Payment-Required" in operation["responses"]["402"]["headers"]
        assert "https://modelmarket.dev/openapi.json" in client.get("/llms.txt").text
        quote = client.post(route, json=data, headers={"X-HALOWERK-QUELLE": "untrusted"})
        assert quote.status_code == 402
        assert quote.headers.get_list("payment-required") == [requirements]
        assert quote.content == quote_bytes

        wrong_amount = {**signature, "accepted": {**offer, "amount": "6001"}}
        assert client.post(route, json=data, headers={"Payment-Signature": _header(wrong_amount)}).status_code == 400
        paid_headers = {"Payment-Signature": _header(signature), "Origin": "https://client.example"}
        for bad_check in (None, {"label": "", "format": "LDLD"}, {"label": "Sample code", "format": "[A-Z]+"}):
            invalid = client.post(route, json={**data, "code_check": bad_check}, headers=paid_headers)
            assert invalid.status_code == 422
        assert len(seller_calls) == 1
        with_check = {**data, "code_check": {"label": "Sample code", "format": "LDLD"}}
        check_header = halowerk_ocr.HALOWERK_OCR_CODE_CHECK_HEADER
        checked_quote = client.post(route, json=with_check)
        assert checked_quote.status_code == 402
        assert checked_quote.headers.get_list("payment-required") == [requirements]
        assert checked_quote.content == quote_bytes
        assert checked_quote.headers.get_list("access-control-expose-headers") == [
            "Payment-Required, Payment-Response, X-Request-ID, X-ModelMarket-Tracked",
        ]
        assert check_header not in checked_quote.headers

        for payload in (data, with_check):
            delivery = client.post(route, json=payload, headers=paid_headers)
            assert delivery.status_code == 200
            assert delivery.headers["payment-response"] == receipt
            assert delivery.headers["x-modelmarket-tracked"] == "true"
            assert delivery.headers["x-request-id"] == "request-1"
            assert delivery.content == result_bytes
            if "code_check" in payload:
                assert delivery.headers[check_header] == (
                    '{"status":"format_mismatch","label":"Sample code","format":"LDLD","positions":[2]}'
                )
                assert check_header in delivery.headers["access-control-expose-headers"]
            else:
                assert check_header not in delivery.headers

    with sqlite3.connect(db_path) as db:
        assert db.execute(
            "SELECT transaction_hash, service_id, attribution, provider_request_id, amount_atomic "
            "FROM external_ocr_deliveries"
        ).fetchall() == [(transaction, HALOWERK_OCR_ID, "modelmarket", "request-1", 6000)]


@pytest.mark.parametrize(("text", "expected"), [
    ("Sample code: A0B7", {"status": "match"}),
    ("Sample code: 4OB７", {"status": "format_mismatch", "positions": [1, 2, 4]}),
    ("Sample code: A0B77", {"status": "length_mismatch", "actual_length": 5}),
    ("Other code: A0B7", {"status": "missing"}),
    ("Sample code: A0B7\nSample code: C1D2", {"status": "ambiguous"}),
])
def test_check_code_reports_result_without_guessing(text, expected):
    assert halowerk_ocr._check_code(text, "Sample code", "LDLD") == {
        "status": expected["status"], "label": "Sample code", "format": "LDLD",
        **{key: value for key, value in expected.items() if key != "status"},
    }
