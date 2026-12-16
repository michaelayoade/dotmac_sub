# Sequence 2: five known table gaps

All five source cutovers are implemented, in their prescribed order. None is
newly accepted Done. The inventory is the checklist; unassessed tables remain
outside this task. The feature branch contains the five fixes in one commit.

## Qualified evidence

[Diagnostic run 49926931644](https://github.com/michaelayoade/dotmac_sub/actions/runs/49926931644)
passed 153 focused unit, adapter, rendering and architecture checks and 35
tests on disposable PostgreSQL 16/PostGIS built by the real Alembic chain. It
installed the pinned published Kernel and used Starter UI source commit
`9e312fefdee028c995061bafc7244e38cca5615d`. That run verifies behavior with the
pinned UI source. The published UI package and canonical CI still need validation.

| Surface | Migrated PostgreSQL evidence |
| --- | --- |
| OpenVPN connections | 4 tests. Real predecessor-source rehearsal at `e995ed4aaaa5dc56958d2c72e8be97d5416b56b3`, existing-client preservation, malformed-source rollback, guarded downgrade, concurrent admission, replay and atomic output rollback. |
| Customer billing ledger | 13 tests. Financial event, full currency total and running balance parity across pages and source cohorts. |
| PON interfaces | 14 tests. Native SQL normalization, modeled/discovered deduplication, scope, KPI counts and bounded reads. |
| OLT fleet | 3 tests. SQL status, reason and attention parity with the canonical policy, plus promoted fleet and PON counts. |
| System users | 1 mixed-source test. Paging, filters, roles and bounded auth enrichment across staff and reseller records. |

[Diagnostic run 49928399980](https://github.com/michaelayoade/dotmac_sub/actions/runs/49928399980)
passed four OLT adapter regression tests and mypy for all eight owner modules
with the pinned dependencies. The application source is identical across the
two runs. The temporary workflow was removed after recording this evidence.

Authenticated browser and mobile checks and deployed PON/OLT latency
measurements remain pending.

## Acceptance order

1. OpenVPN: preserved legacy clients/source, malformed-source refusal, guarded
   downgrade, concurrent admissions, idempotent replay and atomic audit/output,
   bounded count/search/status/sort/page, authenticated wizard/status routes.
2. Customer billing ledger: native historical parity, settlement/opening
   corrections, full currency totals and running balances before ten-row page,
   authenticated lazy panel and HTMX navigation.
3. PON: modeled/discovered merge and matching precedence, SQL normalization,
   scoped KPI links, bounded pages and observed large-fleet plan/latency.
4. OLT: canonical freshness/reason/attention parity, promoted identity resolution,
   PON fallback totals, bounded page/six-row attention enrichment and latency.
5. System users: mixed-source dynamic filter/sort/count parity, page-only
   authentication and role enrichment, preserved bulk scope and HTMX controls.

The canonical CI dependency blocker remains the unpublished required UI version
and resulting stale lock. Diagnostic source substitution never changes that
required gate, publishes a package, merges a PR or deploys a release.

## Latest local checks before combined publication

- 38 focused owner, architecture, picker and render checks pass. The render
  checks use the supplied Starter UI source with bytecode writes disabled.
- Eight new owner/policy/SQL modules pass mypy with their real imported types.
- Registry integrity, liveness, contract, Kernel boundary and adapter keyword
  guards pass after keeping the new declaration inside its existing domain.
- All 58 operator-guidance checks pass; the linked plain-language guides now
  cover the five cutovers. Ruff check/format and full-app Bandit pass.
- The attempted full local mypy run fails across the repository with Windows
  platform/dependency mismatches; new-module errors found there were corrected.
  Local Poetry lacks required private packages and its Ruff/import-linter tools.
  All three prescribed Make test targets cannot start because Make is absent.
  No full-suite pass is claimed.
- Canonical CI reports a stale Poetry lock in both Python dependency setup and
  the Docker build. Regenerating the lock requires the published UI artifact.
  The guidance and trailing whitespace failures are fixed.

Source checkpoints moved through 42 implemented/4 known gaps after OpenVPN,
43/3 after the customer ledger, 44/2 after PON, 45/1 after OLT and 46/0 after
System Users. Two new bulk-history templates from main receive picker wiring
only and remain Not assessed. Current inventory: 395 occurrences, 46 implemented
pending validation, 348 Not assessed, one preview and no newly accepted Done.

The PON projection now applies the exact OLT scope before interface ranking and assignment grouping; its scope/orphan parity case passes locally. The OLT unit fixture is declared explicitly in its own test module for full-suite discovery. OpenVPN form admission also rejects a non-staff principal before creating its typed command; the adapter proof runs in the qualified lane.
