# aimarket-hub 3.28.0

**The AWS Nitro attestation check is new.** `aimarket_hub.tee_attestation` is a library: no route of a hub calls it, and
no hub answer carries an attestation. The change matters to those who import it, directly or through `aimarket-tee`.

What was wrong:

- `verify_nitro_attestation` loaded the root certificate and never compared the document's chain with it. With a root
  configured (`AIMARKET_TEE_NITRO_ROOT_CERT` or `…_PATH`) it accepted a document signed by any self-made certificate, a
  document without a time, and measurements changed after signing. Without a root it refused everything. The class is
  that of CVE-2026-152000 in Veraison, published on 26 December 2026; checking our own code against it found this.
- It could not read a genuine document: the message shape and the signed text were not those of COSE_Sign1.
- `TEEAttestation.verify` compared a document's measurements with the ones the attestation itself brought along.
- `execute_with_attestation` ran nothing. It returned a ready-made "executed" answer with an unsigned receipt, and
  statements about GDPR, HIPAA, SOC 2 and FedRAMP that nothing supported.
- For Intel TDX, AMD SEV-SNP and Azure, for which there is no verifier, the service invented measurements and called the
  result hardware.

What it does now:

- New module `aimarket_hub/nitro_attestation.py`: a small strict CBOR reader and the checks AWS describes. The chain must
  start at AWS's root, by the fingerprint AWS publishes, and every certificate must be valid and allowed to issue or to
  sign. The signature, the age, an optional nonce and debug mode are checked. Any malformed input is a refusal, never an
  exception. It is tested on a genuine document of the Nitro hypervisor and on a synthetic chain.
- **An expected PCR0 or PCR8 is required.** AWS signs documents for every customer's enclave, so a document without an
  expectation proves only that some enclave exists.
- AWS's root is built in. The two settings remain for another AWS partition; a root that is set and cannot be read is
  an error, not a reason to use the built-in one. `cbor2` is no longer needed.
- `TEEAttestation.verify` takes your `expected_pcrs` and `expected_nonce`, and takes the enclave's key from the verified
  document. An attestation for a platform without a verifier is refused.
- `execute_with_attestation` takes your function as `run`, calls it only after the document has verified and names the
  service's own key, and signs a full receipt. The digests are SHA-256 over RFC 8785 bytes. The signatures are written
  `ed25519:<base64>`, the form the SDKs read.

Changed calls: `execute_with_attestation(..., run=…)` is required; its answer has `result` and `security`
(`hardware` or `software`), and no `enterprise_compliance`.

The three SDKs check these receipts from 0.5.0 on; both sides are tested on
`aimarket-sdks/test-vectors/tee-receipt.json`.
