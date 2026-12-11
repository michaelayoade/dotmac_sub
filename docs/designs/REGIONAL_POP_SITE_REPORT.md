# Regional performance POP site view

The Regional Performance page has two read-only views. The existing regional
overview keeps its current customer assignment and export contract. The POP
site view shows one totals row per active configured region, plus Unassigned
when sites have no matching region. The view and selected filters persist in
the page URL and CSV export.

`ui.regional_performance_report` owns the projection. A POP site appears in
every active customer region linked to any of its NAS devices through the
canonical `customer_region_nas_devices` relationship. Sites and NAS devices
without an active region link are Unassigned. All linked NAS devices count,
including inactive ones.

A customer belongs to every region reached by one of their subscriptions'
provisioning NAS devices attached to a POP site. Customer status is counted
once in each such region, using the canonical customer region assignment.
Each eligible customer-wide invoice or payment in the selected inclusive date window is
split equally across the customer's distinct linked regions; multiple sites in
one region do not multiply money. Invoice and payment eligibility follows the
existing regional report, with invoice status eligibility supplied by the
shared invoice classification module. Customers without a site-linked provisioning NAS do
not enter the POP site financial view. Money remains separate by currency.

The POP site status card shows active and inactive site counts by region. The
Collections by Region card lists collected, billed, and outstanding totals
beneath each region. The detail table shows regional totals for POP/BTS sites,
NAS devices, active customers, suspended customers, and those three financial
measures. The previous separate currency collection cards are removed. The
report filters have padded controls.

The regional overview's Total Customers card links to the matching all-region
Customer Report cohort when the viewer has customer read access. Regional row
counts remain plain values: the customer register uses a narrower account-type
scope, so its region filter cannot list the exact population counted here.

The collection trend uses the same successful-payment eligibility and
customer-to-region allocation as the selected view. It shows only the report's
primary currency, labels that currency, and groups payment dates into daily,
weekly, or monthly points for the selected inclusive range. Changing between
regional and POP site views changes the membership weights used by the trend.

The read is fresh on each request. A missing site or NAS link is visible as an
Unassigned or missing count; the network operations owner repairs the canonical
link, and the projection rebuilds by rerunning the report. No report cache or
second writer is introduced.
