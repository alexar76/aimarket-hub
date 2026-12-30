# aimarket-hub 3.29.1

**A filtered search shows only the vet402 fields that sellers were asked about.** Each route in a delivery-floor search
carries a `delivery_record`. It could also hold `not_in_catalog` and `network_unmatched`, which were not in the list of
fields sent to sellers for their agreement. Both are gone from the answer; `state: "no_paid_test"` already says the same.
A test holds the list, so a new field cannot appear without a decision.

The rest of the record, the filter's rules and unfiltered search are unchanged. `AIMARKET_OBSERVED_DELIVERY_FLOOR` stays
off by default. No setting and no migration. Live on seven hubs since 30 December, 20:54 UTC: `artifacts/hub-3291-2026-12-30`.

The package also gets the JobCheck delivery example of the examples page (five languages), which 3.29.0 on PyPI was built
without.
