# Usage by Plan report filters

The admin Usage by Plan page is a read-only subscription-count report. Its read
owner is `financial.billing_reporting`; the web route, template, and CSV export
present the owner's result. This is a current-state count, not a historical
usage or bandwidth report.

The first viewport shows search and filters above the plan table. Search matches
offer names. The plan picker accepts multiple offer IDs; no selection means all
offers. Subscription status defaults to every status, including blocked,
paused, expired, and canceled. A chosen status and billing mode filter the
subscription records counted. Service type and plan category filter the
catalog offers. All filters combine, and the same typed query drives the page
and its CSV export. The default view keeps zero-count offers visible; a
selected subscription status or billing mode can also show a zero count for an
offer with no matching subscriptions.

The plan picker lists catalog offers, including retired offers that may still
have historical subscriptions. Counts are ordered from highest to lowest, then
by plan name. Clear resets the report to all plans and all statuses. Invalid
filter values return a validation error rather than silently broadening the
report. A filtered empty result asks the user to change or clear filters.

Changing a dropdown or plan checkbox refreshes the results without reloading
the page. Plan search waits briefly after typing. The current results remain
visible while the new request runs. A loading message appears at the bottom of
the filter card; a timeout, network failure, or server error replaces it with
an error message. Failed requests leave the previous results in place. The
address bar and CSV export link advance only after a successful refresh.
Refresh results retries the current selection. Clear resets every filter and
refreshes the results. Opening the page directly still works as a full-page GET.

The report remains read-only and requires `reports:billing:read`; CSV export
requires `reports:billing:export`. It reads committed subscription and catalog
facts on each request. The layout wraps filters on smaller screens and lets
the table scroll horizontally.


The billing reporting owner shares one UTC month-start calculation for its
collections and dashboard trends. Dashboard period comparisons use one set of
inclusive start and exclusive end timestamps for payments, invoices and credit
notes. This reuse retires duplicate calculations in the same owner while
preserving each report’s existing cohort and period labels.
