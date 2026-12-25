"""Tests for TrustScorer — score computation, weights, edge cases."""

import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from aimarket_hub.database import HubDatabase
from aimarket_hub.models import InvocationStat, Peer, ReputationEvent
from aimarket_hub.trust import TrustScorer


def _recent_ts(days_ago: int = 5) -> str:
    """Rolling ISO timestamp inside the 30-day trust window."""
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


@pytest.fixture
def db():
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "test.db"
        database = HubDatabase(db_path)
        yield database
        database.close()


class TestTrustScorer:
    def test_local_hub_always_max_score(self, db):
        scorer = TrustScorer(db)
        score = scorer.compute_score("local")
        assert score == 1.0

    def test_unknown_hub_gets_low_score(self, db):
        scorer = TrustScorer(db)
        score = scorer.compute_score("https://unknown.example.com")
        assert 0.0 <= score <= 0.5  # Unknown, no data → low score

    def test_score_increases_with_successful_invocations(self, db):
        scorer = TrustScorer(db)
        hub = "https://good-hub.example.com"
        db.upsert_peer(Peer(
            url=hub, name="Good Hub",
            last_crawl="2026-01-01T00:00:00Z",  # Old hub
        ))

        # Record many successful invocations
        for i in range(50):
            db.record_invocation(InvocationStat(
                capability_id=f"cap{i}@v1",
                product_id=f"prod-{i}",
                source_hub=hub,
                price_usd=1.0,
                latency_ms=100,
                success=True,
                timestamp=_recent_ts(),
            ))

        score = scorer.compute_score(hub)
        assert score > 0.5, f"Expected > 0.5, got {score}"
        assert score < 1.0  # Not perfect without bond

    def test_score_decreases_with_failures(self, db):
        scorer = TrustScorer(db)
        hub = "https://bad-hub.example.com"
        db.upsert_peer(Peer(
            url=hub, name="Bad Hub",
            last_crawl="2026-05-01T00:00:00Z",
        ))

        # Record many failed invocations
        for i in range(20):
            db.record_invocation(InvocationStat(
                capability_id=f"cap{i}@v1",
                product_id=f"prod-{i}",
                source_hub=hub,
                price_usd=1.0,
                latency_ms=5000,
                success=False,
                timestamp=_recent_ts(),
            ))

        score = scorer.compute_score(hub)
        assert score < 0.4, f"Expected < 0.4, got {score}"

    def test_incomplete_input_does_not_look_like_a_miss(self, db):
        scorer = TrustScorer(db)
        hub = "https://atlas.example.com"
        db.upsert_peer(Peer(url=hub, name="ATLAS", last_crawl=_recent_ts(1)))
        for outcome in ("incomplete", "refused"):
            for _ in range(10):
                db.record_invocation(InvocationStat(
                    capability_id="atlas.nearest.read@v1",
                    product_id="atlas.products",
                    source_hub=hub,
                    price_usd=0,
                    latency_ms=800,
                    success=False,
                    outcome=outcome,
                    timestamp=_recent_ts(),
                ))
        for _ in range(20):
            db.record_invocation(InvocationStat(
                capability_id="atlas.nearest.read@v1",
                product_id="atlas.products",
                source_hub=hub,
                price_usd=0.03,
                latency_ms=200,
                success=True,
                outcome="ok",
                timestamp=_recent_ts(),
            ))
        details_rate = scorer._compute_success_rate(hub)
        assert details_rate == 1.0
        fail_hub = "https://misses.example.com"
        db.upsert_peer(Peer(url=fail_hub, name="Misses", last_crawl=_recent_ts(1)))
        for _ in range(20):
            db.record_invocation(InvocationStat(
                capability_id="atlas.nearest.read@v1",
                product_id="atlas.products",
                source_hub=fail_hub,
                price_usd=0.03,
                latency_ms=200,
                success=False,
                outcome="fail",
                timestamp=_recent_ts(),
            ))
        assert scorer.compute_score(hub) > scorer.compute_score(fail_hub)

    def test_high_volume_increases_score(self, db):
        scorer = TrustScorer(db)
        hub = "https://high-volume.example.com"
        db.upsert_peer(Peer(
            url=hub, name="High Volume",
            last_crawl="2026-01-01T00:00:00Z",
        ))

        # High volume, high success
        for i in range(100):
            db.record_invocation(InvocationStat(
                capability_id=f"cap{i}@v1",
                product_id=f"prod-{i}",
                source_hub=hub,
                price_usd=10.0,  # High per-call price
                latency_ms=100,
                success=True,
                timestamp=_recent_ts(),
            ))

        score = scorer.compute_score(hub)
        assert score > 0.6, f"Expected > 0.6, got {score}"

    def test_empty_hub_neutral_score(self, db):
        scorer = TrustScorer(db)
        hub = "https://new-hub.example.com"
        db.upsert_peer(Peer(
            url=hub, name="New Hub",
            last_crawl=_recent_ts(1),
        ))

        score = scorer.compute_score(hub)
        # New hub with no data gets a low-but-not-zero score
        assert 0.1 <= score <= 0.5, f"Expected 0.1-0.5, got {score}"

    def test_score_details_includes_breakdown(self, db):
        scorer = TrustScorer(db)
        details = scorer.score_details("https://test.example.com")
        assert "trust_score" in details
        assert "weights" in details
        assert "provider_hub" in details
        assert details["weights"]["age"] == 0.2
        assert details["weights"]["bond"] == 0.3
        assert details["weights"]["success_rate"] == 0.35
        assert details["weights"]["volume"] == 0.15

    def test_score_bounded_0_to_1(self, db):
        scorer = TrustScorer(db)
        for hub in ["local", "https://good.example.com", "https://bad.example.com", "https://new.example.com"]:
            if hub != "local":
                db.upsert_peer(Peer(url=hub, name=hub, last_crawl="2026-05-01T00:00:00Z"))
            score = scorer.compute_score(hub)
            assert 0.0 <= score <= 1.0, f"Score {score} out of bounds for {hub}"

    def test_reputation_events_affect_score(self, db):
        scorer = TrustScorer(db)
        hub = "https://reputed.example.com"
        db.upsert_peer(Peer(url=hub, name="Reputed", last_crawl="2026-01-01T00:00:00Z"))

        # Add reputation events
        for i in range(10):
            db.record_reputation_event(ReputationEvent(
                event_type="invocation_success",
                provider_hub=hub,
                capability_id=f"cap{i}@v1",
                timestamp=_recent_ts(),
                price_usd=5.0,
                latency_ms=100,
                consumer_hub="local",
                signature="test_sig",
            ))

        # Add invocations (these directly affect score)
        for i in range(30):
            db.record_invocation(InvocationStat(
                capability_id=f"cap{i}@v1",
                product_id=f"prod-{i}",
                source_hub=hub,
                price_usd=1.0,
                latency_ms=100,
                success=True,
                timestamp=_recent_ts(),
            ))

        score = scorer.compute_score(hub)
        assert score > 0.4, f"Expected > 0.4 with reputation events and invocations, got {score}"


class TestAgeFactor:
    """The age part of the score is how long this hub has known the peer."""

    @staticmethod
    def _stamp(days_ago: float, shape: str = "%Y-%m-%dT%H:%M:%SZ") -> str:
        return time.strftime(shape, time.gmtime(time.time() - days_ago * 86400))

    def _age_part(self, db, url: str) -> float:
        """Score of a peer with no calls: 0.2*age + 0.3*0.5 (assumed bond) + 0.35*success
        + 0.15*volume, where success and volume are the same for every such peer."""
        return TrustScorer(db).compute_score(url)

    def test_a_peer_known_for_a_year_outscores_one_met_today_whatever_their_last_crawl(self, db):
        old, new = "https://old.example.com", "https://new.example.com"
        # The old peer was crawled a minute ago, the new one has never been reached.
        db.upsert_peer(Peer(url=old, name="old", first_seen=self._stamp(365), last_crawl=self._stamp(0.001)))
        db.upsert_peer(Peer(url=new, name="new", first_seen=self._stamp(0), last_crawl=""))
        assert self._age_part(db, old) > self._age_part(db, new)
        assert round(self._age_part(db, old) - self._age_part(db, new), 3) == round(0.2 * (1.0 - 0.1), 3)

    def test_going_dark_does_not_raise_the_score(self, db):
        healthy, dark = "https://healthy.example.com", "https://dark.example.com"
        first = self._stamp(30)
        db.upsert_peer(Peer(url=healthy, name="h", first_seen=first, last_crawl=self._stamp(0.01)))
        db.upsert_peer(Peer(url=dark, name="d", first_seen=first, last_crawl=self._stamp(29)))
        assert self._age_part(db, healthy) == self._age_part(db, dark)

    def test_both_stored_shapes_of_first_seen_read_the_same(self, db):
        a, b = "https://a.example.com", "https://b.example.com"
        db.upsert_peer(Peer(url=a, name="a", first_seen=self._stamp(200)))
        db.upsert_peer(Peer(url=b, name="b", first_seen=self._stamp(200, "%Y-%m-%d %H:%M:%S")))
        assert self._age_part(db, a) == self._age_part(db, b)
        assert self._age_part(db, a) > self._age_part(db, "https://unknown.example.com")

    def test_the_stamp_is_read_as_utc(self, monkeypatch):
        from aimarket_hub.trust import _utc_seconds
        assert _utc_seconds("1970-01-02T00:00:00Z") == 86400.0
        assert _utc_seconds("1970-01-02 00:00:00") == 86400.0
        for junk in ("", "yesterday", None, "2026-13-45T00:00:00Z"):
            assert _utc_seconds(junk) is None

    def test_an_unreadable_or_future_first_seen_counts_as_new(self, db):
        junk, future = "https://junk.example.com", "https://future.example.com"
        db.upsert_peer(Peer(url=junk, name="j", first_seen="not a date"))
        db.upsert_peer(Peer(url=future, name="f", first_seen=self._stamp(-400)))
        unknown = self._age_part(db, "https://unknown.example.com")
        assert self._age_part(db, junk) == unknown
        assert self._age_part(db, future) == unknown

