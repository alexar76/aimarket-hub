# aimarket-hub 3.27.0

**A receipt binding that says what its digests are over.** The binding (spec §7.3.9) signed a digest of the request
and of the answer, but nothing in it told a reader which bytes were hashed, and the rule spelled numbers the way Python
does (`21.0`, `1e-07`), so a client in another language could not recompute a digest from the answer it had parsed.
It named no media type either. Both questions were raised for delivery receipts in general in
x402-foundation/x402#2833 on 26 December 2026.

- A buyer who sends `X-Receipt-Binding-Version: 3` gets a version 3 binding. It names its `canonicalization`
  (`rfc8785`) and the `output_media_type` of the value it digests (`application/json`), and always carries `payment`,
  `null` when the call was not paid over x402. Both digests and the signed bytes are SHA-256 over RFC 8785 bytes:
  `21.0` and `21` are the same bytes, `1e-07` is `1e-7`. The bytes are `receipt_binding:3|` and the SHA-256 hex of the
  twelve fields. `v` is bound, so a binding cannot be relabelled between versions.
- Without the header nothing changes: version 1, or 2 for a call paid over x402. An operator makes version 3 the
  default with `AIMARKET_RECEIPT_BINDING_VERSION=3`; `X-Receipt-Binding-Version: 2` then asks for the earlier form.
  An unknown value in the header is ignored, not refused.
- An answer or input RFC 8785 cannot carry (an integer beyond ±(2^53 − 1)) gets the earlier form; the buyer reads `v`.
- `POST /ai-market/v2/receipts/verify` checks all three versions and accepts `content_type`, the `Content-Type` the
  buyer saw on the answer: `media_type_matches` compares its essence with the type the binding names, and
  `media_type_parameters_match` reports a difference in parameters only, apart, without failing the check. A version
  1 or 2 binding names no type and does not match one.
- The digests are of a JSON value, not of the bytes on the wire. A match says which value the hub signed for the
  call, not that the answer was good.
- New module `aimarket_hub/rfc8785.py`: RFC 8785 with ECMAScript number serialization. It agrees with V8 on a
  million random doubles and with the samples of the RFC's Appendix B.
- New normative vector `aimarket-protocol/test-vectors/receipt-binding-v3-signed.json`, with a verifier that needs
  Node alone. The vectors of versions 1 and 2 are unchanged.
- The MCP tools follow the hub's default; they have no per-call way to ask for version 3.

**Also in this release**, already in main and rolled out with it:

- A route sold on several networks is judged by the network its paid test was made on (observed routes; the
  delivery floor stays off unless `AIMARKET_OBSERVED_DELIVERY_FLOOR` is set).
- Free-call counters are deleted after 15 days, addresses of the hourly limit after an hour, and the hub's own
  request log names no caller address unless `AIMARKET_LOG_CLIENT_ADDRESS=1`. modelmarket.dev has run this since
  26 December; the other hubs get it now.
- A provider whose name resolves too slowly is answered with 502 instead of the hub's own 500 (already on the six
  public hubs; new for the copy MOMUS checks).
