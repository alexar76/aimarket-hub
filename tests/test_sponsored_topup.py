"""ModelMarket account binding, fee cap and single-credit recovery."""
import json

import pytest
from eth_account import Account
from eth_account.messages import encode_typed_data

from aimarket_hub import pipeline_payments, sponsored_topup
from aimarket_hub.signing import Signer
from tests.test_topup import PAYER, PAY_TO, _account, _redeem, chain, funded_account, hub, on, tx


@pytest.mark.parametrize(("fee_wei", "charged", "balance_mc"), [
    (511_000_000_000, "0.00074", 10026),
    (900_000_000_000, "0.00100", 10000),
    (None, "0.00000", 10100),
])
def test_credits_one_sponsored_payment(monkeypatch, tmp_path, on, chain, fee_wei, charged, balance_mc):
    wallet = Account.create()
    sponsor = Account.create()
    monkeypatch.setenv("AIMARKET_SPONSORED_TOPUP_ENABLED", "1")
    monkeypatch.setenv("AIMARKET_TOPUP_MIN_USD", "0.01")

    calls = []

    def observation(url, tx_hash, gas_payer, block_number):
        calls.append(url)
        assert gas_payer == sponsor.address.lower()
        return {"total_fee_wei": str(fee_wei), "eth_usd": "1445"}

    monkeypatch.setattr(sponsored_topup, "_receipt_cost", observation)
    with hub(monkeypatch, tmp_path) as (client, db):
        monkeypatch.setenv("AIMARKET_PIPELINE_RELAY_ENABLED", "1")
        key_file = tmp_path / "relay"
        key_file.write_text(sponsor.key.hex())
        key_file.chmod(0o600)
        monkeypatch.setenv("AIMARKET_PIPELINE_RELAY_KEY_FILE", str(key_file))
        account, key = funded_account(client, db, 0)
        _, other = funded_account(client, db, 0)
        headers = {"X-API-Key": key}
        body = {"amount_usd": "0.10", "payer": wallet.address, "max_fee_usdc": "0.00100"}
        response = client.post(sponsored_topup.QUOTE_PATH, headers=headers, json=body)
        assert response.status_code == 200, response.text
        doc = response.json()
        manifest = client.get("/.well-known/ai-market.json").json()
        issuer = manifest["signer_public_key"]
        assert Signer.verify_object_signature(doc, issuer)
        assert doc["account_id"] == account
        assert doc["gross_usdc"] == "0.101000"
        q = sponsored_topup.topup.TopupStore(db._conn).get(doc["nonce"])
        sig = wallet.sign_message(encode_typed_data(full_message=doc["authorization"])).signature
        pipeline_payments.validate_authorization(sponsored_topup._step(q), wallet.address, "0x" + sig.hex())

        path = doc["redeem_path"]
        wrong_hash, right_hash = tx(1), tx(2)
        chain.pays(wrong_hash, q.nonce, 101000, PAYER)
        chain.pays(right_hash, q.nonce, 101000, wallet.address)
        verified = chain.verify

        def verify(**kwargs):
            return {**verified(**kwargs), "block_number": 100}

        monkeypatch.setattr(sponsored_topup.settle, "verify_transfer", verify)
        assert client.post(path, headers={"X-API-Key": other}, json={"tx_hash": right_hash}).status_code == 404
        assert _redeem(client, q.nonce, right_hash, key).json()["error"] == "sponsored_topup_pending"
        assert client.post(path, headers=headers, json={"tx_hash": wrong_hash}).status_code == 402
        assert _account(client, key)["balance_usd"] == 0
        if fee_wei is not None:
            db._conn.execute(
                "INSERT INTO pipeline_relay_payments (run_id, step_id, chain_id, payer, nonce, "
                "request_digest, payment_json, created_at) VALUES (?, 'topup', 8453, ?, 0, 'test', ?, 0)",
                (sponsored_topup._run_id(q.nonce), sponsor.address.lower(),
                 json.dumps({"tx_hash": right_hash, "gas_payer": sponsor.address.lower()})),
            )
            db._conn.commit()

        result = client.post(path, headers=headers, json={"tx_hash": right_hash})
        assert result.status_code == 200, result.text
        receipt = result.json()["receipt"]
        assert Signer.verify_object_signature(receipt, issuer)
        assert receipt["sponsor"]["charged_fee_usdc"] == charged
        assert receipt["credited_mc"] == balance_mc
        assert int(receipt["gross_units"]) == (receipt["credited_mc"] + receipt["sponsor"]["fee_mc"]) * 10
        assert bool(calls) is (fee_wei is not None)
        assert len(set(calls)) == len(calls)
        again = client.post(path, headers=headers, json={}).json()
        assert again["idempotent_replay"] and again["receipt"] == receipt
        assert _account(client, key)["balance_usd"] == balance_mc / 100000
        assert _account(client, key)["topped_up_usd"] == balance_mc / 100000
        assert db._conn.execute("SELECT COUNT(*) AS n FROM credit_ledger WHERE kind = 'topup'").fetchone()["n"] == 1
