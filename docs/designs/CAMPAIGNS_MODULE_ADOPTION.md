# Sub campaigns adoption preflight

This is an implementation plan. Sub's registered campaign owner and delivery
paths remain active until an approved cutover.

## Published Starter behavior

`dotmac-campaigns 0.1.0a1` was published from Starter commit `ae5369c0`.
[The released service](https://github.com/michaelayoade/dotmac_starter_mt/blob/ae5369c0/packages/dotmac-campaigns/src/dotmac_campaigns/service.py)
records replies and conversion correlation as observations. Its final
`authorize_delivery` check evaluates consent and whole-campaign cancellation.
It has no recipient stop to apply after an intent has been queued. Cancelling
the whole campaign would also stop unrelated recipients. Keep reply and quote
request distinct from marketing unsubscribe.

Starter must provide a typed recipient stop in a verified release before Sub
enables this journey. [Starter PR #1230](https://github.com/michaelayoade/dotmac_starter_mt/pull/1230)
is the proposed source change. Record the stop against the tenant, campaign enrollment,
and recipient with a typed reason and source event identity. Repeating an
identical event must converge on the original result. The shared owner must
apply the stop both when due work is accepted and immediately before transport.
Synchronize stopping with those two decisions and retain sent history.
Prove that a stop committed before final admission wins. An email already
admitted to transport cannot be recalled.

## First journey

Sales exposes the canonical fibre website enquiry through
`sales.capture.get_fiber_enquiry_origin`. The query reads the current Lead
identity and its immutable signed intake provenance on every call. Missing
or incomplete provenance yields no candidate. There is no stored projection
to repair. Destination and affirmative marketing consent are checked by the
journey adapter against their respective owners before enrollment.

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
