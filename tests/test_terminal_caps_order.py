"""The catalogue's fair order: the page's JavaScript (terminal_caps_order.test.cjs) and the hub setting it reads.

AIMARKET_MARKET_OWN_SELLERS names the operator's own sellers; the hub writes it into the home page as
window.__HUB_OWN_SELLERS, and the page lists everybody else's offers before those.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aimarket_hub.api import create_app
from aimarket_hub.config import HubConfig, _host_list
from aimarket_hub.database import HubDatabase
from aimarket_hub.signing import Signer


def test_catalogue_order_javascript():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required for the terminal JavaScript regression tests")
    result = subprocess.run(
        [node, "--test", str(Path(__file__).with_name("terminal_caps_order.test.cjs"))],
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_host_list_keeps_hosts_only():
    assert _host_list("modelmarket.dev, https://independentai.network/hub  HUB.attestedmemory.net:443") == (
        "modelmarket.dev", "independentai.network", "hub.attestedmemory.net")
    # Nothing that could break out of the script element, and no duplicates.
    assert _host_list('a.example";alert(1)// </script> a.example b_c.example') == ("a.example",)
    assert _host_list("") == ()


def _home(monkeypatch, tmp_path, value: str | None) -> str:
    if value is None:
        monkeypatch.delenv("AIMARKET_MARKET_OWN_SELLERS", raising=False)
    else:
        monkeypatch.setenv("AIMARKET_MARKET_OWN_SELLERS", value)
    config = HubConfig()
    config.db_path = str(tmp_path / "hub.db")
    config.signing_key_path = str(tmp_path / "key")
    app = create_app(config=config, db=HubDatabase(tmp_path / "hub.db"), signer=Signer(tmp_path / "key"))
    with TestClient(app) as client:
        return client.get("/").text


def test_the_setting_reaches_the_page(monkeypatch, tmp_path):
    body = _home(monkeypatch, tmp_path, "modelmarket.dev,independentai.network")
    assert 'window.__HUB_OWN_SELLERS = ["modelmarket.dev", "independentai.network"];' in body


def test_unset_leaves_every_peer_alike(monkeypatch, tmp_path):
    body = _home(monkeypatch, tmp_path, None)
    assert "window.__HUB_OWN_SELLERS = [];" in body
