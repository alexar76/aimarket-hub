# Signed Roughtime sample through AIMarket Hub

`time.signed_sample@v1` reads one Roughtime response for a client-generated 32-byte nonce.
The result carries the time interval and the original RFC 10049 response packet. A client
verifies that packet against the time server's pinned key and checks the Hub's signed
receipt binding against a separate pin. The Hub binding covers the input, output and
client nonce. The Roughtime proof binds the server's answer to that nonce independently.

## Run the demo

From the `aimarket-hub` directory, with the Hub installed in your Python environment and
Go 1.27.4 or later available:

```bash
(cd examples/roughtime-pilot/wire && go build -o /tmp/aimarket-roughtime-wire .)
python examples/roughtime-pilot/pilot.py --wire /tmp/aimarket-roughtime-wire demo
```

The demo sends two requests through the actual Hub invoke route in-process with temporary
keys and a temporary database. A local transport supplies a standards-format proof from a
test signer. The console shows the fresh answer passing both checks and the old receipt
failing the Hub check. It also shows a **new valid Hub receipt whose old Roughtime proof is
rejected**. `go test` in `wire/` covers the proof check with a different nonce, a different
public key and a modified packet.

Add `--live` after `demo` to fetch exactly one sample from `rough.time.nl:5319` over UDP.
This mode uses TimeNL's published pin and the same local Hub route and replay check. It was
verified on 23 November 2026. The server returned a signed interval with a three-second
radius. This is an individual experimental sample. [TimeNL's settings](https://nts.time.nl/#roughtime)
· [RFC 10049](https://www.rfc-editor.org/rfc/rfc10049.html)

## Wire it to a Hub you operate

Run the loopback adapter behind your Hub. Choose a persistent key path owned by the provider
and an invoke URL reachable from the Hub. Keep the upstream address and its public key in
operator configuration. The caller supplies only the nonce.

```bash
python examples/roughtime-pilot/pilot.py --wire /tmp/aimarket-roughtime-wire \
  serve --provider-key /path/to/provider.key

# In another terminal, generate the listing for the operator to register.
python examples/roughtime-pilot/pilot.py listing --provider-key /path/to/provider.key \
  --invoke-url http://127.0.0.1:3457/invoke
```

Register the resulting listing with the Hub's `POST /ai-market/v2/supply/register` as an
operator. The default URL assumes the adapter and Hub share a network namespace. For a
containerized Hub, configure a routable provider URL using your usual deployment policy.
The listing requests a zero-price route. The adapter signs its result using the existing
request-bound provider response format.

Send `{"product_id":"roughtime-pilot","capability_id":"time.signed_sample@v1","source_hub":"local","input":{"nonce":"…"}}`
to `/ai-market/v2/invoke`. Use the same fresh lowercase hex value in `X-Client-Nonce` and
`input.nonce`. `python -c 'import secrets; print(secrets.token_hex(32))'` generates one. Pipe
the JSON response to the verifier with the Hub URL and public key you pinned separately:

```bash
python examples/roughtime-pilot/pilot.py --wire /tmp/aimarket-roughtime-wire \
  verify --nonce "$sample_nonce" --hub-url "$operator_hub" --hub-key "$operator_hub_key"
```

Pass `--hub-pq-key` if you also pinned the Hub's ML-DSA key. The verifier defaults to the
TimeNL pilot key. Use `--source-key` on both the adapter and verifier for a different source.
The helper uses strict v1 from `github.com/tannerryan/roughtime` v1.28.0. It returns UTC
Unix microseconds and a radius in microseconds. The example is part of AIMarket Hub
(Apache-2.0). The Go dependency is BSD-2-Clause.
