# FUP consumption windows — daily / weekly / monthly (#21)

## Problem
`FupRule.consumption_period` supports `daily` / `weekly` / `monthly` and the admin
UI lets you pick any of them, but enforcement ignores it: `evaluate_fup_rules`
reads `QuotaBucket.used_gb`, and `_period_bounds_for_record` hardcodes a UTC
**calendar month**. So a `daily` or `weekly` rule compares its threshold against
**monthly** usage — silently wrong. (Prod today: all 38 rules are monthly, so the
gap is latent — safe to build and verify before anyone configures sub-monthly.)

## Strategic rule
**One reader, one definition of a FUP window, multiple backing sources.** All of
enforcement, the customer usage summary, and notifications read usage through a
single function so they cannot drift apart.

## Approach
Build **A** (semantic source) first, then **B** (durable/materialized source)
behind the *same* reader.

### Approach A — semantic reader (ships first, makes daily/weekly work)
- **A1** `fup_window_bounds(period, now, tz)` → aligned `[start, end)` + `period_key` +
  tz. daily/weekly align to subscriber-local midnight/Monday; monthly uses the
  authoritative QuotaBucket interval. Calendar allowances remain UTC-month
  aligned while capped renewal-cycle allowances use their funded interval.
- **A2** `get_fup_usage_gb(db, subscription, period, now) -> FupUsageWindow`
  (`used_gb`, window bounds, `source`, `is_authoritative`). monthly → QuotaBucket;
  daily/weekly → integrate `BandwidthSample`/VictoriaMetrics over the window
  (reuse `usage_summary` internals). Daily fits Postgres ~24h sample retention
  (sync); weekly needs VM (async bridge). When samples/VM are missing, return
  `is_authoritative=False` and do **not** hard-throttle on incomplete data.
- **A3** period-aware evaluation: load active rules once in sort order, compute
  usage once per *required* period, each rule compares against its period's
  window. Preserve chaining / sort / highest-severity selection.
- **A4** reset alignment: `cap_resets_at` = the rule's window `end` (daily→next
  local midnight, weekly→next Monday, monthly→QuotaBucket.period_end).
- **A5** customer usage-summary FUP block uses the *same* reader, so UI and
  enforcement agree.
- **A6** tests: window bounds; daily/weekly trigger on their window not monthly;
  monthly unchanged; mixed rules; reset alignment; summary alignment.

### Approach B — durable period buckets (follow-up, behind the same reader)
- **B1** new `fup_usage_buckets` table (separate from `QuotaBucket`, which carries
  billing concepts — allowance/rollover/topup/overage). Fields: subscription_id,
  period, period_key, window_start/end, used_gb, input/output bytes, source,
  is_complete; `unique(subscription_id, period, window_start, window_end)`.
- **B2** feed from the **delta stream** (RADIUS interim → bandwidth samples), not
  whole accounting sessions; split bytes across crossed boundaries; **idempotent**
  writes (delta identity / no double-count on retry) — without this B drifts up.
- **B3** reader prefers B when present+fresh, falls back to A; returns `source`.
- **B4** shadow mode: keep enforcing from A, compute B in parallel, log drift
  (per sub/period/threshold-proximity); backfill recent buckets.
- **B5** flip daily/weekly enforcement to B once drift is acceptable; keep A
  fallback; gate via `fup_submonthly_usage_source = samples | buckets |
  buckets_with_fallback`. monthly untouched throughout.

### Operational safeguards (before prod sub-monthly rules)
Admin warning when the sub-monthly source is unavailable; task-health metrics
(last bucket update, missing samples, VM failures, drift); log every sub-monthly
enforcement event with rule id, period, used/threshold GB, source, window, reset.

## Delivery order
A1 → A2 → A3 → A4 → A5 → A6 (PR 1), then B1 → B2 → B3 → B4 → B5 (follow-up PRs).


## Increase Speed in Add New Rule

Choose **Increase Speed** in the existing FUP Action field. Select the direction,
enter a positive percentage up to 1,000 and set both local times. Leaving
Threshold Amount blank (stored as zero) skips metering for this action.
A positive threshold keeps the ordinary consumption window and its controls.
An increase never satisfies a prerequisite for a usage action.

A 100% increase doubles the ordinary rate. With Upload + Download selected,
20/20 Mbps becomes 40/40 Mbps. Monday 22:00 to 05:00 ends on Tuesday at
05:00 in the subscriber's time zone. Start is inclusive and end exclusive.
The highest sort order wins among increases, with the greatest rule UUID
breaking a tie. Increases never compound. Blocks, throttles, staged changes
and collections take priority.

The existing FUP sweep evaluates rules on its configured interval. The FUP
runtime participant records the winning rule, direction, percentage and expiry
on the subscription's existing state, independently of warnings and restrictions.
Only changed boost evidence emits a boost_changed transition. After commit the
enforcement handler reconciles RADIUS and refreshes sessions through the same
path as plan speed changes, including its reauthentication fallback. Delivery
depends on the sweep interval and outbox backlog. Replaying the event derives
the current rate. The rate owner ignores expired or mismatched evidence even
before the next sweep clears it. Disabled and removed rules are reconciled on
the next sweep, including when the policy is gone.

### Timing, recovery and rollout checks

The add and edit forms display the configured sweep interval, subject to the
same 60-second minimum as the scheduler. A window lasting one interval or less
can be missed. Allow for queue delays and check that the evaluation runner is
enabled. The separate reset task can clear an overdue increase if the main
sweep stalls. It rechecks both expiry times under the subscription and state
locks, preserving a renewed increase or a restriction that is still in force.

For increases and restorations, the existing delivery handler treats zero open
sessions as success. An unresolved router, a missing usable rate or a partial
refresh fails the handler. The event retry process recomputes the current
rate for all currently open sessions. Check failed enforcement events after a
router outage, including events that have exhausted retries. Compare the live
session rate with the effective rate and use the existing event replay process
once connectivity is restored. A successful fallback may reconnect the line.

Before widening a rollout, compare normal billing job latency, pending events,
retry counts, duration of the FUP sweep and observed start and restore delays
on controlled lines. Stagger the start and end times across offers if a burst
delays normal work. Pause expansion if the backlog persists through the next
sweep or live rates fail to return to normal. The local delivery exercise in
`tests/test_fup_transition_load.py` uses simulated persistence and routers.
Production capacity depends on actual router latency, worker availability and
the number of open sessions per subscriber.

Apply revision 716_fup_increase_speed before deploying the readers. Wait until
all workers are upgraded before creating rules. To roll back, disable increases,
verify normal RADIUS rates and cleared boost fields after the sweep, then remove
increase rules before downgrade. The unused PostgreSQL enum value remains.
