# Sub table cutover

The table column control is supplied by `dotmac-ui` and mounted once from the
package-owned asset URL in `app.ui`. Sub owns the rendered columns, query scope,
filters, sorting, pagination, permissions, and exports.

The migration marks more than 380 header-driven table instances in over 300
templates with stable table keys and the shared picker. The reusable
`data_grid` is also adapted, and 11 uses of the generic `data_table` wrapper
pass explicit keys.
The standalone public network graph loads the same package assets directly;
pages inheriting `base.html` receive them from the shared layout.
The six remaining raw `<table>` instances are headerless key/value or empty
state presentations, or generic caller wrappers without an internal header.
They are not record grids with independently selectable columns.

The first view shows at most five columns, including Actions when selected by
default. Every rendered header remains available in the picker. The shared
component adds horizontal scrolling when more columns are selected. Sub's
stylesheet lets default cells wrap so the five-column view fits the container.
Hidden columns are still present in the HTML response; column choice changes
layout, while server pagination and lazy tab loading control record volume.
Column selection is browser-local and scoped to authenticated principal type,
principal ID, and table key; previous `data_grid` browser choices are copied
to the new key when first used. The legacy `/api/v1/tables` registry and
subscriber-bound preference rows have no mounted web client and remain a
separate compatibility API. They do not drive the active picker.

Customer-detail invoice and payment tables fetch one ten-row page on tab
activation. The account-scoped query filters and counts before applying its
limit, exposes reference search, status filter, stable sort, selectable page
size, and Previous/Next navigation through the canonical `ListDefinition` and
`ListQuery` contract, and checks the relevant billing read permission. The overview
continues to fetch five recent invoices and payments for its summary cards.
The ledger already has a lazy table endpoint. Migration 715 adds a concurrent
payment account lookup index for the new query; the invoice account index
already exists.

Lazy loading defers work until a tab opens; it does not by itself bound every
existing query. In particular, the customer ledger currently assembles all
canonical financial events to calculate its summary and running balances,
then slices the requested ten-row page. High-volume ledger accounts need a
separate measured query/projection redesign before this path can be described
as bounded at the database level. The table cutover removes redundant full-
history sorts and keeps only the requested page's running balances in memory;
it does not change the canonical reader's full-history fetch.

Other list routes retain their existing domain-owned queries and controls. The
picker does not alter record retrieval or provide a database projection. This
branch therefore does **not** yet standardize search, filters, sorting, and
pagination across every table. That remaining cutover needs an owner-by-owner
inventory rather than a client-side filter over whichever rows happened to be
loaded.

The following owner cutovers are in this branch. They share the
canonical `ListDefinition`/`ListQuery` URL and `PageMeta` footer contract;
filtering and counts happen before the row limit:

| Surface | Owner query and page contract |
| --- | --- |
| Invoice report | The invoice-number search, date/status filters, stable sort, exact count, and 25-row default page are server-owned. Tax and total cells now read the model's `tax_total` and `total` facts. The legacy CSV export remains a separate capped path and needs an export-specific review. |
| Integration jobs | The owner fetches a 25-row default page, global job statistics from the full registry, and one latest run per displayed job with a single ranked query backed by migration 716's job/time lookup index. Search, type/schedule/state filters, sort, and page size use the canonical list contract. |
| Integration targets | The owner fetches a 25-row default page, global target statistics, and job counts grouped for displayed targets. Name search, type/state filters, sort, and page size use the canonical list contract. |
| Webhook endpoints | The owner fetches a 25-row default page, exact global totals, and subscription/delivery counts grouped for displayed bindings. Name search, state filter, sort, and page size use the canonical list contract. |
| Sync profiles | The owner filters and pages sync jobs in SQL, loads only the displayed jobs' latest runs, and computes global KPI cohorts with aggregates. Name search, direction/state filters, sort, and page size use the canonical list contract. The prior unbounded profile load and globally capped 200-run lookup are removed. |
| Connector configurations | The overview and connectors routes now page the legacy configuration table after SQL search, type/auth/state filters, and sort. Global connector totals are computed independently of the 25-row default page. |
| Network device groups | The owner now pages active groups before fetching displayed-row member counts. Name search, kind filter, sort, and page size use the canonical list contract; the total group and member cards still count the full active inventory. |
| DNS threats | Search and severity/action/subscriber/device filters now run in SQL before exact counts and a 25-row default page. Text wildcards are escaped and the row order has an ID tie-breaker. |
| Surveys | The admin list replaces its first-200 cap with a 25-row default page, exact count, name search, status/trigger filters, and stable sort. The API list remains an independent bounded consumer of the same Survey owner. |

Remaining review examples before calling the full table standard complete:

| Surface | Current behavior | Required follow-up |
| --- | --- | --- |
| PON interfaces | Still assembles modeled and discovered rows in memory. The branch narrows monitoring-device and interface reads and aggregates active assignment counts in SQL. | Measure this owner and add bounded page retrieval where the inventory can grow. |
| Managed connector installations | The second table on the connectors page still reads at most 500 installation rows from the existing registry helper. | Give this separate table its own server query and pager; avoid presenting a truncated view as complete. |
| GIS locations, areas, and layers | The page fetches up to 100 rows of each resource on every tab, and builds map overlays from those same truncated slices. | Separate map projection from list rows, load only the active tab's list, and give each resource a server query and pager. |
| Remaining record tables | Picker coverage is broad, but a picker does not imply a server list contract. | Inventory each owner and migrate any unbounded or slice-only search/filter/pagination path. |

These examples are confirmed gaps, not an exhaustive classification of all
picker-enabled tables. Small fixed detail tables may reasonably have no search
or pagination; record lists need an explicit query contract and row bound.

## Read-cost audit

| Surface | Query behavior | Remaining concern |
| --- | --- | --- |
| Admin customers, invoices, payments | Existing `ListDefinition`/`ListQuery` owners paginate records on the server. | Measure production query time and count cost with real data. |
| Customer-detail invoices and payments | Tab-triggered, account-scoped count plus a 10-row default page; a 50-row maximum. | Substring reference searches and optional sorts still need real-data timing. |
| Customer-detail ledger | Tab-triggered 10-row display from the canonical event reader. | The reader materializes all account events; the view now stops its balance walk after the requested page, but database work is still unbounded. |
| Invoice report, integration jobs/targets, webhooks, sync profiles, connector configurations, network device groups, DNS threats, surveys | Exact counts plus bounded page rows after owner filters. Integration last-run, job-count, webhook delivery, and device-group member lookups are batched for the displayed rows. | Verify query plans and latency with representative production volumes. |
| PON interfaces | Monitoring candidates are scoped to active OLT identifiers; assignment counts are aggregated in SQL instead of loading every assignment entity. | Full row assembly and KPI calculations still precede display paging; this remains a high-volume read-cost gap. |

No production latency or timeout claim follows from these static query shapes.
Compare endpoint duration, database duration, row counts, and timeout rate on
representative accounts when read-only observability access is available.
