# aimarket-hub 3.26.1

PyPI's last release was 3.23.2. This one carries 3.23.3 to 3.26.1.

**3.26.1 (2026-12-21): sample requests everywhere the hub writes or serves a listing itself.**

- `aimarket node` reads `representative_queries` per `[[capability]]` in node.toml (cleaned like the hub's: up to
  five plain-text strings of 3–160 characters) and publishes them in the node's manifest
  ([docs/run-a-node.md](./run-a-node.md), five languages).
- The hub's own listings carry them: `hephaestus/pipeline.run@v1` on every hub and `dynamis.chat.pack@v1` where
  DYNAMIS is sold.

## 3.26.0

**The ARD door speaks Agentic Resource Discovery 1.0** (released 2026-12-17), in which an ARD entry is an AI Catalog
catalog entry ([docs/ard.md](./ard.md)).

- `/.well-known/ard.json` is the hub's AI Catalog document, the same bytes as `/.well-known/ai-catalog.json`, with
  `specVersion` "0.9" (the AI Catalog version ARD 1.0 pins is the v0.9 release candidate).
- Trust is `trustManifests`, signed under `did:web:<host>` with a `trustSchema` naming the signer profile. Every entry
  the hub publishes is signed: the subject binds the digest, or the URL when there is none.
- Identifiers follow `urn:air:<publisher>:<name>[:<kind>]`: `urn:air:<host>:<product_id>/<capability_id>` for a
  capability, while the hub's own five resources keep their 3.18.0 names (clients pin them).
- A capability copied from a peer keeps the publisher's own `urn:air` name, URL, digest and signature when the peer
  carries its signed entry in its v2 manifest (`ard_entry`) and the entry verifies under the peer's pinned key
  (migration 082). Otherwise it is named by a URL under this hub; it is never put in the peer's namespace unsigned.
- Search results are whole entries with `score` and `source` (the registry base URL). Filters take JSONPath keys in the
  ARD Filter Path Profile. `GET /agents` answers `{items, total, pageToken}` and takes the Appendix A filter and
  `orderBy`. `pageSize` above 100 is refused. Errors are `{errorCode, message}` everywhere under `/ard/v1`.
- `tests/test_ard_conformance.py` validates every response against ARD 1.0's JSON Schema and CDDL.

**Sample requests.** A capability may carry `representative_queries` (2 to 5 requests a buyer might make, in the
publisher's words): in a `/supply/register` manifest, with `aimarket add --query`, or on a tool of a peer's signed
manifest (aimarket-protocol spec §3.1, migration 081). The hub republishes them (v2 manifest, ARD
`representativeQueries`), ranks search by them when the capability's own id, name, description or concepts also match,
reminds sellers that lack them (`advice` in the publish response, `aimarket add`, `aimarket doctor`), and writes none
for anyone.

**A hub under a path can sign.** With `AIMARKET_DID_WEB_AT_ORIGIN=1` and the origin's `/.well-known/did.json` routed to
it, the hub signs as `did:web:<host>` ([production-deployment.md](./production-deployment.md)).

**3.23.3:** a request that ends holding a PostgreSQL connection gives it back (a weakref finalizer reclaims it and logs
where it was checked out).

Upgrading: migrations 081 and 082 add two columns to `capabilities`; older code ignores them, so a rollback needs no
downgrade.
