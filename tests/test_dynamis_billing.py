from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from aimarket_hub import credits
from aimarket_hub.db_backend import SQLiteBackend
from aimarket_hub.hub_routes import dynamis_billing as billing
from aimarket_hub.idempotency import InvokeIdempotency
from aimarket_hub.migrations import Migrations
from aimarket_hub.signing import Signer


def test_dynamis_reserves_captures_tokens_replays_and_releases(monkeypatch, tmp_path):
    monkeypatch.setenv("AIMARKET_CREDITS_ENABLED", "1")
    monkeypatch.setenv("AIMARKET_DYNAMIS_BILLING_TOKEN", "service-token")
    db = SQLiteBackend(tmp_path / "hub.db")
    Migrations(db).apply()
    ledger = credits.CreditsLedger(db)
    account = ledger.create_account(grant_usd=0.01)
    account_id = account["account_id"]
    signer = Signer(tmp_path / "signer")
    attempts = 0

    async def relay(action, body):
        nonlocal attempts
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
        headers = {billing.TOKEN_HEADER: "service-token", "X-API-Key": account["api_key"], "Idempotency-Key": "smoke"}
        body = {"model": "test"}
        assert client.post(url, json=body).status_code == 404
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
