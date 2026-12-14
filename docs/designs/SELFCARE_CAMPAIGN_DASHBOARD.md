# Selfcare campaign dashboard

Status: ready for design review. Production adoption requires the authority
cutover and verification below.

## First release

The first release has three views with one All Businesses / Fiber / Cloud
filter. The pilot is the Christmas hosting offer to eligible Fiber customers.

| View | Operator job | Main content |
| --- | --- | --- |
| Growth Overview | Decide what requires attention | Activations against target, campaign cohort drop-off, and clickable queues with an owner. Report paid add-ons separately from free hosting activation. |
| Sales Pipeline | Resolve the next issue on an order or lead | One work queue. Fiber shows coverage, quote, and installation. Cloud shows registration, order, payment when due, and provisioning. Rows show the current stage, time waiting, owner, and next action. |
| Campaigns | Create, monitor, and improve a campaign | Audience, conversion goal, delivery and engagement, upcoming work, rule editor, and observed outcomes after each follow-up. |

The first engineering slice is a read-only campaign list and detail page in
the adoption rehearsal. Create, preview, schedule, cancel, and publish follow
after command and delivery parity is proven.

## Initial automation editor

Campaigns → Automation uses an ordered list of rules and a form for editing
each rule. The first release supports drag-and-drop reordering where sequence
order matters, with Move up and Move down buttons for keyboard and touch
access. Both controls edit the same draft order. A node-and-connector canvas
is deferred. The form captures a trigger, optional
delay, eligibility conditions, action, and exit criteria. Example triggers
include audience entry, delivery failure, engagement, registration, order,
payment, provisioning result, activation, opt-out, and renewal due. Offer
reusable templates for acquisition follow-up, Fiber sales handoffs, Cloud
checkout and provisioning follow-up, onboarding, renewal, and cross-sell.
Enable templates as their authoritative event sources become available.

| Milestone or condition | Default pilot behavior |
| --- | --- |
| Eligible audience entry | Queue the offer after checking eligibility and consent. |
| Temporary failure or hard bounce | Take the transport-owned retry or suppression path. |
| Click without registration | Recheck registration after the configured wait and send the signup guide if eligible. |
| Registration without order or unpaid checkout | Offer checkout help or send a reminder when an amount is due. |
| Reply or assistance request | Assign to Sales or CX and pause acquisition reminders where configured. |
| Provisioning delay or failure | Route the exception to Cloud Support and show it in the Sales Pipeline. |
| Verified activation | Count one conversion, end acquisition, and start eligible onboarding. |
| Opt-out | Cancel applicable queued promotional work. |
| Renewal or approved cross-sell eligibility | Start the relevant sequence after product and consent checks. |

The frontend previews the rule and its eligible audience before publication.
The campaign command owner validates the draft and activates a revision
through the shared package. Domain owners supply operational facts and own
any requested action, such as assigning a provisioning exception to Cloud
Support. Before a delayed marketing action runs, recheck the current consent
and exit conditions. Verified activation ends acquisition follow-up for the
offer and can start an eligible onboarding sequence.

## Ownership

- `communications.campaigns` is the current Sub owner. The Starter package is
  the proposed owner of campaign revisions, frozen audiences, recipient-step
  progression, normalized observations, and counters under Starter ADR 0056.
- Sub supplies tenant-scoped typed audience candidates from Party, customer,
  and financial queries. Template Studio, Durable Timers, consent, idempotency,
  and outbox use the owners specified in Starter ADR 0056. Sub binds sender and
  delivery adapters and retains Inbox conversation ownership.
- Sales owns conversion decisions. A future WHMCS capability supplies
  registration, payment, and provisioning observations with source and
  occurrence time. A Cloud activation requires successful provisioning for
  the linked WHMCS service. Replayed evidence must yield one activation
  milestone per service. Send confirmation, payment, and activation remain
  independently observable.

## Page contract

| Item | List and detail |
| --- | --- |
| Audience and decision | Tenant-authorized marketing and sales operators inspect campaign progress and decide which campaign needs attention. |
| Identity and reads | Display name and stable campaign ID. Campaign list and detail use package snapshots and counters through a typed Selfcare context query. Delivery evidence comes from the communications delivery owner. A later conversion projection reads Sales milestones and campaign correlation facts. |
| First viewport | List shows name, channel, campaign state, next scheduled send, audience size, and delivery outcomes. Detail shows active revision, progression state, delivery breakdown, and freshness. |
| Table and filters | Filter by campaign state and channel. Sort by update time descending with stable ID as the tie-breaker. Paginate server-side. Show totals for the selected filters. Recipient drill-down is permission-gated and masks addresses by default. |
| Actions | The read-only slice opens campaign detail, recipient evidence, and Notification History when a linked record exists. Later actions use owner-provided eligibility and reason codes. Cancellation requires explicit operator confirmation and a command audit record. |
| States | Distinguish empty audiences, unavailable counts, stale observations, partial provider evidence, load failure, and unauthorized scope. Show the last successful observation time when available. A zero is a measured count. |
| Responsive and audit | Desktop uses a sortable list and detail table. Mobile keeps name, state, delivery summary, and next action visible, with evidence in detail. Audit state changes by tenant, actor, command, and campaign or revision ID. |

## Adoption and first implementation slice

1. Qualify the exact Starter package and kernel pins using the module lineage
   process in Sub ADR 0011. Verify tenant roles and prerequisite effects from
   `app/migration_bindings.py`. The adoption ledger's idempotency and outbox
   storage bindings are evidence of schema availability. Confirm the runtime
   owner for each campaign command, consent decision, and delivery publication
   before enabling shared execution.
2. Build a disposable PostgreSQL rehearsal with the real migration chain.
   Map existing campaigns, steps, sender references, recipients, delivery
   intents, and unsubscribe links. Preserve historical identifiers through
   a durable mapping where needed. Run the bounded backfill twice and compare
   recipient-step counts, status precedence, send windows, and pending sends.
   The rehearsal disables provider delivery.
3. Build the authenticated read-only page against the package read contract
   in the rehearsal. Cover tenant isolation and render pending, failed, and
   delivered recipients. Require matching package counters and evidence for
   the selected campaign. Exercise mobile layout and authorization before the
   production-facing route is enabled.
4. Cut over only with sealed comparison and a reviewed operator runbook.
   Account for the API and unsubscribe routes, Celery scan and batch tasks,
   scheduler and task reliability registrations, and the delivery callback
   in `communication_intents`. Preserve already queued send identity and
   public unsubscribe links. Switch readers and writers together, verify
   pending work, and retire the old write and scan paths. Add architecture
   guards for owner transactions and the retired writers and test retries
   across admission, publication, provider callbacks, and unsubscribe.

The first development acceptance case is one historical campaign with a
delivered recipient, a failed recipient, and a pending nurture step. The
rehearsal must reproduce those outcomes, preserve the pending send identity
on rerun, and show the campaign only in its authorized tenant. Record drift
by campaign and recipient step. The package reconciler owns campaign counter
repair, and any migration mapping discrepancy must be resolved before the
authority switch.

## Pull request sequence

| PR | Deliverable | Review evidence | Version label |
| --- | --- | --- | --- |
| 1 | This design and cutover proposal | Confirm view contracts, pilot rules, authority, and release boundaries. | `version:none` |
| 2 | Package qualification, migration rehearsal, and read-only campaign views | Disposable migrated PostgreSQL, parity report, rerun and tenant-isolation evidence. Provider sending is disabled in rehearsal. | `version:none` while rehearsal-only |
| 3 | Campaign authority cutover and management commands | Sealed comparison, tested rollback boundary, delivery and unsubscribe parity, and retirement guards. | `version:minor` |
| 4 | Unified queue, WHMCS intake, and growth reporting | Repeatable registration, payment and provisioning ingestion, verified customer linking, replay-safe activation, and authorized queue drill-downs. | `version:minor` |
| 5 | Rule editor, drag-and-drop ordering, and pilot automation | Frontend rule preview and publish, keyboard reorder parity, and end-to-end Christmas campaign acceptance. | `version:minor` |

Inspect package capability for conditional rules during qualification. If a
needed contract is missing, land it in Starter before Sub enables that rule.
Sub adapters use typed ports and registered command owners. Each authority
change updates the registry, relationship map, tests, and operator documents.

The release acceptance case follows one eligible Fiber customer through
delivery, click, a signup guide, WHMCS registration and order, a provisioning
exception, and a verified activation. The exception appears with its owner
in the Cloud queue. Activation clears the queue entry, records one conversion
even on event replay, stops acquisition reminders, and starts onboarding.
Shows of payment and provisioning remain distinct. Validate mobile and
keyboard flows, the repository-prescribed checks, and disposable PostgreSQL
integration before publication.
