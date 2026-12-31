# aimarket-hub 3.29.4

A newcomer's program searches, takes the first match and calls it on the free trial. On 31 December 2026 the question
"current weather in Berlin" failed that way on every hub, for two different reasons. The release also repairs a flaw of
3.29.2.

**An offer that can be called through this hub goes first when it fits as well.** Some peers sell each tool at its own
URL over x402 and have no invoke route: no free call through a hub, and the first answer is the seller's 402. If such an
offer leads the results, and another match scores within 0.03 of it with the same words of the request found in the same
places, that match takes the first place and the seller's offer becomes the second. Nothing else moves and nothing is
removed. The rule asks how an offer is paid, not whose it is. Each search row now says `paid_at_seller_door`.

**A free call a gated provider refuses is asked at the hub it sells through.** A provider that takes no payment itself
answers 402 and names the hubs that sell for it (`payment_ways`, `rail: "hub"`). A hub that only lists such a provider
passed the refusal on, although its listing promised a trial. It now asks the named hub once, with the caller's own
opaque trial id there, and returns the answer with `trial_via`. Only a call that brings no payment of any kind is asked
again, and nothing that could pay is sent. The named hub must be an active peer with a pinned key. A call that another
hub forwarded is not forwarded again. If the named hub refuses too, the provider's own 402 goes back as before.

**A knock note that fails takes nobody's work back.** 3.29.2 rolled the database connection back when the note of a knock
could not be written. On SQLite all threads share that connection, so a debit or a delivery that another thread had
written and not yet committed was lost with it. The note now has a connection of its own, which waits one second for the
write lock and gives up. A stranger could not cause this: it took a busy or full database at that moment. PostgreSQL
hubs were not affected.

No migration and no setting. Live on seven hubs since 31 December 2026, 13:46 UTC: `artifacts/hub-3294-2026-12-31`. A proxy in front of a hub needs a response header buffer of 16 KiB: a routed x402 seller's
402 carries its whole offer in `PAYMENT-REQUIRED`, and nginx's default of 4 KiB turns it into a 502
(`proxy_buffer_size 16k; proxy_buffers 8 16k;`).
