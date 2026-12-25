"""A payment to the seller that the chain cannot confirm YET is not a payment that failed.

Found on 25 December 2026. The buyer pays the seller on chain over the nonce of a 402 and retries
with the transaction. While the node had no receipt yet, or too few confirmations, or answered a
method with a JSON-RPC error, the hub answered 402 `payment_invalid` — and its x402 middleware
puts a NEW invoice (nonce, payment_secret, accepts) on every 402. A client that follows x402
pays the new invoice: two transfers to the seller for one call, and the hub cannot refund a
payment that never touched it. Those states now answer 409 or 503 with the SAME nonce and no
offer; only what the chain says for good (reverted, wrong payee, too little) is a 402.
"""
from __future__ import annotations

import pytest

from tests.test_settle import BUYER, SELLER, TRANSFER, TX, USDC, _hub, _invoke, _topic_addr

AUTH_USED = "0x98de503528ee59b575ef0c0a2576a82497bfc029a5685b209e9ec333479b10a5"
RATE_LIMITED = {"error": {"code": -32005, "message": "rate limit exceeded"}}


def node(monkeypatch, nonce: str, *, units: int = 20_000, answers: dict | None = None, head: int = 101) -> list[str]:
    """A Base node whose answer per method can be replaced: a value, or {"error": …}."""
    answers = answers or {}
    asked: list[str] = []
    logs = [
        {"address": USDC, "topics": [AUTH_USED, _topic_addr(BUYER), nonce], "data": "0x"},
        {"address": USDC, "topics": [TRANSFER, _topic_addr(BUYER), _topic_addr(SELLER)], "data": hex(units)},
    ]

    def _post(url, json=None, timeout=None):  # noqa: A002
        method = json["method"]
        asked.append(method)

        class R:
            @staticmethod
            def raise_for_status() -> None:
                return None

            @staticmethod
            def json() -> dict:
                if method in answers:
                    given = answers[method]
                    return given if isinstance(given, dict) and "error" in given else {"result": given}
                if method == "eth_chainId":
                    return {"result": hex(8453)}
                if method == "eth_blockNumber":
                    return {"result": hex(head)}
                if method == "eth_getBlockByNumber":
                    import time
                    return {"result": {"timestamp": hex(int(time.time()) - 5)}}
                return {"result": {"status": "0x1", "blockNumber": hex(100), "logs": logs}}

        return R()

    monkeypatch.setattr("aimarket_hub.settle.httpx.post", _post)
    monkeypatch.setattr("aimarket_hub.settle.rpc_urls", lambda *args: ["http://rpc.invalid"])
    return asked


NOT_YET = [
    pytest.param({"eth_getTransactionReceipt": None}, 409, id="no receipt yet"),
    pytest.param({"eth_getTransactionReceipt": RATE_LIMITED}, 503, id="receipt call refused"),
    pytest.param({"eth_blockNumber": RATE_LIMITED}, 503, id="head call refused"),
    pytest.param({"eth_blockNumber": None}, 503, id="no head"),
    pytest.param({"eth_getBlockByNumber": RATE_LIMITED}, 503, id="block call refused"),
    pytest.param({"eth_getBlockByNumber": None}, 503, id="block not readable"),
]


@pytest.mark.parametrize("answers,status", NOT_YET)
def test_a_payment_the_chain_cannot_confirm_yet_gets_no_new_invoice(monkeypatch, tmp_path, answers, status):
    # With a maximum payment age set the hub reads the payment's block too (the last two cases).
    with _hub(monkeypatch, tmp_path, AIMARKET_SETTLE_MAX_AGE_S="3600") as client:
        quote = _invoke(client).json()
        nonce, secret = quote["nonce"], quote["payment_secret"]

        node(monkeypatch, nonce, answers=answers)
        waiting = _invoke(client, TX, secret=secret)
        body = waiting.json()
        assert waiting.status_code == status, waiting.text
        assert body["error"] in ("payment_confirmation_pending", "payment_verifier_unavailable")
        assert body["nonce"] == nonce and body["tx_hash"] == TX
        assert waiting.headers.get("retry-after")
        # No offer: nothing here asks the buyer to pay again.
        assert "payment_secret" not in body and "accepts" not in body
        assert "PAYMENT-REQUIRED" not in {k.upper() for k in waiting.headers}

        # The chain catches up: the SAME transaction and secret buy the call.
        node(monkeypatch, nonce)
        served = _invoke(client, TX, secret=secret)
        assert served.status_code == 200, served.text
        assert served.json()["result"]["answer"] == "paid"


def test_too_few_confirmations_is_a_wait_not_a_refusal(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path, AIMARKET_SETTLE_MIN_CONFIRMATIONS="3") as client:
        quote = _invoke(client).json()
        node(monkeypatch, quote["nonce"], head=100)                      # one confirmation of three
        waiting = _invoke(client, TX, secret=quote["payment_secret"])
        assert waiting.status_code == 409, waiting.text
        assert waiting.json()["error"] == "payment_confirmation_pending"
        assert "payment_secret" not in waiting.json()
        node(monkeypatch, quote["nonce"], head=103)
        assert _invoke(client, TX, secret=quote["payment_secret"]).status_code == 200


def test_what_the_chain_says_for_good_is_still_a_402_with_a_new_offer(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path) as client:
        quote = _invoke(client).json()
        node(monkeypatch, quote["nonce"], units=19_999)                   # one base unit short
        refused = _invoke(client, TX, secret=quote["payment_secret"])
        assert refused.status_code == 402
        body = refused.json()
        assert body["error"] == "payment_invalid" and "did not pay this call" in body["detail"]
        assert body["nonce"] != quote["nonce"], "a failed payment is answered with a fresh quote"

        node(monkeypatch, quote["nonce"], answers={"eth_getTransactionReceipt": {
            "status": "0x0", "blockNumber": hex(100), "logs": []}})
        reverted = _invoke(client, TX, secret=quote["payment_secret"])
        assert reverted.status_code == 402 and "reverted" in reverted.json()["detail"]


# ── the same through the A2A door ────────────────────────────────────────────────────────────
#
# The bridge told a client whose payment was one confirmation short: "The payment was not
# accepted … Pay again per x402.payment.required (a fresh nonce)".

def test_an_a2a_task_asks_for_the_same_payment_again_not_for_a_second_one(monkeypatch, tmp_path):
    pytest.importorskip("awr")
    pytest.importorskip("aimarket_agent")
    from aimarket_agent.a2a import payment_required, status_metadata, task_state

    from aimarket_hub import settle
    from tests import test_a2a_invoke as a2a_kit
    from tests._mandate_kit import hub

    monkeypatch.setattr("aimarket_hub.sandbox_trials._ENABLED", False)      # no free trial: the call is priced
    with hub(monkeypatch, tmp_path, AIMARKET_X402_ACCEPT="1") as (client, db):
        a2a_kit._list_seller_direct(db)
        state = {"confirmed": False}

        def _verify(*, tx_hash, terms, timeout=10.0, max_age_s=0, paid_before=None, require_nonce, rpc_url=""):
            if not state["confirmed"]:
                raise settle.PaymentError("payment has 1 confirmation(s); 2 required")
            return {"tx_hash": tx_hash, "paid_units": settle.to_units(0.004, terms.decimals),
                    "authorizer": "0x" + "ab" * 20}

        monkeypatch.setattr(settle, "verify_transfer", _verify)
        a2a = a2a_kit._client(client)
        task = a2a.invoke(*a2a_kit.ECHO, {"text": "hi"})
        nonce = payment_required(task)["accepts"][0]["extra"]["nonce"]

        waiting = a2a.pay_x402(task, a2a_kit._payload(), message_id="pay-1")
        meta = status_metadata(waiting)
        assert task_state(waiting) == a2a_kit.INPUT_REQUIRED
        assert meta["x402.payment.status"] == "payment-retry", meta
        assert "x402.payment.required" not in meta, "no fresh terms: nothing asks for a second payment"
        assert meta["aimarket"]["error"] == "payment_confirmation_pending"

        state["confirmed"] = True
        paid = a2a.pay_x402(task, a2a_kit._payload(), message_id="pay-2")
        assert task_state(paid) == a2a_kit.COMPLETED, paid
        assert status_metadata(paid)["x402.payment.receipts"][0]["transaction"] == a2a_kit.TX
        assert nonce
