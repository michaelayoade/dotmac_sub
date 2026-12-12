# Admin reporting pages

Staff use the Reports Hub to choose a report and use report pages to compare
summaries, investigate exceptions, or work through matching records. The hub
and drill-down pages share the same context bar as the reports. The shell
provides compact breadcrumbs, the report title, an action area, and consistent
controls, table styling, and feedback. Reports retain their own read and action
owners, role requirements, periods, units, and links to source records.

## Record lists

The Invoices, New Services, Customer Statements, and Custom Pricing pages use
the `ui.admin_report_records` read projection. Invoices use invoice number,
status, issued date, tax, total, and currency. New Services uses subscriber,
offer, recorded unit price, start date, and subscription status. Statements
shows per-customer lifetime invoice counts and totals grouped by currency.
Custom Pricing lists explicit subscription unit prices and shows the existing
global active add-on count. It uses subscription facts and keeps the meaning
of an explicit price distinct from a comparison to the catalog price.

Invoices and New Services filter by the declared date range. Invoices also
filter by invoice status. Statements is a lifetime summary and has no date
filter. Subscriber Growth uses its owner's day window. Dates and status are validated before reading.
Dates are inclusive UTC calendar days. Default order is newest invoice or
subscription start first, customer name ascending for statements, and unit
price descending for pricing. Each order includes a stable record key.

The record query is shared by HTML and authorized CSV. HTML counts matches
before applying the page limit. Export uses the same filters and stable order
across all results. Report reads are live on each request and create no state
requiring a rebuild. The routes retain permission checks. A failed query returns
an unavailable state or an export error. An empty query returns an empty table
message. On narrow screens, controls wrap and wider record grids scroll within
their section.

## Other report sections

Numbered pagination uses `ListQuery` and `PageMeta` where the owner supplies an
exact count. Independent sections preserve each other's query state. Owners
that scan candidates lazily can supply just Previous and Next links. Fixed
summaries and clearly labeled ranked or recent previews omit the pager.
Regulatory documents, operational actions, and the existing HTMX error and
retry states remain report-specific composition.

Inbox Performance keeps separate Team and Agent search and page state. The
Team CSV follows the Team search. Tax Accounting keeps separate invoice, credit
note, and withholding-tax pages under one period. The tax owner computes
period totals and supplies the complete source-document set for authorized
export. The Ticket SLA queue and CSV share their filtered breach query.
Revenue CSV reads the full active-payment selection for its export period,
in batches, using the finance reporting owner's ordering.

## Pagination coverage

| Report | Browseable sections |
| --- | --- |
| Usage by Plan, Revenue per Plan | The billing reporting owner searches all matching offer names and pages grouped rows in the database. Revenue uses inclusive UTC invoice dates. The chart shows the 20 highest-revenue matching offers across all pages. Both CSVs use the selected filters and order across all pages. The legacy CSV price column stays blank because these queries do not supply a comparable plan price. |
| Technician Performance | All technicians in the selected period are available, with continuous rank numbers and a full CSV. Recent completions is a ten-item preview. |
| Regional Performance | Regions and POP Sites by Region use the same page for both breakdown cards and the table. Filtered totals and exports include all matching regions. |
| Customer Report | Matching customers, Active Customers by Plan, and Regional Breakdown can be paged independently. Status, date, and aggregate figures apply to the full cohort. |
| Network Usage | OLT status, IP pools, and ONT records page independently. ONT records page in the database and the CSV includes all matching ONT records and IP pools. |
| Speed Test Analytics | Plan and location pages are independent and cover all groups in the selected window's latest 5,000 tests. The hourly series uses the same sample. |
| Churn, Support CSAT, Ticket SLA | Churn reasons, CSAT daily trend and feedback, and SLA service teams, regions, daily starts, and violations are browseable. Churn's reason chart follows the visible reasons. |
| NCC Complaints, NCC Filing Mappings | Complaints and scheduled delivery history page independently. Filing version history and weekly review rows also have separate navigation. |
| Invoices, New Services, Statements, Custom Pricing, Discounts, Retention, Sales, Inbox, Tax, Upcoming Charges, Bandwidth & Usage, and Operational Reports | Use the existing numbered, Previous/Next, or client-side paging on their browseable sections. Bandwidth's top-consumer dataset is intentionally ranked. Inbox's top-five cards supplement its pageable team table. |

Revenue by Category and NCC Subscribers use defined classifications. MRR shows
monthly buckets for the selected window, Subscriber Growth is a trend chart,
and the NCC Regulatory Pack presents fixed return sections. The Reports Hub
is a directory. Recent payments, recent sign-ups, recent churn events, and
detail-page evidence remain bounded summaries.
