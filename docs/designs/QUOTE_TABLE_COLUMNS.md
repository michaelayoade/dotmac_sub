# Quote main-list columns

The `/admin/sales/quotes` table consumes `ui.table_view_policy`. Its approved
catalog contains 27 fields from the bounded Quote page and the already batched
Subscriber and Lead labels. Each catalog key has an explicit table cell
renderer. Notes, free-text review reasons, arbitrary metadata, and line-item
collections are excluded.

The seven existing defaults remain Quote, Subscriber, Lead, Status, Total,
Expires, and Created. Quote is required. Created retains its server-owned sort
link when visible; other picker fields do not become sortable. Quote detail,
creation, and acceptance workflows are unaffected.

## Admin and staff choices

The `sales.quote_table_columns` typed JSON setting stores ordered allowed
fields and ordered defaults. The Settings Hub **Table Columns** page presents
Quotes alongside Customers, Support Tickets, Projects, and Leads. Settings
writes use the existing permission admission, audited owner command, code
allowlist, and optimistic fingerprint. An administrator may select any of the
27 approved fields as defaults; the initial seven preserve the current table.

Staff select and reorder allowed fields through the shared picker. The browser
saves a view per principal and table, intersects it with the current admin
allowlist on each load, and offers Reset to restore admin defaults. Disabled
fields have no cells or values in the server response. Error and empty states
use the active column count.

The existing sales query owner retains Quote filtering, sorting, pagination,
summary values, access scope, and tenant scope. Quote PDF export is a separate
document command and is unaffected by table column selection.

## Validation

Focused tests cover the registered catalog, seven defaults, admin policy
validation, explicit cell renderers, disabled-value omission, sort preservation,
and picker behavior across filter navigation.
