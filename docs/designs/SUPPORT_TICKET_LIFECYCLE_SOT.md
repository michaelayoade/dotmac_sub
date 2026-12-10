# Support Ticket lifecycle source of truth

Status: implemented

## Canonical owner

`support.ticket_lifecycle` (`app.services.support`) is the only lifecycle
writer. The retired `support.tickets` architecture name has no registry entry
and must not appear as an owner, dependency, or client contract.

The lifecycle owner controls, in one root owner command:

- Ticket creation, native identity, customer/Lead binding, and ticket number;
- guarded status transitions and their resolved/closed timestamps;
- team, technician, manager, coordinator, and additional-assignee state;
- comments, explicit mentions, attachment metadata, and the official timeline;
- explicit customer-publication decisions for descriptions, comments, and their
  attachments;
- links, duplicate evidence, merges, and merged-source immutability;
- resolution requests, active confirmation capabilities, confirmation, disputes,
  and automatic confirmation after the configured grace period;
- best-effort CSAT request creation for closed resolution cycles; and
- transactionally staged audit records, domain events, notifications, and SLA
  consequences.

The admin infrastructure form evaluates a typed duplicate-candidate query on
submission before manual or asset creation. Candidates are active, open tickets
for the selected inventory asset (via the authoritative outage-ticket link) or
the same normalized manual infrastructure name. A similar title or description
produces a 409 warning with ticket links. A second submission with an explicit
override records the candidates and decision in Ticket metadata. The outage
owner still reuses the one canonical ticket for the latest open or confirmed
outage on an asset; a similarity override cannot create another ticket for that
same incident. Manual names are operator observations, not inventory identity.
Replaying a manual creation request key skips the warning for its own ticket;
the ticket owner still rejects a changed request payload. Candidate evidence is
excluded from the idempotency fingerprint because it can change between retries.

Local attachment metadata crosses the lifecycle boundary as typed
`AttachmentMeta`. Its `stored_file_id` is the private `StoredFile` UUID used by
authorized admin and portal streaming routes; the storage key is evidence and
must not replace that identity. Legacy or imported metadata may lack the UUID,
but every new local upload must preserve it through comment creation.

The bearer-authenticated customer content route
`GET /api/v1/me/support/tickets/{ticket_id}/attachments/{file_id}` consumes
`CustomerTicketAttachmentQuery` through the existing support read projection.
It refreshes and locks the exact Ticket before checking its subscriber owner,
then reuses the canonical customer-visible attachment resolver against fresh
comment and active file state. Internal descriptions/comments, unrelated files,
deleted metadata and missing objects all return the same safe not-found result.
The owner consumes bytes within the existing 5MiB support-upload limit, closes
provider resources before returning and revalidates visible/active scope after
provider I/O. The adapter returns authenticated bytes with attachment disposition,
`Cache-Control: private, no-store` and `X-Content-Type-Options: nosniff`; it never
returns a storage key, public URL or general file grant. The legacy portal
stream remains available through the same visibility policy.

Adapters may create/close sessions and map `DomainError` values. They do not
commit lifecycle changes. Every public mutation enters
`execute_owner_command` once on a transaction-free session; nested helpers use
`flush()` only.

## Configuration and policies

### Resolution evidence

Every new closure requires resolution notes of at least 50 characters after
trimming surrounding whitespace, recorded by an active
canonical staff principal within the lifecycle owner's transaction. This applies
to direct closure, the legacy `resolved` alias, API updates, bulk operations and
automation. Missing evidence refuses closure rather than inventing an outcome.
The detail-page closure dialog calls the typed `CloseTicketCommand`, freshly
checks staff admission, the configured operator status subset, ticket activity
and the submitted resolution cycle. Notes and status commit atomically.

`TicketResolutionNote` is immutable evidence, with the exact staff principal,
canonical display name, command ID, timestamp and ticket resolution cycle.
Leaving closed or pending confirmation for another nonclosed status advances
the cycle. A previous cycle's notes cannot justify another closure. The request
for customer confirmation pins the exact note; customer/grace closure checks
that pin alongside the existing completion basis. Confirmation and grace timers
never fabricate staff notes. Historical pending requests without pinned notes
remain pending until staff issue a new request. Existing closed tickets remain
unchanged, and the UI identifies historical closures without notes.

`ticket_resolution_notes.history` is an internal typed projection of the
immutable evidence; it is read fresh, has no cache or secondary writer, and can
be rebuilt by querying that evidence. A missing current-cycle note or mismatched
request pin is the drift signal. The lifecycle owner repairs it through a fresh
staff resolution request, never by editing old evidence or backfilling invented
notes. Workflow settings `support_resolution_notes_max_length` and
`support_resolution_notes_help_text` own the shared UI/service policy. See the
[migration and operator runbook](../runbooks/SUPPORT_TICKET_RESOLUTION_NOTES.md).

`support.ticket_vocabulary` owns the closed typed `TicketStatus` vocabulary and
terminal-state semantics consumed by both lifecycle and configuration. It is a
pure value boundary and owns no Ticket or configuration rows.

`closed` is the only Ticket status meaning that the reported issue has been
resolved. The retired stored value `resolved` is accepted only as a legacy
admission alias and is canonicalized to `closed` before any write or response.
Migration 517 repairs matching Ticket rows plus exact status fields in operator
configuration and automation JSON; it does not rewrite Ticket timestamps,
timeline records, tags, comments, attachments, metadata, or audit history.

Merge is not a Ticket lifecycle status. Merging source A into target B stores A
as canonical `canceled` and records B in A's `merged_into_ticket_id`; that
relation makes A immutable and projects the user-facing `Merged` label and
target link. An ordinary canceled Ticket has no merge relation and continues to
display `Canceled`. The merge command moves the existing merge-owned timeline,
assignment, attachment, and link information to B and records system timeline
evidence on both sides. Migration 551 backfills exact legacy `merged` rows to
`canceled`, repairs a missing relation from existing `TicketMerge` evidence
where possible, rebinds already-moved private attachments to the target and
clears their source metadata, removes the retired configured choice, and
disables automation rules that would otherwise reinterpret merge as ordinary
cancellation.

`support.ticket_configuration` owns operator-managed status choices,
priorities, types, routing inputs, service-team membership configuration, and
priority/type SLA targets. It may only expose statuses from the ticket
vocabulary owner. `support.ticket_region_projection` resolves the current
selectable region choices from the configured region option values. Configured
regions are the sole source of truth: Ticket rows are historical observations
and must not expand the selectable vocabulary.

The operator-selectable subset contains only canonical typed `TicketStatus`
values. The configuration owner and admin adapters canonicalize legacy
`resolved` input to `closed` before storage or response. Admin selection crosses
the typed `OperatorTicketStatusSelection` /
`OperatorTicketStatusSelectionOutcome` resolver owned by ticket configuration.
Admin create, edit, quick-status, bulk-update, automation, list-filter, and
advanced-filter controls consume that one subset. A Ticket whose canonical
current status is later removed from the configured subset remains displayable
and may preserve that unchanged value while another field is edited; the UI
presents it as a non-selectable current value. Canceled tickets are returned
only by the exact `canceled` list filter. Default and `not_closed` list scopes
exclude canonical `canceled`; `not_closed` also excludes canonical `closed`.
The admin ticket-list quick statuses are All, Open, Closed, and Not closed; the
basic status select also omits Canceled. Exact `canceled` URLs remain supported
for audit and reconciliation, so relation-backed merged sources remain in that
scope and never reappear as active work.

Regional routing configuration is replaced through the typed
`TicketConfigurationUpdate` command. Region keys are normalized to lowercase.
A completely blank routing row is ignored, but assignment data without a Region
is rejected. The settings page keeps stale saved staff or team selections
visible and labels them inactive or unavailable so an administrator can repair
the rule. The new-ticket page receives only the current typed regional Manager
projection and previews it when the Manager field is empty. That preview never
overwrites a manual selection and is disabled in edit mode. The lifecycle owner
re-resolves the rule and remains the only writer of final Ticket assignments.

Assignment is split deliberately:

- `support.ticket_assignment_rule_configuration` owns typed assignment rules;
- `support.ticket_assignment_evaluation` evaluates active rules and owns only
  its locked round-robin cursor; it returns an immutable `AssignmentResult`;
- the Ticket owner rechecks and applies the proposed team/person consequence.

Assignment is part of the ordinary ticket lifecycle update authority.
`support:ticket:update` admits human changes to status, priority, description,
`assigned_to_person_id`, `technician_person_id`,
`ticket_manager_person_id`, the legacy `site_coordinator_person_id`,
`service_team_id`, and `assignee_person_ids`. Ticket creation may also carry an
initial assignment under the existing `support:ticket:create` gate. Adapters do
not resolve a separate assignment permission, and the lifecycle owner does not
consume assignment-specific authorization evidence.

Automatic assignment recommendations are observations or proposals, not
writes from the rule engine. The ticket lifecycle owner may apply an accepted
proposal inside its root command, and manual auto-assignment is an ordinary
human ticket update action guarded by `support:ticket:update`.

The retired `support:ticket:assign` permission is removed from current RBAC
seed data and cleaned from deployed grant tables by migration. Historical
migrations may still mention it because they preserve the already-applied
schema history, but current code no longer creates, grants, checks, or depends
on that permission.
The legacy ticket automation-rule engine (`support_ticket_automation_rules`)
was retired; the table and ORM model remain until a later migration drops them.
Automation now lives only in the Automation Center.

Manual-review identity evidence fails closed for sensitive assignment. A policy
never becomes a lifecycle writer merely because its proposal is accepted.

Customer-portal creation uses a distinct, typed configuration resolution.
`support.ticket_configuration` resolves the first active Service Team whose
name matches exactly after case normalization, in this order:
`Customer Experience`, then `System Admin`, then intentional unassignment.
The resolver consumes native Service Team identity from
`operations.service_team_lifecycle`; it does not own or hard-code team UUIDs.

The portal validates Region against the same current canonical region
projection rendered by the admin ticket form. It passes that canonical value
and the typed team resolution into `support.ticket_lifecycle`.
The region projection is recomputed from workflow configuration and distinct
non-empty Region values on active Tickets in the caller's current database
transaction; it has no cache or stale fallback. Re-reading is its idempotent
rebuild path, and form-context parity tests are its drift signal.
The database normalizes configured and observed values to a trimmed lowercase
identity, deduplicates the combined inputs, and orders the result by region
value ascending before it reaches forms and filters. Ticket list, count,
summary, and export queries compare that same normalized identity, so legacy
case variants such as `Garki` and `garki` remain one operational cohort even
before stored values are repaired.
`TicketCreationRoutingMode.preserve_requested_team` then prevents assignment
rules and `assign_team` creation automation from replacing either the resolved
team or the intentional unassigned result. Other creation automation continues
to run. Other ticket creation adapters retain the default
`evaluate_policy` mode.

The lifecycle owner persists Region and final team state and stages assignment
notifications, audit evidence, and the `ticket.created` event in its root
transaction. Audit and event evidence include the creation routing mode and
final team identifier, including a null identifier for intentional
unassignment. Standard (non-silent) creation also stages the bounded
`support.ticket.created` Automation Center event with the operator tenant,
Ticket UUID, and normalized priority. It does not invoke Automation Center
assignment inline.

When the Automation Center capability is later enabled, its declared
service-team action enters `support.ticket_lifecycle` through the typed
`AssignTicketServiceTeamFromAutomationCommand`. The command locks and verifies
the active Service Team, retains event/rule-version/step provenance in audit
evidence, and uses the stable runtime command identity for replay. It does not
give the Automation Center direct Ticket writes.

The admin create form passes the typed
`TicketCreationAcknowledgementMode.customer_email` intent to the lifecycle
owner. After the Ticket, number, routing, audit, and event evidence are staged,
the owner requests one email-only customer acknowledgement using the linked
Subscriber identity. Other create adapters use `none` unless they deliberately
adopt this contract, so API, inbox, integration, and portal behavior does not
change. Missing customer identity or disabled support notifications produces no
email. Queue failure is isolated in an owner savepoint and recorded as durable
Ticket audit evidence without rolling back the Ticket.

Internal operational queues use the closed
`TicketCreationConsequenceMode.silent_internal` path rather than constructing a
Ticket row. The unmatched-radio coordinator is the only approved caller. The
lifecycle participant allocates the human-readable number and stages creation
audit/event evidence, while suppressing assignment policy, SLA clocks,
automation, staff assignment notifications, and customer acknowledgement. A
repeat observation repairs a legacy open queue item whose number is missing and
records that repair in audit/event evidence. The per-radio advisory lock remains
the deduplication authority; the Ticket owner remains the only identity writer.

Automatic radio recovery is a typed `InternalResolutionObservation`, not staff
resolution evidence. The lifecycle participant records an internal timeline
comment and audit event, deduplicated by source, body and resolution cycle.
Registration and matching still complete, while the ticket remains open until
staff enter resolution notes and close it. Repeated observations do not spam
the timeline. The hourly review returns `UnmatchedRadioReviewOutcome` with
explicit counts awaiting notes; the task serializes those counts at its boundary.

Customer-authored public replies have one staff-email consequence owned by the
lifecycle command. After the comment is staged, the owner resolves active
individual assignees from current Ticket assignment fields and queues one email
per distinct staff address in the same transaction. It does not fan out to all
members of the assigned Service Team. When no active individual assignee has an
email address, the customer-scoped branding `support_email` is the single
helpdesk fallback. Internal, staff, system, or customer-identity-mismatched
comments do not trigger this consequence. The durable notification queue owns
post-commit SMTP delivery and retry; transport failure never removes the saved
reply.

Admin comment forms carry a server-generated UUID for each rendered submission.
The lifecycle owner locks the Ticket, then resolves that UUID within the Ticket
before creating any comment, mention, notification, audit, or realtime
consequence. An exact replay returns the original comment; reuse with different
body, visibility, author, attachment, or mention inputs fails as a typed conflict.
The immutable command fingerprint remains stable if the returned comment is later
edited. The nullable historical columns and the database uniqueness constraint
on `(ticket_id, idempotency_key)`
permit pre-cutover rows while arbitrating concurrent first submissions. A newly
rendered form receives a new UUID, so a deliberate second comment remains a new
command. Historical candidates are reported read-only by
`scripts/support/report_historical_duplicate_ticket_comments.sql`; the cutover
does not delete or merge existing comments.

Ticket assignment consequences are independent of the legacy customer-support
notification toggle. Newly assigned direct users and active members of an
assigned Service Team receive an in-app notification and, when an email address
exists, a queued email. The typed assignment request carries the owner command
identity, Ticket UUID, and exact `/admin/support/tickets/{ticket_id}` target;
the staff-notification participant rejects a dashboard-only or external target.
Opening the personal inbox item marks only that user's row read before following
the stored Ticket target. A pre-cutover dashboard-only assignment target is
repaired once from its unambiguous stored ticket reference. Explicit comment
mentions use the same individual and Service Team group semantics and the same
two channels. The retired Site
Project Coordinator column remains readable and filterable on historical
Tickets, but new-ticket input and assignment configuration no longer populate
it.

Staff/team tag tokens on `Ticket.tags` also stage in-app staff notifications
for newly added targets. `person:`, `user:`, and `staff:` tokens address an
individual staff user; `team:` and `group:` tokens address active Service Team
members. The notification links back to the ticket detail page. Ordinary
descriptive tags remain Ticket metadata and do not notify anyone.

Explicit mention identity is stored in `support_ticket_comment_mentions`, not
in display text. Each row names exactly one `SystemUser` or `ServiceTeam`, with
database uniqueness per comment and target; the owner requires the target to be
active when it is newly selected. Create and edit adapters parse browser tokens
into typed `TicketMentionTarget` values; only the Ticket lifecycle owner
validates and writes the final set. An edit locks the
Ticket and comment, replaces the set by delta, notifies only newly added
targets, and records removed targets without sending an "unmentioned"
notification. Saving an unchanged comment therefore produces no repeat email,
push, or Talk consequence. The first new association ID in a command is the
stable notification occurrence identity; recipients resolved through both a
person and a team are deduplicated within that occurrence, and the author is
excluded.

Migration 540 adds the association table without parsing historical `@label`
text. Labels are mutable and non-unique, so such a backfill would invent
identity. Historical text remains visible, while new or deliberately reselected
mentions become authoritative. Re-reading the association rows is the
idempotent rebuild path; the comment-edit delta tests and database target/unique
constraints are the drift signal.

## Related owners

`support.csat` owns durable CSAT request and response records for support
tickets and eligible Team Inbox conversations. The Ticket lifecycle owner
creates one request per closed resolution cycle through an optional participant
path, and customer submissions keep `Ticket.metadata.csat` only as a
compatibility projection. Historical CSAT reporting reads `support_csat_requests`
and its agent/team snapshots, not mutable current Ticket assignment.

`support.ticket_sla_clock` remains the Ticket SLA clock and breach owner.
When it records a breach it also stages the bounded
`support.ticket.sla_breached` Automation Center event; an overdue UI projection
alone never emits that event. `support.ticket_sla_service_consequence` owns the
optional cross-domain consequence that suspends the only active Subscription
linked through the Ticket's canonical customer-account identity. It fails
closed when that identity or service selection is missing or ambiguous and
delegates all lock and access-state writes to `access.subscription_lifecycle`.
`support.ticket_work_order_handoff` remains the only issuance/provenance
boundary into field work. Issuance requires ticket-update and dispatch-write
permission evidence plus an idempotency key. A field result may add internal
timeline evidence, but cannot resolve or close the Ticket.

Support and `communications.team_inbox` remain separate owners. No checked-in
workspace contract approves unification. Existing screens may compose their
read projections, but neither domain may mutate the other or introduce a
competing workspace lifecycle.

External CRM and communications products are observations, transports, or
provenance. Imported identifiers do not own Ticket status, assignment,
comments, resolution, or native Work-Order issuance.

## Customer portal publication boundary

Selfcare is the authoritative origin for new customer tickets and replies. A
customer-authored Selfcare description or reply is customer-visible. Staff and
system descriptions, comments, and their attachments are internal unless a
staff command explicitly publishes them. Portal adapters consume these stored
decisions; they never infer publication from subscriber linkage, CRM metadata,
or the absence of an internal-note checkbox.

Customer-facing comment projections carry the closed `TicketCommentAuthorType`
vocabulary (`customer`, `staff`, `system`) alongside the stored publication
decision. Web and mobile adapters may render that provenance as audience-safe
labels such as **You** and **Support Team**, but never infer authorship from
layout, identifiers, message text, or transport origin. Manual refresh and any
future push/WebSocket signals are observation triggers only; clients reconcile
from the authoritative Support comment query before changing the displayed
timeline.

The lifecycle owner also owns the customer-visible comment invalidation
decision. A successfully committed public comment create, edit, or delete emits
an identifier-only `support_ticket_comment_changed` hint through
`runtime.realtime_projection`; a public-to-internal or internal-to-public
transition emits the same class of invalidation. An internal comment that stays
internal emits nothing. Bulk creation emits at most one hint. The payload is
limited to Ticket UUID, typed change, and optional comment UUID; it excludes
body, attachments, author identity, and subscriber identity. The subscriber is
used only to select the server-assigned principal topic.

The realtime transport is best-effort, at-most-once, and non-authoritative. It
is registered with `run_after_commit`, so rollback publishes nothing and Redis
failure cannot affect the Ticket command. Mobile clients never select the
principal topic and never render the hint. They reconcile only the authoritative
customer comment query for a matching Ticket. A connection acknowledgement,
reconnect, or app resume is also a comments catch-up boundary. Manual refresh
and completed reply/resolution actions continue to reconcile both the Ticket
header and comments. No periodic Ticket-comment REST poll is part of this
contract.

CRM ticket import is retired as an authority. Any residual retry or historical
observation is provenance-only and is forced internal; it cannot publish
narrative into the customer portal.

Legacy CRM-era narrative has no evidence of customer publication because the
old system exposed no customer ticket timeline. Migration 503 therefore marks
every description and comment already stored at cutover as internal. Ticket
identity, number, status, priority, and dates remain available for customer
reference. Operators may deliberately publish a reviewed description or post a
new reviewed customer reply after the cutover through the normal Selfcare
controls.

## List and bulk UI contracts

`ui.support_ticket_list_projection` declares searchable fields, filters,
stable sorting, pagination, summaries, and export scope through one typed
`ListQuery`. Targeted HTMX refreshes replace the result table and refresh its
summary, sort state, and export URL without rebuilding the filter and column
controls. The control layer announces loading in place, retains the current
results when a read fails, and offers retry. After a successful list read, the
browser stores the canonical `ListQuery` URL under a signed-in-user-specific
key. A bare return to the list restores that applied URL; an explicit URL wins
and replaces the stored view. The browser cache controls navigation only and is
never authoritative for Ticket facts. The `assigned_to_me=1` audience is one
deduplicated active-Ticket predicate: current and compatible legacy primary or
additional assignee, technician, ticket manager, site coordinator, or direct
active Service Team membership. The projection resolves direct active team
membership only through `operations.service_team_lifecycle`; unavailable staff
identity fails closed and never broadens the queue. `ui.support_ticket_bulk_action_projection`
declares page-only selection and action presentation. `support.ticket_bulk_commands`
resolves membership, normalizes the shared changes, previews eligibility, binds
the preview to a deterministic scope token, and detects drift. Confirmed
mutations delegate to `support.ticket_lifecycle`; there is no second bulk writer.

## Resolution-SLA pause consequence

The SLA clock owner stages `support.ticket.sla_breached` only after it records
an actual breach for a still-applicable Ticket. A published Automation Center
rule may select `support.ticket.pause_unique_active_service`; the timer-due
event alone is never sufficient. The consequence coordinator locks and
revalidates the event, SLA clock, breach row, Ticket status, canonical customer
link, and unique active subscription before delegating the pause.

If the Ticket has already reached `pending_confirmation`, `closed`, or
`canceled`, the queued consequence is a fail-closed no-op. Zero or multiple
active services are retained as explicit automation-step failures. The pause
starts at the effective lifecycle commit time, not at Ticket creation or the
start of the SLA window.

The linked cause becomes administratively resume-eligible only while the
effective Ticket is `pending_confirmation` or `closed`. When the cause points
to an immutable merged source, the consequence resolver follows the complete
`merged_into_ticket_id` chain and uses the final destination's lifecycle state.
The original Ticket remains the cause evidence and is never reopened or
rewritten. Missing destinations, merge cycles, or a customer-account mismatch
at any hop fail closed and remain visible in the preview. Resume uses a
fingerprinted preview containing every merge hop and remains a
subscription-lifecycle command; changing the source, destination, chain,
pause, billing anchor, or restriction evidence makes the preview stale. A
reopened, disputed, or otherwise unresolved effective Ticket cannot be resumed
through this path.

## Cutover and repair

The migration is complete only while architecture guards prove that:

- no Support service raises FastAPI `HTTPException` or completes a nested/root
  transaction directly;
- assignment and automation evaluators do not write Ticket lifecycle fields;
- every registered Support/UI service has a complete typed `ServiceContract`;
- the six completed services are absent from the shrink-only legacy manifest;
- the retired lifecycle-owner name is absent from architecture documents;
- Work-Order provenance is preserved and verified as described in
  `docs/runbooks/TICKET_WORK_ORDER_PROVENANCE_CUTOVER.md`; and
- Support/Inbox remain separate unless a later approved workspace contract is
  checked in; and
- unmatched-radio code cannot construct a Ticket directly or call the
  silent-internal lifecycle participants from any other service module.

Repair reruns deterministic list/preview queries, SLA reconciliation, or the
provenance verifier from canonical records. It never re-enables a legacy writer
or infers lifecycle authority from CRM, tags, templates, cached UI state, or
communication delivery.

The bounded comment-attachment repair command accepts one to 100 exact Ticket
UUIDs. It restores a missing `stored_file_id` only when the attachment's stored
key, Ticket identity, active state, and `support_ticket_comment_attachment`
entity type resolve to exactly one `StoredFile` row. Missing or ambiguous
evidence is reported and left unchanged. Preview is the default; apply records
an audit entry per changed comment and is idempotent on replay. The operator
procedure is `docs/runbooks/SUPPORT_TICKET_COMMENT_ATTACHMENT_RECONCILIATION.md`.

Migration 517 is also the idempotent drift repair for the retired `resolved`
status: rerunning it updates only exact legacy status values that reappeared and
leaves canonical `closed` rows untouched.

Migration 551 is the idempotent drift repair for the retired stored `merged`
status. Rerunning it repairs only exact legacy rows, their attachment ownership,
and configuration references; it never changes ordinary canceled Tickets or
invents a merge target without existing `TicketMerge` evidence.

## Staff Talk consequences

Assignment changes and explicit ticket-comment mentions stage a durable
`nextcloud_talk` staff notification inside the Ticket owner command. The
assignment command ID or durable mention-occurrence ID is part of the delivery
dedupe identity, and the comment author is excluded. The Ticket owner does not resolve
Nextcloud credentials, create rooms, or perform HTTP; those consequences belong
to `communications.nextcloud_talk_staff` after commit. Staging failure is
isolated in an owner savepoint and cannot reject the ticket mutation.
