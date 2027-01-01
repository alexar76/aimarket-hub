"""MCP stdio transport for the local hub, using its existing gateway in process."""

from __future__ import annotations

import json
import os
import sys

import httpx

from aimarket_hub import mcp_modern
from aimarket_hub.stdio import serve


def _meta_of(message: dict) -> dict:
    params = message.get("params")
    meta = params.get("_meta") if isinstance(params, dict) else None
    return meta if isinstance(meta, dict) else {}


def _reply(response: httpx.Response) -> dict | None:
    """The gateway's one JSON-RPC message, or None when the answer holds none.

    The handshake revisions answer with a single SSE event, 2026-07-28 with plain JSON. A
    refusal is a JSON-RPC error under a 4xx status: the status belongs to HTTP, the error to
    the client, so the error is what goes to stdout.
    """
    text = response.text
    for line in text.splitlines():
        if line.startswith("data:"):
            text = line[5:]
            break
    try:
        reply = json.loads(text)
    except ValueError:
        return None
    if isinstance(reply, dict) and reply.get("jsonrpc") == "2.0" and ("result" in reply or "error" in reply):
        return reply
    return None


async def run(app, *, output=None) -> None:
    app.state.mcp_stdio = True
    headers = {"Accept": "application/json, text/event-stream"}
    # Optional buyer credential, never a CLI argument or protocol result.
    if key := os.environ.get("AIMARKET_MCP_API_KEY", "").strip():
        headers["X-API-Key"] = key
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://127.0.0.1",
        headers=headers,
    ) as client:
        async def dispatch(message):
            # A 2026-07-28 request states its version in the body and mirrors it into HTTP
            # headers. stdin has no headers, so they are written here; without them the gateway
            # answered every such request 400 and the client saw "Internal error".
            modern = mcp_modern.is_modern(message, {})
            request = client.build_request(
                "POST", "/mcp", json=message,
                headers=mcp_modern.request_headers(message) if modern else None)
            if modern and mcp_modern.META_PROTOCOL not in _meta_of(message):
                # The version an earlier `initialize` agreed on is not this request's version.
                request.headers.pop("MCP-Protocol-Version", None)
            response = await client.send(request)
            if session := response.headers.get("mcp-session-id"):
                client.headers["Mcp-Session-Id"] = session
            if response.status_code == 202:
                return None
            reply = _reply(response)
            if reply is None:
                response.raise_for_status()
                raise RuntimeError("Local MCP gateway returned no message")
            if message["method"] == "initialize" and "result" in reply:
                client.headers["MCP-Protocol-Version"] = reply["result"]["protocolVersion"]
            return reply

        await serve(dispatch, output=output or sys.stdout)
