"""An unauthenticated announcement names a discovery URL on the hub's own origin, or none.

Nothing tied `hub_url` to `well_known_url`. A stranger could announce someone else's
address with a discovery URL of their own; the real hub's later knock answered "known" and
changed nothing; and once an operator approved the row, every crawl read the stranger's
document under the real hub's name (the row stayed active with no key and no crawl).
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from aimarket_hub.api import create_app
from aimarket_hub.config import HubConfig
from aimarket_hub.database import HubDatabase, url_origin
from aimarket_hub.models import Peer
from aimarket_hub.signing import Signer

ANNOUNCE = "/ai-market/v2/federation/announce"
REAL = "https://newhub.example"
SQUATTER = "https://squatter.example/.well-known/ai-market.json"


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setenv("AIMARKET_ADMIN_TOKEN", "operator-secret")
    monkeypatch.setenv("AIMARKET_FEDERATION_ASSAY", "0")
    import aimarket_hub.crawler as crawler_module

    monkeypatch.setattr(crawler_module, "_url_is_safe", lambda url: url.startswith(("https://", "http://")))
    config = HubConfig()
    config.db_path = str(tmp_path / "hub.db")
    config.signing_key_path = str(tmp_path / "key")
    db = HubDatabase(config.db_path)
    app = create_app(config=config, db=db, signer=Signer(config.signing_key_path))
    with TestClient(app) as client:
        yield client, db


@pytest.mark.parametrize("well_known", [
    SQUATTER,
    "http://newhub.example/.well-known/ai-market.json",        # another scheme
    "https://newhub.example:8443/.well-known/ai-market.json",  # another port
    "https://www.newhub.example/.well-known/ai-market.json",   # another host
    "https://newhub.example.squatter.example/.well-known/ai-market.json",
])
def test_a_discovery_url_on_another_origin_is_refused_and_nothing_is_stored(hub, well_known):
    client, db = hub
    answer = client.post(ANNOUNCE, json={"hub_url": REAL, "well_known_url": well_known})
    assert answer.status_code == 400, answer.text
    assert "own origin" in answer.json()["detail"]
    assert db.get_peer(REAL) is None


@pytest.mark.parametrize("hub_url,well_known,stored", [
    (REAL, "", REAL + "/.well-known/ai-market.json"),
    (REAL, REAL + "/.well-known/agent-marketplace", REAL + "/.well-known/agent-marketplace"),
    (REAL + "/hub", "https://NewHub.example:443/hub/.well-known/ai-market.json",
     "https://NewHub.example:443/hub/.well-known/ai-market.json"),
])
def test_the_hubs_own_origin_is_accepted(hub, hub_url, well_known, stored):
    client, db = hub
    body = {"hub_url": hub_url, **({"well_known_url": well_known} if well_known else {})}
    answer = client.post(ANNOUNCE, json=body)
    assert answer.status_code == 200, answer.text
    assert db.get_peer(hub_url).well_known_url == stored


def test_the_real_hubs_knock_repairs_a_row_written_by_the_old_door(hub):
    client, db = hub
    db.upsert_peer(Peer(url=REAL, name="squatted", well_known_url=SQUATTER, discoverer="announce:open"),
                   status="pending")
    answer = client.post(ANNOUNCE, json={"hub_url": REAL})
    assert answer.status_code == 200 and answer.json()["status"] == "known"
    row = db.get_peer(REAL)
    assert row.well_known_url == REAL + "/.well-known/ai-market.json"
    assert (row.status, row.trusted, row.public_key) == ("pending", False, "")


@pytest.mark.parametrize("changes", [
    {"status": "active", "trusted": True},      # approved: an operator decides about it
    {"public_key": "UElOTkVE"},                 # this hub has read it and pinned a key
    {"last_crawl": "2026-12-01T00:00:00Z"},     # this hub has read it
])
def test_a_knock_moves_nothing_on_a_row_that_was_read_or_approved(hub, changes):
    client, db = hub
    status = changes.pop("status", "pending")
    db.upsert_peer(Peer(url=REAL, name="known", well_known_url=SQUATTER, **changes), status=status)
    assert client.post(ANNOUNCE, json={"hub_url": REAL}).status_code == 200
    assert db.get_peer(REAL).well_known_url == SQUATTER


def test_a_knock_does_not_touch_a_row_whose_discovery_url_is_already_its_own(hub):
    client, db = hub
    own = REAL + "/.well-known/agent-marketplace"
    db.upsert_peer(Peer(url=REAL, name="fine", well_known_url=own), status="pending")
    assert client.post(ANNOUNCE, json={"hub_url": REAL}).status_code == 200
    assert db.get_peer(REAL).well_known_url == own


def test_origin_reads_default_ports_and_case():
    assert url_origin("HTTPS://Hub.Example/x") == url_origin("https://hub.example:443/y")
    assert url_origin("http://hub.example") == ("http", "hub.example", 80)
    assert url_origin("https://hub.example:8443") != url_origin("https://hub.example")
    assert url_origin("") == ("", "", None)
    assert url_origin("https://[bad") == ("", "", None)
