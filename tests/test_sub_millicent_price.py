"""A capability listed under half a millicent could not be bought with credits (25 December 2026).

The ledger counts millicents and rounds to nearest, so a price of $0.000004 was a hold of nothing,
and a hold of nothing is refused: a buyer with a funded key got 402 "hold amount must be positive"
for good. The routing fee had been excused from this in November (federation-7); the price itself
had not. A positive price now reserves the ledger's smallest unit, as the channel ledger bills its
own, and a mandate counts that same unit against its limits.
"""
from __future__ import annotations

import math

import pytest

from aimarket_hub import credits

from tests._mandate_kit import balance, hub, list_static, mandated_invoke, setup_mandate
from tests.test_credits_invoke import ADMIN_HEADERS, _hub, _list_priced_capability
from tests.test_credits_rail import ledger  # noqa: F401 - fixture

ECHO = {"product_id": "demo-echo", "capability_id": "demo.echo@v1", "input": {"text": "hi"}, "source_hub": "local"}


@pytest.mark.parametrize("price,mc", [(0.000004, 1), (0.000005, 1), (0.0000001, 1), (0.000006, 1),
                                      (0.00001, 1), (0.000014, 1), (0.000016, 2), (0.0059, 590), (1.0, 100_000)])
def test_a_positive_price_reserves_at_least_one_millicent(price, mc):
    assert credits.price_to_mc(price) == mc


@pytest.mark.parametrize("amount", [0, 0.0, -0.000004, -1, float("nan"), None, "x"])
def test_nothing_and_less_than_nothing_reserve_nothing(amount):
    assert credits.price_to_mc(amount) <= 0


@pytest.mark.parametrize("amount", [float("inf"), 1e308, 1e18, 1e12])
def test_an_absurd_amount_is_the_largest_the_ledger_knows_not_a_crash(ledger, amount):  # noqa: F811
    assert credits.usd_to_mc(amount) == credits.MAX_AMOUNT_MC
    assert credits.usd_to_mc(-amount) == -credits.MAX_AMOUNT_MC
    acct = ledger.create_account(grant_usd=1.0)["account_id"]
    assert ledger.hold(acct, amount, "big").get("error", "").startswith("insufficient credit")
    assert ledger.debit(acct, amount, "bigd").get("error", "").startswith("insufficient credit")
    assert ledger.balance(acct) == pytest.approx(1.0)
    assert math.isfinite(credits.mc_to_usd(credits.usd_to_mc(amount)))


def test_the_ledger_holds_and_captures_one_millicent_for_a_tiny_price(ledger):  # noqa: F811
    acct = ledger.create_account(grant_usd=0.001)["account_id"]
    held = ledger.hold(acct, 0.000004, "tiny")
    assert held == {"held_usd": 0.00001, "remaining_balance": pytest.approx(0.00099)}
    assert ledger.capture_hold("tiny")["captured_usd"] == 0.00001
    assert ledger.account(acct)["spent_usd"] == 0.00001
    # A fee or any other debit keeps rounding to nearest: nothing is charged for less than half a unit.
    assert ledger.debit(acct, 0.000004, "fee") == {"debited_usd": 0.0, "remaining_balance": pytest.approx(0.00099)}
    # And an empty balance still cannot buy it.
    poor = ledger.create_account(grant_usd=0.0)["account_id"]
    assert ledger.hold(poor, 0.000004, "tiny2").get("error", "").startswith("insufficient credit")


@pytest.mark.parametrize("price", [0.000004, 0.000005, 0.0000002])
def test_a_tiny_priced_capability_is_bought_with_a_credit_key(monkeypatch, tmp_path, price):
    with _hub(monkeypatch, tmp_path, AIMARKET_CREDITS_ENABLED="1") as (client, db):
        _list_priced_capability(db, price=price)
        acct = client.post("/ai-market/v2/accounts", json={"label": "t", "grant_usd": 1.0},
                           headers=ADMIN_HEADERS).json()
        key = {"X-API-Key": acct["api_key"]}
        r = client.post("/ai-market/v2/invoke", headers=key, json=ECHO)
        assert r.status_code == 200, r.text
        account = client.get("/ai-market/v2/account", headers=key).json()
        assert account["spent_usd"] == 0.00001 and account["balance_usd"] == pytest.approx(0.99999)
        # Unpaid, it is still refused.
        assert client.post("/ai-market/v2/invoke", json=ECHO).status_code == 402


def test_a_mandate_counts_the_millicent_the_ledger_holds(monkeypatch, tmp_path):
    """Had the limits counted the rounded price (nothing), an agent could have spent its owner's
    money one millicent at a time without ever touching perDay."""
    with hub(monkeypatch, tmp_path) as (client, db):
        list_static(db, price=0.000004)
        # perDay of 30 µUSD is three millicents: three calls, then the limit.
        m = setup_mandate(client, db, usd=1.0, per_call=20_000, per_day=30)
        answers = [mandated_invoke(client, m, ECHO) for _ in range(4)]
        assert [a.status_code for a in answers[:3]] == [200, 200, 200], answers[0].text
        assert answers[3].status_code == 402 and answers[3].json()["limit"] == "perDay", answers[3].text
        assert balance(db, m["account"]) == pytest.approx(1.0 - 0.00003)
