# aimarket-hub 3.29.5

**Buying an observed GET route sends what the buyer asked for.** `POST /ai-market/v2/observed/invoke` dropped `input` for
a GET route without a word: a route that needs a query could not be bought, and one that answers anyway was paid for a
request the buyer had not made. `input` is now the query of a GET route (at most 16 parameters; text, numbers and
booleans of up to 200 characters). A nested value, or a parameter the listed `url` already sets, is refused with 400
before any credit is held.

When the seller refuses the call before quoting, the answer carries the route's `example_request`, if its document gives
one. The hub does not send the example by itself: what to buy is the buyer's choice.

Not changed: POST routes, fixed GET routes registered by the operator (they still take no input), price limits, the
payee check. No setting, no migration.
