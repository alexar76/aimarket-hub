# aimarket-hub 3.22.7

**The safety gate tells a company's register number from a US Social Security number.** Nine digits under a key as
general as `number` matched the SSN pattern, so a Norwegian organisation number or a French SIREN made the gate
refuse the call before the provider saw it, or withhold the answer, and an LEI search was withheld whenever one
candidate's `registered_as` had nine digits. Keys that name a public-register identifier (`company_number`,
`registered_as`, `siren`, `siret`, `lei`, `vat`, `eori` and their kin; not `number` or `id`) now hold one identifier
token for the PII pass: letters, digits and single hyphens, at most 24 characters. An SSN written as one
(`123-45-6789`) is still caught under them, and so is everything else in the payload. The input check reads the
same structured projection as the answer check: what a provider may answer with (a station id, a block height, a
coordinate) a caller may now also ask with; a longitude of three digits and six decimals no longer reads as an SSN.

**Payment recovery and production boundaries** (security audit of 2 December):
- A pipeline refund keeps the nonce of the payment it refunds (migration 078, backfilled from the stored run where
  it can be verified; a historical row it cannot verify keeps the original transaction closed to redemption).
- A keyed invoke keeps its first outcome, including an observed purchase, for every retry with the same key.
- The x402 bridge recovers a capture that committed before its journal write, and a historical receipt that does
  not identify exactly one payment stays counted until the operator reviews it.
- The offline invoke stub answers only an unpaid sandbox trial and is refused in production where the flag is read:
  a paid call whose factory failed got canned output and was billed.

Running on modelmarket.dev since 2026-12-02 (audit fixes) and 2026-12-03 17:48 UTC (safety gate).
