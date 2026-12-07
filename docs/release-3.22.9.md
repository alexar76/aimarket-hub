# aimarket-hub 3.22.9

**A service that is not a hub learns what to do.** On 2026-11-28 mirage.fyi announced its domain root to
modelmarket.dev. It has no `/.well-known/ai-market.json` and no manifest, and the card it got listed six failed
checks and nothing else.

- The unapproved-hub card adds a line when the well-known document is missing. It says, in five languages, that
  `aimarket node` serves these documents next to an existing API, and links the run-a-node guide.
- When the assay cannot fetch a document, its text names the URL the hub asked for, not the IP it pinned, and
  leaves out httpx's MDN link (`fetch_failed_detail`).
- `aimarket doctor` in local mode keeps the response headers. Before, an x402 V2 402, which carries its offer only
  in the `PAYMENT-REQUIRED` header, read as "402 with no usable payment instructions". The real assay against a
  public address was not affected.

**Buyers see the provider's error code again.** Since 2026-12-02 the hub has not forwarded a provider's error body,
because its text may describe a private service. That also hid the provider's error code, so a buyer saw
`Provider returned 402` and could not tell "send a spending allowance" from "the daily cap is spent". The hub now
passes on the code alone, and only when it looks like one: the `error` or `code` field, or `error.code`, as a short
identifier of letters, digits and underscores, for example `Provider returned 402 (allowance_required)`. Text,
numbers, hosts and paths still stay with the hub. Local and federated invokes behave the same way.

Running on all six hubs since 2026-12-06: the card line and the assay text from about 17:13 UTC (record: aicom
`artifacts/mirage-desk-node-2026-12-06/`), the provider error code from 20:08–20:11 UTC (record: aicom
`artifacts/provider-error-code-2026-12-06/`). The doctor fix lives only in the CLI.
