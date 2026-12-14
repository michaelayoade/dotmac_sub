"""WHMCS provisioning observation and Cloud Sales queue ownership."""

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

_OWNER = "sales.whmcs_provisioning"
_RECEIPTS = "verified WHMCS provisioning receipts"

SERVICE = SOTService(
    name=_OWNER,
    module="app.services.sales.whmcs_provisioning",
    owns=("WHMCS provisioning observation admission", "Cloud provisioning queue"),
    depends_on=("integration.inbox", "integration.runtime"),
    contract=ServiceContract(
        concerns=(
            ConcernContract(
                name="WHMCS provisioning observation admission",
                role=OwnerRole.APPLICATION_COORDINATOR,
                input_names=(
                    "WHMCS provisioning outcome",
                    "enabled webhook capability",
                ),
            ),
            ConcernContract(
                name="Cloud provisioning queue",
                role=OwnerRole.RESOLVER,
                input_names=(_RECEIPTS,),
            ),
        ),
        authoritative_inputs=(
            AuthorityInput(
                name="WHMCS provisioning outcome",
                owner="external:integration_provider",
                kind=AuthorityKind.EXTERNAL_OBSERVATION,
                source="Signed WHMCS provisioning success or failure event.",
            ),
            AuthorityInput(
                name="enabled webhook capability",
                owner="integration.runtime",
                kind=AuthorityKind.CONTROL_INPUT,
                source="Pinned enabled WHMCS binding and signing secret.",
            ),
            AuthorityInput(
                name=_RECEIPTS,
                owner="integration.inbox",
                kind=AuthorityKind.AUTHORITATIVE_RECORD,
                source="Verified and deduplicated WHMCS receipts in integration_inbox.",
            ),
        ),
        transaction=TransactionContract(
            mode=TransactionMode.COORDINATOR_MANAGED,
            boundary="One admission command persists the verified inbox receipt.",
            locking="Lock the capability binding and defer to inbox receipt locks.",
            idempotency="Exact binding and delivery ID replays return the original receipt.",
            retries="Conflicting payloads quarantine the installation and return a conflict.",
        ),
        errors=ErrorContract(
            domain_codes=(
                f"{_OWNER}.unavailable",
                f"{_OWNER}.invalid_signature",
                f"{_OWNER}.invalid_delivery",
                f"{_OWNER}.invalid_payload",
                f"{_OWNER}.delivery_conflict",
                *owner_command_boundary_error_codes(_OWNER),
            ),
            mapping_owner="WHMCS provisioning webhook adapter",
            retryable_codes=(f"{_OWNER}.unavailable",),
            fail_closed_on=(
                "disabled binding",
                "invalid signature",
                "identity conflict",
            ),
        ),
        events=EventContract(
            event_types=("sales.whmcs_provisioning.receive.v1",),
            schema_version=1,
            delivery_owner="integration.inbox",
            compatibility="V1 accepts positive WHMCS IDs and a dated success or failure.",
            replay="Identical events converge on a single durable receipt.",
        ),
        projections=(
            ProjectionContract(
                name="Cloud provisioning queue",
                input_names=(_RECEIPTS,),
                writer=_OWNER,
                freshness="Read the latest committed evidence on each request.",
                stale_behavior="Show recorded timestamps and no result for missing evidence.",
                drift_signal="Compare the displayed receipt to the committed provider history.",
                rebuild_operation="Rerun the projection directly over verified receipts.",
                repair_owner=_OWNER,
            ),
        ),
        migration=MigrationContract(
            state=AuthorityMigrationState.NATIVE, new_owner=_OWNER
        ),
        steward="Cloud sales and support",
        design_refs=("docs/designs/WHMCS_PROVISIONING_INTAKE.md",),
        test_refs=("tests/test_whmcs_provisioning.py",),
    ),
)
