"""Public catalogue entries and invoke errors keep operator-only addresses private."""
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

from aimarket_hub.api import create_app
from aimarket_hub.config import HubConfig
from aimarket_hub.database import HubDatabase
from aimarket_hub.models import Capability
from aimarket_hub.signing import Signer


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.delenv('DATABASE_URL', raising=False)
    monkeypatch.setenv('AIMARKET_ORACLE_FAMILY_URL', 'off')
    monkeypatch.setenv('AIMARKET_AUTO_CRAWL', '0')
    monkeypatch.setenv('AIMARKET_UPDATE_CHECK', '0')
    monkeypatch.setenv('AIMARKET_SKIP_SEED', '1')
    monkeypatch.setenv('AIMARKET_INVOKE_HOST_GATEWAY', 'operator-private')
    config = HubConfig()
    config.db_path = str(tmp_path / 'hub.db')
    config.signing_key_path = str(tmp_path / 'key')
    config.hub_url = 'https://public-hub.example'
    db = HubDatabase(config.db_path)
    private = 'http://operator-private:9123/private/invoke'
    db.upsert_capability(Capability(product_id='grant-fixture', capability_id='grant.test@v1',
        name='grant fixture', invoke_url=private, trust_score=1, price_per_call_usd=0, publisher_id='grant-fixture',
        catalogue_evidence={'operator_invoke_url': private}))
    app = create_app(config=config, db=db, signer=Signer(config.signing_key_path))
    try:
        with TestClient(app) as client:
            yield client
    finally:
        db.close()


def test_private_authority_is_hidden_in_public_discovery(client):
    for route in ('/ai-market/v2/search', '/ai-market/v2/manifest', '/.well-known/ai-market.json'):
        response = client.get(route)
        assert response.status_code == 200
        assert 'grant-fixture' in response.text
        assert 'operator-private' not in response.text
        assert 'operator_invoke_url' not in response.text


@pytest.mark.parametrize(('reply', 'detail'), [
    (httpx.Response(200, text='service diagnostic'), 'Provider returned a non-JSON body'),
    (httpx.Response(200, json=[]), 'Provider returned a non-object JSON body'),
    (httpx.Response(503, text='service diagnostic'), 'Provider returned 503'),
    # A stable error code is public interface, not a diagnostic: it is passed on, the text is not.
    (httpx.Response(402, json={'error': 'allowance_required', 'detail': 'service diagnostic'}),
     'Provider returned 402 (allowance_required)'),
    (httpx.Response(429, json={'error': {'code': 'daily_cap_reached', 'message': 'service diagnostic'}}),
     'Provider returned 429 (daily_cap_reached)'),
    (httpx.Response(500, json={'error': 'service diagnostic at 10.0.0.5'}), 'Provider returned 500'),
    (httpx.ConnectError('service diagnostic'), 'Provider unreachable'),
])
def test_private_endpoint_errors_have_public_diagnostics(client, monkeypatch, reply, detail):
    transport = AsyncMock(side_effect=[reply])
    monkeypatch.setattr('aimarket_hub.outbound_http.safe_post', transport)
    response = client.post('/ai-market/v2/invoke', json={
        'product_id': 'grant-fixture', 'capability_id': 'grant.test@v1', 'input': {},
    })
    assert response.status_code == 502
    assert response.json()['detail'] == detail
    transport.assert_awaited_once()
