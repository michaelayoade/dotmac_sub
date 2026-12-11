# Materials / Vendor / ERP Owner Chain

**Status:** ERP submission redesign in implementation (2026-08-10)
**System of record:** Sub (contextual need, field eligibility, consumption evidence); Dotmac ERP (items, warehouses, stock, serials, issuance, and refusal)
**Decision owner:** Michael

ERP-channel requests leave Sub immediately with no separate Sub approval. Requests may originate from a ticket, project, project task, or work order, and work-order linkage is optional. Manual-channel requests are permanently excluded from ERP delivery. ERP outcomes return through a signed idempotent webhook, with scheduled status reconciliation as fallback. The production activation sequence is in `docs/runbooks/MATERIAL_REQUEST_ERP_CUTOVER.md`.

## Contract

```text
ticket / project / project task requires material
  -> assigned native work order selected   [context projection; one owner]
  -> material request submitted            [operations.material_dependencies]
  -> ERP issue requested                  [receipted consumer -> durable outbox]
  -> cancellation requested               [Sub cancellation_pending -> durable outbox]
  -> cancellation confirmed               [ERP cancelled observation -> Sub canceled]
  -> ERP issue observed                   [polling write-back, fail-atomic]
  -> material allocated                   [allocation rows + fulfilled output]
  -> field consumption verified           [operations.material_consumption]
vendor invoice approved                   [operations.vendor_purchase_invoice_records]
  -> ERP payables export                  [receipted consumer -> durable outbox]
  -> ERP payables observation             [polling projection + observed output]
vendor quote approved                     [operations.vendor_project_records]
  -> ERP purchase-order outbox intent     [integration.procurement_purchase_order_cutover]
  -> ERP purchase order accepted          [durable outbox response write-back]
vendor project completed                  [operations.vendor_project_lifecycle]
  -> PO-backed ERP payables export        [receipted consumer -> durable outbox]
  -> ERP payables observation             [polling projection + observed output]
```

Typed outputs stage atomically with each owning transition:
`field_material_request.approved` / `.cancellation_requested` / `.fulfilled`,
`field_material.consumption_recorded`, `vendor_project.completed`,
`vendor_purchase_invoice.approved` / `.payment_observed`. The
`MaterialsLifecycleProjectionHandler` delivers the completion and approval
outputs to receipted consumers (`events.owner_outputs`), so each
ERP-transport enqueue commits atomically with its unique
`(consumer, event_id)` receipt — replacing the previous swallowed
best-effort enqueue whose only trace was a metadata breadcrumb.

## Boundaries

- Staff manage service-work-order material dependencies in Sub at
  `/admin/operations/material-requests`. Ticket, project, project-task, and
  work-order detail pages expose the same request through the work order's
  native relationships and open the form scoped to eligible field work.
  Creation requires an active technician assignment and records one submitted
  request against the native work-order ID; it does not create parallel
  ticket/project/task request records. Staff may then approve, reject, or
  cancel it. Approval emits the existing durable
  `field_material_request.approved` output for ERP delivery.
- The staff workspace accepts the configured ERP warehouse code but does not
  query ERP tables, reserve stock, choose serials, or expose local issue and
  fulfil actions. ERP remains the owner of availability, serial allocation,
  issuance, and refusal; Sub displays only the observed support reference and
  outcome projected through the existing adapter.
- The material item control is a permission-scoped server-backed typeahead.
  It searches only active, Sub-eligible ERP catalogue projections by name, SKU,
  or category, returns a bounded result set, and submits only the canonical item
  UUID. Additional request lines initialize independent typeahead controls and
  never preload the complete ERP catalogue into the page.
- ERP failures remain durable pending deliveries in the `field_erp_sync`
  outbox (8-attempt dead-letter). Sub never infers issuance or payment;
  ERP outcomes return only through the fail-atomic write-back and polling
  observations (`refresh_material_request_statuses`,
  `refresh_purchase_invoice_statuses`) — legitimate observation of
  ERP-owned reality, not drift repair.
- Material-status reconciliation orders active ERP requests by
  `last_reconciled_at NULLS FIRST, id`, processes a bounded page, and advances
  freshness through the typed ERP observation command even when status is
  unchanged. The per-request observation timestamp is therefore the durable
  rotation cursor: successfully observed rows cannot permanently hide newer
  in-flight requests, and every consequence still belongs to
  `operations.material_dependencies`.
- A technician or authorized staff member may cancel a draft, submitted,
  ERP-accepted, or pending-stock request. Manual drafts cancel immediately.
  ERP-backed requests move to `cancellation_pending` and emit a receipted,
  idempotent cancellation outbox intent. Only ERP's `CANCELLED` observation
  makes the request `canceled`; if ERP reports `ISSUED` concurrently, issuance
  wins and Sub creates the normal allocation evidence. This prevents Selfcare
  or the field app from claiming that ERP-owned stock was canceled before ERP
  confirms it.
- Vendor project completion is the automatic payables determinant for PO-backed
  vendor work. The consumer creates one system-approved vendor purchase invoice
  from the approved quote when no active vendor invoice already exists, then
  enqueues the ERP purchase-invoice request against
  `installation_projects.procurement_order_reference`. Existing draft or
  submitted vendor invoices are not overwritten; staff can resolve them through
  the normal review path. The ERP payload carries the configured
  `vendor_purchase_invoice_erp_tax_profile` so ERP applies the same purchase
  invoice tax profile operators select when invoicing manually from a PO.
- Purchase-order origination cuts over once, atomically. The bounded typed
  cutover command locks the `purchase_order` and `purchase_invoice` ownership
  rows plus every explicitly reviewed installation/vendor target, verifies the
  approved quote anchor and a fresh unique ERP supplier observation, changes
  only those provider bindings, assigns both flows to Selfcare, and stages stable
  `po-ip-{installation_id}` outbox rows with one audit record. Any invalid target
  rolls back the complete batch. ERP delivery occurs only after commit. Once an
  ERP PO reference exists, the existing project-completion consumer queues its
  approved vendor invoice; the repair owner recovers eligible completions whose
  event was receipted before cutover. Historical quote approvals are never
  replayed through the ordinary approval hook; operators must use the reviewed
  procedure in `docs/runbooks/PURCHASE_ORDER_ERP_CUTOVER.md`.
- The material-request detail page shows the current single-writer owner,
  durable outbox state, attempt count, last error, ERP reference, and observed
  outcome. Pending deliveries retry automatically with their stable
  idempotency key. Until `sync_flow_ownership.material_request` is explicitly
  cut over from `crm` to `sub`, the page states that Sub will not deliver.
- Delivery and status schedules are enabled by validated ERP capability
  bindings. The retired `dotmac_erp_sync_enabled` setting is not a runtime gate.
- `operations.material_consumption` (app/services/field/materials.py) is
  now a registered owner (left the shrink-only writer baseline): monotonic,
  allocation-capped consumption evidence with a typed output.
- The vendor material-release and advance lifecycles keep their existing
  typed events; their ERP transport does not exist yet
  (`apply_provider_outcome` / `apply_payables_observation` have no
  production caller) — building it is a new integration, deferred, not a
  chaining conversion.
- Materials timers deferred: the ERP boundary is covered by durable
  pending deliveries; an "approved but never issued" escalation timer is a
  candidate once an escalation consumer is defined.

## Staff creation page contract

- Audience and job: authorized field-operations staff describe one contextual
  material need and submit its eligible ERP item lines without issuing stock.
- Authority: `operations.material_dependencies` owns submission eligibility and
  state; `operations.material_catalog` owns eligible item and warehouse
  projections. The route and template only render those owner-provided facts.
- First viewport: breadcrumb, task-specific title, contextual source, work-order
  scope, priority, warehouse, fulfillment channel, notes, and requested items.
- Primary action: one submit action at the end of the form. ERP issuance and
  technician assignment remain separate owner actions.
- Responsive projection: the form uses the same centered editor width, label,
  control, validation, section-divider, and footer-action conventions as other
  admin editors. Two-column fields and material lines stack without losing
  context, required-field meaning, or the primary action.

## Requester-owned field history and repair

The field app's material list is requester-owned history, not an assignment or
global operations queue. `operations.material_dependencies` resolves ownership
from any exact requester link recorded on the request: technician profile,
canonical Person Party, or authenticated SystemUser. Reassignment or completion
of the related work order never removes the request from its requester's list.
The live query starts from the authenticated SystemUser and includes every exact
linked identity without requiring an active technician profile. It returns an
authoritative total before pagination. The field app labels the list **My
requests (N)**, preserves that personal-history destination for users who also
have manager capabilities, and refreshes list/detail state from the API. Request
cards use the owner-provided contextual label; they do not invent an operational
request number from a UUID.

The requester read model exposes the complete local lifecycle vocabulary and
the facts Sub actually owns: contextual identifiers and label, request and ERP
support status, rejection reason, and recorded submission, approval, rejection,
issue, and fulfilment timestamps. It does not infer stock, approval quantities,
or issue quantities that remain owned by the back-office system.

Alembic revision `587_field_request_requester_history` is the bounded repair
for older requests created before the durable SystemUser link was consistently
recorded. It fills identity only through an exact technician-profile,
SystemUser, or unique Person Party binding and adds indexes for the three-way
history lookup. Ambiguous rows remain unchanged and hidden. The migration is
idempotent, never changes request lifecycle or ERP state, and never replays a
material request. `operations.material_dependencies` remains the repair owner;
the migration is its one-time deployment adapter.


## Partial ERP issues for existing Self-Care requests (23 September 2026)

ERP remains the only stock/serial/issuance authority. The material owner accepts
`fulfillment_version=1` snapshots on both the signed webhook and status-read
adapter. Each line carries sequence, item_code, requested_qty, issued_qty,
out_of_stock and the original serial selection. Requests are correlated by
source UUID and ERP ID/number; lines match the saved SKU, never relationship
iteration order. Version 1 requires an aware ERP updated_at and every line.

The owner projects cumulative issued quantities into
`FieldMaterialRequestItem.metadata.erp_fulfillment`; original quantity and
request identity remain unchanged. A missing projection means **unknown**, not
zero. Existing rows are populated by the normal bounded status poll, without
request recreation, an age cutoff, or a stock replay. The source timestamp is
stored separately from the last reconciliation attempt. Stale snapshots do not
regress quantities; inconsistent, incomplete or mismatched snapshots fail closed.

For backward compatibility, the local lifecycle remains `pending_stock` during
partial fulfillment and the owner exposes `fulfillment_status=partially_issued`.
No work-order allocation or fulfilled event is emitted until every original line
is fully issued or explicitly removed by the ERP under the version 2 contract.
Only issued quantities are allocated. Cancellation is disabled once any stock is issued; a racing
ERP partial issue takes precedence over a cancellation request. Status-only
legacy delivery acknowledgements cannot overwrite a quantity-bearing snapshot.

The staff detail page shows requested, issued, removed and outstanding quantities.
The field API/mobile show requested, issued and outstanding quantities and
out-of-stock state. They never post stock. Deploy this accepting
consumer before the companion ERP producer because the legacy webhook rejects
unknown fields. Existing already-terminal requests with inconsistent stock
history require separate authorized reconciliation; do not reopen or recreate them.

Legacy rows retaining the migration-time manual channel default may receive ERP
observations only when their existing dotmac_erp support reference matches the
verified ERP ID or request number. This does not rewrite fulfillment-channel
intent or enroll unlinked manual requests. Identity and complete quantity-snapshot
validation still run in the same material owner.

## Material request catalogue refresh and queue contract

The staff creation form offers **Sync items** beside **Add line** to principals
with `operations:material_request:write`. The CSRF-protected POST runs the
existing ERP inventory capability adapter with a typed `RefreshMaterialCatalog`
command and `items_only=True`. ERP observations enter the sole
`operations.material_catalog` projection owner. The route returns completion
only after the owner commits, with a typed projection outcome serialized at the
web boundary. The browser disables repeated clicks while the request runs and
refreshes unselected item searches without discarding entered request lines.
Failures retain the previous catalogue and offer retry; capability credentials
and ERP payloads never reach the browser. Staff principal attribution flows
through `CommandContext` to the catalogue owner.

New active ERP items are automatically eligible for requests on all catalogue
imports. Existing explicit eligibility choices remain authoritative; inactive
ERP items cannot be selected. Item-only refresh never imports warehouse facts
or stock quantities and never changes requested quantities or fulfillment.
Full scheduled imports still refresh items and warehouses every 24 hours.

The request queue searches case-insensitive literal project numbers/codes,
ticket numbers, and work order references, including direct and linked task or
work order context. Search and status apply before counting and pagination.
The old `work_order` URL parameter is accepted as a search alias. Results sort
by creation time then UUID descending. Page sizes are 10, 25 (default), 50 and
100; unsupported sizes fall back to 25 and out-of-range pages clamp to the last
page. Previous/Next preserve search, status and page size. Filter submissions
start at page 1. Both queue and detail use the material read model's badge
variant: issued/fulfilled are success, canceled/rejected/sync failures are error,
and partial issue/pending stock/cancellation pending are warning.

## Out-of-stock line removal (8 December 2026)

ERP may close an out-of-stock line's unissued remainder without deleting the
original request or posting stock. `fulfillment_version=2` extends the complete
ERP observation with cumulative `removed_qty` on every line. Version 1 remains
accepted with zero removed quantity. The material owner requires
`issued_qty + removed_qty <= requested_qty`, refuses decreasing removed or issued
quantities, and derives outstanding quantity from the original request less
both cumulative outcomes. ERP `ISSUED` is valid only when some stock was issued
and every line is either issued or explicitly removed. Work-order material
allocation uses issued quantities; removed quantities are never allocated.
The field API keeps its existing response shape: it exposes the resulting
outstanding quantity but no separate removed-quantity field. The admin detail
uses the owner's internal view to show the removed amount explicitly.
Deploy the Sub consumer before enabling the ERP producer's removal action.
