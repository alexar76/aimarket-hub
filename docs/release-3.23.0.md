# aimarket-hub 3.23.0

**A delivery is bound to the payment that bought it.** The receipt binding (spec §7.3.9) signed the request, the
answer, the receipt and an optional buyer nonce. It did not sign the order. Two orders for the same input with the
same answer got bindings that differed only in the receipt nonce and the time, both chosen by the hub. So a delivery
made for order 1 verified for order 2 unless the buyer had sent a fresh `X-Client-Nonce`. The failure class was
described in x402-foundation/x402#2833 on 2026-12-14: a correct delivery from an earlier order, substituted into a
second one.

- A call the buyer paid over x402 now carries a version 2 binding. It also signs `payment`: `scheme` (`x402`),
  `network` (CAIP-2), `payer` and `nonce`, the EIP-3009 authorization nonce of the hub's 402 for that call. The bytes
  are `receipt_binding:2|` and the SHA-256 hex of the ten fields. `v` is bound, so a version 2 binding cannot be
  passed off as version 1 with the payment removed.
- `POST /ai-market/v2/receipts/verify` accepts `payment_nonce` and reports `payment_matches`. A version 1 binding
  checked against a payment nonce does not match.
- Only the buyer's own payment is bound. A payment the hub makes to a peer from its bridge wallet is not.
- A binding with no payment is version 1, byte for byte. Calls paid from credits, a channel or an escrow
  authorization keep it. On a local call the receipt nonce is the ledger hold. On the escrow rail it is the
  `receiptId` the buyer signed. A routed call paid from credits binds the provider's receipt, not the routing hub's
  hold. Its buyer still needs `X-Client-Nonce` to tie it to an order.
- New normative vector: `aimarket-protocol/test-vectors/receipt-binding-payment-signed.json`. The version 1 vector
  is unchanged.
