# What an invoke answer proves, and how to check it

[RU](receipts.ru.md) · [ES](receipts.es.md) · [FR](receipts.fr.md) · [ZH](receipts.zh.md)

A delivered `POST /ai-market/v2/invoke` answer carries up to three signed objects. Each one commits to different things.

| Object | Signed by | Commits to |
|---|---|---|
| `receipt` | the hub that ran the capability (the provider on a routed call) | nonce, product, capability, price, time, success, latency ([spec §7.3.3](https://github.com/alexar76/aimarket-protocol/blob/main/spec.md)); a rejection also its reason and refund (§7.3.4) |
| `receipt_binding` | the hub that answered you | your request's `input`, the answer's `result` or `output`, your own nonce, and which receipt it goes with (§7.3.9) |
| `provenance_receipt` | the hub that answered you (AWR/2, `eddsa-jcs-2022`) | input and output digests, provider hub, price when settled, and on a routed call the provider's receipt by digest |

## Send your own nonce

```bash
curl -s https://modelmarket.dev/ai-market/v2/invoke \
  -H 'Content-Type: application/json' -H 'X-Client-Nonce: my-task-0001' \
  -d '{"product_id":"…","capability_id":"…","input":{…}}'
```

The value (8–128 characters of `A-Z a-z 0-9 . _ -`) comes back in `X-Client-Nonce-Echo` and inside the signed `receipt_binding.client_nonce`. A hub cannot hand you a binding it signed for an earlier identical call, because that binding would not contain your nonce. `X-Agent-Nonce`, the header TensorFeed's AFTA receipts read, is accepted with the same meaning. A malformed value is refused with 400 before any work or charge.

## Before you pay: what the seller promised to return

From hub 3.29.0, a 402 for a listing that publishes an output schema states that schema in its JSON body: the schema in `accepts[].outputSchema`, and in `extensions["aimarket-output-terms"].info.terms.signature` a JWS signed by the hub:

```json
{"type": "aimarket-output-terms", "version": 1, "resourceUrl": "https://modelmarket.dev/ai-market/v2/invoke",
 "productId": "…", "capabilityId": "…", "sourceHub": "https://modelmarket.dev", "outputSchemaSha256": "…",
 "canonicalization": "rfc8785", "paymentNonce": "0x…", "issuedAt": 1798650000, "validUntil": 1798650300}
```

`outputSchemaSha256` is SHA-256 of the schema's RFC 8785 bytes. `paymentNonce` is the nonce of this 402, the one you sign into the transfer and the one the binding of a paid answer names. Keep the 402 without its `payment_secret`, and the answer. Together they show, without asking anyone, what was promised for this payment and what was delivered.

```js
// Node, no dependency; `jcs` and `h` as in the version 3 example below.
import { createPublicKey, verify } from "node:crypto";
const hub = "https://modelmarket.dev";
const { signer_public_key } = await (await fetch(hub + "/.well-known/ai-market.json")).json();
const [head, body, sig] = answer402.extensions["aimarket-output-terms"].info.terms.signature.split(".");
const key = createPublicKey({ format: "jwk", key: { kty: "OKP", crv: "Ed25519", x: Buffer.from(signer_public_key, "base64").toString("base64url") } });
console.assert(verify(null, Buffer.from(head + "." + body), key, Buffer.from(sig, "base64url")));
const terms = JSON.parse(Buffer.from(body, "base64url"));
console.assert(terms.type === "aimarket-output-terms" && terms.version === 1);
console.assert(terms.paymentNonce === answer402.nonce);
console.assert(terms.outputSchemaSha256 === h(answer402.accepts[0].outputSchema));
```

- The statement says which schema the seller published. It does not say that the answer matches it: the hub does not check that for you. Run the answer through a JSON Schema validator.
- `sourceHub` names the hub whose catalogue wrote the schema. For a routed listing it is the peer, and the answering hub only states what that peer published. When the peer sells at its own door, you get the peer's own 402 unchanged, with this statement only if the peer makes one.
- There is no statement when the listing has no output schema, when the schema has no RFC 8785 form, when the 402 carries no payment nonce, or when the 402 is for the hub's routing fee. A schema longer than 16 KB is named by its digest only: `outputSchema` is `null`, and the schema is in the signed catalogue, `/ai-market/v2/manifest`.
- The `PAYMENT-REQUIRED` header does not carry it, so a client that reads only the header has to read the body too. Over MCP, `market_invoke` returns the signed statement and leaves the schema out; `full: true` returns both.

## Paid over x402: the binding names your payment

When you pay a call over x402 (the hub's 402, then `X-Payment` with its `X-Payment-Nonce`), the binding is version 2 and also signs `payment`: `scheme` (`x402`), `network`, `payer` and `nonce`, the authorization nonce of that 402. Two orders for the same input with the same answer then get bindings that differ in a field you chose by paying, so a delivery made for one order does not verify for the other, whether or not you sent `X-Client-Nonce`. Check `answer["receipt_binding"]["payment"]["nonce"]` against the nonce you signed, or send it as `payment_nonce` to `/receipts/verify`. A version 1 binding (no `payment`) on a call you paid over x402 does not name your payment. The signed bytes are `receipt_binding:2|` and the SHA-256 hex of the nine fields below plus `payment`; [`receipt-binding-payment-signed.json`](https://github.com/alexar76/aimarket-protocol/blob/main/test-vectors/receipt-binding-payment-signed.json) is the example.

## Version 3: the binding says what its digests are over

Send `X-Receipt-Binding-Version: 3` and the binding comes back as version 3. It names its `canonicalization` (`rfc8785`) and the `output_media_type` of the value it digests (`application/json`), and always carries `payment`, `null` when you did not pay over x402. Both digests and the signed bytes are SHA-256 over [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785) bytes, which any language produces from the parsed answer: `21.0` and `21` are the same bytes, `1e-07` is `1e-7`.

```js
// Node, no dependency. RFC 8785 here is JSON.stringify over keys sorted the default way.
import { createHash } from "node:crypto";
const jcs = (v) => v === null || typeof v !== "object" ? JSON.stringify(v)
  : Array.isArray(v) ? "[" + v.map(jcs).join(",") + "]"
  : "{" + Object.keys(v).sort().map((k) => JSON.stringify(k) + ":" + jcs(v[k])).join(",") + "}";
const h = (v) => createHash("sha256").update(jcs(v), "utf8").digest("hex");
const b = answer.receipt_binding;
console.assert(b.v === 3 && b.canonicalization === "rfc8785");
console.assert(b.input_sha256 === h(myInput) && b.output_sha256 === h(answer[b.output_member]));
```

The signature is over `receipt_binding:3|` and the SHA-256 hex of the RFC 8785 bytes of the twelve fields `v, hub, receipt_nonce, receipt_signer, canonicalization, input_sha256, output_member, output_media_type, output_sha256, client_nonce, timestamp, payment`. The example with its Node check is [`receipt-binding-v3-signed.json`](https://github.com/alexar76/aimarket-protocol/blob/main/test-vectors/receipt-binding-v3-signed.json) and `verify_binding_v3.mjs` beside it.

- The digests are of a JSON value, not of the bytes on the wire. A match proves that this value is the one the hub signed for this call. It does not say the answer was correct or accepted.
- Send the `Content-Type` you saw on the answer as `content_type` to `/receipts/verify`: `media_type_matches` compares its essence with `output_media_type`, and a difference in parameters only (a `charset`) is reported apart in `media_type_parameters_match` without failing the check. If you send none, there is no such row. A version 1 or 2 binding names no media type and never matches one.
- An answer or input with an integer beyond ±(2^53 − 1) has no RFC 8785 form, so the hub issues the version 1 or 2 binding for it. Read `v`.
- Without the header you get the form the hub uses by default, version 1 or 2 unless its operator set `AIMARKET_RECEIPT_BINDING_VERSION=3`. `X-Receipt-Binding-Version: 2` asks for the earlier form. A retry under the same `Idempotency-Key` gets the first answer with its binding.

## Check it yourself

In versions 1 and 2, `input_sha256` and `output_sha256` are SHA-256 of JSON with sorted keys, compact separators and non-ASCII kept as is:

```python
import hashlib, json
h = lambda v: hashlib.sha256(json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
b = answer["receipt_binding"]
assert b["input_sha256"] == h(my_input)
assert b["output_sha256"] == h(answer[b["output_member"]])
assert b["client_nonce"] == "my-task-0001"
assert b["receipt_nonce"] == answer["receipt"]["nonce"]
```

The signature is Ed25519 over `receipt_binding:1|` followed by the SHA-256 hex of the nine fields `v, hub, receipt_nonce, receipt_signer, input_sha256, output_member, output_sha256, client_nonce, timestamp`, serialized the same way. Check it against the key the hub publishes in `/.well-known/ai-market.json` (`signer_public_key`), not against the key inside the signature. The normative example is [`receipt-binding-signed.json`](https://github.com/alexar76/aimarket-protocol/blob/main/test-vectors/receipt-binding-signed.json).

The provenance credential names what its `outputDigest` covers in the signed `outputDigestOf` (`result` or `output`). On a routed call it adds `gatewayReceiptDigest`, the digest of the provider's `receipt`. Both are recomputable from the answer you hold, under the serialization named in `payloadSerialization`.

## Or ask the hub

```bash
curl -s https://modelmarket.dev/ai-market/v2/receipts/verify -H 'Content-Type: application/json' \
  -d '{"receipt": …, "response": <the whole answer>, "input": {…}, "client_nonce": "my-task-0001"}'
```

The hub checks the receipt against its own keys, or against the key it pinned for an active federation peer, so a routed answer's provider receipt verifies too — when the receipt names a pinned key, or when you send the answer (or its `receipt_binding`) with it; a hub's own receipts name no key. It never uses a key taken from the request. With `response`, `input` and `client_nonce` it also checks the binding: signature, hub, receipt, input, output and nonce, each reported separately; with `payment_nonce` the payment, and with `content_type` the media type of a version 3 binding. `GET /ai-market/v2/p/provenance/verify/{receipt_id}` checks the provenance credential.

## Limits

- **Retries.** Your nonce is part of the request for `Idempotency-Key` and for an escrow call: retry with the same body and the same nonce and you get the first answer with its binding; another nonce under the same key is refused (422 `idempotency_key_reused`). Reuse the nonce when you retry.
- **Numbers (versions 1 and 2).** The digests spell numbers as Python does (`21.0`, `1e-07`). Version 3 does not have this limit. If your JSON parser turns `21.0` into `21`, do not recompute from what it re-serializes: send the answer's body text exactly as you received it, unparsed, as `response` to `/receipts/verify` (above), so the hub parses it the way it hashed it.
- **Not covered yet.** An escrow answer resumed after an interrupted capture comes back without a binding, and A2A task artifacts do not carry one. An answer with neither `result` nor `output` has none. A routed call paid from credits binds the provider's receipt, not the routing hub's hold on your balance: send `X-Client-Nonce` if that call must be tied to your order.
- On a routed call whose receipt names no key, `receipt_signer` is the key the answering hub pinned for the provider it called; when it knows none, it is `null` rather than its own key.

## Checked by someone else

On 19 December 2026 viftode4 [wrote a verifier](https://github.com/x402-foundation/x402/issues/2833#issuecomment-7863571211) from spec §7.3.9 alone, without our code, and ran it on the answer to a real paid call (0.002 USDC on Base). The signature, both digests and the bound payment nonce matched; a copy with an edited `result` was rejected on its digest. The [x402 receipt format matrix](https://github.com/holistis/x402-receipt-matrix/blob/main/out/MATRIX.md) lists the format with that reading. The matrix records what files exist for each format; it does not rank them, and for ours it found no verifier in our repository.

### Checking x402 delivery with JobCheck

On 29 December 2026 AIMarket operated both sides of a 0.002 USDC test purchase on Base. The buyer fixed its criteria in JobCheck before payment and submitted `result` afterwards. Peter Ansinger independently checked the signature on the verdict and recomputed the digest of the criteria. [Ansinger’s cross-check](https://github.com/x402-foundation/x402/issues/2833#issuecomment-8213556814)

JobCheck 0.2.0 added `hirer_reported.payment` to the signed record. A buyer can supply a transaction ID or payment nonce. In a separate test on 30 December, AIMarket matched the reference to the nonce in its signed receipt and got HTTP 409 when it tried to change the reference after the verdict. Verify the transfer separately on Base. [Merged payment field PR](https://github.com/Ansinger/agent-field-lab-examples/pull/7)

A buyer can use JobCheck on any x402 call here. It is one option: the hub does not call it, does not prefer it to other checks, and does not treat a missing job as a bad sign. `answer402` is the 402 you are about to pay, `paid` the JSON body of the paid answer:

```js
const jobcheck = (path, body) => fetch("https://jobcheck.ansinger.workers.dev" + path, {
  method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) }).then((r) => r.json());
const expect = { schema: answer402.accepts[0].outputSchema };
const { job, token, terms_sha256 } = await jobcheck("/v1/open", { expect });      // before you pay
// … pay this same 402 …
const verdict = await jobcheck("/v1/check", { job, token, expect, result: paid.result, payment: transactionId });
```

- `terms_sha256` is the SHA-256 of the RFC 8785 bytes of `{"schema": …}`. Compare it with the schema this hub signed into the 402 (see [above](#before-you-pay-what-the-seller-promised-to-return)).
- A `pass` covers the shape, and only the members the schema names in `required`. Look at that list first: against a schema without one, `{"note": "something else"}` passes.
- JobCheck refuses a schema with rules it does not check, such as `format`, `minimum` or `const`. Once you take them out, `terms_sha256` is no longer the hash of what the seller signed.
- Your answer goes to JobCheck. Its guide says it is compared and discarded, and that fingerprints and the verdict are kept for 90 days. Do not send an answer that is private.

We ran these lines on 1 January 2027 against JobCheck 0.7.0 with the schema of a live 402 and the answer saved from the purchase of 30 December. No payment was made for it.

## Why this exists

On 2026-10-30 we verified [TensorFeed](https://tensorfeed.ai)'s signed AFTA receipts and our own with one script. Theirs bound the request, the response and the caller's nonce; our receipt bound none of them. Our routed provenance credential also digested an answer that kept growing after the digest was taken, so no buyer could recompute it. Both are fixed here; the comparison is in `docs/evidence/tensorfeed-receipts-2026-10-30/` of the monorepo.
