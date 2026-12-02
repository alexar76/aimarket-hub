"""Recover a refund settled before original nonces were linked to refund records."""

import json
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from threading import Event

import pytest

from aimarket_hub import settle
from aimarket_hub.db_backend import create_backend
from aimarket_hub.migrations import Migrations
from tests._mandate_kit import PG_URL, _reset_postgres


def test_refunded_payment_stays_closed_after_legacy_claim_was_released(tmp_path):
    if PG_URL:
        _reset_postgres(PG_URL)
    conn = create_backend(database_url=PG_URL, db_path=tmp_path / "legacy.db")
    try:
        migrations = Migrations(conn)
        migrations.apply(target_version=77)
        tx, nonce, sibling = ("0x" + x * 64 for x in ("a", "2", "3"))
        step = {"node": {"id": "read"}, "tx_hash": tx, "invoice": {"nonce": nonce}}
        conn.execute("INSERT INTO studio_paid_runs(run_id, token_hash, state_json, updated_at, expires_at) "
                     "VALUES ('run', 'owner', ?, 0, 0)", (json.dumps({"steps": [step]}),))
        conn.execute("INSERT INTO pipeline_refunds(run_id, step_id, original_tx_hash, state_json, response_json, updated_at) "
                     "VALUES ('run', 'read', ?, ?, ?, 0)", (tx.upper(), '{"status":"refunded"}', '{"status":"refunded"}'))
        conn.commit()
        invoices = settle.InvoiceStore(conn)
        payment = dict(tx_hash=tx, pay_to="seller", payer="buyer", amount_usd=0.004, amount_atomic=4000,
                       asset="USDC", network="base")
        for n in (nonce, sibling):
            invoices.mint(nonce=n, capability_id="read", pay_to="seller", amount_units=4000, ttl_s=900)
        migrations.apply()
        store = settle.PaymentStore(conn)
        assert not store.claim_invoice(nonce=nonce, **payment)
        assert not store.claim(nonce=nonce, **payment)
        assert store.claim_invoice(nonce=sibling, **payment)
        assert store.release_stale_claims(now=time.time() + 1000) == 1
        assert not store.seen_nonce(sibling)
    finally:
        conn.close()


@pytest.mark.parametrize("with_invoice", [True, False])
def test_redemption_waits_for_in_progress_refund_approval(tmp_path, with_invoice):
    if PG_URL:
        _reset_postgres(PG_URL)
    conn = create_backend(database_url=PG_URL, db_path=tmp_path / "racing.db")
    try:
        Migrations(conn).apply()
        tx, nonce = "0x" + "a1" * 32, "0x" + "b2" * 32
        settle.InvoiceStore(conn).mint(nonce=nonce, capability_id="read", pay_to="seller", amount_units=4000, ttl_s=900)
        conn.execute("INSERT INTO pipeline_refunds(run_id, step_id, original_tx_hash, original_nonce, "
                     "redemption_blocked, state_json, updated_at) VALUES ('run','read',?,?,0,'{}',0)", (tx, nonce))
        conn.commit()
        started = Event()
        def claim():
            store = settle.PaymentStore(conn)
            started.set()
            return (store.claim_invoice if with_invoice else store.claim)(
                tx_hash=tx, nonce=nonce, pay_to="seller", payer="buyer", amount_usd=0.004,
                amount_atomic=4000, asset="USDC", network="base",
            )
        with ThreadPoolExecutor(max_workers=1) as pool, conn.get_connection() as approving:
            approving.execute("UPDATE settle_invoices SET consumed_at = consumed_at WHERE nonce = ?", (nonce,))
            approving.execute("UPDATE pipeline_refunds SET redemption_blocked = 1 WHERE original_tx_hash = ?", (tx,))
            future = pool.submit(claim)
            assert started.wait(timeout=3)
            try:
                with pytest.raises(TimeoutError):
                    future.result(timeout=0.1)
            finally:
                approving.commit()
            assert not future.result(timeout=3)
        assert not settle.PaymentStore(conn).seen_nonce(nonce)
    finally:
        conn.close()
