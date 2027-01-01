"""The MCP gateway on revision 2026-07-28, beside the handshake it has always spoken.

A 2026-07-28 client sends no ``initialize``: every request names its protocol version and
capabilities in ``_meta`` and mirrors version, method and tool name into HTTP headers. The
gateway answers such a request on its own, with a plain JSON body, and keeps answering
handshake clients exactly as before. What the specification makes a server reject is pinned
here with the status and error code it assigns.
"""

from __future__ import annotations

import base64

import pytest

from aimarket_hub import mcp_modern
from aimarket_hub.mcp_gateway import EVERY_PROTOCOL_VERSION, SERVER_NAME, SERVER_VERSION
from tests.test_mcp_gateway import _hub_client, _rpc, _sse

V = "2026-07-28"
META = {
    "io.modelcontextprotocol/protocolVersion": V,
    "io.modelcontextprotocol/clientInfo": {"name": "pytest-modern", "version": "1"},
    "io.modelcontextprotocol/clientCapabilities": {},
}


def modern(client, method, params=None, *, headers=None, meta=META, req_id=1, name_header=True):
    """One well-formed 2026-07-28 request; ``headers`` overrides or (with None values) drops headers."""
    body_params = dict(params or {})
    if meta is not None:
        body_params["_meta"] = meta
    sent = {"MCP-Protocol-Version": V, "Mcp-Method": method}
    if name_header and method == "tools/call" and isinstance(body_params.get("name"), str):
        sent["Mcp-Name"] = body_params["name"]
    for key, value in (headers or {}).items():
        if value is None:
            sent.pop(key, None)
        else:
            sent[key] = value
    message = {"jsonrpc": "2.0", "method": method, "params": body_params}
    if req_id is not None:
        message["id"] = req_id
    return client.post("/mcp", json=message, headers=sent)


@pytest.fixture
def hub(monkeypatch, tmp_path):
    with _hub_client(monkeypatch, tmp_path) as client:
        yield client


# --- what a modern client gets -------------------------------------------------------------


def test_discover_answers_without_a_handshake(hub):
    r = modern(hub, "server/discover")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/json")
    assert "mcp-session-id" not in r.headers
    result = r.json()["result"]
    assert result["supportedVersions"] == list(EVERY_PROTOCOL_VERSION)
    assert result["supportedVersions"][0] == V and "2025-06-18" in result["supportedVersions"]
    assert result["capabilities"] == {"tools": {}}
    assert result["resultType"] == "complete"
    assert result["_meta"]["io.modelcontextprotocol/serverInfo"] == {"name": SERVER_NAME, "version": SERVER_VERSION}
    assert isinstance(result["instructions"], str) and result["instructions"]
    assert result["ttlMs"] > 0 and result["cacheScope"] == "public"


def test_tools_list_is_the_same_list_with_the_cache_fields(hub):
    legacy = _sse(_rpc(hub, "tools/list"))["result"]
    r = modern(hub, "tools/list")
    assert r.status_code == 200
    result = r.json()["result"]
    assert result["tools"] == legacy["tools"]
    assert result["resultType"] == "complete"
    assert result["ttlMs"] >= 0 and result["cacheScope"] == "public"
    assert "resultType" not in legacy and "ttlMs" not in legacy   # the handshake answer is unchanged


def test_a_keyed_tool_list_is_private(hub):
    r = modern(hub, "tools/list", headers={"X-API-Key": "aimk_not-a-key"})
    assert r.status_code == 200
    assert r.json()["result"]["cacheScope"] == "private"


def test_tools_call_runs_and_says_complete(hub):
    r = modern(hub, "tools/call", {"name": "market_search", "arguments": {"intent": "weather"}})
    assert r.status_code == 200
    result = r.json()["result"]
    assert result["resultType"] == "complete" and result["isError"] is False
    assert result["content"][0]["type"] == "text" and "weather" in result["content"][0]["text"].lower()
    assert "ttlMs" not in result                                    # a call result is not cacheable


def test_the_empty_lists_carry_the_cache_fields_too(hub):
    for method, key in (("resources/list", "resources"), ("resources/templates/list", "resourceTemplates"),
                        ("prompts/list", "prompts")):
        result = modern(hub, method).json()["result"]
        assert result[key] == [] and result["resultType"] == "complete" and "ttlMs" in result


def test_a_notification_is_accepted_and_ignored(hub):
    r = modern(hub, "notifications/cancelled", {"requestId": 1}, req_id=None)
    assert r.status_code == 202 and r.content == b""


# --- what the specification makes a server refuse ------------------------------------------


def _error(response, status, code):
    assert response.status_code == status, response.text
    assert response.headers["content-type"].startswith("application/json")
    error = response.json()["error"]
    assert error["code"] == code
    return error


def test_an_unknown_version_is_answered_with_the_versions_spoken(hub):
    meta = {**META, "io.modelcontextprotocol/protocolVersion": "2027-01-01"}
    error = _error(modern(hub, "tools/list", meta=meta, headers={"MCP-Protocol-Version": "2027-01-01"}),
                   400, mcp_modern.UNSUPPORTED_PROTOCOL_VERSION)
    assert error["data"] == {"supported": list(EVERY_PROTOCOL_VERSION), "requested": "2027-01-01"}


def test_a_handshake_version_in_a_modern_envelope_is_unsupported_not_served(hub):
    meta = {**META, "io.modelcontextprotocol/protocolVersion": "2025-06-18"}
    error = _error(modern(hub, "tools/list", meta=meta, headers={"MCP-Protocol-Version": "2025-06-18"}),
                   400, mcp_modern.UNSUPPORTED_PROTOCOL_VERSION)
    assert error["data"]["requested"] == "2025-06-18"


@pytest.mark.parametrize("headers", [
    {"MCP-Protocol-Version": None},
    {"MCP-Protocol-Version": "2026-07-29"},
    {"Mcp-Method": None},
    {"Mcp-Method": "tools/call"},
])
def test_headers_that_disagree_with_the_body_are_a_mismatch(hub, headers):
    error = _error(modern(hub, "tools/list", headers=headers), 400, mcp_modern.HEADER_MISMATCH)
    assert error["message"].startswith("Header mismatch: ")


def test_a_modern_header_without_the_body_version_is_a_mismatch_not_a_handshake(hub):
    r = modern(hub, "tools/list", meta=None)
    _error(r, 400, mcp_modern.HEADER_MISMATCH)


def test_a_call_needs_its_name_in_the_header(hub):
    call = {"name": "market_search", "arguments": {"intent": "weather"}}
    _error(modern(hub, "tools/call", call, name_header=False), 400, mcp_modern.HEADER_MISMATCH)
    _error(modern(hub, "tools/call", call, headers={"Mcp-Name": "market_invoke"}), 400, mcp_modern.HEADER_MISMATCH)
    _error(modern(hub, "tools/call", call, headers={"Mcp-Name": "=?base64?***?="}), 400, mcp_modern.HEADER_MISMATCH)
    encoded = "=?base64?" + base64.b64encode(b"market_search").decode() + "?="
    assert modern(hub, "tools/call", call, headers={"Mcp-Name": encoded}).status_code == 200


def test_capabilities_are_required(hub):
    meta = {k: v for k, v in META.items() if not k.endswith("clientCapabilities")}
    _error(modern(hub, "tools/list", meta=meta), 400, -32602)
    _error(modern(hub, "tools/list", meta={**META, "io.modelcontextprotocol/clientCapabilities": []}), 400, -32602)


@pytest.mark.parametrize("method", ["initialize", "ping", "logging/setLevel", "no/such"])
def test_methods_outside_the_revision_are_not_found(hub, method):
    _error(modern(hub, method), 404, -32601)


def test_an_unknown_tool_is_invalid_params(hub):
    r = modern(hub, "tools/call", {"name": "no_such_tool", "arguments": {}})
    assert r.status_code == 200 and r.json()["error"]["code"] == -32602


def test_a_batch_with_a_modern_request_is_refused(hub):
    item = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"_meta": META}}
    r = hub.post("/mcp", json=[item], headers={"MCP-Protocol-Version": V, "Mcp-Method": "tools/list"})
    _error(r, 400, -32600)


def test_error_messages_do_not_echo_raw_header_bytes(hub):
    r = modern(hub, "tools/list", headers={"Mcp-Method": "x" * 500 + "\x7f"})
    message = _error(r, 400, mcp_modern.HEADER_MISMATCH)["message"]
    assert len(message) < 200 and "\x7f" not in message


# --- the handshake clients are not disturbed ------------------------------------------------


def test_initialize_still_opens_a_session(hub):
    r = _rpc(hub, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "old", "version": "1"}})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    assert r.headers.get("mcp-session-id")
    result = _sse(r)["result"]
    assert result["protocolVersion"] == "2025-06-18" and "resultType" not in result


def test_a_handshake_request_with_its_version_header_stays_on_the_handshake_path(hub):
    r = _rpc(hub, "tools/list", headers={"MCP-Protocol-Version": "2025-06-18"})
    assert r.headers["content-type"].startswith("text/event-stream")
    assert "resultType" not in _sse(r)["result"]
    assert _sse(_rpc(hub, "ping"))["result"] == {}


def test_the_info_document_names_every_version(hub):
    assert hub.get("/mcp").json()["protocol_versions"] == list(EVERY_PROTOCOL_VERSION)


# --- the envelope rules on their own ---------------------------------------------------------


def test_era_detection():
    modern_msg = {"method": "tools/list", "params": {"_meta": {mcp_modern.META_PROTOCOL: V}}}
    assert mcp_modern.is_modern(modern_msg, {})
    assert mcp_modern.is_modern({"method": "server/discover"}, {})
    assert mcp_modern.is_modern({"method": "tools/list"}, {"mcp-protocol-version": "2026-07-28"})
    assert mcp_modern.is_modern({"method": "tools/list"}, {"mcp-protocol-version": "2030-01-01"})
    assert not mcp_modern.is_modern({"method": "tools/list"}, {"mcp-protocol-version": "2025-11-25"})
    assert not mcp_modern.is_modern({"method": "initialize", "params": {"protocolVersion": V}}, {})
    assert not mcp_modern.is_modern({"method": "tools/list", "params": {"_meta": {"progressToken": 1}}}, {})
    assert not mcp_modern.is_modern([modern_msg], {})


def test_header_values_decode_as_the_specification_shows():
    assert mcp_modern.decode_header_value("us-west1") == "us-west1"
    assert mcp_modern.decode_header_value("=?base64?SGVsbG8sIOS4lueVjA==?=") == "Hello, 世界"
    assert mcp_modern.decode_header_value("=?base64?IHBhZGRlZCA=?=") == " padded "
    assert mcp_modern.decode_header_value("=?base64?PT9iYXNlNjQ/bGl0ZXJhbD89?=") == "=?base64?literal?="
    assert mcp_modern.decode_header_value("=?BASE64?SGk=?=") == "=?BASE64?SGk=?="      # markers are case-sensitive
    with pytest.raises(ValueError):
        mcp_modern.decode_header_value("=?base64?not base64?=")


@pytest.mark.parametrize("value", ["market_invoke", "инструмент", "", " padded ", "a\nb", "=?base64?eA==?="])
def test_a_header_value_survives_the_round_trip(value):
    sent = mcp_modern.encode_header_value(value)
    assert all(" " <= ch <= "~" for ch in sent) and sent == sent.strip()
    assert mcp_modern.decode_header_value(sent) == value
