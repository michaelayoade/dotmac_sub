# Catalogue speed schedules

## Page contract

Catalogue staff with catalog:write and catalog:billing_write open Speed Schedule from an offer or select several offers from the catalogue. The editor shows each plan's normal download and upload limits and active subscription count. Preview the new rates, then confirm within 15 minutes. A change to the selection, offer version, count, rate, or policy requires a fresh preview. Saving replaces the selected offers' schedules in one transaction. Disable a schedule in the same editor.

### Scheduled Speed Boost in FUP Management

Open an offer and choose **FUP Management → Manage speed boost**. The dedicated FUP page offers the same control. The editor loads only the current plan on demand. A new plan starts with an unsaved example of double speed from 22:00 to 05:00 in Africa/Lagos every day. Preview and confirm before leaving the page. Clear **Enable scheduled speed** and review removal to restore the ordinary plan rate.

The time window needs no consumption threshold. Traffic accounting and usage rules remain independent. Both editors submit to the same catalogue command and use the same scheduled reconciliation. Use Speed Schedules for bulk changes and network status.

## Authority and recovery

Archiving an offer stops new sales. Existing lines retain their schedule until staff remove it or it expires. The editor includes archived offers, malformed rules and unusable profiles with stored schedules for removal. Removal uses the same reviewed, audited command, clears the policy and leaves any outstanding network cleanup to the worker. Repair an ambiguous base profile through its owner before expecting the normal speed to be confirmed.

The preview estimates extra nominal upload and download capacity by multiplying each positive speed increase by the active subscription count. This is an upper bound under simultaneous demand, subject to restrictions. Check the existing utilization views for spare capacity at the affected NAS and OLT before confirming. The page does not measure demand or guarantee capacity.

The execution panel covers all active subscription logins with current policy or pending restoration. Pending includes a changed window and interrupted writes. Applied covers confirmed RADIUS projections with no observed open session or acknowledged live updates. Restricted, unsupported and retrying lines need follow-up. Restoring overlaps the other categories and counts outstanding cleanup after removal or expiry. Refresh to see a new snapshot.

catalog.speed_schedule stores one validated policy per offer. No schedule means no change. The base rate, shared RADIUS profile, prices, quotas, and renewal dates remain unchanged. Each save records the authenticated staff principal and stages the audit and change event together. The network reads committed state independently of event delivery.

The existing rate resolver calculates each direction from the current plan, after checking access restrictions. Multiplication, percentage increase, additional Mbps and fixed Mbps all use the original rate. A fixed rate cannot reduce either direction. Local time includes the start and excludes the end. A window crossing midnight belongs to its start weekday and start date, including on its final valid day.

The existing access.rate_profile resolver owns the effective speed. The access.radius_projection service writes the login records and returns typed evidence of the selected login, subscription and rate. The worker checks all three before asking access.session_enforcement to update a live MikroTik session. Acknowledgement confirms acceptance only. Unsupported routers and unconfirmed requests must never trigger a disconnect.

The first changed offer in a save requests one sweep through the existing enforcement event handler after commit. A no-op save emits no wake-up. The command returns changed and unchanged IDs and the number of active subscriptions on changed offers. This count describes the reviewed population, not measured throughput.

The existing Celery worker schedules the next local start or end as a UTC wake-up within the current 15-minute recovery interval. A periodic sweep recovers missed edits, lost timers and subscription moves. Timers carry no speed instructions. Each run reads current policy. The PostgreSQL advisory lock serializes runs and an overlapping request is rescheduled.

The worker computes one selection snapshot per sweep. The database returns only due IDs in pages of 250. Disabled and expired schedules leave selection after their final overnight window. Only previously tracked lines require restoration. The worker removes their state after successful restoration and preserves audit history.

Before external writes the worker commits a pending_projection marker for each due line in the existing state table. An interruption leaves the line eligible even if the window changes again. Replays derive the current rate and never blindly resend an old rate. The existing RADIUS writer projects each prepared page in one call. The enforcement owner reads open accounting logins for the batch. The worker confirms idle lines together under lock and rechecks live lines individually against current login, subscription, access, speed and session IDs. A failed accounting read falls back to individual checks. Missing or mismatched evidence prevents a live update.

Measure elapsed seconds per 1,000 candidates, idle count and failures in the worker log at both transitions. Before a broad rollout, pilot at increasing cohort sizes on approved test lines. Require completion before the next recovery sweep (15 minutes), zero incomplete restorations and zero forced disconnects. Compare observed throughput and device load against the baseline before considering any increase in concurrency.

Failures retry after 1, 2, 4, 8, 16, 32 and then 60 minutes, subject to queue availability. One timer can serve multiple due retries. Retry runs use the indexed retry time. A changed fingerprint overrides the delay. Success clears the retry state. Inspect failed task counts, speed_schedule_states.error, failures and retry_at before expanding coverage.

## Release and rollback

Apply migration 716_catalog_speed_schedule before application rollout. Leave offers unconfigured until a pilot verifies spare bandwidth, time to reconcile at both boundaries, login and live-session behavior, retries, service restrictions and unchanged billing. The serial worker does not guarantee instantaneous changes across a fleet. To roll back, disable schedules, let reconciliation finish and verify normal limits before removing workers or downgrading the schema. Downgrade drops schedule data and projection evidence.
