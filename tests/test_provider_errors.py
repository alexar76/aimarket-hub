"""provider_errors: only a provider's stable error code reaches the buyer, never its text."""
import httpx
import pytest

from aimarket_hub.provider_errors import provider_error_code, provider_error_detail


@pytest.mark.parametrize(("reply", "code"), [
    (httpx.Response(402, json={"success": False, "error": "allowance_required", "detail": "x"}), "allowance_required"),
    (httpx.Response(429, json={"error": {"code": "RATE_LIMITED", "message": "x"}}), "RATE_LIMITED"),
    (httpx.Response(400, json={"code": "bad_input"}), "bad_input"),
    (httpx.Response(500, text="Traceback (most recent call last)"), None),
    (httpx.Response(500, json=["allowance_required"]), None),
    (httpx.Response(500, json={"detail": "allowance_required"}), None),
    (httpx.Response(500, json={"error": "db at 10.0.0.5 down"}), None),
    (httpx.Response(500, json={"error": "/srv/app/secret.py"}), None),
    (httpx.Response(500, json={"error": "a" * 65}), None),
    (httpx.Response(500, json={"error": "9lives"}), None),
    (httpx.Response(500, json={"error": 402}), None),
])
def test_only_a_short_identifier_passes(reply, code):
    assert provider_error_code(reply) == code


def test_detail_names_the_status_and_the_code():
    assert provider_error_detail(httpx.Response(402, json={"error": "allowance_required"})) == \
        "Provider returned 402 (allowance_required)"
    assert provider_error_detail(httpx.Response(503, text="down")) == "Provider returned 503"
