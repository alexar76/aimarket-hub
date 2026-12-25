"""POST /reputation/events: only an admitted peer reports, and only with usable numbers.

The route asked for "a peers row with a key". An unauthenticated /federation/announce makes
a `pending` row, and the first crawl stores on it whatever key that address advertises, so a
stranger could sign events about any hub: ten of them moved a provider's trust score, which
this hub publishes in its signed manifest. The price was stored as received. A string or a
null then raised in TrustScorer for that provider: GET /reputation/<hub> answered 500 and the
crawl cycle ended at its trust refresh, before slash pulls and the assays that admit
newcomers.
"""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from aimarket_hub.api import create_app
from aimarket_hub.config import HubConfig
from aimarket_hub.crawler import Crawler
from aimarket_hub.database import HubDatabase
from aimarket_hub.models import Peer, ReputationEvent
from aimarket_hub.signing import Signer
from aimarket_hub.trust import TrustScorer

CONSUMER = "https://consumer.example.com"
PROVIDER = "https://provider.example.com"
URL = "/ai-market/v2/reputation/events"


def _hub(tmp_path, *, status: str = "active"):
    root = tmp_path / "hub"
    root.mkdir()
    config = HubConfig()
    config.db_path = str(root / "hub.db")
    config.signing_key_path = str(root / "key")
    db = HubDatabase(root / "hub.db")
    consumer_signer = Signer(root / "consumer_key")
    db.upsert_peer(Peer(url=CONSUMER, name="consumer", public_key=consumer_signer.public_key_b64),
                   status=status)
    db.upsert_peer(Peer(url=PROVIDER, name="provider", public_key="cHJvdmlkZXI="), status="active")
    app = create_app(config=config, db=db, signer=Signer(root / "key"))
    return app, db, consumer_signer, config


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _signed(signer: Signer, **fields) -> dict:
    """An event signed over exactly what the route reads back, whatever the values are."""
    event = {
        "type": "invocation_success",
        "provider_hub": PROVIDER,
        "consumer_hub": CONSUMER,
        "capability_id": "cap@v1",
        "timestamp": _now(),
        "price_usd": 0.4,
        "latency_ms": 120,
    }
    event.update(fields)
    canonical = (
        f"type:{event.get('type', '')}"
        f"|provider_hub:{event['provider_hub']}"
        f"|timestamp:{event.get('timestamp', '')}"
        f"|price_usd:{event.get('price_usd', 0)}"
        f"|latency_ms:{event.get('latency_ms', 0)}"
    )
    event["signature"] = {"algorithm": "ed25519", "value": signer.sign_canonical(canonical)}
    return event


@pytest.mark.parametrize("status", ["pending", "key_mismatch", "pq_key_mismatch"])
def test_a_peer_that_was_not_admitted_cannot_report(tmp_path, status):
    app, db, consumer, _ = _hub(tmp_path, status=status)
    before = TrustScorer(db).compute_score(PROVIDER)
    events = [_signed(consumer, capability_id=f"cap-{i}@v1", price_usd=0, latency_ms=i) for i in range(10)]
    with TestClient(app) as client:
        answer = client.post(URL, json={"events": events}).json()
    assert answer == {"received": 0, "rejected": 10, "replayed": 0}, answer
    assert db.reputation_events_for(PROVIDER, limit=50) == []
    assert TrustScorer(db).compute_score(PROVIDER) == before


def test_an_admitted_peer_still_reports(tmp_path):
    app, db, consumer, _ = _hub(tmp_path)
    with TestClient(app) as client:
        answer = client.post(URL, json={"events": [_signed(consumer)]}).json()
    assert answer == {"received": 1, "rejected": 0, "replayed": 0}, answer
    assert [e.price_usd for e in db.reputation_events_for(PROVIDER)] == [0.4]


@pytest.mark.parametrize("fields", [
    {"price_usd": "abc"},
    {"price_usd": None},
    {"price_usd": True},
    {"price_usd": -1},
    {"price_usd": 1000.01},
    {"price_usd": 1e12},
    {"price_usd": [1]},
    {"latency_ms": "fast"},
    {"latency_ms": None},
    {"latency_ms": -1},
    {"latency_ms": 12.5},
    {"latency_ms": 3_600_001},
    {"latency_ms": False},
], ids=lambda f: "{}={!r}".format(*next(iter(f.items()))))
def test_an_event_with_an_unusable_number_is_refused_though_it_is_signed(tmp_path, fields):
    app, db, consumer, _ = _hub(tmp_path)
    with TestClient(app) as client:
        answer = client.post(URL, json={"events": [_signed(consumer, **fields)]}).json()
    assert answer == {"received": 0, "rejected": 1, "replayed": 0}, answer
    assert db.reputation_events_for(PROVIDER) == []


@pytest.mark.parametrize("literal", ["Infinity", "-Infinity", "NaN"])
def test_a_non_finite_price_is_refused(tmp_path, literal):
    """Python's JSON reader accepts these three words, so they reach the route as floats."""
    app, db, consumer, _ = _hub(tmp_path)
    event = _signed(consumer, price_usd=float(literal.replace("Infinity", "inf").replace("NaN", "nan")))
    import json
    body = json.dumps({"events": [event]})  # allow_nan=True writes the bare words
    assert literal in body
    with TestClient(app) as client:
        answer = client.post(URL, content=body, headers={"content-type": "application/json"})
    assert answer.status_code == 200, answer.text
    assert answer.json() == {"received": 0, "rejected": 1, "replayed": 0}
    assert db.reputation_events_for(PROVIDER) == []


def test_the_bounds_themselves_are_accepted(tmp_path):
    app, db, consumer, _ = _hub(tmp_path)
    events = [
        _signed(consumer, capability_id="a@v1", price_usd=0, latency_ms=0),
        _signed(consumer, capability_id="b@v1", price_usd=1000, latency_ms=3_600_000),
        _signed(consumer, capability_id="c@v1", price_usd=1, latency_ms=7),
    ]
    with TestClient(app) as client:
        answer = client.post(URL, json={"events": events}).json()
    assert answer["received"] == 3, answer


@pytest.mark.parametrize("stored_price", ["abc", None, float("inf"), -5.0])
def test_a_bad_row_already_in_the_table_does_not_break_the_score(tmp_path, stored_price):
    """Rows written before the route checked its numbers are still there after an upgrade."""
    app, db, _, _ = _hub(tmp_path)
    db.record_reputation_event(ReputationEvent(
        event_type="invocation_success", provider_hub=PROVIDER, capability_id="old@v1",
        timestamp=_now(), price_usd=stored_price, latency_ms=1, consumer_hub=CONSUMER,
        signature='{"value": "old"}',
    ))
    assert len(db.reputation_events_for(PROVIDER)) == 1
    score = TrustScorer(db).compute_score(PROVIDER)
    assert 0.0 <= score <= 1.0
    with TestClient(app) as client:
        page = client.get("/ai-market/v2/reputation/" + PROVIDER)
    assert page.status_code == 200, page.text
    assert page.json()["hub_url"] == PROVIDER and len(page.json()["recent_events"]) == 1


def test_a_bad_row_among_good_ones_is_left_out_of_the_bond_estimate(tmp_path):
    _, db, _, _ = _hub(tmp_path)
    for i, price in enumerate(["abc", 2.0, None, 5.0]):
        db.record_reputation_event(ReputationEvent(
            event_type="invocation_success", provider_hub=PROVIDER, capability_id=f"c{i}@v1",
            timestamp=_now(), price_usd=price, latency_ms=1, consumer_hub=CONSUMER,
            signature=f'{{"value": "s{i}"}}',
        ))
    assert TrustScorer(db)._estimate_bond(PROVIDER) == 50.0
    assert TrustScorer(db)._estimate_bond("https://nobody.example.com") == 100.0


@pytest.mark.asyncio
async def test_one_peer_whose_score_cannot_be_computed_does_not_end_the_crawl_cycle(tmp_path):
    _, db, _, config = _hub(tmp_path)
    config.seed_hubs = ""
    signer = Signer(config.signing_key_path)
    scorer = TrustScorer(db)
    real = scorer.compute_score

    def failing(url: str) -> float:
        if url == PROVIDER:
            raise TypeError("'>' not supported between instances of 'str' and 'float'")
        return real(url)

    provider = db.get_peer(PROVIDER)
    provider.trust_score = 0.4321
    db.upsert_peer(provider, status="active")
    crawler = Crawler(config=config, db=db, signer=signer, trust_scorer=scorer)
    try:
        with patch.object(scorer, "compute_score", side_effect=failing):
            stats = await crawler.crawl()
    finally:
        await crawler.close()
    assert isinstance(stats, dict)
    # The peer keeps the score it had, and the peer after it in the list was still scored.
    assert db.get_peer(PROVIDER).trust_score == 0.4321
    assert db.get_peer(CONSUMER).trust_score == real(CONSUMER)
