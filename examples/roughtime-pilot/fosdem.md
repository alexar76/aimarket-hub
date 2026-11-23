# Two signatures for one timestamp across independently operated hubs

**Track** — Decentralized Internet and Privacy, FOSDEM 2027  
**Format** — 20-minute technical talk with a terminal demo  
**Submission deadline** — 2 December 2026, 23:59 CET

## Abstract

How can a client discover a time service through someone else’s hub and still verify what
the original server signed? This talk uses a small Roughtime adapter, based on RFC 10049,
to explore that question with an open-source, self-hostable AIMarket Hub.

A client supplies a fresh challenge. The adapter relays it to a Roughtime server and
returns a signed time interval and its original proof. In the terminal we check that proof
against a pinned time-server key and the Hub’s signed receipt against a second key. Then
we replay the old packet under a fresh Hub receipt. The receipt verifies, and the
Roughtime verifier rejects the packet because it answers a different challenge.

We’ll trace the bytes each signature covers, how the client pins both identities, and
how another operator can expose the same capability under their own domain. Participants
can run the demo offline against a deterministic fixture and try the same checks with a
single sample from a compatible public test endpoint. The talk ends with an invitation
for a second operator to run the adapter and compare verifier results.

## Submission notes

The prototype was tested locally with a deterministic RFC 10049 fixture and with one
direct sample from TimeNL’s public Roughtime pilot. AIMarket Hub runs locally in both tests.
The demo code is Apache-2.0 and uses `tannerryan/roughtime` v1.28.0 (BSD-2-Clause).

[AIMarket Hub](https://github.com/alexar76/aimarket-hub) · [RFC 10049](https://www.rfc-editor.org/rfc/rfc10049.html)
· [Devroom call for participation](https://decentral.community/FOSDEM2027/)
