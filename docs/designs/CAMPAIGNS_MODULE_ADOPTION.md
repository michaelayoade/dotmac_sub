# Sub campaigns adoption preflight

This is an implementation plan. Sub's registered campaign owner and delivery
paths remain active until an approved cutover.

## Published Starter behavior

Sub pins `dotmac-campaigns 0.1.0a2` with the recipient stop from
[Starter PR #1230](https://github.com/michaelayoade/dotmac_starter_mt/pull/1230).
[Release verification](https://github.com/michaelayoade/dotmac_starter_mt/actions/runs/50081527595)
and the composed `ca_0003_recipient_stop` lineage establish the dependency.
Sub still owns existing subscriber campaigns. The Campaigns manifest declares `core=False` and a separate migration branch.
Products can opt into this package with tenant scope, module database roles,
idempotency and an outbox relay. Sub explicitly installs the package.
The configuration editor and audit history are local to Sub. Starter owns
the public sequence, audience and recipient stop contracts. No shared
package release is required to author a journey using registered capabilities.

## Composition and consent

The signed fibre form accepts an optional boolean `fiber_follow_up_opt_in`.
The website must present a separate, unchecked choice that covers the first
email and a single reminder. Send true only for an affirmative choice on a
new connection enquiry with an email address. The signed receipt and Inbox
observation preserve the choice. Missing, null and false all exclude the lead.
A changed choice under the same delivery ID is a receipt conflict. Never take
a lead, account, quote, inbound message or general notification preference as
consent. The choice is scoped to the enquiry and does not change Subscriber
marketing preferences or remove an address suppression.

## Author and rehearse a journey

Open **Sales → Campaigns → Journeys**. Start with a blank definition or copy
a preset. Select a registered trigger, channel, exits and one to ten ordered
steps. Each step references a template by slug. The first step is immediate.
For subsequent steps choose the predecessor outcome and delay. A trigger
binds the authoritative audience and purpose policy together. Administrators
cannot override consent by choosing a different source for the same event.

| Trigger | Automation Center capability | Eligibility and constraints |
| --- | --- | --- |
| Account creation | `customer.account.created` | Active subscriber, marketing opt-in and current email or WhatsApp policy |
| Marketing opt-in | `customer.account.updated` | Same subscriber policy. Simulate a transition to opted in. A current opt-in alone cannot prove a historical transition |
| Fibre enquiry | `sales.lead.created` | Signed origin, processed observation, active conversation, no subscriber link or quote, explicit permission and suppression check. Email only, up to two steps, delivery required for the reminder, both exits mandatory |

`communications.campaign_journey_drafts` saves each revision and its staff
audit in one transaction. A repeated command returns the original revision.
Conflicting input or a stale revision requires review. Reload before editing.
Migration 717 adds a separate append-only table. No backfill is needed and
existing campaign jobs cannot consume these rows.

`communications.campaign_journeys` checks capability registration and binds
current evidence to the proposed sequence. Only the binding layer imports Sub
storage. The compiler accepts typed sources and policies, creates Starter
values and checks exit correlation. Identity uses operator, trigger, journey
code and subject. The evidence includes the exact definition and revision.
A new source or consent purpose needs a reviewed adapter. Combining the
registered options requires no code changes.

Enter a subject UUID to preview the saved revision or rehearse the same
revision from an authorized test environment.

```sh
python -m scripts.campaign_preflight --code "$JOURNEY_CODE" --revision 1 --subject-id "$SUBJECT_ID"
```

Exit 1 reports an exclusion. Exit 0 prints proposed steps and exits without
contact data. Preview simulates the event and checks present eligibility.
It does not verify a published Starter revision, render a template, enroll,
schedule or send. Activation requires verified published templates, sender
and reply routing, durable event identity and correlation, and the gates
below. For an opt-in trigger require authoritative evidence of the actual
change before admitting work. An ambiguous match cannot stop a recipient.
A correlated exit leaves unrelated recipients and marketing consent unchanged.

## Fibre preset

Sub Sales supplies eligible fiber enquiries and their canonical lead identity
through a typed audience adapter. Require a usable destination and affirmative
marketing eligibility. Keep enrolment unique for the lead and journey, with the
confirmed campaign revision recorded as provenance. Use a versioned template
and a reply address routed to the Team Inbox.

Send one follow-up. Schedule one reminder three days after successful first
delivery, subject to the send window. The delay is the proposed first-journey
default. Team Inbox supplies a correlated inbound reply, and Sales supplies a
recorded quote request. Each fact carries canonical correlation and durable
source identity. Sub applies the journey's stop policy through the shared
recipient stop. Sales retains quote and pipeline authority. Ambiguous
correlation requires review and must not stop a different lead.

## Adoption gates

1. Resolve kernel consent, idempotency and outbox authority in the platform
   adoption ledger. The existing storage providers are foundation evidence.
   Verify the runtime owner dispositions and compose exact published releases
   and the Campaigns and Durable Timers migration lineages. Use typed assembly
   ports. Shared Starter services flush in the caller's session. Sub's public
   write owner enters its owner command boundary once.
2. Inventory existing campaign records, scheduled work, and queued sends through
   approved read-only evidence. An unused feature is a hypothesis until
   verified. Rehearse backfill and compare decisions and delivery state without
   sending. Seal the comparison and the switch in one transaction under the
   legacy write locks specified by Starter. Retire local writers and scheduled
   scans, with architecture guards preventing a fallback path.
3. In Starter GitHub CI, prove recipient isolation, replay, and stop after
   queueing through the final transport gate. In Sub GitHub CI, use migrated
   PostgreSQL for fresh and predecessor-to-head rehearsals. Test repeated
   enquiry and timer delivery, replies and quote requests before scheduling
   and after queueing, opt-out after queueing, worker recovery, tenant isolation,
   and unaffected billing and support delivery. Exercise the real Inbox and
   Sales entry points. Stage the exact candidate digest before any future
   production authorization.

See the [Sub adoption ledger](../PLATFORM_ADOPTION_LEDGER.md), the
[relationship map](../SOT_RELATIONSHIP_MAP.md), and
[Starter ADR-0056](https://github.com/michaelayoade/dotmac_starter_mt/blob/main/docs/adr/0056-campaigns-own-outbound-progression.md).

## Read-only inventory for the cutover

Record counts by state and the exact environment and observation time. Counts
must cover campaign definitions, recipient history, and work that could still
send. Use the target environment's approved read-only database access through
the operator. Record aggregate counts without addresses or message bodies.

| Evidence | What to count |
| --- | --- |
| `campaigns` | Every status, including drafts, paused campaigns, scheduled campaigns and campaigns already sending |
| `campaign_senders`, `campaign_steps`, `campaign_recipients` | Existing configuration and history, with recipients grouped by status |
| `communication_intents`, `notifications` | Entries with `event_type = 'campaign.send'` grouped by status, including queued, sending and submitted notifications |
| Scheduler and broker | Invocations of the campaign batch and sequence tasks that are pending, running, or retrying |

An empty preflight can eliminate the campaign backfill. It does not close the
shared owner prerequisites or replace the final locked comparison. Any pending
delivery needs an explicit drain or migration outcome before switching. Record
whether historical rows will be migrated or retained as read-only evidence.
