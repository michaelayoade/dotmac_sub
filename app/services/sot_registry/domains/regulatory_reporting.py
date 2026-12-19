"""Canonical SOT declarations for regulatory reporting."""

from __future__ import annotations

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
from app.services.sot_registry.model import DomainSOT

DOMAIN = DomainSOT(
    domain="regulatory_reporting",
    services=(
        SOTService(
            name="ui.ncc_financial_report",
            module="app.services.ncc_financial_report",
            implementation_modules=(
                "app.services.integrations.ncc_financial_contracts",
            ),
            owns=("NCC annual financial report presentation",),
            depends_on=("integration.backoffice_adapter",),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="NCC annual financial report presentation",
                        role=OwnerRole.RESOLVER,
                        input_names=("annual financial query", "ERP financial report"),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="annual financial query",
                        owner="ui.ncc_financial_report",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Typed annual year and preserved pack navigation filters",
                    ),
                    AuthorityInput(
                        name="ERP financial report",
                        owner="external:backoffice",
                        kind=AuthorityKind.EXTERNAL_OBSERVATION,
                        source="Configured backoffice capability read decoded into FinancialSource",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary="Caller-owned read session; no business writes, flush or commit.",
                    locking="No mutation lock.",
                    idempotency="Same ERP response and year produce the same figures; retrieval time records freshness.",
                    retries="Refresh repeats a bounded capability read without changing financial records.",
                ),
                errors=ErrorContract(
                    domain_codes=("ui.ncc_financial_report.invalid_query",),
                    mapping_owner="app.web.admin.reports",
                    fail_closed_on=(
                        "Invalid reporting year",
                        "Mismatched ERP annual dates",
                        "Malformed report data",
                    ),
                ),
                projections=(
                    ProjectionContract(
                        name="NCC annual financial report presentation",
                        input_names=("annual financial query", "ERP financial report"),
                        writer="ui.ncc_financial_report",
                        freshness="Request-time ERP read with UTC retrieval time; no local financial cache.",
                        stale_behavior="Show unavailable without previous or invented figures.",
                        drift_signal="Unexpected annual dates, missing values, or ERP balance flag.",
                        rebuild_operation="query_report with the same FinancialReportQuery",
                        repair_owner="ui.ncc_financial_report",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="ui.ncc_financial_report",
                    verification="Typed port, source decoder, template and architecture tests",
                ),
                steward="regulatory compliance",
                design_refs=("docs/designs/NCC_FINANCIAL_REPORT_UI.md",),
                test_refs=(
                    "tests/test_ncc_financial_report.py",
                    "tests/architecture/test_ncc_financial_report_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="compliance.ncc_filing_profiles",
            module="app.services.ncc_filing",
            owns=("NCC filing profile lifecycle", "NCC filing projection"),
            depends_on=(
                "compliance.ncc_complaints_reporting",
                "control.settings_spec",
                "events.dispatcher",
                "observability.audit_log",
                "tenancy.operator_tenant",
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="NCC filing profile lifecycle",
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=(
                            "NCC workbook evidence",
                            "filing mapping commands",
                            "operator tenant scope",
                            "bounded complaints snapshot",
                            "NCC report SLA setting",
                        ),
                        canonical_writer="compliance.ncc_filing_profiles",
                    ),
                    ConcernContract(
                        name="NCC filing projection",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "published and draft filing profiles",
                            "operator tenant scope",
                            "bounded complaints snapshot",
                            "NCC report SLA setting",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="NCC workbook evidence",
                        owner="external:ncc",
                        kind=AuthorityKind.EXTERNAL_OBSERVATION,
                        source="uploaded validated template and data dictionary",
                    ),
                    AuthorityInput(
                        name="filing mapping commands",
                        owner="compliance.ncc_filing_profiles",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="typed import, mapping edit, verified case facts, and publication commands",
                    ),
                    AuthorityInput(
                        name="bounded complaints snapshot",
                        owner="compliance.ncc_complaints_reporting",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="completed week of native complaint facts and original intake provenance",
                    ),
                    AuthorityInput(
                        name="operator tenant scope",
                        owner="tenancy.operator_tenant",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Sub operator tenant identity and root transaction scope",
                    ),
                    AuthorityInput(
                        name="NCC report SLA setting",
                        owner="control.settings_spec",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="registered category and subcategory resolution rules",
                    ),
                    AuthorityInput(
                        name="published and draft filing profiles",
                        owner="compliance.ncc_filing_profiles",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="workbook bytes, versioned draft decisions, published profiles and ticket verifications",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.OWNER_MANAGED,
                    boundary="Each import, mapping edit, case verification or publication owns one atomic transaction.",
                    locking="Draft rows lock for edits and publication; the database serializes publication and review upserts.",
                    idempotency="Import command identifiers and published revision/preview evidence identify retries.",
                    retries="Stale draft revisions and changed weekly projections require review before retrying.",
                ),
                errors=ErrorContract(
                    domain_codes=(
                        *owner_command_boundary_error_codes(
                            "compliance.ncc_filing_profiles"
                        ),
                        "compliance.ncc_filing_profiles.invalid_profile",
                    ),
                    mapping_owner="NCC report, mapping editor and scheduled delivery adapters",
                    fail_closed_on=(
                        "invalid workbook",
                        "stale evidence",
                        "incomplete or invalid filing",
                    ),
                ),
                events=EventContract(
                    event_types=("ncc.filing_profile_changed",),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility="Stable profile identifier, change type, revision and effective week.",
                    replay="The event announces committed evidence; replay cannot edit a mapping or publish it.",
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="compliance.ncc_filing_profiles",
                ),
                steward="regulatory compliance",
                design_refs=(
                    "docs/designs/NCC_FILING_PROFILES.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_ncc_filing_profile.py",
                    "tests/integration/test_ncc_weekly_delivery_migration.py",
                    "tests/architecture/test_ncc_filing_profiles_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="compliance.ncc_complaints_reporting",
            module="app.services.ncc_complaints_report",
            owns=("NCC complaints report projection",),
            depends_on=(
                "customer.accounts",
                "support.ticket_lifecycle",
                "support.ticket_configuration",
                "control.settings_spec",
                "communications.team_inbox_threads",
            ),
            notes=(
                "Projects native support and subscriber facts into the NCC filing "
                "vocabulary. Only tickets linked to a native customer are in "
                "scope; approved internal operational tickets and explicit "
                "infrastructure selections are excluded alongside types marked "
                "Infrastructure in Ticket Settings. Missing filing facts stay explicit. "
                "The decision overview rebuilds from native records and the scores and "
                "categories supplied by the same request's filing projection."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="NCC complaints report projection",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "typed NCC report query",
                            "native customer-linked ticket facts and operational provenance",
                            "configured infrastructure ticket types",
                            "native subscriber facts",
                            "original inbox intake",
                            "NCC filing vocabulary",
                            "NCC report SLA setting",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="typed NCC report query",
                        owner="compliance.ncc_complaints_reporting",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="inclusive UTC complaint-created window",
                    ),
                    AuthorityInput(
                        name="native customer-linked ticket facts and operational provenance",
                        owner="support.ticket_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "customer-linked tickets, comments, stored NCC "
                            "classification, SLA timestamps, and operational-source "
                            "evidence"
                        ),
                    ),
                    AuthorityInput(
                        name="configured infrastructure ticket types",
                        owner="support.ticket_configuration",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="current Ticket Settings infrastructure target policy",
                    ),
                    AuthorityInput(
                        name="native subscriber facts",
                        owner="customer.accounts",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="subscriber identity and captured NCC geography",
                    ),
                    AuthorityInput(
                        name="original inbox intake",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="channel on the native conversation linked by the support ticket",
                    ),
                    AuthorityInput(
                        name="NCC filing vocabulary",
                        owner="external:ncc",
                        kind=AuthorityKind.EXTERNAL_OBSERVATION,
                        source=(
                            "versioned NCC CSV columns, categories, geography, "
                            "and validation rules"
                        ),
                    ),
                    AuthorityInput(
                        name="NCC report SLA setting",
                        owner="control.settings_spec",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="registered category and subcategory resolution rules",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary=(
                        "The caller owns a read session; the query never flushes "
                        "or commits."
                    ),
                    locking="Committed native facts require no mutation lock.",
                    idempotency=(
                        "The same committed facts, infrastructure settings, and "
                        "UTC window produce the same ordered rows."
                    ),
                    retries=(
                        "Bounded read retries are safe; invalid windows fail before "
                        "querying."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=("compliance.ncc_complaints_reporting.invalid_query",),
                    mapping_owner=(
                        "NCC report web, pack, and scheduled-delivery adapters"
                    ),
                    fail_closed_on=(
                        "invalid or ambiguous reporting window",
                        "unavailable or invalid infrastructure configuration",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.CUT_OVER,
                    old_owner="dotmac_crm NCC complaints report projection",
                    new_owner="compliance.ncc_complaints_reporting",
                    verification=("native row, validation, CSV, route, and pack tests"),
                    cutover_gate="CRM versus native bounded-window comparison",
                    fallback_retirement=(
                        "CRM report route retires under the CRM web retirement gate"
                    ),
                ),
                steward="regulatory compliance",
                design_refs=(
                    "docs/designs/NCC_WEEKLY_REPORT_DELIVERY.md",
                    "docs/designs/CRM_REPORT_DATA_FLOW_GUIDE.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_ncc_complaints_report.py",
                    "tests/test_ncc_workbook.py",
                ),
            ),
        ),
    ),
    entrypoints=("app.web.admin.reports", "app.services.ncc_regulatory_pack"),
    setting_domains=("reporting",),
    rule=(
        "NCC filings project only authoritative native facts and expose every "
        "missing required value; report adapters never infer or write business state."
    ),
)
