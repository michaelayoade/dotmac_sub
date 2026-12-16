# Bulk history query validation and index recovery

Owner: communications.customer_bulk_messages (receipt evidence) and
communications.notification_service (delivery observations). Alembic owns indexes.

The read path uses indexed, bound PostgreSQL SQL. Ordinary list pages expand
membership for only their selected sends. Derived-status filtering has an exact
server-side aggregate cost over metadata-matching sends; monitor this separately.
Details aggregate the complete send but return only the filtered recipient page.
No persisted summary, second writer or automatic resend is introduced.

## Development acceptance

On a non-deployment development host, provide an explicitly disposable
TEST_DATABASE_URL and run make test-integration. The real Alembic chain creates
the schema. The focused file is tests/integration/test_bulk_history_postgres.py.
It covers actor isolation, filters, deduplication, missing evidence and malformed
receipts, and realistic list/detail loads.
Template escaping, breadcrumbs and pagination controls are exercised separately
in `tests/test_customer_bulk_message_history.py`, keeping rendering outside the
PostgreSQL lane. Load-fixture JSON values use explicit text/integer casts so
PostgreSQL can resolve every polymorphic `json_build_object` parameter.
The actor bind is explicitly cast to text in both the ledger column and JSON
payload: reusing an uncast column bind with a text-cast JSON bind makes Psycopg's
server-side parameter inference conflict between varchar and text.
Migration-head evidence in the deployment descriptor, schema contract, reply-window
rehearsal and disposable Kernel-entry fixture must identify revision 715.
JUnit properties record first-page latency, detail latency and the JSON EXPLAIN ANALYZE/BUFFERS plan. Assert the
selected page expands only its recipients and uses the delivery lookup index;
do not substitute SQLite, metadata schema, or a production database.

Before deployment, rehearse both a fresh empty baseline and a real 714-to-715
upgrade on disposable PostgreSQL. Verify both index definitions, validity and
readiness. Indexes are (job_type, owner_actor_id) on system_jobs and
(notification_id, status, is_active, occurred_at) on notification_deliveries.
Builds are concurrent, with a 60-second lock timeout and 15-minute statement
budget. The SystemJob model is registered with the aggregate. If a deployed predecessor
lacks the previously unregistered system_jobs table, migration 715 creates its
empty, typed ledger schema and unique/index constraints. Existing tables and
receipt/delivery data are never replaced, dropped or rewritten. Downgrade retains
the ledger, including any evidence admitted after upgrade.

## Interrupted index build

An interrupted concurrent build can leave an invalid index. Migration 715 fails
closed on invalid or unexpected existing shapes. On the explicitly named target
host, an authorized operator inspects pg_index / pg_indexes for the exact owned
index name, table, key order, uniqueness, predicate and live-build status. Never
remove a valid index, a live build or an object with a different shape. After
confirming an idle invalid index with the exact owned definition, drop that
single index concurrently and rerun the same migration. No receipt or delivery
record is altered. Downgrade removes only these two indexes concurrently and
leaves all evidence intact.

## Incomplete evidence

The UI marks affected sends Incomplete evidence and exposes unknown totals.
Investigate the referenced receipt and source notifications through their owners.
Use the existing materialization drain only for legitimately incomplete, eligible
preparation. Restore missing evidence through its approved recovery process;
never edit receipt counters, fabricate delivery confirmation, or resend messages
merely to make the history look complete. A browser refresh rebuilds this read
projection after authoritative evidence is repaired.
