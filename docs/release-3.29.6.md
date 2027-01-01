# aimarket-hub 3.29.6

Eight findings of the audit of 2026-12-25 that nobody had looked at. No setting, no migration. Live on seven
hubs since 2026-12-31 (`artifacts/hub-3296-2026-12-31/`).

**Who a peer is.**

- A peer's row moves to a new address, trust included, only when both documents are signed by the same key and the new
  one names its own address. Before, it was enough that both pages showed the same public key, which anybody can copy.
- An address is filed as an alias of a known hub only when its document is signed by that hub's key. A copied key is
  reported as `key_claim_proven: false` and the row stays.
- A post-quantum key is pinned on first sight only when it signed the document.

**Who is paid.** The payees of an x402 seller and the "no routing fee" flag are taken from a peer's well-known only if
it verifies under the pinned key. An unsigned document is still read for a peer that has never signed one (signing it is
optional, and mach402.dev does not). A peer pinned with a post-quantum key, or seen signing by this process, cannot drop
the signature. What is left: a peer that signs with Ed25519 only is remembered until the hub restarts, not longer.

**Whose complaint counts.** A slash pulled from a peer is strong only when the complainant's key belongs to an admitted
hub other than the issuer. The issuer could make up any other key. Stored rows are judged again at start.

**A used-up trial.** With a `lifetime` allowance the hub answers `402 trial_quota_exhausted`, as its policy has always
said; it answered 429, "wait", about something that never renews. Renewing windows keep 429. When the MCP gateway or A2A
repeats the call without the trial and gets the answer, the caller gets that answer, not the earlier refusal.

**Catalogue and tools.**

- `/discover` lists every capability of a publisher that serves several at one URL; it listed one.
- The stdio MCP bridge serves clients of revision 2026-07-28. Each of their requests used to end in "Internal error".
- The operator desk sends its token when it loads the peers, so pending ones are shown again.
- The capital price snapshot serves a success rate only for a capability somebody invoked in the last 30 days, with the
  measured value. The neutral 0.5 of the others is reported as null and named in `nav_assumed`.
