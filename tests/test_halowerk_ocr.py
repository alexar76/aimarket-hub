"""The external OCR pilot uses the seller's quote, attribution and settlement."""

import base64
import hashlib
import json
import sqlite3

import httpx
from fastapi.testclient import TestClient

from aimarket_hub import halowerk_ocr
from aimarket_hub.api import create_app
from aimarket_hub.config import HubConfig
from aimarket_hub.database import HubDatabase
from aimarket_hub.external_services import HALOWERK_OCR_ENDPOINT, HALOWERK_OCR_ID
from aimarket_hub.signing import Signer
from aimarket_hub.x402_bridge import NETWORK, USDC


def _header(data):
    return base64.b64encode(json.dumps(data).encode()).decode()


def test_halowerk_discovery_and_paid_tracking(tmp_path, monkeypatch):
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
    payer = "0x" + "a" * 40
    transaction = "0x" + "b" * 64
    signature = {
        "x402Version": 2, "accepted": offer, "resource": resource,
        "payload": {"authorization": {
            "from": payer, "to": halowerk_ocr.PAYEE, "value": "6000", "nonce": "0x" + "c" * 64,
        }},
    }
    receipt = _header({"success": True, "network": NETWORK, "transaction": transaction, "payer": payer})
    result = {"document": {"sha256": digest, "pages_processed": [1]}, "text": "ModelMarket"}
    seller_calls = []

    async def fetch(body, headers):
        assert json.loads(body) == data
        assert headers["X-HALOWERK-QUELLE"] == "modelmarket"
        seller_calls.append(headers)
        if "Payment-Signature" not in headers:
            return 402, httpx.Headers({"Payment-Required": requirements}), b"{}"
        return 200, httpx.Headers({"Payment-Response": receipt, "X-Request-ID": "request-1"}), json.dumps(result).encode()

    monkeypatch.setattr(halowerk_ocr, "_fetch", fetch)
    config = HubConfig(hub_url="https://modelmarket.dev", halowerk_ocr_pilot=True, auto_crawl=False)
    db_path = tmp_path / "hub.db"
    app = create_app(config=config, db=HubDatabase(db_path), signer=Signer(tmp_path / "signing-key"))
    with TestClient(app) as client:
        response = client.get("/ai-market/v2/search", params={"intent": "HALOWERK OCR", "budget": 0.006})
        card, = response.json()["external"]
        assert card["id"] == HALOWERK_OCR_ID
        assert card["payment_recipient"] == "provider"
        route = card["endpoint"]
        quote = client.post(route, json=data, headers={"X-HALOWERK-QUELLE": "untrusted"})
        assert quote.status_code == 402
        assert quote.headers["payment-required"] == requirements

        wrong_amount = {**signature, "accepted": {**offer, "amount": "6001"}}
        assert client.post(route, json=data, headers={"Payment-Signature": _header(wrong_amount)}).status_code == 400
        assert len(seller_calls) == 1
        for _ in range(2):
            delivery = client.post(route, json=data, headers={"Payment-Signature": _header(signature)})
            assert delivery.status_code == 200
            assert delivery.headers["payment-response"] == receipt
            assert delivery.headers["x-modelmarket-tracked"] == "true"
            assert delivery.json() == result

    with sqlite3.connect(db_path) as db:
        assert db.execute(
            "SELECT transaction_hash, service_id, attribution, provider_request_id, amount_atomic "
            "FROM external_ocr_deliveries"
        ).fetchall() == [(transaction, HALOWERK_OCR_ID, "modelmarket", "request-1", 6000)]
