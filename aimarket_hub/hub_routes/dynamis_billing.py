"""Meter one buffered Dynamis chat response against the existing buyer ledger."""

import base64
import json
import os
import secrets
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from aimarket_hub import credits
from aimarket_hub.outbound_http import safe_request_capped

PATH = "/dynamis/chat/completions"
TOKEN_HEADER = "x-dynamis-billing-token"
RELAY = "https://dynamis.modelmarket.dev/v1/internal/billing/chat"


def billing_token() -> str:
    configured = os.environ.get("AIMARKET_DYNAMIS_BILLING_TOKEN")
    if configured:
        return configured
    path = os.environ.get("AIMARKET_DYNAMIS_BILLING_TOKEN_FILE", "/app/data/.dynamis-billing-token")
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def authorized(headers) -> bool:
    token = billing_token()
    return bool(token) and secrets.compare_digest(headers.get(TOKEN_HEADER, "").encode(), token.encode())


def charge_units(tokens: int, rate_micro_usd: int) -> int:
    # rate is micro-USDC per million output tokens. Ledger units are 10 micro-USDC.
    return (tokens * rate_micro_usd + 9_999_999) // 10_000_000


async def relay(action: str, payload: dict) -> dict:
    try:
        status, raw, _ = await safe_request_capped(
            "POST", f"{RELAY}/{action}", json=payload, max_bytes=2 * 1024 * 1024,
            headers={TOKEN_HEADER: billing_token()},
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
        if not authorized(request.headers):
            raise HTTPException(404, "unknown endpoint")
        if not credits.enabled():
            raise HTTPException(503, "ModelMarket credits are unavailable")
        account = ledger.resolve(request.headers.get("x-api-key", ""))
        if not account:
            raise HTTPException(401, "a valid ModelMarket API key is required")
        if not check_rate("dynamis:" + account):
            raise HTTPException(429, "Dynamis rate limit exceeded")

        quote = await relay("quote", body)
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
            result = await relay("complete", {"request": body, "quote": quote})
            usage = result.get("usage")
            if not isinstance(usage, dict) or not isinstance(result.get("choices"), list) or not result["choices"]:
                raise HTTPException(502, "Dynamis returned no usable completion or usage; the request was not charged")
            prompt, completion = usage.get("prompt_tokens"), usage.get("completion_tokens")
            if type(prompt) is not int or prompt < 0 or type(completion) is not int or not 0 <= completion <= limit:
                raise HTTPException(502, "Dynamis returned invalid usage; the request was not charged")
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
