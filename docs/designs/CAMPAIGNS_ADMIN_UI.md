# Sub Campaigns admin page contract

## Staff workflow and ownership

Campaigns is an admin workspace for reviewing and operating Sub outbound
campaigns. Staff need to know who can receive a message, what will be sent,
when it can go out, and what happened to each recipient. A campaign name
identifies a work item, and the campaign UUID identifies it in commands and
audit evidence. Product-specific enrollment requires a typed audience from
the relevant product owner.

The registered `communications.campaigns` owner supplies campaign, audience,
sequence, sender and delivery state. `communications.eligibility` owns
suppression and eligibility. RBAC supplies staff access equivalent to the
campaign API. Sub owns the workspace and binds the shared engine after the
approved cutover. The operator interface consumes owner read models and
commands and has no direct database or transport path.

## Screens and API coverage

| Screen | Work surface | Existing operations |
| --- | --- | --- |
| Campaigns | Campaign name, channel, type, state, scheduled time and recipient counts. Filter by status and channel. Open a campaign from its row. | List campaigns |
| Campaign workspace | Saved audience and message, send window, sender, sequence and recipient results. Show pending work and the next action supplied by the owner. | Create and update campaigns, build audience, queue batch, list recipients, list/create/update/delete steps |
| Senders | Sender name, address and active state, with an activity filter. | List/create/update sender profiles |
| Suppressions | Channel, destination, scope, reason and recorded time. Removal applies to the marketing scope. | List/create/remove marketing suppressions |

Create campaign is the list's primary action. Save is the editor's primary
action. Audience build, queue, and destructive changes are scoped actions
within the relevant section. Confirm a send using the owner's impact and
scope preview. Show the recorded queue outcome as queueing evidence and use
recipient status to report delivery. Public unsubscribe stays with the
existing tokenized recipient links.

Use the API's existing order and previous/next pagination. Page counts refer
to the rows returned. Export is outside this workspace. Recipient addresses
and failure reasons are staff-only investigation data. Keep message bodies
and sender configuration in the editor. Keep raw IDs and attempt evidence in
details. Show a conversation link only when the owner returns a reference
and the viewer has Inbox access. Display timestamp provenance and freshness
from the read models where available.

Use the established admin layout, navigation permission pattern, table,
filter, pagination, tabs, action buttons, form feedback and confirmation
macros. Use the pinned Starter UI components already available in Sub where
they fit. Desktop and mobile share the same actions and facts. On narrow
screens keep identity, state and the next action visible, with supporting
fields behind the existing responsive table pattern. Preserve filters and
form inputs on errors. Distinguish loading, empty, unavailable, unauthorized,
stale impact and confirmed queue outcomes. Staff actions carry the
authenticated principal and canonical staff display attribution.

## Implemented surface

Authorized staff can open **Sales → Campaigns** at `/admin/sales/campaigns`.
The same workspace URL serves desktop and mobile. The sidebar and Sales
dashboard expose the link for admins. The server applies the existing admin
role guard to every page and resolves canonical staff attribution for each
mutation. Campaign actions call the current Sub owner. Suppression actions
call the existing eligibility owner and record audit evidence in the same
transaction.

Settings load from the typed detail query. The shared ActionForm, tabs,
tables and readiness panel compose the workflow. The sender and suppression
management tabs use the same sidebar and table patterns. Recipient status and
timestamps describe recorded queue and delivery evidence. The first send
preview states how many recipients remain pending for a later staff review.
Staff can confirm an entirely excluded batch as a skip without queueing any
messages. Manual review applies to the initial audience. Once a nurture step
is due, the worker queues and drains that step in bounded batches.
Scheduling freezes the reviewed audience and destination. The worker rechecks
eligibility when due and again at final transport admission. Manual send and schedule confirmation are enforced
again by Campaigns while holding the campaign lock.

Campaigns currently uses the native subscriber audience. Prospect enrollment,
shared progression and stop-on-reply or quote request depend on the separately
governed Starter adoption. The existing email unsubscribe links remain
recipient-facing.

Staff create campaigns as drafts. The API rejects a scheduled time on
creation. Schedule and send confirmation use an owner-signed preview bound to the staff
actor and a 15-minute expiry. Exact keyed retries return their committed result.
Changing the segment blocks confirmation until an audience rebuild removes
excluded pending recipients that have never been attempted. The campaign
continues to show historical delivery evidence.

Campaigns owns the staff send receipt. The authenticated staff identity and
request key identify the receipt. A fingerprint binds the campaign, batch size,
and confirmation token. The owner records the result with the queue mutation
and audit event in one transaction. The workspace uses the preview token as
its request key. API clients can supply an Idempotency-Key header.

Schedule and marketing suppression mutations also use durable staff request
receipts. Campaigns owns schedule decisions and Eligibility owns suppression
decisions. Exact retries return the original outcome and conflicting inputs
return 409. The workspace generates a separate key for each suppression form.

Send review fingerprints the selected batch, including each current destination,
and reports the count of additional pending rows. The worker checks destination
and delivery policy again when it queues each message. Schedule review streams
the current segment in bounded batches to fingerprint membership. Confirmation retains only reviewed
destinations. At due time Campaigns rechecks those destinations and can skip
recipients who are no longer eligible. Attempts and delivery history retain their recorded addresses.
Staff cannot manually send scheduled or paused campaigns, and manual send
confirmation observes the configured send window.

The typed staff send and schedule commands own their transaction. A failure
while recording the receipt rolls back the campaign, audit evidence and any
queued intents. API adapters open a fresh command session after resolving the
staff account. They translate domain errors to HTTP responses.

Staff suppression removal must carry the reviewed suppression ID and version. A fresh unsubscribe invalidates that review even when the suppression row is retained. Started nurture campaigns can be canceled. Pausing is available before sending starts.

Sub pins the verified Starter Campaigns wheel at `0.1.0a2`. The release workflow installed the exact Forgejo artifact and verified composition with Kernel `0.1.0a107` and Durable Timers `0.1.0a2`. Alembic includes the released tenant-only Campaigns lineage through `ca_0003_recipient_stop` using Sub's existing tenant, role, idempotency and outbox prerequisites. Sub's native command and delivery paths remain active until the governed cutover.

[Starter release verification](https://github.com/michaelayoade/dotmac_starter_mt/actions/runs/50081527595) and [publication record PR](https://github.com/michaelayoade/dotmac_starter_mt/pull/1261).
