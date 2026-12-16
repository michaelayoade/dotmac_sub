# Bounded PON snapshot

Owner: `network.pon_snapshot`. A typed list query returns scalar display rows,
KPI totals and ListQuery/PageMeta. Native PON structural identity stays owned by
`network.identity`; normalized display-name matching never creates or repairs
structural identity.

## Inputs and matching

The live SQL read projection combines active modeled PonPort rows and matching
DeviceInterface observations. Active monitoring device resolution retains IP,
hostname, then name precedence. Blank identity fields cannot override a real
match. Previously unspecified duplicate-device ties use UUID descending;
duplicate normalized interfaces use interface name then UUID. These explicit
ties make pagination reproducible. Modeled ports consume every discovered row
with the same nonempty normalized key; unmatched observations remain discovered
rows. Inactive or missing parent OLTs retain the existing Unknown OLT display
for modeled ports. Active assignment counts and alias/notes behavior are retained.

The selected OLT scope is applied to inventory, monitoring interfaces and active
assignment counts before normalization or ranking. Normalization and metadata
extraction execute in PostgreSQL. The snapshot is a
queryable CTE, rebuilt on every read, without a second store or writer. Status
freshness remains the existing observation contract: unobserved modeled ports
are unknown, and observed status is displayed unchanged.

Search and exact OLT scope define the KPI cohort. Status and alias filters
narrow only the table. Scalar KPI and filtered counts precede a stable SQL
LIMIT/OFFSET page. Only displayed identity rows are transferred and decorated;
SQL still evaluates cohort matching and counts across qualifying evidence.
The existing OLT filter options read active scalar ID/name labels separately.
No network-device or interface ORM fleet is materialized by the adapter.

## Evidence and repair

Four fast SQLite owner cases prove modeled/discovered deduplication, IP
precedence, alias/notes and 120-port paging/KPI behavior. They are explicitly
non-authoritative. Two architecture guards prohibit the retired full-fleet
loaders and require SQL count/page operations. Existing read scenarios plus a
large-fleet four-query bound and native SQL normalization parity are also
collected against the migration-owned PostgreSQL schema.

Source checks: Ruff and focused mypy pass; six new fast/architecture cases pass.
All 14 migrated PostgreSQL cases pass. Authenticated browser and deployed
latency acceptance remain pending. See [the validation record](../TABLE_GAP_VALIDATION.md).
Drift is any
source/merge/KPI parity mismatch. Repeating the projection rebuilds it; source
identity or observation repairs go to their original owners. No backfill or
persistent schema change is needed for this read-only cutover.
