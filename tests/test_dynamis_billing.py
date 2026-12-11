import base64
import json

from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from aimarket_hub import credits
from aimarket_hub.db_backend import SQLiteBackend
from aimarket_hub.hub_routes import dynamis_billing as billing
from aimarket_hub.idempotency import InvokeIdempotency
from aimarket_hub.migrations import Migrations
from aimarket_hub.signing import Signer
from tests.test_settle import OPERATOR, SELLER, TX, _hub, fake_rpc_bound


def test_dynamis_reserves_captures_tokens_replays_and_releases(monkeypatch, tmp_path):
    monkeypatch.setenv("AIMARKET_CREDITS_ENABLED", "1")
    db = SQLiteBackend(tmp_path / "hub.db")
    Migrations(db).apply()
    ledger = credits.CreditsLedger(db)
    account = ledger.create_account(grant_usd=0.01)
    account_id = account["account_id"]
    signer = Signer(tmp_path / "signer")
    attempts = 0

    async def relay(signed_by, action, body):
        nonlocal attempts
        assert signed_by is signer
        if action == "quote":
            return {"provider": "p123", "model": "test", "max_tokens": 240, "rate_micro_usd": 111111}
        attempts += 1
        assert ledger.account(account_id)["held_usd"] == 0.00003
        output = 100 if attempts == 1 else 241
        return {"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 12, "completion_tokens": output}}

    monkeypatch.setattr(billing, "relay", relay)
    router = APIRouter(prefix="/ai-market/v2")
    billing.register(router, ledger, signer, hub_url="https://hub.example", check_rate=lambda _: True)
    app = FastAPI()
    app.add_middleware(InvokeIdempotency, conn=db)
    app.include_router(router)
    with TestClient(app) as client:
        url = "/ai-market/v2" + billing.PATH
        headers = {"X-API-Key": account["api_key"], "Idempotency-Key": "smoke"}
        body = {"model": "test"}
        assert client.post(url, json=body).status_code == 401
        assert client.post(url, headers={**headers, "X-Max-Charge-Usd": "0.00001", "Idempotency-Key": "too-low"},
                           json=body).status_code == 409
        response = client.post(url, headers=headers, json=body)
        assert response.status_code == 200, response.text
        receipt = response.json()["dynamis_billing"]
        assert receipt["charged_usd"] == 0.00002
        assert receipt["reserved_usd"] == 0.00003
        assert Signer.verify_object_signature(receipt, signer.public_key_b64)
        assert ledger.balance(account_id) == 0.00998
        replay = client.post(url, headers=headers, json=body)
        assert replay.json() == response.json()
        assert attempts == 1
        failed = client.post(url, headers={**headers, "Idempotency-Key": "bad-usage"}, json=body)
        assert failed.status_code == 502 and attempts == 2
        assert ledger.balance(account_id) == 0.00998
        assert ledger.account(account_id)["held_usd"] == 0
        captures = [item for item in ledger.recent(account_id) if item["kind"] == "capture"]
        assert [(item["receipt_id"], item["amount_usd"]) for item in captures] == [(receipt["id"], 0.00002)]
    db.close()


def test_dynamis_pack_quotes_base_and_serves_once_after_settlement(monkeypatch, tmp_path):
    provider = "p" + "ab" * 10
    relay_calls = []
    quote = {"provider": provider, "wallet": SELLER, "rate_micro_usd": 111_111, "max_tokens": billing.PACK_TOKENS}

    async def relay(_signer, action, payload):
        relay_calls.append(action)
        if action == "quote":
            assert payload["provider"] == provider
            return dict(quote)
        assert payload["quote"] == quote
        assert payload["request"]["max_tokens"] == billing.PACK_TOKENS
        return {"choices": [{"message": {"content": "OK"}}],
                "usage": {"prompt_tokens": 14, "completion_tokens": 1}}

    monkeypatch.setattr(billing, "relay", relay)
    with _hub(monkeypatch, tmp_path, AIMARKET_X402_PAY_TO=OPERATOR, AIMARKET_X402_ACCEPT="1",
              AIMARKET_AUTO_CRAWL="0", AIFACTORY_CRYPTO_ENABLED="1",
              AIMARKET_DYNAMIS_PACK_PROVIDER=provider, AIMARKET_DYNAMIS_PACK_WALLET=SELLER) as client:
        client.hub_db.upsert_capability(billing.pack_listing(SELLER))
        product, capability = billing.PACK_IDS
        body = {"product_id": product, "capability_id": capability, "input": {"prompt": "Say OK."}}
        path = "/ai-market/v2/invoke"
        assert client.post(path, json={**body, "input": {"prompt": ""}}).status_code == 422
        assert relay_calls == []
        invoice = client.post(path, json=body)
        assert invoice.status_code == 402, invoice.text
        offer = invoice.json()
        assert offer["pay_to"].lower() == SELLER.lower()
        offers_v2 = json.loads(base64.b64decode(invoice.headers["PAYMENT-REQUIRED"]))["accepts"]
        assert offers_v2[0]["network"] == "eip155:8453"
        assert offers_v2[0]["amount"] == str(billing.PACK_MICRO_USD)
        fake_rpc_bound(monkeypatch, to=SELLER, units=billing.PACK_MICRO_USD, nonce=offer["nonce"])
        headers = {"X-Payment": TX, "X-Payment-Nonce": offer["nonce"], "X-Payment-Secret": offer["payment_secret"]}
        paid = client.post(path, json=body, headers=headers)
        assert paid.status_code == 200, paid.text
        assert paid.json()["result"]["choices"][0]["message"]["content"] == "OK"
        assert paid.headers.get("PAYMENT-RESPONSE")
        assert not client.post(path, json=body, headers=headers).is_success
        assert relay_calls.count("complete") == 1
        quote["wallet"] = OPERATOR
        assert client.post(path, json=body).status_code == 503
        assert relay_calls.count("complete") == 1
