"""Use the Base relayer to fund a ModelMarket credit account."""
from __future__ import annotations

import json
import os
import time
from decimal import Decimal, InvalidOperation, ROUND_CEILING

import httpx

from aimarket_hub import credits, native_price, pipeline_payments, settle, topup, x402
from aimarket_hub.pipeline_relay import PipelineRelay, RelayPending

PROTOCOL = "base-usdc-sponsored-topup/1"
MAX_FEE_MC = 100  # 0.00100 USDC per funded invoice.
QUOTE_PATH = "/ai-market/v2/account/topup/sponsored"
REDEEM_PATH = "/ai-market/v2/topups/{nonce}/sponsored"
GAS_PRICE_ORACLE = "0x420000000000000000000000000000000000000F"
BASE_USDC_DOMAIN = {"name": "USD Coin", "version": "2"}


def enabled() -> bool:
    profile = x402.asset_profile() or {}
    return (os.getenv("AIMARKET_SPONSORED_TOPUP_ENABLED") == "1"
            and os.getenv("AIMARKET_PIPELINE_RELAY_ENABLED") == "1"
            and topup.enabled()
            and credits.is_base_usdc(x402.chain_id(), str(profile.get("address") or ""),
                                     int(profile.get("decimals") or 0)))


def well_known() -> dict:
    return {"enabled": enabled(), "protocol": PROTOCOL, "quote": QUOTE_PATH, "redeem": REDEEM_PATH,
            "max_fee_usdc": "0.00100", "fee_basis": "min(actual_network_fee, signed_fee_cap)"}


def _step(q: topup.Quote) -> dict:
    return {"node": {"id": "topup"}, "invoice": {"nonce": q.nonce, "expires_at": q.expires_at},
            "terms": {"chain_id": q.chain_id, "decimals": 6, "fee_units": 0,
                      "token_contract": q.token_contract, "pay_to": q.pay_to, "offer_to": q.pay_to,
                      "amount_units": q.amount_units, "eip712_name": BASE_USDC_DOMAIN["name"],
                      "eip712_version": BASE_USDC_DOMAIN["version"]}}


def _run_id(nonce: str) -> str:
    return f"credit-topup:{nonce}"


def quote(*, store: topup.TopupStore, signer, account_id: str, amount_usd, payer: str,
          max_fee_usdc, hub_url: str) -> dict:
    if not enabled():
        raise topup.TopupError(503, "sponsorship_unavailable", "sponsored Base USDC top-ups are disabled")
    if not settle.is_address(payer):
        raise topup.TopupError(400, "payer_invalid", "provide the payer's Base wallet address")
    try:
        fee = Decimal(str(max_fee_usdc))
        if not fee.is_finite() or not Decimal("0.00001") <= fee <= Decimal("0.00100"):
            raise ValueError
        fee_mc = fee * credits.MILLICENTS_PER_DOLLAR
        if fee_mc != int(fee_mc):
            raise ValueError
    except (InvalidOperation, ValueError):
        raise topup.TopupError(400, "fee_cap_invalid",
                               "max_fee_usdc must be 0.00001–0.00100 in steps of 0.00001") from None
    relay = PipelineRelay(store._conn)
    if not relay.describe([{"terms": {"chain_id": 8453, "token_contract": x402.asset_profile()["address"],
                                      "fee_units": 0, "decimals": 6}}])["enabled"]:
        raise topup.TopupError(503, "sponsorship_unavailable", "sponsor gas budget is unavailable", retryable=True)
    q, _, _ = topup.quote(store=store, account_id=account_id, amount_usd=amount_usd, hub_url=hub_url,
                          sponsor_payer=payer, sponsor_max_fee_mc=int(fee_mc))
    payload = {"protocol": PROTOCOL, "account_id": account_id, "nonce": q.nonce,
               "net_min_usdc": f"{topup.cents(amount_usd) / 100:.2f}",
               "max_fee_usdc": f"{fee_mc / credits.MILLICENTS_PER_DOLLAR:.5f}",
               "gross_usdc": f"{Decimal(q.amount_units) / 10**6:.6f}",
               "gas_payer": relay.signer.address.lower(), "redeem_path": REDEEM_PATH.format(nonce=q.nonce),
               "authorization": pipeline_payments.authorization_data(_step(q), q.sponsor_payer)}
    return {**payload, "signature": signer.sign_object(payload)}


async def submit(relay: PipelineRelay, q: topup.Quote, signature: str) -> str:
    state = {"run_id": _run_id(q.nonce), "wallet": q.sponsor_payer}
    step = {**_step(q), "relay_authorization": signature}
    try:
        payment = relay.cached(state, step)
        if payment is None:
            if not enabled():
                raise topup.TopupError(503, "sponsorship_unavailable", "new sponsorships are disabled")
            payment = await relay.payment(state, step)
    except RelayPending as exc:
        raise topup.TopupError(409, "sponsored_topup_pending", str(exc), retryable=True) from None
    except ValueError as exc:
        raise topup.TopupError(400, "authorization_refused", str(exc)) from None
    if time.time() < q.expires_at:
        try:
            await pipeline_payments.broadcast(payment["raw"], payment["tx_hash"])
        except (settle.PaymentError, httpx.HTTPError, TimeoutError, ValueError):
            # A lost response and an already accepted transaction both go to chain verification.
            pass
    return payment["tx_hash"]


def _receipt_cost(url: str, tx_hash: str, gas_payer: str, block_number: int) -> dict:
    def rpc(method, params):
        return settle._rpc(url, method, params, 8.0)

    if int(rpc("eth_chainId", []), 16) != 8453:
        raise ValueError("RPC chain mismatch")
    if int(rpc("eth_blockNumber", []), 16) < block_number + native_price.BASE_READ_LAG_BLOCKS:
        raise ValueError("wait for the Base block to be readable by both providers")
    receipt = rpc("eth_getTransactionReceipt", [tx_hash])
    number = hex(block_number)
    block = rpc("eth_getBlockByNumber", [number, False])
    block_hash = block["hash"].lower()
    if (str(receipt["from"]).lower() != gas_payer or receipt["blockHash"].lower() != block_hash
            or receipt["transactionHash"].lower() != tx_hash or int(receipt["status"], 16) != 1
            or int(receipt["blockNumber"], 16) != block_number):
        raise ValueError("sponsor receipt differs from the verified payment")
    gas_used = int(receipt["gasUsed"], 16)
    l2_wei = gas_used * int(receipt["effectiveGasPrice"], 16)
    l1_wei = int(receipt["l1Fee"], 16)

    def call(address, data):
        return rpc("eth_call", [{"to": address, "data": data}, number])

    operator_wei = native_price._words(call(GAS_PRICE_ORACLE, f"0x275aedd2{gas_used:064x}"), 1)[0]
    stamp = int(block["timestamp"], 16)
    if native_price._words(call(native_price.ETH_USD, "0x313ce567"), 1)[0] != 8:
        raise ValueError("unexpected ETH/USD oracle decimals")
    round_id, price, started, updated = native_price._round(call(native_price.ETH_USD, "0xfeaf968c"))
    if price <= 0 or not 0 < started <= updated <= stamp or stamp - updated > native_price.MAX_AGE_S:
        raise ValueError("ETH/USD oracle price is invalid, stale or from the future")
    return {"block_number": block_number, "block_hash": block_hash, "gas_used": gas_used,
            "l2_fee_wei": str(l2_wei), "l1_fee_wei": str(l1_wei), "operator_fee_wei": str(operator_wei),
            "total_fee_wei": str(l2_wei + l1_wei + operator_wei), "eth_usd": str(Decimal(price) / 10**8),
            "oracle": native_price.ETH_USD, "oracle_round": str(round_id), "oracle_updated_at": updated}


def _prepared(conn, nonce: str) -> dict:
    row = conn.execute("SELECT payment_json FROM pipeline_relay_payments WHERE run_id = ? AND step_id = ?",
                       (_run_id(nonce), "topup")).fetchone()
    return json.loads(row["payment_json"]) if row else {}


def prepared_hash(conn, nonce: str) -> str:
    return _prepared(conn, nonce).get("tx_hash", "")


def settle_fee(conn, q: topup.Quote, verified: dict) -> dict:
    tx_hash = verified["tx_hash"]
    payment = _prepared(conn, q.nonce)
    if payment.get("tx_hash") != tx_hash:
        # The payer can also recover an authorization confirmed through a different sender.
        return {"gas_payer": None, "fee_mc": 0, "charged_fee_usdc": "0.00000"}
    gas_payer = payment["gas_payer"]
    try:
        primary = os.getenv("AIMARKET_PIPELINE_RELAY_RPC", "https://mainnet.base.org")
        secondary = native_price.check_rpc(primary, os.getenv("AIMARKET_PIPELINE_RELAY_PRICE_RPC"))
        cost = _receipt_cost(primary, tx_hash, gas_payer, verified["block_number"])
        if cost != _receipt_cost(secondary, tx_hash, gas_payer, verified["block_number"]):
            raise ValueError("independent fee observations differ")
    except (settle.PaymentError, httpx.HTTPError, TimeoutError, KeyError, TypeError, ValueError):
        raise topup.TopupError(409, "sponsor_fee_pending", "waiting for matching Base receipt and oracle data",
                               tx_hash=tx_hash, retryable=True) from None
    fee_usd = Decimal(cost["total_fee_wei"]) * Decimal(cost["eth_usd"]) / 10**18
    fee_mc = min(q.sponsor_max_fee_mc, int((fee_usd * credits.MILLICENTS_PER_DOLLAR)
                                         .to_integral_value(rounding=ROUND_CEILING)))
    return {**cost, "gas_payer": gas_payer, "actual_fee_usd": str(fee_usd), "fee_mc": fee_mc,
            "charged_fee_usdc": f"{Decimal(fee_mc) / credits.MILLICENTS_PER_DOLLAR:.5f}"}


def receipt(q: topup.Quote, signer) -> dict:
    payload = {"protocol": PROTOCOL, "receipt_id": q.reference, "account_id": q.account_id, "nonce": q.nonce,
               "tx_hash": q.tx_hash, "payer": q.payer, "pay_to": q.pay_to, "chain_id": q.chain_id,
               "asset": q.token_contract, "gross_units": str(q.paid_units), "credited_mc": q.credited_mc,
               "max_fee_mc": q.sponsor_max_fee_mc, "sponsor": json.loads(q.sponsor_settlement)}
    return {**payload, "signature": signer.sign_object(payload)}
