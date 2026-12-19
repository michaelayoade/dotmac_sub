# Lifecycle and Communications Source of Truth

## Ownership

### Account lifecycle

- `subscriptions.status` is the canonical service lifecycle fact.
- `subscribers.lifecycle_override_*` is the canonical administrative account fact.
- `subscribers.status` and `subscribers.is_active` are materialized projections written only by `account_lifecycle.compute_account_status`.
- Collections owns the inputs that derive `delinquent`; callers cannot assign it.
- Terminal subscription transitions own enforcement-lock cleanup, add-on termination, service-IP release, billing adjustment, and lifecycle events.

Projection order is account override, active service (including collections state), suspended service, blocked/stopped service, pending service, disabled services, then other terminal services. Clearing an override re-runs this derivation.

### Communications

- `communication_intents` records why communication is requested, its audience root, class, channels, schedule, content, sender context, and dedupe key.
- `communication_eligibility` owns the existing `communication_suppressions`
  ledger and the single address/channel eligibility decision. Intent expansion
  consumes that owner; it does not maintain a second suppression model.
- `notifications` is the delivery outbox. Every customer-facing notification points to an intent and identifies its expanded audience.
- Notification templates persist a typed purpose for manual customer-page sends. That purpose selects the category evaluated by account-status policy; automated event categories remain owned by their event specifications.
- `notification_deliveries` and `notifications.status` own provider outcomes.
- `inbox_messages` and `campaign_recipients` are projections linked by `notification_id`; they do not invoke providers.
- Staff attribution on the customer Communications card uses exact bulk receipt
  notification membership or the authenticated principal recorded on an
  outbound Inbox message. `staff_provisioning` resolves the canonical display
  name; automated sends and records without staff evidence remain unlabeled.
- `app.tasks.notifications` is the customer transport consumer. Operational escalation retains its separate durable delivery queue.
- Campaigns own audience, sequence, content, and a canonical sender-key request.
  Email delivery owns sender-key resolution and SMTP configuration; campaigns
  never store relay credentials or override transport configuration.
- `comms.campaign_processing_enabled` is an admission decision owned by
  campaigns. When it is closed, callers cannot create a scheduled campaign or
  move an existing campaign into `scheduled`. It never freezes a campaign or
  sequence that was already admitted.
- Periodic campaign and sequence tasks are permanent drainage. At migration
  cutover, a missing or false admission decision moves existing `scheduled`
  campaigns to explicit `paused` state with evidence; work already `sending`
  continues toward a terminal outcome.

The processing order is:

1. Persist intent or return an existing dedupe-key match.
2. Resolve subscriber or explicit unlinked recipient.
3. Enforce marketing consent and account status.
4. Resolve channels and durable suppression.
5. Expand active non-house reseller recipients when requested.
6. Create outbox rows and linked inbox/campaign projections.
7. Deliver asynchronously and project provider outcomes.

Disabled and canceled subscribers never receive customer communication. Their active reseller can still receive a transactional event concerning the subscriber. Marketing requires subscriber opt-in and is never sent to an unlinked contact without proven identity/consent.

### Surveys

- `communications.surveys` owns Survey content, lifecycle transitions,
  invitations, response validation, and aggregate response metrics.
- Creation always produces a draft. A public slug is routing metadata and does
  not confer public availability.
- Public and invitation response access requires both lifecycle `active` and
  `is_active=true`; expired or questionless Surveys fail closed.
- Ticket-closed and work-order-completed invitations consume committed owner
  events through the event dispatcher. Invitation dedupe is persisted before
  the existing communication-intent owner queues delivery.

## Migration 457

- Adds the native Survey lifecycle, typed trigger, public slug, creator,
  invitation, idempotency, and response-metric columns.
- Preserves legacy Surveys as drafts so deployment cannot accidentally expose
  or automatically distribute old records.
- Does not create invitations, responses, notifications, tickets, work orders,
  or projects during migration or initial Survey creation.

## Migration 411

- Retires scheduler enablement controls for provisioning-compensation retry,
  device-login projection, active-session reconciliation, FUP expiry cleanup,
  and campaign drainage.
- Makes those scheduled tasks permanent so durable work and derived security
  state cannot freeze behind an operational toggle.
- Converts the campaign processing setting to owner-level admission only.
- Removes scheduler database settings for broker and result-backend URLs;
  those remain explicit deployment transport configuration.
- Treats an absent campaign-admission row as closed and pauses existing
  scheduled campaigns before permanent drainage is enabled.

## Migration 277

- Adds explicit subscriber lifecycle override fields.
- Preserves non-`new` subscriptionless account states as migration overrides.
- Preserves terminal account/service conflicts as overrides for reconciliation.
- Adds durable intents and notification/inbox lineage. The suppression table is
  retained from migration 273 and is not recreated or owned by this migration.
- Backfills active legacy outbox rows (`queued`, `sending`, and retryable `failed`) one-to-one into intents.
- Backfills normalized email hard-bounce suppressions from communication logs and delivery records.

## Prohibited writes

- No module outside `account_lifecycle.py` assigns subscriber or subscription status.
- CRM-reported status is retained as source metadata and cannot overwrite Sub lifecycle truth.
- Campaign and inbox services cannot call email, SMS, push, or WhatsApp providers directly.
- A customer notification without an intent is wrapped into one by the notification owner before an outbox row is created.
- Delivery timing has one precedence rule: an explicit `send_at` is preserved;
  otherwise `immediate` delivery is due now and bypasses automatic quiet-hours
  deferral, while `normal` and `batch` customer delivery continue to respect
  quiet hours. The resolved timing source is persisted in notification metadata
  for operator diagnosis.
- The notification queue UI and health signals distinguish future-scheduled
  rows from due queued rows. Only due rows older than the configured stale
  threshold produce backlog findings.

## Durable customer bulk-message receipts

`communications.customer_bulk_messages` owns admission, replay, preparation
leases, failure evidence, and status for manual customer bulk sends. The existing
`system_jobs` unique `(job_type, job_id)` constraint is the migrated persistence
boundary: this owner exclusively writes `job_type=customer_bulk_message` rows.
The receipt is the durable dispatch outbox, not a Celery result projection.
No new schema is introduced. The typed `BulkMessageSpec` binds confirmation to
current scope and impact; `BulkSendReceipt` persists the specification, actor,
canonical fingerprint, attempts, counts, and resulting notification identifiers.
Filtered previews accept the customer list's `region_id` scope, including the
empty and `unassigned` values. An empty region is omitted from the canonical
fingerprint so receipts admitted before this filter was typed remain replayable.

Acceptance commits before the best-effort worker wakeup. Broker unavailability
therefore returns accepted status, never an instruction to submit another send.
Repeated actor/request UUIDs return the existing receipt before rechecking current
facts; changed specifications fail closed. A permanent 60-second drain dispatches
accepted rows and recovers preparation leases older than 15 minutes. Row locks
and skip-locked execution exclude overlapping workers. Preparation is bounded to
three attempts; permanent scope/template drift fails without automatic resending.
Materialization and receipt completion share one owner transaction. The evaluator
is a typed flush-only participant; template-registry synchronization is not run
as a side effect of preview/admission. Existing communication-intent deduplication
continues to own per-recipient replay. Notification delivery/retry remains owned
by the existing delivery outbox consumer.

Every receipt transition stages `customer_bulk_message.changed` version-1
record-only audit evidence in the same transaction, containing only the request
UUID, state and attempt. Dispatch work is represented by the receipt row itself.
Receipt status is a fresh owner query, scoped to the authenticated principal
that admitted the send and send permission. This includes staff system users,
whose principal ID is not a subscriber ID. Delivery counters come from its
linked notifications; retryable failed attempts remain pending, and
provider-submitted messages remain distinct from delivered messages. Missing
receipts and denied access never imply an accepted send. A stale preparation
lease is the drift signal; the permanent receipt drain is the idempotent repair
path and this owner is the repair owner.

### Customer send status page contract

Both the admin Customers list and customer detail screen serve operators sending
confirmed template messages. A shared status panel supports the decision whether
to wait, investigate failure, or start a new send. Its first-viewport information
is receipt state, intended counts, live delivery counts, a send reference and a
Check status action. The backend receipt/query owner provides all state meaning.
The browser saves its UUID before submission, retains it across uncertain
responses/reload, and checks the receipt after a lost or malformed confirmation.
It never retries a POST automatically. A same-interaction retry uses the same
UUID; starting a new confirmed interaction gets a new UUID only after previous
acceptance is known. An unresolved earlier interaction blocks changed-message
submission. Loading, explicit rejection, unknown outcome, preparing, queued,
failed preparation, pending provider confirmation and terminal delivery counts
remain distinct. The responsive panel uses an ARIA live status and a keyboard
accessible Check status button; receipt payloads/customer lists are not stored
in browser storage. Audit investigation is through the request UUID.

Browser receipt requests explicitly ask for JSON and read the shared API error
envelope (`code`, `message`, `details`, and `request_id`). Authentication and
permission failures keep the saved send reference and explain the required
operator action; they must not look like an ordinary login-page response.
An unavailable receipt keeps the original reference unresolved; a temporary
gap must not invite a second send. Conflicts and transport failures also keep
the original reference until its receipt can be checked.

JSON requests rejected by CSRF protection or authentication return the shared
JSON error envelope; browser form requests continue to receive the existing
HTML error or login response. The browser checks the response content type
before parsing it. An HTML or malformed response keeps the saved UUID and
checks the authoritative receipt; it never displays a JSON parser error or
retries the confirmation automatically.

### Rollout and existing work

Drain pre-change `materialize_customer_bulk_message` tasks before deploying this
transport change: legacy tasks carry payload JSON, whereas new tasks carry a
receipt UUID. Verify existing delivery outbox rows continue draining; do not
recreate old sends to manufacture receipts. For a historic ambiguous browser
response, correlate task acceptance and notification lineage in logs before
sending again. Never infer whole-campaign success from a worker SUCCESS event.

After rollout, verify the permanent `customer_bulk_message_outbox` schedule is
present/enabled and the generic worker consumes the `celery` queue. For stuck
receipts, restore worker/broker/database health and let the drain recover the
same UUID; terminal preparation failures require a new preview and explicit
operator confirmation. Do not directly edit receipt status, delete dedupe keys,
or replay provider sends. Verify deployed uniqueness/concurrency and rollback
on PostgreSQL migrated to the repository head before publication.

The typed evaluation participant lives in
`app/services/customer_bulk_message_evaluation.py`; customer scope and rendering
helpers remain private collaborators in the customer adapter module. The receipt
owner calls this participant directly. Its module has one declared owner, and
the permanent dispatcher and materializer both declare receipt-based reliability
contracts in `app/services/task_reliability.py`.


## Bulk message history projection

The Notification Queue breadcrumb links to Templates; Notification History links
back through Templates and Queue, and opens Bulk history. This history
is a separate read-only screen at `/admin/notifications/bulk-message-history`.
The message title opens its details; there is no separate Action column. At
desktop widths the full table fits without horizontal scrolling. Narrower
widths combine secondary details into the message cell and may scroll if needed.
Both history routes require notification read and customer send permissions and
an authenticated staff principal. Authorized staff can see all bulk-send
receipts, regardless of which staff member initiated them. Personal receipt
status checks remain actor-scoped. Each history row and detail names the sender
from the canonical staff account and retains the recorded sender UUID; if that
account is unavailable, only the recorded UUID is shown.

`communications.customer_bulk_messages` owns typed history queries, rows and
recipient detail. Receipt identifiers bind sends to notifications; no template/time
heuristic reconstructs historic sends. Notification state owns current outcomes;
active confirmed delivery observations supply timestamps. Provider-submitted
messages remain awaiting confirmation; retryable failures remain pending. Missing
linked notification evidence fails closed rather than suggesting completion.
The history Accepted count includes only receipt-linked recipients whose current
notification status is submitted after provider acceptance; queued, sending,
and retrying recipients are excluded. Delivered remains a separate confirmed count.

Each send is one row. Intended recipients use receipt matched_count. Outcome
counts deduplicate audience/subscriber identity (falling back to normalized address)
and prioritize delivered, active work, submitted, failed, canceled. Suppressed and
skipped counts remain separate receipt facts. Counts are recipients, never attempts.
Template names are current labels; persisted template UUID and request UUID
are stable provenance. Unavailable templates retain their identifiers.

History filters by template/reference search, channel, derived status and inclusive
UTC request-date range before pagination. Stable order is requested time then UUID.
Metadata filters and exact counts execute in PostgreSQL. With no derived-status
filter, receipts are paged before expanding membership. SQL window functions
select one authoritative outcome per recipient, and aggregates return scalar
summaries. Delivery confirmation lookups run only for the selected receipt page.
A derived-status filter necessarily aggregates the metadata-matching receipt set
in PostgreSQL to obtain an exact filtered count; it does not load those recipients
into Python or query their delivery observations before selecting the page.

Details use SQL deduplication, filtering, count and LIMIT/OFFSET. A separate scalar
aggregate describes the entire send. Only page recipients are returned; full
receipt payloads, notification bodies and recipient-ID arrays are not returned
by history queries. Per-statement freshness can differ during active delivery;
refresh recomputes from current evidence. Rows remains below each table.

Missing links and malformed receipt metadata become Incomplete evidence rows.
Unreliable outcome totals and aggregate timestamps are unknown, never zero or
successful. A damaged receipt does not hide other sends, including across page
boundaries. Details show only available authoritative recipient observations and
an explicit reconciliation warning. Structured logs carry only the reference and
evidence error code. Bulk history navigation requires customer-send permission;
the destination retains both permissions and requires a staff principal.

Migration 715 registers the existing SystemJob model with the aggregate, creates
the typed ledger only where absent, and adds concurrent receipt-scope and delivery-lookup indexes. Its
predecessor and fresh-baseline rehearsals, load profiles and recovery procedure
are documented in docs/runbooks/BULK_HISTORY_QUERY_RECOVERY.md. PostgreSQL tests
measure 1,000 sends / 100,000 notifications / 300,000 delivery observations and
a 10,000-recipient send, asserting the selected-page evidence plan and delivery
index use. The tests use the real Alembic chain, never metadata-created schema.


Freshness is query-time with no-store HTTP responses. Reloading the page
deterministically rebuilds from receipts and delivery evidence;
no projection writes or sends occur. Missing receipt links or count parity are drift
signals. The bulk-message owner repairs receipt/materialization evidence through
its existing drain; delivery repairs remain with the notification owner. Historic
sends without receipts are unavailable and must never be resent to create history.


### Local validation for bulk history (2026-12-16)

Repository-wide Ruff lint and formatting, Bandit, targeted owner type checks,
manifest generation/validation, nine isolated unit cases and twenty focused
architecture guards passed. The isolated unit harness uses SQLite only as the
non-authoritative fast lane. Synthetic template previews were checked at 1440px
and 390px: the table scrolls horizontally on mobile without page overflow.

Full unit/application and integration acceptance remain unverified locally:
standard conftest cannot import the missing pinned private `dotmac-billing`
package; installed Kernel is 0.1.0a27 rather than pinned 0.1.0a107. Poetry, make,
and import-linter are absent, and no disposable TEST_DATABASE_URL is configured.
A type check following the installed application's imports also reports existing
TemplateResponse signature errors under its mismatched dependency environment.
Run all prescribed CI checks in the pinned development environment before
publication. No deployment or transport was exercised by these local checks.


Recipient pagination follow-up: twelve isolated fast-unit cases and twenty
focused architecture guards passed, including filtered page boundaries, empty
results, cross-actor denial and summary totals independent of filters. Ruff,
owner type checks and focused Bandit also passed. Full application/integration
checks retain the dependency/database blockers above. Updated full-layout
synthetic templates rendered, but the browser transport was unavailable for a
fresh interactive check of the new detail controls.


## Customer communications history read boundary

`communications.customer_history_projection` owns the typed customer-scoped
notification and imported communication history query. The admin customer page
delegates the read and renders its bounded result. Direct outbound email with no
subscriber link is shown only when its normalized recipient address uniquely
belongs to this customer. Staff names require an unambiguous bulk receipt or
outbound Inbox actor and resolve from the canonical staff account. The page is
rebuilt on every read from committed evidence; no history cache or adapter-local
database query is used. Missing links and conflicting attribution are drift
signals for the notification and bulk receipt owners to investigate.
