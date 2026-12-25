"""/pricing says what the hub really does, and the API document lists calls, not pages and files.

A directory that rates APIs found no pricing page on modelmarket.dev and counted stylesheets among the API's
operations (December 2026).
"""

import re

import pytest
from fastapi.testclient import TestClient

from aimarket_hub import api, openapi_merge, pricing_page
from aimarket_hub.config import HubConfig
from aimarket_hub.database import HubDatabase
from aimarket_hub.signing import Signer


def _client(tmp_path, **settings):
    config = HubConfig()
    config.db_path = str(tmp_path / "hub.db")
    config.signing_key_path = str(tmp_path / "key")
    for key, value in settings.items():
        setattr(config, key, value)
    app = api.create_app(config=config, db=HubDatabase(tmp_path / "hub.db"), signer=Signer(tmp_path / "key"))
    return TestClient(app)


def _text(page: str) -> str:
    page = re.sub(r"(?s)<(style|script)\b.*?</\1>", " ", page)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page))


@pytest.mark.parametrize("lang", pricing_page.LANGS)
def test_every_language_renders_with_nothing_left_unfilled(tmp_path, lang):
    with _client(tmp_path) as client:
        r = client.get("/pricing", params={"lang": lang})
    assert r.status_code == 200 and f'<html lang="{lang}">' in r.text
    assert pricing_page.COPY[lang]["title"] in r.text
    assert not re.search(r"\{[a-z_]+\}|<!--(HEAD|NAV|FOOTER|BACKDROP)-->", re.sub(r"(?s)<style.*?</style>", "", r.text))


def test_all_languages_say_the_same_things():
    keys = set(pricing_page.COPY["en"])
    for lang, copy in pricing_page.COPY.items():
        assert set(copy) == keys, lang
        for key, text in copy.items():
            assert sorted(re.findall(r"\{(\w+)\}", text)) == sorted(
                re.findall(r"\{(\w+)\}", pricing_page.COPY["en"][key])), (lang, key)


def test_an_unknown_language_is_english_and_is_not_echoed(tmp_path):
    with _client(tmp_path) as client:
        page = client.get("/pricing", params={"lang": '"><script>x</script>'}).text
    assert '<html lang="en">' in page and "<script>x" not in page


def test_trial_and_key_terms_are_the_manifests(tmp_path, monkeypatch):
    monkeypatch.setenv("AIMARKET_CREDITS_ENABLED", "1")
    monkeypatch.setenv("AIMARKET_SIGNUP_GRANT_USD", "0.07")
    with _client(tmp_path) as client:
        manifest = client.get("/.well-known/ai-market.json").json()
        text = _text(client.get("/pricing").text)
    trial, keys = manifest["free_trial"], manifest["payment_rails"]["credits"]
    assert trial["enabled"] and f"{trial['max_invokes_per_visitor']} calls" in text
    for name in trial["excluded_capabilities"]:
        assert name in text
    assert keys["free_grant_usd"] == 0.07 and "up to $0.07 of credit" in text


def test_a_hub_without_keys_does_not_offer_one(tmp_path, monkeypatch):
    monkeypatch.setenv("AIMARKET_CREDITS_ENABLED", "0")
    with _client(tmp_path) as client:
        text = _text(client.get("/pricing").text)
    assert "prepaid balance" not in text and "new keys an hour" not in text


def test_the_published_rate_is_the_one_the_hub_enforces(tmp_path, monkeypatch):
    monkeypatch.setenv("AIMARKET_INVOKE_RATE_PER_MIN", "3")
    with _client(tmp_path) as client:
        assert "3 calls a minute" in _text(client.get("/pricing").text)
        codes = [client.post("/ai-market/v2/invoke", json={"product_id": "no", "capability_id": "no"}).status_code
                 for _ in range(4)]
    assert 429 not in codes[:3] and codes[3] == 429


def test_the_default_rate_matches_the_limiters_default(monkeypatch):
    from aimarket_hub.hub_routes import rate_limits

    monkeypatch.delenv("AIMARKET_INVOKE_RATE_PER_MIN", raising=False)
    monkeypatch.delenv("AIMARKET_CREDITS_SIGNUPS_PER_HOUR", raising=False)
    limiter = rate_limits.register()
    text = _text(pricing_page.render(lang="en", prices=[], routing_fee_bps=0, trial={"enabled": False},
                                     rails={"grant_usd": 0.0}, routes=[], reference=False))
    rate = int(re.search(r"(\d+) calls a minute", text).group(1))
    signups = int(re.search(r"(\d+) new keys an hour", text).group(1))
    assert [limiter._check_invoke_rate("a") for _ in range(rate + 1)] == [True] * rate + [False]
    assert [limiter._signup_allowed("192.0.2.1") for _ in range(signups + 1)] == [True] * signups + [False]


def test_prices_are_summed_up_from_the_list_and_free_rows_do_not_set_the_minimum():
    text = _text(pricing_page.render(lang="en", prices=[0, 0.002, 0.001, 0.55, None], routing_fee_bps=100,
                                     trial={"enabled": False}, rails={}, routes=[], reference=False))
    assert "5 are listed now" in text and "from $0.001 to $0.55 a call, and half of them cost $0.002 or less" in text
    assert "routing fee of 1%" in text


def test_direct_prices_come_from_the_documented_routes():
    def op(amount, mode="fixed"):
        return {"post": {"x-payment-info": {"price": {"mode": mode, "currency": "USD", "amount": amount}}}}

    doc = {"paths": {"/x402/b": op("0.003"), "/x402/a": op("0.001"), "/x402/<i>": op("0.03"),
                     "/broken": op("much"), "/quote": op("1", "dynamic"), "/plain": {"get": {}}}}
    routes = pricing_page.direct_routes(doc)
    assert routes == [("POST", "/x402/a", "0.001"), ("POST", "/x402/b", "0.003"), ("POST", "/x402/<i>", "0.03")]
    page = pricing_page.render(lang="en", prices=[], routing_fee_bps=0, trial={"enabled": False}, rails={},
                               routes=routes, reference=False)
    assert "/x402/&lt;i&gt;" in page and "/x402/<i>" not in page


def test_only_the_reference_hub_points_at_its_own_pages(tmp_path):
    with _client(tmp_path, hub_url="https://hub.example", ecosystem_links=False) as client:
        other = client.get("/pricing").text
    with _client(tmp_path, hub_url="https://modelmarket.dev", ecosystem_links=True) as client:
        own = client.get("/pricing").text
    main = re.compile(r"(?s)<main.*?</main>")
    assert 'href="/tools/"' in own and "external-services" in own
    assert 'href="/tools/"' not in main.search(other).group() and "external-services" not in main.search(other).group()


def test_every_page_links_to_the_prices(tmp_path):
    with _client(tmp_path) as client:
        for path in ("/", "/start", "/developers", "/examples", "/hubs"):
            assert 'href="/pricing"' in client.get(path).text, path


def test_the_api_document_lists_no_pages_or_files(tmp_path):
    openapi_merge.reset()
    with _client(tmp_path) as client:
        paths = client.get("/openapi.json").json()["paths"]
        for path in ("/hub-ui-i18n.json", "/assets/site.css", "/developers", "/start", "/hubs", "/examples", "/pricing"):
            assert client.get(path).status_code == 200, path   # still served
            assert path not in paths, path
    for path, item in paths.items():
        assert not re.search(r"\.(css|js|png|svg|ico|html)$", path), path
        for method, op in item.items():
            kinds = {k for r in op["responses"].values() for k in (r.get("content") or {})}
            assert "text/html" not in kinds, f"{method} {path}"
    assert "/ai-market/v2/invoke" in paths and "/ai-market/v2/search" in paths
