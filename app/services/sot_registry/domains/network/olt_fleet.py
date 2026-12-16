"""OLT fleet list projection contract."""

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

_INPUTS = (
    "native OLT identities and PON counts",
    "linked monitoring observations",
    "canonical OLT operational policy",
    "typed fleet list state",
)
SERVICES = (
    SOTService(
        name="network.olt_fleet",
        module="app.services.network.olt_fleet_page",
        owns=("bounded live OLT fleet page and global summaries",),
        depends_on=(
            "network.identity",
            "network.monitoring_inventory",
            "network.device_state",
            "ui.list_contracts",
        ),
        contract=ServiceContract(
            concerns=(
                ConcernContract(
                    name="bounded live OLT fleet page and global summaries",
                    role=OwnerRole.RESOLVER,
                    input_names=_INPUTS,
                ),
            ),
            authoritative_inputs=(
                AuthorityInput(
                    name=_INPUTS[0],
                    owner="network.identity",
                    kind=AuthorityKind.AUTHORITATIVE_RECORD,
                    source="OLTDevice, active PonPort and promoted monitoring identity resolution",
                ),
                AuthorityInput(
                    name=_INPUTS[1],
                    owner="network.monitoring_inventory",
                    kind=AuthorityKind.AUTHORITATIVE_RECORD,
                    source="NetworkDevice native probe facts and PON-like DeviceInterface observations",
                ),
                AuthorityInput(
                    name=_INPUTS[2],
                    owner="network.device_state",
                    kind=AuthorityKind.DERIVED_PROJECTION,
                    source="olt_status_expressions with one observation time and warmer heartbeat reading",
                ),
                AuthorityInput(
                    name=_INPUTS[3],
                    owner="ui.list_contracts",
                    kind=AuthorityKind.CONTROL_INPUT,
                    source="ListQuery and PageMeta",
                ),
            ),
            transaction=TransactionContract(
                mode=TransactionMode.READ_ONLY,
                boundary="Caller-owned read session; global scalar summaries and bounded page/attention IDs; no promotion writes in this owner",
                locking="No read locks; native identity owners serialize mutations",
                idempotency="Identical source facts and observation time yield identical results",
                retries="Repeat transient reads; invalid filters fail closed",
            ),
            errors=ErrorContract(
                domain_codes=("network.olt_fleet.invalid_query",),
                mapping_owner="OLT web adapter",
                fail_closed_on=("invalid list contract or status",),
            ),
            projections=(
                ProjectionContract(
                    name="live OLT fleet page",
                    input_names=_INPUTS,
                    writer="network.olt_fleet",
                    freshness="Rebuilt from committed evidence at the supplied time; no cached status interpretation",
                    stale_behavior="Canonical network.device_state freshness and trust gate",
                    drift_signal="SQL/Python operational, fleet summary, promoted identity or PON count parity mismatch",
                    rebuild_operation="Repeat typed page query",
                    repair_owner="network.olt_fleet",
                ),
            ),
            migration=MigrationContract(
                state=AuthorityMigrationState.CUT_OVER,
                old_owner="full ORM fleet assembly in the web helper",
                new_owner="network.olt_fleet",
                verification="Canonical freshness/attention matrix and mixed promoted/page/count parity",
                cutover_gate="OLT list enriches only page IDs plus at most six attention IDs",
                fallback_retirement="Full ORM fleet status/port assembly and in-memory sort removed; existing unmatched inactive-stub synchronization retained as bounded compatibility work outside this read owner",
            ),
            steward="network operations",
            design_refs=("docs/designs/OLT_FLEET_PAGING.md",),
            test_refs=(
                "tests/test_olt_fleet_page.py",
                "tests/integration/test_olt_fleet_page.py",
                "tests/architecture/test_olt_fleet_page_boundary.py",
            ),
        ),
    ),
)
