# Disputes

A buyer who got a bad answer can file a dispute with the hub that served it. The operator closes it with an outcome, and
the hub keeps the record. Since hub 3.30.0.

**No money moves.** Closing a dispute takes nothing from the provider's stake and pays nothing to the buyer. What it
changes is the public count: `GET /ai-market/v2/reputation/{hub_url}` shows `disputes_confirmed`. Open, rejected and
withdrawn disputes are not counted, and none of them changes `trust_score`.

## Filing one, as a buyer

You need no account. You need the answer itself: its `receipt` and its `receipt_binding`. The hub signs the binding only
for an answer it delivered and gives it to nobody but you, so it shows that the call took place and that it was yours.

```bash
pip install cryptography
```

```python
import base64, json, time, urllib.request
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

answer = json.load(open("answer.json"))          # what POST /ai-market/v2/invoke returned
hub = answer["receipt_binding"]["hub"]
key = Ed25519PrivateKey.generate()               # keep it if you want to show later that the dispute is yours

d = {
    "dispute_id": "d-" + answer["receipt"]["nonce"],
    "invocation_id": answer["receipt"]["nonce"],
    "provider_hub": hub,                         # for a routed call: the hub that answered (your source_hub)
    "consumer_hub": "my-agent",
    "reason": "asked for French, got German",
    "requested_slash_pct": 0.0,                  # part of the signed text; no stake is touched
    "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
}
text = "|".join(f"{name}:{d[name]}" for name in d)
d["signature"] = base64.b64encode(key.sign(text.encode())).decode()
d["consumer_pubkey"] = base64.b64encode(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()
d["evidence"] = {"receipt": answer["receipt"], "receipt_binding": answer["receipt_binding"]}

request = urllib.request.Request(hub + "/ai-market/v2/reputation/disputes", json.dumps(d).encode(),
                                 {"content-type": "application/json"})
print(urllib.request.urlopen(request).read().decode())
```

If the call was routed (you sent a `source_hub`), put that address into `provider_hub`; with the hub's own address the
answer is `422`, and its `detail` names the right one.

The fields are signed in the order shown. `evidence` may hold more of your own data; all of it is limited to 32 KB and
is not covered by your signature.

| Answer | Meaning |
|---|---|
| `200` | recorded |
| `400` | a field is missing or malformed, or your signature does not match the fields |
| `409` | this call, or this `dispute_id`, already has a dispute |
| `413` | `evidence` is too large |
| `422` | the evidence does not show a call served here, or names another call or provider; the message says which |
| `429` | more than 6 a minute from your address |
| `503` | too many disputes are open; try later |

An answer without a `receipt_binding` (a plain-text answer of a bridged seller, for example) cannot be disputed this way.
Write to the operator, who can file it.

`GET /ai-market/v2/reputation/disputes/{dispute_id}` shows anyone where a dispute stands: provider, status, the
operator's note and the dates. Your reason and evidence are shown to the operator only.

## Closing one, as the operator

```bash
curl -s "$HUB/ai-market/v2/reputation/disputes?status=open" -H "Authorization: Bearer $AIMARKET_ADMIN_TOKEN"
```

```bash
curl -s "$HUB/ai-market/v2/reputation/disputes/$ID" -H "Authorization: Bearer $AIMARKET_ADMIN_TOKEN"
```

```bash
curl -s -X POST "$HUB/ai-market/v2/reputation/disputes/$ID/resolve" -H "Authorization: Bearer $AIMARKET_ADMIN_TOKEN" -H 'content-type: application/json' -d '{"outcome": "confirmed", "ruling_note": "the answer was in German"}'
```

`outcome` is `confirmed`, `rejected` or `withdrawn`. A dispute is closed once; a second attempt gets `409`. The note is
public, up to 2,000 characters. `slash_pct` is refused, so that nobody believes a stake was touched.

The operator can also file a dispute: the same `POST`, with the token and without a signature. No proof of the call is
asked for then, and the record says `mode: hub_operator`.

**Several people.** With `AIMARKET_ORACLE_AUTHORITIES` (Ed25519 public keys, comma-separated) and
`AIMARKET_ORACLE_THRESHOLD` set, `resolve` also needs `signatures: [{"pubkey", "sig"}, …]` from that many of them, each
over

```text
verdict|hub:{hub_url}|dispute:{dispute_id}|outcome:{outcome}|note:{ruling_note}
```

`GET /ai-market/v2/reputation/oracle/quorum` shows which of the two ways a hub uses.

**Limits.** At most 2,048 disputes are open at a time (`AIMARKET_MAX_OPEN_DISPUTES`); half of them may be about calls that
cost nothing. When the limit is reached new ones are refused and the ones on file stay.
