# NCC annual financial report UI

Owner: `ui.ncc_financial_report`. Page: read-only detail/report for finance and
compliance staff with `reports:ncc:read`. Exports retain `reports:ncc:export`.

Route: `/admin/reports/ncc-pack?tab=financials&year=2025`. Overview remains the
default view. An omitted year selects the last completed calendar year. Years
outside 1900–9999 fail before an external read. Other tab values show overview.

The first viewport shows year, source, UTC retrieval time, actual reporting
dates, availability and balance warnings, then six source-supplied financial
totals. Seven expandable tables expose profit/loss, current and non-current
assets/liabilities, equity and expense accounts. Tables scroll horizontally on
mobile, use column/row headers and retain readable dark-mode contrast.

`FinancialReportQuery` / `FinancialReport` are the public query and outcome.
The backoffice port's `read_ncc_financials` accepts `FinancialYearQuery` and
returns `FinancialSource`; the capability adapter explicitly decodes ERP wire
data. Legacy raw pack consumers remain unchanged. No new financial writer,
ledger, calculation, local cache or secret access is introduced.

ERP owns figures, formatted monetary values, account classifications, period
and balance status. Self-Care never adds totals, assumes a currency, substitutes
zero for missing data, or declares NCC filing readiness. Since the current ERP
payload omits currency, the UI states this explicitly and retains source amount
formatting. A future provider may supply `currency`. Missing scalar amounts show
Not supplied; absent detail sections show an explicit empty message. A different
year, date range or balance date is refused, rather than relabelled as the
requested year. Transport errors use sanitized diagnostics; malformed responses
show an unavailable state without raw upstream messages or previous figures.

Only financials are fetched for this tab. Missing staff classifications or
complaints must not prevent viewing financials. The complete pack JSON remains
an explicit secondary evidence action and may independently contain unavailable
sections. Overview/tab navigation and JSON links preserve `year`, `as_of`,
`date_from` and `date_to`; year changes use a GET form. The annual year does not
change the separate weekly complaints or subscriber snapshot periods.

The financial tab offers Print / Save PDF to export-permitted staff. It prints
the actual report tables, including collapsed sections, through the browser.
It does not advertise the existing pack PDF (which is only an availability
summary) as a financial report. CSV and server-generated financial PDF exports
are outside this viewing slice. Export permissions govern offered actions;
they cannot prevent an authorized reader from using the browser's own printing.

Freshness is a new bounded read on each request. Drift signals are invalid
annual dates, missing source values and ERP's balance flag. Rebuild/repair is
`query_report` with the same typed query after ERP corrects its source data or
connection. No snapshot archive, historical filing certification or fabricated
financial fallback is provided. Operational fixes and permissions on production
are separate from this local UI implementation.

Validation: pure source-decoding, typed query/gateway, HTML rendering, escaping,
period/filter preservation, missing/zero values and permission tests;
architecture guards pin the typed port and prohibit financial logic in the
template. PostgreSQL integration acceptance is not claimed for these unit tests.
