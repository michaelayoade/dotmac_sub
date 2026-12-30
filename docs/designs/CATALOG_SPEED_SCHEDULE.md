# Catalogue speed schedules

## Page contract

Catalogue staff with catalog:write and catalog:billing_write open Speed Schedule from an offer or select several offers from the catalogue. The editor shows each plan's normal download and upload limits and active subscription count. Preview the new rates, then confirm within 15 minutes. A change to the selection, offer version, count, rate, or policy requires a fresh preview. Saving replaces the selected offers' schedules in one transaction. Disable a schedule in the same editor.

## Authority and recovery

catalog.speed_schedule stores one validated policy per offer. No schedule means no change. The base rate, shared RADIUS profile, prices, quotas, and renewal dates remain unchanged. Each save records the authenticated staff principal and stages the audit and change event together. The network reads committed state independently of event delivery.

The existing rate resolver calculates each direction from the current plan, after checking access restrictions. Multiplication, percentage increase, additional Mbps and fixed Mbps all use the original rate. A fixed rate cannot reduce either direction. Local time includes the start and excludes the end. A window crossing midnight belongs to its start weekday and start date, including on its final valid day.

The existing access.rate_profile resolver owns the effective speed. The access.radius_projection service writes the login records and returns typed evidence of the selected login, subscription and rate. The worker checks all three before asking access.session_enforcement to update a live MikroTik session. Acknowledgement confirms acceptance only. Unsupported routers and unconfirmed requests must never trigger a disconnect.

The first changed offer in a save requests one sweep through the existing enforcement event handler after commit. A no-op save emits no wake-up. The command returns changed and unchanged IDs and the number of active subscriptions on changed offers. This count describes the reviewed population, not measured throughput.

The existing Celery worker schedules the next local start or end as a UTC wake-up within the current 15-minute recovery interval. A periodic sweep recovers missed edits, lost timers and subscription moves. Timers carry no speed instructions. Each run reads current policy. The PostgreSQL advisory lock serializes runs and an overlapping request is rescheduled.

The worker computes one selection snapshot per sweep. The database returns only due IDs in pages of 250. With no configured policies and no saved outcomes it skips subscriber selection. The existing RADIUS writer projects each eligible page in one call. After releasing the page locks, the worker checks each line under its own lock against its current login, subscription, access and speed before contacting MikroTik. Missing or mismatched evidence prevents a live update.

Failures retry after 1, 2, 4, 8, 16, 32 and then 60 minutes, subject to queue availability. One timer can serve multiple due retries. Retry runs use the indexed retry time. A changed fingerprint overrides the delay. Success clears the retry state. Inspect failed task counts, speed_schedule_states.error, failures and retry_at before expanding coverage.

## Release and rollback

Apply migration 716_catalog_speed_schedule before application rollout. Leave offers unconfigured until a pilot verifies spare bandwidth, time to reconcile at both boundaries, login and live-session behavior, retries, service restrictions and unchanged billing. The serial worker does not guarantee instantaneous changes across a fleet. To roll back, disable schedules, let reconciliation finish and verify normal limits before removing workers or downgrading the schema. Downgrade drops schedule data and projection evidence.
