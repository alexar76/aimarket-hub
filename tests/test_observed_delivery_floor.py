"""Observed seller delivery floor (spec §2.7): buyer-set vet402 record filtering on search."""

from __future__ import annotations

import asyncio
import calendar
import copy
import json
import os
import time
import types
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aimarket_hub import observed_sellers as obs
from aimarket_hub.api import create_app
from aimarket_hub.config import HubConfig
from aimarket_hub.database import HubDatabase
from aimarket_hub.signing import Signer

FIXTURES = Path(__file__).parent / "fixtures" / "vet402_check"
NOW = calendar.timegm((2026, 12, 25, 10, 0, 0))
ADMIN_TOKEN = "test-admin-token-not-for-production"
ADMIN = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
SELLER = "https://seller.example"
PAY_TO = "0x1111111111111111111111111111111111111111"
USDC_BASE = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
CONSENT = {"by": "contact@seller.example", "at": "2026-10-30", "how": "email"}
ROUTES = {
    "fresh": ("https://api.exa.ai/search", "POST", "eip155:8453"),
    "stale": ("https://modelmarket.dev/x402/weather-now", "POST", "eip155:8453"),
    "none": ("https://agents.aigora.org/.well-known/x402", "GET", "eip155:8453"),
    "failed": ("https://agentres.dev/api/wait-times", "GET", "eip155:8453"),
}


def _agree(db, origin: str = SELLER):
    """The seller is listed and agreed to outside records next to its routes."""
    db.upsert_observed_seller(
        origin, consent={**CONSENT, obs.DELIVERY_RECORD_CONSENT: {"by": CONSENT["by"], "at": "2026-12-27"}},
    )
    return db


def _agreed_db(*args, **kwargs):
    return _agree(HubDatabase(*args, **kwargs))


def _load(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def _route_row(url: str, method: str, network: str, description: str) -> dict:
    return {
        "tier": "observed",
        "url": url,
        "method": method,
        "seller": SELLER,
        "seller_name": "Seller",
        "description": description,
        "price_usd": 0.01,
        "amount_atomic": "10000",
        "asset": USDC_BASE,
        "network": network,
        "pay_to": PAY_TO,
        "x402_version": 2,
        "observed_at": "2026-12-25T09:00:00.000Z",
        "observed_by": "https://hub.test",
        "signed_by_seller": False,
        "how_to_buy": obs.HOW_TO_BUY,
        "outside_checks": obs.outside_checks(url, method, network),
    }


@contextmanager
def _hub(monkeypatch, tmp_path, *, floor_on: bool = False):
    import aimarket_hub.crawler as crawler

    monkeypatch.setenv("AIMARKET_ADMIN_TOKEN", ADMIN_TOKEN)
    monkeypatch.setenv("AIMARKET_FEDERATION_ASSAY", "0")
    monkeypatch.setenv("AIMARKET_AUTO_CRAWL", "0")
    monkeypatch.setenv("AIMARKET_OBSERVED_DELIVERY_FLOOR", "1" if floor_on else "0")
    monkeypatch.setattr(crawler, "_url_is_safe", lambda url: url.startswith("https://"))
    # The recorded answers are of 25 December 2026: read by the real clock, every record here is
    # out of date twelve hours later and the "fresh" delivery is past 30 days on 28 December.
    clock = types.SimpleNamespace(**{k: v for k, v in vars(time).items() if not k.startswith("__")})
    clock.time = lambda: float(NOW)
    monkeypatch.setattr(obs, "time", clock)
    config = HubConfig()
    config.db_path = str(tmp_path / "hub.db")
    config.signing_key_path = str(tmp_path / "key")
    config.hub_url = "https://hub.test"
    db = _agreed_db(tmp_path / "hub.db")
    # Seed cached vet402 rows for the monkeypatched served routes.
    for key in ("fresh", "stale", "none", "failed"):
        url, method, network = ROUTES[key]
        failed = key == "failed"
        db.save_observed_delivery_record(
            url,
            method,
            record=obs.parse_vet402_check(_load(key), url=url, method=method, network=network) or {},
            read_at="2026-12-25T08:00:00.000Z",
            read_failed=failed,
            rules_version=_load(key).get("rules_version", ""),
        )
    monkeypatch.setattr(
        obs,
        "served_routes",
        lambda sellers, **kwargs: [
            _route_row(*ROUTES["fresh"], "fresh exa search text"),
            _route_row(*ROUTES["stale"], "weather now conditions"),
            _route_row(*ROUTES["none"], "aigora discovery host"),
            _route_row(*ROUTES["failed"], "wait times agent resource"),
        ],
    )
    app = create_app(config=config, db=db, signer=Signer(tmp_path / "key"))
    with TestClient(app) as client:
        yield client, db


def test_setting_zero_keeps_search_unchanged_without_params(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path, floor_on=False) as (client, _db):
        base = client.get("/ai-market/v2/search", params={"intent": ""}).json()
        assert "observed_delivery_floor" not in base
        assert "outside_records_note" not in base
        again = client.get("/ai-market/v2/search", params={"intent": ""}).json()
        base["search"].pop("latency_ms", None)
        again["search"].pop("latency_ms", None)
        assert again == base


def test_setting_zero_with_params_notes_not_applied(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path, floor_on=False) as (client, _db):
        r = client.get(
            "/ai-market/v2/search",
            params={"intent": "weather", "delivery_max_age_days": 30},
        ).json()
        meta = r["observed_delivery_floor"]
        assert meta["applied"] is False
        assert "ignored" in meta["note"]
        assert len(client.get("/ai-market/v2/search", params={"intent": ""}).json()["observed"]) == 4


def test_no_floor_params_same_order_and_count(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path, floor_on=True) as (client, _db):
        a = client.get("/ai-market/v2/search", params={"intent": ""}).json()["observed"]
        b = client.get("/ai-market/v2/search", params={"intent": ""}).json()["observed"]
        assert [row["url"] for row in a] == [row["url"] for row in b]
        assert len(a) == 4
        assert "observed_delivery_floor" not in client.get("/ai-market/v2/search").json()


@pytest.mark.parametrize(
    "url,state",
    [
        (ROUTES["fresh"][0], "meets_floor"),
        (ROUTES["stale"][0], "below_floor"),
        (ROUTES["none"][0], "no_paid_test"),
    ],
)
def test_four_states_on_search(monkeypatch, tmp_path, url, state):
    with _hub(monkeypatch, tmp_path, floor_on=True) as (client, _db):
        found = client.get(
            "/ai-market/v2/search",
            params={
                "intent": "",
                "delivery_max_age_days": 30,
                "include_observed_no_paid_test": True,
            },
        ).json()
        if state == "below_floor":
            assert found["observed_delivery_floor"]["observed_excluded"]["below_floor"] >= 1
            return
        row = next(r for r in found["observed"] if r["url"] == url)
        assert row["delivery_record"]["state"] == state


def test_record_not_read_after_failed_refresh(monkeypatch, tmp_path):
    url, method, network = ROUTES["failed"]
    db = _agreed_db(tmp_path / "hub.db")
    db.save_observed_delivery_record(
        url,
        method,
        record=obs.parse_vet402_check(_load("failed"), url=url, method=method, network=network) or {},
        read_at="2026-12-25T08:00:00.000Z",
        read_failed=True,
        rules_version="x",
    )
    params = obs.DeliveryFloorParams(max_age_days=30)
    row = _route_row(url, method, network, "wait")
    kept, excluded = obs.apply_delivery_floor([row], params, db, now=NOW)
    assert kept == []
    assert excluded["record_not_read"] == 1


def test_include_flags_pass_no_paid_test_and_record_not_read(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path, floor_on=True) as (client, _db):
        tight = client.get(
            "/ai-market/v2/search",
            params={"intent": "", "delivery_max_age_days": 30},
        ).json()
        assert ROUTES["none"][0] not in {r["url"] for r in tight["observed"]}
        loose = client.get(
            "/ai-market/v2/search",
            params={
                "intent": "",
                "delivery_max_age_days": 30,
                "include_observed_no_paid_test": True,
                "include_observed_record_not_read": True,
            },
        ).json()
        urls = {r["url"] for r in loose["observed"]}
        assert ROUTES["none"][0] in urls
        assert ROUTES["failed"][0] in urls


class _VetCounter:
    def __init__(self, responses: dict[str, dict]):
        self.responses = responses
        self.calls: list[str] = []

    async def __call__(self, method, url, headers, max_bytes, json_body):
        self.calls.append(url)
        spec = self.responses.get(url, {"status": 200, "json": _load("fresh"), "headers": {}})
        return spec


def _run(coro):
    import asyncio

    return asyncio.run(coro)


def test_refresh_stops_at_first_402_and_counts_calls(monkeypatch, tmp_path):
    monkeypatch.setenv("AIMARKET_OBSERVED_DELIVERY_FLOOR", "1")
    db = _agreed_db(tmp_path / "hub.db")
    routes = [
        _route_row(*ROUTES["fresh"], "a"),
        _route_row(*ROUTES["stale"], "b"),
    ]
    fresh_url = obs.outside_checks(*ROUTES["fresh"][:2], ROUTES["fresh"][2])[0]["url"]
    stale_url = obs.outside_checks(*ROUTES["stale"][:2], ROUTES["stale"][2])[0]["url"]
    counter = _VetCounter({
        fresh_url: {"status": 200, "json": _load("fresh"), "headers": {}},
        stale_url: {"status": 402, "json": None, "headers": {}},
    })
    summary = _run(obs.refresh_delivery_records_due(db, request=counter, now=NOW, routes=routes))
    assert summary["halted"] == 402
    assert len(counter.calls) == 2


def test_refresh_stops_at_first_429_and_counts_calls(monkeypatch, tmp_path):
    monkeypatch.setenv("AIMARKET_OBSERVED_DELIVERY_FLOOR", "1")
    db = _agreed_db(tmp_path / "hub.db")
    routes = [
        _route_row(*ROUTES["fresh"], "a"),
        _route_row(*ROUTES["stale"], "b"),
        _route_row(*ROUTES["none"], "c"),
    ]
    fresh_url = obs.outside_checks(*ROUTES["fresh"][:2], ROUTES["fresh"][2])[0]["url"]
    stale_url = obs.outside_checks(*ROUTES["stale"][:2], ROUTES["stale"][2])[0]["url"]
    counter = _VetCounter({
        fresh_url: {"status": 200, "json": _load("fresh"), "headers": {}},
        stale_url: {"status": 429, "json": None, "headers": {}},
    })
    summary = _run(obs.refresh_delivery_records_due(db, request=counter, now=NOW, routes=routes))
    assert summary["halted"] == 429
    assert len(counter.calls) == 2


def test_prior_record_survives_failed_read(monkeypatch, tmp_path):
    monkeypatch.setenv("AIMARKET_OBSERVED_DELIVERY_FLOOR", "1")
    url, method, network = ROUTES["fresh"]
    db = _agreed_db(tmp_path / "hub.db")
    parsed = obs.parse_vet402_check(_load("fresh"), url=url, method=method, network=network)
    db.save_observed_delivery_record(
        url, method, record=parsed or {}, read_at="2026-12-20T08:00:00.000Z",
        read_failed=False, rules_version="old",
    )
    check_url = obs.outside_checks(url, method, network)[0]["url"]
    counter = _VetCounter({check_url: {"status": 503, "json": None, "headers": {}}})
    _run(obs.refresh_delivery_records_due(db, request=counter, now=NOW, routes=[_route_row(url, method, network, "")]))
    row = db.get_observed_delivery_record(url, method)
    assert row["read_failed"] is True
    assert row["read_at"] == "2026-12-20T08:00:00.000Z"
    assert row["record"]["delivery"]["paid_attempts"] == 2


def test_record_older_than_two_intervals_is_not_used(monkeypatch, tmp_path):
    monkeypatch.setenv("AIMARKET_OBSERVED_DELIVERY_RECORD_INTERVAL_S", "3600")
    url, method, network = ROUTES["fresh"]
    db = _agreed_db(tmp_path / "hub.db")
    parsed = obs.parse_vet402_check(_load("fresh"), url=url, method=method, network=network)
    old = NOW - obs.delivery_record_ttl_s() - 10
    db.save_observed_delivery_record(
        url,
        method,
        record=parsed or {},
        read_at=obs._now_iso(old),
        read_failed=False,
        rules_version="old",
    )
    state = obs.classify_delivery_floor(
        parsed,
        params=obs.DeliveryFloorParams(max_age_days=30),
        now=NOW,
        read_at=obs._now_iso(old),
        read_failed=False,
    )
    assert state == "record_not_read"


def test_wrong_method_or_network_answer_is_not_stored(monkeypatch, tmp_path):
    url, method, network = ROUTES["fresh"]
    body = copy.deepcopy(_load("fresh"))
    body["method"] = "GET"
    assert obs.parse_vet402_check(body, url=url, method=method, network=network) is None
    body = copy.deepcopy(_load("fresh"))
    body["verified_terms"]["network"] = "eip155:1"
    assert obs.parse_vet402_check(body, url=url, method=method, network=network) is None


def test_malformed_and_oversize_and_type_mismatch(monkeypatch):
    url, method, network = ROUTES["fresh"]
    assert obs.parse_vet402_check("not-json", url=url, method=method, network=network) is None
    bad = {"canonical_url": url, "method": method, "delivery": "nope", "not_in_catalog": False}
    assert obs.parse_vet402_check(bad, url=url, method=method, network=network) is not None
    params = obs.DeliveryFloorParams(max_age_days=30, min_paid=2, min_rate=0.5)
    delivery = {"paid_attempts": "2", "delivered": 2}
    state = obs.classify_delivery_floor(
        {"evidence_age": {"last_paid_test_at": "x", "last_delivered_at": "2026-12-25T00:00:00Z"},
         "delivery": delivery, "not_in_catalog": False},
        params=params,
        now=NOW,
        read_at="2026-12-25T08:00:00.000Z",
    )
    assert state == "record_not_read"


def test_alternatives_and_promo_fields_not_in_delivery_record(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path, floor_on=True) as (client, _db):
        found = client.get(
            "/ai-market/v2/search",
            params={"intent": "fresh", "delivery_max_age_days": 30},
        ).json()
        blob = json.dumps(found)
        assert '"alternatives"' not in blob
        assert '"next_action"' not in blob
        assert blob.count('"recommendation"') == 0
        assert '"watch"' not in blob


def test_excluded_counts_and_limit_after_floor(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path, floor_on=True) as (client, _db):
        found = client.get(
            "/ai-market/v2/search",
            params={"intent": "", "delivery_max_age_days": 30, "limit": 1},
        ).json()
        assert found["observed_delivery_floor"]["observed_excluded"]["below_floor"] >= 1
        assert len(found["observed"]) == 1


def test_interval_skips_second_read_in_same_cycle(monkeypatch, tmp_path):
    monkeypatch.setenv("AIMARKET_OBSERVED_DELIVERY_FLOOR", "1")
    db = _agreed_db(tmp_path / "hub.db")
    route = _route_row(*ROUTES["fresh"], "a")
    check_url = route["outside_checks"][0]["url"]
    counter = _VetCounter({check_url: {"status": 200, "json": _load("fresh"), "headers": {}}})
    t0 = NOW
    _run(obs.refresh_delivery_records_due(db, request=counter, now=t0, routes=[route]))
    _run(obs.refresh_delivery_records_due(db, request=counter, now=t0 + 100, routes=[route]))
    assert len(counter.calls) == 1


def test_invalid_floor_params_are_input_errors(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path, floor_on=True) as (client, _db):
        assert client.get("/ai-market/v2/search", params={"delivery_max_age_days": 0}).status_code == 422
        assert client.get("/ai-market/v2/search", params={"delivery_min_paid": 2}).status_code == 422
        assert client.get("/ai-market/v2/search", params={"delivery_min_rate": 1.5}).status_code == 422


def test_no_outside_records_note_without_floor_filter_params(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path, floor_on=True) as (client, _db):
        body = client.get("/ai-market/v2/search", params={"intent": ""}).json()
        assert "outside_records_note" not in body
        with_note = client.get(
            "/ai-market/v2/search",
            params={"intent": "", "delivery_max_age_days": 30},
        ).json()
        assert "outside_records_note" in with_note


def test_include_only_params_note_is_not_setting_off(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path, floor_on=True) as (client, _db):
        meta = client.get(
            "/ai-market/v2/search",
            params={"intent": "", "include_observed_no_paid_test": True},
        ).json()["observed_delivery_floor"]
        assert meta["applied"] is False
        assert "off" not in meta["note"].lower()
        assert "delivery_max_age_days" in meta["note"]


def test_network_unmatched_fixture_is_no_paid_test(monkeypatch, tmp_path):
    url, method, network = ROUTES["fresh"]
    body = _load("network_unmatched")
    parsed = obs.parse_vet402_check(body, url=url, method=method, network=network)
    assert parsed is not None
    assert parsed.get("network_unmatched") is True
    state = obs.classify_delivery_floor(
        parsed,
        params=obs.DeliveryFloorParams(max_age_days=30),
        now=NOW,
        read_at="2026-12-25T08:00:00.000Z",
    )
    assert state == "no_paid_test"


def test_future_evidence_timestamps_are_record_not_read(monkeypatch):
    url, method, network = ROUTES["fresh"]
    record = obs.parse_vet402_check(_load("fresh"), url=url, method=method, network=network)
    assert record is not None
    record["evidence_age"]["last_delivered_at"] = "2099-01-01T00:00:00Z"
    state = obs.classify_delivery_floor(
        record,
        params=obs.DeliveryFloorParams(max_age_days=30),
        now=NOW,
        read_at="2026-12-25T08:00:00.000Z",
    )
    assert state == "record_not_read"


def test_verified_pay_to_true_when_any_entry_matches(monkeypatch):
    record = {
        "verified_pay_to_by_network": [
            {"network": "eip155:8453", "pay_to": "0x" + "a" * 40},
            {"network": "eip155:8453", "pay_to": PAY_TO},
        ],
    }
    route = {"url": "https://seller.example/x", "method": "POST", "network": "eip155:8453", "pay_to": PAY_TO}
    public = obs._delivery_record_public(route, record=record, state="meets_floor", read_at="", now=NOW)
    assert public["verified_pay_to_on_network"] is True


def test_parsed_record_keeps_only_floor_fields(monkeypatch):
    url, method, network = ROUTES["fresh"]
    parsed = obs.parse_vet402_check(_load("fresh"), url=url, method=method, network=network)
    assert parsed is not None
    blob = json.dumps(parsed)
    assert "max_recommendation" not in blob
    assert '"tier"' not in blob
    assert "paid_attempts" in blob


def test_apply_delivery_floor_treats_db_errors_as_record_not_read(monkeypatch, tmp_path):
    class _BrokenDb:
        def list_observed_sellers(self):
            return [{"origin": SELLER, "consent": {obs.DELIVERY_RECORD_CONSENT: {"by": "x", "at": "y"}}}]

        def get_observed_delivery_record(self, *_a, **_kw):
            raise RuntimeError("db down")

    row = _route_row(*ROUTES["fresh"], "x")
    kept, excluded = obs.apply_delivery_floor(
        [row], obs.DeliveryFloorParams(max_age_days=30), _BrokenDb(), now=NOW,
    )
    assert kept == []
    assert excluded["record_not_read"] == 1


def test_second_refresh_after_402_skips_until_attempted_interval(monkeypatch, tmp_path):
    monkeypatch.setenv("AIMARKET_OBSERVED_DELIVERY_RECORD_INTERVAL_S", "3600")
    monkeypatch.setenv("AIMARKET_OBSERVED_DELIVERY_FLOOR", "1")
    db = _agreed_db(tmp_path / "hub.db")
    route = _route_row(*ROUTES["fresh"], "a")
    check_url = route["outside_checks"][0]["url"]
    counter = _VetCounter({check_url: {"status": 402, "json": None, "headers": {}}})
    _run(obs.refresh_delivery_records_due(db, request=counter, now=NOW, routes=[route]))
    assert len(counter.calls) == 1
    _run(obs.refresh_delivery_records_due(db, request=counter, now=NOW + 30, routes=[route]))
    assert len(counter.calls) == 1


def test_402_marks_read_failed_and_keeps_prior_read_at(monkeypatch, tmp_path):
    monkeypatch.setenv("AIMARKET_OBSERVED_DELIVERY_FLOOR", "1")
    url, method, network = ROUTES["fresh"]
    db = _agreed_db(tmp_path / "hub.db")
    parsed = obs.parse_vet402_check(_load("fresh"), url=url, method=method, network=network)
    db.save_observed_delivery_record(
        url, method, record=parsed or {}, read_at="2026-12-20T08:00:00.000Z",
        read_failed=False, rules_version="old", attempted_at="2026-12-20T08:00:00.000Z",
    )
    check_url = obs.outside_checks(url, method, network)[0]["url"]
    counter = _VetCounter({check_url: {"status": 402, "json": None, "headers": {}}})
    _run(obs.refresh_delivery_records_due(db, request=counter, now=NOW, routes=[_route_row(url, method, network, "")]))
    row = db.get_observed_delivery_record(url, method)
    assert row["read_failed"] is True
    assert row["read_at"] == "2026-12-20T08:00:00.000Z"
    assert row["attempted_at"]


def test_halt_persists_across_new_db_connection(monkeypatch, tmp_path):
    monkeypatch.setenv("AIMARKET_OBSERVED_DELIVERY_FLOOR", "1")
    path = tmp_path / "hub.db"
    db = _agreed_db(path)
    route = _route_row(*ROUTES["fresh"], "a")
    check_url = route["outside_checks"][0]["url"]
    counter = _VetCounter({check_url: {"status": 429, "json": None, "headers": {"Retry-After": "7200"}}})
    _run(obs.refresh_delivery_records_due(db, request=counter, now=NOW, routes=[route]))
    db2 = HubDatabase(path)
    counter2 = _VetCounter({check_url: {"status": 200, "json": _load("fresh"), "headers": {}}})
    summary = _run(obs.refresh_delivery_records_due(db2, request=counter2, now=NOW + 60, routes=[route]))
    assert summary["read"] == 0
    assert len(counter2.calls) == 0


def test_prune_drops_cache_for_unserved_route(monkeypatch, tmp_path):
    monkeypatch.setenv("AIMARKET_OBSERVED_DELIVERY_FLOOR", "1")
    db = _agreed_db(tmp_path / "hub.db")
    url, method, network = ROUTES["fresh"]
    parsed = obs.parse_vet402_check(_load("fresh"), url=url, method=method, network=network)
    db.save_observed_delivery_record(
        url, method, record=parsed or {}, read_at="2026-12-25T08:00:00.000Z",
        read_failed=False, rules_version="x",
    )
    _run(obs.refresh_delivery_records_due(db, now=NOW, routes=[]))
    assert db.get_observed_delivery_record(url, method) is None


def test_delete_observed_seller_like_does_not_hit_other_tld(monkeypatch, tmp_path):
    db = _agreed_db(tmp_path / "hub.db")
    keep_url, keep_method = "https://a.com/route", "GET"
    drop_url, drop_method = "https://a.co/route", "POST"
    for u, m in ((keep_url, keep_method), (drop_url, drop_method)):
        db.save_observed_delivery_record(u, m, record={}, read_at="", read_failed=False, rules_version="")
    db.delete_observed_seller("https://a.co")
    assert db.get_observed_delivery_record(keep_url, keep_method) is not None
    assert db.get_observed_delivery_record(drop_url, drop_method) is None


def test_delivery_record_names_the_exact_url_the_hub_reads(monkeypatch, tmp_path):
    monkeypatch.setenv("AIMARKET_OBSERVED_DELIVERY_FLOOR", "1")
    from aimarket_hub.database import HubDatabase

    db = _agreed_db(str(tmp_path / "hub.db"))
    route = {"url": "https://seller.example/x", "method": "POST", "network": "eip155:8453", "pay_to": "",
             "seller": SELLER}
    asked = []

    async def request(method, url, headers, max_bytes, json_body):
        asked.append(url)
        return {"status": 200, "json": {"not_in_catalog": True, "rules_version": "r"}, "headers": {}}

    asyncio.run(obs.refresh_delivery_records_due(db, request=request, routes=[route]))
    params = obs.parse_delivery_floor_params(max_age_days=30, include_no_paid_test=True)
    kept, _ = obs.apply_delivery_floor([route], params, db)
    assert [kept[0]["delivery_record"]["check"]] == asked
    assert asked[0].endswith("&network=eip155%3A8453")


# ── added when the pull request was taken in ─────────────────────────


def _parse(body, *, url=ROUTES["fresh"][0], method="POST", network="eip155:8453"):
    return obs.parse_vet402_check(body, url=url, method=method, network=network)


def test_paid_tests_on_another_or_an_unnamed_network_are_not_this_routes_record():
    other = {**_load("fresh"), "verified_terms": None,
             "l1_purchases": [{"network": "solana:x"}],
             "verified_pay_to_by_network": [{"network": "eip155:1", "pay_to": PAY_TO}]}
    assert _parse(other) is None
    assert _parse({**other, "l1_purchases": [], "verified_pay_to_by_network": []}) is None


def test_a_route_paid_and_never_delivered_is_judged_not_unread():
    body = _load("failed")
    url, method, network = ROUTES["failed"]
    body["verified_terms"], body["verified_pay_to_by_network"] = None, []
    body["evidence_age"]["last_delivered_at"] = None
    record = _parse(body, url=url, method=method, network=network)
    assert record is not None
    state = obs.classify_delivery_floor(record, params=obs.DeliveryFloorParams(max_age_days=30),
                                        now=NOW, read_at="2026-12-25T08:00:00.000Z")
    assert state == "below_floor"


def test_a_listed_route_without_paid_tests_needs_no_network():
    body = {"canonical_url": ROUTES["fresh"][0], "method": "POST", "not_in_catalog": False,
            "evidence_age": None, "delivery": {"paid_attempts": 0, "delivered": 0, "window_days": 30}}
    record = _parse(body)
    assert record is not None
    assert obs.classify_delivery_floor(record, params=obs.DeliveryFloorParams(max_age_days=30), now=NOW,
                                       read_at="2026-12-25T08:00:00.000Z") == "no_paid_test"


def test_an_answer_without_a_method_or_for_another_route_is_refused():
    assert _parse({k: v for k, v in _load("fresh").items() if k != "method"}) is None
    assert _parse({"not_in_catalog": True, "canonical_url": "https://other.example/x"}) is None
    assert _parse({"not_in_catalog": True, "method": "GET"}) is None
    assert _parse(_load("none"))["not_in_catalog"] is True


def test_more_deliveries_than_purchases_is_not_a_record():
    record = _parse(_load("fresh"))
    record["delivery"].update(paid_attempts=1, delivered=10**400)
    state = obs.classify_delivery_floor(record, params=obs.DeliveryFloorParams(min_paid=1, min_rate=0.9),
                                        now=NOW, read_at="2026-12-25T08:00:00.000Z")
    assert state == "record_not_read"


@pytest.mark.parametrize("value,wait_s", [
    ("9" * 20, 86_400), ("9" * 400, 86_400), ("86401", 86_400), ("30000", 30_000),
    ("5", 21_600), ("\u00b2", 21_600), ("soon", 21_600), ("", 21_600),
    ("Fri, 25 Dec 2026 18:00:00 GMT", 28_800), ("Fri, 25 Dec 2099 18:00:00 GMT", 86_400),
])
def test_every_retry_after_leaves_a_stop_of_at_most_a_day(monkeypatch, tmp_path, value, wait_s):
    monkeypatch.setenv("AIMARKET_OBSERVED_DELIVERY_FLOOR", "1")
    db = _agreed_db(tmp_path / "hub.db")
    route = _route_row(*ROUTES["fresh"], "a")
    calls = []

    async def request(*args):
        calls.append(args[1])
        return {"status": 429, "json": None, "headers": {"retry-after": value}}

    summary = _run(obs.refresh_delivery_records_due(db, request=request, now=NOW, routes=[route]))
    assert summary["halted"] == 429
    assert obs._parse_iso(db.delivery_reads_halted_until()) == NOW + wait_s
    _run(obs.refresh_delivery_records_due(db, request=request, now=NOW + wait_s - 1, routes=[route]))
    assert len(calls) == 1
    _run(obs.refresh_delivery_records_due(db, request=request, now=NOW + wait_s + 1, routes=[route]))
    assert len(calls) == 2


@pytest.mark.skipif(not os.environ.get("AIMARKET_TEST_DATABASE_URL"), reason="needs AIMARKET_TEST_DATABASE_URL")
def test_the_tables_and_queries_work_on_postgresql(monkeypatch, tmp_path):
    from tests._mandate_kit import _reset_postgres

    monkeypatch.setenv("AIMARKET_OBSERVED_DELIVERY_FLOOR", "1")
    pg = os.environ["AIMARKET_TEST_DATABASE_URL"]
    _reset_postgres(pg)
    db = _agreed_db(tmp_path / "hub.db", database_url=pg)
    try:
        route = _route_row(*ROUTES["fresh"], "a")
        answers = [{"status": 200, "json": _load("fresh"), "headers": {}},
                   {"status": 429, "json": None, "headers": {"Retry-After": "60"}}]

        async def request(*_args):
            return answers.pop(0)

        _run(obs.refresh_delivery_records_due(db, request=request, now=NOW, routes=[route]))
        floor = obs.DeliveryFloorParams(max_age_days=30)
        kept, _ = obs.apply_delivery_floor([route], floor, db, now=NOW)
        assert kept[0]["delivery_record"]["state"] == "meets_floor"
        later = NOW + obs.delivery_record_interval_s() + 1
        _run(obs.refresh_delivery_records_due(db, request=request, now=later, routes=[route]))
        assert obs.delivery_reads_halted(db, later + 60)
        row = db.get_observed_delivery_record(route["url"], "POST")
        assert row["read_failed"] is True and row["record"]["delivery"]["paid_attempts"] == 2
        for url in ("https://a_b.co/x", "https://aXb.co/x", "https://a_b.com/x"):
            db.save_observed_delivery_record(url, "GET", record={}, read_at="", read_failed=False, rules_version="")
        db.delete_observed_seller("https://a_b.co")
        assert db.get_observed_delivery_record("https://a_b.co/x", "GET") is None
        assert db.get_observed_delivery_record("https://aXb.co/x", "GET") is not None
        assert db.get_observed_delivery_record("https://a_b.com/x", "GET") is not None
        assert db.prune_observed_delivery_records(set()) == 3
    finally:
        db.close()


# ── A route sold on several networks ─────────────────────────────────
# PriorSeal, read 2026-12-26: its 402 offers Ethereum first and Base second, vet402 buys on Base.

ETH, BASE, SOLANA = "eip155:1", "eip155:8453", "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp"
USDC_ETH = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"


def _accept(network, asset, pay_to=PAY_TO, amount="120000"):
    return {"scheme": "exact", "network": network, "amount": amount, "asset": asset, "payTo": pay_to}


def _offer(*accepts):
    return obs.offer_from_402({"x402Version": 2, "accepts": list(accepts)}, {})


def test_the_listing_names_the_other_networks_of_the_same_recipient():
    offer = _offer(
        _accept(ETH, USDC_ETH),
        _accept(BASE, USDC_BASE, PAY_TO.upper().replace("0X", "0x")),
        _accept(BASE, USDC_BASE),
        _accept("eip155:56", "0x8AC76a51cc950d9822D68b83fE1Ad97B32Cd580d"),
        _accept(SOLANA, "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "BfVX9jcEALijnEuGPcGTjqjBgTFLTFMt6F7NrMHzGWf4"),
        "not an offer",
    )
    assert (offer["network"], offer["other_networks"]) == (ETH, [BASE])


def test_another_recipient_or_a_test_network_is_not_another_network_of_the_route():
    other = _accept(BASE, USDC_BASE, "0x" + "2" * 40)
    test_money = _accept("eip155:84532", "0x036CbD53842c5426634e7929541eC2318f3dCF7e")
    assert "other_networks" not in _offer(_accept(ETH, USDC_ETH), other, test_money)
    assert "other_networks" not in _offer(_accept(BASE, USDC_BASE))


def _paid_on(network):
    body = json.loads(json.dumps(_load("fresh")))
    body["verified_terms"]["network"] = network
    for row in body.get("l1_purchases") or []:
        row["network"] = network
    body["verified_pay_to_by_network"] = [{"network": network, "pay_to": PAY_TO}]
    return body


def _unmatched(*siblings, method="POST"):
    body = _load("network_unmatched")
    return {**body, "same_resource_listings": [{"network": n, "method": method} for n in siblings]}


def _read_on(monkeypatch, tmp_path, answers, *, others=(BASE,)):
    """One refresh of a route listed on Ethereum; ``answers`` by the network asked for."""
    from urllib.parse import parse_qs, urlparse

    from aimarket_hub.database import HubDatabase

    monkeypatch.setenv("AIMARKET_OBSERVED_DELIVERY_FLOOR", "1")
    db = _agreed_db(str(tmp_path / "hub.db"))
    url, method, _ = ROUTES["fresh"]
    route = {**_route_row(url, method, ETH, ""), "other_networks": list(others)}
    asked = []

    async def request(verb, check, headers, max_bytes, json_body):
        network = parse_qs(urlparse(check).query)["network"][0]
        asked.append(network)
        status, body = answers[network]
        return {"status": status, "json": body, "headers": {}}

    summary = asyncio.run(obs.refresh_delivery_records_due(db, request=request, now=NOW, routes=[route]))
    params = obs.parse_delivery_floor_params(
        max_age_days=30, include_no_paid_test=True, include_record_not_read=True)
    kept, _ = obs.apply_delivery_floor([route], params, db, now=NOW)
    return asked, summary, kept[0]["delivery_record"], route, db


def test_a_route_listed_on_ethereum_and_paid_on_base_meets_the_floor(monkeypatch, tmp_path):
    asked, summary, record, _, _ = _read_on(
        monkeypatch, tmp_path, {ETH: (200, _unmatched(BASE)), BASE: (200, _paid_on(BASE))})
    assert asked == [ETH, BASE]
    assert summary["read"] == 1
    assert (record["state"], record["network"]) == ("meets_floor", BASE)
    assert record["check"].endswith("&network=eip155%3A8453")
    assert record["verified_pay_to_on_network"] is True


def test_a_paid_test_on_the_listed_network_needs_one_read(monkeypatch, tmp_path):
    asked, _, record, _, _ = _read_on(monkeypatch, tmp_path, {ETH: (200, _paid_on(ETH))})
    assert (asked, record["state"], record["network"]) == ([ETH], "meets_floor", ETH)


@pytest.mark.parametrize("siblings,method,others", [
    ((), "POST", (BASE,)),          # vet402 lists the route nowhere else
    ((SOLANA,), "POST", (BASE,)),   # paid on a network the seller does not offer to this recipient
    ((BASE,), "GET", (BASE,)),      # another method is another route
    ((BASE,), "POST", ()),          # the 402 no longer offers Base
])
def test_no_second_read_without_a_listing_on_an_offered_network(monkeypatch, tmp_path, siblings, method, others):
    asked, _, record, _, _ = _read_on(
        monkeypatch, tmp_path, {ETH: (200, _unmatched(*siblings, method=method))}, others=others)
    assert (asked, record["state"], record["network"]) == ([ETH], "no_paid_test", ETH)


def test_the_record_carries_only_the_fields_sellers_agreed_to(monkeypatch, tmp_path):
    agreed = {"by", "state", "network", "check", "read_at", "record_age_s", "rules_version", "evidence_age", "delivery",
              "verified_pay_to_on_network"}
    for i, answers in enumerate((
        {ETH: (200, _paid_on(ETH))},
        {ETH: (200, _load("none"))},
        {ETH: (200, _unmatched())},
    )):
        folder = tmp_path / str(i)
        folder.mkdir()
        _, _, record, _, _ = _read_on(monkeypatch, folder, answers, others=())
        assert set(record) <= agreed, answers
        assert set(record.get("evidence_age") or {}) <= {"last_paid_test_at", "last_delivered_at"}
        assert set(record.get("delivery") or {}) <= {"paid_attempts", "delivered", "window_days"}


def test_no_paid_test_on_either_network_stays_no_paid_test(monkeypatch, tmp_path):
    asked, _, record, _, _ = _read_on(
        monkeypatch, tmp_path, {ETH: (200, _unmatched(BASE)), BASE: (200, _unmatched())})
    assert (asked, record["state"], record["network"]) == ([ETH, BASE], "no_paid_test", ETH)


@pytest.mark.parametrize("status,halted", [(500, None), (402, 402), (429, 429)])
def test_a_failed_second_read_is_not_reported_as_never_paid(monkeypatch, tmp_path, status, halted):
    asked, summary, record, _, db = _read_on(
        monkeypatch, tmp_path, {ETH: (200, _unmatched(BASE)), BASE: (status, None)})
    assert asked == [ETH, BASE]
    assert (summary["read"], summary["halted"], record["state"]) == (0, halted, "record_not_read")
    assert obs.delivery_reads_halted(db, NOW + 1) is (halted is not None)


def test_a_record_is_dropped_when_the_seller_stops_offering_its_network(monkeypatch, tmp_path):
    *_, route, db = _read_on(
        monkeypatch, tmp_path, {ETH: (200, _unmatched(BASE)), BASE: (200, _paid_on(BASE))})
    params = obs.parse_delivery_floor_params(max_age_days=30, include_record_not_read=True)
    kept, _ = obs.apply_delivery_floor([{**route, "other_networks": []}], params, db, now=NOW)
    assert (kept[0]["delivery_record"]["state"], kept[0]["delivery_record"]["network"]) == ("record_not_read", ETH)


def test_the_other_networks_reach_the_search_row():
    route = obs.judge_route(
        {"url": f"{SELLER}/a", "method": "GET"},
        {"result": "quoted", **_offer(_accept(ETH, USDC_ETH), _accept(BASE, USDC_BASE))}, PAY_TO)
    seller = {"origin": SELLER, "observed_at": obs._now_iso(NOW), "routes": [route], "pinned_pay_to": PAY_TO}
    assert obs.served_routes([seller], now=NOW)[0]["other_networks"] == [BASE]


# ── The seller's own agreement to the record ─────────────────────────
# YuTao (Insight, PriorSeal) declined on 2026-12-27 while staying listed: no outside counts or
# dates next to his routes, and none of his routes in a filtered search.

FLOOR_30 = {"intent": "", "delivery_max_age_days": 30}


def _withdraw(client, origin=SELLER):
    return client.delete(
        "/ai-market/v2/federation/observed-sellers/delivery-record", params={"origin": origin}, headers=ADMIN,
    )


def test_a_seller_that_did_not_agree_is_left_out_of_filtered_search_only(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path, floor_on=True) as (client, db):
        assert _withdraw(client).json()["status"] == "withdrawn"
        loose = {**FLOOR_30, "include_observed_no_paid_test": True, "include_observed_record_not_read": True}
        for params in (FLOOR_30, loose):
            body = client.get("/ai-market/v2/search", params=params).json()
            assert body["observed"] == []
            assert body["observed_delivery_floor"]["observed_excluded"] == {"seller_not_agreed": 4}
            assert "delivery_record" not in json.dumps(body)
        # Its outside records go at the next cycle, not just hidden. (The fixture's route URLs are
        # on other hosts than SELLER, so the withdrawal's delete-by-origin does not reach them;
        # a real route is always on its seller's origin.)
        _run(obs.refresh_delivery_records_due(db, request=_VetCounter({}), now=NOW))
        assert all(db.get_observed_delivery_record(u, m) is None for u, m, _ in ROUTES.values())
        plain = client.get("/ai-market/v2/search", params={"intent": ""}).json()
        assert len(plain["observed"]) == 4
        assert "delivery_record" not in json.dumps(plain)


def test_an_agreement_given_again_brings_the_routes_back(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path, floor_on=True) as (client, _db):
        _withdraw(client)
        assert _withdraw(client).json()["status"] == "not_agreed"
        agreed = client.post(
            "/ai-market/v2/federation/observed-sellers/delivery-record",
            json={"origin": SELLER, "consent": {"by": CONSENT["by"], "at": "2027-01-05", "how": "email"}},
            headers=ADMIN,
        )
        assert agreed.status_code == 200 and agreed.json()["status"] == "agreed"
        body = client.get("/ai-market/v2/search", params=FLOOR_30).json()
        assert [r["url"] for r in body["observed"]] == [ROUTES["fresh"][0]]


def test_withdrawing_deletes_the_records_held_on_the_sellers_origin(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path, floor_on=True) as (client, db):
        mine, other = f"{SELLER}/x", "https://seller.example.org/x"
        for url in (mine, other):
            db.save_observed_delivery_record(url, "GET", record={"a": 1}, read_at="", read_failed=False, rules_version="")
        _withdraw(client)
        assert db.get_observed_delivery_record(mine, "GET") is None
        assert db.get_observed_delivery_record(other, "GET") is not None


def test_the_agreement_endpoints_are_admin_only_and_need_a_listed_seller(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path, floor_on=True) as (client, _db):
        path = "/ai-market/v2/federation/observed-sellers/delivery-record"
        body = {"origin": SELLER, "consent": {"by": "a", "at": "b"}}
        assert client.post(path, json=body).status_code in (401, 403)
        assert client.delete(path, params={"origin": SELLER}).status_code in (401, 403)
        assert client.post(path, json={**body, "origin": "https://other.example"}, headers=ADMIN).status_code == 404
        assert client.post(path, json={"origin": SELLER, "consent": {"by": "a"}}, headers=ADMIN).status_code == 400
        assert _withdraw(client, "http://seller.example").status_code == 400


def test_the_listing_says_whether_the_seller_agreed_to_the_record(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path, floor_on=True) as (client, db):
        db.upsert_observed_seller("https://declined.example", consent=CONSENT)
        sellers = client.get("/ai-market/v2/federation/observed-sellers").json()["sellers"]
        by_origin = {s["origin"]: s["consent"] for s in sellers}
        assert by_origin[SELLER]["delivery_record"] == {"recorded": True, "at": "2026-12-27"}
        assert by_origin["https://declined.example"]["delivery_record"] == {"recorded": False, "at": ""}
        assert CONSENT["by"] not in json.dumps(sellers)


def test_reconfirming_the_listing_keeps_the_agreement(monkeypatch, tmp_path):
    async def no_observation(*_a, **_kw):
        return {"observed": 0}

    with _hub(monkeypatch, tmp_path, floor_on=True) as (client, db):
        monkeypatch.setattr(obs, "observe_due", no_observation)
        reply = client.post(
            "/ai-market/v2/federation/observed-sellers",
            json={"origin": SELLER, "consent": {**CONSENT, "delivery_record": {"by": "forged", "at": "now"}}},
            headers=ADMIN,
        )
        assert reply.status_code == 200, reply.text
        record = db.get_observed_seller(SELLER)["consent"]["delivery_record"]
        assert record == {"by": CONSENT["by"], "at": "2026-12-27"}


def test_a_new_listing_cannot_carry_the_agreement(monkeypatch, tmp_path):
    async def no_observation(*_a, **_kw):
        return {"observed": 0}

    with _hub(monkeypatch, tmp_path, floor_on=True) as (client, db):
        monkeypatch.setattr(obs, "observe_due", no_observation)
        origin = "https://new.example"
        reply = client.post(
            "/ai-market/v2/federation/observed-sellers",
            json={"origin": origin, "consent": {**CONSENT, "delivery_record": {"by": "x", "at": "y"}}},
            headers=ADMIN,
        )
        assert reply.status_code == 200, reply.text
        assert not obs.delivery_record_agreed(db.get_observed_seller(origin))


def test_records_are_neither_read_nor_kept_for_a_seller_that_did_not_agree(monkeypatch, tmp_path):
    monkeypatch.setenv("AIMARKET_OBSERVED_DELIVERY_FLOOR", "1")
    db = HubDatabase(tmp_path / "hub.db")
    db.upsert_observed_seller(SELLER, consent=CONSENT)
    url, method, network = ROUTES["fresh"]
    db.save_observed_delivery_record(
        url, method, record=obs.parse_vet402_check(_load("fresh"), url=url, method=method, network=network) or {},
        read_at="2026-12-25T08:00:00.000Z", read_failed=False, rules_version="x",
    )
    counter = _VetCounter({})
    summary = _run(obs.refresh_delivery_records_due(
        db, request=counter, now=NOW, routes=[_route_row(url, method, network, "a")]))
    assert counter.calls == []
    assert summary["seller_not_agreed"] == 1 and summary["read"] == 0
    assert db.get_observed_delivery_record(url, method) is None


def test_an_unreadable_agreement_list_leaves_every_route_out(monkeypatch):
    class _NoSellers:
        def list_observed_sellers(self):
            raise RuntimeError("db down")

        def get_observed_delivery_record(self, *_a, **_kw):
            raise AssertionError("no record may be looked at")

    kept, excluded = obs.apply_delivery_floor(
        [_route_row(*ROUTES["fresh"], "x")], obs.DeliveryFloorParams(max_age_days=30), _NoSellers(), now=NOW,
    )
    assert kept == [] and excluded["seller_not_agreed"] == 1
