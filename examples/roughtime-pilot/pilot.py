#!/usr/bin/env python3
"""Local AIMarket pilot for a single RFC 10049 signed time sample."""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from aimarket_hub import receipt_binding
from aimarket_hub.signing import Signer
from aimarket_hub.supply_security import _bound_response_canonical

PRODUCT = "roughtime-pilot"
CAPABILITY = "time.signed_sample@v1"
TIMENL_ADDRESS = "rough.time.nl:5319"
TIMENL_KEY = "v2CievhgKsxzlWPwIkYFUXeA51Akhkv5uhJCj1/kbiY="
PROVIDER_URL = "http://127.0.0.1:3457/invoke"
NONCE = re.compile(r"[a-f0-9]{64}")


class WireError(RuntimeError):
    pass


def wire(binary: Path, *arguments: str, proof: str | None = None) -> dict:
    result = subprocess.run([str(binary.resolve()), *arguments], check=False,
                            input=proof, text=True, capture_output=True, timeout=8)
    if result.returncode:
        raise WireError(result.stderr.strip())
    return json.loads(result.stdout)


def listing(provider: Signer, url: str) -> dict:
    return {
        "product_id": PRODUCT, "capability_id": CAPABILITY,
        "name": "Signed Roughtime sample",
        "description": "Returns a signed RFC 10049 time sample for your nonce.",
        "invoke_url": url, "price_per_call_usd": 0.0,
        "provider_pubkey": provider.public_key_b64, "publisher_id": PRODUCT,
        "input_schema": {"type": "object", "properties": {
            "nonce": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
        }, "required": ["nonce"], "additionalProperties": False},
        "output_schema": {"type": "object", "properties": {
            "midpoint_us": {"type": "integer"}, "radius_us": {"type": "integer"},
            "proof": {"type": "string", "contentEncoding": "base64"},
        }, "required": ["midpoint_us", "radius_us", "proof"]},
    }


def provider_reply(body: dict, provider: Signer, sample) -> tuple[dict, str]:
    inp = body.get("input")
    if (body.get("product_id"), body.get("capability_id")) != (PRODUCT, CAPABILITY):
        raise ValueError("unknown capability")
    if (not isinstance(inp, dict) or inp.keys() != {"nonce"} or not isinstance(inp["nonce"], str)
            or not NONCE.fullmatch(inp["nonce"])):
        raise ValueError("input.nonce must be 32 bytes as lowercase hex")
    source = sample(inp["nonce"])
    result = {field: source[field] for field in ("midpoint_us", "radius_us", "proof")}
    signature = provider.sign_canonical(_bound_response_canonical(CAPABILITY, PRODUCT, inp, result))
    return {"success": True, "result": result}, signature


def check_hub(answer: dict, *, nonce: str, hub_url: str, hub_key: str,
              hub_pq_key: str | None = None) -> None:
    binding, receipt = answer["receipt_binding"], answer["receipt"]
    if not answer.get("success") or not receipt.get("success") or binding.get("hub") != hub_url:
        raise ValueError("hub result rejected")
    if (receipt.get("product_id"), receipt.get("capability_id")) != (PRODUCT, CAPABILITY):
        raise ValueError("unexpected capability in hub receipt")
    verified = receipt_binding.verify(binding, public_key_b64=hub_key, response=answer,
                                      input_payload={"nonce": nonce}, client_nonce=nonce,
                                      pq_public_key_b64=hub_pq_key)
    if not verified["valid"]:
        raise ValueError("hub signature or request binding rejected")


def check_source(binary: Path, answer: dict, nonce: str, source_key: str) -> dict:
    result = answer["result"]
    signed = wire(binary, "verify", nonce, source_key, proof=result["proof"])
    for field in ("midpoint_us", "radius_us"):
        if type(result[field]) is not int or result[field] != signed[field]:
            raise ValueError("hub result disagrees with the signed time interval")
    return signed


def demo(binary: Path, *, live: bool) -> dict:
    from fastapi.testclient import TestClient

    from aimarket_hub import outbound_http
    from aimarket_hub.api import create_app
    from aimarket_hub.config import HubConfig
    from aimarket_hub.database import HubDatabase
    from aimarket_hub.models import Capability
    from aimarket_hub.plugin import PluginRegistry

    first, next_nonce = secrets.token_hex(32), secrets.token_hex(32)
    source = (wire(binary, "query", first, TIMENL_ADDRESS, TIMENL_KEY) if live
              else wire(binary, "fixture", first))
    source_key = TIMENL_KEY if live else source["public_key"]
    hub_url = "https://roughtime-hub.test"

    with TemporaryDirectory(prefix="roughtime-pilot-") as scratch:
        state = Path(scratch)
        operator = Signer(state / "hub.key", pqc=False)
        provider = Signer(state / "provider.key", pqc=False)
        cap = Capability(**listing(provider, PROVIDER_URL))
        config = HubConfig()
        config.hub_url = hub_url
        config.auto_crawl = False
        db = HubDatabase(str(state / "hub.db"))
        try:
            db.upsert_capability(cap)

            async def provider_transport(url, *, json, **options):
                if url != PROVIDER_URL:
                    raise AssertionError(f"unexpected outbound request to {url}")
                # Intentionally return the old signed proof even for the second invocation.
                body, signature = provider_reply(json, provider, lambda nonce: source)
                return httpx.Response(200, json=body, headers={"X-Provider-Signature": signature})

            with (
                patch.dict(os.environ, {"AIFACTORY_CRYPTO_ENABLED": "0", "AIMARKET_HISTOR_URL": "",
                                        "AIMARKET_SUPPLY_REQUIRE_RESPONSE_SIG": "1",
                                        "AIMARKET_ORACLE_FAMILY_URL": "off"}),
                patch.object(outbound_http, "safe_post", provider_transport),
            ):
                app = create_app(config=config, db=db, signer=operator, plugins=PluginRegistry())
                with TestClient(app, base_url=hub_url) as client:
                    def call(nonce):
                        response = client.post("/ai-market/v2/invoke", headers={"X-Client-Nonce": nonce}, json={
                            "product_id": PRODUCT, "capability_id": CAPABILITY, "source_hub": "local",
                            "input": {"nonce": nonce},
                        })
                        response.raise_for_status()
                        return response.json()

                    original, rebound = call(first), call(next_nonce)
                    for nonce, answer in ((first, original), (next_nonce, rebound)):
                        response = client.post("/ai-market/v2/receipts/verify", json={
                            "receipt": answer["receipt"], "response": answer,
                            "input": {"nonce": nonce}, "client_nonce": nonce,
                        })
                        response.raise_for_status()
                        checked = response.json()
                        if not checked["valid"] or not checked["binding"]["valid"]:
                            raise AssertionError("the Hub refused its own receipt or binding")
        finally:
            db.close()

    check_hub(original, nonce=first, hub_url=hub_url, hub_key=operator.public_key_b64)
    signed = check_source(binary, original, first, source_key)
    try:
        check_hub(original, nonce=next_nonce, hub_url=hub_url, hub_key=operator.public_key_b64)
    except ValueError:
        pass
    else:
        raise AssertionError("the hub binding accepted the old response for the new nonce")

    check_hub(rebound, nonce=next_nonce, hub_url=hub_url, hub_key=operator.public_key_b64)
    try:
        check_source(binary, rebound, next_nonce, source_key)
    except WireError as exc:
        replay_reason = str(exc)
    else:
        raise AssertionError("Roughtime accepted the old proof for the new nonce")

    return {"source": TIMENL_ADDRESS if live else "offline fixture", "fresh_hub_binding": "valid",
            "fresh_roughtime_proof": "valid", **signed, "old_hub_binding": "rejected",
            "new_hub_binding_on_old_proof": "valid", "old_roughtime_proof": "rejected",
            "replay_reason": replay_reason}


def serve(binary: Path, provider: Signer, address: str, root_key: str, port: int) -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.path != "/invoke":
                self.send_error(404)
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if size not in range(1, 4097):
                    raise ValueError("invalid content length")
                raw = json.loads(self.rfile.read(size))
                if not isinstance(raw, dict):
                    raise ValueError("expected a JSON object")
                result, signature = provider_reply(raw, provider, lambda nonce: wire(
                    binary, "query", nonce, address, root_key))
            except (ValueError, UnicodeError):
                self.send_error(400, "invalid request")
                return
            except (WireError, OSError, subprocess.TimeoutExpired):
                self.send_error(502, "Roughtime proof unavailable")
                return
            response = json.dumps(result, separators=(",", ":")).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.send_header("X-Provider-Signature", signature)
            self.end_headers()
            self.wfile.write(response)

    with HTTPServer(("127.0.0.1", port), Handler) as server:
        server.serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wire", type=Path, default=Path(__file__).with_name("roughtime-wire"))
    commands = parser.add_subparsers(dest="command", required=True)
    show = commands.add_parser("demo")
    show.add_argument("--live", action="store_true", help="obtain a single sample from TimeNL")
    adapter = commands.add_parser("serve")
    adapter.add_argument("--provider-key", type=Path, required=True)
    adapter.add_argument("--address", default=TIMENL_ADDRESS)
    adapter.add_argument("--source-key", default=TIMENL_KEY)
    adapter.add_argument("--port", type=int, default=3457)
    catalog = commands.add_parser("listing")
    catalog.add_argument("--provider-key", type=Path, required=True)
    catalog.add_argument("--invoke-url", default=PROVIDER_URL)
    check = commands.add_parser("verify", help="read a Hub invoke response from stdin")
    check.add_argument("--nonce", required=True)
    check.add_argument("--hub-url", required=True)
    check.add_argument("--hub-key", required=True)
    check.add_argument("--hub-pq-key")
    check.add_argument("--source-key", default=TIMENL_KEY)
    args = parser.parse_args()
    if args.command == "demo":
        data = demo(args.wire, live=args.live)
    elif args.command == "serve":
        serve(args.wire, Signer(args.provider_key, pqc=False), args.address, args.source_key, args.port)
        return
    elif args.command == "listing":
        data = listing(Signer(args.provider_key, pqc=False), args.invoke_url)
    else:
        answer = json.load(sys.stdin)
        check_hub(answer, nonce=args.nonce, hub_url=args.hub_url, hub_key=args.hub_key,
                  hub_pq_key=args.hub_pq_key)
        data = check_source(args.wire, answer, args.nonce, args.source_key)
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()
