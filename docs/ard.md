# ARD — the hub's catalogue for Agentic Resource Discovery clients

> **Русский:** [ard.ru.md](./ard.ru.md) · **Español:** [ard.es.md](./ard.es.md) · **Français:** [ard.fr.md](./ard.fr.md) · **中文:** [ard.zh.md](./ard.zh.md)
>
> Code: [`ard.py`](../aimarket_hub/ard.py) · [`hub_routes/ard.py`](../aimarket_hub/hub_routes/ard.py) · Tests: [`tests/test_ard.py`](../tests/test_ard.py), [`tests/test_ard_conformance.py`](../tests/test_ard_conformance.py) · Schema check: [`docs/ard-conformance/`](./ard-conformance/)

Agentic Resource Discovery (ARD) describes how agentic resources (MCP servers, agents, skills,
data) are published, found and searched across federated registries. Version 1.0 was released
on 2026-12-17 ([specification](https://agenticresourcediscovery.org/spec/), repository
ards-project/ard-spec). It started as Internet-Drafts submitted to the IETF DAWN working group
in October 2026; the drafts' -01 revisions are to follow 1.0.

In ARD 1.0 an ARD entry is an [AI Catalog](./ai-catalog.md) catalog entry that may carry
further discovery terms, chiefly `representativeQueries`. Trust is AI Catalog's
`trustManifests`, and the well-known document is an AI Catalog document.

Every hub has answered in ARD formats since 3.18.0, and in ARD 1.0 since 3.24.0. It is
another door into the same catalogue, like the MCP and A2A doors: nothing about AIMarket
Protocol v2 changes. An ARD client finds the hub and its capabilities; it calls and pays the
v2 way (`POST /ai-market/v2/invoke`). Payment, receipts and federation admission are not part
of ARD and stay in v2.

## What the hub serves

| Path | Method | What it is |
|---|---|---|
| `/.well-known/ard.json` | GET, HEAD | The well-known document: the same bytes as `/.well-known/ai-catalog.json`, `application/ai-catalog+json`. Cacheable for an hour, with an ETag. |
| `/` | HEAD, GET | Carries `Link: <…/.well-known/ard.json>; rel="ard"` and `Link: <…/.well-known/ai-catalog.json>; rel="ai-catalog"`. |
| `/.well-known/did.json` | GET, HEAD | The `did:web` document that the trust manifests name as contributor and signer. |
| `/ard/v1` | GET | What this registry implements (not defined by ARD; a client may ignore it). |
| `/ard/v1/search` | POST | Search: text, filters, pages. |
| `/ard/v1/explore` | POST | Facet counts over what a query selects. |
| `/ard/v1/agents` | GET | Every entry, in a stable order. |
| `/ard/v1/capability` | GET, HEAD | The descriptor of one capability: the document an entry's `url` points at. |

All of them are public and read-only.

## The well-known document

ARD 1.0 (§5.1) has consumers read both `/.well-known/ai-catalog.json` and
`/.well-known/ard.json`, and the hub serves the same document at both. Its entries are the
hub's own resources:

| Entry | `type` | `url` | Signed; the signature binds |
|---|---|---|---|
| the hub as an MCP server | `application/mcp-server-card+json` | `<hub>/mcp/server-card` | `digest` |
| the hub as an A2A agent | `application/a2a-agent-card+json` | `<hub>/.well-known/agent-card.json` | `digest` |
| what the hub sells | `application/ai-catalog+json` | `<hub>/ai-catalog/v1/capabilities.json` | `url` |
| the registry | `application/ai-registry+json` | `<hub>/ard/v1` | `url` |
| the AIMarket discovery document | `application/json` | `<hub>/.well-known/agent-marketplace` | `url` |

The MCP entry names the Server Card of the MCP extension (SEP-2127): it states the endpoint
as a field, `remotes[].url`, which a client can compare with the URI in the domain's AID
record. The older card at `/.well-known/mcp/server-card.json` is still served for scanners.

A digest is the SHA-256 of the bytes the hub serves at `url`, taken through the hub itself
when the document is built. The discovery document has no digest because it is re-signed every
minute. Each entry carries two to five `representativeQueries`.

A client that wants the catalogue follows either the nested catalogue (an entry typed
`application/ai-catalog+json`, which §5.2 has a registry ingest) or the registry entry, whose
`url` is the base URL of the search API (§5.3).

## Catalogue entries

The registry returns one entry per capability the hub sells, the same set the HTTP, MCP and
A2A doors show: fulfillable, public, on a sellable route.

| Term | Value |
|---|---|
| `identifier` | `urn:air:<publisher>:<product_id>/<capability_id>` |
| `displayName` | the catalogue display name |
| `type` | `application/vnd.aimarket.capability+json` |
| `url` | `<hub>/ard/v1/capability?product_id=…&capability_id=…&source_hub=…` |
| `description` | the capability's description |
| `capabilities` | the capability's tool name (the MCP tool name) |
| `version` | the v2 `version` (`v1` unless the publisher set one) |
| `digest` | SHA-256 of the descriptor bytes at `url` |
| `tags` | for a federated row, the categories its hub declares |
| `extensions["dev.modelmarket.aimarket"]` | `protocol`, `product_id`, `capability_id`, `source_hub`, `price_per_call_usd` (a decimal string), `access_mode`, `invoke_url` |
| `trustManifests` | for a capability this hub publishes; see "Signatures" |

Identifiers follow Appendix C, `urn:air:<publisher>:<name>[:<kind>]`, for a capability this hub
publishes: `<publisher>` is this hub's host. A capability it copies from an admitted peer or a
provider is published by someone else, and ARD 1.0 binds an `urn:air` name to its publisher's
domain (§4.5.1), so the hub names it by a URL under itself
(`<hub>/ai-catalog/v1/ids/<hash>`, which redirects to the descriptor) and states the publisher in
`publisher`; the AI Catalog door uses the same identifier. For its own capabilities `<name>` is the v2 `product_id` and `capability_id` joined by
`/`, so an identifier maps back to a v2 invoke unchanged; no `<kind>` is set. A character that
would break the name (`:`, `/`, `?`, `#`, spaces) inside either part is percent-encoded with
uppercase hex digits. Before 3.24.0 the two parts were separated by `:`, which ARD 1.0 reads as
name and kind. The hub's own resources had such names from 3.18.0 to 3.26.2
(`urn:air:<host>:mcp:gateway`, `…:agent:a2a`, …); since 3.26.3 they are `urn:air:<host>:mcp/gateway`,
`…:agent/a2a`, `…:registry/catalogue`, `…:catalog/capabilities` and `…:index/agent-marketplace`. The MCP server
card is also listed under its former name, with the same type, URL and digest and `metadata.replacedBy` naming
the current entry, because a public client pins it; that entry goes once the client has moved. Since 3.26.0, when the publisher is a hub that carries its own signed entry for the capability in its v2 manifest (`ard_entry`) and that entry verifies under the key this hub pinned for it, the hub lists the capability under the publisher's `urn:air` name, URL, digest and signature instead, as Appendix C asks ("preserve it exactly"); it never signs such an entry itself.

The descriptor at `url` holds what a buyer needs and nothing that moves on its own: the
schemas, the price, the invoke request (`POST <hub>/ai-market/v2/invoke` with `product_id`,
`capability_id`, `source_hub`, `input`), the MCP endpoint and tool name, and links to the A2A
card, the signed v2 catalogue and the discovery document. Measured success rates, latency and
trust scores are left out: they change every few minutes, and the entry pins the descriptor by
digest.

### Sample requests (`representativeQueries`)

ARD registries build their search index from an entry's `representativeQueries` (§4.2: SHOULD,
two to five), so an entry without them is hard to find. Only a publisher can say honestly what
its capability answers, so the hub takes them from the publisher and writes none for anyone else:

* a seller that publishes to the hub adds `representative_queries` to its
  `POST /ai-market/v2/supply/register` manifest; a peer hub or seller lists them on each tool of
  its signed manifest (AIMarket Protocol v2, spec §3.1);
* the hub keeps up to five plain-text strings of 3 to 160 characters, whitespace collapsed, with
  duplicates dropped; a string holding a control character, an angle bracket or a URL is dropped
  rather than repaired, and a malformed field gives no queries without refusing the manifest;
* it republishes them unchanged in its own v2 manifest (federated rows too), in its registry
  entries and in the AI Catalog door as `representativeQueries`; search results leave them out,
  as §5.3.2 suggests.

```json
{"product_id": "weather", "capability_id": "weather.now@v1", "…": "…",
 "representative_queries": ["weather in Berlin right now", "current temperature and wind for a city"]}
```

The hub's own search ranks by them too: a query close to one of a capability's sample requests (at least half the words shared) lifts it, but only when its own id, name, description or concepts also match the query, so a sample cannot buy a query alone. Sellers are reminded: the `/supply/register` response carries `advice` while a capability has fewer than two, `aimarket add --query` takes them on the command line, and `aimarket doctor` counts the hub's own tools still without them.

The hub's own capabilities carry the ones it wrote as their publisher (the Tutu and Atli eSIM
quotes since 3.25.0); a listing whose publisher gave none is reported by a conformance tool as
a warning.

## Signatures

Every entry this hub publishes carries one trust manifest (ARD 1.0 §4.5), the
same one the [AI Catalog door](./ai-catalog.md) signs:

* `contributor` is `did:web:<host>`, which denotes the publisher domain of the entry's
  `urn:air` identifier, so it is the entry's publisher manifest (§4.5.1). Its DID document at
  `/.well-known/did.json` lists the hub's Ed25519 key first, the same key its AIMarket discovery
  document publishes as `signer_public_key`.
* `subject` repeats the entry's `identifier`, `type`, `digest` and `version`; for an entry without a
  digest it binds the entry's `url` instead (AI Catalog, Subject Object), which names the resource,
  not its bytes.
* `trustSchema` names the signer profile the manifest is verified by (§4.5.2):
  `https://modelmarket.dev/ai-catalog/profiles/did-web-eddsa-v1`, version `1`.
* `signature` is `{signer, profile, issuedAt, jws}`: `signer` equals `contributor`; `jws` is a
  detached compact JWS (RFC 7515, Appendix F) with header
  `{"alg": "EdDSA", "kid": "did:web:<host>#hub-ed25519", "typ": "ai-catalog-trust-manifest+jws"}`
  over the JCS bytes (RFC 8785) of the manifest with `signature.jws` left out.

An entry the hub copied from a peer carries no trust manifest: this hub is not its publisher.
Its `publisher` names the peer's host.

To check a search result (Python, with `cryptography` and `rfc8785`):

```python
import base64, hashlib, json, urllib.request
import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

def unb64(s): return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
def b64(b): return base64.urlsafe_b64encode(b).rstrip(b"=").decode()
def get(url): return urllib.request.urlopen(url).read()
def post(url, body):
    request = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    return urllib.request.urlopen(request).read()

hub = "https://modelmarket.dev"
results = json.loads(post(hub + "/ard/v1/search", {"query": {"text": "weather"}}))["results"]
result = next(r for r in results if r.get("trustManifests"))   # one this hub publishes and signs
publisher = result["identifier"].split(":")[2]
(tm,) = [m for m in result["trustManifests"] if m["contributor"] == "did:web:" + publisher]
assert tm["signature"]["signer"] == tm["contributor"]
assert tm["subject"] == {k: result[k] for k in ("identifier", "type", "digest", "version") if k in result}
assert result["digest"] == "sha256:" + hashlib.sha256(get(result["url"])).hexdigest()

jwk = json.loads(get(hub + "/.well-known/did.json"))["verificationMethod"][0]["publicKeyJwk"]
header, _, signature = tm["signature"]["jws"].split(".")
payload = {**tm, "signature": {k: v for k, v in tm["signature"].items() if k != "jws"}}
Ed25519PublicKey.from_public_bytes(unb64(jwk["x"])).verify(
    unb64(signature), (header + "." + b64(rfc8785.dumps(payload))).encode())
```

## Lookup

**`POST /ard/v1/search`** takes `{"query": {"@context", "text", "filter"}, "federation", "pageSize", "pageToken"}`.

* `query.text` is required, up to 2,000 characters. It runs through the hub's own catalogue
  search (lexical and a multilingual concept match over EN, RU, ES, FR and ZH), so the order is
  the order `/ai-market/v2/search` gives.
* A result is the entry itself with `score` and `source` beside its terms, `version` and
  `trustManifests` included, so a client can check the signature on the result it holds.
* `source` is this registry's base URL (`<hub>/ard/v1`) on every result: the hub answers from
  its own index and forwards no query.
* `score` is that search's relevance scaled to 0..100. It ranks text, not quality or safety.
* `filter` keys (§5.3.1), with a string or an array of strings as the value; values of one key
  are OR, keys are AND:
  * term keys: `type`, `tags`, `capabilities`, `identifier`, `version`, `displayName`, `url`,
    `digest`;
  * the derived key `publisher`, the `<publisher>` of the URN;
  * path keys: a JSONPath query (RFC 9535) in the ARD Filter Path Profile, built from name and
    wildcard selectors, such as `$.trustManifests[*].contributor` or
    `$.extensions['dev.modelmarket.aimarket'].access_mode`. A path outside the profile
    (descendants, filter, index or slice selectors) is refused with 400.

  Identifiers and path values compare exactly; media types and publisher domains without case.
  Any other key is refused with 400: a filter silently ignored would return what the caller
  asked to exclude. `query.@context` is accepted; this registry indexes no namespaced term.
* `pageSize` defaults to 10, at most 100. `pageToken` is bound to the query that made it; a
  token sent with another query is refused. More than 100 is refused with 400 (the OpenAPI maximum).
* `federation`: the hub copies the catalogues of the peers it admits (AIMarket federation), so
  `auto` and `none` both answer from the local index, which already holds the admitted peers'
  entries. No query is forwarded. `referrals` adds an empty `referrals` list for now.
* Every identifier has one entry here, so the latest version of each (§4.6) is the one it has.

**`POST /ard/v1/explore`** takes `{"query": {…}, "resultType": {"facets": [{"field", "limit", "minCount"}]}}`.
`query.text` is optional here. A facet field is `type`, `tags`, `capabilities`, `publisher`,
`version` or a path key.

**`GET /ard/v1/agents`** returns `{"items": […], "total": n, "pageToken": …}`.

* `filter` takes the expression of Appendix A: clauses `field = 'value'` joined by `AND`, a value
  listing comma-separated alternatives (OR). Fields: `displayName` (case-insensitive substring),
  `type`, `publisherId`, `identifier`, `version`, `tags`, `capabilities`. `createdAfter` and
  `updatedAfter` are refused: the entries carry no such time.
* `orderBy` is `identifier` (the default) or `displayName`, optionally `DESC`.
* A query parameter named like a term key (`?capabilities=a&capabilities=b`) also filters, as
  before 3.24.0.
* `pageSize` defaults to 20, at most 100. More than 100 is refused with 400 (the OpenAPI maximum).

Errors are ARD's `Error` object, `{"errorCode", "message"}`, as `application/json`:
`INVALID_ARGUMENT` (400), `NOT_FOUND` (404), `METHOD_NOT_ALLOWED` (405, with `Allow`),
`INTERNAL_ERROR` (500), for every request under `/ard/v1`.

## From an entry to a call

```bash
curl -s https://modelmarket.dev/.well-known/ard.json
curl -s -X POST https://modelmarket.dev/ard/v1/search \
  -H 'Content-Type: application/json' \
  -d '{"query": {"text": "weather in Paris"}, "pageSize": 3}'
curl -s '<the url of a result>'      # the descriptor: its "invoke" member is the v2 request
```

The descriptor's `invoke.body` is a v2 invoke request with an empty `input`; fill it in and
pay as for any v2 call ([agent-first-call.md](./agent-first-call.md)).

## Limits

* **The capability media type is not registered.** `application/vnd.aimarket.capability+json`
  is a vendor type; ARD has no type for one callable capability behind a gateway, only for a
  whole MCP server or A2A agent.
* **No semantic vector search and no referrals.** The hub answers with the catalogue search it
  already has.
* **A copied listing is not under the peer's own identifier.** The hub names it under itself,
  so a client that wants the publisher's signed entry asks the publisher. Since 3.26.0 it is, when the peer hub carries its signed entry (`ard_entry`) and the entry verifies.
* **A hub not at the root of an https origin** (a path prefix, a port, or plain http in
  development) has no usable `did:web` identity: its entries are served unsigned. A hub under a path can sign: see `AIMARKET_DID_WEB_AT_ORIGIN` in Settings.
* **The signer profile is EdDSA.** ARD 1.0 leaves the algorithm to the framework a manifest
  declares; a verifier that knows only ES256 cannot check these signatures.

## AID endpoint proof

The MCP endpoint `/mcp` answers endpoint-proof requests of Agent Identity & Discovery (AID v2.1.1, Appendix B).
A domain that names the endpoint and a key in its `_agent` TXT record, as modelmarket.dev does:

```
_agent.modelmarket.dev. 600 IN TXT "v=aid2;u=https://modelmarket.dev/mcp;p=mcp;a=none;s=AIMarket hub: search and call agent tools;k=H_pv7n0l5b3o5SgCFPaAhm-K1flFG-Dim16mHmclqaM"
```

lets a client check that the endpoint it reached holds that key. A request carrying
`Accept-Signature: aid-pka=(…);…;nonce="…";tag="aid-pka-v2"` gets the usual answer plus `Signature-Input`,
`Signature` (Ed25519 over RFC 9421 components: method, target URI, authority, status; valid for 60 seconds) and
`Cache-Control: no-store`. With an `AID-Domain` header the signature also covers that domain (domain binding),
for the host of the hub URL and the domains in `AIMARKET_AID_DOMAINS`; any other domain gets 403 and no
signature. A request without `Accept-Signature` is answered as before. The target URI and authority signed are
those of the hub URL, as clients see them, not the proxy's.

The key is not the hub's signing key. It is derived from it with HKDF-SHA256 (info `aimarket-hub/aid-pka-v2`), so
there is no new secret to keep, and the hub key that signs receipts and manifests never signs a client's nonce.
`python -m aimarket_hub.aid_pka --key-path <hub signing key>` prints `k`, its RFC 7638 keyid and the TXT value.
`tests/test_aid_pka.py` checks the proof with a verifier written from the specification.

## Behind a reverse proxy

A proxy in front of the hub must pass these paths to it: `/.well-known/ard.json`, `/.well-known/ai-catalog.json`,
`/.well-known/did.json`, `/.well-known/agent-card.json`, `/mcp/server-card`, `/.well-known/mcp/server-card.json`,
`/.well-known/agent-marketplace`, and everything under `/ard/` and `/ai-catalog/`. A card the proxy sends somewhere
else makes the document's digest of it wrong, and a missing `/ard/` hides the registry.

A hub under a path (`https://example.org/hub`) has its document at `/hub/.well-known/ard.json`. Answer the
origin's `/.well-known/ard.json` with one redirect to it, as
[production-deployment.md](./production-deployment.md) shows. Such a hub signs its entries only when the origin's
`/.well-known/did.json` reaches it and `AIMARKET_DID_WEB_AT_ORIGIN=1` is set; otherwise they are unsigned.

## Conformance

The well-known document, the nested catalogue, a `GET /agents` page, search and explore requests
and responses, and an error, produced by this code, validate against ARD 1.0's JSON Schema
(`ard-entry.schema.json`, authoritative) and its CDDL (`ard.cddl` with `ai-catalog.cddl`) on
every test run ([`tests/test_ard_conformance.py`](../tests/test_ard_conformance.py)); broken
copies are refused. The CDDL tool used (cddl 0.12.14) cannot process the grammar as published,
so the CDDL check uses an equivalent rewritten form; [`ard-conformance/`](./ard-conformance/)
says how.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `AIMARKET_ARD_CACHE_S` | `60` | How long the catalogue, as ARD entries, is kept between rebuilds. `0` rebuilds on every request. |
| `AIMARKET_AID_PKA` | `1` | `0` switches the AID endpoint proof on `/mcp` off. |
| `AIMARKET_AID_DOMAINS` | empty | Domains, comma-separated, for which `/mcp` also signs a domain-bound proof, besides the host of the hub URL. |
| `AIMARKET_DID_WEB_AT_ORIGIN` | `0` | `1` for a hub under a path whose origin routes `/.well-known/did.json` to it: the hub then signs as `did:web:<host>` ([production-deployment.md](./production-deployment.md)). |

The well-known document is built once per process: every document it pins is fixed while the
process runs.
