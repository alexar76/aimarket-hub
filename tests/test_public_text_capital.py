"""Public texts name the Agent Capital Exchange in full, never by its acronym.

Owner, 2026-11-15: the acronym alone is the name of an unrelated sanctioned company, so anything a
stranger can read says "Agent Capital Exchange"; code ids (``acex_*``, the ``acex`` package, env
names, URL paths) stay as they are. On 2026-11-27 the hub's public /openapi.json still carried the
tag ``acex-capital`` and two descriptions with the acronym, and APIs.io listed a "ModelMarket Acex
Capital API" from it.
"""
from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

from aimarket_hub.api import create_app
from aimarket_hub.config import HubConfig
from aimarket_hub.database import HubDatabase
from aimarket_hub.signing import Signer


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("AIMARKET_AUTO_CRAWL", "0")
    monkeypatch.setenv("AIMARKET_FEDERATION_ASSAY", "0")
    config = HubConfig()
    config.hub_url = "https://our-hub.example"
    config.db_path = str(tmp_path / "hub.db")
    config.signing_key_path = str(tmp_path / "hub.key")
    with TestClient(create_app(config=config, db=HubDatabase(config.db_path),
                               signer=Signer(config.signing_key_path))) as c:
        yield c


def test_the_openapi_document_never_says_acex(client):
    doc = client.get("/openapi.json").json()
    text = json.dumps(doc)
    assert not re.search(r"acex", text, re.I), re.findall(r".{60}acex.{40}", text, re.I)[:5]

    # The capital routes are still there, under the plain tag, with the full name in the text.
    alias = doc["paths"]["/api/v2/capital/pricing"]["get"]
    assert alias["tags"] == ["capital"]
    assert "Agent Capital Exchange" in doc["paths"]["/ai-market/v2/capital/pricing"]["get"]["description"]
    assert "Agent Capital Exchange" in doc["components"]["schemas"]["IpoRequest"]["description"]
    assert "/ai-market/v2/capital/ipo" in doc["paths"] and "/api/v2/capital/ipo" in doc["paths"]
