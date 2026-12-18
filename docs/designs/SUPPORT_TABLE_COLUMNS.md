# Support ticket main-list columns

The `/admin/support/tickets` results table is the Support consumer of
`ui.table_view_policy`. Its code-approved catalog contains 26 fields from the
bounded `ui.support_ticket_list_projection` and explicit table cell renderers.
Long-form descriptions, attachments, and arbitrary model attributes are not
list options. The existing eight visible defaults remain Ticket ID, Ticket
Type, Priority, Status, Customer Name, Assigned Technician, Due Date, and
Opening Date. Ticket ID is required. Its cell also includes the title; Due
Date retains the canonical SLA breach indicator.

## Admin and staff choices

The `support.ticket_table_columns` typed JSON setting stores ordered allowed
fields and ordered defaults. The audited `control.settings_form_updates` owner
writes it through the Settings Hub's **Table Columns** page, alongside the
Customers module. Settings read and write permissions, the code allowlist,
required Ticket ID, and an optimistic value fingerprint apply to the Support
section exactly as they do to Customers.

The shared picker in the results fragment offers only allowed fields. One
staff principal's ordered visible choices live in browser storage for the
`admin-support-tickets` table key. Each render intersects those choices with
the current admin policy. Reset uses current defaults. The old filter-bar
checkbox picker and its browser cookie writer are removed. The same table
fragment is used for full and HTMX result refreshes, so a swapped page gets a
new picker and re-applies the stored view. Bulk selection stays fixed outside
the business column order.

Support's CSV export already follows selected columns. The shared picker
continues to set the `ticket_columns` cookie solely as an export transport;
the export owner clamps requested and cookie columns to the effective admin
allowlist and falls back to admin defaults. Filtering, sort capabilities,
pagination, totals, ticket audience, RBAC, and tenant scope remain with the
support list owner. The new optional cells use fields or batched labels already
present in the page projection, including its service-team options. The
export uses the same approved catalog and explicit per-field serializers.

## Validation

Focused tests cover policy validation, explicit renderers, disabled-value
omission, HTMX fragment ownership, and export allowlist behavior. Browser
acceptance should cover add/reorder/reset, outside close, an HTMX filter swap,
horizontal scrolling on mobile, bulk selection, and the exported headers.
