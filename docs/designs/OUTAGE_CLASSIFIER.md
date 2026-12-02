# Outage Classifier & Last-Mile Diagnoser

## Admin customer connectivity list

The detected-outages page first renders persisted classifier incidents. Its
customer connectivity section is a read-only HTMX fragment loaded when selected
or brought into view; a full-render URL is available without JavaScript. The
`monitoring:read` permission applies to both requests, and ticket details remain
gated by `support:ticket:read`.
This is a NOC/support investigation list. The first view identifies the current
tab and gives a loading state; fragment errors keep a retry control. The table
shows customer, BTS, session state, downtime start and duration, medium, latest
signal, and any authorized service ticket. The customer and ticket links lead
to their existing detail pages. Empty, unknown-start, and estimated-start
states remain distinct. The table scrolls horizontally on narrow screens.

`app.services.topology.outage_console.customer_connectivity_24h` owns the 24-hour
cohort: active subscriptions with no fresh RADIUS session and a known downtime
start at least 24 hours old. An open confirmed outage interval supplies the
start ahead of an estimated accounting disconnect. The list sorts by start
then subscription ID, and reads one bounded page plus one row to determine
whether a next page exists. It never counts the full cohort on the page request.
Its typed list contract offers 10, 20, 50, and 100 rows, with 20 as the
default. The UI offers Previous and Next navigation and shows only the row
range and current page, without a total count. It formats the owner's
elapsed seconds as days, hours, and minutes. The source timestamp and estimate
marker remain visible so duration is not mistaken for confirmed provider
downtime. The latest accounting disconnect is looked up by subscription using
the `(subscription_id, session_end)` index; the fresh-session probe uses the
`radius_active_sessions(subscription_id)` index. Both indexes are additive,
built concurrently on PostgreSQL, and support the bounded read without a
fleet-wide count.

On the By equipment tab, changing BTS/Cabinet/Node type refreshes the equipment
choices in place. The previous equipment ID, search text, and customer rows are
cleared so an asset from one type is never carried into another. Explicit
searches refresh the same fragment; selecting an asset still opens its customer
list. The resulting type/search state is reflected in the full-page URL, and
ordinary forms remain available without JavaScript.

The lazy Node health chart answers how the classified infrastructure nodes are
distributed among healthy, node outage, service fault, monitoring fault, and
unknown states. Its larger responsive doughnut is paired with visible count and
percentage rows for all five states, including zero values. Tooltips repeat the
state, count, and share; the list remains usable if the chart cannot render.

Turn three monitoring signals into a single, self-consistent judgement: **what is
actually down, how deep, and why** — and never mistake one customer's dead router
for a basestation outage.

## 0. Principle

Signals are not peers you AND/OR together — they form a **dependency ladder**, and
that ordering makes them validate each other. **Localize by proof-of-life,
classify by signal agreement, never override a contradiction — repair it.**

All inputs already exist on prod (nothing new to collect):

| Signal | Source | Layer |
|---|---|---|
| session (live customer) | `radius_active_sessions` (reconciled from `radacct`) | data plane |
| snmp (agent/interfaces) | OLT/MikroTik polling | mgmt plane |
| ping / icmp / interface-avail | Zabbix warmer → `network_devices.live_status` (+ `uisp.status`, #850) | reachability |
| ONT state + optical Rx | OLT → `ont_units.olt_status`, `onu_rx_signal_dbm` | fiber CPE |
| radio assoc + RF signal | UISP station data | wireless CPE |
| router last-inform | GenieACS → `acs_last_inform_at` | customer router |
| auth reject / no-attempt | `radius_error` / radacct | customer auth |

## 1. The node ladder (per pingable device: OLT, NAS, AP, BTS-router)

```
session  ── highest proof of "actually serving"
  ⇑ requires
snmp
  ⇑ requires
ping     ── lowest / reachability
```
`session UP ⟹ snmp & ping MUST be up`. `ping UP ⇏ session up`.
So **`session up + ping down` is physically impossible** → the lower signal is
lying (broken check / mgmt-path / stale), NOT the device.

| ping | snmp | session | class | action |
|---|---|---|---|---|
| up | up | up | healthy | — |
| up | up | down | **service / data-plane** | fix PPPoE/RADIUS/upstream; NOT "area down" |
| down | up/dn | up | **monitoring_fault:ping** (impossible) | self-heal the check; never "down" |
| up | down | up | **monitoring_fault:snmp** (impossible) | self-heal creds/agent |
| down | down | down | **node_outage** | notify + dispatch |

**Down requires all three consistently dark.** Contradictions emit a typed
self-heal/alert event (`monitoring_fault:*`, `service_fault:dataplane`) — the
higher layer's truth flows down to name which lower layer failed. No hard-coded
"session wins" override; the discrepancy drives the layers back into agreement.

## 2. Proof-of-life aggregation (per shared element, active OR passive)

For any element E with downstream customers D(E):
- `online(E)` = customers in D(E) with a **fresh** live session.
- `baseline(E)` = how many are **normally** online at this hour/day (temporal, per-element, from session history).

> **`online(E) ≥ 1` ⟹ E and everything upstream is UP.** One survivor vetoes "down".

E is a **suspect** only when `online(E)` collapses **well below `baseline(E)`**
(NOT "== 0" — see edge case 2) while a **peer/parent still has survivors**.

## 3. Localization = deepest dark-under-live

1. Group currently-down customers by shared element at each tier
   (CPE → AP/sub-split → PON/splitter → OLT/BTS → NAS → agg → core).
2. Find the **deepest** element whose `online` collapsed below baseline **but whose
   parent still has survivors** — that is the failure boundary.
3. Cross-check that element's device ladder (if pingable) to name the class.

Confidence = f(N, baseline-deviation, signal-agreement). Degrades gracefully to
per-customer last-mile when N is small or signals conflict.

## 4. Fiber tiers (what is auto-observable vs not)

A **PON port lives on the OLT** and a **PON = splitter (1:1)** — fully pollable
(per-ONT status + Rx). Only the splitter's internal **sub-split branch / splice /
leg** is dark (passive glass; manual `SplitterPortAssignment`/splice records rot).

| Tier | Auto? | From |
|---|---|---|
| ONT (one customer) | ✅ | OLT: ONT online + Rx |
| **sub-split branch / splice** (subset of a PON) | ❌ (infer — §6) | manual records only |
| PON port = splitter (whole PON) | ✅ | OLT: whole-PON ONTs dark / PON oper-state |
| OLT | ✅ | device / uplink |

A subset-of-PON fault is still **detected & classified** ("physical fault on a
shared branch of PON-X, these N customers") from the OLT alone — survivors prove
the PON/feeder up, the cluster proves it's shared — you just can't name the splice.

**Wireless localizes only to BTS/NAS** (which AP/sector a radio is on isn't
reliably known — the P2 gap). The asymmetry is real: fiber → inferred splitter
branch; wireless → basestation.

## 5. Last-mile diagnoser (below session, per session-down customer)

```
session (PPPoE)  ← symptom
  ⇑ CPE authenticating   ← RADIUS reject + ACS last-inform
  ⇑ CPE link healthy     ← optical Rx (fiber) / RF (wireless)
  ⇑ CPE present at node  ← ONT registered on OLT / radio associated on AP
  ⇑ CPE powered          ← absent everywhere ⟹ off
```

| Signature (session down, infra up) | Verdict | Customer/agent message |
|---|---|---|
| ONT/radio absent | `power` (off / drop cut) | "check ONT has power/lights" |
| present, bad signal | `signal_degraded` | schedule tech; not "area down" |
| present, good signal, ACS stale | `router_offline` | "reboot your router" |
| present, good signal, ACS informing + RADIUS reject | `auth` | operator-fix, no truck roll |
| present, good signal, no RADIUS attempt | `config` | not dialing |

## 6. Splice inference (recover the unpollable branch — §4)

Derive the sub-PON topology you can't poll, from OLT per-ONT telemetry over time:
1. **Co-failure clustering** — ONTs that repeatedly go dark *together* share a branch; failure history reconstructs the sub-PON tree.
2. **Correlated Rx shifts (predictive)** — a bend/failing splice upstream of a branch attenuates every ONT beyond it by the **same dB**. A cluster of matching Rx droop = a dying branch, caught **before** it cuts.

Reconcile the inferred grouping against `SplitterPortAssignment` (diff-not-mirror);
the inference *becomes* the plant map that was never maintained and flags where the
records disagree with reality.

## 7. Edge cases (each with its handling)

| # | Trap | Handling |
|---|---|---|
| 1 | Small-N element (no survivors possible) | below N-threshold, don't infer plant outage — fall to per-customer last-mile |
| 2 | Denominator (dormant/churned, diurnal offline) | `baseline(E)` temporal per-element; trigger on deviation, not `== 0` |
| 3 | Customer-area power cut vs plant fault | ONTs OFF + OLT/PON healthy ⟹ customer-side power, NOT your plant, no dispatch |
| 4 | Failover / roaming (online elsewhere) | proof-of-life is GLOBAL — before flagging a node down, check its droppers online anywhere; if yes → failover, zero customer impact |
| 5 | Session on NAS, fault upstream of NAS | NAS ping/snmp cross-check + regroup by access element (one OLT's customers only → OLT/backhaul, not NAS) |
| 6 | Staleness / eventual consistency | count session as proof only if last-update fresh; require collapse to persist across a debounce window |
| 7 | Degraded ≠ down (flapping) | separate class from session churn (reconnect rate) + marginal Rx/RF |
| 8 | Maintenance | maintenance-window input suppresses declaration; customer banner = "planned work" |
| 9 | Mixed-medium DAG (NAS shared fiber+wireless) | localize on the DAG: both-medium collapse → shared node; single-medium → that access tier |
| 10 | Localization depth by medium | fiber → PON/inferred-branch; wireless → BTS. State the precision. |

## 8. Implementation phases

- **P1 — core classifier**: `online_count`/`baseline` per node in `affected_customers`; the per-node ladder state (§1); localization (§3). Feeds the outage console + impact page. *(uses only deployed data)*
- **P2 — last-mile diagnoser** (§5): per session-down customer verdict; feeds support view + selfcare "what's wrong" + per-customer-vs-area notification split.
- **P3 — splice inference** (§6): co-failure + correlated-Rx branch inference; predictive-maintenance alerts.
- **P4 — surfaces**: admin outage console using the classifier; selfcare/mobile connection status; notification send-path (gated on comms policy, not data).

The detected-outages admin page renders the persisted, debounced incidents first.
Its secondary live health and candidate view loads when scrolled into view (or
through the full-page `?live=1` fallback). One bounded live sweep shares a
single forwarding graph, subscription map, and fresh-session set across nodes;
the same summary drives both the health counts and candidate list. A failed
live request leaves the persisted incident list usable and offers a retry.
The incident list is paged at 50 rows and resolves node/basestation names in
two batched queries. A selected domain loads separately, diagnosing 50 customers
per page. Its P3 branch alerts are requested on demand, one PON per request.

Every phase consumes signals already on prod. The build is the **correlation engine
+ the temporal baseline** — no new collection.

## §7.6 implementation — detected-outage incident lifecycle

The classifier (§1–§3) is a **point-in-time** read: it says what is dark *now*,
which is too twitchy to notify on. §7.6 adds the **time dimension** — a
discover-reconcile loop (`app/services/topology/outage_reconcile.py`, task
`app.tasks.topology_outage.reconcile_detected_outages`, ~180s, ingestion queue,
advisory-lock single-flight) that **debounces** verdicts into a persisted
`OutageIncident` with a lifecycle. That incident is the **spine** notify /
ticket / restore / MTTR will later attach to. **Firing (customer/ticket
notification) stays gated** — this layer only persists the lifecycle and emits
lifecycle events into the existing webhook machinery.

Operator-declared incidents are unchanged: they keep `open`/`resolved`, are
treated as already-confirmed (no debounce), and are discriminated by the new
`detection_source` column (`operator` vs `classifier`). `status` stays a
**String validated in code, not a DB enum** — the enum route caused a prod
migration collision (#876).

### State machine (classifier incidents)

```
 suspected ──W_confirm──▶ confirmed ──recovery──▶ clearing ──W_resolve──▶ resolved
     │                        ▲                        │
 recovery before W_confirm    └──── re-darken ─────────┘   (clearing→confirmed,
     ▼                             within W_resolve         resets cleared_at)
 discarded  (false positive — no confirmed event ever fires)
```

Stamps: `suspected_at` on open, `confirmed_at` on confirm, `cleared_at` on
entering clearing (cleared on reopen), `resolved_at` on resolve.
**MTTR = `resolved_at − confirmed_at`.**

### Scaled debounce windows (settings-backed; SettingDomain.network_monitoring)

- **W_confirm** (`suspected → confirmed`) scales by `affected_count` — a large
  blast radius is unambiguous, a small one waits out flaps:

  | affected_count | window | setting (default) |
  |---|---|---|
  | ≥ 20 (`outage_confirm_threshold_large`) | confirm this cycle | `outage_confirm_seconds_large` (0s) |
  | 5..19 (`outage_confirm_threshold_med`) | 360s | `outage_confirm_seconds_med` (360s) |
  | < 5 | 600s | `outage_confirm_seconds_small` (600s) |

- **W_resolve** (`clearing → resolved`): fixed sustained-recovery window,
  `outage_resolve_seconds` (default 300s). A re-darken inside it reopens
  (`clearing → confirmed`) instead of resolving (hysteresis).

### Drift / identity rule (decision 3)

Per pass the loop classifies every active zabbix-linked node with the online
overlay (§2), keeps the `node_outage` nodes, and localizes each to the deepest
dark-under-live boundary (§3) → one candidate per dark component. A candidate is
matched to an **open** classifier incident (`suspected`/`confirmed`/`clearing`)
by, in order: **`basestation_id`** when present, else **exact `root_node_id`**,
else the incident's root falling **inside the current connected-dark component**.
On a match the `root_node_id` is **re-pointed** to the current deepest-dark node
(emitting a `rerooted` event) rather than opening a duplicate; a new incident is
opened only when no open classifier incident covers the component. Idempotent
across serialized runs (identity dedupe + state-guarded transitions);
per-candidate savepoints isolate failures.
