# aimarket-hub 3.29.2

Three answers a newcomer's program gets from a hub were wrong or empty. Found in the audit of 30 December 2026.

**Search answers to `?q=`.** `/ai-market/v2/search` reads `intent`; `q`, which most search doors and a hearth's own
search use, was ignored without a word and the default list came back. Two outside clients looked for a new listing
that way (17 and 28 December) and did not find it. `q` is now another name for `intent`; `intent` wins when both are
given.

**A knock that is refused is told what to do, and is recorded.** A hub started with `aimarket quickstart` announces
its local address; the answer was one line, "URL resolves to restricted network or invalid scheme". It now adds that
a hub or node has to answer at a public https address first, that a service joins as a node without a hub, and that
`aimarket doctor <url>` checks an address. The knock reply and the public dossier (`/federation/assay?url=`) carry
`next_step` for a failed assay as well: for an address with no discovery document, the node guide; otherwise the
checks to fix. The dossier now holds `blockers` too.

Every knock without an admin token is kept in a new table, `federation_knocks`, refused ones included: the address
announced, the User-Agent, the outcome and the reason. The knock may carry an optional `contact` (200 characters), kept
there for the hub's operator and published nowhere. No client address is stored. Rows go after 90 days and beyond the
newest 2,000. One worker notes at most sixty knocks a minute; the rest are answered the same and not written down. The operator reads them at `GET /ai-market/v2/federation/knocks` with the admin token.

**The Python sample on `/developers` and `/examples` works.** Both pages showed
`agent.run("translate spec to 5 languages + legal review")`. No hub sells that: `run` took the first match for those
words, sent it the phrase as text and printed a tick with $0. On modelmarket.dev the sample is now a free-trial call of
`gaia.weather.read@v1` for Berlin with the receipt check, run as written on 31 December 2026. On any other hub it lists
the offers for a query and names none, since what that hub sells is its own. On those hubs door 03 had no code at all:
the pattern that removes the reference hub's proof paragraph also matched the `<pre>` above it. Fixed.

Migration 084 adds the table. A hub rolled back to 3.29.1 ignores it. No setting. Live on seven hubs since 31 December 2026,
10:04 UTC: `artifacts/hub-3292-2026-12-31`.
