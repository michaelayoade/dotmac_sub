# OpenVPN client storage cutover

Owner: `vpn.openvpn_clients`. Scope: the first known table gap in PR #3980.

The legacy `network.openvpn_clients` setting is one JSON collection. Its list
adapter loaded every client before searching, sorting, counting or displaying a
page. Migration 721 expands relational client storage without deleting or
rewriting the source. It locks the source settings table, refuses multiple
candidate settings, parses either JSON or text storage, verifies the object count,
and retains each exact original object with its source UUID and array ordinal.
Existing client UUIDs, names, addresses, configuration, counters, timestamps and
unknown payload fields survive. Clients without IDs receive a deterministic
UUID from source identity and ordinal. Invalid UUIDs, numeric evidence, malformed
JSON, non-object entries and duplicate identities abort the entire migration.

After verification, a database trigger freezes every insert/update/delete of
the legacy key, including generic settings writers. Runtime code has no client
JSON reader, writer or fallback. The relational table is authoritative;
the retained setting and per-client payloads are immutable recovery evidence.
Rollback is permitted only while relational rows exactly match their backfill
fingerprints and no new admission exists. Otherwise downgrade refuses instead
of returning to an incomplete JSON snapshot.

## Commands and reads

Admission takes a typed command on a transaction-free adapter session through
`execute_owner_command`. The migration-created allocator row is locked before
checking replay identity or selecting a free address. Allocation inspects only
the bounded 10.8.0.10–250 pool; exhaustion fails closed. The command UUID is the
client UUID, and retries require the same canonical staff principal and input
fingerprint. New configurations use the existing credential encryption owner.
Canonical SystemUser display identity is resolved inside the command. Audit
and the version-1 `openvpn.client.created` owner output are staged atomically;
the event contains no names, private keys or configuration material.

The typed list query uses the existing `ListDefinition`, `ListQuery`, `PageMeta`
and shared table macros/picker. Literal name/IP search and status predicates
apply before an exact SQL count and LIMIT/OFFSET. Stable sort preserves the
legacy text timestamp ordering with UUID tie-breaks. Dashboard rows select no
configuration or legacy JSON columns. Global total/connected cards use scalar
aggregates independent of the selected page or filter. OpenVPN remains a
global client collection; the WireGuard server selector is URL context and
does not invent per-server ownership for legacy OpenVPN clients. Health scans
visit disconnected public evidence in 200-row keyset batches.

## Development verification and recovery

Run the focused unit/architecture files and
`tests/integration/test_openvpn_client_storage.py` on disposable PostgreSQL
migrated through the real chain. Rehearse both empty baseline and revision
720 with existing clients. Check original JSON and per-object evidence equality,
client count, global/filtered totals, wildcard search, stable page boundaries,
concurrent allocation/replay, audit/output rollback and authenticated wizard
and dashboard routes. Fast SQLite tests are not deployed-schema acceptance.

If backfill refuses, retain the transaction rollback and source evidence. Use
the declared settings owner to reconcile ambiguity or malformed data before
retrying the migration; never drop the collection or fabricate client IDs.
If a post-cutover discrepancy appears, stop admissions, compare the retained
source/ordinal/payload evidence with relational rows, and prepare an explicitly
reviewed forward repair through the OpenVPN owner. Never unfreeze JSON as a
parallel writer, replay client creation to repair history, or log configurations.

Four migrated PostgreSQL tests pass, including predecessor backfill and
concurrent admission with atomic rollback. Authenticated route and canonical
dependency acceptance remain pending. See [the validation record](../TABLE_GAP_VALIDATION.md).
