# Dotmac Sub operational UI table inventory

This checklist covers record grids rendered by Sub's admin, customer, and reseller web screens in the `feat/table-standardization` branch (2026-12-16), reconciled with `origin/main` at `8ad14b537`. Each row is a **template or macro call site**, not a distinct runtime table. Reused partials can render on several screens; dynamic billing and workqueue keys can render several variants.

The inclusion check traced literal template render references in `app/` through Jinja includes/imports. Reseller templates are rendered by `app/services/web_reseller_routes.py` and `web_reseller_billing.py` through mounted reseller routes. This is a source-level route trace, not a logged-in browser crawl; permissions, modules, flags, and conditional panels determine what a given user actually sees.

## Current checkpoint — resume here

**Checkpoint 0 complete locally: shared table setup.** Starter's `dotmac-ui` picker remains the one portable column control. Sub now composes its [`list_filter_form`, `list_table`, `sort_header`, and `list_pagination`](../templates/components/ui/list_macros.html) with the [`ListQuery`/`PageMeta` contract](../app/services/list_query.py). [Alerts](../templates/admin/alerts/index.html) is the first reference use. The existing [`data_grid`](../templates/components/data/data_grid.html) and [`data_table`](../templates/components/ui/macros.html) remain compatibility renderers while their callers are assessed. See [shared setup contract](TABLE_STANDARDIZATION.md#shared-sub-table-setup).

**Current checkpoint 1: validate the five source cutovers, starting with OpenVPN** (`sub-admin-network-vpn-index-1`). All five known source gaps are implemented: OpenVPN, customer billing ledger, PON interfaces, OLT fleet, then system users. The focused migrated database proofs pass. Complete authenticated route and shared-component acceptance in that same order. **Do not start the unassessed tables.**

After the known partial rows, audit the `Not assessed` rows in this file from top to bottom, starting with **Admin · Automation / run history**. Revisit the existing implemented rows for final acceptance after the shared setup has been adopted.

### Work sequence

1. **Shared setup — complete in source:** reuse Starter's picker and Sub's list macros/query contract. Pages provide domain filter fields and table cells; the shared macros render the search/sort form, picker, scroller, and page footer. Alerts demonstrates the composition. Browser route validation remains in the final pass.
2. **Known gaps:** complete the 13 originally identified rows (0 source gaps remain); validate the five latest cutovers in their recorded order. Measure costly reads before changing financial or network projections.
3. **Unassessed screens:** for each `Not assessed` row, check the actual route and owner query. Mark a small fixed/detail grid `Done` only after its row bound and lazy-loading behavior are evidenced; otherwise migrate it to the shared setup.
4. **Final pass:** validate the 46 source cutovers against the agreed shared setup and relevant routes. Confirm default five columns, all eligible picker options, scrolling after extra selections, search/filter/sort/page persistence, scope, and empty/error states.

### Progress rules

- `Implemented; validate` = branch source uses a bounded canonical list contract, but final shared-component and route validation is pending. This is existing work, not a new defect.
- `Known gap` = a specific outstanding issue is recorded in the last column.
- `Not assessed` = a UI render path and picker are confirmed, but query/control behavior has not been checked. It does not mean the table is broken.
- `Preview; validate` = intentionally limited view; confirm the label and scope are clear.
- `Done` = the route is reachable, the shared controls are reused, the owner query is appropriately bounded/scoped, the table has a unique key and picker-compatible row structure, the five-column picker behavior works, and focused validation evidence is recorded in the last column. Fixed small tables can be `Done` with a documented bound and a clear reason for omitted list controls.

After each table or cohesive batch, change its **Progress** cell, add the concrete evidence or remaining gap in **Open issue / evidence**, update the counts below, and move **Current checkpoint** to the next exact table key. This keeps the file usable if work stops mid-rollout. No row has been newly accepted as `Done` in this tracker yet.

## Status key

- **Picker Yes** means a stable table key is paired with the shared column picker in source, or supplied to a picker-enabled macro. It does not prove browser behavior or the five-column default for every rendered variant.
- **Verified** means the branch's owner source and [cutover notes](TABLE_STANDARDIZATION.md) show server search/filter/sort and a bounded canonical page. **Partial** means a known query-cost, cap, or control gap remains. **Review** means the owning route and query still need an audit. **Preview** is an intentionally limited activity view.

## Coverage

| UI record grids | Picker wired | Progress |
| --- | --- | --- |
| 395 source occurrences | 395 source checks pass | 46 implemented pending validation; 0 known source gaps; 348 not assessed; 1 preview pending validation; 0 newly accepted Done |

The unassessed query/control work is material. This inventory does **not** declare all UI tables standardized. Detail-page record grids are included; small fixed tables may be signed off without full list controls only after their bound is confirmed.

## Known partial work

| Surface | Gap |
| --- | --- |
| OpenVPN connections | Source cutover implemented; four migrated database tests cover backfill, downgrade, concurrency, replay and atomic rollback. Authenticated route acceptance pending. |
| Customer billing ledger | Bounded SQL page implemented; 13 migrated PostgreSQL parity cases pass in the qualified lane. Authenticated HTMX acceptance pending. |
| PON interfaces | Normalized SQL identity/count/page source cutover implemented; 14 migrated PostgreSQL cases pass. Browser and production latency acceptance remain pending. |
| Other partial grids | OLT fleet and System Users now select SQL pages before enrichment; three OLT and one mixed user directory migrated PostgreSQL cases pass. Browser and production latency acceptance remain pending. WireGuard peers, router health, and both ONT fleet views now have source cutovers pending database/route validation. |

### Remaining known-gap work, in order (source implementation complete)

| Step | Table key | Source change still needed | Acceptance evidence |
| --- | --- | --- | --- |
| Source gaps | None remaining | Validate the five implemented cutovers in their original order. | See each row and the [validation record](TABLE_GAP_VALIDATION.md); no new Done claims. |

The local Poetry environment lacks the pinned private packages. Qualified CI installed Kernel and passed 35 migrated PostgreSQL cases using exact Starter UI source. Complete published-package and authenticated route checks before changing any row to `Done`. Continue on `feat/table-standardization` in draft PR #3980; the published branch includes this tracker.

## UI record-grid checklist

### Admin · Alerts (1)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/alerts/index.html:54`](../templates/admin/alerts/index.html#L54) (`list_table` call) | `sub-admin-alerts-index-1` | Yes | Verified | [`app/web/admin/alerts.py`](../app/web/admin/alerts.py) | Implemented; validate | First shared-macro consumer; two focused render checks pass. Browser route check remains. |

### Admin · Automation (1)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/automation/run_history.html:33`](../templates/admin/automation/run_history.html#L33) | `sub-admin-automation-run-history-1` | Yes | Review | [`app/web/admin/automation_center.py`](../app/web/admin/automation_center.py) | Not assessed | — |

### Admin · Billing (44)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/billing/_account_statement.html:68`](../templates/admin/billing/_account_statement.html#L68) | `sub-admin-billing-account-statement-1` | Yes | Review | [`app/web/admin/billing_accounts.py`](../app/web/admin/billing_accounts.py) | Not assessed | — |
| [`templates/admin/billing/_invoice_batch_history_table.html:4`](../templates/admin/billing/_invoice_batch_history_table.html#L4) | `sub-admin-billing-invoice-batch-history-table-1` | Yes | Review | [`app/web/admin/billing_invoice_batch.py`](../app/web/admin/billing_invoice_batch.py) | Not assessed | — |
| [`templates/admin/billing/_invoices_table.html:32`](../templates/admin/billing/_invoices_table.html#L32) | `sub-admin-billing-invoices-table-1` | Yes | Verified | [`app/web/admin/billing_invoices.py`](../app/web/admin/billing_invoices.py) | Implemented; validate | — |
| [`templates/admin/billing/_subledger_opening_panel.html:85`](../templates/admin/billing/_subledger_opening_panel.html#L85) | `sub-admin-billing-subledger-opening-panel-1` | Yes | Review | [`app/web/admin/billing_accounts.py`](../app/web/admin/billing_accounts.py) | Not assessed | — |
| [`templates/admin/billing/account_detail.html:185`](../templates/admin/billing/account_detail.html#L185) | `sub-admin-billing-account-detail-1` | Yes | Review | [`app/web/admin/billing_accounts.py`](../app/web/admin/billing_accounts.py) | Not assessed | — |
| [`templates/admin/billing/accounts.html:108`](../templates/admin/billing/accounts.html#L108) | `sub-admin-billing-accounts-1` | Yes | Review | [`app/web/admin/billing_accounts.py`](../app/web/admin/billing_accounts.py) | Not assessed | — |
| [`templates/admin/billing/ar_aging.html:217`](../templates/admin/billing/ar_aging.html#L217) | `sub-admin-billing-ar-aging-1` | Yes | Review | [`app/web/admin/billing_reporting.py`](../app/web/admin/billing_reporting.py) | Not assessed | — |
| [`templates/admin/billing/cache.html:45`](../templates/admin/billing/cache.html#L45) | `sub-admin-billing-cache-1` | Yes | Review | [`app/web/admin/billing_invoices.py`](../app/web/admin/billing_invoices.py) | Not assessed | — |
| [`templates/admin/billing/collection_accounts.html:121`](../templates/admin/billing/collection_accounts.html#L121) | `sub-admin-billing-collection-accounts-1` | Yes | Verified | [`app/web/admin/billing_collection_accounts.py`](../app/web/admin/billing_collection_accounts.py) | Implemented; validate | — |
| [`templates/admin/billing/consolidated/detail.html:80`](../templates/admin/billing/consolidated/detail.html#L80) | `sub-admin-billing-consolidated-detail-1` | Yes | Review | [`app/web/admin/billing_consolidated.py`](../app/web/admin/billing_consolidated.py) | Not assessed | — |
| [`templates/admin/billing/consolidated/detail.html:120`](../templates/admin/billing/consolidated/detail.html#L120) | `sub-admin-billing-consolidated-detail-2` | Yes | Review | [`app/web/admin/billing_consolidated.py`](../app/web/admin/billing_consolidated.py) | Not assessed | — |
| [`templates/admin/billing/consolidated/index.html:35`](../templates/admin/billing/consolidated/index.html#L35) | `sub-admin-billing-consolidated-index-1` | Yes | Review | [`app/web/admin/billing_consolidated.py`](../app/web/admin/billing_consolidated.py) | Not assessed | — |
| [`templates/admin/billing/consolidated/payment_confirm.html:44`](../templates/admin/billing/consolidated/payment_confirm.html#L44) | `sub-admin-billing-consolidated-payment-confirm-1` | Yes | Review | [`app/web/admin/billing_consolidated.py`](../app/web/admin/billing_consolidated.py) | Not assessed | — |
| [`templates/admin/billing/credits.html:108`](../templates/admin/billing/credits.html#L108) | `sub-admin-billing-credits-1` | Yes | Review | [`app/web/admin/billing_credits.py`](../app/web/admin/billing_credits.py) | Not assessed | — |
| [`templates/admin/billing/documents.html:38`](../templates/admin/billing/documents.html#L38) | `sub-admin-billing-documents-1` | Yes | Review | [`app/web/admin/billing_invoices.py`](../app/web/admin/billing_invoices.py) | Not assessed | — |
| [`templates/admin/billing/dunning.html:128`](../templates/admin/billing/dunning.html#L128) | `sub-admin-billing-dunning-1` | Yes | Review | [`app/web/admin/billing_dunning.py`](../app/web/admin/billing_dunning.py) | Not assessed | — |
| [`templates/admin/billing/dunning_bulk_confirm.html:43`](../templates/admin/billing/dunning_bulk_confirm.html#L43) | `sub-admin-billing-dunning-bulk-confirm-1` | Yes | Review | [`app/web/admin/billing_dunning.py`](../app/web/admin/billing_dunning.py) | Not assessed | — |
| [`templates/admin/billing/dunning_detail.html:105`](../templates/admin/billing/dunning_detail.html#L105) | `sub-admin-billing-dunning-detail-1` | Yes | Review | [`app/web/admin/billing_dunning.py`](../app/web/admin/billing_dunning.py) | Not assessed | — |
| [`templates/admin/billing/health.html:148`](../templates/admin/billing/health.html#L148) | `sub-admin-billing-health-1` | Yes | Review | [`app/web/admin/billing_reporting.py`](../app/web/admin/billing_reporting.py) | Not assessed | — |
| [`templates/admin/billing/index.html:233`](../templates/admin/billing/index.html#L233) | `sub-admin-billing-index-1` | Yes | Review | [`app/web/admin/billing_invoices.py`](../app/web/admin/billing_invoices.py) | Not assessed | — |
| [`templates/admin/billing/invoice_batch.html:101`](../templates/admin/billing/invoice_batch.html#L101) | `sub-admin-billing-invoice-batch-1` | Yes | Review | [`app/web/admin/billing_invoice_batch.py`](../app/web/admin/billing_invoice_batch.py) | Not assessed | — |
| [`templates/admin/billing/invoice_bulk_review.html:28`](../templates/admin/billing/invoice_bulk_review.html#L28) | `sub-admin-billing-invoice-bulk-review-1` | Yes | Review | [`app/web/admin/billing_invoice_bulk.py`](../app/web/admin/billing_invoice_bulk.py) | Not assessed | — |
| [`templates/admin/billing/invoice_detail.html:322`](../templates/admin/billing/invoice_detail.html#L322) | `sub-admin-billing-invoice-detail-1` | Yes | Review | [`app/web/admin/billing_invoice_actions.py`](../app/web/admin/billing_invoice_actions.py) | Not assessed | — |
| [`templates/admin/billing/ledger.html:128`](../templates/admin/billing/ledger.html#L128) (`list_table` call) | `sub-admin-billing-ledger-1` | Yes | Verified | [`app/web/admin/billing_reporting.py`](../app/web/admin/billing_reporting.py) | Implemented; validate | Native entries and post-cutover invoices now share an exact SQL count and ordered ID page; only displayed entities are hydrated. Full-cohort currency aggregates stay separate. Shared filter, sort, picker, and pager wired; cross-source page regression added but database/route execution awaits `dotmac_kernel`. |
| [`templates/admin/billing/payment_arrangement_detail.html:76`](../templates/admin/billing/payment_arrangement_detail.html#L76) | `sub-admin-billing-payment-arrangement-detail-1` | Yes | Review | [`app/web/admin/billing_arrangements.py`](../app/web/admin/billing_arrangements.py) | Not assessed | — |
| [`templates/admin/billing/payment_arrangements.html:87`](../templates/admin/billing/payment_arrangements.html#L87) | `sub-admin-billing-payment-arrangements-1` | Yes | Review | [`app/web/admin/billing_arrangements.py`](../app/web/admin/billing_arrangements.py) | Not assessed | — |
| [`templates/admin/billing/payment_channel_accounts.html:78`](../templates/admin/billing/payment_channel_accounts.html#L78) | `sub-admin-billing-payment-channel-accounts-1` | Yes | Review | [`app/web/admin/billing_channels.py`](../app/web/admin/billing_channels.py) | Not assessed | — |
| [`templates/admin/billing/payment_channels.html:87`](../templates/admin/billing/payment_channels.html#L87) | `sub-admin-billing-payment-channels-1` | Yes | Review | [`app/web/admin/billing_channels.py`](../app/web/admin/billing_channels.py) | Not assessed | — |
| [`templates/admin/billing/payment_detail.html:108`](../templates/admin/billing/payment_detail.html#L108) | `sub-admin-billing-payment-detail-1` | Yes | Review | [`app/web/admin/billing_payments.py`](../app/web/admin/billing_payments.py) | Not assessed | — |
| [`templates/admin/billing/payment_detail.html:146`](../templates/admin/billing/payment_detail.html#L146) | `sub-admin-billing-payment-detail-2` | Yes | Review | [`app/web/admin/billing_payments.py`](../app/web/admin/billing_payments.py) | Not assessed | — |
| [`templates/admin/billing/payment_import.html:133`](../templates/admin/billing/payment_import.html#L133) | `sub-admin-billing-payment-import-1` | Yes | Review | [`app/web/admin/billing_payments.py`](../app/web/admin/billing_payments.py) | Not assessed | — |
| [`templates/admin/billing/payment_import.html:246`](../templates/admin/billing/payment_import.html#L246) | `sub-admin-billing-payment-import-2` | Yes | Review | [`app/web/admin/billing_payments.py`](../app/web/admin/billing_payments.py) | Not assessed | — |
| [`templates/admin/billing/payment_proofs.html:78`](../templates/admin/billing/payment_proofs.html#L78) | `sub-admin-billing-payment-proofs-1` | Yes | Review | [`app/web/admin/billing_payment_proofs.py`](../app/web/admin/billing_payment_proofs.py) | Not assessed | — |
| [`templates/admin/billing/payment_reconciliation.html:82`](../templates/admin/billing/payment_reconciliation.html#L82) | `sub-admin-billing-payment-reconciliation-1` | Yes | Review | [`app/web/admin/billing_payments.py`](../app/web/admin/billing_payments.py) | Not assessed | — |
| [`templates/admin/billing/payment_reconciliation.html:111`](../templates/admin/billing/payment_reconciliation.html#L111) | `sub-admin-billing-payment-reconciliation-2` | Yes | Review | [`app/web/admin/billing_payments.py`](../app/web/admin/billing_payments.py) | Not assessed | — |
| [`templates/admin/billing/payment_refund_confirm.html:45`](../templates/admin/billing/payment_refund_confirm.html#L45) | `sub-admin-billing-payment-refund-confirm-1` | Yes | Review | [`app/web/admin/billing_payments.py`](../app/web/admin/billing_payments.py) | Not assessed | — |
| [`templates/admin/billing/payment_reversal_confirm.html:45`](../templates/admin/billing/payment_reversal_confirm.html#L45) | `sub-admin-billing-payment-reversal-confirm-1` | Yes | Review | [`app/web/admin/billing_payments.py`](../app/web/admin/billing_payments.py) | Not assessed | — |
| [`templates/admin/billing/payments.html:200`](../templates/admin/billing/payments.html#L200) | `sub-admin-billing-payments-1` | Yes | Verified | [`app/web/admin/billing_payments.py`](../app/web/admin/billing_payments.py) | Implemented; validate | — |
| [`templates/admin/billing/prepaid_billing_calendar_reconciliation.html:54`](../templates/admin/billing/prepaid_billing_calendar_reconciliation.html#L54) | `sub-admin-billing-prepaid-billing-calendar-reconciliation-1` | Yes | Review | [`app/web/admin/billing_calendar_reconciliation.py`](../app/web/admin/billing_calendar_reconciliation.py) | Not assessed | — |
| [`templates/admin/billing/service_extension_detail.html:59`](../templates/admin/billing/service_extension_detail.html#L59) | `sub-admin-billing-service-extension-detail-1` | Yes | Review | [`app/web/admin/billing_extensions.py`](../app/web/admin/billing_extensions.py) | Not assessed | — |
| [`templates/admin/billing/service_extension_detail.html:157`](../templates/admin/billing/service_extension_detail.html#L157) | `sub-admin-billing-service-extension-detail-2` | Yes | Review | [`app/web/admin/billing_extensions.py`](../app/web/admin/billing_extensions.py) | Not assessed | — |
| [`templates/admin/billing/service_extensions.html:33`](../templates/admin/billing/service_extensions.html#L33) | `sub-admin-billing-service-extensions-1` | Yes | Review | [`app/web/admin/billing_extensions.py`](../app/web/admin/billing_extensions.py) | Not assessed | — |
| [`templates/admin/billing/tax_accounting.html:39`](../templates/admin/billing/tax_accounting.html#L39) | `sub-admin-billing-tax-accounting-1` | Yes | Review | [`app/web/admin/billing_reporting.py`](../app/web/admin/billing_reporting.py) | Not assessed | — |
| [`templates/admin/billing/tax_rates.html:69`](../templates/admin/billing/tax_rates.html#L69) | `sub-admin-billing-tax-rates-1` | Yes | Review | [`app/web/admin/billing_reporting.py`](../app/web/admin/billing_reporting.py) | Not assessed | — |

### Admin · Catalog (19)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/catalog/_fup_sections.html:121`](../templates/admin/catalog/_fup_sections.html#L121) | `sub-admin-catalog-fup-sections-1` | Yes | Review | [`app/web/admin/catalog.py`](../app/web/admin/catalog.py) | Not assessed | — |
| [`templates/admin/catalog/_grid.html:35`](../templates/admin/catalog/_grid.html#L35) (data_grid call) | `catalog-grid` | Yes | Review | [`app/web/admin/catalog.py`](../app/web/admin/catalog.py) | Not assessed | — |
| [`templates/admin/catalog/bulk_tariff_change.html:186`](../templates/admin/catalog/bulk_tariff_change.html#L186) | `sub-admin-catalog-bulk-tariff-change-1` | Yes | Review | [`app/web/admin/catalog.py`](../app/web/admin/catalog.py) | Not assessed | — |
| [`templates/admin/catalog/settings/add_ons.html:47`](../templates/admin/catalog/settings/add_ons.html#L47) | `sub-admin-catalog-settings-add-ons-1` | Yes | Review | [`app/web/admin/catalog_settings.py`](../app/web/admin/catalog_settings.py) | Not assessed | — |
| [`templates/admin/catalog/settings/catalogues.html:36`](../templates/admin/catalog/settings/catalogues.html#L36) | `sub-admin-catalog-settings-catalogues-1` | Yes | Review | [`app/web/admin/catalog_settings.py`](../app/web/admin/catalog_settings.py) | Not assessed | — |
| [`templates/admin/catalog/settings/policy_sets.html:40`](../templates/admin/catalog/settings/policy_sets.html#L40) | `sub-admin-catalog-settings-policy-sets-1` | Yes | Review | [`app/web/admin/catalog_settings.py`](../app/web/admin/catalog_settings.py) | Not assessed | — |
| [`templates/admin/catalog/settings/region_zones.html:79`](../templates/admin/catalog/settings/region_zones.html#L79) | `sub-admin-catalog-settings-region-zones-1` | Yes | Review | [`app/web/admin/catalog_settings.py`](../app/web/admin/catalog_settings.py) | Not assessed | — |
| [`templates/admin/catalog/settings/sla_profiles.html:47`](../templates/admin/catalog/settings/sla_profiles.html#L47) | `sub-admin-catalog-settings-sla-profiles-1` | Yes | Review | [`app/web/admin/catalog_settings.py`](../app/web/admin/catalog_settings.py) | Not assessed | — |
| [`templates/admin/catalog/settings/usage_allowances.html:50`](../templates/admin/catalog/settings/usage_allowances.html#L50) | `sub-admin-catalog-settings-usage-allowances-1` | Yes | Review | [`app/web/admin/catalog_settings.py`](../app/web/admin/catalog_settings.py) | Not assessed | — |
| [`templates/admin/catalog/subscription_detail.html:722`](../templates/admin/catalog/subscription_detail.html#L722) | `sub-admin-catalog-subscription-detail-1` | Yes | Review | [`app/web/admin/catalog.py`](../app/web/admin/catalog.py) | Not assessed | — |
| [`templates/admin/catalog/subscription_detail.html:928`](../templates/admin/catalog/subscription_detail.html#L928) | `sub-admin-catalog-subscription-detail-2` | Yes | Review | [`app/web/admin/catalog.py`](../app/web/admin/catalog.py) | Not assessed | — |
| [`templates/admin/catalog/subscription_form.html:252`](../templates/admin/catalog/subscription_form.html#L252) | `sub-admin-catalog-subscription-form-1` | Yes | Review | [`app/web/admin/catalog.py`](../app/web/admin/catalog.py) | Not assessed | — |
| [`templates/admin/catalog/subscriptions.html:86`](../templates/admin/catalog/subscriptions.html#L86) | `sub-admin-catalog-subscriptions-1` | Yes | Review | [`app/web/admin/catalog.py`](../app/web/admin/catalog.py) | Not assessed | — |
| [`templates/admin/catalog/subscriptions.html:250`](../templates/admin/catalog/subscriptions.html#L250) | `sub-admin-catalog-subscriptions-2` | Yes | Review | [`app/web/admin/catalog.py`](../app/web/admin/catalog.py) | Not assessed | — |
| [`templates/admin/catalog/subscriptions.html:282`](../templates/admin/catalog/subscriptions.html#L282) | `sub-admin-catalog-subscriptions-3` | Yes | Review | [`app/web/admin/catalog.py`](../app/web/admin/catalog.py) | Not assessed | — |
| [`templates/admin/catalog/usage/charges.html:49`](../templates/admin/catalog/usage/charges.html#L49) | `sub-admin-catalog-usage-charges-1` | Yes | Review | [`app/web/admin/usage.py`](../app/web/admin/usage.py) | Not assessed | — |
| [`templates/admin/catalog/usage/rating.html:70`](../templates/admin/catalog/usage/rating.html#L70) | `sub-admin-catalog-usage-rating-1` | Yes | Review | [`app/web/admin/usage.py`](../app/web/admin/usage.py) | Not assessed | — |
| [`templates/admin/catalog/usage/rating_detail.html:143`](../templates/admin/catalog/usage/rating_detail.html#L143) | `sub-admin-catalog-usage-rating-detail-1` | Yes | Review | [`app/web/admin/usage.py`](../app/web/admin/usage.py) | Not assessed | — |
| [`templates/admin/catalog/usage/records.html:35`](../templates/admin/catalog/usage/records.html#L35) | `sub-admin-catalog-usage-records-1` | Yes | Review | [`app/web/admin/usage.py`](../app/web/admin/usage.py) | Not assessed | — |

### Admin · Custom Fields (1)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/custom_fields/index.html:59`](../templates/admin/custom_fields/index.html#L59) | `sub-admin-custom-fields-index-1` | Yes | Review | [`app/web/admin/custom_fields.py`](../app/web/admin/custom_fields.py) | Not assessed | — |

### Admin · Customer Regions (1)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/customer_regions/index.html:17`](../templates/admin/customer_regions/index.html#L17) | `sub-admin-customer-regions-index-1` | Yes | Review | [`app/web/admin/customer_regions.py`](../app/web/admin/customer_regions.py) | Not assessed | — |

### Admin · Customers (6)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/customers/_billing_ledger.html:44`](../templates/admin/customers/_billing_ledger.html#L44) | `sub-admin-customers-billing-ledger-1` | Yes | Verified | [`app/web/admin/customers.py`](../app/web/admin/customers.py) | Implemented; validate | Two scalar SQL reads; shared native cohorts and opening correction, full currency totals and window running balances before ten-row LIMIT. Two architecture guards and 13 qualified migrated PostgreSQL comparisons pass; browser acceptance pending. See [design](designs/CUSTOMER_FINANCIAL_EVENT_PAGING.md). |
| [`templates/admin/customers/_billing_table.html:29`](../templates/admin/customers/_billing_table.html#L29) | `{{ table_id }}` | Yes | Verified | [`app/web/admin/customers.py`](../app/web/admin/customers.py) | Implemented; validate | Invoice and payment tab variants; lazy 10-row page. |
| [`templates/admin/customers/_table.html:100`](../templates/admin/customers/_table.html#L100) | `sub-admin-customers-table-1` | Yes | Verified | [`app/web/admin/customers.py`](../app/web/admin/customers.py) | Implemented; validate | — |
| [`templates/admin/customers/availability.html:59`](../templates/admin/customers/availability.html#L59) | `sub-admin-customers-availability-1` | Yes | Review | [`app/web/admin/customers.py`](../app/web/admin/customers.py) | Not assessed | — |
| [`templates/admin/customers/availability.html:89`](../templates/admin/customers/availability.html#L89) | `sub-admin-customers-availability-2` | Yes | Review | [`app/web/admin/customers.py`](../app/web/admin/customers.py) | Not assessed | — |
| [`templates/admin/customers/detail.html:1105`](../templates/admin/customers/detail.html#L1105) | `sub-admin-customers-detail-2` | Yes | Review | [`app/web/admin/customers.py`](../app/web/admin/customers.py) | Not assessed | — |

### Admin · Dispatch (1)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/dispatch/work_orders.html:96`](../templates/admin/dispatch/work_orders.html#L96) | `sub-admin-dispatch-work-orders-1` | Yes | Review | [`app/web/admin/dispatch_work_orders.py`](../app/web/admin/dispatch_work_orders.py) | Not assessed | — |

### Admin · Drift (1)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/drift/index.html:101`](../templates/admin/drift/index.html#L101) | `sub-admin-drift-index-1` | Yes | Verified | [`app/web/admin/drift.py`](../app/web/admin/drift.py) | Implemented; validate | — |

### Admin · Gis (1)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/gis/index.html:320`](../templates/admin/gis/index.html#L320) | `sub-admin-gis-index-1` | Yes | Verified | [`app/web/admin/gis.py`](../app/web/admin/gis.py) | Implemented; validate | — |

### Admin · Inbox (7)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/inbox/email_routes.html:734`](../templates/admin/inbox/email_routes.html#L734) | `sub-admin-inbox-email-routes-1` | Yes | Review | [`app/web/admin/inbox.py`](../app/web/admin/inbox.py) | Not assessed | — |
| [`templates/admin/inbox/email_routes.html:805`](../templates/admin/inbox/email_routes.html#L805) | `sub-admin-inbox-email-routes-2` | Yes | Review | [`app/web/admin/inbox.py`](../app/web/admin/inbox.py) | Not assessed | — |
| [`templates/admin/inbox/email_routes.html:885`](../templates/admin/inbox/email_routes.html#L885) | `sub-admin-inbox-email-routes-3` | Yes | Review | [`app/web/admin/inbox.py`](../app/web/admin/inbox.py) | Not assessed | — |
| [`templates/admin/inbox/outbox_failures.html:41`](../templates/admin/inbox/outbox_failures.html#L41) | `sub-admin-inbox-outbox-failures-1` | Yes | Review | [`app/web/admin/inbox.py`](../app/web/admin/inbox.py) | Not assessed | — |
| [`templates/admin/inbox/partials/ai_testing.html:22`](../templates/admin/inbox/partials/ai_testing.html#L22) | `sub-admin-inbox-partials-ai-testing-1` | Yes | Review | [`app/web/admin/inbox.py`](../app/web/admin/inbox.py) | Not assessed | — |
| [`templates/admin/inbox/partials/ai_testing.html:38`](../templates/admin/inbox/partials/ai_testing.html#L38) | `sub-admin-inbox-partials-ai-testing-2` | Yes | Review | [`app/web/admin/inbox.py`](../app/web/admin/inbox.py) | Not assessed | — |
| [`templates/admin/inbox/partials/ai_testing.html:66`](../templates/admin/inbox/partials/ai_testing.html#L66) | `sub-admin-inbox-partials-ai-testing-3` | Yes | Review | [`app/web/admin/inbox.py`](../app/web/admin/inbox.py) | Not assessed | — |

### Admin · Integrations (14)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/integrations/connectors/index.html:51`](../templates/admin/integrations/connectors/index.html#L51) | `sub-admin-integrations-connectors-index-1` | Yes | Verified | [`app/web/admin/integrations.py`](../app/web/admin/integrations.py) | Implemented; validate | — |
| [`templates/admin/integrations/erp_material_catalog.html:11`](../templates/admin/integrations/erp_material_catalog.html#L11) | `sub-admin-integrations-erp-material-catalog-1` | Yes | Review | [`app/web/admin/integrations.py`](../app/web/admin/integrations.py) | Not assessed | — |
| [`templates/admin/integrations/installed.html:77`](../templates/admin/integrations/installed.html#L77) | `sub-admin-integrations-installed-1` | Yes | Verified | [`app/web/admin/integrations.py`](../app/web/admin/integrations.py) | Implemented; validate | — |
| [`templates/admin/integrations/installed.html:136`](../templates/admin/integrations/installed.html#L136) | `sub-admin-integrations-installed-2` | Yes | Preview | [`app/web/admin/integrations.py`](../app/web/admin/integrations.py) | Preview; validate | Latest 50 activity events; intentionally a preview. |
| [`templates/admin/integrations/jobs/detail.html:97`](../templates/admin/integrations/jobs/detail.html#L97) | `sub-admin-integrations-jobs-detail-1` | Yes | Review | [`app/web/admin/integrations.py`](../app/web/admin/integrations.py) | Not assessed | — |
| [`templates/admin/integrations/jobs/index.html:59`](../templates/admin/integrations/jobs/index.html#L59) | `sub-admin-integrations-jobs-index-1` | Yes | Verified | [`app/web/admin/integrations.py`](../app/web/admin/integrations.py) | Implemented; validate | — |
| [`templates/admin/integrations/payment_gateways/config.html:118`](../templates/admin/integrations/payment_gateways/config.html#L118) | `sub-admin-integrations-payment-gateways-config-1` | Yes | Review | [`app/web/admin/integrations.py`](../app/web/admin/integrations.py) | Not assessed | — |
| [`templates/admin/integrations/runtime.html:46`](../templates/admin/integrations/runtime.html#L46) | `sub-admin-integrations-runtime-1` | Yes | Review | [`app/web/admin/integrations.py`](../app/web/admin/integrations.py) | Not assessed | — |
| [`templates/admin/integrations/syncs/detail.html:153`](../templates/admin/integrations/syncs/detail.html#L153) | `sub-admin-integrations-syncs-detail-1` | Yes | Review | [`app/web/admin/integrations.py`](../app/web/admin/integrations.py) | Not assessed | — |
| [`templates/admin/integrations/syncs/detail.html:202`](../templates/admin/integrations/syncs/detail.html#L202) | `sub-admin-integrations-syncs-detail-2` | Yes | Review | [`app/web/admin/integrations.py`](../app/web/admin/integrations.py) | Not assessed | — |
| [`templates/admin/integrations/syncs/index.html:46`](../templates/admin/integrations/syncs/index.html#L46) | `sub-admin-integrations-syncs-index-1` | Yes | Verified | [`app/web/admin/integrations.py`](../app/web/admin/integrations.py) | Implemented; validate | — |
| [`templates/admin/integrations/targets/index.html:58`](../templates/admin/integrations/targets/index.html#L58) | `sub-admin-integrations-targets-index-1` | Yes | Verified | [`app/web/admin/integrations.py`](../app/web/admin/integrations.py) | Implemented; validate | — |
| [`templates/admin/integrations/webhooks/detail.html:175`](../templates/admin/integrations/webhooks/detail.html#L175) | `sub-admin-integrations-webhooks-detail-1` | Yes | Review | [`app/web/admin/integrations.py`](../app/web/admin/integrations.py) | Not assessed | — |
| [`templates/admin/integrations/webhooks/index.html:49`](../templates/admin/integrations/webhooks/index.html#L49) | `sub-admin-integrations-webhooks-index-1` | Yes | Verified | [`app/web/admin/integrations.py`](../app/web/admin/integrations.py) | Implemented; validate | — |

### Admin · Material Requests (2)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/material_requests/detail.html:12`](../templates/admin/material_requests/detail.html#L12) | `sub-admin-material-requests-detail-1` | Yes | Review | [`app/web/admin/material_requests.py`](../app/web/admin/material_requests.py) | Not assessed | — |
| [`templates/admin/material_requests/index.html:17`](../templates/admin/material_requests/index.html#L17) | `sub-admin-material-requests-index-1` | Yes | Review | [`app/web/admin/material_requests.py`](../app/web/admin/material_requests.py) | Not assessed | — |

### Admin · Network (153)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/network/_detected_outages_connectivity.html:106`](../templates/admin/network/_detected_outages_connectivity.html#L106) | `sub-admin-network-detected-outages-connectivity-1` | Yes | Review | [`app/web/admin/network_monitoring.py`](../app/web/admin/network_monitoring.py) | Not assessed | — |
| [`templates/admin/network/_detected_outages_detail.html:26`](../templates/admin/network/_detected_outages_detail.html#L26) | `sub-admin-network-detected-outages-detail-1` | Yes | Review | [`app/web/admin/network_monitoring.py`](../app/web/admin/network_monitoring.py) | Not assessed | — |
| [`templates/admin/network/_detected_outages_live.html:53`](../templates/admin/network/_detected_outages_live.html#L53) | `sub-admin-network-detected-outages-live-1` | Yes | Review | [`app/web/admin/network_monitoring.py`](../app/web/admin/network_monitoring.py) | Not assessed | — |
| [`templates/admin/network/_detected_outages_live.html:95`](../templates/admin/network/_detected_outages_live.html#L95) | `sub-admin-network-detected-outages-live-2` | Yes | Review | [`app/web/admin/network_monitoring.py`](../app/web/admin/network_monitoring.py) | Not assessed | — |
| [`templates/admin/network/_outage_reachability.html:8`](../templates/admin/network/_outage_reachability.html#L8) | `sub-admin-network-outage-reachability-1` | Yes | Review | [`app/web/admin/network_monitoring.py`](../app/web/admin/network_monitoring.py) | Not assessed | — |
| [`templates/admin/network/access/index.html:68`](../templates/admin/network/access/index.html#L68) | `sub-admin-network-access-index-1` | Yes | Verified | [`app/web/admin/network_radius.py`](../app/web/admin/network_radius.py) | Implemented; validate | — |
| [`templates/admin/network/authorization-presets/index.html:77`](../templates/admin/network/authorization-presets/index.html#L77) (data_grid call) | `authorization-presets-grid` | Yes | Review | [`app/web/admin/network_authorization_presets.py`](../app/web/admin/network_authorization_presets.py) | Not assessed | — |
| [`templates/admin/network/backups/index.html:83`](../templates/admin/network/backups/index.html#L83) | `sub-admin-network-backups-index-1` | Yes | Review | [`app/web/admin/network_core_devices.py`](../app/web/admin/network_core_devices.py) | Not assessed | — |
| [`templates/admin/network/cabinet_notice.html:98`](../templates/admin/network/cabinet_notice.html#L98) | `sub-admin-network-cabinet-notice-1` | Yes | Review | [`app/web/admin/network_monitoring.py`](../app/web/admin/network_monitoring.py) | Not assessed | — |
| [`templates/admin/network/core-devices/_interfaces_card.html:52`](../templates/admin/network/core-devices/_interfaces_card.html#L52) | `sub-admin-network-core-devices-interfaces-card-1` | Yes | Review | [`app/web/admin/network_core_devices.py`](../app/web/admin/network_core_devices.py) | Not assessed | — |
| [`templates/admin/network/core-devices/backups.html:101`](../templates/admin/network/core-devices/backups.html#L101) | `sub-admin-network-core-devices-backups-1` | Yes | Review | [`app/web/admin/network_core_devices.py`](../app/web/admin/network_core_devices.py) | Not assessed | — |
| [`templates/admin/network/core-devices/graphs.html:139`](../templates/admin/network/core-devices/graphs.html#L139) | `sub-admin-network-core-devices-graphs-1` | Yes | Review | [`app/web/admin/network_core_devices.py`](../app/web/admin/network_core_devices.py) | Not assessed | — |
| [`templates/admin/network/core-devices/index.html:131`](../templates/admin/network/core-devices/index.html#L131) | `sub-admin-network-core-devices-index-1` | Yes | Review | [`app/web/admin/network_core_devices.py`](../app/web/admin/network_core_devices.py) | Not assessed | — |
| [`templates/admin/network/cpes/_tr069_partial.html:157`](../templates/admin/network/cpes/_tr069_partial.html#L157) | `sub-admin-network-cpes-tr069-partial-1` | Yes | Review | [`app/web/admin/network_cpes.py`](../app/web/admin/network_cpes.py) | Not assessed | — |
| [`templates/admin/network/cpes/_tr069_partial.html:235`](../templates/admin/network/cpes/_tr069_partial.html#L235) | `sub-admin-network-cpes-tr069-partial-2` | Yes | Review | [`app/web/admin/network_cpes.py`](../app/web/admin/network_cpes.py) | Not assessed | — |
| [`templates/admin/network/cpes/detail.html:202`](../templates/admin/network/cpes/detail.html#L202) | `sub-admin-network-cpes-detail-1` | Yes | Review | [`app/web/admin/network_cpes.py`](../app/web/admin/network_cpes.py) | Not assessed | — |
| [`templates/admin/network/cpes/index.html:86`](../templates/admin/network/cpes/index.html#L86) | `sub-admin-network-cpes-index-1` | Yes | Verified | [`app/web/admin/network_cpes.py`](../app/web/admin/network_cpes.py) | Implemented; validate | — |
| [`templates/admin/network/detected_outages.html:22`](../templates/admin/network/detected_outages.html#L22) | `sub-admin-network-detected-outages-1` | Yes | Review | [`app/web/admin/network_monitoring.py`](../app/web/admin/network_monitoring.py) | Not assessed | — |
| [`templates/admin/network/detected_outages_notify.html:62`](../templates/admin/network/detected_outages_notify.html#L62) | `sub-admin-network-detected-outages-notify-1` | Yes | Review | [`app/web/admin/network_monitoring.py`](../app/web/admin/network_monitoring.py) | Not assessed | — |
| [`templates/admin/network/detected_outages_notify.html:86`](../templates/admin/network/detected_outages_notify.html#L86) | `sub-admin-network-detected-outages-notify-2` | Yes | Review | [`app/web/admin/network_monitoring.py`](../app/web/admin/network_monitoring.py) | Not assessed | — |
| [`templates/admin/network/detected_outages_notify.html:126`](../templates/admin/network/detected_outages_notify.html#L126) | `sub-admin-network-detected-outages-notify-3` | Yes | Review | [`app/web/admin/network_monitoring.py`](../app/web/admin/network_monitoring.py) | Not assessed | — |
| [`templates/admin/network/device-groups/detail.html:167`](../templates/admin/network/device-groups/detail.html#L167) | `sub-admin-network-device-groups-detail-1` | Yes | Review | [`app/web/admin/network_device_groups.py`](../app/web/admin/network_device_groups.py) | Not assessed | — |
| [`templates/admin/network/device-groups/index.html:62`](../templates/admin/network/device-groups/index.html#L62) | `sub-admin-network-device-groups-index-1` | Yes | Verified | [`app/web/admin/network_device_groups.py`](../app/web/admin/network_device_groups.py) | Implemented; validate | — |
| [`templates/admin/network/device_status_worklist.html:55`](../templates/admin/network/device_status_worklist.html#L55) | `sub-admin-network-device-status-worklist-1` | Yes | Review | [`app/web/admin/network_monitoring.py`](../app/web/admin/network_monitoring.py) | Not assessed | — |
| [`templates/admin/network/devices/_table_content.html:4`](../templates/admin/network/devices/_table_content.html#L4) | `sub-admin-network-devices-table-content-1` | Yes | Review | [`app/web/admin/network.py`](../app/web/admin/network.py) | Not assessed | — |
| [`templates/admin/network/dns_threats/index.html:110`](../templates/admin/network/dns_threats/index.html#L110) | `sub-admin-network-dns-threats-index-1` | Yes | Verified | [`app/web/admin/network_dns_threats.py`](../app/web/admin/network_dns_threats.py) | Implemented; validate | — |
| [`templates/admin/network/explorer/coverage.html:88`](../templates/admin/network/explorer/coverage.html#L88) | `sub-admin-network-explorer-coverage-1` | Yes | Review | [`app/web/admin/network_explorer.py`](../app/web/admin/network_explorer.py) | Not assessed | — |
| [`templates/admin/network/fiber-plant/_ledger.html:27`](../templates/admin/network/fiber-plant/_ledger.html#L27) (`list_table` call) | `sub-admin-network-fiber-plant-ledger-1` | Yes | Verified | [`app/web/admin/network_fiber_plant.py`](../app/web/admin/network_fiber_plant.py) | Implemented; validate | Bounded facet owner pages now use the shared search, picker, scroller, and page footer. `ListQuery` carries the asset type through page links; fixed owner sort is declared without exposing a false sort option. Jinja and shared-control checks pass; authenticated route/DB checks await `dotmac_kernel`. |
| [`templates/admin/network/fiber/change_requests.html:96`](../templates/admin/network/fiber/change_requests.html#L96) | `sub-admin-network-fiber-change-requests-1` | Yes | Review | [`app/web/admin/network_fiber_plant.py`](../app/web/admin/network_fiber_plant.py) | Not assessed | — |
| [`templates/admin/network/fiber/connectivity_coverage.html:61`](../templates/admin/network/fiber/connectivity_coverage.html#L61) | `sub-admin-network-fiber-connectivity-coverage-1` | Yes | Review | [`app/web/admin/network_fiber_plant.py`](../app/web/admin/network_fiber_plant.py) | Not assessed | — |
| [`templates/admin/network/fiber/connectivity_coverage.html:82`](../templates/admin/network/fiber/connectivity_coverage.html#L82) | `sub-admin-network-fiber-connectivity-coverage-2` | Yes | Review | [`app/web/admin/network_fiber_plant.py`](../app/web/admin/network_fiber_plant.py) | Not assessed | — |
| [`templates/admin/network/fiber/fdh-cabinet-detail.html:87`](../templates/admin/network/fiber/fdh-cabinet-detail.html#L87) | `sub-admin-network-fiber-fdh-cabinet-detail-1` | Yes | Review | [`app/web/admin/network_fiber_plant.py`](../app/web/admin/network_fiber_plant.py) | Not assessed | — |
| [`templates/admin/network/fiber/fdh-cabinets.html:45`](../templates/admin/network/fiber/fdh-cabinets.html#L45) | `sub-admin-network-fiber-fdh-cabinets-1` | Yes | Review | [`app/web/admin/network_fiber_plant.py`](../app/web/admin/network_fiber_plant.py) | Not assessed | — |
| [`templates/admin/network/fiber/field_verification_worklist.html:71`](../templates/admin/network/fiber/field_verification_worklist.html#L71) | `sub-admin-network-fiber-field-verification-worklist-1` | Yes | Review | [`app/web/admin/network_fiber_plant.py`](../app/web/admin/network_fiber_plant.py) | Not assessed | — |
| [`templates/admin/network/fiber/identity_coverage.html:62`](../templates/admin/network/fiber/identity_coverage.html#L62) | `sub-admin-network-fiber-identity-coverage-1` | Yes | Review | [`app/web/admin/network_fiber_plant.py`](../app/web/admin/network_fiber_plant.py) | Not assessed | — |
| [`templates/admin/network/fiber/identity_coverage.html:83`](../templates/admin/network/fiber/identity_coverage.html#L83) | `sub-admin-network-fiber-identity-coverage-2` | Yes | Review | [`app/web/admin/network_fiber_plant.py`](../app/web/admin/network_fiber_plant.py) | Not assessed | — |
| [`templates/admin/network/fiber/ont_assignment_constraint_authorizations.html:33`](../templates/admin/network/fiber/ont_assignment_constraint_authorizations.html#L33) | `sub-admin-network-fiber-ont-assignment-constraint-authorizations-1` | Yes | Review | [`app/web/admin/network_fiber_plant.py`](../app/web/admin/network_fiber_plant.py) | Not assessed | — |
| [`templates/admin/network/fiber/ont_assignment_cutover_coverage.html:51`](../templates/admin/network/fiber/ont_assignment_cutover_coverage.html#L51) | `sub-admin-network-fiber-ont-assignment-cutover-coverage-1` | Yes | Review | [`app/web/admin/network_fiber_plant.py`](../app/web/admin/network_fiber_plant.py) | Not assessed | — |
| [`templates/admin/network/fiber/ont_assignment_cutover_coverage.html:61`](../templates/admin/network/fiber/ont_assignment_cutover_coverage.html#L61) | `sub-admin-network-fiber-ont-assignment-cutover-coverage-2` | Yes | Review | [`app/web/admin/network_fiber_plant.py`](../app/web/admin/network_fiber_plant.py) | Not assessed | — |
| [`templates/admin/network/fiber/ont_identity_reviews.html:85`](../templates/admin/network/fiber/ont_identity_reviews.html#L85) | `sub-admin-network-fiber-ont-identity-reviews-1` | Yes | Review | [`app/web/admin/network_fiber_plant.py`](../app/web/admin/network_fiber_plant.py) | Not assessed | — |
| [`templates/admin/network/fiber/ont_identity_reviews.html:118`](../templates/admin/network/fiber/ont_identity_reviews.html#L118) | `sub-admin-network-fiber-ont-identity-reviews-2` | Yes | Review | [`app/web/admin/network_fiber_plant.py`](../app/web/admin/network_fiber_plant.py) | Not assessed | — |
| [`templates/admin/network/fiber/ont_identity_reviews.html:154`](../templates/admin/network/fiber/ont_identity_reviews.html#L154) | `sub-admin-network-fiber-ont-identity-reviews-3` | Yes | Review | [`app/web/admin/network_fiber_plant.py`](../app/web/admin/network_fiber_plant.py) | Not assessed | — |
| [`templates/admin/network/fiber/ont_identity_reviews.html:214`](../templates/admin/network/fiber/ont_identity_reviews.html#L214) | `sub-admin-network-fiber-ont-identity-reviews-4` | Yes | Review | [`app/web/admin/network_fiber_plant.py`](../app/web/admin/network_fiber_plant.py) | Not assessed | — |
| [`templates/admin/network/fiber/reports.html:256`](../templates/admin/network/fiber/reports.html#L256) | `sub-admin-network-fiber-reports-1` | Yes | Review | [`app/web/admin/network_fiber_plant.py`](../app/web/admin/network_fiber_plant.py) | Not assessed | — |
| [`templates/admin/network/fiber/splice-closure-detail.html:77`](../templates/admin/network/fiber/splice-closure-detail.html#L77) | `sub-admin-network-fiber-splice-closure-detail-1` | Yes | Review | [`app/web/admin/network_fiber_splice.py`](../app/web/admin/network_fiber_splice.py) | Not assessed | — |
| [`templates/admin/network/fiber/splice-closure-detail.html:120`](../templates/admin/network/fiber/splice-closure-detail.html#L120) | `sub-admin-network-fiber-splice-closure-detail-2` | Yes | Review | [`app/web/admin/network_fiber_splice.py`](../app/web/admin/network_fiber_splice.py) | Not assessed | — |
| [`templates/admin/network/fiber/splice-closures.html:45`](../templates/admin/network/fiber/splice-closures.html#L45) | `sub-admin-network-fiber-splice-closures-1` | Yes | Review | [`app/web/admin/network_fiber_splice.py`](../app/web/admin/network_fiber_splice.py) | Not assessed | — |
| [`templates/admin/network/fiber/splitter-detail.html:77`](../templates/admin/network/fiber/splitter-detail.html#L77) | `sub-admin-network-fiber-splitter-detail-1` | Yes | Review | [`app/web/admin/network_fiber_plant.py`](../app/web/admin/network_fiber_plant.py) | Not assessed | — |
| [`templates/admin/network/fiber/splitters.html:45`](../templates/admin/network/fiber/splitters.html#L45) | `sub-admin-network-fiber-splitters-1` | Yes | Review | [`app/web/admin/network_fiber_plant.py`](../app/web/admin/network_fiber_plant.py) | Not assessed | — |
| [`templates/admin/network/fiber/strands.html:66`](../templates/admin/network/fiber/strands.html#L66) | `sub-admin-network-fiber-strands-1` | Yes | Review | [`app/web/admin/network_fiber_splice.py`](../app/web/admin/network_fiber_splice.py) | Not assessed | — |
| [`templates/admin/network/fiber/trace.html:185`](../templates/admin/network/fiber/trace.html#L185) | `sub-admin-network-fiber-trace-1` | Yes | Review | [`app/web/admin/network_fiber_plant.py`](../app/web/admin/network_fiber_plant.py) | Not assessed | — |
| [`templates/admin/network/firmware/index.html:72`](../templates/admin/network/firmware/index.html#L72) | `sub-admin-network-firmware-index-1` | Yes | Review | [`app/web/admin/network_firmware_catalog.py`](../app/web/admin/network_firmware_catalog.py) | Not assessed | — |
| [`templates/admin/network/ip-management/addresses.html:139`](../templates/admin/network/ip-management/addresses.html#L139) | `sub-admin-network-ip-management-addresses-1` | Yes | Review | [`app/web/admin/network_ip_management.py`](../app/web/admin/network_ip_management.py) | Not assessed | — |
| [`templates/admin/network/ip-management/assignments.html:104`](../templates/admin/network/ip-management/assignments.html#L104) | `sub-admin-network-ip-management-assignments-1` | Yes | Review | [`app/web/admin/network_ip_management.py`](../app/web/admin/network_ip_management.py) | Not assessed | — |
| [`templates/admin/network/ip-management/calculator.html:133`](../templates/admin/network/ip-management/calculator.html#L133) | `sub-admin-network-ip-management-calculator-1` | Yes | Review | [`app/web/admin/network_ip_management.py`](../app/web/admin/network_ip_management.py) | Not assessed | — |
| [`templates/admin/network/ip-management/dual_stack.html:65`](../templates/admin/network/ip-management/dual_stack.html#L65) | `sub-admin-network-ip-management-dual-stack-1` | Yes | Review | [`app/web/admin/network_ip_management.py`](../app/web/admin/network_ip_management.py) | Not assessed | — |
| [`templates/admin/network/ip-management/index.html:197`](../templates/admin/network/ip-management/index.html#L197) | `sub-admin-network-ip-management-index-1` | Yes | Review | [`app/web/admin/network_ip_management.py`](../app/web/admin/network_ip_management.py) | Not assessed | — |
| [`templates/admin/network/ip-management/index.html:308`](../templates/admin/network/ip-management/index.html#L308) | `sub-admin-network-ip-management-index-2` | Yes | Review | [`app/web/admin/network_ip_management.py`](../app/web/admin/network_ip_management.py) | Not assessed | — |
| [`templates/admin/network/ip-management/index.html:441`](../templates/admin/network/ip-management/index.html#L441) | `sub-admin-network-ip-management-index-3` | Yes | Review | [`app/web/admin/network_ip_management.py`](../app/web/admin/network_ip_management.py) | Not assessed | — |
| [`templates/admin/network/ip-management/index.html:523`](../templates/admin/network/ip-management/index.html#L523) | `sub-admin-network-ip-management-index-4` | Yes | Review | [`app/web/admin/network_ip_management.py`](../app/web/admin/network_ip_management.py) | Not assessed | — |
| [`templates/admin/network/ip-management/index.html:591`](../templates/admin/network/ip-management/index.html#L591) | `sub-admin-network-ip-management-index-5` | Yes | Review | [`app/web/admin/network_ip_management.py`](../app/web/admin/network_ip_management.py) | Not assessed | — |
| [`templates/admin/network/ip-management/ipv4_bulk_assign.html:46`](../templates/admin/network/ip-management/ipv4_bulk_assign.html#L46) | `sub-admin-network-ip-management-ipv4-bulk-assign-1` | Yes | Review | [`app/web/admin/network_ip_management.py`](../app/web/admin/network_ip_management.py) | Not assessed | — |
| [`templates/admin/network/ip-management/ipv4_bulk_assign.html:75`](../templates/admin/network/ip-management/ipv4_bulk_assign.html#L75) | `sub-admin-network-ip-management-ipv4-bulk-assign-2` | Yes | Review | [`app/web/admin/network_ip_management.py`](../app/web/admin/network_ip_management.py) | Not assessed | — |
| [`templates/admin/network/ip-management/ipv4_network_detail.html:85`](../templates/admin/network/ip-management/ipv4_network_detail.html#L85) | `sub-admin-network-ip-management-ipv4-network-detail-1` | Yes | Review | [`app/web/admin/network_ip_management.py`](../app/web/admin/network_ip_management.py) | Not assessed | — |
| [`templates/admin/network/ip-management/ipv4_networks.html:67`](../templates/admin/network/ip-management/ipv4_networks.html#L67) | `sub-admin-network-ip-management-ipv4-networks-1` | Yes | Review | [`app/web/admin/network_ip_management.py`](../app/web/admin/network_ip_management.py) | Not assessed | — |
| [`templates/admin/network/ip-management/ipv6_networks.html:85`](../templates/admin/network/ip-management/ipv6_networks.html#L85) | `sub-admin-network-ip-management-ipv6-networks-1` | Yes | Review | [`app/web/admin/network_ip_management.py`](../app/web/admin/network_ip_management.py) | Not assessed | — |
| [`templates/admin/network/ip-management/ipv6_pd.html:65`](../templates/admin/network/ip-management/ipv6_pd.html#L65) | `sub-admin-network-ip-management-ipv6-pd-1` | Yes | Review | [`app/web/admin/network_ip_management.py`](../app/web/admin/network_ip_management.py) | Not assessed | — |
| [`templates/admin/network/ip-management/pool_detail.html:198`](../templates/admin/network/ip-management/pool_detail.html#L198) | `sub-admin-network-ip-management-pool-detail-1` | Yes | Review | [`app/web/admin/network_ip_management.py`](../app/web/admin/network_ip_management.py) | Not assessed | — |
| [`templates/admin/network/ip-management/pool_import.html:52`](../templates/admin/network/ip-management/pool_import.html#L52) | `sub-admin-network-ip-management-pool-import-1` | Yes | Review | [`app/web/admin/network_ip_management.py`](../app/web/admin/network_ip_management.py) | Not assessed | — |
| [`templates/admin/network/ip-management/pools.html:109`](../templates/admin/network/ip-management/pools.html#L109) | `sub-admin-network-ip-management-pools-1` | Yes | Review | [`app/web/admin/network_ip_management.py`](../app/web/admin/network_ip_management.py) | Not assessed | — |
| [`templates/admin/network/ip-management/pools.html:242`](../templates/admin/network/ip-management/pools.html#L242) | `sub-admin-network-ip-management-pools-2` | Yes | Review | [`app/web/admin/network_ip_management.py`](../app/web/admin/network_ip_management.py) | Not assessed | — |
| [`templates/admin/network/ipam/index.html:55`](../templates/admin/network/ipam/index.html#L55) | `sub-admin-network-ipam-index-1` | Yes | Verified | [`app/web/admin/network_ip_management.py`](../app/web/admin/network_ip_management.py) | Implemented; validate | — |
| [`templates/admin/network/monitoring/alarms.html:151`](../templates/admin/network/monitoring/alarms.html#L151) | `sub-admin-network-monitoring-alarms-1` | Yes | Review | [`app/web/admin/network_monitoring.py`](../app/web/admin/network_monitoring.py) | Not assessed | — |
| [`templates/admin/network/monitoring/devices.html:80`](../templates/admin/network/monitoring/devices.html#L80) (data_table call) | `sub-admin-network-monitoring-devices-macro-1` | Yes | Review | [`app/web/admin/network_monitoring.py`](../app/web/admin/network_monitoring.py) | Not assessed | — |
| [`templates/admin/network/nas/_vlan_tab.html:55`](../templates/admin/network/nas/_vlan_tab.html#L55) | `sub-admin-network-nas-vlan-tab-1` | Yes | Review | [`app/web/admin/nas.py`](../app/web/admin/nas.py) | Not assessed | — |
| [`templates/admin/network/nas/backups.html:56`](../templates/admin/network/nas/backups.html#L56) | `sub-admin-network-nas-backups-1` | Yes | Review | [`app/web/admin/nas.py`](../app/web/admin/nas.py) | Not assessed | — |
| [`templates/admin/network/nas/device_detail.html:431`](../templates/admin/network/nas/device_detail.html#L431) | `sub-admin-network-nas-device-detail-1` | Yes | Review | [`app/web/admin/nas.py`](../app/web/admin/nas.py) | Not assessed | — |
| [`templates/admin/network/nas/index.html:157`](../templates/admin/network/nas/index.html#L157) (data_table call) | `sub-admin-network-nas-index-macro-1` | Yes | Review | [`app/web/admin/nas.py`](../app/web/admin/nas.py) | Not assessed | — |
| [`templates/admin/network/nas/logs.html:70`](../templates/admin/network/nas/logs.html#L70) | `sub-admin-network-nas-logs-1` | Yes | Review | [`app/web/admin/nas.py`](../app/web/admin/nas.py) | Not assessed | — |
| [`templates/admin/network/olts/_imported_profiles.html:98`](../templates/admin/network/olts/_imported_profiles.html#L98) | `sub-admin-network-olts-imported-profiles-1` | Yes | Review | [`app/web/admin/network_olts_profiles.py`](../app/web/admin/network_olts_profiles.py) | Not assessed | — |
| [`templates/admin/network/olts/_imported_profiles.html:152`](../templates/admin/network/olts/_imported_profiles.html#L152) | `sub-admin-network-olts-imported-profiles-2` | Yes | Review | [`app/web/admin/network_olts_profiles.py`](../app/web/admin/network_olts_profiles.py) | Not assessed | — |
| [`templates/admin/network/olts/_imported_profiles.html:200`](../templates/admin/network/olts/_imported_profiles.html#L200) | `sub-admin-network-olts-imported-profiles-3` | Yes | Review | [`app/web/admin/network_olts_profiles.py`](../app/web/admin/network_olts_profiles.py) | Not assessed | — |
| [`templates/admin/network/olts/_imported_profiles.html:307`](../templates/admin/network/olts/_imported_profiles.html#L307) | `sub-admin-network-olts-imported-profiles-4` | Yes | Review | [`app/web/admin/network_olts_profiles.py`](../app/web/admin/network_olts_profiles.py) | Not assessed | — |
| [`templates/admin/network/olts/_imported_profiles.html:353`](../templates/admin/network/olts/_imported_profiles.html#L353) | `sub-admin-network-olts-imported-profiles-5` | Yes | Review | [`app/web/admin/network_olts_profiles.py`](../app/web/admin/network_olts_profiles.py) | Not assessed | — |
| [`templates/admin/network/olts/_imported_profiles.html:383`](../templates/admin/network/olts/_imported_profiles.html#L383) | `sub-admin-network-olts-imported-profiles-6` | Yes | Review | [`app/web/admin/network_olts_profiles.py`](../app/web/admin/network_olts_profiles.py) | Not assessed | — |
| [`templates/admin/network/olts/_profiles_tab.html:28`](../templates/admin/network/olts/_profiles_tab.html#L28) | `sub-admin-network-olts-profiles-tab-1` | Yes | Review | [`app/web/admin/network_olts_profiles.py`](../app/web/admin/network_olts_profiles.py) | Not assessed | — |
| [`templates/admin/network/olts/_profiles_tab.html:69`](../templates/admin/network/olts/_profiles_tab.html#L69) | `sub-admin-network-olts-profiles-tab-2` | Yes | Review | [`app/web/admin/network_olts_profiles.py`](../app/web/admin/network_olts_profiles.py) | Not assessed | — |
| [`templates/admin/network/olts/_profiles_tab.html:110`](../templates/admin/network/olts/_profiles_tab.html#L110) | `sub-admin-network-olts-profiles-tab-3` | Yes | Review | [`app/web/admin/network_olts_profiles.py`](../app/web/admin/network_olts_profiles.py) | Not assessed | — |
| [`templates/admin/network/olts/_tr069_profiles.html:18`](../templates/admin/network/olts/_tr069_profiles.html#L18) (data_table call) | `sub-admin-network-olts-tr069-profiles-macro-1` | Yes | Review | [`app/web/admin/network_olts_profiles.py`](../app/web/admin/network_olts_profiles.py) | Not assessed | — |
| [`templates/admin/network/olts/_tr069_profiles.html:77`](../templates/admin/network/olts/_tr069_profiles.html#L77) (data_table call) | `sub-admin-network-olts-tr069-profiles-macro-2` | Yes | Review | [`app/web/admin/network_olts_profiles.py`](../app/web/admin/network_olts_profiles.py) | Not assessed | — |
| [`templates/admin/network/olts/backups.html:97`](../templates/admin/network/olts/backups.html#L97) | `sub-admin-network-olts-backups-1` | Yes | Review | [`app/web/admin/network_olts_profiles.py`](../app/web/admin/network_olts_profiles.py) | Not assessed | — |
| [`templates/admin/network/olts/index.html`](../templates/admin/network/olts/index.html) (`list_table` call) | `sub-admin-network-olts-index-1` | Yes | Verified | [`app/web/admin/network_olts_inventory.py`](../app/web/admin/network_olts_inventory.py) | Implemented; validate | Scalar live status/count/page queries; canonical freshness SQL/Python oracle, six-row attention bound and page-only enrichment. Five fast/architecture cases and three migrated PostgreSQL tests pass. Browser and latency acceptance pending. [Design](designs/OLT_FLEET_PAGING.md). |
| [`templates/admin/network/olts/profile_sync_tasks.html:121`](../templates/admin/network/olts/profile_sync_tasks.html#L121) | `sub-admin-network-olts-profile-sync-tasks-1` | Yes | Review | [`app/web/admin/network_olts_profiles.py`](../app/web/admin/network_olts_profiles.py) | Not assessed | — |
| [`templates/admin/network/onts/_ethernet_ports_partial.html:9`](../templates/admin/network/onts/_ethernet_ports_partial.html#L9) | `sub-admin-network-onts-ethernet-ports-partial-1` | Yes | Review | [`app/web/admin/network_onts_actions.py`](../app/web/admin/network_onts_actions.py) | Not assessed | — |
| [`templates/admin/network/onts/_hosts_table.html:7`](../templates/admin/network/onts/_hosts_table.html#L7) | `sub-admin-network-onts-hosts-table-1` | Yes | Review | [`app/web/admin/network_onts_actions.py`](../app/web/admin/network_onts_actions.py) | Not assessed | — |
| [`templates/admin/network/onts/_service_ports_tab.html:14`](../templates/admin/network/onts/_service_ports_tab.html#L14) | `sub-admin-network-onts-service-ports-tab-1` | Yes | Review | [`app/web/admin/network_onts.py`](../app/web/admin/network_onts.py) | Not assessed | — |
| [`templates/admin/network/onts/_service_recovery_checklist.html:81`](../templates/admin/network/onts/_service_recovery_checklist.html#L81) | `sub-admin-network-onts-service-recovery-checklist-1` | Yes | Review | [`app/web/admin/network_onts.py`](../app/web/admin/network_onts.py) | Not assessed | — |
| [`templates/admin/network/onts/_tab_overview.html:308`](../templates/admin/network/onts/_tab_overview.html#L308) | `sub-admin-network-onts-tab-overview-1` | Yes | Review | [`app/web/admin/network_onts.py`](../app/web/admin/network_onts.py) | Not assessed | — |
| [`templates/admin/network/onts/_tr069_partial.html:176`](../templates/admin/network/onts/_tr069_partial.html#L176) | `sub-admin-network-onts-tr069-partial-1` | Yes | Review | [`app/web/admin/network_onts_actions.py`](../app/web/admin/network_onts_actions.py) | Not assessed | — |
| [`templates/admin/network/onts/_tr069_partial.html:252`](../templates/admin/network/onts/_tr069_partial.html#L252) | `sub-admin-network-onts-tr069-partial-2` | Yes | Review | [`app/web/admin/network_onts_actions.py`](../app/web/admin/network_onts_actions.py) | Not assessed | — |
| [`templates/admin/network/onts/_tr069_partial.html:303`](../templates/admin/network/onts/_tr069_partial.html#L303) | `sub-admin-network-onts-tr069-partial-3` | Yes | Review | [`app/web/admin/network_onts_actions.py`](../app/web/admin/network_onts_actions.py) | Not assessed | — |
| [`templates/admin/network/onts/index.html:309`](../templates/admin/network/onts/index.html#L309) | `sub-admin-network-onts-index-1` | Yes | Verified | [`app/web/admin/network_onts_inventory.py`](../app/web/admin/network_onts_inventory.py) | Implemented; validate | — |
| [`templates/admin/network/onts/index.html`](../templates/admin/network/onts/index.html) (`list_table` call) | `sub-admin-network-onts-index-2` | Yes | Verified | [`app/web/admin/network_onts_inventory.py`](../app/web/admin/network_onts_inventory.py) | Implemented; validate | Bounded 25-row default/100-row cap. Shared search/filter/sort form, table shell, and `ListQuery` page links retain view and filters. Python/Jinja source checks pass; route validation pending `dotmac_kernel`. |
| [`templates/admin/network/onts/index.html`](../templates/admin/network/onts/index.html) (`list_table` call) | `sub-admin-network-onts-index-3` | Yes | Verified | [`app/web/admin/network_onts_inventory.py`](../app/web/admin/network_onts_inventory.py) | Implemented; validate | Bounded 25-row default/100-row cap with fixed signal order. Shared search/filter form, table shell, and `ListQuery` page links retain view and filters. Python/Jinja source checks pass; route validation pending `dotmac_kernel`. |
| [`templates/admin/network/onu-types/index.html:68`](../templates/admin/network/onu-types/index.html#L68) (data_grid call) | `onu-types-grid` | Yes | Review | [`app/web/admin/network_onu_types.py`](../app/web/admin/network_onu_types.py) | Not assessed | — |
| [`templates/admin/network/outage_communications.html:89`](../templates/admin/network/outage_communications.html#L89) | `sub-admin-network-outage-communications-1` | Yes | Review | [`app/web/admin/network_monitoring.py`](../app/web/admin/network_monitoring.py) | Not assessed | — |
| [`templates/admin/network/outage_communications.html:154`](../templates/admin/network/outage_communications.html#L154) | `sub-admin-network-outage-communications-2` | Yes | Review | [`app/web/admin/network_monitoring.py`](../app/web/admin/network_monitoring.py) | Not assessed | — |
| [`templates/admin/network/outage_impact.html:88`](../templates/admin/network/outage_impact.html#L88) | `sub-admin-network-outage-impact-1` | Yes | Review | [`app/web/admin/network_monitoring.py`](../app/web/admin/network_monitoring.py) | Not assessed | — |
| [`templates/admin/network/outage_impact.html:141`](../templates/admin/network/outage_impact.html#L141) | `sub-admin-network-outage-impact-2` | Yes | Review | [`app/web/admin/network_monitoring.py`](../app/web/admin/network_monitoring.py) | Not assessed | — |
| [`templates/admin/network/outages.html:68`](../templates/admin/network/outages.html#L68) | `sub-admin-network-outages-1` | Yes | Review | [`app/web/admin/network_monitoring.py`](../app/web/admin/network_monitoring.py) | Not assessed | — |
| [`templates/admin/network/performance/index.html:99`](../templates/admin/network/performance/index.html#L99) | `sub-admin-network-performance-index-1` | Yes | Review | [`app/web/admin/network_monitoring.py`](../app/web/admin/network_monitoring.py) | Not assessed | — |
| [`templates/admin/network/pon_interfaces/index.html:70`](../templates/admin/network/pon_interfaces/index.html#L70) | `sub-admin-network-pon-interfaces-index-1` | Yes | Verified | [`app/web/admin/network_pon_interfaces.py`](../app/web/admin/network_pon_interfaces.py) | Implemented; validate | Native SQL modeled/discovered identity projection, match precedence, scoped KPI counts and LIMIT/OFFSET; six fast/architecture checks and 14 migrated PostgreSQL tests pass. Browser and latency acceptance pending. [design](designs/PON_SNAPSHOT_PAGING.md). |
| [`templates/admin/network/pop-sites/detail.html:149`](../templates/admin/network/pop-sites/detail.html#L149) | `sub-admin-network-pop-sites-detail-1` | Yes | Review | [`app/web/admin/network_pop_sites.py`](../app/web/admin/network_pop_sites.py) | Not assessed | — |
| [`templates/admin/network/pop-sites/detail.html:193`](../templates/admin/network/pop-sites/detail.html#L193) | `sub-admin-network-pop-sites-detail-2` | Yes | Review | [`app/web/admin/network_pop_sites.py`](../app/web/admin/network_pop_sites.py) | Not assessed | — |
| [`templates/admin/network/pop-sites/detail.html:242`](../templates/admin/network/pop-sites/detail.html#L242) | `sub-admin-network-pop-sites-detail-3` | Yes | Review | [`app/web/admin/network_pop_sites.py`](../app/web/admin/network_pop_sites.py) | Not assessed | — |
| [`templates/admin/network/pop-sites/detail.html:297`](../templates/admin/network/pop-sites/detail.html#L297) | `sub-admin-network-pop-sites-detail-4` | Yes | Review | [`app/web/admin/network_pop_sites.py`](../app/web/admin/network_pop_sites.py) | Not assessed | — |
| [`templates/admin/network/pop-sites/detail.html:435`](../templates/admin/network/pop-sites/detail.html#L435) | `sub-admin-network-pop-sites-detail-5` | Yes | Review | [`app/web/admin/network_pop_sites.py`](../app/web/admin/network_pop_sites.py) | Not assessed | — |
| [`templates/admin/network/pop-sites/index.html:70`](../templates/admin/network/pop-sites/index.html#L70) (`list_table` call) | `sub-admin-network-pop-sites-index-1` | Yes | Verified | [`app/web/admin/network_pop_sites.py`](../app/web/admin/network_pop_sites.py) | Implemented; validate | Bounded SQL page now uses `ListQuery`/`PageMeta` and shared search, status, sort, picker, and page controls. Python lint, syntax, Jinja compilation, and shared macro render checks pass; authenticated route and DB assertions await `dotmac_kernel`. |
| [`templates/admin/network/provisioning/index.html:55`](../templates/admin/network/provisioning/index.html#L55) | `sub-admin-network-provisioning-index-1` | Yes | Verified | [`app/web/admin/network_onts_provisioning.py`](../app/web/admin/network_onts_provisioning.py) | Implemented; validate | — |
| [`templates/admin/network/radius/index.html:81`](../templates/admin/network/radius/index.html#L81) | `sub-admin-network-radius-index-1` | Yes | Review | [`app/web/admin/network_radius.py`](../app/web/admin/network_radius.py) | Not assessed | — |
| [`templates/admin/network/radius/index.html:134`](../templates/admin/network/radius/index.html#L134) | `sub-admin-network-radius-index-2` | Yes | Review | [`app/web/admin/network_radius.py`](../app/web/admin/network_radius.py) | Not assessed | — |
| [`templates/admin/network/radius/index.html:187`](../templates/admin/network/radius/index.html#L187) | `sub-admin-network-radius-index-3` | Yes | Review | [`app/web/admin/network_radius.py`](../app/web/admin/network_radius.py) | Not assessed | — |
| [`templates/admin/network/radius_errors.html:67`](../templates/admin/network/radius_errors.html#L67) | `sub-admin-network-radius-errors-1` | Yes | Verified | [`app/web/admin/network_radius.py`](../app/web/admin/network_radius.py) | Implemented; validate | — |
| [`templates/admin/network/routers/detail.html:159`](../templates/admin/network/routers/detail.html#L159) | `sub-admin-network-routers-detail-1` | Yes | Review | [`app/web/admin/network_routers.py`](../app/web/admin/network_routers.py) | Not assessed | — |
| [`templates/admin/network/routers/detail.html:223`](../templates/admin/network/routers/detail.html#L223) | `sub-admin-network-routers-detail-2` | Yes | Review | [`app/web/admin/network_routers.py`](../app/web/admin/network_routers.py) | Not assessed | — |
| [`templates/admin/network/routers/index.html:116`](../templates/admin/network/routers/index.html#L116) | `sub-admin-network-routers-index-1` | Yes | Verified | [`app/web/admin/network_routers.py`](../app/web/admin/network_routers.py) | Implemented; validate | Health filter uses a correlated database predicate for exact count/page; badge enrichment reads only page IDs. All-level SQL/badge parity test added; Ruff, format, and syntax pass. Database/route validation pending `dotmac_kernel`. |
| [`templates/admin/network/routers/jump_hosts.html:43`](../templates/admin/network/routers/jump_hosts.html#L43) | `sub-admin-network-routers-jump-hosts-1` | Yes | Review | [`app/web/admin/network_routers.py`](../app/web/admin/network_routers.py) | Not assessed | — |
| [`templates/admin/network/routers/push.html:72`](../templates/admin/network/routers/push.html#L72) | `sub-admin-network-routers-push-1` | Yes | Review | [`app/web/admin/network_routers.py`](../app/web/admin/network_routers.py) | Not assessed | — |
| [`templates/admin/network/routers/push_detail.html:40`](../templates/admin/network/routers/push_detail.html#L40) | `sub-admin-network-routers-push-detail-1` | Yes | Review | [`app/web/admin/network_routers.py`](../app/web/admin/network_routers.py) | Not assessed | — |
| [`templates/admin/network/routers/push_detail.html:89`](../templates/admin/network/routers/push_detail.html#L89) | `sub-admin-network-routers-push-detail-2` | Yes | Review | [`app/web/admin/network_routers.py`](../app/web/admin/network_routers.py) | Not assessed | — |
| [`templates/admin/network/routers/templates/index.html:43`](../templates/admin/network/routers/templates/index.html#L43) | `sub-admin-network-routers-templates-index-1` | Yes | Review | [`app/web/admin/network_routers.py`](../app/web/admin/network_routers.py) | Not assessed | — |
| [`templates/admin/network/sessions.html:63`](../templates/admin/network/sessions.html#L63) | `sub-admin-network-sessions-1` | Yes | Verified | [`app/web/admin/network_radius.py`](../app/web/admin/network_radius.py) | Implemented; validate | — |
| [`templates/admin/network/speed-profiles/index.html:75`](../templates/admin/network/speed-profiles/index.html#L75) (data_grid call) | `speed-profiles-grid` | Yes | Review | [`app/web/admin/network_speed_profiles.py`](../app/web/admin/network_speed_profiles.py) | Not assessed | — |
| [`templates/admin/network/speedtests/analytics.html:39`](../templates/admin/network/speedtests/analytics.html#L39) | `sub-admin-network-speedtests-analytics-1` | Yes | Review | [`app/web/admin/network_speedtests.py`](../app/web/admin/network_speedtests.py) | Not assessed | — |
| [`templates/admin/network/speedtests/analytics.html:68`](../templates/admin/network/speedtests/analytics.html#L68) | `sub-admin-network-speedtests-analytics-2` | Yes | Review | [`app/web/admin/network_speedtests.py`](../app/web/admin/network_speedtests.py) | Not assessed | — |
| [`templates/admin/network/speedtests/index.html:128`](../templates/admin/network/speedtests/index.html#L128) (data_grid call) | `speedtests-grid` | Yes | Review | [`app/web/admin/network_speedtests.py`](../app/web/admin/network_speedtests.py) | Not assessed | — |
| [`templates/admin/network/topology/index.html:129`](../templates/admin/network/topology/index.html#L129) | `sub-admin-network-topology-index-1` | Yes | Review | [`app/web/admin/network_weathermap.py`](../app/web/admin/network_weathermap.py) | Not assessed | — |
| [`templates/admin/network/topology_gaps.html:45`](../templates/admin/network/topology_gaps.html#L45) | `sub-admin-network-topology-gaps-1` | Yes | Review | [`app/web/admin/network_monitoring.py`](../app/web/admin/network_monitoring.py) | Not assessed | — |
| [`templates/admin/network/topology_gaps.html:86`](../templates/admin/network/topology_gaps.html#L86) | `sub-admin-network-topology-gaps-2` | Yes | Review | [`app/web/admin/network_monitoring.py`](../app/web/admin/network_monitoring.py) | Not assessed | — |
| [`templates/admin/network/topology_gaps.html:111`](../templates/admin/network/topology_gaps.html#L111) | `sub-admin-network-topology-gaps-3` | Yes | Review | [`app/web/admin/network_monitoring.py`](../app/web/admin/network_monitoring.py) | Not assessed | — |
| [`templates/admin/network/tr069/index.html:251`](../templates/admin/network/tr069/index.html#L251) | `sub-admin-network-tr069-index-1` | Yes | Verified | [`app/web/admin/network_tr069.py`](../app/web/admin/network_tr069.py) | Implemented; validate | — |
| [`templates/admin/network/tr069/index.html:419`](../templates/admin/network/tr069/index.html#L419) | `sub-admin-network-tr069-index-2` | Yes | Verified | [`app/web/admin/network_tr069.py`](../app/web/admin/network_tr069.py) | Implemented; validate | — |
| [`templates/admin/network/tr069/presets/index.html:72`](../templates/admin/network/tr069/presets/index.html#L72) | `sub-admin-network-tr069-presets-index-1` | Yes | Verified | [`app/web/admin/network_tr069_presets.py`](../app/web/admin/network_tr069_presets.py) | Implemented; validate | — |
| [`templates/admin/network/tr069/provisions/index.html:72`](../templates/admin/network/tr069/provisions/index.html#L72) | `sub-admin-network-tr069-provisions-index-1` | Yes | Verified | [`app/web/admin/network_tr069_provisions.py`](../app/web/admin/network_tr069_provisions.py) | Implemented; validate | — |
| [`templates/admin/network/tr069/tasks.html:81`](../templates/admin/network/tr069/tasks.html#L81) | `sub-admin-network-tr069-tasks-1` | Yes | Review | [`app/web/admin/network_tr069.py`](../app/web/admin/network_tr069.py) | Not assessed | — |
| [`templates/admin/network/uisp-control/index.html:49`](../templates/admin/network/uisp-control/index.html#L49) | `sub-admin-network-uisp-control-index-1` | Yes | Review | [`app/web/admin/network_uisp_control.py`](../app/web/admin/network_uisp_control.py) | Not assessed | — |
| [`templates/admin/network/vendor-capabilities/form.html:258`](../templates/admin/network/vendor-capabilities/form.html#L258) | `sub-admin-network-vendor-capabilities-form-1` | Yes | Review | [`app/web/admin/network_vendor_capabilities.py`](../app/web/admin/network_vendor_capabilities.py) | Not assessed | — |
| [`templates/admin/network/vendor-capabilities/index.html:68`](../templates/admin/network/vendor-capabilities/index.html#L68) (data_grid call) | `vendor-capabilities-grid` | Yes | Review | [`app/web/admin/network_vendor_capabilities.py`](../app/web/admin/network_vendor_capabilities.py) | Not assessed | — |
| [`templates/admin/network/vlans/index.html:120`](../templates/admin/network/vlans/index.html#L120) | `sub-admin-network-vlans-index-1` | Yes | Verified | [`app/web/admin/network_ip_management.py`](../app/web/admin/network_ip_management.py) | Implemented; validate | — |
| [`templates/admin/network/vpn/index.html`](../templates/admin/network/vpn/index.html) (`list_table` call) | `sub-admin-network-vpn-index-1` | Yes | Verified | [`app/web/admin/wireguard.py`](../app/web/admin/wireguard.py) | Implemented; validate | Migration 721 preserves source UUID/ordinal and exact payloads, verifies counts and freezes legacy JSON. Typed SQL count/search/status/sort/page queries and global scalar totals replace the collection read. Sole admission owner locks allocation and stages canonical staff audit/output atomically. Ten fast owner/architecture checks and four migrated PostgreSQL tests pass, including concurrent admission and rollback. Authenticated route acceptance is pending. |
| [`templates/admin/network/vpn/index.html`](../templates/admin/network/vpn/index.html) (`list_table` call) | `sub-admin-network-vpn-index-2` | Yes | Verified | [`app/web/admin/wireguard.py`](../app/web/admin/wireguard.py) | Implemented; validate | Database-scoped count/page replaces the first-200 cap; shared search, status, sort, picker, and page controls. Live interface sync now targets matching public keys. Python/Jinja compile and Ruff pass; database/route validation pending `dotmac_kernel`. |
| [`templates/admin/network/vpn/peer_detail.html:327`](../templates/admin/network/vpn/peer_detail.html#L327) | `sub-admin-network-vpn-peer-detail-1` | Yes | Review | [`app/web/admin/wireguard.py`](../app/web/admin/wireguard.py) | Not assessed | — |
| [`templates/admin/network/zones/index.html:70`](../templates/admin/network/zones/index.html#L70) (`list_table` call) | `sub-admin-network-zones-index-1` | Yes | Verified | [`app/web/admin/network_zones.py`](../app/web/admin/network_zones.py) | Implemented; validate | Bounded three-query page now uses `ListQuery`/`PageMeta` and shared search, status, sort, picker, and page controls; empty-state colspan corrected. Python lint, syntax, Jinja compilation, and shared macro render checks pass; authenticated route and DB assertions await `dotmac_kernel`. |

### Admin · Notifications (11)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/notifications/alert_policies.html:86`](../templates/admin/notifications/alert_policies.html#L86) | `sub-admin-notifications-alert-policies-1` | Yes | Review | [`app/web/admin/notifications.py`](../app/web/admin/notifications.py) | Not assessed | — |
| [`templates/admin/notifications/alert_policy_form.html:136`](../templates/admin/notifications/alert_policy_form.html#L136) | `sub-admin-notifications-alert-policy-form-1` | Yes | Review | [`app/web/admin/notifications.py`](../app/web/admin/notifications.py) | Not assessed | — |
| [`templates/admin/notifications/channels.html:82`](../templates/admin/notifications/channels.html#L82) | `sub-admin-notifications-channels-1` | Yes | Review | [`app/web/admin/notifications.py`](../app/web/admin/notifications.py) | Not assessed | — |
| [`templates/admin/notifications/history.html:48`](../templates/admin/notifications/history.html#L48) | `sub-admin-notifications-history-1` | Yes | Review | [`app/web/admin/notifications.py`](../app/web/admin/notifications.py) | Not assessed | — |
| [`templates/admin/notifications/oncall_form.html:86`](../templates/admin/notifications/oncall_form.html#L86) | `sub-admin-notifications-oncall-form-1` | Yes | Review | [`app/web/admin/notifications.py`](../app/web/admin/notifications.py) | Not assessed | — |
| [`templates/admin/notifications/oncall_rotations.html:52`](../templates/admin/notifications/oncall_rotations.html#L52) | `sub-admin-notifications-oncall-rotations-1` | Yes | Review | [`app/web/admin/notifications.py`](../app/web/admin/notifications.py) | Not assessed | — |
| [`templates/admin/notifications/queue.html:50`](../templates/admin/notifications/queue.html#L50) (data_table call) | `sub-admin-notifications-queue-macro-1` | Yes | Review | [`app/web/admin/notifications.py`](../app/web/admin/notifications.py) | Not assessed | — |
| [`templates/admin/notifications/sla_policies.html:41`](../templates/admin/notifications/sla_policies.html#L41) | `sub-admin-notifications-sla-policies-1` | Yes | Review | [`app/web/admin/notifications.py`](../app/web/admin/notifications.py) | Not assessed | — |
| [`templates/admin/notifications/templates_list.html:78`](../templates/admin/notifications/templates_list.html#L78) | `sub-admin-notifications-templates-list-1` | Yes | Review | [`app/web/admin/notifications.py`](../app/web/admin/notifications.py) | Not assessed | — |
| [`templates/admin/notifications/bulk_history.html`](../templates/admin/notifications/bulk_history.html) | `sub-admin-notifications-bulk-history-1` | Yes | Review | `app/web/admin/notifications.py` | Not assessed | Introduced by current main; shared picker wiring only for coverage continuity. Query/control assessment is outside this task. |
| [`templates/admin/notifications/bulk_history_detail.html`](../templates/admin/notifications/bulk_history_detail.html) | `sub-admin-notifications-bulk-history-detail-1` | Yes | Review | `app/web/admin/notifications.py` | Not assessed | Introduced by current main; shared picker wiring only for coverage continuity. Query/control assessment is outside this task. |

### Admin · Projects (4)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/projects/_table.html:6`](../templates/admin/projects/_table.html#L6) | `sub-admin-projects-table-1` | Yes | Review | [`app/web/admin/projects.py`](../app/web/admin/projects.py) | Not assessed | — |
| [`templates/admin/projects/project_template_detail.html:41`](../templates/admin/projects/project_template_detail.html#L41) | `sub-admin-projects-project-template-detail-1` | Yes | Review | [`app/web/admin/projects.py`](../app/web/admin/projects.py) | Not assessed | — |
| [`templates/admin/projects/project_templates.html:27`](../templates/admin/projects/project_templates.html#L27) | `sub-admin-projects-project-templates-1` | Yes | Review | [`app/web/admin/projects.py`](../app/web/admin/projects.py) | Not assessed | — |
| [`templates/admin/projects/tasks.html:77`](../templates/admin/projects/tasks.html#L77) | `sub-admin-projects-tasks-1` | Yes | Review | [`app/web/admin/projects.py`](../app/web/admin/projects.py) | Not assessed | — |

### Admin · Provisioning (12)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/provisioning/_bulk_activate_preview.html:10`](../templates/admin/provisioning/_bulk_activate_preview.html#L10) | `sub-admin-provisioning-bulk-activate-preview-1` | Yes | Review | [`app/web/admin/provisioning.py`](../app/web/admin/provisioning.py) | Not assessed | — |
| [`templates/admin/provisioning/_migrate_preview.html:16`](../templates/admin/provisioning/_migrate_preview.html#L16) | `sub-admin-provisioning-migrate-preview-1` | Yes | Review | [`app/web/admin/provisioning.py`](../app/web/admin/provisioning.py) | Not assessed | — |
| [`templates/admin/provisioning/_table.html:8`](../templates/admin/provisioning/_table.html#L8) | `sub-admin-provisioning-table-1` | Yes | Review | [`app/web/admin/provisioning.py`](../app/web/admin/provisioning.py) | Not assessed | — |
| [`templates/admin/provisioning/appointments.html:49`](../templates/admin/provisioning/appointments.html#L49) | `sub-admin-provisioning-appointments-1` | Yes | Review | [`app/web/admin/provisioning.py`](../app/web/admin/provisioning.py) | Not assessed | — |
| [`templates/admin/provisioning/bulk_activate.html:204`](../templates/admin/provisioning/bulk_activate.html#L204) | `sub-admin-provisioning-bulk-activate-1` | Yes | Review | [`app/web/admin/provisioning.py`](../app/web/admin/provisioning.py) | Not assessed | — |
| [`templates/admin/provisioning/detail.html:167`](../templates/admin/provisioning/detail.html#L167) | `sub-admin-provisioning-detail-1` | Yes | Review | [`app/web/admin/provisioning.py`](../app/web/admin/provisioning.py) | Not assessed | — |
| [`templates/admin/provisioning/detail.html:259`](../templates/admin/provisioning/detail.html#L259) | `sub-admin-provisioning-detail-2` | Yes | Review | [`app/web/admin/provisioning.py`](../app/web/admin/provisioning.py) | Not assessed | — |
| [`templates/admin/provisioning/detail.html:350`](../templates/admin/provisioning/detail.html#L350) | `sub-admin-provisioning-detail-3` | Yes | Review | [`app/web/admin/provisioning.py`](../app/web/admin/provisioning.py) | Not assessed | — |
| [`templates/admin/provisioning/migrate.html:111`](../templates/admin/provisioning/migrate.html#L111) | `sub-admin-provisioning-migrate-1` | Yes | Review | [`app/web/admin/provisioning.py`](../app/web/admin/provisioning.py) | Not assessed | — |
| [`templates/admin/provisioning/migrate.html:207`](../templates/admin/provisioning/migrate.html#L207) | `sub-admin-provisioning-migrate-2` | Yes | Review | [`app/web/admin/provisioning.py`](../app/web/admin/provisioning.py) | Not assessed | — |
| [`templates/admin/provisioning/service_change_reconciliation.html:19`](../templates/admin/provisioning/service_change_reconciliation.html#L19) | `sub-admin-provisioning-service-change-reconciliation-1` | Yes | Review | [`app/web/admin/service_change_reconciliation.py`](../app/web/admin/service_change_reconciliation.py) | Not assessed | — |
| [`templates/admin/provisioning/workflows/index.html:54`](../templates/admin/provisioning/workflows/index.html#L54) | `sub-admin-provisioning-workflows-index-1` | Yes | Review | [`app/web/admin/provisioning.py`](../app/web/admin/provisioning.py) | Not assessed | — |

### Admin · Referrals (1)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/referrals/index.html:137`](../templates/admin/referrals/index.html#L137) | `sub-admin-referrals-index-1` | Yes | Review | [`app/web/admin/crm_referrals.py`](../app/web/admin/crm_referrals.py) | Not assessed | — |

### Admin · Reports (39)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/reports/_agent_performance_detail_content.html:26`](../templates/admin/reports/_agent_performance_detail_content.html#L26) | `sub-admin-reports-agent-performance-detail-content-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/_agent_performance_detail_content.html:36`](../templates/admin/reports/_agent_performance_detail_content.html#L36) | `sub-admin-reports-agent-performance-detail-content-2` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/_agent_performance_results.html:16`](../templates/admin/reports/_agent_performance_results.html#L16) | `sub-admin-reports-agent-performance-results-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/_agent_performance_results.html:19`](../templates/admin/reports/_agent_performance_results.html#L19) | `sub-admin-reports-agent-performance-results-2` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/_customer_retention_queue.html:70`](../templates/admin/reports/_customer_retention_queue.html#L70) (data_table call) | `sub-admin-reports-customer-retention-queue-macro-1` | Yes | Review | [`app/web/admin/customer_retention.py`](../app/web/admin/customer_retention.py) | Not assessed | — |
| [`templates/admin/reports/_ncc_complaints_overview.html:83`](../templates/admin/reports/_ncc_complaints_overview.html#L83) | `sub-admin-reports-ncc-complaints-overview-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/_ncc_complaints_table.html:34`](../templates/admin/reports/_ncc_complaints_table.html#L34) | `sub-admin-reports-ncc-complaints-table-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/_sales_kpi_table.html:5`](../templates/admin/reports/_sales_kpi_table.html#L5) | `sub-admin-reports-sales-kpi-table-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/_subscribers_details.html:103`](../templates/admin/reports/_subscribers_details.html#L103) | `sub-admin-reports-subscribers-details-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/bandwidth.html:99`](../templates/admin/reports/bandwidth.html#L99) | `sub-admin-reports-bandwidth-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/bandwidth.html:132`](../templates/admin/reports/bandwidth.html#L132) | `sub-admin-reports-bandwidth-2` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/custom_pricing.html:22`](../templates/admin/reports/custom_pricing.html#L22) | `sub-admin-reports-custom-pricing-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/discounts.html:120`](../templates/admin/reports/discounts.html#L120) | `sub-admin-reports-discounts-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/inbox_escalations.html:79`](../templates/admin/reports/inbox_escalations.html#L79) | `sub-admin-reports-inbox-escalations-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/inbox_performance.html:124`](../templates/admin/reports/inbox_performance.html#L124) | `sub-admin-reports-inbox-performance-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/inbox_performance.html:187`](../templates/admin/reports/inbox_performance.html#L187) | `sub-admin-reports-inbox-performance-2` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/invoices.html:25`](../templates/admin/reports/invoices.html#L25) | `sub-admin-reports-invoices-1` | Yes | Verified | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Implemented; validate | — |
| [`templates/admin/reports/mrr.html:54`](../templates/admin/reports/mrr.html#L54) | `sub-admin-reports-mrr-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/ncc_complaints.html:134`](../templates/admin/reports/ncc_complaints.html#L134) | `sub-admin-reports-ncc-complaints-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/ncc_filing_mappings.html:54`](../templates/admin/reports/ncc_filing_mappings.html#L54) | `sub-admin-reports-ncc-filing-mappings-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/ncc_pack.html:35`](../templates/admin/reports/ncc_pack.html#L35) | `sub-admin-reports-ncc-pack-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/network.html:199`](../templates/admin/reports/network.html#L199) | `sub-admin-reports-network-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/new_services.html:23`](../templates/admin/reports/new_services.html#L23) | `sub-admin-reports-new-services-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/operational.html:66`](../templates/admin/reports/operational.html#L66) | `sub-admin-reports-operational-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/regional_performance.html:156`](../templates/admin/reports/regional_performance.html#L156) | `sub-admin-reports-regional-performance-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/regional_performance.html:175`](../templates/admin/reports/regional_performance.html#L175) | `sub-admin-reports-regional-performance-2` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/revenue.html:82`](../templates/admin/reports/revenue.html#L82) | `sub-admin-reports-revenue-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/revenue_categories.html:46`](../templates/admin/reports/revenue_categories.html#L46) | `sub-admin-reports-revenue-categories-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/revenue_per_plan.html:24`](../templates/admin/reports/revenue_per_plan.html#L24) | `sub-admin-reports-revenue-per-plan-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/statements.html:23`](../templates/admin/reports/statements.html#L23) | `sub-admin-reports-statements-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/support_csat.html:44`](../templates/admin/reports/support_csat.html#L44) | `sub-admin-reports-support-csat-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/support_csat.html:51`](../templates/admin/reports/support_csat.html#L51) | `sub-admin-reports-support-csat-2` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/tax.html:53`](../templates/admin/reports/tax.html#L53) | `sub-admin-reports-tax-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/tax.html:78`](../templates/admin/reports/tax.html#L78) | `sub-admin-reports-tax-2` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/tax.html:103`](../templates/admin/reports/tax.html#L103) | `sub-admin-reports-tax-3` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/technician.html:72`](../templates/admin/reports/technician.html#L72) | `sub-admin-reports-technician-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/ticket_sla.html:86`](../templates/admin/reports/ticket_sla.html#L86) | `sub-admin-reports-ticket-sla-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/upcoming_charges.html:96`](../templates/admin/reports/upcoming_charges.html#L96) | `sub-admin-reports-upcoming-charges-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |
| [`templates/admin/reports/usage_by_plan.html:31`](../templates/admin/reports/usage_by_plan.html#L31) | `sub-admin-reports-usage-by-plan-1` | Yes | Review | [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Not assessed | — |

### Admin · Resellers (2)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/resellers/detail.html:209`](../templates/admin/resellers/detail.html#L209) | `sub-admin-resellers-detail-1` | Yes | Review | [`app/web/admin/resellers.py`](../app/web/admin/resellers.py) | Not assessed | — |
| [`templates/admin/resellers/index.html:36`](../templates/admin/resellers/index.html#L36) (data_table call) | `sub-admin-resellers-index-macro-1` | Yes | Review | [`app/web/admin/resellers.py`](../app/web/admin/resellers.py) | Not assessed | — |

### Admin · Sales (9)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/sales/_dashboard_data.html:92`](../templates/admin/sales/_dashboard_data.html#L92) | `sub-admin-sales-dashboard-data-1` | Yes | Review | [`app/web/admin/sales.py`](../app/web/admin/sales.py) | Not assessed | — |
| [`templates/admin/sales/lead_intake/index.html:16`](../templates/admin/sales/lead_intake/index.html#L16) | `sub-admin-sales-lead-intake-index-1` | Yes | Review | [`app/web/admin/lead_intake.py`](../app/web/admin/lead_intake.py) | Not assessed | — |
| [`templates/admin/sales/leads/index.html:128`](../templates/admin/sales/leads/index.html#L128) | `sub-admin-sales-leads-index-1` | Yes | Review | [`app/web/admin/sales.py`](../app/web/admin/sales.py) | Not assessed | — |
| [`templates/admin/sales/pipelines/index.html:129`](../templates/admin/sales/pipelines/index.html#L129) | `sub-admin-sales-pipelines-index-1` | Yes | Review | [`app/web/admin/sales.py`](../app/web/admin/sales.py) | Not assessed | — |
| [`templates/admin/sales/quotes/detail.html:190`](../templates/admin/sales/quotes/detail.html#L190) | `sub-admin-sales-quotes-detail-1` | Yes | Review | [`app/web/admin/sales.py`](../app/web/admin/sales.py) | Not assessed | — |
| [`templates/admin/sales/quotes/index.html:99`](../templates/admin/sales/quotes/index.html#L99) | `sub-admin-sales-quotes-index-1` | Yes | Review | [`app/web/admin/sales.py`](../app/web/admin/sales.py) | Not assessed | — |
| [`templates/admin/sales/sales_orders/detail.html:143`](../templates/admin/sales/sales_orders/detail.html#L143) | `sub-admin-sales-sales-orders-detail-1` | Yes | Review | [`app/web/admin/sales.py`](../app/web/admin/sales.py) | Not assessed | — |
| [`templates/admin/sales/sales_orders/index.html:106`](../templates/admin/sales/sales_orders/index.html#L106) | `sub-admin-sales-sales-orders-index-1` | Yes | Review | [`app/web/admin/sales.py`](../app/web/admin/sales.py) | Not assessed | — |
| [`templates/admin/sales/sales_orders/index.html:155`](../templates/admin/sales/sales_orders/index.html#L155) | `sub-admin-sales-sales-orders-index-2` | Yes | Review | [`app/web/admin/sales.py`](../app/web/admin/sales.py) | Not assessed | — |

### Admin · Service Requests (1)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/service_requests/index.html:95`](../templates/admin/service_requests/index.html#L95) | `sub-admin-service-requests-index-1` | Yes | Verified | [`app/web/admin/service_requests_queue.py`](../app/web/admin/service_requests_queue.py) | Implemented; validate | — |

### Admin · Support (2)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/support/assignment_rules/index.html:25`](../templates/admin/support/assignment_rules/index.html#L25) | `sub-admin-support-assignment-rules-index-1` | Yes | Review | [`app/web/admin/support_assignment_rules.py`](../app/web/admin/support_assignment_rules.py) | Not assessed | — |
| [`templates/admin/support/tickets/_table.html:16`](../templates/admin/support/tickets/_table.html#L16) | `sub-admin-support-tickets-table-1` | Yes | Review | [`app/web/admin/support_tickets.py`](../app/web/admin/support_tickets.py) | Not assessed | — |

### Admin · Surveys (1)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/surveys/index.html:53`](../templates/admin/surveys/index.html#L53) | `sub-admin-surveys-index-1` | Yes | Verified | [`app/web/admin/surveys.py`](../app/web/admin/surveys.py) | Implemented; validate | — |

### Admin · System (33)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/system/_audit_table.html:7`](../templates/admin/system/_audit_table.html#L7) | `sub-admin-system-audit-table-1` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/_import_mapping.html:25`](../templates/admin/system/_import_mapping.html#L25) | `sub-admin-system-import-mapping-1` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/config/direct_bank_transfer.html:40`](../templates/admin/system/config/direct_bank_transfer.html#L40) | `sub-admin-system-config-direct-bank-transfer-1` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/config/nas_types.html:13`](../templates/admin/system/config/nas_types.html#L13) | `sub-admin-system-config-nas-types-1` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/config/payment_methods.html:13`](../templates/admin/system/config/payment_methods.html#L13) | `sub-admin-system-config-payment-methods-1` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/config/tax.html:13`](../templates/admin/system/config/tax.html#L13) | `sub-admin-system-config-tax-1` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/config/templates.html:13`](../templates/admin/system/config/templates.html#L13) | `sub-admin-system-config-templates-1` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/config/walled_garden.html:70`](../templates/admin/system/config/walled_garden.html#L70) | `sub-admin-system-config-walled-garden-1` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/config/walled_garden.html:265`](../templates/admin/system/config/walled_garden.html#L265) | `sub-admin-system-config-walled-garden-2` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/control_plane.html:65`](../templates/admin/system/control_plane.html#L65) | `sub-admin-system-control-plane-1` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/customer_connection_types.html:36`](../templates/admin/system/customer_connection_types.html#L36) | `sub-admin-system-customer-connection-types-1` | Yes | Review | [`app/web/admin/customer_connection_types.py`](../app/web/admin/customer_connection_types.py) | Not assessed | — |
| [`templates/admin/system/email.html:189`](../templates/admin/system/email.html#L189) | `sub-admin-system-email-1` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/export_tool.html:245`](../templates/admin/system/export_tool.html#L245) | `sub-admin-system-export-tool-1` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/export_tool.html:305`](../templates/admin/system/export_tool.html#L305) | `sub-admin-system-export-tool-2` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/geocode_tool.html:65`](../templates/admin/system/geocode_tool.html#L65) | `sub-admin-system-geocode-tool-1` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/health.html:237`](../templates/admin/system/health.html#L237) | `sub-admin-system-health-1` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/health.html:289`](../templates/admin/system/health.html#L289) | `sub-admin-system-health-2` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/import_payment_batch_reversal_confirm.html:49`](../templates/admin/system/import_payment_batch_reversal_confirm.html#L49) | `sub-admin-system-import-payment-batch-reversal-confirm-1` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/import_run_detail.html:73`](../templates/admin/system/import_run_detail.html#L73) | `sub-admin-system-import-run-detail-1` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/import_runs.html:17`](../templates/admin/system/import_runs.html#L17) | `sub-admin-system-import-runs-1` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/import_wizard.html:153`](../templates/admin/system/import_wizard.html#L153) | `sub-admin-system-import-wizard-1` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/import_wizard.html:188`](../templates/admin/system/import_wizard.html#L188) | `sub-admin-system-import-wizard-2` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/legal/index.html:78`](../templates/admin/system/legal/index.html#L78) | `sub-admin-system-legal-index-1` | Yes | Review | [`app/web/admin/legal.py`](../app/web/admin/legal.py) | Not assessed | — |
| [`templates/admin/system/permissions.html:52`](../templates/admin/system/permissions.html#L52) | `sub-admin-system-permissions-1` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/restore_tool.html:55`](../templates/admin/system/restore_tool.html#L55) | `sub-admin-system-restore-tool-1` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/roles.html:28`](../templates/admin/system/roles.html#L28) | `sub-admin-system-roles-1` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/scheduler.html:21`](../templates/admin/system/scheduler.html#L21) | `sub-admin-system-scheduler-1` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/secrets.html:72`](../templates/admin/system/secrets.html#L72) | `sub-admin-system-secrets-1` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/service_teams/index.html:41`](../templates/admin/system/service_teams/index.html#L41) | `sub-admin-system-service-teams-index-1` | Yes | Review | [`app/web/admin/service_teams.py`](../app/web/admin/service_teams.py) | Not assessed | — |
| [`templates/admin/system/ticket_settings.html:129`](../templates/admin/system/ticket_settings.html#L129) | `sub-admin-system-ticket-settings-1` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/ticket_settings.html:315`](../templates/admin/system/ticket_settings.html#L315) | `sub-admin-system-ticket-settings-2` | Yes | Review | [`app/web/admin/system.py`](../app/web/admin/system.py) | Not assessed | — |
| [`templates/admin/system/users/_table_content.html:5`](../templates/admin/system/users/_table_content.html#L5) | `sub-admin-system-users-table-content-1` | Yes | Verified | [`app/web/admin/system.py`](../app/web/admin/system.py) | Implemented; validate | SQL cross-source count/sort/identity page before bounded credentials/MFA/roles; shared shell and source-qualified bulk-action scope. Seven fast/architecture/render cases and one mixed-source migrated PostgreSQL test pass. Authenticated browser checks remain pending. [Design](designs/SYSTEM_USER_DIRECTORY_PAGING.md). |
| [`templates/admin/system/whats_new/index.html:83`](../templates/admin/system/whats_new/index.html#L83) | `sub-admin-system-whats-new-index-1` | Yes | Verified | [`app/web/admin/system_whats_new.py`](../app/web/admin/system_whats_new.py) | Implemented; validate | — |

### Admin · Vendors (5)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/vendors/as_built_review_detail.html:50`](../templates/admin/vendors/as_built_review_detail.html#L50) | `sub-admin-vendors-as-built-review-detail-1` | Yes | Review | [`app/web/admin/vendor_operations.py`](../app/web/admin/vendor_operations.py) | Not assessed | — |
| [`templates/admin/vendors/index.html:62`](../templates/admin/vendors/index.html#L62) | `sub-admin-vendors-index-1` | Yes | Verified | [`app/web/admin/vendors.py`](../app/web/admin/vendors.py) | Implemented; validate | — |
| [`templates/admin/vendors/invoice_review_detail.html:30`](../templates/admin/vendors/invoice_review_detail.html#L30) | `sub-admin-vendors-invoice-review-detail-1` | Yes | Review | [`app/web/admin/vendor_operations.py`](../app/web/admin/vendor_operations.py) | Not assessed | — |
| [`templates/admin/vendors/quote_review_detail.html:29`](../templates/admin/vendors/quote_review_detail.html#L29) | `sub-admin-vendors-quote-review-detail-1` | Yes | Review | [`app/web/admin/vendor_operations.py`](../app/web/admin/vendor_operations.py) | Not assessed | — |
| [`templates/admin/vendors/routes.html:35`](../templates/admin/vendors/routes.html#L35) | `sub-admin-vendors-routes-1` | Yes | Review | [`app/web/admin/vendor_routes.py`](../app/web/admin/vendor_routes.py) | Not assessed | — |

### Admin · Workqueue (2)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/admin/workqueue/_right_now.html:22`](../templates/admin/workqueue/_right_now.html#L22) | `sub-admin-workqueue-right-now-1` | Yes | Review | [`app/web/admin/workqueue.py`](../app/web/admin/workqueue.py) | Not assessed | — |
| [`templates/admin/workqueue/_section.html:17`](../templates/admin/workqueue/_section.html#L17) | `{{ workqueue_table_id }}` | Yes | Review | [`app/web/admin/workqueue.py`](../app/web/admin/workqueue.py) | Not assessed | — |

### Customer portal (10)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/customer/billing/arrangement_detail.html:88`](../templates/customer/billing/arrangement_detail.html#L88) | `sub-customer-billing-arrangement-detail-1` | Yes | Review | [`app/web/customer/routes.py`](../app/web/customer/routes.py) | Not assessed | — |
| [`templates/customer/billing/arrangements.html:67`](../templates/customer/billing/arrangements.html#L67) | `sub-customer-billing-arrangements-1` | Yes | Review | [`app/web/customer/routes.py`](../app/web/customer/routes.py) | Not assessed | — |
| [`templates/customer/billing/index.html:214`](../templates/customer/billing/index.html#L214) | `sub-customer-billing-index-1` | Yes | Review | [`app/web/customer/routes.py`](../app/web/customer/routes.py) | Not assessed | — |
| [`templates/customer/billing/invoice.html:108`](../templates/customer/billing/invoice.html#L108) | `sub-customer-billing-invoice-1` | Yes | Review | [`app/web/customer/routes.py`](../app/web/customer/routes.py) | Not assessed | — |
| [`templates/customer/billing/receipt.html:59`](../templates/customer/billing/receipt.html#L59) | `sub-customer-billing-receipt-1` | Yes | Review | [`app/web/customer/routes.py`](../app/web/customer/routes.py) | Not assessed | — |
| [`templates/customer/service-orders/index.html:35`](../templates/customer/service-orders/index.html#L35) | `sub-customer-service-orders-index-1` | Yes | Review | [`app/web/customer/routes.py`](../app/web/customer/routes.py) | Not assessed | — |
| [`templates/customer/services/change_requests.html:44`](../templates/customer/services/change_requests.html#L44) | `sub-customer-services-change-requests-1` | Yes | Review | [`app/web/customer/routes.py`](../app/web/customer/routes.py) | Not assessed | — |
| [`templates/customer/services/speedtest.html:65`](../templates/customer/services/speedtest.html#L65) | `sub-customer-services-speedtest-1` | Yes | Review | [`app/web/customer/routes.py`](../app/web/customer/routes.py) | Not assessed | — |
| [`templates/customer/support/index.html:38`](../templates/customer/support/index.html#L38) | `sub-customer-support-index-1` | Yes | Review | [`app/web/customer/routes.py`](../app/web/customer/routes.py) | Not assessed | — |
| [`templates/customer/usage/_content.html:512`](../templates/customer/usage/_content.html#L512) | `sub-customer-usage-content-1` | Yes | Review | [`app/web/customer/routes.py`](../app/web/customer/routes.py) | Not assessed | — |

### Public (1)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/public/network/graph.html:27`](../templates/public/network/graph.html#L27) | `sub-public-network-graph-1` | Yes | Review | [`app/web/public/network_graphs.py`](../app/web/public/network_graphs.py) | Not assessed | — |

### Reseller portal (10)

| UI table source | Table key | Picker | Owner/query | Render source | Progress | Open issue / evidence |
| --- | --- | --- | --- | --- | --- | --- |
| [`templates/reseller/accounts/index.html:45`](../templates/reseller/accounts/index.html#L45) | `sub-reseller-accounts-index-1` | Yes | Review | [`app/services/web_reseller_routes.py`](../app/services/web_reseller_routes.py) | Not assessed | — |
| [`templates/reseller/accounts/invoice_detail.html:104`](../templates/reseller/accounts/invoice_detail.html#L104) | `sub-reseller-accounts-invoice-detail-1` | Yes | Review | [`app/services/web_reseller_routes.py`](../app/services/web_reseller_routes.py) | Not assessed | — |
| [`templates/reseller/accounts/invoice_detail.html:151`](../templates/reseller/accounts/invoice_detail.html#L151) | `sub-reseller-accounts-invoice-detail-2` | Yes | Review | [`app/services/web_reseller_routes.py`](../app/services/web_reseller_routes.py) | Not assessed | — |
| [`templates/reseller/accounts/invoices.html:34`](../templates/reseller/accounts/invoices.html#L34) | `sub-reseller-accounts-invoices-1` | Yes | Review | [`app/services/web_reseller_routes.py`](../app/services/web_reseller_routes.py) | Not assessed | — |
| [`templates/reseller/accounts/tickets.html:32`](../templates/reseller/accounts/tickets.html#L32) | `sub-reseller-accounts-tickets-1` | Yes | Review | [`app/services/web_reseller_routes.py`](../app/services/web_reseller_routes.py) | Not assessed | — |
| [`templates/reseller/billing/index.html:198`](../templates/reseller/billing/index.html#L198) | `sub-reseller-billing-index-1` | Yes | Review | [`app/services/web_reseller_billing.py`](../app/services/web_reseller_billing.py) | Not assessed | — |
| [`templates/reseller/billing/index.html:253`](../templates/reseller/billing/index.html#L253) | `sub-reseller-billing-index-2` | Yes | Review | [`app/services/web_reseller_billing.py`](../app/services/web_reseller_billing.py) | Not assessed | — |
| [`templates/reseller/dashboard/index.html:157`](../templates/reseller/dashboard/index.html#L157) | `sub-reseller-dashboard-index-1` | Yes | Review | [`app/services/web_reseller_routes.py`](../app/services/web_reseller_routes.py) | Not assessed | — |
| [`templates/reseller/dashboard/index.html:243`](../templates/reseller/dashboard/index.html#L243) | `sub-reseller-dashboard-index-2` | Yes | Review | [`app/services/web_reseller_routes.py`](../app/services/web_reseller_routes.py) | Not assessed | — |
| [`templates/reseller/reports/revenue.html:130`](../templates/reseller/reports/revenue.html#L130) | `sub-reseller-reports-revenue-1` | Yes | Review | [`app/services/web_reseller_routes.py`](../app/services/web_reseller_routes.py) | Not assessed | — |

## Excluded from the operational UI checklist

| Source or category | Reason |
| --- | --- |
| [`admin/network/network-devices/index.html`](../templates/admin/network/network-devices/index.html) (4 tables) | No template render reference found; legacy source. |
| [`admin/network/onts/_service_ports_diagnostics.html`](../templates/admin/network/onts/_service_ports_diagnostics.html) (1 table) | No render or include reference found. |
| [`components/ui/ledger.html`](../templates/components/ui/ledger.html) (1 table) | Ledger macro has no discovered call site. |
| Shared `data_table`, `data_grid`, and `list_table` definitions (3 tables) | Their call sites are counted above; definitions are not separate screens. |
| Design-system examples (3 tables) | Mounted internal demonstration page, not an operational record list. |
| Headerless key/value or empty-state tables (4 tables) | Visible presentation markup, not record grids with selectable columns. |
| Generated document and email tables (10 emitters) | PDF, statement, receipt and email HTML, outside the web record-grid contract. |
| [`app/web/admin/reports.py`](../app/web/admin/reports.py) | Generated regulatory pack print table, outside the interactive grid contract. |
| [`static/js/dynamic-table-config.js`](../static/js/dynamic-table-config.js) | Browser grid builder has no in-repo `data-dynamic-table` mount. |
| [`static/js/admin/network_map_v2.js`](../static/js/admin/network_map_v2.js) and [`app/web/admin/network_olts_inventory.py`](../app/web/admin/network_olts_inventory.py) | Fixed before/after or key/value evidence. |

The source scan found 409 template/macro table occurrences before these exclusions. The operational list is 393. The 14 non-template `<table>` emitters from the earlier file were also reviewed; they are not operational UI record grids.
