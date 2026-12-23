# aimarket-hub 3.26.4

PyPI's last release was 3.26.0. This one carries 3.26.1 to 3.26.4; the sections below 3.26.1 are 3.26.0's notes.

**3.26.4 (2026-12-21): a read that filters on a word like 'grant' no longer holds a PostgreSQL connection.**

- The check that lets a read hand its pooled connection back at once looked for write keywords anywhere in the
  statement, string literals included, so `SELECT … WHERE kind = 'grant'` matched GRANT and was treated as a write:
  the connection stayed checked out until a commit no reader makes. The signup-grant budget read did this on
  PostgreSQL hubs; 3.23.3's reclaim returned the connection after the request ended and logged "was never released".
  Words inside plain string literals are no longer keywords; a statement with escape strings, dollar quotes or
  unpaired quotes is checked as before (`tests/test_db_backend.py`). SQLite hubs were not affected.

**3.26.3 (2026-12-21): the hub's own five resources are named as ARD 1.0 Appendix C advises.**

- `urn:air:<host>:mcp/gateway`, `…:agent/a2a`, `…:catalog/capabilities`, `…:registry/catalogue` and
  `…:index/agent-marketplace`. ARD 1.0 reads the names they had since 3.18.0 (`…:mcp:gateway` and so on) as a name
  and a kind (name `mcp`, kind `gateway`), which is not what they mean; an ARD author pointed this out on
  dawn@ietf.org.
- The MCP server card is also listed under its former name `urn:air:<host>:mcp:gateway`, with the same type, URL and
  digest and `metadata.replacedBy` naming the current entry, because a public client pins it (the AID interop
  tester). That entry carries no sample requests and goes once the client has moved.

**3.26.2 (2026-12-21): a read no longer blocks the next write on a SQLite hub.**

- On a hub that keeps its data in SQLite, a query left a statement open on the connection every request shares
  until its rows were fetched. A write from another request thread in that gap, after any other connection had
  committed, failed at once with `database is locked` instead of waiting. Two clients redeeming the same top-up
  payment at the same moment could get a 500 that way; nothing was credited twice and the payment stayed
  redeemable. The rows of a query are now read before the connection is released
  (`tests/test_sqlite_read_leaves_no_open_statement.py`). PostgreSQL hubs were not affected.
- `server.json` (the MCP Registry entry) carries the package version again; it had stayed at 3.26.0.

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
  capability, while the hub's own five resources keep their 3.18.0 names (clients pin them; renamed in 3.26.3).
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
