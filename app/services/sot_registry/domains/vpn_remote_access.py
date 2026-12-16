"""Canonical SOT declarations for the vpn_remote_access domain."""

from __future__ import annotations

from app.services.automation_contracts import (
    AutomationCatalogItem,
    AutomationCatalogState,
    AutomationDomainCapabilities,
)
from app.services.sot_manifest import (
    AuthorityInput,
    AuthorityKind,
    AuthorityMigrationState,
    ConcernContract,
    ErrorContract,
    EventContract,
    MigrationContract,
    OwnerRole,
    ServiceContract,
    SOTService,
    TransactionContract,
    TransactionMode,
    owner_command_boundary_error_codes,
)
from app.services.sot_registry.model import DomainSOT

DOMAIN = DomainSOT(
    domain="vpn_remote_access",
    services=(
        SOTService(
            name="vpn.openvpn_clients",
            module="app.services.openvpn_clients",
            implementation_modules=(
                "app.services.openvpn_contracts",
                "app.services.openvpn_key_material",
            ),
            owns=("OpenVPN client admission", "OpenVPN client list and totals"),
            depends_on=("auth.staff_provisioning", "events.owner_outputs"),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="OpenVPN client admission",
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=(
                            "OpenVPN client rows",
                            "authenticated staff principal",
                            "server endpoint setting",
                        ),
                        canonical_writer="vpn.openvpn_clients",
                    ),
                    ConcernContract(
                        name="OpenVPN client list and totals",
                        role=OwnerRole.RESOLVER,
                        input_names=("OpenVPN client rows",),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="OpenVPN client rows",
                        owner="vpn.openvpn_clients",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="openvpn_clients; original per-client payloads retain migration provenance",
                    ),
                    AuthorityInput(
                        name="authenticated staff principal",
                        owner="auth.staff_provisioning",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="active SystemUser resolved by authenticated principal_id",
                    ),
                    AuthorityInput(
                        name="server endpoint setting",
                        owner="control.domain_settings",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="one unambiguous network.openvpn_server_config setting",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.OWNER_MANAGED,
                    boundary="create enters execute_owner_command once on an adapter-created transaction-free session; queries never complete transactions.",
                    locking="Migration-created singleton row FOR UPDATE serializes all admissions and address allocation; source settings are locked and frozen by migration 721.",
                    idempotency="Command UUID is client UUID; replay requires the same authenticated principal and input fingerprint and returns the same encrypted configuration.",
                    retries="Retry a rolled-back admission with the same typed command and request UUID; changed inputs fail closed.",
                ),
                errors=ErrorContract(
                    domain_codes=owner_command_boundary_error_codes(
                        "vpn.openvpn_clients"
                    )
                    + tuple(
                        f"vpn.openvpn_clients.{suffix}"
                        for suffix in (
                            "invalid_actor",
                            "invalid_query",
                            "invalid_client",
                            "invalid_endpoint",
                            "ambiguous_endpoint",
                            "migration_required",
                            "idempotency_conflict",
                            "address_exhausted",
                        )
                    ),
                    mapping_owner="VPN web adapter",
                    fail_closed_on=(
                        "ambiguous source, missing migration, identity mismatch, address exhaustion or changed request",
                    ),
                ),
                events=EventContract(
                    event_types=("openvpn.client.created",),
                    schema_version=1,
                    delivery_owner="events.owner_outputs",
                    compatibility="Version 1 carries only the client UUID and standard owner-output envelope; no configuration or key material.",
                    replay="The client UUID and fingerprint prevent duplicate admission and repeat output on replay.",
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.CUT_OVER,
                    old_owner="network.openvpn_clients JSON via web_vpn_management",
                    new_owner="vpn.openvpn_clients",
                    verification="Real predecessor/fresh Alembic rehearsals, backfill preservation, query bounds, admission rollback and authenticated route tests.",
                    cutover_gate="Migration 721 verifies every legacy object was inserted, retains exact payloads and freezes the old JSON before code uses relational reads.",
                    fallback_retirement="No runtime client-list JSON read/write or fallback remains; database trigger prevents the old writer from returning.",
                ),
                steward="network operations",
                design_refs=(
                    "docs/designs/OPENVPN_CLIENT_STORAGE.md",
                    "docs/UI_TABLE_INVENTORY.md",
                ),
                test_refs=(
                    "tests/test_openvpn_clients.py",
                    "tests/integration/test_openvpn_client_storage.py",
                    "tests/architecture/test_openvpn_client_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="vpn.key_material",
            module="app.services.wireguard_crypto",
            owns=(
                "WireGuard keypair generation",
                "private-key at-rest encryption",
            ),
        ),
        SOTService(
            name="vpn.system_interface",
            module="app.services.wireguard_system",
            owns=(
                "VPS-local WireGuard interface state",
                "system peer projection to the running interface",
            ),
            depends_on=("vpn.key_material",),
        ),
        SOTService(
            name="vpn.wireguard",
            module="app.services.wireguard",
            owns=(
                "WireGuard server and peer lifecycle",
                "peer config and MikroTik RouterOS script generation",
            ),
            depends_on=("vpn.system_interface", "vpn.key_material"),
        ),
        SOTService(
            name="vpn.routing_readiness",
            module="app.services.vpn_routing",
            owns=("VPN interface readiness for device access",),
            depends_on=("vpn.system_interface",),
        ),
    ),
    entrypoints=(
        "app.api.wireguard",
        "app.tasks.wireguard",
        "app.services.web_vpn_servers",
        "app.services.web_vpn_peers",
        "app.services.web_vpn_management",
    ),
    rule="Admin VPN routes and device-access callers resolve WireGuard "
    "server/peer lifecycle, config and RouterOS script generation, key "
    "material, and interface readiness through these owners. web_vpn_* "
    "adapters and device-access code do not build WireGuard config, "
    "mutate peers, or write the system interface directly. The Redis "
    "vpn_cache is a rebuildable projection, never a source of truth.",
    automation=AutomationDomainCapabilities(
        catalog_items=(
            AutomationCatalogItem(
                key="maintenance.wireguard_housekeeping",
                label="WireGuard log and token cleanup",
                group="Maintenance and reliability",
                state=AutomationCatalogState.unavailable,
                explanation="Cleanup deletes expired security records and tokens; the existing owner must define a safe maintenance contract before Center management.",
            ),
            AutomationCatalogItem(
                key="network.vpn_control_and_health_jobs",
                label="VPN control and health jobs",
                group="Network and monitoring",
                state=AutomationCatalogState.unavailable,
                explanation="VPN control and health checks remain operator-started or schedule-managed; no Center trigger/action contract is registered.",
            ),
        ),
    ),
)
