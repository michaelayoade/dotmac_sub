# Project main-list columns

The `/admin/projects` table is the Projects consumer of `ui.table_view_policy`.
Its code-approved catalog contains 31 fields from bounded Project rows,
batched staff and service-team labels, and the already loaded customer label.
Descriptions, arbitrary metadata, and relationship collections are excluded.
The nine existing table defaults remain Project, Customer, Type, Region,
Status, Priority, Manager, Due, and Created. Project and Created are required;
the Project cell includes the project number and name. The other Kanban and
Gantt views keep their current projections.

## Admin and staff choices

The `projects.project_table_columns` typed JSON setting stores ordered allowed
fields and ordered defaults. The Settings Hub's **Table Columns** page shows a
Projects tab alongside Customers and Support Tickets. The settings write uses
the existing audited owner, permission admission, code allowlist, and optimistic
fingerprint. Projects may use any of its 31 approved fields as defaults; the
initial nine preserve the current table. Staff choose and reorder fields through the shared picker; their view
is saved per principal and table in browser storage. Reset restores the current
admin defaults, and an HTMX result swap reapplies the saved view.

The picker writes `project_columns` as an export transport cookie. The CSV
export follows the selected order, intersects requested columns with the
current admin allowlist, and always includes Project and Created. A direct
export without a browser choice uses the current admin defaults. The export
retains its existing result limit and filter scope. The list's search, sort,
pagination, permissions, and tenant scope remain with `ui.project_list_projection`.

## Validation

Focused tests cover the registered catalog, nine defaults, explicit cell and
CSV renderers, disabled-value omission, export policy, and the shared settings
route. Browser acceptance should cover field selection and ordering, reset,
HTMX refresh, and the exported headers.
