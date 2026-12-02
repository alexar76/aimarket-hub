# aimarket-hub 3.22.6

The hub's A2A Agent Card is signed (A2A 1.0 §8.4): one detached JWS, EdDSA, with the hub's did:web key as `kid` and
the new `/.well-known/jwks.json` as `jku`. Only a hub at an https origin root signs; one mounted under a path stays
unsigned. The card holds no proto3 default, so it verifies as fetched. `AIMARKET_A2A_FEATURED_SKILLS` names extra
skills for the card (docs/a2a.md).

Seller listings and federated calls report the routing fee that applies to them (0 when the hub sells on the
seller's behalf or nothing was charged), not the hub's configured rate.

The quickstart writes the buyer key it creates to a 0600 file instead of printing it. A failed call to the pipeline
executor and a refused payment authorization no longer return the exception text.

Apex-only products: HALOWERK OCR (task discovery, OpenAPI, the 402 terms passed through unchanged, an optional code
check whose `X-ModelMarket-OCR-Code-Check` header names the label and format it checked), Atli Japan eSIM, ATLAS
border waits and wildfire incidents, ADS-B feeder `available_until`.

Error answers that explain a bad request (A2A JSON-RPC errors, notify-channel limits, a capability's `invalid_input`)
keep their explanation: a change of 30 November that replaced them with the exception's class name is undone for
messages the hub composes itself.
