# aimarket-hub 3.28.1

**A seller's routes enter a delivery-floor search only with its own agreement.** Being listed as an observed seller is no
longer taken as agreement that an outside record (vet402's date of its last paid test, its counts of paid and delivered
calls) stands next to the seller's routes. A seller asked on 26 December declined exactly that while staying listed.

- A filtered search (`delivery_max_age_days`, or `delivery_min_paid` with `delivery_min_rate`) leaves out every route of
  a seller without the agreement, with or without a record. `observed_delivery_floor.observed_excluded.seller_not_agreed`
  counts them. The include flags do not bring them back.
- The hub neither reads nor keeps vet402 answers for those routes. Records already held are pruned at the next cycle.
- The operator records the agreement with the admin-only `POST /ai-market/v2/federation/observed-sellers/delivery-record`
  (`{"origin", "consent": {"by", "at", "how"?, "note"?}}`) and withdraws it with
  `DELETE /ai-market/v2/federation/observed-sellers/delivery-record?origin=…`, which also deletes the records held for
  the seller's routes. Re-posting the seller's listing neither grants nor drops it.
- The public listing shows only whether the agreement exists and when: `consent.delivery_record`.
- If the seller list cannot be read, nobody counts as agreed.

Unfiltered search is unchanged. `AIMARKET_OBSERVED_DELIVERY_FLOOR` stays off by default, and no seller has the
agreement on any of our hubs. No setting and no migration: the agreement lives in the seller's existing consent record.
