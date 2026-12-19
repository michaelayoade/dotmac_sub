# Lead main-list columns

The `/admin/sales/leads` table consumes `ui.table_view_policy`. Its approved
catalog contains 30 fields from a bounded Lead page, the existing batched
contact, pipeline, stage, and owner lookups, and explicit template renderers.
Free-text notes, metadata, relationship collections, and origin-capture
evidence are excluded from this list catalog.

The seven existing business defaults remain Lead, Contact, Status, Estimated
Value, Source, Pipeline / Stage, and Owner. Lead is required and includes the
title and mobile contact hint. Actions stays fixed at the right edge of each
row, outside the column picker. The board and detail pages are unaffected.

## Admin and staff choices

The `sales.lead_table_columns` typed JSON setting stores ordered allowed fields
and ordered defaults. The Settings Hub **Table Columns** page presents Leads
alongside Customers, Support Tickets, and Projects. Settings writes use the
existing permission admission, audited owner command, code allowlist, and
optimistic fingerprint. Any of the 30 approved fields may be selected as a
default; the initial seven preserve the current desktop view.

Staff can choose and reorder allowed fields through the shared picker. The
browser saves a view per principal and table, intersects it with the current
admin allowlist on each load, and offers Reset to restore admin defaults.
Disabled fields have no cells or values in the server response. Error and
empty states use the active column count plus the fixed Actions column.

The existing sales query owner retains Lead filtering, sorting, pagination,
summary values, access scope, and tenant scope. This main list has no CSV
export; the separate sales lead performance report remains independent.

## Validation

Focused tests cover the registered catalog, seven defaults, admin policy
validation, explicit cell renderers, disabled-value omission, and fixed row
actions. Browser acceptance covers picker selection, ordering, reset, and
filter navigation.
