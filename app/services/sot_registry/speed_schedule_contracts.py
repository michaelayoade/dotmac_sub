"""Ownership for scheduled catalogue limits and per-line reconciliation."""

from app.services.sot_manifest import (
    AuthorityInput,
    AuthorityKind,
    AuthorityMigrationState,
    ConcernContract,
    ErrorContract,
    EventContract,
    MigrationContract,
    OwnerRole,
    ProjectionContract,
    ServiceContract,
    SOTService,
    TransactionContract,
    TransactionMode,
    owner_command_boundary_error_codes,
)

CATALOG = "catalog.speed_schedule"
RATE = "access.rate_profile"
WORKER = "access.speed_schedule_worker"
POLICY = "offer speed schedule"
REPAIR = "scheduled rate reconciliation"
DOCS = ("docs/designs/CATALOG_SPEED_SCHEDULE.md",)
TESTS = (
    "tests/test_catalog_speed_schedule.py",
    "tests/unit/test_speed_schedule_dispatch.py",
)

SERVICES = (
    SOTService(
        name=CATALOG,
        module="app.services.catalog_speed_schedule",
        owns=(POLICY,),
        depends_on=("observability.audit_log",),
        notes="One recurring local-time rule per offer. Changes are observed after commit by the network worker.",
        contract=ServiceContract(
            concerns=(
                ConcernContract(
                    name=POLICY,
                    role=OwnerRole.COMMAND_WRITER,
                    input_names=("reviewed offer speed policy",),
                    canonical_writer=CATALOG,
                ),
            ),
            authoritative_inputs=(
                AuthorityInput(
                    name="reviewed offer speed policy",
                    owner=CATALOG,
                    kind=AuthorityKind.CONTROL_INPUT,
                    source="Staff confirmation bound to offer revisions, rates and schedule",
                ),
            ),
            transaction=TransactionContract(
                mode=TransactionMode.OWNER_MANAGED,
                boundary="Save every selected offer and staff audit together.",
                locking="Lock offers in UUID order before checking versions and profile rates.",
                idempotency="Identical policy is a no-op. Refuse stale revisions.",
                retries="Review current offers again after conflict.",
            ),
            errors=ErrorContract(
                domain_codes=(
                    "catalog.speed_schedule.conflict",
                    *owner_command_boundary_error_codes(CATALOG),
                ),
                mapping_owner="app.web.admin.catalog_speed_schedules",
                fail_closed_on=("ambiguous plan rates", "stale offer preview"),
            ),
            events=EventContract(
                event_types=("catalog.speed_schedule.updated",),
                schema_version=1,
                delivery_owner="events.dispatcher",
                compatibility="Optional wake flag on the first changed offer per batch.",
                replay="EnforcementHandler requests a fresh sweep only for wake=true. The worker reads committed policy.",
            ),
            migration=MigrationContract(
                state=AuthorityMigrationState.NATIVE, new_owner=CATALOG
            ),
            steward="catalogue",
            design_refs=DOCS,
            test_refs=TESTS,
        ),
    ),
    SOTService(
        name=RATE,
        module="app.services.access_rate_profile",
        owns=("effective access limit",),
        depends_on=(
            CATALOG,
            "service_intent.catalog_policy",
            "access.fup_runtime_state",
            "control.settings_spec",
            "financial.dunning",
            "service_intent.subscription_change_execution",
        ),
        notes="Resolve the rate before RADIUS projection and live session enforcement. No network writes.",
        contract=ServiceContract(
            concerns=(
                ConcernContract(
                    name="effective access limit",
                    role=OwnerRole.RESOLVER,
                    input_names=(
                        "plan rate",
                        "committed speed policy",
                        "FUP state",
                        "collections marker",
                        "staged plan",
                    ),
                ),
            ),
            authoritative_inputs=(
                AuthorityInput(
                    name="plan rate",
                    owner="service_intent.catalog_policy",
                    kind=AuthorityKind.AUTHORITATIVE_RECORD,
                    source="Offer and linked RADIUS profile",
                ),
                AuthorityInput(
                    name="committed speed policy",
                    owner=CATALOG,
                    kind=AuthorityKind.AUTHORITATIVE_RECORD,
                    source="catalog_offers.speed_schedule evaluated at the projection instant",
                ),
                AuthorityInput(
                    name="FUP state",
                    owner="access.fup_runtime_state",
                    kind=AuthorityKind.DERIVED_PROJECTION,
                    source="Active per-subscription FUP throttle",
                ),
                AuthorityInput(
                    name="collections marker",
                    owner="financial.dunning",
                    kind=AuthorityKind.AUTHORITATIVE_RECORD,
                    source="Credential throttle marker and configured collections profile",
                ),
                AuthorityInput(
                    name="staged plan",
                    owner="service_intent.subscription_change_execution",
                    kind=AuthorityKind.AUTHORITATIVE_RECORD,
                    source="In-flight remote plan change",
                ),
            ),
            transaction=TransactionContract(
                mode=TransactionMode.READ_ONLY,
                boundary="Derive from the caller's current subscription and loaded rate context.",
                locking="Read only. The calling command controls row locks.",
                idempotency="Equal inputs at the same instant yield the same effective limit.",
                retries="Reload the context and evaluate at the new instant.",
            ),
            errors=ErrorContract(
                domain_codes=(),
                mapping_owner=RATE,
                fail_closed_on=("ambiguous schedule target", "invalid speed schedule"),
            ),
            migration=MigrationContract(
                state=AuthorityMigrationState.NATIVE, new_owner=RATE
            ),
            steward="network access",
            design_refs=DOCS,
            test_refs=(
                "tests/unit/test_speed_schedule_policy.py",
                "tests/architecture/test_rate_owner_boundary.py",
            ),
        ),
    ),
    SOTService(
        name=WORKER,
        module="app.services.speed_schedule_worker",
        owns=(REPAIR,),
        depends_on=(
            CATALOG,
            RATE,
            "access.radius_projection",
            "access.session_enforcement",
        ),
        notes="Reconcile effective rates without changing commercial plans or disconnecting customers.",
        contract=ServiceContract(
            concerns=(
                ConcernContract(
                    name=REPAIR,
                    role=OwnerRole.RECONCILER,
                    input_names=("committed speed policy", "effective access limit"),
                    canonical_writer=WORKER,
                ),
            ),
            authoritative_inputs=(
                AuthorityInput(
                    name="committed speed policy",
                    owner=CATALOG,
                    kind=AuthorityKind.AUTHORITATIVE_RECORD,
                    source="catalog_offers.speed_schedule",
                ),
                AuthorityInput(
                    name="effective access limit",
                    owner=RATE,
                    kind=AuthorityKind.DERIVED_PROJECTION,
                    source="Access rate resolver with current restrictions and plan",
                ),
            ),
            transaction=TransactionContract(
                mode=TransactionMode.OWNER_MANAGED,
                boundary="Commit pending lines before RADIUS projection. Confirm idle lines together and live sessions individually.",
                locking="Lock each page in subscription ID order, then recheck each line under its own lock.",
                idempotency="Fingerprint derived state and retry incomplete work.",
                retries="Back off from one minute to one hour. Changed policy or window overrides the delay.",
            ),
            errors=ErrorContract(
                domain_codes=owner_command_boundary_error_codes(WORKER),
                mapping_owner="app.services.speed_schedule_worker",
                fail_closed_on=("unknown access state", "unconfirmed enforcement"),
            ),
            projections=(
                ProjectionContract(
                    name="scheduled speed status",
                    input_names=("committed speed policy", "effective access limit"),
                    writer=WORKER,
                    freshness="Committed edits and timed boundaries with 15-minute recovery",
                    stale_behavior="Recompute using current policy and time",
                    drift_signal="Pending operation, retryable failure or changed fingerprint",
                    rebuild_operation="Run scheduled rate reconciliation",
                    repair_owner=WORKER,
                ),
            ),
            events=EventContract(
                event_types=("access.speed_schedule.reconciled",),
                schema_version=1,
                delivery_owner="events.dispatcher",
                compatibility="Stable subject identifiers and status only.",
                replay="Informational only. Reconciliation always reads current policy.",
            ),
            migration=MigrationContract(
                state=AuthorityMigrationState.NATIVE, new_owner=WORKER
            ),
            steward="network access",
            design_refs=DOCS,
            test_refs=("tests/test_speed_schedule_worker.py",),
        ),
    ),
)
