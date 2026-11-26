"""Relay for the one-page HALOWERK pilot. The buyer signs and pays the provider."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import re
from typing import Any

import httpx
from fastapi import HTTPException, Request, Response

from aimarket_hub.database import HubDatabase
from aimarket_hub.external_services import HALOWERK_OCR_AMOUNT, HALOWERK_OCR_ENDPOINT, HALOWERK_OCR_ID
from aimarket_hub.x402_bridge import NETWORK, USDC, settlement

ATTRIBUTION_HEADER = "X-HALOWERK-QUELLE"
ATTRIBUTION = "modelmarket"
PAYEE = "0x2880edfff13100677bf97a3cbdf3bc34771c4e5e"
MAX_REQUEST_BYTES = 2 * 1024 * 1024
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
_HASH = re.compile(r"0x[0-9a-fA-F]{64}")
_ADDRESS = re.compile(r"0x[0-9a-fA-F]{40}")

logger = logging.getLogger(__name__)


def _object(raw: bytes) -> dict[str, Any]:
    try:
        result = json.loads(raw)
    except (ValueError, RecursionError):
        return {}
    return result if isinstance(result, dict) else {}


def _decode_header(value: str) -> dict[str, Any]:
    if len(value) > 16 * 1024:
        return {}
    try:
        return _object(base64.b64decode(value, validate=True))
    except (binascii.Error, ValueError):
        return {}


async def _document(request: Request) -> tuple[bytes, str]:
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise HTTPException(415, "Send a one-page PDF in a JSON request.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_REQUEST_BYTES:
            raise HTTPException(413, "The OCR pilot request is too large.")
        body.extend(chunk)
    data = _object(bytes(body))
    encoded = data.get("image_base64")
    if set(data) != {"image_base64", "mime"} or data["mime"] != "application/pdf" or not isinstance(encoded, str):
        raise HTTPException(422, "Send image_base64 and mime=application/pdf.")
    try:
        pdf = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(422, "image_base64 must contain a PDF encoded as base64.") from exc
    if not pdf.startswith(b"%PDF-"):
        raise HTTPException(422, "The uploaded data must be a PDF.")
    return bytes(body), hashlib.sha256(pdf).hexdigest()


def _offer_matches(offer: object) -> bool:
    if not isinstance(offer, dict):
        return False
    extra = offer.get("extra")
    return (
        offer.get("scheme") == "exact"
        and offer.get("network") == NETWORK
        and str(offer.get("asset", "")).lower() == USDC.lower()
        and str(offer.get("payTo", "")).lower() == PAYEE
        and offer.get("amount") == str(HALOWERK_OCR_AMOUNT)
        and isinstance(extra, dict)
        and extra.get("name") == "USD Coin"
        and extra.get("version") == "2"
        and extra.get("assetTransferMethod", "eip3009") == "eip3009"
    )


def _seller_resource(message: dict[str, Any]) -> bool:
    resource = message.get("resource")
    return (message.get("x402Version") == 2 and isinstance(resource, dict)
            and resource.get("url") == HALOWERK_OCR_ENDPOINT)


def _validated_payer(signature: str) -> str:
    signed = _decode_header(signature)
    payload = signed.get("payload")
    authorization = payload.get("authorization") if isinstance(payload, dict) else None
    if not _seller_resource(signed) or not _offer_matches(signed.get("accepted")) or not isinstance(authorization, dict):
        raise HTTPException(400, "The payment must authorize 0.006 Base USDC to HALOWERK.")
    payer = str(authorization.get("from", ""))
    if (not _ADDRESS.fullmatch(payer)
            or str(authorization.get("to", "")).lower() != PAYEE
            or authorization.get("value") != str(HALOWERK_OCR_AMOUNT)
            or not _HASH.fullmatch(str(authorization.get("nonce", "")))):
        raise HTTPException(400, "The payment authorization does not match the HALOWERK pilot.")
    return payer.lower()


def _validate_quote(value: str, digest: str) -> None:
    challenge = _decode_header(value)
    offers = challenge.get("accepts")
    quote = challenge.get("quote")
    if (not _seller_resource(challenge) or not isinstance(offers, list)
            or len(offers) != 1 or not _offer_matches(offers[0])
            or not isinstance(quote, dict) or quote.get("file_sha256") != digest
            or quote.get("pages_total") != 1 or quote.get("pages_priced") != [1]):
        raise HTTPException(422, "HALOWERK did not quote 0.006 Base USDC for this one-page PDF.")


async def _fetch(body: bytes, headers: dict[str, str]) -> tuple[int, httpx.Headers, bytes]:
    try:
        async with (
            httpx.AsyncClient(timeout=25, follow_redirects=False, trust_env=False) as client,
            client.stream("POST", HALOWERK_OCR_ENDPOINT, content=body, headers=headers) as response,
        ):
            result = bytearray()
            async for chunk in response.aiter_bytes():
                if len(result) + len(chunk) > MAX_RESPONSE_BYTES:
                    raise HTTPException(502, "HALOWERK returned an oversized response.")
                result.extend(chunk)
            return response.status_code, response.headers, bytes(result)
    except httpx.RequestError as exc:
        raise HTTPException(502, "HALOWERK did not return a response. Check settlement before retrying.") from exc


async def route_ocr(request: Request, db: HubDatabase) -> Response:
    body, digest = await _document(request)
    payment = request.headers.get("payment-signature", "")
    payer = _validated_payer(payment) if payment else ""
    headers = {"Content-Type": "application/json", ATTRIBUTION_HEADER: ATTRIBUTION}
    if payer:
        headers["Payment-Signature"] = payment
    status, seller_headers, content = await _fetch(body, headers)

    result_headers = {
        "Cache-Control": "no-store",
        "Access-Control-Expose-Headers": "Payment-Required, Payment-Response, X-Request-ID, X-ModelMarket-Tracked",
    }
    if 300 <= status < 400:
        raise HTTPException(502, "HALOWERK returned an unexpected redirect.")
    if status == 402:
        _validate_quote(seller_headers.get("payment-required", ""), digest)
        result_headers["Payment-Required"] = seller_headers["payment-required"]
    if "payment-response" in seller_headers:
        result_headers["Payment-Response"] = seller_headers["payment-response"]
    request_id = seller_headers.get("x-request-id", "")[:128]
    if request_id:
        result_headers["X-Request-ID"] = request_id

    if payer and 200 <= status < 300:
        result = _object(content)
        document = result.get("document")
        receipt = settlement(dict(seller_headers))
        transaction = str(receipt.get("transaction", ""))
        tracked = False
        if (receipt.get("success") is True and receipt.get("network") in (NETWORK, "base")
                and str(receipt.get("payer", payer)).lower() == payer
                and _HASH.fullmatch(transaction)
                and isinstance(document, dict) and document.get("sha256") == digest
                and document.get("pages_processed") == [1] and isinstance(result.get("text"), str)):
            try:
                db.record_external_ocr_delivery(transaction, HALOWERK_OCR_ID, ATTRIBUTION, request_id, HALOWERK_OCR_AMOUNT)
                tracked = True
            except Exception:
                # Preserve the paid result and its receipt even when local accounting fails.
                logger.error("Could not record HALOWERK settlement %s", transaction)
        result_headers["X-ModelMarket-Tracked"] = "true" if tracked else "false"

    return Response(content, status_code=status, media_type="application/json", headers=result_headers)
