# aimarket-hub 3.30.0

Disputes can be closed. One migration (085, a new table); no new setting.

Until now a dispute lived in the memory of the process and a restart lost it. It could not be closed either: closing one
slashed a bond, and nothing on a running hub ever recorded that bond, so every attempt ended in "no active bond for
provider".

- **Outcome.** The operator closes a dispute as `confirmed`, `rejected` or `withdrawn`, once, with a public note. Disputes
  and outcomes are kept in the database.
- **No money.** Closing a dispute does not touch a provider's stake, pays nobody and publishes no slash. `slash_pct` is
  refused. The automated slashing of publishers' stakes is unchanged.
- **Only served calls.** A buyer's dispute must carry the answer's `receipt` and `receipt_binding`. The hub checks its own
  signature on the binding, the provider's on the receipt, and that the dispute names that call and that provider. One
  call can be disputed once.
- **What counts.** `GET /reputation/{hub_url}` shows `disputes_confirmed`. The trust score is not affected.
- **Reading.** `GET /reputation/disputes` (operator), `GET /reputation/disputes/{id}` (status for anyone; reason and
  evidence for the operator).
- **m of n.** The authorities now sign the outcome and the hub's address, not a slash.
- **Fixed on the way.** `GET /reputation/oracle/quorum` answered with a trust score for a hub called "oracle/quorum". A
  full list of open disputes refuses new ones; it used to drop the oldest.

How to file and close one: [disputes.md](disputes.md).

**For callers of the old form.** `POST /reputation/disputes/{id}/resolve` with only `slash_pct` now gets 400 (it always
failed before). A consumer-signed dispute without the two signed objects gets 422.
