# Customer Region Source of Truth

`gis.customer_regions` owns named customer-region records and their manually
linked NAS devices. The Region Configuration editor uses the shared NAS
typeahead to add and remove links. Each save enters `execute_owner_command`
once, locks the region row, replaces its links, and stages
`customer_region.changed` in the same transaction.

## Admin page contract

`/admin/customer-regions` is a settings editor for staff with
`gis:area:write`; `gis:map:view` users can inspect it. The first view shows
region name, state, and linked NAS names. The primary action saves a named
region and its selected NAS set. Row actions edit or disable a region. The
NAS picker reuses the existing searchable typeahead; selected devices can be
removed before saving. The picker includes inactive NAS devices because a
subscription can still reference one. The owner validates names, colors, and
NAS identities. The page reports validation errors without inventing an assignment.

A customer belongs to every active region linked to a configured NAS on any of
their subscriptions. Subscription provisioning NAS is the authoritative input;
active RADIUS sessions and geocoded addresses do not assign regions. A customer
with no matching subscription NAS is Unassigned. Membership is resolved on each
query. SQL membership and the deterministic Python resolver must return the
same set. Repair is an idempotent rerun because assignment is not persisted.

Regional customer counts can include the same customer in multiple rows.
Customer-wide invoice and payment amounts are divided equally among that
customer's regions so total money is not duplicated. The unassigned row owns
amounts for customers with no mapped region. Network maps may still use service
coordinates for point markers, but no longer draw region circles.

The regional report's Active Services metric counts active subscriptions using
each subscription's NAS region links. An active subscription whose NAS has no
active region appears in the Unassigned service count even if its customer has
another mapped subscription. One subscription may appear in several region
rows when its NAS is linked to several regions; the top total counts it once.

Migration 713 copies each legacy single-NAS link into the membership table and
allows region rows without coordinates. Legacy geometry columns remain in the
database as rollback evidence, but no application writer or resolver reads them.
Before deployment, operators should review existing regions and map every NAS
that belongs to each region; a legacy circle cannot infer those links. Confirm
customer-list memberships and regional financial totals in staging before
acceptance. Contract removal of inert geometry columns follows verified cutover.

## Operator verification

1. Record existing regions and their configured single NAS links before the
   migration. The migration copies those links; all other NAS membership must
   be assigned manually in the editor.
2. In staging, add and remove NAS links on a test region and confirm that the
   customer list and regional report change on the next query.
3. Check one customer with subscriptions on two linked NAS devices: the
   customer must appear in both regions and outside Unassigned. Check a
   customer with no linked NAS: that customer must appear in Unassigned.
4. Compare report currency totals before accepting staging. Each customer's
   invoice and payment amount is divided by their number of matching regions.
5. Keep legacy geometry data until membership and report verification is
   complete; rollback of application code after creating geometry-free regions
   requires a separate compatibility plan.
