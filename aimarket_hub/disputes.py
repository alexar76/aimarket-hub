"""Disputes about calls this hub served: which ones it takes, and how one is closed.

A buyer who got a bad answer files a dispute here. The operator closes it with one of three
outcomes (``OUTCOMES``), and the record stays in the database. Only a confirmed dispute counts
against a provider. Money does not move: closing a dispute takes nothing from the provider's stake and
pays nothing to the buyer.

A dispute filed without the operator's token has to be about a call this hub really served. The
proof is in the answer itself: ``receipt`` and ``receipt_binding`` (receipt_binding.py). The hub
signs a binding only for an answer it delivered, and hands it to the buyer alone, so a dispute that
carries one cannot be made up, and nobody can file about somebody else's call. One call can be
disputed once.

What it does not show: whether the complaint is right. That is what the operator decides.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import secrets
import time
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from aimarket_hub import receipt_binding
from aimarket_hub.reputation_oracle import Dispute
from aimarket_hub.signing import Signer, same_key

logger = logging.getLogger(__name__)

OPEN = "open"
OUTCOMES = ("confirmed", "rejected", "withdrawn")
BY_BUYER = "consumer_signed"
BY_OPERATOR = "hub_operator"
#: Serialized bytes of ``evidence`` per dispute. A receipt and its binding, both signed with
#: Ed25519 and ML-DSA-65, are about 15 KB; the rest is room for the buyer's own words.
EVIDENCE_MAX_BYTES = 32_768
NOTE_MAX_CHARS = 2_000
#: The id goes into a URL and into the text the authorities sign, so nothing that could end a
#: field there is allowed in it.
_DISPUTE_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")
_LIST_COLUMNS = (
    "dispute_id, invocation_id, provider_hub, product_id, capability_id, price_usd, consumer_hub, reason, "
    "mode, filed_at, status, ruling_note, closed_at"
)


class DisputeError(ValueError):
    """The dispute is not taken, or not closed; the message says why. ``status`` is the HTTP answer."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class ServedCall:
    """What this hub's own signature says about a call it served."""

    nonce: str
    receipt_signer: str
    provider_hub: str
    product_id: str = ""
    capability_id: str = ""
    price_usd: float = 0.0


def _text(body: dict[str, Any], name: str, limit: int, *, required: bool = True) -> str:
    value = body.get(name)
    if value is None or value == "":
        if required:
            raise DisputeError(f"{name} is required")
        return ""
    if not isinstance(value, str):
        raise DisputeError(f"{name} must be a string")
    if len(value) > limit:
        raise DisputeError(f"{name} is longer than {limit} characters")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise DisputeError(f"{name} is not valid text") from None
    if "\x00" in value:  # PostgreSQL stores no NUL in a text column
        raise DisputeError(f"{name} is not valid text")
    if required and not value.strip():
        raise DisputeError(f"{name} is required")
    return value


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _fraction(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
            or not 0 <= value <= 1:
        raise DisputeError("requested_slash_pct must be a number from 0 to 1")
    return float(value)


def _evidence(body: dict[str, Any]) -> dict[str, Any]:
    evidence = body.get("evidence")
    if evidence is None:
        return {}
    if not isinstance(evidence, dict):
        raise DisputeError("evidence must be an object")
    try:
        size = len(_json(evidence).encode())
    except (ValueError, RecursionError):  # NaN, half of a surrogate pair, or nested without end
        raise DisputeError("evidence must be plain JSON") from None
    if size > EVIDENCE_MAX_BYTES:
        raise DisputeError(f"evidence is {size} bytes; the limit is {EVIDENCE_MAX_BYTES}", status=413)
    return evidence


def read_dispute(body: dict[str, Any]) -> Dispute:
    """A dispute as sent. ``signature`` and ``consumer_pubkey`` stay empty when the body has none."""
    signature = _text(body, "signature", 1_024, required=False)
    dispute_id = _text(body, "dispute_id", 128, required=bool(signature))
    if dispute_id and not _DISPUTE_ID.fullmatch(dispute_id):
        raise DisputeError("dispute_id may hold only A-Z a-z 0-9 . _ : -")
    return Dispute(
        dispute_id=dispute_id,
        invocation_id=_text(body, "invocation_id", 256),
        provider_hub=_text(body, "provider_hub", 512),
        consumer_hub=_text(body, "consumer_hub", 512),
        reason=_text(body, "reason", NOTE_MAX_CHARS, required=not signature),
        evidence=_evidence(body),
        requested_slash_pct=_fraction(body.get("requested_slash_pct", 0)),
        timestamp=_text(body, "timestamp", 64, required=False),
        signature=signature,
        consumer_pubkey=_text(body, "consumer_pubkey", 128, required=False).strip(),
    )


def read_verdict(body: dict[str, Any]) -> tuple[str, str, Any]:
    """(outcome, note, signatures) an operator sent."""
    if body.get("slash_pct"):
        raise DisputeError(
            "slash_pct is not accepted: closing a dispute moves no money. "
            f"Send outcome: {', '.join(OUTCOMES)}")
    outcome = body.get("outcome")
    if outcome not in OUTCOMES:
        raise DisputeError(f"outcome must be one of {', '.join(OUTCOMES)}")
    return outcome, _text(body, "ruling_note", NOTE_MAX_CHARS, required=False), body.get("signatures")


def served_call(evidence: dict[str, Any], *, signer: Signer, hub_url: str, peers: Iterable[Any]) -> ServedCall:
    """The call the evidence proves this hub served. Raises DisputeError when it proves none.

    Two signatures are checked. The binding must carry this hub's own: it is what shows that the
    answer went out from here. The receipt must verify under the key the binding names as its
    signer, this hub's or a peer's: it is what says which product was sold and at what price.
    """
    receipt, binding = evidence.get("receipt"), evidence.get("receipt_binding")
    if not isinstance(receipt, dict) or not isinstance(binding, dict):
        raise DisputeError(
            "evidence must hold `receipt` and `receipt_binding` exactly as the answer carried them: "
            "they show that this hub served the call", status=422)
    if not receipt_binding.verify(
            binding, public_key_b64=signer.public_key_b64,
            pq_public_key_b64=str(getattr(signer, "pq_public_key_b64", "") or "") or None)["valid"] or str(binding.get("hub") or "").rstrip("/") != hub_url.rstrip("/"):
        raise DisputeError("evidence.receipt_binding was not signed by this hub", status=422)
    nonce = str(receipt.get("nonce") or "")
    if not nonce or nonce != binding.get("receipt_nonce"):
        raise DisputeError("evidence.receipt_binding belongs to another receipt", status=422)
    named = str(binding.get("receipt_signer") or "")
    if same_key(named, signer.public_key_b64):
        key, pq_key, provider = signer.public_key_b64, "", hub_url
    else:
        peer = next((p for p in peers if p.public_key and same_key(p.public_key, named)), None)
        if peer is None:
            raise DisputeError("no provider known here signs with the key this receipt names", status=422)
        key, pq_key, provider = peer.public_key, str(getattr(peer, "pq_public_key", "") or ""), peer.url
    try:
        genuine = signer.verify_receipt_signature(receipt, key, pq_key)
    except (TypeError, ValueError):  # a field of a type no signer writes
        genuine = False
    if not genuine:
        raise DisputeError("evidence.receipt does not verify under its signer's key", status=422)
    # The hub signs refusals too. A call it refused or refunded was not served.
    if receipt.get("success") is not True or receipt.get("refunded"):
        raise DisputeError("the receipt is for a call that was refused or refunded", status=422)
    price = receipt.get("price_usd")
    sound = isinstance(price, (int, float)) and not isinstance(price, bool) and math.isfinite(price) and price > 0
    return ServedCall(
        nonce=nonce, receipt_signer=named, provider_hub=provider,
        product_id=str(receipt.get("product_id") or "")[:256],
        capability_id=str(receipt.get("capability_id") or "")[:256],
        price_usd=float(price) if sound else 0.0,
    )


def verdict_canonical(hub_url: str, dispute_id: str, outcome: str, note: str) -> str:
    """The exact text every authority signs to close a dispute. The note is last, so nothing in it can
    pass for another field; the hub is named, so a verdict given here closes nothing elsewhere."""
    return f"verdict|hub:{hub_url}|dispute:{dispute_id}|outcome:{outcome}|note:{note}"


class DisputeBook:
    """The disputes of this hub, in its database."""

    def __init__(self, db: Any, signer: Signer, hub_url: str, quorum: Any = None):
        self._db = db
        self._signer = signer
        self._hub_url = hub_url
        self.quorum = quorum  # oracle_quorum.RulingQuorum, or None: one operator closes disputes
        try:
            cap = int(os.environ.get("AIMARKET_MAX_OPEN_DISPUTES", "") or 2048)
        except ValueError:
            cap = 2048
        self._max_open = max(64, cap)

    # ── Filing ────────────────────────────────────────────────

    def file_by_buyer(self, dispute: Dispute) -> dict[str, Any]:
        """Take a dispute the buyer signed, about a call this hub served."""
        if not (dispute.signature and dispute.consumer_pubkey):
            raise DisputeError("a buyer's dispute needs signature and consumer_pubkey")
        if not self._signer.verify(dispute.consumer_pubkey, dispute.signature, dispute.canonical()):
            raise DisputeError("invalid consumer dispute signature")
        call = served_call(dispute.evidence, signer=self._signer, hub_url=self._hub_url, peers=self._db.list_peers())
        if dispute.invocation_id != call.nonce:
            raise DisputeError("invocation_id must be the nonce of the receipt in evidence", status=422)
        if dispute.provider_hub != call.provider_hub:
            raise DisputeError(f"provider_hub must be {call.provider_hub}: that hub signed this receipt", status=422)
        self._make_room(paid=call.price_usd > 0)
        return self._insert(dispute, BY_BUYER, call)

    def file_by_operator(self, dispute: Dispute) -> dict[str, Any]:
        """Take a dispute the operator files, signed with the hub's key. The operator answers for the
        call having happened: an answer that carried no binding can be disputed only this way."""
        dispute.dispute_id = secrets.token_hex(8)
        dispute.timestamp = _now()
        dispute.sign(self._signer).consumer_pubkey = self._signer.public_key_b64
        return self._insert(dispute, BY_OPERATOR, ServedCall(
            nonce=dispute.invocation_id, receipt_signer="", provider_hub=dispute.provider_hub))

    def _make_room(self, *, paid: bool) -> None:
        """Refuse when too many are open. The door asks for no account, so the number has to end
        somewhere, and a dispute already on file must not be lost to a newer one. Unpaid calls may fill
        half: they cost nothing to make and must not shut out a buyer who paid."""
        unpaid = "" if paid else " AND price_usd <= 0"
        limit = self._max_open if paid else self._max_open // 2
        row = self._db._conn.execute(
            f"SELECT COUNT(*) FROM reputation_disputes WHERE status = ?{unpaid}", (OPEN,)).fetchone()
        if row[0] >= limit:
            logger.warning("disputes: %d are open, the limit is %d; close some or raise "
                           "AIMARKET_MAX_OPEN_DISPUTES", row[0], limit)
            raise DisputeError("too many disputes are open here; try again later", status=503)

    def _insert(self, dispute: Dispute, mode: str, call: ServedCall) -> dict[str, Any]:
        row = (
            dispute.dispute_id, dispute.invocation_id, call.receipt_signer, dispute.provider_hub, call.product_id,
            call.capability_id, call.price_usd, dispute.consumer_hub, dispute.reason, _json(dispute.evidence),
            dispute.requested_slash_pct, dispute.timestamp, dispute.signature, dispute.consumer_pubkey, mode, _now(),
            OPEN,
        )
        # A connection of its own: on SQLite every thread shares the other one, and undoing a failed
        # write there takes back what another thread has not committed yet.
        with self._db._conn.get_connection() as conn:
            stored = conn.execute(
                "INSERT INTO reputation_disputes (dispute_id, invocation_id, receipt_signer, provider_hub, product_id, "
                "capability_id, price_usd, consumer_hub, reason, evidence_json, requested_slash_pct, signed_at, "
                "signature, consumer_pubkey, mode, filed_at, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING", row).rowcount
            conn.commit()
        if stored != 1:
            raise DisputeError("this dispute_id, or a dispute about this call, is already on file", status=409)
        return {"dispute_id": dispute.dispute_id, "status": "recorded", "mode": mode}

    # ── Closing ───────────────────────────────────────────────

    def close(self, dispute_id: str, outcome: str, note: str = "", signatures: Any = None) -> dict[str, Any]:
        """Close an open dispute, once. With an m-of-n quorum configured, enough authorities must have
        signed this very outcome and note (verdict_canonical)."""
        if self.quorum is not None:
            count = self.quorum.count(
                verdict_canonical(self._hub_url, dispute_id, outcome, note), signatures, self._signer)
            if not count["ok"]:
                raise DisputeError(
                    f"quorum_not_met: {count['valid_signers']} of the {count['threshold']} signatures needed", status=403)
        with self._db._conn.get_connection() as conn:
            closed = conn.execute(
                "UPDATE reputation_disputes SET status = ?, ruling_note = ?, ruling_signatures = ?, closed_at = ? "
                "WHERE dispute_id = ? AND status = ?",
                (outcome, note, json.dumps(signatures if self.quorum is not None else []), _now(), dispute_id, OPEN),
            ).rowcount
            conn.commit()
        row = self.get(dispute_id)
        if row is None:
            raise DisputeError("dispute not found", status=404)
        if closed != 1:
            raise DisputeError(f"already closed as {row['status']} at {row['closed_at']}", status=409)
        return row

    # ── Reading ───────────────────────────────────────────────

    def get(self, dispute_id: str, *, full: bool = False) -> dict[str, Any] | None:
        """One dispute. ``full`` adds what only the operator reads: the evidence and the signatures."""
        if not _DISPUTE_ID.fullmatch(dispute_id):
            return None
        extra = ("evidence_json", "requested_slash_pct", "signed_at", "signature", "consumer_pubkey",
                 "receipt_signer", "ruling_signatures") if full else ()
        row = self._db._conn.execute(
            f"SELECT {', '.join((_LIST_COLUMNS, *extra))} FROM reputation_disputes WHERE dispute_id = ?",
            (dispute_id,)).fetchone()
        if row is None:
            return None
        found = _row(row)
        for index, name in enumerate(extra, start=len(found)):
            found[name] = row[index]
        if full:
            found["evidence"] = json.loads(found.pop("evidence_json"))
            found["ruling_signatures"] = json.loads(found["ruling_signatures"])
        return found

    def entries(self, status: str = "", limit: int = 100) -> list[dict[str, Any]]:
        """Newest first, without the evidence."""
        where, params = (" WHERE status = ?", (status,)) if status else ("", ())
        rows = self._db._conn.execute(
            f"SELECT {_LIST_COLUMNS} FROM reputation_disputes{where} ORDER BY filed_at DESC, dispute_id LIMIT ?",
            (*params, limit)).fetchall()
        return [_row(r) for r in rows]

    def counts(self) -> dict[str, int]:
        rows = self._db._conn.execute("SELECT status, COUNT(*) FROM reputation_disputes GROUP BY status").fetchall()
        return {**dict.fromkeys((OPEN, *OUTCOMES), 0), **{r[0]: int(r[1]) for r in rows}}

    def confirmed(self, provider_hub: str) -> int:
        """How many disputes about this provider were confirmed: the only ones that count against it."""
        url = provider_hub.rstrip("/")
        return int(self._db._conn.execute(
            "SELECT COUNT(*) FROM reputation_disputes WHERE status = 'confirmed' AND provider_hub IN (?, ?)",
            (url, url + "/")).fetchone()[0])


def _row(row: Any) -> dict[str, Any]:
    return {name: row[index] for index, name in enumerate(_LIST_COLUMNS.split(", "))}


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
