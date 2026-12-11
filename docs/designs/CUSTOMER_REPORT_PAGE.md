# Customer report page contract

Screen: `/admin/reports/customers` (alias `/admin/reports/subscribers`). Audience:
staff with `customer:read`. The page compares a date- and status-scoped customer
cohort, its usage, signup trend, plan and region distribution, and report activity.

## Job and ownership

The page at `/admin/reports/customers` helps staff compare customer cohorts,
inspect current status and growth, and drill into individual customer usage.
`customer:read` gates the page and every fragment. The customer report service
composes the read projection; `subscriber.growth_reports` owns growth buckets,
and `customer.usage_summary` owns recorded-byte priority and estimate provenance.
The route and templates only render those outcomes. `observability.audit_log`
owns request audit evidence: successful report views and exports come from
persisted events, and the fragment request is transport only.

## Filters and figures

`date_from` and `date_to` select customers by persisted creation date, inclusive
of the final calendar day. `status` narrows the detail summary and customer
rows to the persisted current status. The four headline KPI tiles retain their
independent cohort counts and link to the exact filtered customer list behind
each value. A KPI link opens Matching Customers for that cohort.

Growth, plan distribution, regional customer counts, and recent sign-ups follow
the selected creation-date and status scope. Recent sign-ups are the ten newest
persisted creation dates within that scope. Regional active-ticket counts
include only tickets referencing a customer in that scope. The usage window is
shown next to the calculated total; when no dates are supplied it defaults to
the trailing 30 days. Usage uses RADIUS bytes before imported daily bytes for
the same day and labels estimates from bandwidth samples.

The plan card counts customers with an active or pending subscription to each
plan; its counts can overlap when a customer has more than one plan.

Growth starts from the cohort created before the selected window and uses
daily buckets for up to 45 days, weekly buckets for up to 180 days, and
calendar-month buckets beyond that. The shared report trend card has separate
axes for cumulative customers and new sign-ups, plus an accessible data table.
A current-status filter applies to its starting population and each bucket; it
is not a historical status timeline. A nonzero starting population remains
visible even when no new sign-ups match; an empty cohort gets an explicit
empty state.

Usage dates are inclusive calendar dates resolved to a half-open UTC interval.
An end-only filter uses a 30-day window ending on the selected day. RADIUS
sessions are attributed to their start day because intra-session splits are not
stored. A missing observation differs from a recorded zero, and a fallback
bandwidth sample is labeled as an estimate. The CSV carries each customer's
usage source and retains the full filtered cohort.

## Page anatomy and loading

The first response shows the title, standard padded custom date filter, and
KPI tiles. A separate bounded summary request fills the status, recent
sign-up, growth, plan, regional, and
Reports Activity panels. Status and recent sign-ups precede charts and the
customer list. The plan and region panels share a desktop row and stack on
mobile. The By Status card retains its existing chart and count presentation. The
whole-cohort period usage calculation runs only when staff select Calculate
period usage. Matching Customers loads only when staff select View matching
customers or follow a KPI link. Its search applies across the full filtered
cohort in SQL, and its page query loads at most `per_page` rows before requesting
their individual period usage. `ListDefinition`, `ListQuery`, and `PageMeta`
own its query state, bounded offset, page counts, and navigation URLs. Pagination
keeps the filters, search, and creation-date sort in the URL. The explicit CSV
export retains the full filtered cohort. Without JavaScript, a manual link loads
the full report and each optional section.

The customer table shows its resolved usage window, identity, current status,
period usage with provenance, average throughput, email, and creation date.
Identity links to the canonical
customer detail page. On narrow screens the table scrolls horizontally inside
a named, keyboard-focusable region. Loading and empty states state what is
happening without shifting the summary panels.

The shared list footer preserves the typed cohort, search, page size and sort
when moving between pages. HTMX uses the table fragment endpoint and preserves
the full report URL in browser history. Empty states use the installed
Starter component.

## Validation

Tests must prove KPI-to-list cohort parity, bounded page usage work, whole-
cohort search, usage-source precedence, status and region scope, and the
summary/table/usage load separation. Browser checks cover fragment loading,
chart initialization, export, keyboard navigation, and desktop/mobile layout.
Production latency must be measured against representative customer and usage
volumes before a release claim is made; unit tests do not establish a
response-time target.
