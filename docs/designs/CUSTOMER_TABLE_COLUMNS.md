# Customer main-list columns

The `/admin/customers` list is a consumer of a main-list column policy.
`ui.table_view_policy` owns the explicit catalog in `app/services/table_views.py`.
The catalog contains fields that `ui.customer_list_projection` already returns
for a bounded page and that the customer list template explicitly knows how to
render. A field is never derived from an ORM attribute name or a browser key.

## Effective view

The `subscriber.customer_table_columns` setting, written through the audited
`control.settings_form_updates` owner, contains ordered `allowed_columns` and
ordered `default_columns`. Its typed JSON validator requires unique, supported
keys; default keys must be allowed, and Customer must remain present. The
Settings Hub's **Table Columns** card opens `/admin/system/table-columns`.
The page selects a registered module, currently Customers, and uses the same
editor for each module's policy. It requires `system:settings:read` to view and
`system:settings:write` to save. It uses the owner's optimistic fingerprint to
refuse a stale editor submission. The former customer-specific GET URL redirects
to the Customers section of the shared page. The policy key is omitted from the
generic Subscriber settings editor so the shared page is its only admin form.

The customer route reads the effective policy after `customer:read` admission.
It passes only allowed columns to its HTML fragment. Cells for disabled columns
are absent from the response. The browser picker saves one staff principal's
ordered visible keys for the stable `admin-customers` table key on that device.
Every render intersects saved keys with the current allowed catalog. Removed
fields disappear immediately; newly allowed fields enter the menu unchecked
for an existing custom view. Reset uses the current admin defaults. The
checkbox selection column remains fixed and does not count as a business field.
The Customer column retains a connectivity indicator. The default NAS /
Location option is a composite column containing access details; its component
facts can also be offered as separate columns. The settings editor labels these
composite behaviors so removing a separate option is not mistaken for removing
the same fact from a grouped column.

The full page can defer the bounded list, and HTMX swaps recreate the picker
with the same table key. Search, filters, sort, pagination, counts, and export
remain with the customer list owner. The picker does not change export scope or
make arbitrary fields sortable. Optional fields are presentation state; because
the current picker needs a cell for every allowed field in a page, enabling
more fields does not reduce list query work. Measure the bounded page as more
expensive derived fields are proposed.

The catalog registry also serves Support Tickets and can accept another module
key later, such as Projects. Each module provides its own approved field definitions, typed
policy setting, permission gate, bounded row projection, and cell renderers.
It then appears as another section on the same Table Columns page. The shared
picker and settings editor consume that contract.

## Validation

Focused tests verify that an admin cannot submit unsupported fields or a
default outside the allowed set, and that disabled field values are absent
from the rendered customer fragment. Browser acceptance should cover user
reordering, reset, HTMX swaps, mobile scrolling, and bulk selection. Full
integration and migration suites remain the repository publication gate.
