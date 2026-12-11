# Usage by Plan pagination

The admin Usage by Plan page helps billing staff compare current subscription
counts by catalog offer. `financial.billing_reporting` owns the read; the route,
template, and browser script only present its typed result. The report counts
all subscription statuses and includes offers with zero subscriptions.

The table defaults to 20 offers per page, sorted by subscription count
descending, then offer name and ID for a stable order. Search matches offer
names across the full report before pagination. The owner returns the exact
matching offer total, current page, and Previous/Next availability. An
out-of-range direct page request shows the last available page. CSV export
includes every offer matching the current search in one grouped query.

The page is read-only and requires `reports:billing:read`; export requires
`reports:billing:export`. A direct page URL and the search form work without
JavaScript. With JavaScript, pagination and search fetch only the results
region, show a loading message, and update browser history after success.
The current rows stay visible during loading and after a failed request; an
error message offers Retry. Retrying Back or Forward preserves browser history. Empty search results say no plans match. The table
scrolls horizontally on narrow screens. No customer identity is exposed.
