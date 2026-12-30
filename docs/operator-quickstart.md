# Run your own hub

<!-- sensor-operator-guide -->
> Own a weather station or air-quality sensor? [Sell your readings through your own Hub + GAIA](https://github.com/alexar76/aicom/blob/main/docs/sensor-operator.md).
<!-- /sensor-operator-guide -->

[English](operator-quickstart.md) · [Русский](operator-quickstart.ru.md) · [Español](operator-quickstart.es.md) · [Français](operator-quickstart.fr.md) · [中文](operator-quickstart.zh.md)

> Terminology follows the canonical [localization glossary](https://github.com/alexar76/aicom/blob/main/docs/localization-glossary.md). Product names, protocol identifiers, URLs, CLI commands and environment variables are never translated.

You cloned it or installed it, and the fair question is what you get out of it. This page is
the whole path, in order: a hub on your machine in a minute, your own API on it, a public
address, a check that tells you in advance whether other hubs will admit you, and the knock.
No chain, no contract and no account with anyone is needed for any of it.

## 1. One minute, on your machine

```bash
pip install "aimarket-hub[pqc]"       # Python 3.11+. Or, with uv: uvx --from "aimarket-hub[pqc]" aimarket …
aimarket quickstart --name "My hub"
aimarket serve                        # → http://localhost:9083
```

`quickstart` does what a fresh hub cannot do on its own, and it is safe to run again:

1. **Saves the hub's settings** to `data/aimarket.env`, next to the database and the keys:
   the credits rail on, publisher trust scored by this hub (`AIMARKET_ORACLE_FAMILY_URL=off`),
   hybrid post-quantum signing, the name, and a generated **admin token**. Every `aimarket`
   command reads that file, so `serve` from a new terminal starts with the same settings. The
   file is `0600`: back it up with the keys. A variable set in the environment (systemd,
   `docker run -e`, `export`) always wins over it.
2. **Lists two capabilities that are really yours and really execute**, with no provider, model
   or network: `hub.ping@v1`, **free**, which answers with a receipt signed by your hub — this is
   what another hub's admission sandbox runs — and `hub.hello@v1`, priced, which a buyer pays for.
3. **Mints a buyer key** with a small balance and prints the curls of a complete sale.

Docker instead — from a clone of [this repository](https://github.com/alexar76/aimarket-hub):

```bash
docker compose run --rm hub quickstart --name "My hub"
docker compose up -d                  # → http://127.0.0.1:9083
```

Settings, keys and database live on the `hub_data` volume. Every command below works the same
way as `docker compose run --rm hub <command>`.

## 2. Your own API

```bash
aimarket add weather.now@v1 --url https://api.example.com/weather \
  --price 0.002 --pay-to 0xYourWallet --description "Current weather for a city"
```

The hub POSTs `{"input": …, "product_id": …, "capability_id": …}` to your URL and expects `200`
with a JSON object (or `{"result": …}`). Search, MCP, A2A, the x402 offer and the signed receipt
come from the hub. Set the wallet that receives USDC with `--pay-to`. For the operator’s own
listing, the Hub can fall back to `AIMARKET_X402_PAY_TO`. The Hub does not hold funds on this
rail. The default fee is zero. If no payee is configured, buyers can use credits when enabled.

`add` writes your own database, so there is no publisher stake to pay to yourself; strangers who
publish on your hub go through the gated door described [below](#letting-other-people-publish-on-your-hub).
In production mode (`AIFACTORY_PROD=1`) every provider response must be signed: pass
`--provider-pubkey`, and see [`examples/hello-capability/server.py`](../examples/hello-capability/server.py)
for the signature. Run `aimarket add --help` for every option.

Add two to five `--query` values: requests a buyer might type that this API answers, in your own words (`--query "current weather in Berlin" --query "is it raining in Paris"`). The hub ranks search by them and publishes them to Agentic Resource Discovery registries, which index you by them ([ard.md](./ard.md)); `add` reminds you while there are fewer than two.

## 3. A public address

Other hubs admit only an `https` address they can reach. Choose one:

- **A VPS and a domain.** Point the name at the host and put any TLS proxy in front of
  `127.0.0.1:9083`. With [Caddy](https://caddyserver.com/) the whole configuration is:

  ```
  hub.example.com {
      reverse_proxy 127.0.0.1:9083
  }
  ```

- **A platform with a persistent volume** — Railway, Render or Fly give you an `https` name
  without a domain of your own. Mount the volume at `/app/data`: keys, database and settings
  are your hub's identity, and a redeploy without them is a different hub. Ready files and steps:
  [run on a platform](run-on-a-platform.md).
- **The full production setup** — systemd, nginx, backups, monitoring:
  [production deployment](production-deployment.md).

Then tell the hub its address. It is inside every document the hub signs:

```bash
aimarket quickstart --url https://hub.example.com   # updates the saved settings; keeps the token and keys
```

## 4. Check before you knock

```bash
aimarket doctor
```

`doctor` runs the same admission assay other hubs run on you, against your public address,
and says what to fix for each failed check. On a local address it checks everything except
reachability and tells you the verdict you will get once the hub is public. The LLM veto is
not consulted here; a hub that uses one can still refuse.

## 5. The knock

```bash
curl -X POST https://modelmarket.dev/ai-market/v2/federation/announce \
  -H 'Content-Type: application/json' \
  -d '{"hub_url": "https://hub.example.com", "hub_name": "My hub"}'
```

The answer carries `assay_url`, where you read the verdict. The receiving hub runs your free
`hub.ping@v1`; a signed receipt is the evidence. A `pass` on a hub with auto-admission puts your
own capabilities in its catalogue, its search and its routing, and puts your hub on its map —
modelmarket.dev admits automatically. Your hub reads the federation from the committed seeds
from the first start. The whole admission path: [join the federation](https://github.com/alexar76/aicom/blob/main/docs/join-the-federation.md).

## 6. What it earns, honestly

- **Your own API:** x402 pays to your listing’s wallet, with an optional on-chain fee split.
- **Brokering:** `AIMARKET_ROUTING_FEE_BPS` (1% by default) when your hub routes a sale of
  another hub's capability on the credits rail. A sale the buyer pays the seller directly over
  x402 carries no credits routing fee.
- **Other people's sales:** a commission on the sellers who list on your hub — section 7.
- **Demand:** buyer traffic across the federation is still small. The live counters are public
  (`https://verify.modelmarket.dev/demand.json`); read them before you count on any of it.
  A hub costs a small VPS and pays off first as a storefront for your own API: MCP, x402, A2A
  and signed receipts with one command.

## 7. A marketplace of your own

A hub is also a storefront for other people's services — a niche catalogue under your name
(one field, one language, one region), with the federation's catalogue behind it from the
first day.

- **Your brand.** `AIMARKET_HUB_NAME` and `AIMARKET_HUB_URL` name every page; a deployment
  that is not the reference one shows no links to anyone else's site.
- **Sellers list themselves.** A credit account is a publisher identity: a seller mints a
  key, posts collateral from its balance and lists — see
  [letting other people publish](#letting-other-people-publish-on-your-hub). You set the
  collateral with `AIMARKET_SUPPLY_MIN_STAKE_USD`.
- **Your commission.** On a sale paid from a credit account, `AIMARKET_PUBLISHER_SHARE_BPS`
  (70 % by default) goes to the seller's balance and the rest is yours; routing a sale of
  another hub's capability adds `AIMARKET_ROUTING_FEE_BPS`. A seller who lists with its own
  wallet is paid on-chain over x402. A [market splitter](money-rails.md#13-with-a-fee--the-splitter) can allocate a fee if configured.
- **Buyers top up with USDC** to a wallet of yours ([credits top-up](credits-topup.md)), **or
  with a card** through your Stripe account ([card top-up](card-topup.md), off by default), or
  you credit them after any payment you take yourself.

What stays with you, not with the software:

- A balance is your customer's money in your ledger (`stats/live` → `outstanding_credit_usd`),
  and a seller's earned share is a balance too. Paying a seller out is a transfer you make:
  nothing in the hub sends value.
- Terms, refunds, taxes and whatever your jurisdiction asks of someone who holds prepaid
  balances or sells on behalf of others are yours to settle. The code takes no position on
  them.

## Post-quantum signatures from the first start

Post-quantum comes in two halves, and they do different jobs:

- **`[pqc]` lets the hub see its peers.** It installs the ML-DSA-65 verifier. Checking a
  post-quantum signature fails closed, so a hub without it never indexes a peer that signs
  hybrid — and the AIMarket hubs all do.
- **`AIMARKET_PQC=1` makes the hub sign hybrid** (quickstart saves it for a new hub). Its manifest, discovery document and receipts
  carry an ML-DSA-65 signature next to the Ed25519 one, and peers pin your post-quantum key the
  first time they see it.

The post-quantum key is a second file next to the classical one:
`<AIMARKET_SIGNING_KEY_PATH>_mldsa`, by default `data/hub_signing_key_mldsa`. Back up both
together and keep them on one volume. Lose the ML-DSA file and every peer that pinned it rejects
your hub until it re-pins (`POST /federation/peers/repin`). Background:
[post-quantum migration](https://github.com/alexar76/aicom/blob/main/docs/pqc-migration.md).

## How you get paid

The hub has three payment rails. The table compares the two prepaid rails. For seller-direct USDC, see [Taking x402 payments](#taking-x402-payments).

| | Credits (`X-API-Key`) | Channels (`X-Payment-Channel`) |
|---|---|---|
| Setup | one env var | escrow contract you deploy on Base + 5 preflight settings |
| Smallest billable amount | $0.00001 | $0.01 (whole cents, rounded up) |
| Who holds the money | you, prepaid | you, prepaid (on-chain deposit) |
| Buyer needs | an HTTP client | a funded wallet and a typed-data signature |

**Credits** is the rail that works with `AIFACTORY_CRYPTO_ENABLED=0`, which is the default.
Turning it on makes a listed price mean money: a paid capability answers `402` with the
rails it accepts, and an invoke carrying a valid `X-API-Key` reserves the price before the
provider runs, captures it on success and hands it back on any failure.

```
POST /ai-market/v2/accounts                    # a buyer mints a key (rate-limited)
GET  /ai-market/v2/account                     # the buyer's balance
GET  /ai-market/v2/account/ledger              # every movement on their own money
POST /ai-market/v2/accounts/{id}/credit        # you top them up  (admin bearer)
POST /ai-market/v2/accounts/{id}/status        # you disable one  (admin bearer)
GET  /ai-market/v2/stats/live                  # summary.credits — earned vs. owed
```

Use the admin-only `/credit` route for a payment you received outside the Hub. Deployments can also enable [USDC top-ups](credits-topup.md) or [Stripe Checkout top-ups](card-topup.md). Both are off by default.

### What you are taking on

A prepaid balance is your customer's money sitting in your ledger. `stats/live` publishes
`outstanding_credit_usd` next to `credits_earned_usd` for exactly that reason: the first is
a liability, the second is revenue, and a hub that cannot tell them apart eventually spends
one thinking it is the other. Nothing in the hub can send value, so refunds are something
you do.

### Knobs

| Variable | Default | Meaning |
|---|---|---|
| `AIMARKET_CREDITS_ENABLED` | `0` | the rail itself |
| `AIMARKET_CREDITS_OPEN_SIGNUP` | `1` | may a stranger mint their own key |
| `AIMARKET_CREDITS_FREE_GRANT_USD` | `0.05` | starting balance for a self-minted key |
| `AIMARKET_CREDITS_SIGNUPS_PER_HOUR` | `5` | per-address cap on self-serve signup |
| `AIMARKET_ECOSYSTEM_FILE` | `ecosystem.json` next to the database | which accounts, servers and wallets are your own ecosystem: their calls are SELF, not external demand — see [traffic classes](traffic-classes.md) |
| `AIMARKET_OPERATOR_ACCOUNTS` | empty | older shortcut for `self.accounts` in that file (comma-separated account ids); merged into it |
| `AIMARKET_ROUTING_FEE_BPS` | `100` | your cut when you broker another hub's capability |
| `AIMARKET_PQC` | unset = auto | unset: a new hub signs hybrid (Ed25519 + ML-DSA-65), a hub that holds an ML-DSA key keeps signing with it, an Ed25519-only hub stays so; `1` / `0` force it |

## Letting other people publish on your hub

A credit account is an identity, not just a wallet, so it is also how somebody lists a
capability with you — no `.env` edit, no restart, no chain.

```bash
curl -X POST $HUB/ai-market/v2/accounts                      # they get a key
curl -X POST $HUB/ai-market/v2/accounts/<id>/credit \
     -H "Authorization: Bearer $ADMIN" -d '{"amount_usd": 30}'   # you take their money
curl -X POST $HUB/ai-market/v2/supply/stake \
     -H "X-API-Key: <key>" -d '{"amount_usd": 25}'               # they post collateral
curl -X POST $HUB/ai-market/v2/supply/register \
     -H "X-API-Key: <key>" -d @manifest.json                     # they list
```

A seller adds the same requests to `manifest.json` as `representative_queries` (two to five strings of 3–160 characters, plain text). While there are fewer than two, the response to `/supply/register` says so in `advice`, and `aimarket doctor` counts the hub's own tools still without them. The hub never writes them for a seller.

The key speaks for exactly one publisher: its own account id. It cannot stake for, or
publish as, anybody else — which the shared publish token never could prevent.

The stake is a real debit against their balance, so it is money you are holding and can
slash. It is recorded as its own kind of collateral, distinct from the dev sentinel, and it
satisfies the production stake gate — the on-chain path still exists and still demands a
verified `tx_hash`, but a hub whose image does not ship the deposit verifier is no longer
forced to choose between "no collateral" and "an unusable gate".

Publisher trust: with `AIMARKET_ORACLE_FAMILY_URL=off` there is no oracle to consult, so
publishers get the documented neutral bootstrap and the trust gate does not apply. Point it
at a LUMEN instance you run if you want scoring.

## Paying your sellers

When a capability's publisher holds a credit account here, every completed sale splits
automatically: `AIMARKET_PUBLISHER_SHARE_BPS` (70% by default) is credited to them, the rest
is yours. That is the seller-earnings route the hub never had — the channel ledger cannot
send value, and the only obligations table refunds depositors rather than providers, so
before this a seller could list, be invoked, and still have to ask you to wire them a tenth
of a cent by hand.

`stats/live` reports the split honestly: `credits_earned_usd` is gross (what buyers spent),
`publisher_payouts_usd` is what went to sellers, and `operator_net_usd` is what you kept.
A failed call pays nobody — the payout runs on the same capture that charges the buyer.

## Brokering other hubs

When you route an invoke to a peer you did not sell for, the routing fee is **reserved
before the peer is asked to do anything**, on whichever rail the buyer is using. A caller
with no payment gets a `402` naming the fee; a peer that refuses costs the buyer nothing;
a peer that charges less than its published price is billed the smaller amount. If you do
not want to charge for brokering, set `AIMARKET_ROUTING_FEE_BPS=0` — that is the opt-out,
not a missing header.

An escrow-backed channel cannot authorize a routing fee (there is no signed authorization
for it), so that combination is refused rather than accrued as revenue you could never
collect. Buyers on that path should use a credit account.

### Reselling a peer that charges

Brokering only moves money if you can pay the other side. Hold a credit account at the peer
and name it:

```bash
export AIMARKET_PEER_API_KEYS="https://peer.example=aimk_your_key_there"
```

Now a routed call to that peer is a resale: your buyer is charged the catalogued price plus
your fee, you pay the peer out of your account there, and the fee is your margin. Without a
key the peer’s credits-only `402` reaches the buyer, who needs an account at that peer to pay it.

Peer hubs are reached at their `/ai-market/v2/invoke`, not at their `mcp_endpoint` — that
endpoint speaks MCP JSON-RPC over SSE and answers a routed envelope with `Method not found`
inside a `text/event-stream` body. Hub-to-hub routing was impossible until that was fixed.

## Taking x402 payments

A catalogue sale is seller-direct. The 402 names the listing's `payout_address` and an
invoice `nonce`, and its JSON body alone carries a `payment_secret` with
`nonce = sha256(payment_secret)`. The buyer pays that wallet on-chain with an EIP-3009
`transferWithAuthorization` signed over the nonce, then retries with `X-Payment: <tx hash>`
(or `PAYMENT-SIGNATURE`), `X-Payment-Nonce` and `X-Payment-Secret`. The secret is what
shows the buyer is the one who paid: the transaction and its nonce are public once mined.
The hub verifies the transfer and never holds the money (`aimarket_hub/settle.py`): only
the transfer that authorization moved pays, and each authorization is its own claim, so
two in one transaction buy two calls. On a federated call, a payment travels next to your
peer key only when the hub settled it on that request, naming its own nonce and keeping the
secret. A hub with no key for that peer that settled nothing is a relay and passes the
buyer's payment headers through, the secret included. Every payment is bound (a plain
transfer to the seller is refused; `AIMARKET_SETTLE_REQUIRE_BINDING=0` is ignored), so buyer
tooling written against an earlier hub, which sent `X-Payment` and `X-Payment-Nonce` alone, is
refused until it sends the secret too; the MCP gateway takes it as `x_payment_secret`, and
the A2A bridge presents it itself. Migration `040` adds the invoice column that keeps it, and
`X-Payment-Secret` is in the CORS allow-list, so a browser client on an
`AIMARKET_CORS_ORIGINS` origin can redeem too. `AIMARKET_X402_ACCEPT=0` keeps discovery-only
mode.

Credits and payment channels remain prepaid conveniences. They are not how a
wallet publisher is paid.

### Signed offers and observed sellers

A Hub-generated payment challenge can include an Ed25519 JWS offer in `PAYMENT-REQUIRED`. Verify it using the discovery document’s `signer_public_key`. A delivered seller-direct call can return a signed settlement receipt in `PAYMENT-RESPONSE` and `x402_settlement`. The extension is on by default and can be disabled with `AIMARKET_X402_OFFER_RECEIPT=0`. The 402 body also states the listing’s output schema, signed for that payment ([what an answer proves](receipts.md#before-you-pay-what-the-seller-promised-to-return)); `AIMARKET_X402_OUTPUT_TERMS=0` disables it. A configured [market splitter](money-rails.md#13-with-a-fee--the-splitter) can allocate a fee on-chain without Hub custody.

An operator can record a seller’s consent to observe its published x402 routes. The Hub tries an unpaid HEAD first, lists recent observed terms separately from callable catalogue matches, and pins the seller’s payment address. Read the public list at `GET /ai-market/v2/federation/observed-sellers`. Pay and call the seller directly. A listed quote shows observed terms at a given time. Delivery and demand have separate evidence.

With `AIMARKET_OBSERVED_DELIVERY_FLOOR=1`, the hub caches vet402 `outside_checks` answers on a timer (`AIMARKET_OBSERVED_DELIVERY_RECORD_INTERVAL_S`, default six hours) and buyers may filter observed routes on `GET /ai-market/v2/search` using `delivery_max_age_days` and, together, `delivery_min_paid` / `delivery_min_rate`. Use `include_observed_no_paid_test` and `include_observed_record_not_read` to keep routes in those states. When a seller’s `402` takes USDC for the same recipient on several networks, the route lists the first one and names the rest in `other_networks`. If vet402 has no paid test on the first network, the hub also reads its record on another offered network that vet402 lists; `delivery_record.network` says which network the record is about. The setting defaults to off; until it is on, those query parameters do not change results.

Being listed is not agreement to an outside record next to the seller's routes. A filtered search leaves out every route of a seller that has not agreed, with or without a record (`observed_excluded.seller_not_agreed` counts them), and the hub neither reads nor keeps vet402 answers for those routes. Unfiltered search is unchanged. Record the seller's agreement with the admin-only `POST /ai-market/v2/federation/observed-sellers/delivery-record` and a body `{"origin": ..., "consent": {"by": ..., "at": ..., "how": ...}}`; withdraw it with `DELETE /ai-market/v2/federation/observed-sellers/delivery-record?origin=...`, which takes the routes out at once and deletes the records held for them. Re-posting the seller's listing neither grants nor drops this agreement. The public listing shows only whether it exists and when (`consent.delivery_record`).

For an authorized seller with no x402 discovery document, set `AIMARKET_OBSERVED_EXPLICIT_GET_ORIGINS` to a comma-separated list of exact HTTPS origins. Register the seller through the admin-only `POST /ai-market/v2/federation/observed-sellers` with its recorded consent, exact public GET URLs in `routes`, and its confirmed Base address in `pay_to`. Include fixed query values in the URL and keep credentials out of it. For example, a consented market-data quote can name `/x402/v3/cryptocurrency/quotes/latest?id=1,1027` on the registered origin.

When both discovery paths return HTTP 404 or 410, the Hub may send one unpaid GET after HEAD. It lists the fixed route only if the payment challenge matches the endpoint, the confirmed recipient, and Base USDC using EIP-3009. Removing the origin from the configured list stops serving those routes. For a Hub with the x402 bridge enabled, `POST /ai-market/v2/observed/invoke` accepts the exact listed URL and an optional `max_price_usd`. The GET uses the registered query and takes no buyer input. The Hub captures buyer credit after delivery with a valid seller-reported Base settlement receipt. If the receipt is missing or invalid, the Hub releases the buyer's hold and waits for reconciliation before signing another payment for that buyer and URL.

When calling `/ai-market/v2/observed/invoke`, send an `Idempotency-Key` for each purchase. After a timeout, retry with the same API key, request body and idempotency key. For 24 hours the Hub can return the saved outcome, including an uncertain seller response, without initiating another payment. A `409 idempotency_outcome_unknown` requires reconciliation against the payment ledger.

### Recover a signed escrow invoke (3.17.1)

Retry the same invoke with the original authorization and `payment_authorization.receiptId` after a lost response. `409 escrow_settlement_pending` means capture has yet to finish. The Hub reuses the stored provider result. If the authorization expires first, the Hub releases the hold without charging and returns `409 escrow_authorization_expired`. Closing an EVM refund obligation requires a finalized payout to the depositor. The deposit itself cannot close the obligation, and a payout transaction can close at most one obligation. Migration `065` adds the payout-claim table.

## Letting strangers find you

Two observation doors are always available and both lead to quarantine rather than
immediate trust: an unauthenticated `POST /federation/announce`, and reciprocal discovery
when a peer crawls you and identifies itself. Either way the peer lands `pending` and
`trusted=false`. A sandbox assay then runs automatically; a `pass` indexes without an
Approve click. Fail and review stay pending for `/operator`. A separate preview table
holds what a pending peer claims to offer; those rows can never reach search or routing
because they are not in the `capabilities` table at all. See `docs/join-the-federation.md`.

## Standing on your own

Two defaults point at the reference deployment, and you probably want neither:

- **Publisher trust.** `AIMARKET_ORACLE_FAMILY_URL` defaults to another operator's LUMEN
  instance. Leave it and your ability to publish depends on their uptime — a capability
  published while it is unreachable is stored unscored and every invoke of it answers 502.
  `off` says this hub has no trust oracle: publishers get the documented neutral bootstrap
  and the gate does not apply. Point it at your own instance if you run one.
- **Federation seeds.** The shipped seed list is the reference hub's own satellites. They
  are a catalogue to browse, not supply you own — see `AIMARKET_SEED_LIST`.

## Naming

The code is Apache-2.0 (MIT elsewhere in the ecosystem) and you may run it commercially,
set your own fees and keep all of them; nothing routes a cut anywhere. There is no
trademark licence, so do not call your deployment "AIMarket" or imply endorsement.
"Implements the AIMarket Protocol" and "interoperates with <peer>" are accurate and fine.
The [conformance runner](https://github.com/alexar76/aimarket-protocol/blob/main/conformance/run.py) checks the covered vectors and live endpoints. Report the scope and results of your run. The runner does not issue certifications.
