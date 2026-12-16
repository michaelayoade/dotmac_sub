# Sub table cutover

The table column control is supplied by `dotmac-ui` and mounted once from the
package-owned asset URL in `app.ui`. Sub owns the rendered columns, query scope,
filters, sorting, pagination, permissions, and exports.

The migration marks more than 380 header-driven table instances in over 300
templates with stable table keys and the shared picker. The reusable
`data_grid` is also adapted, and 10 uses of the generic `data_table` wrapper
pass explicit keys.
The standalone public network graph loads the same package assets directly;
pages inheriting `base.html` receive them from the shared layout.
The five remaining raw `<table>` instances are headerless key/value or empty
state presentations, or generic caller wrappers without an internal header.
They are not record grids with independently selectable columns.

## Shared Sub table setup

Starter's `dotmac-ui` owns the portable column picker, the five-column default,
and the scroll state when more columns are selected. Its documented boundary
leaves search, filters, sorting, pagination, permission scope, and data loading
with the host. Sub now composes those host controls through
`templates/components/ui/list_macros.html`:

| Shared piece | Responsibility |
| --- | --- |
| `list_filter_form(list_query, base_url, search_placeholder, control_id)` | Renders the common search, sort, direction, page-size-preserving GET form from `ListDefinition`; its call block supplies domain filter fields. The optional control ID keeps form labels unique on multi-table pages. |
| `sort_header(list_query, base_url, key, label)` | Builds accessible sort links from the same normalized query. |
| `list_table(table_id, list_query, page_meta, base_url, entity)` | Renders the package picker, one scroll container, the table element, and the canonical page footer with table-scoped control IDs; its call block supplies the screen's header and body cells. Fixed bounded detail tables may omit page arguments. |
| `ListDefinition` / `ListQuery` / `PageMeta` and the owning service | Validate allowed query capabilities and select a scoped, filtered, stable, bounded page before rendering. Column visibility never replaces a bounded read. |

Alerts, Fiber Plant, POP Sites, and Zones are composed consumers. Their domain filters stay
with their owner services, while the shared macros render the search/sort form,
picker, scroll container, and page controls. POP Sites and Zones retain bounded
SQL pages and now derive their page links from `ListQuery`. Fiber Plant retains its bounded facet owner pages and declares its fixed owner ordering without presenting a sort control. The older `data_grid` and `data_table` wrappers continue to serve
existing callers during the inventory rollout; new canonical cutovers should
use the composed setup. Converting a screen means supplying its columns and
owner query to these controls, not copying the toolbar or pager into that
screen. The [UI table tracker](UI_TABLE_INVENTORY.md) records each migration and
the exact resume point.

Picker-managed record grids must render one header cell per body cell in a
single header row; a full-span empty-state cell is allowed. The package reads
that header row to offer every column and applies the selection by cell
position. A multi-level header or irregular row needs an explicit presentation
adapter before it can be called migrated. Use a unique table key per rendered
grid, including when several tables share a page.

This foundation was checked with the package source from the local Starter
branch: Jinja compilation of Alerts, focused rendering of active search/filter
and pagination state, and Starter's five-column selection check. Sub's full
route suite still needs the private `dotmac_kernel` dependency; browser behavior
on deployed pages has not been claimed by these source checks.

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

The customer ledger now reads a bounded native event page from
`customer.financial_position`. Shared native cohorts and the existing opening
correction feed SQL currency totals and running-balance windows before the
outer ten-row LIMIT/OFFSET. The explicit full-history reader remains available
for history consumers and regression comparison; the lazy tab no longer calls
it. See [the financial page contract](designs/CUSTOMER_FINANCIAL_EVENT_PAGING.md).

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
| Installed integrations | The full installation table now filters and pages in SQL, with whole-registry counts and attention totals. The attention count uses an indexed latest-completed-run lookup per installation plus failed-delivery existence rather than ranking the whole run history. Evidence is loaded for displayed installations only, while the separate activity preview reads the latest 50 events directly. The connector overview links to this list rather than loading a second capped installation table. Migration 717 indexes the installation/time run lookup. |
| Network device groups | The owner now pages active groups before fetching displayed-row member counts. Name search, kind filter, sort, and page size use the canonical list contract; the total group and member cards still count the full active inventory. |
| DNS threats | Search and severity/action/subscriber/device filters now run in SQL before exact counts and a 25-row default page. Text wildcards are escaped and the row order has an ID tie-breaker. |
| Surveys | The admin list replaces its first-200 cap with a 25-row default page, exact count, name search, status/trigger filters, and stable sort. The API list remains an independent bounded consumer of the same Survey owner. |
| GIS locations, areas, layers, and customer location requests | Each tab now reads only its own 25-row default page after server-side search, filters, stable sort, and exact count. The GIS cards use independent global counts. The map loads only on its own tab and labels its 100-row-per-resource projection as a preview. Legacy `?tab=` links redirect to the tab paths. |
| PON interfaces | A live normalized SQL projection merges modeled and discovered identities, ranks duplicate monitoring matches, retains KPI cohort links, and counts before a 25-row default page. Only page rows are transferred for decoration. Focused migrated PostgreSQL tests pass. Browser and latency acceptance remain pending. See `designs/PON_SNAPSHOT_PAGING.md`. |
| Network VLANs | The existing SQL-paged inventory now uses the canonical URL and footer contract. VLAN ID/name search, OLT and purpose filters, stable sort, and page-size controls operate before row retrieval; usage counts remain scoped to displayed VLANs and summary cards cover the selected OLT. |
| RADIUS active sessions and auth errors | The live-session list replaces its first-500 cap with filtered SQL counts and a 25-row default page while the Online Now card remains global. The auth-error list now counts the selected type/search cohort before paging; its per-type cards stay global. Both use canonical search, sort, and page controls. Migrations 718 and 719 index the active-session and filtered auth-error page orders. |
| Collection accounts | The settings table now counts and pages active accounts in SQL, with optional inactive inclusion, name/bank/last-four search, type filter, stable sort, and the canonical 25-row default page. The existing create and review actions remain on the same page. |
| Operational alerts | The owner filters title/summary/fingerprint search and category/status/severity/source in SQL, counts before retrieval, and serves a stable 25-row default page. Global status cards remain independent; controls and links use the canonical list contract. |
| Cross-app drift findings | The owner now filters status, severity, check, entity type, owner, and text search in SQL, counts before retrieving a stable 25-row default page, and uses the canonical footer. Filter choices use distinct scalar queries and the global breached-SLA count is computed in SQL instead of loading every finding. |
| What's New slides | The settings list now searches title/message, filters status, sorts stably, and counts before reading a 25-row default page. Its global status cards use one grouped count query rather than a second full-entity read. |
| Vendors | The existing bounded owner list now uses the canonical search, status, stable sort, page-size, and footer contract. Text wildcards are escaped so a literal `%` or `_` does not widen the result. |
| CPE devices | The existing SQL-paged inventory now uses canonical search, status/vendor/subscriber filters, stable sort, and footer controls. The list no longer loads an unused 500-subscriber selector; page size is capped at the standard 100 rows. |
| Routers | The owner now uses canonical search, status/health filters, stable sort, and a 25-row default page. Health filtering reads the active router IDs and derived badges to identify the full cohort, then counts and pages matching router entities in SQL, removing the first-1,000-router cap. |
| OLT inventory | Live SQL status/count/page queries retain the canonical freshness and promoted-device resolution rules. Enrichment loads page IDs plus at most six attention IDs; modeled/discovered PON fallback counts and global health totals remain. See `designs/OLT_FLEET_PAGING.md`. Focused migrated PostgreSQL tests pass. Browser and latency acceptance remain pending. |
| POP sites and zones | These pre-existing SQL-paged lists retain their 25-row defaults and exact counts. Literal `%`, `_`, and backslash search terms now escape SQL wildcards, so search cannot broaden the selected cohort accidentally. Their visual pagination controls are still owner-specific. |
| Unconfigured ONT candidates | The candidate table now loads only for its own tab. Search, view/resolution/OLT filters, stable sort, exact count, and the 25-row default page run in SQL before assignment, commissioning, and preset decoration. Regular and diagnostics tabs retain a small global candidate summary without loading candidate entities. The ONT list and diagnostics pages now default to 25 and cap at 100 rows. |
| TR-069 devices | The dashboard replaces the first-5,000-device load and in-memory filter with a 25-row default SQL page for the selected configured or unconfigured view. Search includes serial variants, OUI, product class, and request URL; selected-server and unlinked filters, stable sort, exact counts, and global cards run before row decoration. Recent jobs remain a 25-item preview scoped to the selected server while job status cards count its full history. The CPE link picker now searches a 20-result endpoint instead of preloading 1,000 CPEs, and the submitted search field is wired to the selected ID. Migration 720 indexes the server/link/serial page order. |
| TR-069 presets and provisions | The selected GenieACS server now receives an ID search, stable ID sort, exact filtered total, and a 25-row default page through NBI `query`, `sort`, `skip`, and `limit`. This bounds the remote response before rendering. The NBI `total` header supplies the shared pagination footer. |
| Service requests | The reseller request queue now searches reseller, contact, and address fields, filters status and serviceability, sorts stably, and counts before its canonical 25-row default page. Global Total, New, and Completed cards no longer depend on the visible page; reseller records are loaded for displayed requests only. |
| Access and FUP ledger | The access facets now count and page live sessions or throttled subscriptions in SQL before projecting rows. User/IP or subscription-ID search, FUP status filter, facet choice, stable name ordering, and the canonical 25-row page controls replace the unbounded live-session and FUP loads; the online summary remains global. |
| IPAM ledger | Pool, block, and delegated-prefix facets now search and count in SQL before a stable 25-row default page. This removes the silent first-500 cutoff; live pool utilization runs only for displayed pool rows. Facet, active/state filter, ordering, and page controls use the shared contract. |
| Provisioning ledger | Service orders, runs, tasks, and appointments now search and count in SQL before a stable 25-row default page. The former first-500 cutoff is removed, and facet, status, created-time ordering, and page controls use the shared contract. |

Remaining review examples before calling the full table standard complete:

| Surface | Current behavior | Required follow-up |
| --- | --- | --- |
| PON interfaces | A live normalized SQL projection merges modeled and discovered identities, ranks duplicate monitoring matches, retains KPI cohort links, and counts before a 25-row default page. Only page rows are transferred for decoration. Focused migrated PostgreSQL tests pass. Browser and latency acceptance remain pending. See `designs/PON_SNAPSHOT_PAGING.md`. |
| OLT inventory | Live SQL status/count/page queries retain the canonical freshness and promoted-device resolution rules. Enrichment loads page IDs plus at most six attention IDs; modeled/discovered PON fallback counts and global health totals remain. See `designs/OLT_FLEET_PAGING.md`. Focused migrated PostgreSQL tests pass. Browser and latency acceptance remain pending. |
| VPN dashboard | WireGuard peers now use a scoped SQL count/page with shared list controls; live stats sync targets reported public keys. OpenVPN now has migration-backed relational client storage, SQL count/search/status/sort/page, and a frozen legacy JSON snapshot; its typed admission owner serializes allocation and records audit/output. The summary counts the full cohort. | Validate the WireGuard route and SQL page with `dotmac_kernel`. Real immutable predecessor and fresh-chain migration proofs pass in the qualified diagnostic lane; complete concurrent admission and authenticated routes before acceptance; see `designs/OPENVPN_CLIENT_STORAGE.md`. |
| Router health | The router list now applies the alert/evidence health predicate inside its database count and page, then reads badges for page IDs. | Run the added all-level SQL/badge parity test and the route check with `dotmac_kernel`; measure the correlated predicate at production volume. |
| Global billing ledger | A SQL union now counts and pages native ledger entries plus post-cutover invoices, then hydrates only the selected rows. | Database parity test and authenticated route check await `dotmac_kernel`; verify plans with production volume. The CSV path retains its 10,000-row cap. |
| Settings lists | Customer regions, custom fields, service teams, legal records, assignment rules, lead-intake templates, pipelines, and router config templates still use owner-specific list behavior. | Check expected volume and migrate any record grid that can grow beyond one screen. |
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
| Global billing ledger | SQL aggregates cover the full filtered native-entry and post-cutover invoice cohorts. A combined identity query now supplies an exact count and stable page; only those rows are hydrated. | Run the cross-source parity test and inspect the union plan at representative volume when `dotmac_kernel` is available. |
| Invoice report, integration jobs/targets, webhooks, sync profiles, connector configurations, installed integrations, network device groups, DNS threats, surveys | Exact counts plus bounded page rows after owner filters. Integration last-run, job-count, webhook delivery, and device-group member lookups are batched for the displayed rows. | Verify query plans and latency with representative production volumes. |
| PON interfaces | A live normalized SQL projection merges modeled and discovered identities, ranks duplicate monitoring matches, retains KPI cohort links, and counts before a 25-row default page. Only page rows are transferred for decoration. Focused migrated PostgreSQL tests pass. Browser and latency acceptance remain pending. See `designs/PON_SNAPSHOT_PAGING.md`. |
| GIS tables and requests | Each list tab counts its filtered records and fetches at most the requested page. The map preview loads only on its own tab. | Verify substring search and count cost with production data; the map preview is deliberately limited to recent records. |
| RADIUS sessions and auth errors | Filtered count plus a bounded 25-row default page; global online and error-type cards remain independent. | Auth-error history is large; compare count and substring-search plans with production volumes. |
| Cross-app drift | SQL count plus one bounded finding page; filter choices and breached-SLA count are independent aggregates. | Owner substring search on JSON details may be expensive at scale; measure the query with representative drift history. |
| TR-069 presets and provisions | GenieACS NBI filters and pages each selected server's configuration collection before transfer. | Verify the deployed GenieACS NBI exposes the `total` response header and honors the page parameters. |
| Router health-filtered list | A correlated health predicate drives the exact SQL count and page; alert, signal, and snapshot badge enrichment is scoped to page IDs. | Run the added SQL/badge parity test and measure the predicate with production volume after dependency access is available. |

Read-only Grafana measurement on 2026-12-16 (VictoriaMetrics, trailing 24 hours)
found about 30,000 successful GETs to
`/admin/customers/person/{customer_id}/billing/ledger`: mean HTTP duration
1.48 seconds, histogram p95 2.46 seconds, and p99 4.12 seconds. The
`http_request_duration_seconds_count` series for this route showed only status
200 during the window. These are aggregate HTTP observations; they do not
identify which accounts are expensive or separate database time from template
rendering. No PON-interface route series was present in the same metrics
source, so its production latency and timeout rate remain unmeasured.
The OLT list had about 50,000 successful GETs in the same trailing window,
with mean duration 0.96 seconds and histogram p95 2.31 seconds. Its fleet-wide
status assembly is therefore worth a measured projection review, even though
the table itself now displays only one page.
These measurements describe the currently deployed service, not this local
branch; a before/after comparison is still required after deployment.

The ledger previously paged the display after materializing full account history.
The page query now computes financial totals and running balances in SQL before
selecting the ten visible events.

Customer billing ledger now uses the [bounded native financial event projection](designs/CUSTOMER_FINANCIAL_EVENT_PAGING.md), full currency totals and window running balances before paging. Thirteen migrated PostgreSQL parity tests pass. Authenticated browser acceptance remains pending.

PON interfaces use a [live normalized SQL snapshot](designs/PON_SNAPSHOT_PAGING.md) for modeled/discovered merging, KPI counts and paging. Fourteen migrated PostgreSQL tests pass. Production latency and browser acceptance remain pending.

OLT fleet now uses [live scalar status/count/page queries](designs/OLT_FLEET_PAGING.md) with page-only details and canonical freshness parity. Three migrated PostgreSQL tests pass. Browser and deployed latency acceptance remain pending.

System Users now uses the [typed cross-source identity page](designs/SYSTEM_USER_DIRECTORY_PAGING.md), with authentication and role enrichment restricted to page IDs. The mixed-source migrated PostgreSQL test passes. Complete authenticated browser acceptance in order before starting the unassessed tables.
