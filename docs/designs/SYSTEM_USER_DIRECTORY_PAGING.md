# Bounded staff and reseller directory

Owner: `auth.user_directory`. Immutable UserFilterRules, UserDirectoryQuery and
UserDirectoryPage carry precise principal, role, date and optional types. The
adapter parses legacy request parameters through the owner factory; invalid
filters return a transport-neutral domain error mapped to HTTP 400 by the web
adapter. Existing UI dictionaries are explicitly serialized TypedDict views.

## Sources, filtering and pagination

A UNION ALL identity projection combines SystemUser and reseller-classified
Subscriber records. The exact count and stable SQL sort/window execute before
hydrating page identities. Only page IDs load staff/reseller models, credential
standing and last-login scalars, enabled active MFA methods, and role labels.
Password hashes and MFA secrets are not selected. Source-qualified identity keys
keep facts separate even if staff and subscriber UUIDs collide.

The original filter grammar, AND/OR groups, five sort fields and legacy
search/role/status inputs remain. Existing asymmetries are deliberate parity:
SystemUser active status tests its active flag even when pending; reseller
status gives pending precedence. Resellers have no staff roles. Reseller LIKE
matching remains literal and nullable comparisons retain their previous Python
meaning. Staff filters retain their existing SQL semantics. Typed filter values
exclude arbitrary object mappings; ambiguous/unsupported shapes fail closed.

Canonical page requests clamp to the last available page. Legacy offset/limit windows remain exact, including non-page-aligned offsets.
Any legacy limit from 5 through 500 remains accepted. Shared controls use canonical
page/per_page/sort/dir URLs; an unusual accepted size is added to that request's
page-size options. The old offset/limit/order_by/order_dir route parameters remain
accepted. Global summary/KPI owners and role choices are unchanged.

Reseller rows stay outside staff bulk actions and keep their existing reseller
links. Staff management URLs, role order, pending semantics and last-login
selection are retained. Sub's shared list shell and Starter picker render the
table. HTMX swaps the whole table panel, preserves navigation history and keeps
filter requests on the selected shared page size.

## Evidence, freshness and repair

Four fast owner cases, two architecture guards and a shared-panel render case pass locally. A 90-identity
mixed fixture proves exact totals, a 25-row page, six database reads for a staff
page, no off-page ORM identity hydration, no credential/MFA ORM hydration,
advanced filters, role/MFA details and bulk-action source boundaries. Nullable
and literal matching and invalid object values are covered separately. The
mixed-source case is also collected against real migrated PostgreSQL.

All projections rebuild on read from committed canonical facts. There is no
stored duplicate credential standing or identity state. Drift is filter/sort/
count, permission-source or display parity failure. Repeating the query rebuilds
the view; identity, authentication and RBAC source repairs stay with their owners.
The mixed-source case passes against migrated PostgreSQL. Authenticated
browser acceptance remains pending. See [the validation record](../TABLE_GAP_VALIDATION.md).
