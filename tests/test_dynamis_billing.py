import base64

import pytest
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
        return {"choices": [{"message": {"content": "ok " * 200}}], "usage": {"prompt_tokens": 12, "completion_tokens": output}}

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


def test_a_call_without_a_ceiling_is_held_to_the_default_one(monkeypatch, tmp_path):
    """The rate is the provider's own tariff. A buyer who sent no X-Max-Charge-Usd used to learn it from the receipt:
    4,096 tokens at 50 USD per million reserved 22 cents without a word."""
    monkeypatch.setenv("AIMARKET_CREDITS_ENABLED", "1")
    db = SQLiteBackend(tmp_path / "hub.db")
    Migrations(db).apply()
    ledger = credits.CreditsLedger(db)
    account = ledger.create_account(grant_usd=5.0)
    signer = Signer(tmp_path / "signer")
    rate = {"micro": 55_555_556}                     # 50 USD per million plus the fee
    completed = []

    async def relay(_signer, action, body):
        if action == "quote":
            return {"provider": "p123", "model": "test", "max_tokens": 4096, "rate_micro_usd": rate["micro"]}
        completed.append(1)
        return {"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 3, "completion_tokens": 10}}

    monkeypatch.setattr(billing, "relay", relay)
    router = APIRouter(prefix="/ai-market/v2")
    billing.register(router, ledger, signer, hub_url="https://hub.example", check_rate=lambda _: True)
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        url = "/ai-market/v2" + billing.PATH
        key = {"X-API-Key": account["api_key"]}
        dear = client.post(url, headers=key, json={"model": "test", "max_tokens": 4096})
        assert dear.status_code == 409, dear.text
        assert dear.json()["error"]["code"] == "charge_over_default_limit"
        assert dear.json()["max_charge_usd"] > 0.2 and dear.json()["default_max_charge_usd"] == 0.10
        assert completed == [] and ledger.account(account["account_id"])["held_usd"] == 0
        # The buyer who names a ceiling above the cost is served at that price, as before.
        assert client.post(url, headers={**key, "X-Max-Charge-Usd": "0.50"}, json={"model": "test"}).status_code == 200
        # An ordinary rate needs no header.
        rate["micro"] = 111_111
        assert client.post(url, headers=key, json={"model": "test"}).status_code == 200
        assert len(completed) == 2
        # The operator can move the default.
        rate["micro"] = 55_555_556
        monkeypatch.setenv("AIMARKET_DYNAMIS_DEFAULT_MAX_CHARGE_USD", "1")
        assert client.post(url, headers=key, json={"model": "test"}).status_code == 200
        for bad in ("", "abc", "0", "-1", "nan"):
            monkeypatch.setenv("AIMARKET_DYNAMIS_DEFAULT_MAX_CHARGE_USD", bad)
            assert billing.default_max_charge_usd() == billing.Decimal("0.10")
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


def test_pack_spends_base_backed_credits_and_pays_the_pinned_publisher_once(monkeypatch, tmp_path):
    provider = "p" + "ab" * 10
    calls = []
    lost_backing = False

    async def relay(_signer, action, payload):
        calls.append(action)
        if action == "quote":
            assert payload["provider"] == provider
            return {"provider": provider, "wallet": SELLER, "rate_micro_usd": 111_111,
                    "max_tokens": billing.PACK_TOKENS}
        if lost_backing:
            assert ledger.debit(buyer_id, 0.001)["debited_usd"] == 0.001
        return {"choices": [{"message": {"content": "OK"}}],
                "usage": {"prompt_tokens": 14, "completion_tokens": 1}}

    monkeypatch.setattr(billing, "relay", relay)
    with _hub(monkeypatch, tmp_path, AIMARKET_X402_PAY_TO=OPERATOR, AIMARKET_X402_ACCEPT="1",
              AIMARKET_CREDITS_ENABLED="1", AIMARKET_AUTO_CRAWL="0", AIFACTORY_CRYPTO_ENABLED="1",
              AIMARKET_DYNAMIS_PACK_PROVIDER=provider, AIMARKET_DYNAMIS_PACK_WALLET=SELLER) as client:
        client.hub_db.upsert_capability(billing.pack_listing(SELLER))
        ledger = credits.CreditsLedger(client.hub_db._conn)
        publisher_id = ledger.create_account(grant_usd=0)["account_id"]
        buyer = ledger.create_account(grant_usd=0.01)
        buyer_id = buyer["account_id"]
        monkeypatch.setenv("AIMARKET_DYNAMIS_PACK_PUBLISHER_ACCOUNT", publisher_id)
        headers = {"X-API-Key": buyer["api_key"]}
        product, cap = billing.PACK_IDS
        body = {"product_id": product, "capability_id": cap, "input": {"prompt": "Say OK."},
                "max_price_usd": 0.00006}
        path = "/ai-market/v2/invoke"
        def eligible():
            result = client.get("/ai-market/v2/search", params={"intent": cap}).json()
            return next(m["credits_eligible"] for m in result["matches"] if m["capability_id"] == cap)

        assert not eligible()
        assert client.post(path, headers=headers, json=body).status_code == 402
        ledger._conn.execute("UPDATE credit_accounts SET publisher_payout_wallet = ? WHERE account_id = ?",
                             (SELLER.lower(), publisher_id))
        ledger._conn.commit()
        assert eligible()
        assert client.get("/ai-market/v2/account", headers=headers).json()["base_available_usd"] == 0
        refused = client.post(path, headers=headers, json=body)
        assert refused.status_code == 402
        assert refused.json()["credit_backing"] == "base_usdc"
        assert refused.json()["balance"] == 0 and refused.json()["needed"] == 0.00006
        assert "complete" not in calls
        ledger.deposit(buyer_id, 6, reference="funded-on-base", base_usdc=True)

        keyed = {**headers, "Idempotency-Key": "pack-base-credit-test"}
        response = client.post(path, headers=keyed, json=body)
        assert response.status_code == 200, response.text
        doc = response.json()
        assert doc["price_usd"] == 0.00006
        receipt = doc["receipt"]["publisher_settlement"]
        signer = client.get("/.well-known/ai-market.json").json()["signer_public_key"]
        assert Signer.verify_object_signature(receipt, signer)
        assert receipt["receipt_id"] == doc["receipt"]["nonce"]
        assert receipt["payout_wallet"] == SELLER.lower()
        assert receipt["charged_usdc"] == receipt["publisher_usdc"] == receipt["cash_backed_usdc"] == "0.000060"
        assert client.post(path, headers=keyed, json=body).json() == doc
        assert calls.count("complete") == 1
        assert ledger.balance(buyer_id) == 0.01 and ledger.balance(publisher_id) == 0.00006
        entries = [e for e in ledger.recent(publisher_id) if e["receipt_id"] == receipt["receipt_id"]]
        assert {(e["kind"], e["amount_usd"]) for e in entries} == {
            ("payout", 0.00006), ("publisher_cash_accrual", 0.00006)}

        # Existing balance grants are not cash backing. An independent debit
        # can use the backing after the hold; the pack then releases its hold.
        ledger.deposit(buyer_id, 6, reference="another-base-deposit", base_usdc=True)
        lost_backing = True
        assert client.post(path, headers=headers, json=body).status_code == 409
        assert ledger.balance(buyer_id) == 0.00906
        assert ledger.account(buyer_id)["held_usd"] == 0
        assert ledger.balance(publisher_id) == 0.00006


def _paid_app(monkeypatch, tmp_path, quote, *, tape=None):
    monkeypatch.setenv("AIMARKET_CREDITS_ENABLED", "1")
    db = SQLiteBackend(tmp_path / "hub.db")
    Migrations(db).apply()
    ledger = credits.CreditsLedger(db)
    signer = Signer(tmp_path / "signer")

    async def relay(_signer, action, body):
        if action == "quote":
            return dict(quote)
        return {"choices": [{"message": {"content": "ok " * 200}}], "usage": {"prompt_tokens": 5, "completion_tokens": 200}}

    monkeypatch.setattr(billing, "relay", relay)
    router = APIRouter(prefix="/ai-market/v2")
    billing.register(router, ledger, signer, hub_url="https://hub.example", check_rate=lambda _: True, db=tape,
                     caller_class=lambda label, _request: "ext" if label.startswith("account:") else "")
    app = FastAPI()
    app.add_middleware(InvokeIdempotency, conn=db)
    app.include_router(router)
    return db, ledger, app


class _Tape:
    def __init__(self):
        self.rows = []

    def record_invocation(self, stat):
        self.rows.append(stat)


def test_paid_chat_credits_the_provider_wallet_and_writes_the_tape(monkeypatch, tmp_path):
    from eth_account import Account
    from eth_account.messages import encode_defunct

    wallet = Account.create()
    tape = _Tape()
    quote = {"provider": "p" + "cd" * 10, "model": "qwen", "max_tokens": 400, "rate_micro_usd": 111_111,
             "provider_rate_micro_usd": 100_000, "wallet": wallet.address}
    db, ledger, app = _paid_app(monkeypatch, tmp_path, quote, tape=tape)
    buyer = ledger.create_account(grant_usd=0.01)
    with TestClient(app) as client:
        url = "/ai-market/v2" + billing.PATH
        for n in range(2):
            response = client.post(url, headers={"X-API-Key": buyer["api_key"], "Idempotency-Key": f"k{n}"},
                                   json={"model": "qwen"})
            assert response.status_code == 200, response.text
        receipt = response.json()["dynamis_billing"]
        # 200 tokens: buyer 200 * 0.111111 / 1e6 -> 3 units ($0.00003), provider 200 * 0.1 / 1e6 -> 2 units.
        assert receipt["charged_usd"] == 0.00003 and receipt["provider_usd"] == 0.00002
        assert receipt["provider_wallet"] == wallet.address.lower()
        account = billing.provider_account(ledger, wallet.address, create=False)
        assert account and ledger.earnings(account) == 0.00004
        assert billing.provider_account(ledger, wallet.address) == account  # one account per wallet
        assert [(r.capability_id, r.outcome, r.price_usd) for r in tape.rows] == [
            ("dynamis.chat@v1", "ok", 0.00003)] * 2
        # The buyer is named like any credit call, so an outside buyer is not counted as the operator's own traffic.
        assert {(r.consumer_hub, r.caller_class) for r in tape.rows} == {("account:" + buyer["account_id"], "ext")}
        stats = client.get("/ai-market/v2/dynamis/stats").json()
        assert stats["paid_calls"] == 2 and stats["buyers_paid_usd"] == 0.00006
        assert stats["providers_credited_usd"] == 0.00004 and stats["providers_with_earnings"] == 1

        # The wallet's owner gets the account key with a signature; a stranger's signature and a replay do not.
        offered = client.get("/ai-market/v2" + billing.PROVIDER_KEY_PATH + "/message",
                             params={"wallet": wallet.address}).json()
        now, message = offered["issued_at"], offered["message"]
        assert message == billing.provider_key_message("https://hub.example", wallet.address, now)
        signed = Account.sign_message(encode_defunct(text=message), wallet.key).signature.hex()
        stranger = Account.sign_message(encode_defunct(text=message), Account.create().key).signature.hex()
        key_url = "/ai-market/v2" + billing.PROVIDER_KEY_PATH
        body = {"wallet": wallet.address, "issued_at": now}
        assert client.post(key_url, json={**body, "signature": stranger}).status_code == 403
        assert client.post(key_url, json={**body, "issued_at": now - 4000, "signature": signed}).status_code == 400
        issued = client.post(key_url, json={**body, "signature": signed})
        assert issued.status_code == 200, issued.text
        assert issued.json()["account_id"] == account and issued.json()["earned_usd"] == 0.00004
        assert ledger.resolve(issued.json()["api_key"]) == account
        assert client.post(key_url, json={**body, "signature": signed}).status_code == 409
        assert ledger.publisher_wallet(account) == wallet.address.lower()
    db.close()


def test_paid_chat_without_a_provider_tariff_pays_nobody_and_tapes_failures(monkeypatch, tmp_path):
    tape = _Tape()
    quote = {"provider": "p" + "ef" * 10, "model": "qwen", "max_tokens": 400, "rate_micro_usd": 111_111,
             "wallet": "0x" + "1" * 40}
    db, ledger, app = _paid_app(monkeypatch, tmp_path, quote, tape=tape)
    buyer = ledger.create_account(grant_usd=0.01)
    with TestClient(app) as client:
        url = "/ai-market/v2" + billing.PATH
        ok = client.post(url, headers={"X-API-Key": buyer["api_key"]}, json={"model": "qwen"})
        assert ok.status_code == 200 and "provider_usd" not in ok.json()["dynamis_billing"]
        assert billing.provider_account(ledger, "0x" + "1" * 40, create=False) == ""

        async def broken(_signer, action, body):
            if action == "quote":
                return dict(quote)
            raise billing.HTTPException(502, "down")

        monkeypatch.setattr(billing, "relay", broken)
        assert client.post(url, headers={"X-API-Key": buyer["api_key"]}, json={"model": "qwen"}).status_code == 502
        assert [r.outcome for r in tape.rows] == ["ok", "fail"]
        assert ledger.account(buyer["account_id"])["held_usd"] == 0
    db.close()


def test_a_store_model_pays_its_publisher_royalty_with_the_provider(monkeypatch, tmp_path):
    provider_wallet, publisher_wallet = "0x" + "2" * 40, "0x" + "3" * 40
    quote = {"provider": "p" + "aa" * 10, "model": "ours", "max_tokens": 400, "rate_micro_usd": 166_667,
             "provider_rate_micro_usd": 100_000, "wallet": provider_wallet,
             "publisher_rate_micro_usd": 50_000, "publisher_wallet": publisher_wallet}
    db, ledger, app = _paid_app(monkeypatch, tmp_path, quote)
    buyer = ledger.create_account(grant_usd=0.01)
    with TestClient(app) as client:
        url = "/ai-market/v2" + billing.PATH
        receipt = client.post(url, headers={"X-API-Key": buyer["api_key"]}, json={"model": "ours"}).json()["dynamis_billing"]
        # 200 tokens: buyer 4 units, provider 2, publisher 1, the rest is the fee.
        assert (receipt["charged_usd"], receipt["provider_usd"], receipt["publisher_usd"]) == (0.00004, 0.00002, 0.00001)
        assert ledger.earnings(billing.provider_account(ledger, provider_wallet, create=False)) == 0.00002
        assert ledger.earnings(billing.provider_account(ledger, publisher_wallet, create=False)) == 0.00001
        # One wallet in both roles gets one combined credit.
        monkeypatch.setattr(billing, "relay", _relay_for({**quote, "publisher_wallet": provider_wallet}))
        client.post(url, headers={"X-API-Key": buyer["api_key"]}, json={"model": "ours"})
        assert ledger.earnings(billing.provider_account(ledger, provider_wallet, create=False)) == 0.00005
    db.close()


def _relay_for(quote):
    async def relay(_signer, action, body):
        if action == "quote":
            return dict(quote)
        return {"choices": [{"message": {"content": "ok " * 200}}], "usage": {"prompt_tokens": 5, "completion_tokens": 200}}
    return relay


def test_market_pack_quotes_any_market_provider_and_credits_shares_once(monkeypatch, tmp_path):
    import asyncio

    monkeypatch.setenv("AIMARKET_DYNAMIS_PACK_PROVIDER", billing.MARKET)
    monkeypatch.setenv("AIMARKET_X402_PAY_TO", OPERATOR)
    seller = billing.pack_provider()
    assert seller == (billing.MARKET, OPERATOR)
    listing = billing.pack_listing(seller[1], market=True)
    assert listing.payout_address == OPERATOR and "model" in listing.input_schema["properties"]
    provider_wallet, publisher_wallet = "0x" + "4" * 40, "0x" + "5" * 40
    sent = {}

    async def relay(_signer, action, payload):
        sent[action] = payload
        return {"provider": "p" + "12" * 10, "model": "m1", "max_tokens": billing.PACK_TOKENS,
                "rate_micro_usd": 111_111, "provider_rate_micro_usd": 66_666, "wallet": provider_wallet,
                "publisher_rate_micro_usd": 33_333, "publisher_wallet": publisher_wallet,
                "max_rate_micro_usd": payload.get("max_rate_micro_usd")}

    monkeypatch.setattr(billing, "relay", relay)
    body, quote = asyncio.new_event_loop().run_until_complete(
        billing.prepare_pack(None, listing, {"prompt": "hi", "model": "m1"}))
    assert "provider" not in sent["quote"] and sent["quote"]["max_rate_micro_usd"] == billing.PACK_MAX_RATE
    assert body["model"] == "m1"
    with pytest.raises(billing.HTTPException):
        asyncio.new_event_loop().run_until_complete(billing.prepare_pack(None, listing, {"prompt": "hi", "x": 1}))

    monkeypatch.setenv("AIMARKET_CREDITS_ENABLED", "1")
    db = SQLiteBackend(tmp_path / "hub.db")
    Migrations(db).apply()
    ledger = credits.CreditsLedger(db)
    paid = {"ok": True, "tx_hash": "0x" + "ab" * 32}
    assert billing.credit_market_pack(ledger, quote, None) == {}
    fields = billing.credit_market_pack(ledger, quote, paid)
    assert (fields["provider_usd"], fields["publisher_usd"]) == (0.00003, 0.00001)  # of 6 units; 2 stay as the fee
    again = billing.credit_market_pack(ledger, quote, paid)
    assert again["receipt_id"] == fields["receipt_id"]
    provider = billing.provider_account(ledger, provider_wallet, create=False)
    assert ledger.earnings(provider) == 0.00003  # one credit per payment
    assert ledger.account(provider)["balance_usd"] == 0.00003
    db.close()


def test_a_provider_cannot_bill_more_tokens_than_its_text_holds():
    assert billing.billable_tokens([{"message": {"content": "hi"}}]) == 20
    assert billing.billable_tokens([{"message": {"content": "", "reasoning_content": "x" * 50}}]) == 116
    assert billing.billable_tokens([{"message": None}, "junk"]) == 16


def test_a_pinned_relay_answer_must_carry_its_hybrid_signature(monkeypatch, tmp_path):
    from aimarket_hub.signing import Signer

    monkeypatch.setenv("AIMARKET_PQC", "1")
    relay_signer = Signer(tmp_path / "relay")
    quote = {"provider": "p" + "ab" * 10, "wallet": "0x" + "1" * 40, "rate_micro_usd": 5}
    answer = {"choices": [{"message": {"content": "hi"}}], "dynamis_quote": quote}
    signed = {**answer, "relay_signature": relay_signer.sign_object(answer)}
    assert "pq_value" in signed["relay_signature"]
    # Unpinned: taken as before, signature fields dropped.
    assert billing.verified_relay_answer(dict(signed), quote) == {"choices": answer["choices"]}
    monkeypatch.setenv("AIMARKET_DYNAMIS_RELAY_PUBKEY", relay_signer.public_key_b64)
    monkeypatch.setenv("AIMARKET_DYNAMIS_RELAY_PQ_PUBKEY", signed["relay_signature"]["pq_public_key"])
    assert billing.verified_relay_answer(dict(signed), quote) == {"choices": answer["choices"]}
    with pytest.raises(billing.HTTPException):  # another wallet in the quote the hub sent
        billing.verified_relay_answer(dict(signed), {**quote, "wallet": "0x" + "2" * 40})
    tampered = {**signed, "dynamis_quote": {**quote, "wallet": "0x" + "9" * 40}}
    with pytest.raises(billing.HTTPException):
        billing.verified_relay_answer(tampered, None)
    no_pq = {**signed, "relay_signature": {k: v for k, v in signed["relay_signature"].items() if not k.startswith("pq_")}}
    with pytest.raises(billing.HTTPException):
        billing.verified_relay_answer(no_pq, None)
    with pytest.raises(billing.HTTPException):
        billing.verified_relay_answer(answer, None)
