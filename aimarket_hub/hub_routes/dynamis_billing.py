"""Meter one buffered Dynamis chat response against the existing buyer ledger."""

import json
import os
import re
import secrets
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from aimarket_hub import credits
from aimarket_hub.models import Capability
from aimarket_hub.outbound_http import safe_request_capped

PATH = "/dynamis/chat/completions"
RELAY = "https://dynamis.modelmarket.dev/v1/internal/billing/chat"
PACK_IDS = ("dynamis-models", "dynamis.chat.pack@v1")
PACK_URL = f"{RELAY}/complete"
PACK_TOKENS = 512
PACK_MICRO_USD = 60


def pack_provider() -> tuple[str, str] | None:
    provider = os.environ.get("AIMARKET_DYNAMIS_PACK_PROVIDER", "")
    wallet = os.environ.get("AIMARKET_DYNAMIS_PACK_WALLET", "")
    if re.fullmatch(r"p[0-9a-f]{20}", provider) and re.fullmatch(r"0x[0-9a-fA-F]{40}", wallet):
        return provider, wallet
    return None


def pack_listing(wallet: str) -> Capability:
    return Capability(
        product_id=PACK_IDS[0], capability_id=PACK_IDS[1], name="Dynamis Qwen 2.5 7B chat",
        description=("Text chat on an enrolled Dynamis GPU. One USDC payment on Base buys one answer "
                     f"of up to {PACK_TOKENS} output tokens. The GPU operator sees your prompt."),
        input_schema={
            "type": "object", "required": ["prompt"], "additionalProperties": False,
            "properties": {"prompt": {"type": "string", "minLength": 1, "maxLength": 4000}},
        },
        price_per_call_usd=PACK_MICRO_USD / 1_000_000, payout_address=wallet,
        invoke_url=PACK_URL, trust_score=0.5,
    )


async def prepare_pack(signer, cap: Capability, payload: dict) -> tuple[dict, dict]:
    seller = pack_provider()
    if (seller is None or cap.invoke_url != PACK_URL or cap.payout_address.lower() != seller[1].lower()
            or cap.price_per_call_usd != PACK_MICRO_USD / 1_000_000):
        raise HTTPException(503, "Dynamis single-call checkout is unavailable")
    prompt = payload.get("prompt")
    if set(payload) != {"prompt"} or not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 4000:
        raise HTTPException(422, "Send one nonempty text prompt of up to 4000 characters")
    body = {"model": "qwen2.5:7b", "max_tokens": PACK_TOKENS, "stream": False,
            "messages": [{"role": "user", "content": prompt}]}
    quote = await relay(signer, "quote", {"request": body, "provider": seller[0]})
    wallet, rate = quote.get("wallet"), quote.get("rate_micro_usd")
    if (quote.get("provider") != seller[0] or not isinstance(wallet, str) or wallet.lower() != seller[1].lower()
            or quote.get("max_tokens") != PACK_TOKENS or type(rate) is not int
            or rate <= 0 or PACK_TOKENS * rate > PACK_MICRO_USD * 1_000_000):
        raise HTTPException(503, "The listed Dynamis provider or tariff changed")
    return body, quote


async def complete(signer, body: dict, quote: dict) -> tuple[dict, int, int]:
    result = await relay(signer, "complete", {"request": body, "quote": quote})
    usage, choices = result.get("usage"), result.get("choices")
    if not isinstance(usage, dict) or not isinstance(choices, list) or not choices:
        raise HTTPException(502, "Dynamis returned no usable completion or usage")
    prompt, output = usage.get("prompt_tokens"), usage.get("completion_tokens")
    if type(prompt) is not int or prompt < 0 or type(output) is not int or not 0 <= output <= quote["max_tokens"]:
        raise HTTPException(502, "Dynamis returned invalid usage")
    return result, prompt, output


def charge_units(tokens: int, rate_micro_usd: int) -> int:
    # rate is micro-USDC per million output tokens. Ledger units are 10 micro-USDC.
    return (tokens * rate_micro_usd + 9_999_999) // 10_000_000


async def relay(signer, action: str, payload: dict) -> dict:
    envelope = {
        "purpose": "dynamis-billing/v1", "audience": RELAY, "action": action,
        "issued_at": int(time.time()), "nonce": secrets.token_hex(16), "body": payload,
    }
    try:
        envelope["signature"] = signer.sign_object(envelope)
        status, raw, _ = await safe_request_capped(
            "POST", f"{RELAY}/{action}", json=envelope, max_bytes=2 * 1024 * 1024,
            timeout=330 if action == "complete" else 8,
        )
        result = json.loads(raw)
    except Exception as exc:
        raise HTTPException(502, "Dynamis did not return a usable response") from exc
    if status != 200 or not isinstance(result, dict):
        raise HTTPException(status if status in {400, 404, 429, 503, 504} else 502,
                            "Dynamis could not serve the requested model")
    return result


def register(router, ledger, signer, *, hub_url: str, check_rate) -> None:
    @router.post(PATH, include_in_schema=False)
    async def paid_chat(request: Request, body: dict):
        request.state.x402_passthrough = True
        if not credits.enabled():
            raise HTTPException(503, "ModelMarket credits are unavailable")
        account = ledger.resolve(request.headers.get("x-api-key", ""))
        if not account:
            raise HTTPException(401, "a valid ModelMarket API key is required")
        if not check_rate("dynamis:" + account):
            raise HTTPException(429, "Dynamis rate limit exceeded")

        quote = await relay(signer, "quote", {"request": body})
        limit, rate = quote.get("max_tokens"), quote.get("rate_micro_usd")
        if type(limit) is not int or not 1 <= limit <= 4096 or type(rate) is not int or not 1 <= rate <= 2_000_000_000_000:
            raise HTTPException(502, "Dynamis returned invalid billing terms")
        held = charge_units(limit, rate)
        cap = request.headers.get("x-max-charge-usd", "")
        if cap:
            try:
                cap_usd = Decimal(cap)
                if not cap_usd.is_finite() or cap_usd <= 0:
                    raise InvalidOperation
            except InvalidOperation as exc:
                raise HTTPException(400, "X-Max-Charge-Usd must be a positive dollar amount") from exc
            if Decimal(held) / credits.MILLICENTS_PER_DOLLAR > cap_usd:
                raise HTTPException(409, "maximum possible charge exceeds X-Max-Charge-Usd")
        rid = "dyn_" + secrets.token_hex(16)
        reserve = ledger.hold(account, credits.mc_to_usd(held), rid)
        if reserve.get("error"):
            return JSONResponse({"error": {"message": reserve["error"], "code": "insufficient_credit"},
                                 "balance_usd": ledger.balance(account),
                                 "max_charge_usd": credits.mc_to_usd(held)}, status_code=402)
        captured = False
        try:
            result, prompt, completion = await complete(signer, body, quote)
            charged = charge_units(completion, rate)
            receipt = {
                "id": rid, "issuer": hub_url, "payment_rail": "modelmarket_credits", "unit": "USD",
                "issued_at": datetime.now(timezone.utc).isoformat(), "provider": quote["provider"], "model": quote["model"],
                "prompt_tokens": prompt, "completion_tokens": completion, "rate_usd_per_million_output": rate / 1_000_000,
                "reserved_usd": credits.mc_to_usd(held), "charged_usd": credits.mc_to_usd(charged),
            }
            receipt["signature"] = signer.sign_object(receipt)
            answer = JSONResponse({**result, "dynamis_billing": receipt}, headers={"X-ModelMarket-Receipt-Id": rid})
            capture = ledger.capture_hold(rid, amount_mc=charged)
            if capture.get("error") or capture.get("already") or capture.get("captured_usd") != receipt["charged_usd"]:
                raise HTTPException(502, "ModelMarket could not finalize the reservation")
            captured = True
            answer.headers["X-ModelMarket-Balance-Usd"] = str(capture["remaining_balance"])
            return answer
        finally:
            if not captured:
                ledger.release_hold(rid)
