# Catalogue speed schedules

## Page contract

Catalogue staff with catalog:write and catalog:billing_write open Speed Schedule from an offer or select several offers from the catalogue. The editor shows each plan's normal download and upload limits and active subscription count. Preview the new rates, then confirm within 15 minutes. A change to the selection, offer version, count, rate, or policy requires a fresh preview. Saving replaces the selected offers' schedules in one transaction. Disable a schedule in the same editor.

## Authority and recovery

catalog.speed_schedule stores one validated policy per offer. No schedule means no change. The base rate, shared RADIUS profile, prices, quotas, and renewal dates remain unchanged. Each save records the authenticated staff principal and stages the audit and change event together. The network reads committed state independently of event delivery.

The existing rate resolver calculates each direction from the current plan, after checking access restrictions. Multiplication, percentage increase, additional Mbps and fixed Mbps all use the original rate. A fixed rate cannot reduce either direction. Local time includes the start and excludes the end. A window crossing midnight belongs to its start weekday and start date, including on its final valid day.

The existing access.rate_profile resolver owns the effective speed. The access.radius_projection service writes the login records and returns typed evidence of the selected login, subscription and rate. The worker checks all three before asking access.session_enforcement to update a live MikroTik session. Acknowledgement confirms acceptance only. Unsupported routers and unconfirmed requests must never trigger a disconnect.

The existing Celery queue checks for changes every minute. With no configured policies and no saved outcomes to clean up, it skips the subscription query. Otherwise the database compares each line with the expected offer fingerprint. It returns only due IDs in pages of 250, including retries and lines moved off scheduled offers. Each sweep advances by subscription ID and releases the page read connection before processing lines. Each line is rechecked under lock against the current time. Failed lines remain eligible on the next sweep. Inspect failed task counts and speed_schedule_states.error before expanding coverage.

## Release and rollback

Apply migration 716_catalog_speed_schedule before application rollout. Leave offers unconfigured until a pilot verifies spare bandwidth, time to reconcile at both boundaries, login and live-session behavior, retries, service restrictions and unchanged billing. The serial worker does not guarantee instantaneous changes across a fleet. To roll back, disable schedules, let reconciliation finish and verify normal limits before removing workers or downgrading the schema. Downgrade drops schedule data and projection evidence.
