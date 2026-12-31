# aimarket-hub 3.29.3

**An observed route says which request reaches its price.** Some x402 routes quote only a complete call: the bare
URL is refused and the same URL with a query is answered 402. A seller's discovery document can
give that query under `extensions.bazaar.info.input`; the hub did not read it, so a buyer who called the listed `url`
got a 400.

A GET route whose document gives an example query now carries `example_request` (`method`, `url`, `query`, `from`) in
the seller listing, in `/search` and in the MCP tool `market_search`. It is the seller's example, not a promise that
other values work. `url` is unchanged: consent, the recipient pin and vet402's check are keyed by it. The example is
taken whole or not at all (at most 16 scalar parameters of 200 characters, a URL of at most 1,000).

HEAD on the bare `url` is still asked first. When it brings no terms, the one unpaid GET that follows uses the example,
and the row names it in `probe_url`. A seller that answers 400 to a bare GET and has no HEAD can be listed this way.

Not changed: `/observed/invoke` still calls the bare `url`. No setting, no migration; the field appears after a
seller's next observation (six hours at most).
