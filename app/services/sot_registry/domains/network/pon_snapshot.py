"""Read-only PON snapshot ownership."""

from app.services.sot_manifest import (
    AuthorityInput,
    AuthorityKind,
    AuthorityMigrationState,
    ConcernContract,
    ErrorContract,
    MigrationContract,
    OwnerRole,
    ProjectionContract,
    ServiceContract,
    SOTService,
    TransactionContract,
    TransactionMode,
)

SERVICES = (
    SOTService(
        name="network.pon_snapshot",
        module="app.services.network.pon_snapshot",
        implementation_modules=("app.services.network.pon_snapshot_sql",),
        owns=("bounded modeled and discovered PON snapshot",),
        depends_on=(
            "network.identity",
            "network.monitoring_inventory",
            "ui.list_contracts",
        ),
        contract=ServiceContract(
            concerns=(
                ConcernContract(
                    name="bounded modeled and discovered PON snapshot",
                    role=OwnerRole.RESOLVER,
                    input_names=(
                        "modeled PON inventory",
                        "monitoring interface observations",
                        "typed list state",
                    ),
                ),
            ),
            authoritative_inputs=(
                AuthorityInput(
                    name="modeled PON inventory",
                    owner="network.identity",
                    kind=AuthorityKind.AUTHORITATIVE_RECORD,
                    source="active PonPort, OLTDevice, notes and active OntAssignment; display matching never assigns structural PON identity",
                ),
                AuthorityInput(
                    name="monitoring interface observations",
                    owner="network.monitoring_inventory",
                    kind=AuthorityKind.AUTHORITATIVE_RECORD,
                    source="active monitoring device matches and DeviceInterface status/description; IP, hostname, name precedence",
                ),
                AuthorityInput(
                    name="typed list state",
                    owner="ui.list_contracts",
                    kind=AuthorityKind.CONTROL_INPUT,
                    source="ListQuery and optional exact OLT UUID",
                ),
            ),
            transaction=TransactionContract(
                mode=TransactionMode.READ_ONLY,
                boundary="Caller-owned read session; scalar counts and LIMIT/OFFSET identity page; no writes or transaction completion",
                locking="No read locks; source owners serialize mutations",
                idempotency="Identical committed inputs and query yield identical rows, with stable UUID ties",
                retries="Caller may retry transient reads; invalid filters fail closed",
            ),
            errors=ErrorContract(
                domain_codes=("network.pon_snapshot.invalid_filter",),
                mapping_owner="PON web adapter",
                fail_closed_on=("unsupported list contract or filters",),
            ),
            projections=(
                ProjectionContract(
                    name="PON snapshot page",
                    input_names=(
                        "modeled PON inventory",
                        "monitoring interface observations",
                        "typed list state",
                    ),
                    writer="network.pon_snapshot",
                    freshness="Rebuilt from current committed source rows on each read",
                    stale_behavior="Unobserved modeled ports render unknown; observations retain existing status semantics",
                    drift_signal="Modeled/discovered merge, KPI cohort, count, alias, or page differs from source rules",
                    rebuild_operation="Repeat network.pon_snapshot.page; no persistent projection to repair",
                    repair_owner="network.pon_snapshot",
                ),
            ),
            migration=MigrationContract(
                state=AuthorityMigrationState.CUT_OVER,
                old_owner="web helper full-fleet Python merge",
                new_owner="network.pon_snapshot",
                verification="Mixed modeled/discovered parity, normalized match precedence, large-fleet bounded hydration and PostgreSQL SQL proofs",
                cutover_gate="PON adapter delegates exclusively to typed SQL projection",
                fallback_retirement="Full monitoring-device/interface loaders and Python cohort assembly removed",
            ),
            steward="network operations",
            design_refs=("docs/designs/PON_SNAPSHOT_PAGING.md",),
            test_refs=(
                "tests/test_web_network_pon_interfaces.py",
                "tests/integration/test_pon_snapshot.py",
                "tests/architecture/test_pon_snapshot_boundary.py",
            ),
        ),
    ),
)
