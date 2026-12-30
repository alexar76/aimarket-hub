# aimarket-hub 3.29.0

**A 402 now states what the seller promised to return, signed for that payment.** Until now the buyer saw the price and
the payee before paying, signed by the hub, but not the promised result. The schema was only in the catalogue. A buyer who
checked an answer against a schema could show which terms it had fixed itself, not that the seller had published them.

For a listing with a published output schema, the JSON body of the 402 now carries:

- `accepts[].outputSchema`: the schema itself, up to 16 KB. This x402 V1 field was always `null` here;
- `extensions["aimarket-output-terms"].info.terms`: a JWS by the hub's signer over the capability, the SHA-256 of the
  schema's RFC 8785 bytes, the payment nonce of this 402, the hub whose catalogue wrote the schema, and the time.

The nonce is the one the buyer signs into the transfer, and the receipt binding of the paid answer names it beside
`output_sha256`. Promise, payment and answer can be checked together by a third party.

- The statement does not say that the answer matches the schema. The hub does not check that.
- The `PAYMENT-REQUIRED` header is unchanged: it already takes 2.5 KB, and proxies commonly stop at 4 KB. The payload of
  the x402 `offer-receipt` extension is unchanged too.
- A 402 for the hub's routing fee, for a listing without a schema, or without a payment nonce states nothing. A 402
  passed through from a peer stays the peer's.
- Over MCP, `market_invoke` returns the signed statement and leaves the schema out; `full: true` returns both.
- `aimarket_hub.x402_output_terms.verify(token, public_key, output_schema=…, payment_nonce=…)` checks a statement.

On by default; `AIMARKET_X402_OUTPUT_TERMS=0` turns it off. No migration. Docs, in five languages:
[what an invoke answer proves](receipts.md#before-you-pay-what-the-seller-promised-to-return).
