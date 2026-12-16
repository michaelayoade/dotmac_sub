# Bounded live OLT fleet page

`network.olt_fleet` owns scalar identity/count/page queries. The operational
meaning, reason, freshness and attention expressions remain implementation of
`network.device_state` in `device_operational_status_sql.py`; parity tests compare
them with its existing Python resolver at exactly the same observation time.
No stored status, cached interpretation or independent warmer is introduced.

The live CTE retains active OLTs plus dedicated inactive OLTs resolved from
active promoted monitoring devices. Resolution preserves IP, hostname and name
precedence, adding stable UUID ties for previously unspecified duplicates. The
existing inactive-stub synchronization is preserved outside the read owner;
it queries only unmatched monitoring identities in batches of at most 200 and
uses the existing promotion writer. This compatibility side effect is not a
new authority or a claim that the promotion writer itself has been migrated.

Global working, not-working, attention and PON counts are scalar SQL aggregates.
The active count retains its existing filtered cohort. Search, status, count,
sort and LIMIT/OFFSET select page identities before ORM enrichment. Attention
summary identities have their own six-row bound. Only the union of page and
attention IDs loads OLT/monitoring details. Service-port summaries remain scoped
to the displayed page. Modeled active PON counts take precedence over discovered
PON-like interface counts; local runtime labels and probe presentation remain.

Every query rebuilds from committed inventory and observations. Direct poll and
ping freshness and the asymmetric linked-device trust gate retain their canonical
semantics, including negative evidence and warmer-heartbeat behavior. Drift is
SQL/Python state/reason/attention or cohort/count parity failure. Re-run the
projection to rebuild; native inventory or observation repairs stay with their
original owners.

Three fast owner tests and two architecture guards pass locally, including the
cross-product freshness/attention oracle and mixed promoted fleet paging. These
SQLite cases are not deployed-schema acceptance. The same owner scenarios run
in an explicit migrated PostgreSQL integration module; existing adapter tests
cover promotion, binary states, PON fallback counts and page clamping.
All three migrated PostgreSQL scenarios pass. Authenticated browser and
deployed latency acceptance remain pending. See [the validation record](../TABLE_GAP_VALIDATION.md).
