"""Money-path regressions from the reading of 25 December 2026: channels, mandates, settlement, factory wallet."""

from __future__ import annotations

import json
import stat
import time

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from aimarket_hub import credits, mandates, verified_settlement as vs_mod
from aimarket_hub.db_backend import SQLiteBackend
from aimarket_hub.hub_routes import dynamis_billing as billing
from aimarket_hub.migrations import Migrations
from aimarket_hub.signing import Signer
from tests._mandate_kit import hub, issue, key, owner_link_payload, setup_mandate
from tests.test_verified_settlement import (  # noqa: F401
    VERIFY, _build, _channel_state, _invoke, _MetisScript, _open_channel,
)
from tests.test_x402_bridge import (  # noqa: F401
    _buy, _buyer, _observed_hub, _payments, _Shop, _v2_402, bridge_env,
)


def _lock(conn, account_id: str) -> None:
    """The row POST /mandates/owners writes for an owner who turned require_mandate on."""
    conn.execute("INSERT INTO mandate_owners (did, account_id, require_mandate) VALUES (?, ?, 1)",
                 (key(1).did, account_id))
    conn.commit()


# ── require_mandate holds at every door that spends the balance ─────────────────


def test_a_bare_key_cannot_buy_dynamis_chat_from_a_mandate_only_account(monkeypatch, tmp_path):
    monkeypatch.setenv("AIMARKET_CREDITS_ENABLED", "1")
    db = SQLiteBackend(tmp_path / "hub.db")
    Migrations(db).apply()
    ledger = credits.CreditsLedger(db)
    account = ledger.create_account(grant_usd=1.0)
    asked = []

    async def relay(_signer, action, body):
        asked.append(action)
        if action == "quote":
            return {"provider": "p123", "model": "test", "max_tokens": 240, "rate_micro_usd": 111_111}
        return {"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 3, "completion_tokens": 10}}

    monkeypatch.setattr(billing, "relay", relay)
    router = APIRouter(prefix="/ai-market/v2")
    billing.register(router, ledger, Signer(tmp_path / "signer"), hub_url="https://hub.example",
                     check_rate=lambda _: True)
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        url, headers = "/ai-market/v2" + billing.PATH, {"X-API-Key": account["api_key"]}
        assert client.post(url, headers=headers, json={"model": "test"}).status_code == 200
        before, calls = ledger.balance(account["account_id"]), len(asked)
        _lock(db, account["account_id"])
        refused = client.post(url, headers=headers, json={"model": "test"})
        assert refused.status_code == 402, refused.text
        assert refused.json()["error"]["code"] == "mandate_required"
        assert len(asked) == calls                       # refused before the relay is asked anything
        assert ledger.balance(account["account_id"]) == before
    db.close()


def test_a_bare_key_cannot_buy_an_observed_route_from_a_mandate_only_account(tmp_path, monkeypatch, bridge_env):  # noqa: F811
    shop = _Shop((402, None, _v2_402()))
    client, db = _observed_hub(tmp_path, monkeypatch, shop)
    api_key, account = _buyer()
    _lock(db._conn, account)
    refused = _buy(client, api_key)
    assert refused.status_code == 402, refused.text
    assert refused.json()["error"] == "mandate_required"
    assert shop.calls == [] and _payments(db) == []
    assert credits.ledger().balance(account) == pytest.approx(1.0)


# ── a verdict that arrives after the escrow authorization died ─────────────────


def test_a_released_escrow_verdict_still_closes_after_a_crash(tmp_path, monkeypatch):
    """The first attempt gave the buyer's hold back (the authorization had expired) and died before
    writing the outcome. Every replay then tried to CAPTURE the released hold and gave up, so the
    settlement stayed 'finalizing' for ever and the buyer never got the signed outcome."""
    monkeypatch.setattr(vs_mod.VerifiedSettlementService, "_escrow_uncollectable",
                        staticmethod(lambda receipt_id: True))

    app, db = _build(tmp_path, monkeypatch, _MetisScript([("judged", True, 0.95)]))
    with TestClient(app) as client:
        channel_id, secret = _open_channel(client)
        real = vs_mod.VerifiedSettlementService._withdraw_escrow_authorization
        crashed = []

        def once(receipt_id):
            if not crashed:
                crashed.append(receipt_id)
                raise RuntimeError("the process died after the release")
            return real(receipt_id)

        monkeypatch.setattr(vs_mod.VerifiedSettlementService, "_withdraw_escrow_authorization", staticmethod(once))
        _invoke(client, channel_id, secret, verify={**VERIFY, "wait": False})
        deadline = time.time() + 5
        while not crashed and time.time() < deadline:
            time.sleep(0.02)
        assert crashed
        service = vs_mod.VerifiedSettlementService(db, Signer(tmp_path / "replay-key"))
        assert service._row(crashed[0])["status"] == "finalizing"
        assert service._settle_final(crashed[0]) is True
        row = service._row(crashed[0])
        assert row["status"] == "refunded"
        assert json.loads(row["envelope_json"])["refunded"] is True
        state = _channel_state(client, channel_id=channel_id)
        assert state["used_usd"] == pytest.approx(0.0)


# ── mandates ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("raw", [
    b'{"digest": "sha256-x", "by": "did:key:z", "t": 1e999, "n": "aaaaaaaaaaaaaaaaaaaa", "s": "AA"}',
    b"[" * 15_000,
], ids=["infinite-time", "deep-nesting"])
def test_a_malformed_signed_body_is_refused_not_a_server_error(monkeypatch, tmp_path, raw):
    with hub(monkeypatch, tmp_path) as (client, db):
        m = setup_mandate(client, db)
        raw = raw.replace(b"sha256-x", m["digest"].encode())
        with TestClient(client.app_ref, base_url="https://hub.test", raise_server_exceptions=False) as quiet:
            r = quiet.post("/ai-market/v2/mandates/revoke", content=raw)
        assert r.status_code == 400, r.text
        assert r.json()["error"] == "mandate_malformed"


def test_a_reservation_that_fails_halfway_leaves_no_hold_behind(monkeypatch, tmp_path):
    """Two mandates in the chain, and the second hold row does not write. The counters go back, so the
    first row must not stay: the sweep would release it later and take the same amount off twice."""
    with hub(monkeypatch, tmp_path) as (client, db):
        m = setup_mandate(client, db)
        helper = key(3)
        r = client.post("/ai-market/v2/mandates", json=issue(m["agent"], helper.did, parent=m["digest"], days=20))
        assert r.status_code == 200, r.text
        store = mandates.MandateStore(db._conn, "https://hub.test")
        chain = store.chain(r.json()["digest"])
        store.reserve(chain, receipt_id="kept", amount_micro=5_000, product_id="p")
        spent = [store.usage(c.digest)["spent_today_usd"] for c in chain]

        conn, seen = db._conn, []

        class _Fails:
            def __getattr__(self, name):
                return getattr(conn, name)

            def execute(self, sql, params=()):
                if sql.startswith("INSERT INTO mandate_holds"):
                    seen.append(params)
                    if len(seen) == 2:
                        raise RuntimeError("disk I/O error")
                return conn.execute(sql, params)

        store._conn = _Fails()
        with pytest.raises(RuntimeError):
            store.reserve(chain, receipt_id="broken", amount_micro=7_000, product_id="p")
        store._conn = conn
        assert conn.execute("SELECT COUNT(*) AS n FROM mandate_holds WHERE receipt_id = 'broken'").fetchone()["n"] == 0
        store.release("broken")
        assert [store.usage(c.digest)["spent_today_usd"] for c in chain] == spent


def test_a_debit_cannot_reuse_the_receipt_of_a_hold(tmp_path):
    from aimarket_hub.channels import ChannelLedger

    book = ChannelLedger(db_path=str(tmp_path / "channels.db"))
    opened = book.open(10.0, wallet="0xAlice")["channel"]
    cid, secret = opened["channel_id"], opened["channel_secret"]
    assert book.hold(cid, 1.0, "r-1", secret=secret).get("ok")
    assert "replay" in book.debit(cid, 1.0, receipt_id="r-1", secret=secret)["error"]
    assert book.capture_hold("r-1").get("ok")
    assert "replay" in book.debit(cid, 1.0, receipt_id="r-1", secret=secret)["error"]


# ── the factory wallet against a real channel ledger ──────────────────────────


def test_the_factory_wallet_can_spend_and_close_the_channel_it_opened(tmp_path, monkeypatch):
    """It dropped the channel secret the hub returns once, so the hub refused every purchase and the
    close, and the deposit stayed in a channel nobody could use."""
    import httpx

    from aimarket_hub.factory_wallet import FactoryWallet

    monkeypatch.setenv("AIFACTORY_CRYPTO_ENABLED", "1")
    monkeypatch.setenv("AIMARKET_PAYMENT_RECIPIENT", "0x" + "ab" * 20)
    app, _db = _build(tmp_path, monkeypatch, _MetisScript([]))
    with TestClient(app) as client:
        sent = []

        def post(url, *, json=None, headers=None, timeout=None):
            sent.append(json)
            return client.post(url.removeprefix("http://hub"), json=json, headers=headers)

        monkeypatch.setattr(httpx, "post", post)
        path = tmp_path / "wallet.json"
        wallet = FactoryWallet(path)
        opened = wallet.top_up(5.0, "0x" + "cd" * 32, hub_url="http://hub", payer_signature="0xsigned")
        assert opened["success"], opened
        assert sent[0]["payer_signature"] == "0xsigned"
        assert stat.S_IMODE(path.stat().st_mode) == 0o600      # it now holds a spending credential
        assert "secret" not in json.dumps(wallet.report())

        wallet = FactoryWallet(path)                              # the secret survives a restart
        from tests.test_verified_settlement import CAP

        bought = wallet.purchase_data(CAP["product_id"], CAP["capability_id"], {"text": "paid"}, 0.40,
                                       hub_url="http://hub")
        assert bought["success"], bought
        closed = wallet.settle_channel(hub_url="http://hub")
        assert closed["success"], closed
        assert closed["refund_owed_usd"] == pytest.approx(5.0 - bought["spent_usd"])
        assert FactoryWallet(path)._balance.channel_secret == ""


def test_the_factory_wallet_reports_what_the_hub_refused(tmp_path, monkeypatch):
    import httpx

    from aimarket_hub.factory_wallet import FactoryWallet

    monkeypatch.setenv("AIFACTORY_CRYPTO_ENABLED", "1")
    monkeypatch.setenv("AIMARKET_PAYMENT_RECIPIENT", "0x" + "ab" * 20)
    monkeypatch.setattr(httpx, "post", lambda url, **kw: httpx.Response(
        400, json={"error": "missing or invalid payer proof", "challenge": "sign me"},
        request=httpx.Request("POST", url)))
    out = FactoryWallet(tmp_path / "w.json").top_up(5.0, "0x" + "cd" * 32, hub_url="http://hub")
    assert out == {"success": False, "error": "missing or invalid payer proof", "challenge": "sign me"}
