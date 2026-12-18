# Self-Care CRM report data-flow guide

Status: implementation handover for PR #2330

Owner: `ui.crm_operational_reports` for report projections. The services named
below remain authoritative for their underlying facts.

All report pages are read-only. Unless a report explicitly names an external
gateway, it reads committed Self-Care records at request time. The module named
`crm_api` is an internal Self-Care service, not a call to the legacy CRM.

## NCC complaints

REPORT: NCC Complaints
Data source: Native support Tickets, TicketComments, Subscribers, addresses, assignees, and service teams.
Backend query/service: typed `ncc_complaints_report.query_report`; compatibility adapters use `build_report`; scheduled delivery is owned by `communications.ncc_weekly_delivery`.
Transformation/calculation: Filters the requested Ticket-created window to tickets linked by native subscriber, customer-account, or customer-person identity; excludes cancelled/merged/test records, ticket types marked Infrastructure in Ticket Settings, explicit infrastructure selections, and approved internal operational provenance. It projects supported Nigerian phones into NCC's `234XXXXXXXXXX` format, maps stored category/channel/status into NCC vocabulary, derives SLA status only when authoritative timestamps exist, canonicalizes geography, and validates filing readiness. Customer-linked complaints with incomplete filing facts remain visible as validation failures. Customerless infrastructure and otherwise unlinked tickets are outside the report.
Route/API: `/admin/reports/ncc-complaints`; on-demand CSV at `/admin/reports/ncc-complaints/export`; preserved scheduled CSV at `/admin/reports/ncc-weekly-runs/{run_id}/download`.
UI component/template: `templates/admin/reports/ncc_complaints.html`. The separate [NCC mapping editor](NCC_FILING_PROFILES.md) governs validated filing profiles for published weeks.
Displayed as: A decision overview with four ticket filters, weekly charts, the filing-readiness table, on-demand CSV, Tuesday delivery configuration, and recent delivery evidence.
Page contract: Compliance staff review the selected week's filing readiness before downloading the return. The read owner is `compliance.ncc_complaints_reporting`, and the workbook validator supplies each row's filing status and reason. The table defaults to filing status, ticket ID, customer, subject, category, date opened, complaint status, and SLA result, with 20 rows per page. Details opens all NCC fields in grouped sections. Choose columns exposes every field, keeps filing status and ticket ID visible, and remembers the choice per staff account in that browser across date and page changes. Show all and Reset to default are available. Empty periods retain a clear table message; mobile keeps the detail action at the start of each row. The CSV and scheduled delivery always contain the complete filing contract regardless of visible columns.
Permission: `reports:ncc:read`; on-demand CSV and scheduled artifact downloads require `reports:ncc:export`; notification-setting writes separately require `notification:write`.
Ownership: Self-Care-owned.
Data freshness/synchronization: Live request-time database read. The scheduler polls every five minutes; the owner admits one configured Tuesday occurrence after local delivery time and retries recorded failures. Scheduled delivery covers the completed Monday-Sunday reporting week.
Plain-English flow: Self-Care support records are translated into the NCC filing contract without inventing missing classifications. On Tuesday, the delivery owner preserves the exact single CSV and queues it once to the configured To/CC/BCC recipients.

### Weekly decision overview

Compliance operators use the weekly overview to spot rising intake, prioritize
unresolved complaints and late resolutions, and locate tickets blocking filing.
The date window is an inclusive Africa/Lagos complaint-opening cohort. Pending
status is live at request time. The SLA card counts resolved-late complaints
over the measured resolved complaints. Filing review counts one ticket per
blocking result from the same filing projection used by the table and CSV.
An unavailable filing projection is explicit in the overview.

The views compare daily openings with the preceding completed Monday–Sunday
week. Category comparisons require the same filing profile version, or legacy
classification in both weeks. The current category and filing state are
resolved at request time, including captured case corrections. A zero prior
denominator has no percentage. The browser can read the daily totals without
the visual chart. Cards and category rows are link filters over the full typed
cohort before pagination. The URL retains dates, selected filter and page size.
The table identifies the active filter and provides a reset. Downloads and
scheduled delivery continue to use the complete report window and say so
beside the download when a table filter is applied. The existing permission,
details, column controls and delivery evidence remain available. At narrow
widths, cards wrap, charts stack and expanded details stay with the ticket.

## NCC regulatory pack

REPORT: NCC Regulatory Pack
Data source: Native complaints and subscriber/capacity facts plus the explicit back-office financial and workforce gateway.
Backend query/service: `ncc_regulatory_pack.build_regulatory_pack`, `ncc_complaints_report`, `ncc_subscriber_report`, and the configured back-office client.
Transformation/calculation: Builds complaints, subscriber/capacity, financial, and workforce sections independently; subscriber facts are grouped by connection, customer, billing, speed, state, and geopolitical region. Missing external sections remain unavailable.
Route/API: `/admin/reports/ncc-pack`; JSON `/admin/reports/ncc-regulatory-pack`; PDF `/admin/reports/ncc-regulatory-pack.pdf`; subscriber detail `/admin/reports/ncc-subscribers`.
UI component/template: `ncc_pack.html` and `ncc_subscribers.html`.
Displayed as: COMPLETE/INCOMPLETE pack state, per-section availability/errors, JSON/PDF links, and the subscriber detail view.
Permission: `reports:ncc:read`; JSON/PDF exports and subscriber CSV export require `reports:ncc:export`.
Ownership: Mixed Self-Care-owned and external; the assembled pack is a Self-Care projection.
Data freshness/synchronization: Native facts and external gateway results are read during pack construction; failures have no fabricated fallback.
Plain-English flow: Self-Care combines its regulatory records with explicitly owned back-office facts and reports each source's availability.

Annual financial UI: `/admin/reports/ncc-pack?tab=financials&year=2025` uses the typed `ui.ncc_financial_report` projection and typed backoffice financial port. It shows source totals and detailed lines independently of other pack sources. See [NCC financial report UI](NCC_FINANCIAL_REPORT_UI.md) for periods, missing values, permissions and print behavior.

## Network infrastructure

REPORT: Network Infrastructure
Data source: OLTDevice, OntUnit, IpPool, IpBlock, Vlan, PonPort, FiberStrand, FdhCabinet, and Splitter records.
Backend query/service: `crm_reporting.network_infrastructure_facts`, composed by `web_reports.get_network_report_data`; IP utilization comes from `ip_pool_utilization_snapshot.live_pool_counts`.
Transformation/calculation: Counts active/total OLTs, observed-online ONTs, IP usage, VLANs, PON capacity/utilization, available fibre, FDHs, and splitter outputs from the current inventory. An optional inclusive UTC date range selects ONT records by `updated_at`, counts that cohort, and displays its ten most recently updated records. The range does not rewrite current infrastructure capacity or status.
Route/API: `/admin/reports/network`; CSV `/admin/reports/network/export`.
UI component/template: `templates/admin/reports/network.html`.
Displayed as: Infrastructure/capacity cards, device-health and IP-pool charts, OLT/pool lists, and recent ONT records. Start/end date controls, Apply, and Clear govern the ONT record cohort; CSV export uses the same dates and identifies the report snapshot time. Each chart receives a typed `ChartProjection`; missing inventory or pools render an explicit empty state instead of a blank plotting surface.
Permission: `reports:network:read`; CSV requires `reports:network:export`.
Ownership: Network observations are projected/synchronized into Self-Care; the persisted projection is the report source.
Data freshness/synchronization: Live report query over the latest collector/synchronizer results.
Plain-English flow: Network collectors update native inventory and runtime observations, the typed report owner aggregates them, and the web adapter formats the result for HTML or CSV.

## Subscriber overview

REPORT: Subscriber Overview
Data source: Subscriber, Subscription, CatalogOffer, BandwidthSample, and Ticket records.
Backend query/service: `web_reports.get_subscribers_report_data`, `crm_reporting.subscriber_segment_facts`, `subscriber_growth`, and `usage_summary.period_usage_by_subscriber`.
Transformation/calculation: Applies visibility/date/status filters and pagination; groups plan, region, status, growth, and ticket cohorts; converts sampled average bits/second across the period into estimated bytes, GB, and Mbps per subscriber.
Route/API: `/admin/reports/customers` and `/admin/reports/subscribers`; matching CSV aliases.
UI component/template: `templates/admin/reports/subscribers.html`.
Displayed as: Customer KPI cards, growth/status/plan/region views, paginated customer rows, usage GB, average Mbps, and recent sign-ups.
Permission: `customer:read`.
Ownership: Customer state is Self-Care-owned; bandwidth observations are projected into Self-Care.
Data freshness/synchronization: Live query; usage freshness follows bandwidth sampling.
Plain-English flow: The visible customer cohort is enriched with native plan, support, and sampled-usage facts before the report is paginated and rendered.

## Churned subscribers

REPORT: Churned Subscribers
Data source: Subscriber lifecycle state and Subscription cancellation reasons.
Backend query/service: `web_reports.get_churn_report_data`, `subscriber_growth`, and `crm_reporting.subscription_churn_reason_counts`.
Transformation/calculation: Calculates strict cancelled, active, and suspended cohorts, churn/retention percentages, monthly churn, and stored cancellation-reason counts with an explicit missing-reason bucket.
Route/API: `/admin/reports/churn`; CSV `/admin/reports/churn/export`.
UI component/template: `templates/admin/reports/churn.html`.
Displayed as: Churn, cancellation, at-risk, and retention cards; trend/reason views; recent cancellations. The monthly trend uses a typed `ChartProjection`, so a completed zero-cancellation read is visibly empty rather than silently omitted.
Permission: `customer:read`.
Ownership: Self-Care-owned; CRM retention engagement records are excluded.
Data freshness/synchronization: Live native lifecycle read.
Plain-English flow: Native subscriber/service cancellation state is summarized directly without treating CRM outreach or dispositions as lifecycle truth.

## Customer retention

REPORT: Customer Retention
Data source: Visible subscriber population, trusted subscription lifecycle transitions, and current invoice/enforcement billing-risk facts.
Backend query/service: Typed `crm_reporting.get_customer_retention_metrics` uses `subscriber_growth.churn_summary`; the existing `get_customer_retention_page` owns the current queue.
Transformation/calculation: The selected inclusive Lagos dates scope churn and distinct verified inactive-to-active recoveries. Recovery Rate divides distinct recovered subscribers by the eligible recovery cohort; a zero denominator displays N/A. The current billing-risk queue is independent of the metric dates.
Route/API: `/admin/customer-retention`; lazy fragments at `/metrics` and `/queue`; existing search-scoped CSV at `/export`.
UI component/template: `customer_retention_tracker.html` and its metric/queue fragments.
Displayed as: Churn Rate, Recovered Customers, Recovery Rate, live Tracked Accounts and Revenue At Risk, and profile-linked retention queue. The metric evidence note discloses historical limitations.
Permission: `reports:billing:read`; queue CSV requires `reports:billing:export`.
Ownership: Self-Care lifecycle and billing facts; no CRM engagement or outreach state is copied.
Data freshness/synchronization: Both fragments read committed records when loaded. A failed fragment shows an error rather than zero or stale data.

## Technician performance

REPORT: Technician Performance
Data source: InstallAppointment, ProvisioningTask, and ServiceOrder.
Backend query/service: `provisioning_managers.technician_report_stats` and `recent_completed_appointments`, composed by `web_reports.get_technician_report_data`.
Transformation/calculation: Applies one inclusive date window to appointment schedule, task completion, and order creation facts; calculates completed appointments, task duration, completion rate, technician groups, and order types.
Route/API: `/admin/reports/technician`; CSV `/admin/reports/technician/export`.
UI component/template: `templates/admin/reports/technician.html`.
Displayed as: Technician/jobs/duration/completion cards, leaderboard, job types, and recent completions.
Permission: `reports:support:read`.
Ownership: Self-Care-owned provisioning data.
Data freshness/synchronization: Live period query.
Plain-English flow: The provisioning owner calculates field-work statistics and the web adapter presents the same period semantics in the page and export.

## Online activity

REPORT: Online Activity
Data source: Subscriber identity, active Subscription, and RadiusAccountingSession.
Backend query/service: Internal `crm_api.online_subscribers`, mapped by `crm_reporting`.
Transformation/calculation: Uses the newest non-stopped, non-ended session per subscriber where coalesced last-update/session-start/creation time is within 24 hours.
Route/API: `/admin/reports/operational/online-activity`; CSV under `/export`.
UI component/template: `templates/admin/reports/operational.html`.
Displayed as: Online Customers card and a 30-row default table with subscriber number, canonical subscriber name, status, and last activity. The page shows last activity in WAT with a relative hint; CSV retains the UTC timestamp.
Permission: `customer:read`.
Ownership: RADIUS observations are external facts projected into Self-Care.
Data freshness/synchronization: Live query with a 24-hour freshness threshold; effective freshness follows interim accounting updates.
Plain-English flow: Recent RADIUS session evidence is reduced to one live observation per subscriber and displayed through the shared report UI.

## Subscriber billing risk

REPORT: Subscriber Billing Risk
Data source: Subscriber, Subscription, Invoice, Payment, EnforcementLock, DunningCase, and CatalogOffer.
Backend query/service: Internal `crm_api.billing_risk_rows`, mapped by `crm_reporting`.
Transformation/calculation: Uses canonical open-invoice filters, successful payments, next-billing dates, and enforcement/dunning dates; retains accounts with debt or a block and sorts by balance.
Route/API: `/admin/reports/operational/billing-risk`; CSV under `/export`.
UI component/template: Shared operational template.
Displayed as: At-risk, Outstanding, and Blocked cards plus customer billing-risk rows.
Permission: `reports:billing:read`.
Ownership: Self-Care-owned billing/account state.
Data freshness/synchronization: Live current-position query; no date filter.
Plain-English flow: Current debt, payment timing, billing cadence, and enforcement evidence are combined without importing CRM engagement state.

## Subscriber revenue and pipeline

REPORT: Subscriber Revenue & Pipeline
Data source: Subscriber, Invoice, Payment, current MRR, and ServiceOrder.
Backend query/service: `crm_reporting` financial aggregation and revenue builder.
Transformation/calculation: Sums period invoiced, collected, and outstanding amounts per subscriber and adds current MRR plus non-terminal service-order counts.
Route/API: `/admin/reports/operational/subscriber-revenue`; CSV under `/export`.
UI component/template: Shared operational template.
Displayed as: Invoiced, Collected, Outstanding, and Open Service Orders cards plus subscriber financial rows.
Permission: `reports:billing:read`.
Ownership: Self-Care-owned billing and provisioning facts.
Data freshness/synchronization: Live; date filters affect invoices/payments while MRR and open orders remain current snapshots.
Plain-English flow: Realized billing activity is placed beside current recurring revenue and pending service delivery.

## Postpaid customers

REPORT: Postpaid Customers
Data source: Postpaid Subscriber records, Invoice, and Payment.
Backend query/service: `crm_reporting` postpaid builder and financial aggregation.
Transformation/calculation: Selects postpaid accounts and totals invoiced, collected, and outstanding amounts.
Route/API: `/admin/reports/operational/postpaid-customers`; CSV under `/export`.
UI component/template: Shared operational template.
Displayed as: Postpaid Customers and Outstanding cards plus billing-day and balance rows.
Permission: `reports:billing:read`.
Ownership: Self-Care-owned.
Data freshness/synchronization: Live all-time/current-position query.
Plain-English flow: The postpaid cohort is joined to its authoritative billing position and displayed without a CRM copy.

## CRM performance

REPORT: CRM Performance
Data source: ServiceTeam, InboxConversationTeam, InboxConversation, InboxMessage, and InboxConversationAssignment.
Backend query/service: `communications.team_inbox_metrics.team_performance_page`, mapped by `ui.crm_operational_reports` in `crm_reporting`.
Transformation/calculation: Uses set-based SQL to count workload/open/assignment/response facts per team and measure first response and queue wait from authoritative timestamps inside the selected cohort.
Route/API: `/admin/reports/operational/crm-performance`; CSV under `/export`.
UI component/template: Shared operational template.
Displayed as: Teams, Conversations, and Open cards plus team performance rows.
Permission: `reports:support:read`.
Ownership: Self-Care-owned team-inbox projection.
Data freshness/synchronization: Live recomputation for the displayed inclusive dates; defaults to the latest 30 days and rejects ranges over 366 days.
Plain-English flow: Inbox conversations, messages, and assignments become team workload and responsiveness measures; retention/campaign state is not involved.

The dedicated `/admin/reports/inbox-performance` page also includes an Agent
Load table from `team_inbox_metrics.agent_performance_report`. That projection
renders the joined staff display name, then full name, then email; its internal
person UUID is not a visible Agent label.

## Administrative agent performance

REPORT: Administrative Agent Performance
Data source: ServiceTeamMember, ServiceTeam, SystemUser, InboxConversationAssignment, InboxStatusTransitionEvent, InboxConversation, and authored InboxMessage records.
Backend query/service: Typed `team_inbox_metrics.InboxAgentPerformanceQuery` through `agent_performance_analytics`, mapped by `crm_reporting`.
Transformation/calculation: Counts distinct conversations assigned in the selected period from `assigned_at`; counts agent-authored resolved transitions from `occurred_at` only when the actor has the matching assignment at that instant; measures resolution from `first_message_at` to that event; and measures the first recorded human outbound after the first inbound for conversations first received in the period. Active assignments are a clearly labelled current-position value. Agent identity displays `SystemUser.display_name`, then first/last name, then email; UUID remains an internal scope key only.
Route/API: `/admin/reports/operational/agent-performance`; lazy HTML data under `/data`; CSV under `/export`.
UI component/template: Shared operational shell plus `_agent_performance_results.html` lazy result projection.
Displayed as: Agents, assigned, resolved, active-now, average resolution, and average first-response cards plus searchable SQL-paginated per-agent/team rows.
Permission: `reports:support:read`.
Ownership: Self-Care-owned team-inbox projection.
Data freshness/synchronization: Live on-demand query; no cached value is treated as authority. Read failure renders unavailable and never estimates values.
Plain-English flow: The page shell returns before analytics run. HTMX then fetches one bounded page whose totals and rows are grouped in the database from authoritative Inbox evidence.

Page contract: The audience is CX/support leadership comparing agent workload and response outcomes. The default view is the current Africa/Lagos calendar month; Today, Current week, and an inclusive custom interval resolve to UTC half-open instants. The shared administrative and personal report form shows From and To only for Custom and requires them there; preset dates come from the report owner. The first viewport contains the period/search controls, loading state, and six KPI placeholders. The work surface contains Agent, Team, Assigned, Resolved, Active now, Avg resolution, and Avg first response. Search, period, page size, pagination, and export preserve the same cohort. Loading, authoritative empty, timing unavailable (`â€”`), read error with retry, unauthorized, and personal-scope failure are distinct. Desktop uses a seven-column table; mobile retains horizontal access without suppressing identity or metric semantics.

Performance/index contract: The query pages active team-member identities before returning rows and performs assignment, resolution, and first-response aggregation in SQL. `567_inbox_agent_analytics_indexes` adds covering indexes for the conversation first-message cohort, assignment event time, resolved-status event time/actor, and message direction/chronology. PostgreSQL builds them concurrently with a five-second lock budget and fifteen-minute statement budget. No backfill is required; verification compares typed report results with raw records. Retry is idempotent and downgrade removes only the four read indexes.

## Personal agent performance

REPORT: Personal Agent Performance
Data source: The same team-inbox records as administrative agent performance.
Backend query/service: The same typed bounded SQL projection, fail-closed filtered by the signed-in principal before aggregation.
Transformation/calculation: Applies the administrative metric semantics only to rows whose internal person identifier matches the authenticated user; missing or invalid identity returns no rows. The rendered Agent value is the same display-name projection and never the UUID.
Route/API: `/admin/reports/operational/my-performance`; CSV under `/export`.
UI component/template: Shared operational template.
Displayed as: The signed-in agent's assigned, resolved, active-now, resolution, and first-response cards and rows.
Permission: `reports:support:read` plus mandatory personal identity scope.
Ownership: Self-Care-owned.
Data freshness/synchronization: Live date-bounded recomputation using the same explicit period as the page and export.
Plain-English flow: The common agent calculation is narrowed to the authenticated person before it reaches the UI or export.

## Ticket SLA current operations

REPORT: Ticket SLA Current Operations
Data source: Ticket, SlaClock, SlaBreach, ServiceTeam, and SystemUser.
Backend query/service: typed `ticket_sla_reports.summary`, `violation_page`, and
`trend_daily` projections.
Transformation/calculation: Counts distinct canonical not-closed Tickets as the
current workload and counts the subset with a current `breached` SLA clock.
Status, team, region, and assignee buckets use the same
`currently breaching / currently open` denominator. Optional dates bound Ticket
creation time before current state is evaluated.
Route/API: `/admin/reports/ticket-sla`; CSV under `/export`.
UI component/template: `templates/admin/reports/ticket_sla.html`.
Displayed as: Currently Open, Currently Breaching, Current Breach Rate, current
status/team/region breakdowns, plus explicitly labelled breach-record and
historical clock-start evidence.
Permission: `reports:support:read`.
Ownership: `ui.ticket_sla_report` composes Ticket lifecycle, SLA-clock, and
service-team owner facts without copying them.
Data freshness/synchronization: Live on-demand recomputation with a generated-at
timestamp; no result cache is authoritative.
Plain-English flow: The page first selects the current not-closed Ticket workload,
then identifies which of those Tickets have an active breached clock, so a region
card reconciles with the same not-closed Ticket-list drill-down.

## Operations SLA violations

REPORT: Operations SLA Violations
Data source: SlaBreach, SlaClock, Ticket, Project, and ProjectTask.
Backend query/service: `ticket_sla_reports.violation_records` plus `crm_reporting`.
Transformation/calculation: Combines confirmed active Ticket SLA breaches with projects/tasks whose completion or current time exceeds their due date and normalizes lateness to hours.
Route/API: `/admin/reports/operational/operations-sla`; CSV under `/export`.
UI component/template: Shared operational template.
Displayed as: Violations card and work-type/reference/status/due/completion/overdue table.
Permission: `reports:support:read`.
Ownership: Self-Care-owned SLA and project/task state.
Data freshness/synchronization: Live; Ticket filtering uses breach time and project/task filtering uses due date.
Plain-English flow: Support breaches and overdue delivery work are normalized into one operational exception list.

## Queue wait and issue classification

REPORT: Queue Wait & Issue Classification
Data source: InboxConversationQueueEntry and InboxConversation metadata/tags.
Backend query/service: `crm_reporting`.
Transformation/calculation: Uses recorded AI department/classification or marks Unclassified, joins tags, and calculates settled wait from queue entry to settlement; unsettled entries have no invented duration.
Route/API: `/admin/reports/operational/queue-classification`; CSV under `/export`.
UI component/template: Shared operational template.
Displayed as: Queue Entries, Average Settled Wait, and Unclassified cards plus classification rows.
Permission: `reports:support:read`.
Ownership: Classification observations are projected into Self-Care inbox metadata.
Data freshness/synchronization: Live period query.
Plain-English flow: Queue events are paired with the conversation's recorded issue evidence and settled events provide the wait-time measurement.

## Subscriber lifecycle

REPORT: Subscriber Lifecycle
Data source: Subscriber and Subscription.
Backend query/service: `crm_reporting`.
Transformation/calculation: Counts subscriber/service states for records created in the period and groups cancellations by stored reason.
Route/API: `/admin/reports/operational/subscriber-lifecycle`; CSV under `/export`.
UI component/template: Shared operational template.
Displayed as: Subscribers, Services, and Cancelled Services cards plus lifecycle-state/reason counts.
Permission: `customer:read`.
Ownership: Self-Care-owned; raw CRM retention records are excluded.
Data freshness/synchronization: Live period query.
Plain-English flow: Native account and service lifecycle records are counted directly, without creating a second retention state machine.

## Subscriber service quality

REPORT: Subscriber Service Quality
Data source: Subscriber, Ticket, WorkOrder, Subscription, and CustomerOutageInterval.
Backend query/service: `crm_reporting`.
Transformation/calculation: Counts tickets/work orders per subscriber, maps outage intervals through subscriptions, and sums closed or currently open outage duration.
Route/API: `/admin/reports/operational/service-quality`; CSV under `/export`.
UI component/template: Shared operational template.
Displayed as: Affected Subscribers, Tickets, Work Orders, and Outage Hours cards plus subscriber quality rows.
Permission: `reports:support:read`.
Ownership: Support/field-work facts are Self-Care-owned; outage intervals are authoritative Self-Care projections.
Data freshness/synchronization: Live; events are selected by creation/start time and qualifying outage duration is not clipped.
Plain-English flow: Support demand, field work, and recorded downtime are joined by subscriber to expose service-quality pressure.

## Revenue and service downtime

REPORT: Revenue & Service
Data source: Subscriber, Subscription, Invoice, and CustomerOutageInterval.
Backend query/service: `crm_reporting` financial and outage aggregation.
Transformation/calculation: Sums period invoiced/outstanding values and subscriber outage duration. It does not calculate a downtime credit.
Route/API: `/admin/reports/operational/revenue-service`; CSV under `/export`.
UI component/template: Shared operational template.
Displayed as: Invoiced, Outstanding, and Customer Outage Hours cards, joined rows, and an unavailable-credit notice.
Permission: `reports:billing:read`.
Ownership: Self-Care-owned billing plus projected outage facts.
Data freshness/synchronization: Live period query.
Plain-English flow: Financial exposure and observed downtime are displayed side by side; compensation remains absent until an authoritative decision owner exists.

## Project and task people performance

REPORT: Project & Task People Performance
Data source: Active ProjectTask and assignee relationships.
Backend query/service: `crm_reporting`.
Transformation/calculation: Expands tasks across assignees, counts total/completed/blocked/overdue work, and averages start-or-creation to completion time. Multi-assignee tasks count once per assignee.
Route/API: `/admin/reports/operational/project-task-performance`; CSV under `/export`.
UI component/template: Shared operational template.
Displayed as: Active Task Records, Assigned People, and Overdue cards plus person-level task rows.
Permission: `reports:support:read`.
Ownership: Self-Care-owned project/task state.
Data freshness/synchronization: Live period query based on task creation.
Plain-English flow: Recorded task assignments and lifecycle timestamps become per-person delivery measures; estimated effort is never presented as actual effort.

## Overall architecture

```text
DATA SOURCE
  native Self-Care tables
  + authoritative Self-Care projections
  + explicit NCC back-office gateway inputs
    -> DATA ACCESS
       owning domain queries and ui.crm_operational_reports
      -> BUSINESS LOGIC
         typed filters, aggregation, pagination, formatting, CSV projection
        -> API / ROUTE
           /admin/reports/* with exact direct-route authorization
          -> SELF-CARE UI
             dedicated templates or operational.html
            -> USER
               authorized cards, charts, tables, filters, pages, and exports
```

The shared operational pipeline is:
`CrmReportQuery -> crm_reporting.get_report -> CrmReportPage -> reports route -> operational.html`.
Date ranges use an inclusive user-facing end date represented internally as an
exclusive next-day boundary. The route first requires a recognized report
permission and then enforces the exact permission declared for the requested
report. Personal performance also requires a matching authenticated person ID.

## Maintenance priorities

1. Shared operational projection: thirteen reports use the same typed query,
   page, permission, template, pagination, and CSV boundary.
2. Billing aggregation: Billing Risk, Revenue/Pipeline, Postpaid, and
   Revenue/Service must retain canonical invoice collectibility and payment
   semantics.
3. Customer/network observations: Subscriber Overview, Online Activity, and
   Service Quality depend on collector-fed RADIUS, bandwidth, and outage facts.
4. Team inbox metrics: CRM Performance, both agent views, and Queue
   Classification are derived from native conversations/messages/assignments,
   never retention engagement records.
5. NCC ownership: complaints/subscribers are native, finance/workforce are
   explicit gateway inputs, and unavailable external facts must remain visible
   rather than being copied or fabricated.

## Explicit exclusions

- The dormant manually populated legacy Quarterly Report and its workbook
  inputs are not migrated or recreated.
- CRM-owned retention notes, dispositions, follow-ups, campaign/outreach state,
  contact preferences, reminders, suppression, and raw engagement records are
  not copied into Self-Care.
- Downtime credits remain unavailable until a canonical compensation decision
  owner exists.
- Project actual-effort accuracy remains unavailable until an authoritative
  actual-effort observation exists.

## Sales agent lead performance

REPORT: Lead Performance
Data source: `Lead`, `Subscriber`, and native `SubscriptionLifecycleEvent` restoration evidence.
Backend query/service: `sales.reports.lead_kpi_report`.
Transformation/calculation: Groups won leads and recorded non-new lead progression by `owner_agent_id`; blocked-contact counts require a linked blocked/suspended subscriber, while brought-back counts require a blocked/suspended-to-active lifecycle event in the selected period.
Route/API: `/admin/reports/sales/leads`; CSV under `/admin/reports/sales/leads/export`.
UI component/template: `templates/admin/reports/sales_kpi.html`.
Permission: `crm:lead:read`.
Ownership: Self-Care-native sales and customer lifecycle owners. CRM engagement history is excluded.

## Sales agent order performance

REPORT: Sales Order Performance
Data source: `SalesOrder` and native payment/order status fields.
Backend query/service: `sales.reports.sales_order_kpi_report`.
Transformation/calculation: Groups orders by `owner_agent_id`, status, currency, total, and amount paid for orders created in the selected period.
Route/API: `/admin/reports/sales/orders`; CSV under `/admin/reports/sales/orders/export`.
UI component/template: `templates/admin/reports/sales_kpi.html`.
Permission: `crm:sales_order:read`.
Ownership: Self-Care-native sales order and finance owners.
