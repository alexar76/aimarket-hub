"""GET on the invoke address and the old /customers address.

Search engines index /ai-market/v2/invoke from the manifest and the docs, and agents that read
those follow it with GET. Both got a bare {"detail":"Method Not Allowed"} (nginx logs, 22 Dec
2026). The answer stays 405 with Allow: POST, so nothing takes it for a call that worked, but it
now says how to make one. /customers was a 404 for a visitor from Google; it moves to the home page.
"""

from fastapi.testclient import TestClient

from aimarket_hub import api
from aimarket_hub.config import HubConfig
from aimarket_hub.database import HubDatabase
from aimarket_hub.signing import Signer


def _client(tmp_path):
    config = HubConfig()
    config.db_path = str(tmp_path / "hub.db")
    config.signing_key_path = str(tmp_path / "key")
    app = api.create_app(config=config, db=HubDatabase(tmp_path / "hub.db"), signer=Signer(tmp_path / "key"))
    return TestClient(app)


def test_an_agent_gets_json_that_says_how_to_call(tmp_path):
    with _client(tmp_path) as client:
        r = client.get("/ai-market/v2/invoke", headers={"accept": "application/json"})
        assert r.status_code == 405
        assert r.headers["allow"] == "POST"
        body = r.json()
        assert body["error"] == "method_not_allowed" and body["allow"] == ["POST"]
        assert set(body["body"]) == {"product_id", "capability_id", "input"}
        for path in (body["manifest"], body["docs"], body["start"]):
            assert client.get(path).status_code == 200, path


def test_a_browser_gets_a_page_with_the_way_in(tmp_path):
    with _client(tmp_path) as client:
        r = client.get("/ai-market/v2/invoke", headers={"accept": "text/html,application/xhtml+xml"})
        assert r.status_code == 405 and r.headers["allow"] == "POST"
        assert r.headers["content-type"].startswith("text/html")
        page = r.text
        assert "This address takes POST" in page
        assert 'href="/developers"' in page and 'href="/start"' in page and 'href="/ai-market/v2/manifest"' in page
        assert "/ai-market/v2/invoke \\" in page  # the curl line
        assert "<!--NAV-->" not in page and "<!--FOOTER-->" not in page


def test_post_still_reaches_invoke(tmp_path):
    with _client(tmp_path) as client:
        r = client.post("/ai-market/v2/invoke", json={"product_id": "no-such", "capability_id": "no-such"})
        assert r.status_code != 405
        assert r.headers.get("allow") is None


def test_customers_moves_to_the_home_page(tmp_path):
    with _client(tmp_path) as client:
        r = client.get("/customers", follow_redirects=False)
        assert r.status_code == 301 and r.headers["location"] == "/"


def test_the_page_names_the_configured_hub_not_the_host_header(tmp_path):
    """The page is cacheable (public, an hour), so it must not echo a Host header back."""
    with _client(tmp_path) as client:
        page = client.get("/ai-market/v2/invoke",
                          headers={"accept": "text/html", "host": "evil.example\"><script>"}).text
        assert "evil.example" not in page and "<script>\"" not in page
        assert "/ai-market/v2/invoke \\" in page
