"""Reputation: slashes, hub reputation, events, buyer-confirmed deliveries, disputes and the
oracle quorum.
"""

from __future__ import annotations

import asyncio
import json
import math
import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from aimarket_hub import deliveries, disputes, settle
from aimarket_hub.api_models import ReputationEventsRequest
from aimarket_hub.config import HubConfig
from aimarket_hub.database import HubDatabase
from aimarket_hub.signing import Signer
from aimarket_hub.slash_sync import SlashRegistry
from aimarket_hub.supply_security import SupplySecurity
from aimarket_hub.trust import TrustScorer


def register(
    *,
    _TRUSTED_PROXIES: frozenset[str],
    _is_admin_bearer: Callable[[str], bool],
    _require_admin: Callable[..., Any],
    config: HubConfig,
    db: HubDatabase,
    dispute_book: disputes.DisputeBook,
    router: APIRouter,
    signer: Signer,
    slash_registry: SlashRegistry,
    supply_security: SupplySecurity,
    trust_scorer: TrustScorer,
) -> None:
    """Attach the /reputation routes to ``router``."""
    # api.py's module-level helpers; imported here because api.py imports this module.
    from aimarket_hub.api import (
        _client_address,
        _trim_rate_buckets,
    )

    # ── Reputation ──────────────────────────────────────────────

    # Federated slash log (F2 transport). Declared BEFORE the /reputation/{hub_url:path}
    # catch-all so the exact paths match first.
    @router.get("/reputation/slashes")
    async def get_slashes():
        """This hub's signed slash attestations — peers pull and verify these."""
        return {"hub_url": config.hub_url, "slashes": slash_registry.export()}

    @router.get("/reputation/slashes/by-provider/{provider:path}")
    async def get_slash_signal(provider: str):
        """Union view of slashes against a provider across local + ingested peer logs."""
        sig = slash_registry.slash_signal(provider)
        sig["federated_penalty"] = slash_registry.federated_penalty(provider)
        # Local per-event audit trail + the calibration in force (cool-down / caps),
        # so a slashed provider can see exactly what fired and what the ceiling is.
        sig["local_events"] = db.supply_slash_events_recent(provider, limit=20)
        pol = supply_security.policy
        sig["policy"] = {
            "slash_failure_threshold": pol.slash_failure_threshold,
            "slash_failure_window_s": pol.slash_failure_window_s,
            "verified_fail_threshold": pol.verified_fail_threshold,
            "verified_fail_window_s": pol.verified_fail_window_s,
            "slash_cooldown_s": pol.slash_cooldown_s,
            "slash_daily_cap_usd": pol.slash_daily_cap_usd,
        }
        return sig

    @router.get("/reputation/oracle/quorum")
    async def oracle_quorum_status():
        """Who closes disputes here: one operator, or m of n authorities (keys only, no secrets)."""
        q = dispute_book.quorum
        if q is None:
            return {"mode": "single_operator", "authorities": 0, "threshold": 1}
        return {"mode": "m_of_n", "authorities": len(q.authorities), "threshold": q.threshold}

    @router.get("/reputation/disputes")
    async def list_disputes(status: str = "", limit: int = 100, authorization: str = Header(default="")):
        """The operator's list, newest first. ``status``: open, confirmed, rejected or withdrawn."""
        _require_admin(authorization)
        if status and status not in (disputes.OPEN, *disputes.OUTCOMES):
            raise HTTPException(status_code=400, detail="unknown status")
        return {"counts": dispute_book.counts(),
                "disputes": dispute_book.entries(status, limit=max(1, min(limit, 500)))}

    @router.get("/reputation/disputes/{dispute_id}")
    async def get_dispute(dispute_id: str, authorization: str = Header(default="")):
        """Where one dispute stands. The operator also gets the reason, the evidence and the signatures;
        without the token only the outcome is shown: a complaint nobody has checked is not published."""
        operator = _is_admin_bearer(authorization)
        found = dispute_book.get(dispute_id, full=operator)
        if found is None:
            raise HTTPException(status_code=404, detail="dispute not found")
        if operator:
            return found
        return {name: found[name] for name in
                ("dispute_id", "provider_hub", "filed_at", "status", "ruling_note", "closed_at")}

    @router.get("/reputation/{hub_url:path}")
    async def get_reputation(hub_url: str):
        score = trust_scorer.compute_score(hub_url)
        details = trust_scorer.score_details(hub_url)
        events = db.reputation_events_for(hub_url, limit=20)
        return {
            "hub_url": hub_url,
            "trust_score": score,
            "details": details,
            "recent_events": [
                {"type": e.event_type, "timestamp": e.timestamp,
                 "price_usd": _finite_or_none(e.price_usd), "latency_ms": _finite_or_none(e.latency_ms)}
                for e in events
            ],
            # Disputes the operator confirmed. Open, rejected and withdrawn ones are not counted.
            "disputes_confirmed": dispute_book.confirmed(hub_url),
        }

    def _finite_or_none(value: Any) -> Any:
        """A row stored before the numbers were checked may hold inf or NaN, which the JSON
        response refuses: the page for that hub answered 500 until the row was deleted."""
        if isinstance(value, float) and not math.isfinite(value):
            return None
        return value

    #: How far a signed event's own timestamp may sit from this hub's clock and still be
    #: recorded. The canonical binds the timestamp, so an old event cannot be re-dated —
    #: but without a window a peer could keep a signed event in a drawer and post it
    #: months later, and the replay check below only sees exact duplicates.
    _REPUTATION_MAX_SKEW_S = 24 * 3600
    # The ceiling a listing's own price has (publish.validate_manifest), and one hour.
    _REPUTATION_MAX_PRICE_USD = 1000.0
    _REPUTATION_MAX_LATENCY_MS = 3_600_000
    _reputation_rate: dict[str, list[float]] = {}
    _REPUTATION_RATE_MAX = 30           # requests (of up to 100 events) per window
    _REPUTATION_RATE_WINDOW_S = 60.0

    def _check_reputation_rate(client_ip: str) -> bool:
        key = (client_ip or "").strip() or "\x00no-address"
        now = time.time()
        window = now - _REPUTATION_RATE_WINDOW_S
        bucket = [t for t in _reputation_rate.get(key, []) if t > window]
        if len(bucket) >= _REPUTATION_RATE_MAX:
            _reputation_rate[key] = bucket
            return False
        bucket.append(now)
        _reputation_rate[key] = bucket
        if len(_reputation_rate) > 4096:
            _trim_rate_buckets(_reputation_rate, window, 4096, keep=key)
        return True

    def _reputation_timestamp_ok(raw: Any) -> bool:
        """ISO-8601 UTC, within ±_REPUTATION_MAX_SKEW_S of now. Unparseable -> False."""
        text = str(raw or "").strip()
        if not text:
            return False
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return False
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return abs((datetime.now(timezone.utc) - parsed).total_seconds()) <= _REPUTATION_MAX_SKEW_S

    def _reputation_numbers_ok(ev: dict[str, Any]) -> bool:
        """price_usd: a finite number in [0, _REPUTATION_MAX_PRICE_USD]; latency_ms: a whole
        number in [0, _REPUTATION_MAX_LATENCY_MS]. Absent means 0, as the canonical reads it."""
        price = ev.get("price_usd", 0)
        latency = ev.get("latency_ms", 0)
        if isinstance(price, bool) or not isinstance(price, (int, float)):
            return False
        if not math.isfinite(price) or price < 0 or price > _REPUTATION_MAX_PRICE_USD:
            return False
        if isinstance(latency, bool) or not isinstance(latency, int):
            return False
        return 0 <= latency <= _REPUTATION_MAX_LATENCY_MS

    @router.post("/reputation/events")
    async def submit_reputation_events(body: ReputationEventsRequest, request: Request):
        """Ingest signed reputation events from federation peers.

        A peer's key proves WHO said it; three more checks decide whether it counts:
        the event's timestamp must be recent (the canonical binds it, so this cannot be
        forged around), the exact signed bytes must not have been recorded before (one
        valid event used to be replayable without limit — 100 per request — and trust.py
        computes success rate and estimated bond from the last 10 events, so a peer
        could set a provider's score by volume), and the caller is rate-limited.
        """
        from aimarket_hub.models import ReputationEvent
        if not _check_reputation_rate(_client_address(request, _TRUSTED_PROXIES)):
            raise HTTPException(
                status_code=429,
                detail=f"reputation submissions limited to {_REPUTATION_RATE_MAX} per "
                       f"{int(_REPUTATION_RATE_WINDOW_S)}s",
            )
        rejected = 0
        replayed = 0
        for ev in body.events:
            provider = ev.get("provider_hub", "")
            sig = ev.get("signature")
            consumer = ev.get("consumer_hub", "")

            # Require non-empty provider and consumer hubs
            if not provider or not consumer:
                rejected += 1
                continue

            # Require signature — prevents anonymous reputation poisoning
            if not sig or not isinstance(sig, dict) or not sig.get("value"):
                rejected += 1
                continue

            # The signed timestamp must be current. Checked BEFORE the signature so a
            # stale event costs no Ed25519 verification.
            if not _reputation_timestamp_ok(ev.get("timestamp")):
                rejected += 1
                continue

            # Verify signature against known peer public key. Only an admitted peer may
            # report: an unauthenticated /federation/announce creates a `pending` row and
            # the first crawl stores whatever key that address advertises on it, so
            # "has a row with a key" let any stranger move any hub's trust score.
            peer = db.get_peer(consumer)
            if not peer or not peer.public_key or peer.status != "active":
                rejected += 1
                continue

            # The numbers go straight into trust.py's arithmetic. A string, null or
            # non-finite price used to be stored and then raised in every score
            # computation that touched the row.
            if not _reputation_numbers_ok(ev):
                rejected += 1
                continue

            # Build canonical form matching the event's signed fields
            canonical = (
                f"type:{ev.get('type','')}"
                f"|provider_hub:{provider}"
                f"|timestamp:{ev.get('timestamp','')}"
                f"|price_usd:{ev.get('price_usd',0)}"
                f"|latency_ms:{ev.get('latency_ms',0)}"
            )
            if not signer.verify(peer.public_key, sig["value"], canonical):
                rejected += 1
                continue

            stored = db.record_reputation_event(ReputationEvent(
                event_type=ev.get("type", "unknown"),
                provider_hub=provider,
                capability_id=ev.get("capability_id"),
                timestamp=ev.get("timestamp", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())),
                price_usd=ev.get("price_usd", 0),
                latency_ms=ev.get("latency_ms", 0),
                consumer_hub=consumer,
                signature=json.dumps(sig),
            ))
            if not stored:
                replayed += 1
        return {
            "received": len(body.events) - rejected - replayed,
            "rejected": rejected,
            "replayed": replayed,
        }

    # ── Buyer-confirmed deliveries (deliveries.py) ──────────────────────────────────
    # A buyer that paid a seller directly brings the seller's signed receipt and the payment's
    # transaction; this hub checks both and counts the delivery. The hub does not hold the
    # seller's books: it keeps a counter per seller, never an amount, an address or a tx.
    _delivery_rate: dict[str, list[float]] = {}
    _DELIVERY_RATE_MAX = 20
    _DELIVERY_RATE_WINDOW_S = 60.0

    def _delivery_terms(pay_to: str) -> "settle.PaymentTerms":
        # Any amount counts: the receipt proves the delivery, the chain proves a payment under
        # that authorization reached the right wallet. 1 base unit is the floor.
        return settle.PaymentTerms(
            chain="base", token="USDC", token_contract=deliveries.USDC_BASE, decimals=6,
            pay_to=pay_to, amount_units=1, amount_usd=0.000001,
            min_confirmations=settle._min_confirmations(), chain_id=8453, seller_units=1,
        )

    @router.post("/reputation/deliveries")
    async def submit_delivery(body: dict, request: Request):
        """A buyer's evidence that a seller delivered (or refunded): the seller's signed receipt
        plus the transaction on Base. Counted once per transaction; see deliveries.py."""
        key = _client_address(request, _TRUSTED_PROXIES) or "\x00no-address"
        now = time.time()
        bucket = [t for t in _delivery_rate.get(key, []) if t > now - _DELIVERY_RATE_WINDOW_S]
        if len(bucket) >= _DELIVERY_RATE_MAX:
            raise HTTPException(status_code=429, detail=f"at most {_DELIVERY_RATE_MAX} receipts per minute")
        bucket.append(now)
        _delivery_rate[key] = bucket
        if len(_delivery_rate) > 4096:
            _trim_rate_buckets(_delivery_rate, now - _DELIVERY_RATE_WINDOW_S, 4096, keep=key)
        receipt = body.get("receipt") if isinstance(body, dict) else None
        product = str((receipt or {}).get("product_id") or "") if isinstance(receipt, dict) else ""
        listings = [c for c in db.list_capabilities(limit=None) if c.product_id == product and (c.provider_pubkey or "").strip()]
        try:
            c = await asyncio.to_thread(
                deliveries.confirm, receipt, body.get("signature"), body.get("transaction"),
                listings=listings, verify_signature=Signer.verify,
                verify_transfer=settle.verify_transfer, terms_factory=_delivery_terms,
            )
        except deliveries.DeliveryError as exc:
            raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
        recorded = db.record_delivery_confirmation(c)
        return {
            "recorded": recorded,
            "seller": {"source_hub": c.source_hub, "product_id": c.product_id},
            "kind": c.kind,
            "deliveries_30d": db.deliveries_30d().get((c.source_hub, c.product_id),
                                                      {"confirmed": 0, "distinct_buyers": 0, "refunded": 0}),
        }

    _dispute_rate: dict[str, list[float]] = {}
    _DISPUTE_RATE_MAX = 6
    _DISPUTE_RATE_WINDOW_S = 60.0

    def _check_dispute_rate(client_ip: str) -> bool:
        key = (client_ip or "").strip() or "\x00no-address"
        now = time.time()
        window = now - _DISPUTE_RATE_WINDOW_S
        bucket = [t for t in _dispute_rate.get(key, []) if t > window]
        if len(bucket) >= _DISPUTE_RATE_MAX:
            _dispute_rate[key] = bucket
            return False
        bucket.append(now)
        _dispute_rate[key] = bucket
        if len(_dispute_rate) > 4096:
            _trim_rate_buckets(_dispute_rate, window, 4096, keep=key)
        return True

    @router.post("/reputation/disputes")
    async def submit_dispute(
        body: dict,
        request: Request,
        authorization: str = Header(default=""),
    ):
        """File a dispute: signed by the buyer, about a call this hub served, or by the operator.

        The buyer needs no account. What stands in its place is the proof of the call in
        ``evidence`` (disputes.py), a rate cap per address and a cap on open disputes.
        """
        by_buyer = bool(body.get("signature") and body.get("consumer_pubkey"))
        if not by_buyer:
            _require_admin(authorization)
        elif not _check_dispute_rate(_client_address(request, _TRUSTED_PROXIES)):
            return JSONResponse(status_code=429, content={
                "success": False, "error": "rate_limited",
                "detail": f"consumer-signed disputes limited to {_DISPUTE_RATE_MAX} per minute per client address",
                "protocol_version": "v2",
            })
        try:
            dispute = disputes.read_dispute(body)
            return dispute_book.file_by_buyer(dispute) if by_buyer else dispute_book.file_by_operator(dispute)
        except disputes.DisputeError as exc:
            raise HTTPException(status_code=exc.status, detail=str(exc)) from exc

    @router.post("/reputation/disputes/{dispute_id}/resolve")
    async def resolve_dispute(
        dispute_id: str,
        body: dict,
        authorization: str = Header(default=""),
    ):
        """Close a dispute as confirmed, rejected or withdrawn. No money moves. Needs m-of-n signatures
        when a quorum is configured."""
        _require_admin(authorization)
        try:
            return dispute_book.close(dispute_id, *disputes.read_verdict(body))
        except disputes.DisputeError as exc:
            raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
