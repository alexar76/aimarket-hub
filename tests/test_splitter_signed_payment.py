"""With a market fee on, a buyer who paid exactly as the 402 said was refused (25 December 2026).

The 402 names the MarketSplitter and asks for a ``ReceiveWithAuthorization`` to it. A buyer who then
sent the usual x402 header, the signed authorization with the settle transaction, got "payment is
addressed to somebody else": the hub compared the signature with a ``TransferWithAuthorization`` to
the seller. The money had already reached the seller and the operator. A bare transaction hash was
accepted all along. A price whose fee rounds to nothing was refused in every form.
"""
from __future__ import annotations

import base64
import json
import time

import pytest

pytest.importorskip("eth_account")
from eth_account import Account  # noqa: E402

from aimarket_hub import settle  # noqa: E402
from tests.test_settle import OPERATOR, SELLER, SPLITTER, TRANSFER, TX, USDC, _hub, _invoke, _topic_addr  # noqa: E402

AUTH_USED = "0x98de503528ee59b575ef0c0a2576a82497bfc029a5685b209e9ec333479b10a5"
KEY = "0x" + "42" * 32                       # a test key, used nowhere else
WALLET = Account.from_key(KEY).address
OTHER = "0x" + "77" * 20
FEE = {"AIMARKET_MARKET_FEE_BPS": "250", "AIMARKET_MARKET_FEE_TO": OPERATOR,
       "AIMARKET_MARKET_SPLITTER": SPLITTER, "AIMARKET_X402_PAY_TO": OPERATOR}
RECEIVE, SEND = "ReceiveWithAuthorization", "TransferWithAuthorization"


def signed(*, to, nonce, value=20_000, kind=RECEIVE, tx=TX, sender=WALLET, valid_before=None):
    """An x402 header whose authorization a wallet library signed, not this hub's own digest code."""
    auth = {"from": sender, "to": to, "value": value, "validAfter": 0,
            "validBefore": valid_before or int(time.time()) + 600, "nonce": nonce}
    fields = [("from", "address"), ("to", "address"), ("value", "uint256"), ("validAfter", "uint256"),
              ("validBefore", "uint256"), ("nonce", "bytes32")]
    signature = Account.sign_typed_data(
        KEY, {"name": "USD Coin", "version": "2", "chainId": 8453, "verifyingContract": USDC},
        {kind: [{"name": n, "type": t} for n, t in fields]}, auth).signature.hex()
    body = {"x402Version": 1, "scheme": "exact", "network": "base",
            "payload": {"signature": "0x" + signature.removeprefix("0x"),
                        "authorization": {k: str(v) for k, v in auth.items()}}}
    if tx:
        body["txHash"] = tx
    return base64.b64encode(json.dumps(body).encode()).decode()


def chain(monkeypatch, nonce, legs, *, mined_ago=5):
    """One transaction: the authorization over ``nonce``, then ``legs`` as (from, to, units)."""
    logs = [{"address": USDC, "topics": [AUTH_USED, _topic_addr(WALLET), nonce], "data": "0x"}]
    logs += [{"address": USDC, "topics": [TRANSFER, _topic_addr(a), _topic_addr(b)], "data": hex(u)} for a, b, u in legs]
    answers = {"eth_chainId": hex(8453), "eth_blockNumber": hex(101),
               "eth_getBlockByNumber": {"timestamp": hex(int(time.time()) - mined_ago)},
               "eth_getTransactionReceipt": {"status": "0x1", "blockNumber": hex(100), "logs": logs}}

    class _Answer:
        def __init__(self, result):
            self.result = result

        def raise_for_status(self):
            return None

        def json(self):
            return {"result": self.result}

    monkeypatch.setattr("aimarket_hub.settle.httpx.post",
                        lambda url, json=None, timeout=None: _Answer(answers[json["method"]]))
    monkeypatch.setattr("aimarket_hub.settle.rpc_urls", lambda *args: ["http://rpc.invalid"])


SPLIT = [(WALLET, SPLITTER, 20_000), (SPLITTER, SELLER, 19_500), (SPLITTER, OPERATOR, 500)]


def test_the_signed_payment_through_the_splitter_buys_the_call(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path, **FEE) as client:
        quote = _invoke(client).json()
        how = quote["accepts"][0]["extra"]["splitter"]
        chain(monkeypatch, quote["nonce"], SPLIT)
        header = signed(to=how["contract"], nonce=quote["nonce"], kind=how["authorization"])
        served = _invoke(client, header, secret=quote["payment_secret"])
        assert served.status_code == 200, served.text
        again = _invoke(client, header, secret=quote["payment_secret"])
        assert again.status_code == 402, "one payment, one call"


@pytest.mark.parametrize("change,said", [
    ({"to": SELLER}, "addressed to somebody else"),
    ({"to": OTHER}, "addressed to somebody else"),
    ({"kind": SEND}, "ReceiveWithAuthorization"),
    ({"sender": OTHER}, "does not match the stated payer"),
    ({"value": 19_999}, "19999 atomic units"),
    ({"valid_before": 1_000}, "expired"),
])
def test_a_signature_that_is_not_the_offered_payment_is_refused(monkeypatch, tmp_path, change, said):
    with _hub(monkeypatch, tmp_path, **FEE) as client:
        quote = _invoke(client).json()
        chain(monkeypatch, quote["nonce"], SPLIT)
        refused = _invoke(client, signed(**{"to": SPLITTER, "nonce": quote["nonce"], **change}),
                          secret=quote["payment_secret"])
        assert refused.status_code == 402 and said in refused.json()["detail"], refused.text


def test_a_signature_without_a_transaction_is_told_to_pay_on_chain(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path, **FEE) as client:
        nonce = _invoke(client).json()["nonce"]
        good = _invoke(client, signed(to=SPLITTER, nonce=nonce, tx="")).json()["detail"]
        assert "pay USDC on-chain" in good and "splitter" in good
        assert "ReceiveWithAuthorization" in _invoke(
            client, signed(to=SPLITTER, nonce=nonce, tx="", kind=SEND)).json()["detail"]


def test_without_a_fee_the_seller_is_paid_directly_as_before(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path) as client:
        quote = _invoke(client).json()
        chain(monkeypatch, quote["nonce"], [(WALLET, SELLER, 20_000)])
        wrong = _invoke(client, signed(to=SELLER, nonce=quote["nonce"], kind=RECEIVE), secret=quote["payment_secret"])
        assert wrong.status_code == 402 and "does not match the stated payer" in wrong.json()["detail"]
        served = _invoke(client, signed(to=SELLER, nonce=quote["nonce"], kind=SEND), secret=quote["payment_secret"])
        assert served.status_code == 200, served.text


# ── a price whose fee rounds to nothing ─────────────────────────────
#
# 2.5 % of 20 base units is nothing. The 402 named the splitter all the same, every check read
# "no fee" as "paid to the seller directly", and the payment was refused however it was sent.


def _cheap(client, units):
    client.hub_db._conn.execute("UPDATE capabilities SET price_per_call_usd = ?", (units / 1e6,))
    client.hub_db._conn.commit()
    return _invoke(client).json()


@pytest.mark.parametrize("as_header", [False, True])
def test_a_price_too_small_for_a_fee_is_paid_to_the_seller_directly(monkeypatch, tmp_path, as_header):
    with _hub(monkeypatch, tmp_path, **FEE) as client:
        quote = _cheap(client, 20)
        assert quote["pay_to"] == SELLER and "seller_pay_to" not in quote
        assert all(a["payTo"] == SELLER and "splitter" not in a["extra"] for a in quote["accepts"])
        chain(monkeypatch, quote["nonce"], [(WALLET, SELLER, 20)])
        header = signed(to=SELLER, nonce=quote["nonce"], value=20, kind=SEND) if as_header else TX
        served = _invoke(client, header, secret=quote["payment_secret"])
        assert served.status_code == 200, served.text


@pytest.mark.parametrize("units,through", [(39, SELLER), (40, SPLITTER)])
def test_the_offer_and_the_check_change_to_the_splitter_at_the_same_price(monkeypatch, tmp_path, units, through):
    from aimarket_hub import pipeline_payments
    from aimarket_hub.models import Capability

    with _hub(monkeypatch, tmp_path, **FEE) as client:
        assert _cheap(client, units)["accepts"][0]["payTo"] == through
        terms = settle.terms_for(Capability(capability_id="a@v1", product_id="p", name="n", payout_address=SELLER,
                                            price_per_call_usd=units / 1e6))
        assert terms.offer_to == through and bool(terms.fee_units) == (through == SPLITTER)
        # What a pipeline buyer is asked to sign: a plain transfer never goes to the contract.
        step = {"terms": vars(terms) if hasattr(terms, "__dict__") else
                {k: getattr(terms, k) for k in terms.__dataclass_fields__},
                "invoice": {"nonce": "0x" + "c3" * 32, "expires_at": 1}}
        data = pipeline_payments.authorization_data(step, WALLET)
        assert data["message"]["to"] == through
        assert data["primaryType"] == (RECEIVE if through == SPLITTER else SEND)
