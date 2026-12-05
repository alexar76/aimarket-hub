# aimarket-hub 3.22.8

**The compact manifest signature (spec §7.3.2.1).** A peer's manifest may carry its signature as a bare base64
Ed25519 string, if and only if it verifies over the whole manifest without `signature` (keys sorted, compact
separators, non-ASCII as itself: the canonical `/.well-known/ai-market.json` is signed with) under the key the peer
advertises or the hub has pinned. Machina (mach402.dev), an outside implementation of the hub protocol, signs that
way; from 2026-10-19 to 2026-12-04 every assay refused its manifest on the shape.

- Still refused: a bare string over the five-field manifest canonical of §7.3.2 (the negative test vector is
  unchanged), and the compact form when the peer has a pinned ML-DSA key or the hub requires post-quantum signatures
  (`AIMARKET_PQC_REQUIRE`): a bare string has no room for ML-DSA. The object form is unchanged and is still the one
  new implementations should publish.
- The assay explains a refused string: whether it does not verify over the whole manifest, or verifies but the hub
  requires post-quantum signatures.
- The manifest schema and the validator's fallback check accept the string form; the conformance runner's live check
  reports it.

Running on all six hubs since 2026-12-04 (modelmarket.dev 09:37 UTC, the other five 11:19–11:23 UTC). Record:
aicom `artifacts/hub-compact-manifest-2026-12-04/`.
