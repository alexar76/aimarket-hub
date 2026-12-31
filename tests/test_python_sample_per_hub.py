"""The Python sample on /developers and /examples names a capability only where it is sold.

Until 3.29.2 both pages showed ``agent.run("translate spec to 5 languages + legal review")``. No hub
sells that: `run` took the first match for those words, sent it the phrase as text and printed a tick
with $0 (audit of 30 December 2026). The reference hub sells a weather reading and gives a visitor a few
free calls, so there the sample names it; the call was run as written on 31 December 2026. On any other
operator's hub the sample lists offers and names none.
"""
from __future__ import annotations

import html
import re

import pytest

from aimarket_hub.landing import docs_html, integration_examples_html


def _text(page: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", page))


@pytest.mark.parametrize("render", [docs_html, integration_examples_html])
def test_the_reference_hub_shows_the_call_that_was_run(render):
    page = _text(render("https://modelmarket.dev", ecosystem_links=True))
    assert 'AIMarketAgent(base_url="https://modelmarket.dev", sandbox_visitor="my-first-agent-01")' in page
    assert '"gaia.gateway", "gaia.weather.read@v1", {"city": "Berlin"}' in page
    assert 'source_hub="https://iot.modelmarket.dev")' in page
    assert "translate spec" not in page and "__AIMARKET_PY_SAMPLE__" not in page


@pytest.mark.parametrize("render", [docs_html, integration_examples_html])
@pytest.mark.parametrize("hub,links", [("https://hub.example.org", False), ("https://uni.modelmarket.dev", True)])
def test_another_hub_names_no_capability_it_may_not_sell(render, hub, links):
    page = _text(render(hub, ecosystem_links=links))
    assert f'AIMarketAgent(base_url="{hub}", sandbox_visitor="my-first-agent-01")' in page
    assert 'agent.discover("current weather in Berlin", limit=3)' in page
    assert "gaia.weather.read" not in page and "iot.modelmarket.dev" not in page
    assert "translate spec" not in page and "__AIMARKET_PY_SAMPLE__" not in page


def test_removing_the_proof_paragraph_leaves_the_code_above_it():
    """`<p[^>]*>` matched `<pre>` too, so the sample went with the paragraph it preceded."""
    page = docs_html("https://hub.example.org", ecosystem_links=False)
    door = page[page.index("<b>03</b>"):]
    door = door[:door.index("</div>\n      </div>")]
    assert "<pre>" in door and "pip install aimarket-agent" in door
    assert "basescan.org" not in page, "another operator's hub shows none of the reference hub's proof"

