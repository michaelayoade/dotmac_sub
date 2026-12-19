"""Canonical SOT declarations for the notifications_communications domain."""

from __future__ import annotations

from app.services.automation_contracts import (
    AutomationActionCapability,
    AutomationActionInput,
    AutomationCatalogItem,
    AutomationCatalogState,
    AutomationConditionField,
    AutomationDomainCapabilities,
    AutomationOperator,
    AutomationTriggerCapability,
    AutomationValueType,
)
from app.services.custom_field_contracts import (
    CustomFieldDomainCapabilities,
    CustomFieldTargetCapability,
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
    ProjectionContract,
    ServiceContract,
    SOTService,
    TransactionContract,
    TransactionMode,
    owner_command_boundary_error_codes,
)
from app.services.sot_registry.model import DomainSOT
from app.services.sot_registry.payment_email_contracts import PAYMENT_EMAIL_SERVICES


def _team_inbox_contract(
    *,
    service_name: str,
    concerns: tuple[tuple[str, OwnerRole], ...],
    inputs: tuple[AuthorityInput, ...],
    transaction_mode: TransactionMode,
    transaction_contract: TransactionContract | None = None,
    event_types: tuple[str, ...] = (),
    emits_events: bool = False,
    projections: tuple[str, ...] = (),
    projection_contracts: tuple[ProjectionContract, ...] | None = None,
    domain_error_codes: tuple[str, ...] = (),
    retryable_codes: tuple[str, ...] = (),
    mapping_owner: str = "Team Inbox transport and web adapters",
    design_refs: tuple[str, ...] | None = None,
    test_refs: tuple[str, ...] | None = None,
) -> ServiceContract:
    """Build the uniformly complete contract shared by the Inbox owner family."""

    input_names = tuple(item.name for item in inputs)
    writer_roles = {
        OwnerRole.AUTHORITATIVE_RECORD,
        OwnerRole.OBSERVATION_COLLECTOR,
        OwnerRole.COMMAND_WRITER,
        OwnerRole.RECONCILER,
        OwnerRole.PROJECTION_WRITER,
    }
    has_writer = any(role in writer_roles for _name, role in concerns)
    boundary_codes = (
        owner_command_boundary_error_codes(service_name)
        if transaction_mode
        in {TransactionMode.OWNER_MANAGED, TransactionMode.COORDINATOR_MANAGED}
        else ()
    )
    return ServiceContract(
        concerns=tuple(
            ConcernContract(
                name=name,
                role=role,
                input_names=input_names,
                canonical_writer=service_name if role in writer_roles else None,
            )
            for name, role in concerns
        ),
        authoritative_inputs=inputs,
        transaction=transaction_contract
        or TransactionContract(
            mode=transaction_mode,
            boundary=(
                "Public commands enter execute_owner_command once on a transaction-free "
                "session; participants only flush; read and transport owners never "
                "complete a business transaction."
            ),
            locking=(
                "Conversation, observation, assignment, contact-link, message, and read "
                "cursor identities are locked in stable aggregate order; database unique "
                "constraints arbitrate concurrent provider and operator retries."
            ),
            idempotency=(
                "Provider/account/event identity, external message identity, communication "
                "intent identity, active assignment/contact uniqueness, and operator read "
                "cursors replay the same stable outcome or reject changed evidence."
            ),
            retries=(
                "Adapters retry only after complete rollback; deterministic duplicates and "
                "reordered receipts return stable non-regressing outcomes."
            ),
        ),
        errors=ErrorContract(
            domain_codes=(
                f"{service_name}.invalid_command",
                f"{service_name}.invalid_observation",
                f"{service_name}.invalid_read_time",
                f"{service_name}.not_found",
                f"{service_name}.conversation_not_found",
                f"{service_name}.message_not_found",
                f"{service_name}.message_scope_mismatch",
                f"{service_name}.observation_not_found",
                f"{service_name}.identity_collision",
                f"{service_name}.provider_event_identity_collision",
                f"{service_name}.command_rejected",
                *domain_error_codes,
                *boundary_codes,
            ),
            mapping_owner=mapping_owner,
            retryable_codes=retryable_codes,
            fail_closed_on=(
                "unverified provider provenance",
                "ambiguous contact identity",
                "provider identity reuse with changed evidence",
                "stale or cross-conversation operator input",
            ),
        ),
        events=(
            EventContract(
                event_types=event_types or (f"{service_name}.changed.v1",),
                schema_version=1,
                delivery_owner="events.dispatcher",
                compatibility=(
                    "Version 1 carries stable message, conversation, participant, channel, "
                    "command/correlation, provenance, and outcome identifiers without raw "
                    "provider payloads."
                ),
                replay=(
                    "Authoritative Inbox rows plus observation, intent, assignment, contact, "
                    "receipt, and read-cursor evidence deterministically rebuild projections."
                ),
            )
            if has_writer or emits_events
            else None
        ),
        projections=projection_contracts
        if projection_contracts is not None
        else tuple(
            ProjectionContract(
                name=name,
                input_names=input_names,
                writer=service_name,
                freshness="Transaction-current for database reads; realtime is best effort.",
                stale_behavior=(
                    "Database truth remains usable with explicit freshness; realtime clients "
                    "refetch when an event is missed or unavailable."
                ),
                drift_signal=(
                    "Projection parity queries compare cohort counts, read cursors, receipt "
                    "order, contact links, and current conversation/message state."
                ),
                rebuild_operation=(
                    "The owner recomputes the projection from authoritative Inbox rows and "
                    "committed provider observations without replaying transports."
                ),
                repair_owner=service_name,
            )
            for name in projections
        ),
        migration=MigrationContract(
            state=AuthorityMigrationState.COMPLETE,
            old_owner=(
                "communications.team_inbox catch-all plus route-owned list contracts and "
                "helper-level transaction completion"
            ),
            new_owner=service_name,
            verification=(
                "Focused Inbox behavior, idempotency, projection, UI contract, and architecture tests."
            ),
            cutover_gate=(
                "Every adapter delegates to the typed owner and all provider facts are durable before consequences."
            ),
            fallback_retirement=(
                "The catch-all legacy manifest rows, route list definition, raw provider decision paths, and helper commits are removed."
            ),
        ),
        steward="customer experience platform",
        design_refs=design_refs
        or (
            "docs/designs/TEAM_INBOX_SOURCE_OF_TRUTH.md",
            "docs/SOT_RELATIONSHIP_MAP.md",
            "docs/UI_INFORMATION_AND_ACTION_STANDARD.md",
        ),
        test_refs=test_refs
        or (
            "tests/test_team_inbox_sot_completion.py",
            "tests/architecture/test_team_inbox_boundaries.py",
            "tests/architecture/test_team_inbox_sot_contracts.py",
        ),
    )


DOMAIN = DomainSOT(
    domain="notifications_communications",
    setting_domains=(
        "notification",
        "comms",
    ),
    services=(
        *PAYMENT_EMAIL_SERVICES,
        SOTService(
            name="communications.customer_bulk_messages",
            module="app.services.customer_bulk_messages",
            owns=(
                "durable customer bulk message admission and materialization",
                "customer bulk message receipt and delivery status",
                "admin-wide customer bulk message history",
            ),
            depends_on=(
                "communications.customer_bulk_message_evaluation",
                "communications.notification_service",
                "auth.staff_provisioning",
                "events.dispatcher",
            ),
            contract=_team_inbox_contract(
                service_name="communications.customer_bulk_messages",
                concerns=(
                    (
                        "durable customer bulk message admission and materialization",
                        OwnerRole.COMMAND_WRITER,
                    ),
                    (
                        "customer bulk message receipt and delivery status",
                        OwnerRole.RESOLVER,
                    ),
                    (
                        "admin-wide customer bulk message history",
                        OwnerRole.RESOLVER,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="bulk send receipts",
                        owner="communications.customer_bulk_messages",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="system_jobs rows scoped to job_type customer_bulk_message",
                    ),
                    AuthorityInput(
                        name="canonical sender account",
                        owner="auth.staff_provisioning",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="system_users display_name and canonical first and last name joined by recorded owner_actor_id",
                    ),
                    AuthorityInput(
                        name="bulk delivery outcomes",
                        owner="communications.notification_service",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="receipt-linked notifications and active notification_deliveries; current state and confirmed timestamps",
                    ),
                    AuthorityInput(
                        name="confirmed message impact",
                        owner="communications.customer_bulk_message_evaluation",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="typed drift-bound audience and materialization counts",
                    ),
                ),
                transaction_mode=TransactionMode.OWNER_MANAGED,
                transaction_contract=TransactionContract(
                    mode=TransactionMode.OWNER_MANAGED,
                    boundary="Each public command enters execute_owner_command once; receipt completion and notification materialization commit atomically.",
                    locking="Existing unique job_type/job_id constraint arbitrates acceptance; row locks serialize replay; skip-locked claims avoid concurrent materialization.",
                    idempotency="Actor-scoped UUID and canonical request fingerprint replay a receipt before impact revalidation; changed inputs fail closed.",
                    retries="Permanent 60-second outbox drain recovers broker failures and 15-minute stale leases; three bounded preparation attempts; notification retries retain their owner.",
                ),
                projection_contracts=(
                    ProjectionContract(
                        name="admin-wide customer bulk message history",
                        input_names=(
                            "bulk send receipts",
                            "canonical sender account",
                            "bulk delivery outcomes",
                            "confirmed message impact",
                        ),
                        writer="communications.customer_bulk_messages",
                        freshness="Fresh database read on every request, with refreshed_at and no-store responses.",
                        stale_behavior="Manual refresh recomputes; unavailable evidence never implies delivered or accepted.",
                        drift_signal="Missing receipt-linked notifications or mismatch between unique outcomes and materialization counts.",
                        rebuild_operation="history and history_detail use PostgreSQL metadata paging, window deduplication and aggregates; only page rows return to Python. Missing receipt evidence produces an explicit incomplete row with unknown totals. Refresh rebuilds without transport calls.",
                        repair_owner="communications.customer_bulk_messages",
                    ),
                ),
                event_types=("customer_bulk_message.changed",),
                domain_error_codes=(
                    "communications.customer_bulk_messages.idempotency_conflict",
                    "communications.customer_bulk_messages.impact_changed",
                    "communications.customer_bulk_messages.command_required",
                ),
                design_refs=(
                    "docs/designs/LIFECYCLE_COMMUNICATIONS_SOT.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_customer_bulk_message_receipts.py",
                    "tests/test_customer_bulk_message_history.py",
                    "tests/integration/test_bulk_history_postgres.py",
                    "tests/architecture/test_customer_bulk_message_history_boundary.py",
                    "tests/architecture/test_customer_bulk_message_receipt_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="communications.customer_bulk_message_evaluation",
            module="app.services.customer_bulk_message_evaluation",
            owns=(
                "customer bulk message preview",
                "customer bulk message delivery materialization",
            ),
            depends_on=(
                "communications.intents",
                "communications.customer_policy",
                "customer.identity_scope",
            ),
            contract=_team_inbox_contract(
                service_name="communications.customer_bulk_message_evaluation",
                concerns=(
                    ("customer bulk message preview", OwnerRole.RESOLVER),
                    (
                        "customer bulk message delivery materialization",
                        OwnerRole.COMMAND_WRITER,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="typed message specification",
                        owner="communications.customer_bulk_messages",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="BulkMessageSpec with preview scope and impact evidence",
                    ),
                    AuthorityInput(
                        name="recipient policy decisions",
                        owner="communications.customer_policy",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="authoritative cohort policy query",
                    ),
                ),
                transaction_mode=TransactionMode.PARTICIPANT,
                transaction_contract=TransactionContract(
                    mode=TransactionMode.PARTICIPANT,
                    boundary="Preview reads persisted templates; materialization is flush-only inside communications.customer_bulk_messages.",
                    locking="Host receipt lock serializes each request; communication intent uniqueness retains recipient deduplication.",
                    idempotency="Existing impact-token/subscriber communication-intent identity replays delivery rows.",
                    retries="Host owner rolls back before recording preparation failure; scope or template drift fails closed.",
                ),
                event_types=("communication_intent.planned",),
                design_refs=("docs/designs/LIFECYCLE_COMMUNICATIONS_SOT.md",),
                test_refs=(
                    "tests/test_customer_bulk_actions.py",
                    "tests/architecture/test_customer_bulk_message_receipt_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="communication.document_delivery",
            module="app.services.document_delivery",
            owns=(
                "branded document email delivery sequence",
                "document delivery idempotency arbitration",
            ),
            depends_on=(
                "communications.intents",
                "events.dispatcher",
                "observability.audit_log",
                "party.registry",
            ),
            notes=(
                "Owns the SEQUENCE every emailed document repeats â€” arbitrate "
                "the idempotency key, render branded bodies, submit one "
                "communication intent, derive queued-or-suppressed, stage "
                "audit, emit the domain event. It deliberately owns no "
                "storage: each document type keeps its own typed row and passes "
                "a record callback, because a Quote delivery request is "
                "contractual evidence with RESTRICT foreign keys while a shared "
                "catalog is marketing. Duplicated rows are acceptable when the "
                "content genuinely differs; duplicated decisions are not. "
                "Suppression, dedupe and channel policy stay with "
                "communications.intents; recipient resolution stays with "
                "party.registry."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="branded document email delivery sequence",
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=(
                            "resolved email recipient",
                            "staged document artifact",
                            "document composition",
                        ),
                        canonical_writer="communication.document_delivery",
                    ),
                    ConcernContract(
                        name="document delivery idempotency arbitration",
                        role=OwnerRole.POLICY,
                        input_names=("prior delivery under the same key",),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="resolved email recipient",
                        owner="party.registry",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "party.resolve_email_recipient â€” active email contact "
                            "point, primary then oldest then id"
                        ),
                    ),
                    AuthorityInput(
                        name="staged document artifact",
                        owner="sales.quote_documents",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "an immutable rendered export staged by the document "
                            "type before delivery is attempted"
                        ),
                    ),
                    AuthorityInput(
                        name="document composition",
                        owner="sales.quote_delivery",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "subject, body, template code, category and brand "
                            "supplied by the document type"
                        ),
                    ),
                    AuthorityInput(
                        name="prior delivery under the same key",
                        owner="sales.quote_delivery",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "the document type's own delivery table, read by the "
                            "caller and passed in â€” this owner never reads "
                            "storage it does not own"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.PARTICIPANT,
                    boundary=(
                        "Runs inside the calling owner's command transaction. "
                        "Submits the intent, invokes the caller's record "
                        "callback, stages audit and emits the event, then "
                        "flushes. Never commits or rolls back â€” the document "
                        "owner's command boundary does."
                    ),
                    locking=(
                        "Acquires no locks. The document type locks its own "
                        "entity before calling (Quote takes SELECT ... FOR "
                        "UPDATE), so two concurrent sends of one document "
                        "serialise at the caller rather than here."
                    ),
                    idempotency=(
                        "The key is mandatory; an un-keyed send cannot be safely "
                        "retried and is refused. Same key with the same document "
                        "replays the original outcome and writes nothing. Same "
                        "key with a DIFFERENT document raises "
                        "idempotency_conflict rather than sending a second time. "
                        "Replay is arbitrated before the recipient is resolved, "
                        "so learning what was already sent cannot fail because "
                        "the address was since deactivated."
                    ),
                    retries=(
                        "Safe to retry under the same key: a retry replays "
                        "rather than re-sending. The record callback runs only "
                        "after the intent is submitted, so a failed submit "
                        "leaves no delivery row behind."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "communication.document_delivery.idempotency_key_required",
                        "communication.document_delivery.idempotency_conflict",
                    ),
                    mapping_owner="the calling document owner's HTTP adapter",
                    fail_closed_on=(
                        "communication.document_delivery.idempotency_conflict",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.CUT_OVER,
                    new_owner="communication.document_delivery",
                    old_owner="sales.quote_delivery",
                    verification=(
                        "sales.quote_delivery was migrated onto this owner with "
                        "its existing behaviour tests unchanged, including "
                        "replay, suppression and audit assertions â€” the "
                        "abstraction was proved against a real path rather than "
                        "one invented to fit it."
                    ),
                    cutover_gate=(
                        "Each new emailed document type calls this owner instead "
                        "of rebuilding the sequence; tests/architecture/"
                        "test_quote_document_delivery_boundary.py asserts the "
                        "Quote adapter does not construct its own intent."
                    ),
                    fallback_retirement=(
                        "No parallel path remains for Quote delivery; the "
                        "in-module sequence was removed, not deprecated."
                    ),
                ),
                events=EventContract(
                    event_types=("quote.delivery_requested",),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "The envelope is document-kind tagged rather than "
                        "quote-specific â€” document_kind, entity_id, delivery_id, "
                        "communication_intent_id, artifact_id, queued â€” so a new "
                        "document type adds an event type without changing the "
                        "shape consumers already parse."
                    ),
                    replay=(
                        "Emitted once per non-replayed send, inside the caller's "
                        "transaction, so a rolled-back command emits nothing. A "
                        "replayed idempotency key emits no event: the send it "
                        "refers to already emitted one."
                    ),
                ),
                steward="Sales and Communications",
                design_refs=("docs/PLAN_FAMILY_ARCHITECTURE.md",),
                test_refs=(
                    "tests/test_quote_documents_and_delivery.py",
                    "tests/test_party_email_recipient.py",
                    "tests/architecture/test_quote_document_delivery_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="communications.ncc_weekly_delivery",
            module="app.services.ncc_report_email",
            owns=(
                "NCC weekly delivery configuration",
                "NCC weekly report occurrence and artifact",
            ),
            depends_on=(
                "compliance.ncc_complaints_reporting",
                "compliance.ncc_filing_profiles",
                "communications.intents",
                "control.settings_spec",
                "events.dispatcher",
                "observability.audit_log",
                "scheduler.registry",
            ),
            notes=(
                "The scheduler polls only. This owner decides Tuesday/local-time "
                "eligibility, stores the exact CSV, arbitrates one local-date "
                "occurrence, and stages one durable attachment delivery intent."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="NCC weekly delivery configuration",
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=(
                            "typed NCC delivery configuration command",
                            "registered NCC delivery settings",
                        ),
                        canonical_writer="communications.ncc_weekly_delivery",
                    ),
                    ConcernContract(
                        name="NCC weekly report occurrence and artifact",
                        role=OwnerRole.AUTHORITATIVE_RECORD,
                        input_names=(
                            "registered NCC delivery settings",
                            "typed NCC complaints snapshot",
                            "published NCC filing projection",
                            "scheduled evaluation time",
                            "durable communication intent outcome",
                        ),
                        canonical_writer="communications.ncc_weekly_delivery",
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="typed NCC delivery configuration command",
                        owner="communications.ncc_weekly_delivery",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="validated operator command and CommandContext",
                    ),
                    AuthorityInput(
                        name="registered NCC delivery settings",
                        owner="control.settings_spec",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "database-authoritative notification settings with "
                            "Tuesday default"
                        ),
                    ),
                    AuthorityInput(
                        name="published NCC filing projection",
                        owner="compliance.ncc_filing_profiles",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="versioned filing rows, validation decisions, and exact CSV bytes",
                    ),
                    AuthorityInput(
                        name="typed NCC complaints snapshot",
                        owner="compliance.ncc_complaints_reporting",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="native bounded-window NCC complaint rows",
                    ),
                    AuthorityInput(
                        name="scheduled evaluation time",
                        owner="external:system_clock",
                        kind=AuthorityKind.EXTERNAL_OBSERVATION,
                        source=(
                            "explicit UTC scheduler observation converted to the "
                            "configured zone"
                        ),
                    ),
                    AuthorityInput(
                        name="durable communication intent outcome",
                        owner="communications.intents",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "queued operational email notification and typed "
                            "attachment reference"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.OWNER_MANAGED,
                    boundary=(
                        "Each public configuration or occurrence command enters "
                        "execute_owner_command once; settings, run evidence, artifact, "
                        "intent, audit, and event commit atomically."
                    ),
                    locking=(
                        "The enabled setting and existing scheduled-local-date run are "
                        "locked; a database unique constraint arbitrates concurrent "
                        "first runs."
                    ),
                    idempotency=(
                        "The schedule key plus local date identifies one occurrence "
                        "and "
                        "the communication intent uses the same stable dedupe identity."
                    ),
                    retries=(
                        "Failed artifact or intent work is rolled back to a durable "
                        "failed run through the owner savepoint; a later Tuesday poll "
                        "repairs it."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "communications.ncc_weekly_delivery.invalid_configuration",
                        "communications.ncc_weekly_delivery.artifact_generation_failed",
                        "communications.ncc_weekly_delivery."
                        "artifact_or_delivery_failed",
                        "communications.ncc_weekly_delivery.delivery_intent_failed",
                        "communications.ncc_weekly_delivery.artifact_not_found",
                        "communications.ncc_weekly_delivery.artifact_integrity_failed",
                        *owner_command_boundary_error_codes(
                            "communications.ncc_weekly_delivery"
                        ),
                    ),
                    mapping_owner="NCC report web and Celery adapters",
                    retryable_codes=(
                        "communications.ncc_weekly_delivery.artifact_generation_failed",
                        "communications.ncc_weekly_delivery."
                        "artifact_or_delivery_failed",
                        "communications.ncc_weekly_delivery.delivery_intent_failed",
                    ),
                    fail_closed_on=(
                        "missing or malformed recipient configuration",
                        "invalid timezone or local schedule",
                        "artifact integrity failure",
                        "ambiguous occurrence identity",
                    ),
                ),
                events=EventContract(
                    event_types=(
                        "ncc.weekly_delivery_configuration_changed",
                        "ncc.weekly_report_queued",
                    ),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "Version 1 exposes stable run, notification, local-date, and "
                        "aggregate count evidence without recipient addresses or "
                        "workbook data."
                    ),
                    replay=(
                        "The run row and immutable artifact rebuild queue evidence; "
                        "the communication-intent dedupe key prevents a second "
                        "delivery."
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.SHADOWING,
                    old_owner=(
                        "dotmac_crm ncc_report_email service and five-minute task"
                    ),
                    new_owner="communications.ncc_weekly_delivery",
                    verification=(
                        "Tuesday eligibility, CRM configuration parity, XLSX "
                        "attachment, concurrency, retry, route, migration, and "
                        "delivery evidence tests"
                    ),
                    cutover_gate=(
                        "one accepted staging Tuesday delivery of the migrated "
                        "configuration"
                    ),
                    fallback_retirement=(
                        "disable and remove the CRM NCC scheduled task after cutover "
                        "evidence"
                    ),
                ),
                steward="regulatory compliance and customer communications",
                design_refs=(
                    "docs/designs/NCC_WEEKLY_REPORT_DELIVERY.md",
                    "docs/designs/CRM_WEB_RETIREMENT.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_ncc_weekly_delivery.py",
                    "tests/integration/test_ncc_weekly_delivery_migration.py",
                    "tests/architecture/test_ncc_weekly_delivery_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="communications.surveys",
            module="app.services.surveys",
            owns=(
                "survey lifecycle and content",
                "survey invitation records",
                "survey response records",
                "survey response review",
                "survey feedback report",
            ),
            depends_on=(
                "party.registry",
                "customer.accounts",
                "support.ticket_lifecycle",
                "operations.field_completion",
                "communications.intents",
                "events.store",
            ),
            notes=(
                "Survey creation always records a draft. Public response and "
                "automatic trigger eligibility require both active lifecycle "
                "status and is_active=true. Ticket and field adapters consume "
                "committed owner events; they never poll or infer completion."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="survey lifecycle and content",
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=(
                            "typed Survey command",
                            "authenticated administrator Person binding",
                            "persisted Survey aggregate",
                        ),
                        canonical_writer="communications.surveys",
                    ),
                    ConcernContract(
                        name="survey invitation records",
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=(
                            "persisted Survey aggregate",
                            "committed ticket closure outcome",
                            "committed work-order completion outcome",
                            "canonical subscriber identity",
                            "durable communication intent outcome",
                        ),
                        canonical_writer="communications.surveys",
                    ),
                    ConcernContract(
                        name="survey response records",
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=(
                            "persisted Survey aggregate",
                            "typed public Survey response",
                        ),
                        canonical_writer="communications.surveys",
                    ),
                    ConcernContract(
                        name="survey response review",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "persisted Survey aggregate",
                            "persisted Survey responses",
                        ),
                    ),
                    ConcernContract(
                        name="survey feedback report",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "persisted Survey aggregate",
                            "persisted Survey responses",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="persisted Survey responses",
                        owner="communications.surveys",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "SurveyResponse saved answers, submission time and "
                            "optional rating/NPS values"
                        ),
                    ),
                    AuthorityInput(
                        name="typed Survey command",
                        owner="communications.surveys",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "SurveyCreate, SurveyUpdate, lifecycle and send command "
                            "objects validated before explicit field assignment"
                        ),
                    ),
                    AuthorityInput(
                        name="authenticated administrator Person binding",
                        owner="party.registry",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "active SystemUser.person_party_id reviewed Person Party "
                            "binding resolved inside the create command"
                        ),
                    ),
                    AuthorityInput(
                        name="persisted Survey aggregate",
                        owner="communications.surveys",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Survey lifecycle, content, trigger, public access, "
                            "metrics and invitation rows"
                        ),
                    ),
                    AuthorityInput(
                        name="committed ticket closure outcome",
                        owner="support.ticket_lifecycle",
                        kind=AuthorityKind.OBSERVATION,
                        source=(
                            "ticket.resolution_confirmed durable event with "
                            "canonical subscriber identity"
                        ),
                    ),
                    AuthorityInput(
                        name="committed work-order completion outcome",
                        owner="operations.field_completion",
                        kind=AuthorityKind.OBSERVATION,
                        source=(
                            "work_order.field_outcome_recorded durable event whose "
                            "outcome is complete"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical subscriber identity",
                        owner="customer.accounts",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="active Subscriber row addressed by the owner event",
                    ),
                    AuthorityInput(
                        name="durable communication intent outcome",
                        owner="communications.intents",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "deduplicated Survey invitation communication intent and "
                            "notification outbox rows"
                        ),
                    ),
                    AuthorityInput(
                        name="typed public Survey response",
                        owner="communications.surveys",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "SubmitSurveyResponseCommand answers validated against "
                            "the stored typed question contract"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.OWNER_MANAGED,
                    boundary=(
                        "Every create, edit, lifecycle, invitation and response "
                        "mutation enters execute_owner_command once on a "
                        "transaction-free adapter session; nested communication "
                        "helpers only flush."
                    ),
                    locking=(
                        "Lifecycle, send and response commands lock the Survey; "
                        "tracked responses also lock the invitation. Public slug, "
                        "creation key and event-recipient unique constraints "
                        "arbitrate concurrent winners."
                    ),
                    idempotency=(
                        "Creation keys bind to a content fingerprint; automatic "
                        "invitations are unique per Survey, recipient and source "
                        "event; tracked invitations admit one response."
                    ),
                    retries=(
                        "Exact creation and trigger retries replay their persisted "
                        "outcome. Constraint conflicts map to stable domain errors; "
                        "other transaction failures roll back for caller retry."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        *owner_command_boundary_error_codes("communications.surveys"),
                        "communications.surveys.answer_required",
                        "communications.surveys.choice_invalid",
                        "communications.surveys.closed_survey",
                        "communications.surveys.creator_not_authorized",
                        "communications.surveys.creator_person_unresolved",
                        "communications.surveys.duplicate_answer",
                        "communications.surveys.duplicate_question_key",
                        "communications.surveys.free_text_too_long",
                        "communications.surveys.idempotency_conflict",
                        "communications.surveys.idempotency_key_invalid",
                        "communications.surveys.idempotency_key_required",
                        "communications.surveys.invalid_questions",
                        "communications.surveys.invitation_completed",
                        "communications.surveys.invitation_unavailable",
                        "communications.surveys.nps_invalid",
                        "communications.surveys.pause_requires_active",
                        "communications.surveys.public_slug_duplicate",
                        "communications.surveys.questions_required",
                        "communications.surveys.rating_invalid",
                        "communications.surveys.recipient_not_found",
                        "communications.surveys.response_not_found",
                        "communications.surveys.survey_expired",
                        "communications.surveys.survey_inactive",
                        "communications.surveys.survey_not_found",
                        "communications.surveys.survey_reference_required",
                        "communications.surveys.survey_unavailable",
                        "communications.surveys.unknown_answer_key",
                    ),
                    mapping_owner="Survey web, API, public and event adapters",
                    fail_closed_on=(
                        "unresolved creator Person identity",
                        "draft paused closed inactive or expired public access",
                        "invalid or empty questions during activation or send",
                        "malformed response answers or duplicate invitation use",
                    ),
                ),
                events=EventContract(
                    event_types=(
                        "survey.created",
                        "survey.updated",
                        "survey.activated",
                        "survey.paused",
                        "survey.closed",
                        "survey.archived",
                        "survey.sent",
                        "survey.trigger_invitations_created",
                        "survey.response_recorded",
                    ),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "Version 1 custom-event payloads are identifier-only and "
                        "additive; customer answers never enter event payloads."
                    ),
                    replay=(
                        "Survey and invitation rows plus audit evidence rebuild "
                        "current state; source-event uniqueness makes durable event "
                        "redelivery a no-op."
                    ),
                ),
                projections=(
                    ProjectionContract(
                        name="survey feedback report",
                        input_names=(
                            "persisted Survey aggregate",
                            "persisted Survey responses",
                        ),
                        writer="communications.surveys",
                        freshness="Rebuilt from all saved submissions on each detail request.",
                        stale_behavior=(
                            "Current options define distributions; unsupported scales "
                            "show option counts without inferred sentiment."
                        ),
                        drift_signal=(
                            "Answers outside current options are counted separately; "
                            "zero eligible ratings yield no percentage."
                        ),
                        rebuild_operation="survey_report with SurveyReportQuery",
                        repair_owner="communications.surveys",
                    ),
                    ProjectionContract(
                        name="survey response review",
                        input_names=(
                            "persisted Survey aggregate",
                            "persisted Survey responses",
                        ),
                        writer="communications.surveys",
                        freshness=(
                            "Rebuilt on each detail request from current questions "
                            "and saved responses."
                        ),
                        stale_behavior=(
                            "Removed question keys retain saved values with explicit "
                            "unavailable wording; labels use the current definition."
                        ),
                        drift_signal=(
                            "A saved answer key absent from current questions is "
                            "marked as an earlier question."
                        ),
                        rebuild_operation="response_reviews with SurveyResponseReviewQuery",
                        repair_owner="communications.surveys",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner=(
                        "app.services.comms Survey CRUD and route-local raw JSON "
                        "validation"
                    ),
                    new_owner="communications.surveys",
                    verification=(
                        "Focused owner, form, public safety and trigger tests plus "
                        "the Survey architecture boundary guard."
                    ),
                    cutover_gate=(
                        "All Survey adapters use typed commands, no old Survey "
                        "writer remains, and draft/public/trigger guards fail closed."
                    ),
                    fallback_retirement=(
                        "The Surveys and SurveyResponses writers are removed from "
                        "app.services.comms; rebuild_survey_projections recomputes "
                        "metrics from canonical invitation and response rows, while "
                        "invitation repair replays canonical owner events."
                    ),
                ),
                steward="customer experience platform",
                design_refs=(
                    "docs/designs/SURVEY_LIFECYCLE_AND_CREATION.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/UI_INFORMATION_AND_ACTION_STANDARD.md",
                ),
                test_refs=(
                    "tests/test_surveys.py",
                    "tests/architecture/test_survey_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="communications.channel_policy",
            module="app.services.notification_channel_policy",
            owns=(
                "channel eligibility",
                "channel preference resolution",
                "stored channel policy (default/category/event overrides)",
            ),
            notes=(
                "Channel selection for customer notifications happens here "
                "and nowhere else. Feature areas must not carry their own "
                "channel setting; they state intent (template code, event "
                "type, category) and the policy resolves the channels. "
                "Operator surface: /admin/notifications/channels."
            ),
        ),
        SOTService(
            name="communications.customer_policy",
            module="app.services.customer_notification_policy",
            owns=(
                "customer notification eligibility",
                "cohort-batched customer notification eligibility",
            ),
            depends_on=(
                "communications.channel_policy",
                "communications.eligibility",
                "customer.accounts",
                "customer.identity_scope",
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="customer notification eligibility",
                        role=OwnerRole.POLICY,
                        input_names=(
                            "customer notification identity and preferences",
                            "account notification status",
                            "channel configuration",
                            "recipient suppression ledger",
                            "recent notification history",
                            "selected template purpose category",
                            "evaluation time",
                        ),
                    ),
                    ConcernContract(
                        name="cohort-batched customer notification eligibility",
                        role=OwnerRole.POLICY,
                        input_names=(
                            "customer notification identity and preferences",
                            "account notification status",
                            "channel configuration",
                            "recipient suppression ledger",
                            "recent notification history",
                            "selected template purpose category",
                            "evaluation time",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="customer notification identity and preferences",
                        owner="customer.accounts",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Subscriber and SubscriberContact identity, recipient, "
                            "and notification-preference fields"
                        ),
                    ),
                    AuthorityInput(
                        name="account notification status",
                        owner="customer.accounts",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Subscriber lifecycle status",
                    ),
                    AuthorityInput(
                        name="channel configuration",
                        owner="communications.channel_policy",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="canonical channel enablement configuration",
                    ),
                    AuthorityInput(
                        name="recipient suppression ledger",
                        owner="communications.eligibility",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="normalized active communication suppression entries",
                    ),
                    AuthorityInput(
                        name="recent notification history",
                        owner="communications.notification_service",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "persisted recipient, event, category, status, and "
                            "creation time used by the dedupe window"
                        ),
                    ),
                    AuthorityInput(
                        name="selected template purpose category",
                        owner="communications.notification_service",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "purpose persisted on the selected NotificationTemplate "
                            "for manual customer-page sends"
                        ),
                    ),
                    AuthorityInput(
                        name="evaluation time",
                        owner="external:system_clock",
                        kind=AuthorityKind.EXTERNAL_OBSERVATION,
                        source="explicit UTC cohort evaluation time",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary=(
                        "The caller owns the session. Individual and cohort policy "
                        "queries read canonical inputs and never write or complete "
                        "a transaction."
                    ),
                    locking=(
                        "No row locks are acquired. The notification intent owner "
                        "rechecks policy when materializing a delivery."
                    ),
                    idempotency=(
                        "The same typed candidates, evaluation time, and visible "
                        "canonical evidence produce the same ordered decisions."
                    ),
                    retries=(
                        "Transient reads may be retried; malformed typed inputs fail "
                        "before policy evaluation."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(),
                    mapping_owner="calling notification adapter or intent owner",
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="communications.customer_policy",
                ),
                steward="customer communications",
                design_refs=(
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/CODING_STANDARD.md",
                    "docs/UI_INFORMATION_AND_ACTION_STANDARD.md",
                ),
                test_refs=(
                    "tests/test_customer_bulk_actions.py",
                    "tests/test_communication_eligibility.py",
                    "tests/architecture/test_customer_notification_policy_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="communications.eligibility",
            module="app.services.communication_eligibility",
            owns=(
                "recipient suppression ledger",
                "transactional versus marketing send eligibility",
            ),
            depends_on=("observability.audit_log",),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="recipient suppression ledger",
                        role=OwnerRole.AUTHORITATIVE_RECORD,
                        input_names=("suppression scope and destination",),
                        canonical_writer="communications.eligibility",
                    ),
                    ConcernContract(
                        name="transactional versus marketing send eligibility",
                        role=OwnerRole.POLICY,
                        input_names=("suppression scope and destination",),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="suppression scope and destination",
                        owner="communications.eligibility",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Typed channel, normalized destination and stored suppression scope.",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.OWNER_MANAGED,
                    boundary=(
                        "Public suppression commands enter execute_owner_command once; "
                        "unsubscribe and delivery participants remain flush-only."
                    ),
                    locking=(
                        "Existing entries use row locks and the channel/destination "
                        "unique constraint arbitrates competing first records."
                    ),
                    idempotency=(
                        "The normalized channel and destination identify one suppression. "
                        "Replay preserves stronger scope and removal is safe to repeat."
                    ),
                    retries=(
                        "Retry a conflicting first record only from a fresh transaction "
                        "after database rollback."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "communications.eligibility.invalid_address",
                        *owner_command_boundary_error_codes(
                            "communications.eligibility"
                        ),
                    ),
                    mapping_owner="Campaign and notification API adapters",
                    fail_closed_on=(
                        "empty normalized destination",
                        "missing staff identity",
                    ),
                ),
                events=EventContract(
                    event_types=(
                        "communication_suppression.suppress",
                        "communication_suppression.remove_suppression",
                    ),
                    schema_version=1,
                    delivery_owner="observability.audit_log",
                    compatibility="Local canonical AuditEvent records the authenticated actor and suppression UUID.",
                    replay="Suppression state is authoritative and audit rows preserve the operator action.",
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="communications.eligibility",
                ),
                steward="customer communications",
                design_refs=(
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/designs/CAMPAIGNS_ADMIN_UI.md",
                ),
                test_refs=(
                    "tests/test_communication_eligibility.py",
                    "tests/architecture/test_communication_eligibility_ownership.py",
                ),
            ),
        ),
        SOTService(
            name="communications.intents",
            module="app.services.communication_intents",
            owns=(
                "communication intent lifecycle",
                "recipient and channel delivery expansion",
                "durable per-recipient source decisions and physical delivery coverage",
                "intent delivery outcome projection",
                "durable delivery attachment reference contract",
            ),
            depends_on=(
                "communications.channel_policy",
                "communications.customer_policy",
                "communications.eligibility",
                "communications.notification_service",
                "financial.invoices",
            ),
            notes=(
                "Invoice email attachments persist only a typed invoice-PDF "
                "reference. The delivery worker revalidates account scope and "
                "materializes bytes through the canonical billing invoice PDF "
                "service immediately before SMTP transport. Required attachment "
                "failure retries the complete delivery; body-only fallback is "
                "forbidden."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="communication intent lifecycle",
                        role=OwnerRole.AUTHORITATIVE_RECORD,
                        input_names=("communication request", "recipient policy"),
                        canonical_writer="communications.intents",
                    ),
                    ConcernContract(
                        name="recipient and channel delivery expansion",
                        role=OwnerRole.POLICY,
                        input_names=(
                            "communication request",
                            "channel policy",
                            "recipient policy",
                        ),
                    ),
                    ConcernContract(
                        name="durable per-recipient source decisions and physical delivery coverage",
                        role=OwnerRole.AUTHORITATIVE_RECORD,
                        input_names=("recipient policy", "physical notification"),
                        canonical_writer="communications.intents",
                    ),
                    ConcernContract(
                        name="intent delivery outcome projection",
                        role=OwnerRole.PROJECTION_WRITER,
                        input_names=(
                            "physical notification",
                            "source decisions and coverage",
                        ),
                        canonical_writer="communications.intents",
                    ),
                    ConcernContract(
                        name="durable delivery attachment reference contract",
                        role=OwnerRole.POLICY,
                        input_names=("communication request", "invoice PDF identity"),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="communication request",
                        owner="communications.intents",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Typed CommunicationIntent from the calling domain owner.",
                    ),
                    AuthorityInput(
                        name="channel policy",
                        owner="communications.channel_policy",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Resolved template/event channel selection.",
                    ),
                    AuthorityInput(
                        name="recipient policy",
                        owner="communications.customer_policy",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Customer quiet, suppression, contact and duplicate decisions.",
                    ),
                    AuthorityInput(
                        name="physical notification",
                        owner="communications.notification_service",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Existing queue and delivery status owner.",
                    ),
                    AuthorityInput(
                        name="source decisions and coverage",
                        owner="communications.intents",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Tenant-bound recipient decisions and explicit coverage rows.",
                    ),
                    AuthorityInput(
                        name="invoice PDF identity",
                        owner="financial.invoices",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Typed invoice-PDF entity reference, without attachment bytes.",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.PARTICIPANT,
                    boundary="The calling owner commits; planning, coverage, queueing and projection only flush.",
                    locking="Existing physical Notification is locked before coverage and decisions; first creation locks its decision; tenant unique constraints arbitrate races.",
                    idempotency="An intent dedupe key replays the original plan; one source decision covers at most one physical Notification.",
                    retries="The caller retries the whole transaction; recheck never revives a suppressed decision.",
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "communications.intents.decision_not_found",
                        "communications.intents.intent_not_found",
                        "communications.intents.notification_not_pending",
                        "communications.intents.source_not_accepted",
                        "communications.intents.coverage_conflict",
                        "communications.intents.coverage_identity_mismatch",
                        "communications.intents.coverage_content_mismatch",
                        "communications.intents.coverage_timing_mismatch",
                    ),
                    mapping_owner="calling domain adapter or composition command owner",
                    fail_closed_on=("unproved physical delivery coverage",),
                ),
                events=EventContract(
                    event_types=("communication_intent.planned",),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility="Identifier-only, non-dispatchable planning evidence has intent_id and accepted/suppressed counts; no customer content.",
                    replay="One event is staged with each newly planned intent in the caller transaction; dedupe replay stages none.",
                ),
                projections=(
                    ProjectionContract(
                        name="intent delivery status",
                        input_names=(
                            "physical notification",
                            "source decisions and coverage",
                        ),
                        writer="communications.intents",
                        freshness="Updated when the physical Notification outcome is projected.",
                        stale_behavior="The source decision and coverage remain authoritative until projection runs.",
                        drift_signal="Compare intent status against accepted covered source and physical delivery statuses.",
                        rebuild_operation="Recompute each intent status from decisions, active coverage and physical Notification rows.",
                        repair_owner="communications.intents",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="communications.intents",
                    verification="Focused intent, notification, duplicate and PostgreSQL coverage tests.",
                ),
                steward="customer communications",
                design_refs=("docs/SOT_RELATIONSHIP_MAP.md",),
                test_refs=(
                    "tests/test_communication_intent_coverage.py",
                    "tests/integration/test_communication_intent_coverage_pg.py",
                    "tests/test_notifications_services.py",
                ),
            ),
        ),
        SOTService(
            name="communications.payment_template_adoption",
            module="app.services.payment_template_adoption",
            owns=("explicit payment email content adoption",),
            depends_on=(
                "communications.notification_service",
                "tenancy.operator_tenant",
            ),
            notes=(
                "Dormant explicit one-time coordinator. Template Studio alone owns "
                "published content and subsequent authoring; Sub's legacy row "
                "retains UUID, conditions, and active state until sealed cutover."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="explicit payment email content adoption",
                        role=OwnerRole.APPLICATION_COORDINATOR,
                        input_names=(
                            "legacy payment email content",
                            "operator tenant identity",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="legacy payment email content",
                        owner="communications.notification_service",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Current legacy NotificationTemplate EMAIL UUID, text, conditions, and active state.",
                    ),
                    AuthorityInput(
                        name="operator tenant identity",
                        owner="tenancy.operator_tenant",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Configured operator tenant UUID for Template Studio's tenant-scoped identity.",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.COORDINATOR_MANAGED,
                    boundary=(
                        "The explicit backfill enters execute_owner_command once on "
                        "a transaction-free session. Studio service mutations "
                        "flush and commit together in that transaction."
                    ),
                    locking=(
                        "The Studio tenant/slug/channel unique constraint arbitrates "
                        "concurrent creates; changed existing versions refuse adoption."
                    ),
                    idempotency=(
                        "Legacy UUID and full snapshot digest bind each fixed Studio "
                        "slug; exact replay performs no writes."
                    ),
                    retries=(
                        "A conflict aborts the entire pair; an operator must resolve "
                        "changed content before explicit retry."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        *owner_command_boundary_error_codes(
                            "communications.payment_template_adoption"
                        ),
                        "payment_template_adoption.ambiguous_legacy",
                        "payment_template_adoption.invalid_legacy",
                        "payment_template_adoption.studio_conflict",
                        "payment_template_adoption.invalid_contexts",
                        "payment_template_adoption.invalid_tenant",
                        "payment_template_adoption.unsafe_runtime_role",
                    ),
                    mapping_owner="Explicit operator backfill caller",
                    fail_closed_on=(
                        "ambiguous legacy email identity",
                        "invalid receipt content",
                        "Studio operator edits or draft changes",
                        "PostgreSQL current role with SUPERUSER or BYPASSRLS",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.SHADOWING,
                    old_owner="No contracted one-time backfill owner",
                    new_owner="communications.payment_template_adoption",
                    verification="Explicit backfill and representative read-only parity report.",
                    cutover_gate=(
                        "First prove installed Studio content and parity; then seal "
                        "the old content writer and switch rendering together."
                    ),
                    fallback_retirement="Retire legacy content writing at the sealed switch.",
                ),
                steward="customer communications",
                design_refs=(
                    "docs/designs/PAYMENT_EMAIL_COMPOSITION_CUTOVER.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_payment_template_adoption.py",
                    "tests/architecture/test_payment_template_adoption_boundary.py",
                    "tests/integration/test_payment_template_adoption_runtime_role_pg.py",
                ),
            ),
        ),
        SOTService(
            name="communications.work_order_assignment_updates",
            module="app.services.customer_experience_communications",
            owns=("typed customer assignment and schedule communication requests",),
            depends_on=("communications.intents",),
            notes=(
                "Flush-only assignment consequence accepts the authoritative locked "
                "assignment preview and command UUID; delivery remains asynchronous."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="typed customer assignment and schedule communication requests",
                        role=OwnerRole.COMMAND_WRITER,
                        canonical_writer="communications.work_order_assignment_updates",
                        input_names=("locked assignment outcome",),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="locked assignment outcome",
                        owner="operations.work_order_commands",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="AssignmentCommunicationRequest staged by the locked assignment command.",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.PARTICIPANT,
                    boundary="Flush-only participant inside the authoritative assignment command; never commits or delivers.",
                    locking="Caller locks WorkOrder first; communications.intents owns intent dedupe constraints.",
                    idempotency="Assignment command UUID is the stable intent dedupe identity; receipted assignment replays skip this participant.",
                    retries="Failure rolls back assignment and intent together; retry the same typed assignment command.",
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "assignment_communication_transaction_required",
                        "assignment_communication_scope_mismatch",
                    ),
                    mapping_owner="operations.work_order_commands",
                    fail_closed_on=("missing subscriber has no customer audience",),
                ),
                events=EventContract(
                    event_types=(
                        "work_order_assigned",
                        "work_order_reassigned",
                        "work_order_schedule_changed",
                    ),
                    schema_version=1,
                    delivery_owner="communications.intents",
                    compatibility="Intent metadata carries native lineage, assignment command, target identity and schedule snapshots.",
                    replay="Same assignment command dedupes; no target or schedule change stages no new intent.",
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="communications.work_order_assignment_updates",
                ),
                steward="customer experience platform",
                design_refs=("docs/designs/WORK_ORDER_ASSIGNMENT_CUSTOMER_UPDATES.md",),
                test_refs=(
                    "tests/test_customer_experience_communications.py",
                    "tests/test_work_order_commands.py",
                    "tests/architecture/test_customer_experience_lifecycle_sot.py",
                ),
            ),
        ),
        SOTService(
            name="communications.customer_experience_intents",
            module="app.services.customer_experience_communications",
            owns=(
                "customer-work lifecycle communication intent names",
                "customer-work communication content and native lineage metadata",
                "customer-work communication dedupe identities",
            ),
            depends_on=(
                "communications.intents",
                "customer.experience_lifecycle",
                "operations.field_completion",
                "support.ticket_lifecycle",
            ),
            notes=(
                "This service requests delivery outcomes only. The intent "
                "control plane expands primary and authorized-contact "
                "recipients, resolves email/direct WhatsApp/push channels, "
                "applies suppressions and preferences, and owns delivery state."
            ),
        ),
        SOTService(
            name="communications.ephemeral_actions",
            module="app.services.ephemeral_communication_actions",
            owns=(
                "typed non-secret ephemeral communication action envelope",
                "just-in-time sensitive message materialization orchestration",
                "secret-free transport outcome persistence contract",
            ),
            depends_on=(
                "communications.intents",
                "communications.eligibility",
                "communications.notification_service",
            ),
            notes=(
                "Calling domains own capability purpose, claims, lifetime, "
                "and consequences. The communications worker materializes an "
                "allowlisted action immediately before transport and never "
                "persists or logs its rendered bearer content."
            ),
        ),
        SOTService(
            name="communications.notification_service",
            module="app.services.notification",
            owns=(
                "notification template lifecycle and activation validity",
                "notification-template purpose for customer-page sends",
                "notification row lifecycle",
                "delivery state",
                "notification delivery latency class enforcement",
            ),
            depends_on=(
                "communications.channel_policy",
                "communications.customer_policy",
            ),
            notes=(
                "The typed notification and communication-intent contracts "
                "declare expected delivery latency as immediate, normal, or "
                "batch. This owner persists the class on the notification row "
                "and centrally schedules immediate after-commit wake-ups; the "
                "periodic queue runner remains recovery and batch drainage. "
                "An explicit send_at always remains authoritative; otherwise "
                "immediate delivery bypasses quiet-hours deferral while normal "
                "and batch customer delivery continue to respect it. "
                "For manual customer-page sends, the selected template's persisted "
                "purpose supplies the customer-status policy category; automated "
                "event categories remain owned by EventNotificationSpec. Every web "
                "and API template mutation enters this owner. Inactive "
                "drafts may remain incomplete, but activation validates the exact "
                "renderer vocabulary and event-specific required fields. The "
                "payment_received contract requires receipt_number and receipt_url "
                "in the body before any channel can become active."
            ),
        ),
        SOTService(
            name="communications.customer_history_projection",
            module="app.services.customer_communications_read",
            owns=("customer-scoped notification and imported communication history",),
            depends_on=(
                "customer.accounts",
                "communications.notification_service",
                "communications.customer_bulk_messages",
                "communications.team_inbox_projection",
            ),
            notes=(
                "The typed read-only query combines native notifications and "
                "imported communication records for one customer. Direct email "
                "records are included only when the normalized canonical address "
                "belongs to exactly one customer. Staff labels require unambiguous "
                "bulk-receipt or Inbox evidence and canonical staff identity."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="customer-scoped notification and imported communication history",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "typed customer history query",
                            "canonical customer address",
                            "native notification records",
                            "imported communication records",
                            "staff attribution evidence",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="typed customer history query",
                        owner="communications.customer_history_projection",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="immutable customer UUID and bounded page request",
                    ),
                    AuthorityInput(
                        name="canonical customer address",
                        owner="customer.accounts",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="normalized Subscriber email and exact ownership count",
                    ),
                    AuthorityInput(
                        name="native notification records",
                        owner="communications.notification_service",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="active Notification recipient, state and timestamps",
                    ),
                    AuthorityInput(
                        name="imported communication records",
                        owner="external:legacy_import",
                        kind=AuthorityKind.EXTERNAL_OBSERVATION,
                        source="customer-linked imported CommunicationLog history",
                    ),
                    AuthorityInput(
                        name="staff attribution evidence",
                        owner="communications.customer_bulk_messages",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="bulk receipt and outbound Inbox actor IDs resolved through canonical staff accounts",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary="The admin adapter owns the session; this query performs no writes or transaction completion.",
                    locking="No mutation locks are acquired.",
                    idempotency="The same committed evidence and typed page request produce the same ordered page.",
                    retries="Transient read failures may be retried.",
                ),
                errors=ErrorContract(
                    domain_codes=(),
                    mapping_owner="app.web.admin.customers",
                    fail_closed_on=(
                        "ambiguous direct-email ownership",
                        "conflicting staff attribution evidence",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    new_owner="communications.customer_history_projection",
                    old_owner="app.services.web_customer_details",
                    verification="Adapter database reads removed and architecture guard enforces delegation.",
                    cutover_gate="Focused customer communications and architecture tests pass.",
                    fallback_retirement="No adapter-local history or staff-attribution query remains.",
                ),
                steward="customer communications",
                design_refs=(
                    "docs/designs/LIFECYCLE_COMMUNICATIONS_SOT.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_customer_communications_projection.py",
                    "tests/architecture/test_customer_communications_staff_attribution_boundary.py",
                ),
                projections=(
                    ProjectionContract(
                        name="customer communications history page",
                        input_names=(
                            "canonical customer address",
                            "native notification records",
                            "imported communication records",
                            "staff attribution evidence",
                        ),
                        writer="communications.customer_history_projection",
                        freshness="Recomputed from committed records for each request.",
                        stale_behavior="No cached result is used.",
                        drift_signal="Missing linked notification or conflicting staff actor evidence.",
                        rebuild_operation="Reload the customer communications page.",
                        repair_owner="communications.notification_service",
                    ),
                ),
            ),
        ),
        SOTService(
            name="communications.customer_read_state",
            module="app.services.customer_portal_notifications",
            owns=(
                "customer notification read/unread state",
                "customer notification unread counts",
                "legacy device read-state migration boundary",
            ),
            depends_on=(
                "customer.identity_scope",
                "communications.customer_policy",
                "communications.notification_service",
            ),
        ),
        SOTService(
            name="operations.sla_escalation",
            module="app.services.operational_escalation",
            owns=(
                "operational SLA event policy lifecycle",
                "event-scoped escalation timing and channel policy",
                "operational escalation event and delivery planning",
                "operational escalation acknowledgement and cancellation",
            ),
            depends_on=("auth.permission_gate", "events.dispatcher"),
            notes=(
                "Operational domains emit named facts. Operators configure "
                "entity type, event key, levels, delays and delivery channels "
                "in the admin UI; domain services do not embed SLA timings."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="operational SLA event policy lifecycle",
                        role=OwnerRole.AUTHORITATIVE_RECORD,
                        input_names=(
                            "validated SLA policy command",
                            "current operational SLA records",
                        ),
                        canonical_writer="operations.sla_escalation",
                    ),
                    ConcernContract(
                        name="event-scoped escalation timing and channel policy",
                        role=OwnerRole.EVENT_POLICY,
                        input_names=(
                            "current operational SLA records",
                            "validated operational event observation",
                        ),
                    ),
                    ConcernContract(
                        name="operational escalation event and delivery planning",
                        role=OwnerRole.AUTHORITATIVE_RECORD,
                        input_names=(
                            "current operational SLA records",
                            "validated operational event observation",
                            "operational participant records",
                        ),
                        canonical_writer="operations.sla_escalation",
                    ),
                    ConcernContract(
                        name=(
                            "operational escalation acknowledgement and cancellation"
                        ),
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=(
                            "authenticated escalation command evidence",
                            "current operational SLA records",
                        ),
                        canonical_writer="operations.sla_escalation",
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="validated SLA policy command",
                        owner="operations.sla_escalation_commands",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "typed create, update, or deactivate command admitted by "
                            "the operational SLA policy coordinator"
                        ),
                    ),
                    AuthorityInput(
                        name="current operational SLA records",
                        owner="operations.sla_escalation",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "OperationalEscalationPolicy, OperationalEscalationEvent, "
                            "and OperationalEscalationDelivery rows"
                        ),
                    ),
                    AuthorityInput(
                        name="validated operational event observation",
                        owner="operations.sla_escalation",
                        kind=AuthorityKind.OBSERVATION,
                        source=(
                            "normalized entity type, dotted event key, severity, "
                            "affected-customer count, and owner-supplied metadata"
                        ),
                    ),
                    AuthorityInput(
                        name="operational participant records",
                        owner="operations.sla_escalation",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "active OperationalOwner, OperationalWatcher, and "
                            "OperationalRoomLink records"
                        ),
                    ),
                    AuthorityInput(
                        name="authenticated escalation command evidence",
                        owner="auth.permission_gate",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "authorized actor and target carried by the calling domain "
                            "or admin command boundary"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.PARTICIPANT,
                    boundary=(
                        "The calling domain or operations.sla_escalation_commands "
                        "owns the root transaction; this service stages rows and "
                        "flushes but never commits or rolls back."
                    ),
                    locking=(
                        "Database uniqueness protects active event-policy levels and "
                        "delivery deduplication; callers serialize command targets."
                    ),
                    idempotency=(
                        "Open event identity and delivery deduplication keys return "
                        "existing records for repeated observations."
                    ),
                    retries=(
                        "Only the root transaction owner retries the complete fact, "
                        "event, and delivery-plan operation."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "operations.sla_escalation.invalid_event",
                        "operations.sla_escalation.invalid_participant",
                    ),
                    mapping_owner=(
                        "operations.sla_escalation_commands and calling domain adapters"
                    ),
                    fail_closed_on=(
                        "unsupported operational entity",
                        "invalid event key",
                        "ambiguous participant target",
                    ),
                ),
                events=EventContract(
                    event_types=(
                        "operational.sla_escalation.recorded",
                        "operational.sla_escalation.acknowledged",
                        "operational.sla_escalation.canceled",
                        "operational.sla_delivery.planned",
                    ),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "Version 1 identifies the operational entity, event key, "
                        "policy level, lifecycle state, and delivery-plan identity."
                    ),
                    replay=(
                        "Operational policy, event, participant, and delivery rows "
                        "reconstruct escalation state and pending delivery plans."
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner=(
                        "domain-specific hard-coded SLA durations and direct "
                        "notification branches"
                    ),
                    new_owner="operations.sla_escalation",
                    verification=(
                        "Operational SLA ownership, policy UI, ticket SLA, payment "
                        "proof, project, and outage behavior tests."
                    ),
                    cutover_gate=(
                        "Operational emitters provide named facts and read configured "
                        "policy instead of embedding escalation timings."
                    ),
                    fallback_retirement=(
                        "Hard-coded domain SLA timing and direct delivery branches are "
                        "absent from migrated emitters."
                    ),
                ),
                steward="operations platform",
                design_refs=(
                    "docs/ARCHITECTURE.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/designs/SOT_CODING_STANDARDS_REFACTOR.md",
                ),
                test_refs=(
                    "tests/test_operational_escalation.py",
                    "tests/test_operational_sla_policy_ui.py",
                    "tests/architecture/test_operational_sla_policy_ownership.py",
                ),
            ),
        ),
        SOTService(
            name="operations.sla_escalation_commands",
            module="app.services.web_notifications_sla_policies",
            owns=("operational SLA policy command confirmation",),
            depends_on=(
                "auth.permission_gate",
                "operations.sla_escalation",
            ),
            notes=(
                "This coordinator admits typed admin policy commands and owns the "
                "root transaction. The operational escalation participant validates "
                "and stages the canonical policy record."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="operational SLA policy command confirmation",
                        role=OwnerRole.APPLICATION_COORDINATOR,
                        input_names=(
                            "authenticated SLA policy command evidence",
                            "current operational SLA records",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="authenticated SLA policy command evidence",
                        owner="auth.permission_gate",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "CommandContext plus normalized admin policy form values"
                        ),
                    ),
                    AuthorityInput(
                        name="current operational SLA records",
                        owner="operations.sla_escalation",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "current policy identity and active entity/event/level "
                            "uniqueness evidence"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.COORDINATOR_MANAGED,
                    boundary=(
                        "execute_owner_command admits a transaction-free session, "
                        "runs one create, update, or deactivate operation, and commits "
                        "or rolls back the complete command."
                    ),
                    locking=(
                        "Policy identity is resolved inside the owned transaction and "
                        "database uniqueness closes concurrent active-level races."
                    ),
                    idempotency=(
                        "Create rejects an existing active entity/event/level owner; "
                        "update and deactivate target one immutable policy id."
                    ),
                    retries=(
                        "Adapters may retry only with a fresh transaction after a "
                        "complete rollback and preserved command evidence."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "operations.sla_escalation_commands.invalid_policy",
                        "operations.sla_escalation_commands.not_found",
                        "operations.sla_escalation_commands.duplicate_active_policy",
                        "operations.sla_escalation_commands.active_caller_transaction",
                        "operations.sla_escalation_commands.command_contract_violation",
                        "operations.sla_escalation_commands.invalid_command_context",
                        "operations.sla_escalation_commands.nested_owner_command",
                        "operations.sla_escalation_commands.nested_transaction_completion",
                    ),
                    mapping_owner="admin notification routes",
                    fail_closed_on=(
                        "missing authenticated actor",
                        "invalid event or channel policy",
                        "duplicate active policy level",
                        "missing policy identity",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner=(
                        "admin notification handlers and service helpers with manual "
                        "commit and rollback ownership"
                    ),
                    new_owner="operations.sla_escalation_commands",
                    verification=(
                        "Owner-command transaction tests and operational SLA policy UI "
                        "behavior tests."
                    ),
                    cutover_gate=(
                        "Admin routes carry CommandContext and perform no transaction "
                        "completion around policy commands."
                    ),
                    fallback_retirement=(
                        "Operational escalation participant commit helpers and route "
                        "rollback branches are removed."
                    ),
                ),
                steward="operations platform",
                design_refs=(
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/designs/SOT_CODING_STANDARDS_REFACTOR.md",
                ),
                test_refs=(
                    "tests/test_operational_sla_policy_ui.py",
                    "tests/architecture/test_operational_sla_policy_ownership.py",
                    "tests/architecture/test_owner_command_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="communications.staff_notifications",
            module="app.services.staff_notifications",
            owns=(
                "admin/staff notification creation",
                "permission-targeted staff notification audience resolution",
                "staff review inbox materialization",
            ),
            depends_on=(
                "auth.permission_gate",
                "auth.staff_provisioning",
                "communications.notification_service",
                "operations.sla_escalation",
            ),
            notes=(
                "Business owners supply typed direct, assignment, or review requests "
                "with authorized staff recipients. This participant validates exact "
                "targets, stages canonical channel rows, and materializes the personal "
                "admin inbox without completing transactions."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="admin/staff notification creation",
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=(
                            "validated staff notification request",
                            "validated staff assignment notification command",
                            "canonical staff account identity",
                            "canonical internal notification row",
                        ),
                        canonical_writer="communications.staff_notifications",
                    ),
                    ConcernContract(
                        name=(
                            "permission-targeted staff notification audience resolution"
                        ),
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "validated staff notification request",
                            "validated staff assignment notification command",
                            "canonical staff account identity",
                        ),
                    ),
                    ConcernContract(
                        name="staff review inbox materialization",
                        role=OwnerRole.PROJECTION_WRITER,
                        input_names=(
                            "canonical staff account identity",
                            "canonical internal notification row",
                        ),
                        canonical_writer="communications.staff_notifications",
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="validated staff notification request",
                        owner="auth.permission_gate",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "Typed recipient, event identity, safe staff-only copy, "
                            "and target URL supplied by an authorized business owner."
                        ),
                    ),
                    AuthorityInput(
                        name="validated staff assignment notification command",
                        owner="communications.staff_notifications",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "Typed source event, entity, staff recipients, safe copy, "
                            "and exact internal target supplied by an authorized business "
                            "owner and validated at the notification boundary."
                        ),
                    ),
                    AuthorityInput(
                        name="canonical staff account identity",
                        owner="auth.staff_provisioning",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Active SystemUser identity and current staff email address.",
                    ),
                    AuthorityInput(
                        name="canonical internal notification row",
                        owner="communications.notification_service",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Channel-scoped Notification identity, delivery state, "
                            "metadata, and deterministic dedupe key."
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.PARTICIPANT,
                    boundary=(
                        "Authorized business command owners call typed staging helpers; "
                        "this service flushes and never commits or rolls back."
                    ),
                    locking=(
                        "Channel and deterministic source-event dedupe identity prevent "
                        "duplicate delivery rows; source-notification uniqueness prevents "
                        "duplicate personal inbox rows."
                    ),
                    idempotency=(
                        "Source event, event type, staff recipient, and channel form the "
                        "durable direct or assignment notification identity."
                    ),
                    retries=(
                        "Owner-command replay converges on the same staged rows; delivery "
                        "workers retain channel-specific retry responsibility and in-app "
                        "projection materialization remains transaction-local."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "communications.staff_notifications.invalid_request",
                        "communications.staff_notifications.invalid_recipient",
                        "communications.staff_notifications.invalid_assignment_request",
                        "communications.staff_notifications.invalid_assignment_target",
                        "communications.staff_notifications.assignment_replay_conflict",
                    ),
                    mapping_owner="calling business command owner",
                    fail_closed_on=(
                        "inactive or missing staff recipient",
                        "ambiguous source-event identity",
                        "missing assignment notification content",
                        "dashboard-only, external, or ambiguous navigation target",
                        "idempotency-key replay with different notification data",
                    ),
                ),
                events=EventContract(
                    event_types=(
                        "team_inbox.private_note_mention",
                        "team_inbox.assignment",
                        "ticket.assignment",
                        "project.assignment",
                    ),
                    schema_version=1,
                    delivery_owner="communications.notification_service",
                    compatibility=(
                        "Version 1 identifies the source event or command, optional entity, "
                        "staff recipient, channel, and safe exact internal target without "
                        "private note text."
                    ),
                    replay=(
                        "Deterministic per-source-event, recipient, event-type, and channel "
                        "keys reproduce the same Notification and AdminNotification rows."
                    ),
                ),
                projections=(
                    ProjectionContract(
                        name="staff review inbox materialization",
                        input_names=(
                            "canonical staff account identity",
                            "canonical internal notification row",
                        ),
                        writer="communications.staff_notifications",
                        freshness="Transaction-current with the source notification row.",
                        stale_behavior=(
                            "Missing inbox rows are never inferred from email, external "
                            "chat, or external delivery state."
                        ),
                        drift_signal=(
                            "A personal push Notification without its source-linked "
                            "AdminNotification row."
                        ),
                        rebuild_operation=(
                            "Replay typed source-event staging requests by deterministic "
                            "identity; legacy dashboard-only assignment rows use the "
                            "bounded exact-reference repair command."
                        ),
                        repair_owner="communications.staff_notifications",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner=(
                        "untyped direct and assignment staff notification helper arguments"
                    ),
                    new_owner="communications.staff_notifications",
                    verification=(
                        "Typed direct and assignment staging, exact-target behavior, replay, "
                        "and manifest contract tests."
                    ),
                    cutover_gate=(
                        "Materially changed direct staff events plus ticket and project "
                        "assignment owners use the typed staging boundary and exact target."
                    ),
                    fallback_retirement=(
                        "No private-note route, Team Inbox command, or assignment caller "
                        "writes notification rows directly or relies on /admin defaults."
                    ),
                ),
                steward="customer experience platform",
                design_refs=(
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/designs/NOTIFICATION_CHANNEL_POLICY.md",
                    "docs/designs/TEAM_INBOX_SOURCE_OF_TRUTH.md",
                    "docs/designs/SUPPORT_TICKET_LIFECYCLE_SOT.md",
                ),
                test_refs=(
                    "tests/test_team_inbox_readiness_gate.py",
                    "tests/test_staff_assignment_notifications.py",
                    "tests/test_support_services.py",
                    "tests/architecture/test_sot_manifest_contracts.py",
                ),
            ),
        ),
        SOTService(
            name="communications.staff_notification_read_state",
            module="app.services.staff_notification_read_state",
            owns=(
                "personal staff notification menu and unread count",
                "personal staff notification open and legacy target repair",
            ),
            depends_on=(
                "auth.staff_provisioning",
                "communications.staff_notifications",
                "events.dispatcher",
                "operations.project_lifecycle",
                "support.ticket_lifecycle",
            ),
            notes=(
                "The query is scoped to one authenticated SystemUser. The typed open "
                "command owns the atomic read-state transition. Dashboard-only legacy "
                "assignment rows are repaired once from an unambiguous canonical ticket "
                "or project reference before navigation."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="personal staff notification menu and unread count",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "canonical staff account identity",
                            "current personal staff inbox identity and target",
                            "current personal staff notification read state",
                        ),
                    ),
                    ConcernContract(
                        name=(
                            "personal staff notification open and legacy target repair"
                        ),
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=(
                            "typed personal notification open command",
                            "canonical staff account identity",
                            "current personal staff inbox identity and target",
                            "current personal staff notification read state",
                            "canonical ticket assignment reference",
                            "canonical project assignment reference",
                        ),
                        canonical_writer=(
                            "communications.staff_notification_read_state"
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="typed personal notification open command",
                        owner="communications.staff_notification_read_state",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "Authenticated SystemUser, exact AdminNotification UUID, "
                            "and CommandContext supplied by the user-scoped web adapter."
                        ),
                    ),
                    AuthorityInput(
                        name="canonical staff account identity",
                        owner="auth.staff_provisioning",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Authenticated active SystemUser identity.",
                    ),
                    AuthorityInput(
                        name="current personal staff inbox identity and target",
                        owner="communications.staff_notifications",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "User-scoped AdminNotification identity, stored target, "
                            "copy, and creation time."
                        ),
                    ),
                    AuthorityInput(
                        name="current personal staff notification read state",
                        owner="communications.staff_notification_read_state",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "The nullable read_at transition for each user-scoped "
                            "AdminNotification."
                        ),
                    ),
                    AuthorityInput(
                        name="canonical ticket assignment reference",
                        owner="support.ticket_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Exact Ticket UUID or unique ticket number.",
                    ),
                    AuthorityInput(
                        name="canonical project assignment reference",
                        owner="operations.project_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Exact Project UUID or unambiguous project number.",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.OWNER_MANAGED,
                    boundary=(
                        "The open command enters execute_owner_command once on a "
                        "transaction-free adapter session; menu queries are read-only."
                    ),
                    locking=(
                        "Exact notification and SystemUser identity scope the update; "
                        "repeated read transitions write the same read state."
                    ),
                    idempotency=(
                        "Opening an already-read notification returns its existing target "
                        "without changing read_at; a legacy target is rewritten once to "
                        "the same canonical detail URL."
                    ),
                    retries=(
                        "Safe command retries converge on the existing read_at value; "
                        "query refreshes are side-effect free."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=owner_command_boundary_error_codes(
                        "communications.staff_notification_read_state"
                    ),
                    mapping_owner="admin notifications and alerts web adapters",
                    fail_closed_on=(
                        "notification assigned to another user",
                        "missing or malformed authenticated staff identity",
                    ),
                ),
                events=EventContract(
                    event_types=("staff_notification.opened",),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "Version 1 contains only notification and SystemUser UUIDs; "
                        "notification copy and navigation targets remain private."
                    ),
                    replay=(
                        "The event is staged only on the first unread-to-read transition; "
                        "reopening an already-read row emits nothing."
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.CUT_OVER,
                    old_owner=(
                        "app.services.admin_alerts menu query and helper-level commit"
                    ),
                    new_owner="communications.staff_notification_read_state",
                    verification=(
                        "User-scoped menu, unread badge refresh, new exact-target, legacy "
                        "target repair, and owner command tests."
                    ),
                    cutover_gate=(
                        "Both notification-open routes and the bell menu use the typed "
                        "read-state owner."
                    ),
                    fallback_retirement=(
                        "The legacy admin_alerts menu and mark-read helpers are removed. "
                        "Remove the bounded title-reference repair after a backfill audit "
                        "finds no dashboard-only ticket or project assignment rows."
                    ),
                ),
                steward="customer experience platform",
                design_refs=(
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/UI_INFORMATION_AND_ACTION_STANDARD.md",
                ),
                test_refs=(
                    "tests/test_web_admin_notifications_service.py",
                    "tests/test_payment_proof_reviewer_notifications.py",
                    "tests/architecture/test_sot_manifest_contracts.py",
                ),
            ),
        ),
        SOTService(
            name="communications.nextcloud_talk_staff",
            module="app.services.nextcloud_talk_staff",
            owns=(
                "staff-to-Nextcloud username mapping",
                "staff direct-room token projection",
                "Nextcloud Talk staff delivery admission and idempotency",
                "Nextcloud Talk staff delivery retry and reconciliation policy",
            ),
            depends_on=(
                "auth.permission_gate",
                "auth.staff_provisioning",
                "communications.notification_service",
                "events.dispatcher",
                "integration.installations",
                "integration.runtime",
            ),
            notes=(
                "Ticket and project owners stage a notification row in their "
                "own transaction. The ERP adapter enters typed owner commands to "
                "set or disable the explicit staff mapping. This owner resolves "
                "that mapping "
                "and calls only the version-pinned collaboration capability from "
                "the asynchronous notification worker."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="staff-to-Nextcloud username mapping",
                        role=OwnerRole.AUTHORITATIVE_RECORD,
                        input_names=(
                            "validated staff Talk command",
                            "canonical staff account identity",
                            "enabled Talk installation and binding",
                            "current staff Talk state",
                        ),
                        canonical_writer="communications.nextcloud_talk_staff",
                    ),
                    ConcernContract(
                        name="staff direct-room token projection",
                        role=OwnerRole.PROJECTION_WRITER,
                        input_names=(
                            "current staff Talk state",
                            "version-pinned Talk operation outcome",
                        ),
                        canonical_writer="communications.nextcloud_talk_staff",
                    ),
                    ConcernContract(
                        name=(
                            "Nextcloud Talk staff delivery admission and idempotency"
                        ),
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=(
                            "canonical staff account identity",
                            "current staff notification delivery row",
                            "enabled Talk installation and binding",
                        ),
                        canonical_writer="communications.nextcloud_talk_staff",
                    ),
                    ConcernContract(
                        name=(
                            "Nextcloud Talk staff delivery retry and reconciliation policy"
                        ),
                        role=OwnerRole.RECONCILER,
                        input_names=(
                            "current staff notification delivery row",
                            "current staff Talk state",
                            "version-pinned Talk operation outcome",
                        ),
                        canonical_writer="communications.nextcloud_talk_staff",
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="validated staff Talk command",
                        owner="auth.permission_gate",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "Authorized system-user CommandContext plus the normalized "
                            "exact Nextcloud user ID mapping, disable, or connection-test "
                            "input."
                        ),
                    ),
                    AuthorityInput(
                        name="canonical staff account identity",
                        owner="auth.staff_provisioning",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Active SystemUser identity selected by the business owner.",
                    ),
                    AuthorityInput(
                        name="current staff notification delivery row",
                        owner="communications.notification_service",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Pinned Nextcloud Talk Notification and NotificationDelivery "
                            "outbox evidence."
                        ),
                    ),
                    AuthorityInput(
                        name="enabled Talk installation and binding",
                        owner="integration.installations",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "Enabled version-pinned Nextcloud Talk installation, "
                            "capability binding, configuration, and secret reference."
                        ),
                    ),
                    AuthorityInput(
                        name="version-pinned Talk operation outcome",
                        owner="integration.runtime",
                        kind=AuthorityKind.OBSERVATION,
                        source=(
                            "Sanitized room-create, message-post, and reconciliation "
                            "outcomes returned by the pinned connector runtime."
                        ),
                    ),
                    AuthorityInput(
                        name="current staff Talk state",
                        owner="communications.nextcloud_talk_staff",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "NextcloudTalkStaffAccount mapping and the invalidatable "
                            "NextcloudTalkNotificationRoom projection."
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.OWNER_MANAGED,
                    boundary=(
                        "ERP and admin mapping, disable, and connection-test commands enter "
                        "execute_owner_command on a transaction-free session. Business "
                        "owners stage notification outbox rows as transaction-neutral "
                        "participants, and the worker completes only delivery-owned rows."
                    ),
                    locking=(
                        "Mapping and room rows use stable user/installation uniqueness; "
                        "delivery claims use FOR UPDATE SKIP LOCKED and pinned binding ids."
                    ),
                    idempotency=(
                        "Mapping uniqueness, channel/dedupe identity, deterministic "
                        "message reference ids, and cached room identity make replay stable."
                    ),
                    retries=(
                        "Only retryable connector outcomes receive bounded backoff; stale "
                        "rooms are invalidated and recreated once before terminal failure."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "communications.nextcloud_talk_staff.invalid_mapping",
                        "communications.nextcloud_talk_staff.installation_not_found",
                        "communications.nextcloud_talk_staff.binding_unavailable",
                        "communications.nextcloud_talk_staff.username_mapping_missing",
                        "communications.nextcloud_talk_staff.room_create_failed",
                        "communications.nextcloud_talk_staff.talk_connection_test_failed",
                        "communications.nextcloud_talk_staff.delivery_failed",
                        *owner_command_boundary_error_codes(
                            "communications.nextcloud_talk_staff"
                        ),
                    ),
                    mapping_owner=(
                        "app.api.staff_sync, admin system routes, and the notification "
                        "delivery worker"
                    ),
                    retryable_codes=(
                        "communications.nextcloud_talk_staff.room_create_failed",
                        "communications.nextcloud_talk_staff.delivery_failed",
                    ),
                    fail_closed_on=(
                        "missing explicit username mapping",
                        "disabled or unpinned integration binding",
                        "unsafe connector target",
                        "ambiguous or stale room identity",
                    ),
                ),
                events=EventContract(
                    event_types=(
                        "communications.nextcloud_talk_staff.delivery_changed.v1",
                    ),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "Version 1 identifies the notification, recipient, pinned "
                        "binding, delivery state, and sanitized provider outcome without "
                        "credentials or response bodies."
                    ),
                    replay=(
                        "Notification, delivery, mapping, and room-cache rows rebuild "
                        "pending, successful, retryable, and terminal delivery state."
                    ),
                ),
                projections=(
                    ProjectionContract(
                        name="staff direct-room token projection",
                        input_names=(
                            "current staff Talk state",
                            "version-pinned Talk operation outcome",
                        ),
                        writer="communications.nextcloud_talk_staff",
                        freshness=(
                            "Transaction-current until a mapping change or stale-room "
                            "provider outcome invalidates the cached token."
                        ),
                        stale_behavior=(
                            "The token is invalidated, recreated once, and never treated "
                            "as successful delivery without a confirmed post outcome."
                        ),
                        drift_signal=(
                            "A 403/404-style Talk outcome or invite-target mismatch marks "
                            "the cached room stale."
                        ),
                        rebuild_operation=(
                            "The next delivery or admin connection test creates a fresh "
                            "one-to-one room and replaces the invalidated token."
                        ),
                        repair_owner="communications.nextcloud_talk_staff",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="communications.nextcloud_talk_staff",
                ),
                steward="customer experience platform",
                design_refs=(
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/designs/ERP_WORKFORCE_ACCOUNT_PROVISIONING.md",
                    "docs/designs/INTEGRATION_PLATFORM_SOT.md",
                    "docs/designs/NOTIFICATION_CHANNEL_POLICY.md",
                ),
                test_refs=(
                    "tests/test_api_staff_sync.py",
                    "tests/test_nextcloud_talk_staff_notifications.py",
                    "tests/architecture/test_sot_manifest_contracts.py",
                    "tests/architecture/test_adapter_transaction_ownership.py",
                ),
            ),
        ),
        SOTService(
            name="communications.campaign_journeys",
            module="app.services.campaign_journey",
            implementation_modules=("app.services.campaign_journey_bindings",),
            owns=("campaign journey validation and read-only preview",),
            depends_on=(
                "automation.capability_registry",
                "sales.fiber_campaign_source",
                "communications.campaigns",
                "communications.eligibility",
                "communications.customer_policy",
                "tenancy.operator_tenant",
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="campaign journey validation and read-only preview",
                        role=OwnerRole.POLICY,
                        input_names=(
                            "registered events",
                            "enquiry facts",
                            "account facts",
                            "address exclusions",
                            "customer decisions",
                            "operator scope",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        "registered events",
                        "automation.capability_registry",
                        AuthorityKind.CONTROL_INPUT,
                        "Automation Center event capabilities",
                    ),
                    AuthorityInput(
                        "enquiry facts",
                        "sales.fiber_campaign_source",
                        AuthorityKind.OBSERVATION,
                        "Signed enquiry, opt-in and lead state",
                    ),
                    AuthorityInput(
                        "account facts",
                        "communications.campaigns",
                        AuthorityKind.AUTHORITATIVE_RECORD,
                        "Current campaign population, account choice and destination",
                    ),
                    AuthorityInput(
                        "address exclusions",
                        "communications.eligibility",
                        AuthorityKind.CONTROL_INPUT,
                        "Marketing suppression ledger",
                    ),
                    AuthorityInput(
                        "customer decisions",
                        "communications.customer_policy",
                        AuthorityKind.CONTROL_INPUT,
                        "Bulk category and channel policy",
                    ),
                    AuthorityInput(
                        "operator scope",
                        "tenancy.operator_tenant",
                        AuthorityKind.AUTHORITATIVE_RECORD,
                        "Operator tenant identity",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary="Compile a hypothetical event to Starter inputs in memory only.",
                    locking="Read current subject facts without reserving delivery.",
                    idempotency="Stable enrollment per tenant, trigger, journey and subject.",
                    retries="Recheck capabilities and consent against current evidence.",
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "unresolved_subject",
                        "no_explicit_consent",
                        "suppressed",
                        "source_excluded",
                        "invalid_definition",
                    ),
                    mapping_owner="Campaign journey admin and preflight adapters",
                    fail_closed_on=(
                        "ambiguous subject",
                        "unknown capability",
                        "missing permission",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="communications.campaign_journeys",
                ),
                steward="customer communications",
                design_refs=("docs/designs/CAMPAIGNS_MODULE_ADOPTION.md",),
                test_refs=("tests/test_campaign_journey.py",),
            ),
        ),
        SOTService(
            name="communications.campaign_journey_drafts",
            module="app.services.campaign_journey_drafts",
            owns=("immutable preview journey draft revisions",),
            depends_on=(
                "communications.campaign_journeys",
                "tenancy.operator_tenant",
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="immutable preview journey draft revisions",
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=(
                            "journey definition",
                            "operator scope",
                            "prior revision",
                        ),
                        canonical_writer="communications.campaign_journey_drafts",
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        "journey definition",
                        "communications.campaign_journeys",
                        AuthorityKind.CONTROL_INPUT,
                        "Validated trigger, purpose, exits and ordered Starter step inputs",
                    ),
                    AuthorityInput(
                        "operator scope",
                        "tenancy.operator_tenant",
                        AuthorityKind.AUTHORITATIVE_RECORD,
                        "Operator tenant identity",
                    ),
                    AuthorityInput(
                        "prior revision",
                        "communications.campaign_journey_drafts",
                        AuthorityKind.AUTHORITATIVE_RECORD,
                        "Latest saved revision and immutable command receipts",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.OWNER_MANAGED,
                    boundary="Save the definition and audit in one owner command. No runtime event.",
                    locking="Unique operator, code and revision plus unique operator command ID.",
                    idempotency="Replay the same actor and payload by command ID.",
                    retries="Retry contention with the same command. Reload after a stale revision.",
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "communications.campaign_journey_drafts.invalid_command",
                        "communications.campaign_journey_drafts.unauthenticated_actor",
                        "communications.campaign_journey_drafts.invalid_definition",
                        "communications.campaign_journey_drafts.stale_revision",
                        "communications.campaign_journey_drafts.command_reused",
                        "communications.campaign_journey_drafts.concurrent_write",
                        *owner_command_boundary_error_codes(
                            "communications.campaign_journey_drafts"
                        ),
                    ),
                    retryable_codes=(
                        "communications.campaign_journey_drafts.concurrent_write",
                    ),
                    mapping_owner="Campaign journey admin and preflight adapters",
                    fail_closed_on=(
                        "stale revision",
                        "actor mismatch",
                        "unregistered capability",
                    ),
                ),
                events=EventContract(
                    event_types=("campaign_journey_draft_saved",),
                    schema_version=1,
                    delivery_owner="observability.audit_log",
                    compatibility="Staff audit evidence only. No campaign admission or delivery.",
                    replay="The same command returns the original revision without a second audit.",
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="communications.campaign_journey_drafts",
                ),
                steward="customer communications",
                design_refs=("docs/designs/CAMPAIGNS_MODULE_ADOPTION.md",),
                test_refs=("tests/test_campaign_journey_drafts.py",),
            ),
        ),
        SOTService(
            name="communications.campaigns",
            module="app.services.comms_campaigns",
            owns=(
                "native communication campaign lifecycle",
                "periodic campaign admission decision",
                "campaign sender and sequence lifecycle",
                "campaign audience and recipient delivery state",
                "committed staff campaign send receipts",
            ),
            depends_on=(
                "communications.eligibility",
                "communications.customer_policy",
                "communications.intents",
                "communications.team_inbox_campaigns",
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="native communication campaign lifecycle",
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=("stored campaign",),
                        canonical_writer="communications.campaigns",
                    ),
                    ConcernContract(
                        name="periodic campaign admission decision",
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=("stored campaign", "staff review"),
                        canonical_writer="communications.campaigns",
                    ),
                    ConcernContract(
                        name="campaign sender and sequence lifecycle",
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=("stored campaign",),
                        canonical_writer="communications.campaigns",
                    ),
                    ConcernContract(
                        name="campaign audience and recipient delivery state",
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=(
                            "stored campaign",
                            "delivery eligibility",
                            "staff review",
                        ),
                        canonical_writer="communications.campaigns",
                    ),
                    ConcernContract(
                        name="committed staff campaign send receipts",
                        role=OwnerRole.AUTHORITATIVE_RECORD,
                        input_names=("stored campaign", "staff review"),
                        canonical_writer="communications.campaigns",
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="stored campaign",
                        owner="communications.campaigns",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Campaign, sender, sequence and recipient rows.",
                    ),
                    AuthorityInput(
                        name="delivery eligibility",
                        owner="communications.eligibility",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Current subscriber opt-in, normalized destination and marketing suppression scope.",
                    ),
                    AuthorityInput(
                        name="staff review",
                        owner="communications.campaigns",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Owner-signed impact preview bound to staff identity, action, scope and expiry.",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.OWNER_MANAGED,
                    boundary=(
                        "Staff send and schedule each enter execute_owner_command once. "
                        "Receipt, campaign changes and audit evidence commit together; "
                        "delivery participants only flush. Existing maintenance and "
                        "worker entry points retain their transaction boundaries."
                    ),
                    locking=(
                        "Actor and request key serialize receipt lookup on PostgreSQL; "
                        "the campaign row serializes staff scope, cancellation and final transport admission."
                    ),
                    idempotency=(
                        "An exact staff retry with a supplied key returns the stored outcome. "
                        "Changed input for that key conflicts. Recipient intent keys deduplicate queueing."
                    ),
                    retries=(
                        "Retry after rollback with the same key. A stale confirmation "
                        "requires a new preview and request key."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "campaign_create_requires_draft",
                        "campaign_preview_changed",
                        "campaign_edit_unavailable",
                        "campaign_transition_unavailable",
                        "campaign_idempotency_invalid",
                        "campaign_idempotency_conflict",
                        "communications.campaigns.detail_not_found",
                        "communications.campaigns.reference_not_found",
                        "communications.campaigns.invalid_input",
                        "communications.campaigns.state_conflict",
                        "communications.campaigns.staff_identity_required",
                        *owner_command_boundary_error_codes("communications.campaigns"),
                    ),
                    mapping_owner="Campaign API and admin workspace adapters",
                    fail_closed_on=(
                        "stale impact",
                        "missing staff identity",
                        "changed replay inputs",
                    ),
                ),
                events=EventContract(
                    event_types=(
                        "campaign.send",
                        "campaign.queue",
                        "campaign.scheduled",
                    ),
                    schema_version=1,
                    delivery_owner="communications.intents",
                    compatibility=(
                        "Campaign intents keep their existing recipient dedupe key. "
                        "Staff queue and schedule evidence remains in the canonical audit ledger."
                    ),
                    replay="An exact staff replay stages neither audit nor delivery again.",
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="communications.campaigns",
                ),
                steward="customer communications",
                design_refs=("docs/designs/CAMPAIGNS_ADMIN_UI.md",),
                test_refs=("tests/integration/test_campaign_command_retries.py",),
            ),
            notes=(
                "Reports aggregate subscriber reach from account consent and delivery policy. "
                "Owns Sub outbound communication campaigns, not external "
                "advertising campaigns. External provider campaign IDs are "
                "lead-origin provenance owned by sales.lead_lifecycle. The "
                "campaign-processing setting gates new periodic campaign "
                "admission only; admitted campaign and sequence work drains "
                "without a scheduler enablement control."
            ),
        ),
        SOTService(
            name="communications.team_inbox_participants",
            module="app.services.team_inbox_participants",
            owns=(
                "conversation participant endpoint projection",
                "reviewed conversation participant relationship classification",
            ),
            depends_on=(
                "auth.permission_gate",
                "communications.team_inbox_routing",
            ),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_participants",
                concerns=(
                    (
                        "conversation participant endpoint projection",
                        OwnerRole.PROJECTION_WRITER,
                    ),
                    (
                        "reviewed conversation participant relationship classification",
                        OwnerRole.PROJECTION_WRITER,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="stored conversation message headers",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Persisted InboxMessage from, to and cc endpoints for one conversation.",
                    ),
                    AuthorityInput(
                        name="owned mailbox register",
                        owner="communications.team_inbox_routing",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Configured team inbox email routes and intake recipients, so our own mailboxes are never admitted as participants.",
                    ),
                    AuthorityInput(
                        name="reviewed participant relationship command",
                        owner="auth.permission_gate",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Authenticated operator, exact conversation participant, typed relationship, source, and review reason.",
                    ),
                ),
                transaction_mode=TransactionMode.PARTICIPANT,
                projections=("inbox_conversation_participants",),
                design_refs=("docs/designs/INBOX_CONVERSATION_PARTICIPANTS.md",),
                test_refs=(
                    "tests/test_team_inbox_participants.py",
                    "tests/architecture/test_team_inbox_boundaries.py",
                    "tests/architecture/test_team_inbox_sot_contracts.py",
                ),
            ),
        ),
        SOTService(
            name="communications.team_inbox_observations",
            module="app.services.team_inbox_observations",
            owns=(
                "normalized inbound provider observation ledger",
                "provider observation identity collision quarantine",
            ),
            depends_on=("integration.inbox",),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_observations",
                concerns=(
                    (
                        "normalized inbound provider observation ledger",
                        OwnerRole.OBSERVATION_COLLECTOR,
                    ),
                    (
                        "provider observation identity collision quarantine",
                        OwnerRole.OBSERVATION_COLLECTOR,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="verified normalized provider fact",
                        owner="external:communications_provider",
                        kind=AuthorityKind.EXTERNAL_OBSERVATION,
                        source=(
                            "Authenticated email, WhatsApp, social, widget, or signed "
                            "fiber website adapter output with bounded message, typed "
                            "latitude/longitude location, or receipt fields."
                        ),
                    ),
                    AuthorityInput(
                        name="verified webhook admission",
                        owner="integration.inbox",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Committed integration receipt trust binding, provider-event identity, digest, and retry lifecycle.",
                    ),
                ),
                transaction_mode=TransactionMode.OWNER_MANAGED,
                domain_error_codes=(
                    "communications.team_inbox_observations.invalid_location",
                    "communications.team_inbox_observations.invalid_observation",
                    "communications.team_inbox_observations.provider_event_identity_collision",
                ),
                event_types=("team_inbox.provider_observation_recorded.v1",),
            ),
        ),
        SOTService(
            name="communications.team_inbox_field_job",
            module="app.services.team_inbox_field_job",
            owns=(
                "field job chat conversation lifecycle",
                "work order to inbox conversation link",
            ),
            depends_on=("communications.team_inbox_routing",),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_field_job",
                concerns=(
                    (
                        "field job chat conversation lifecycle",
                        OwnerRole.POLICY,
                    ),
                    (
                        "work order to inbox conversation link",
                        OwnerRole.AUTHORITATIVE_RECORD,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="committed field job departure",
                        owner="operations.field_completion",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Technician en_route/complete transition, row-locked "
                            "and idempotent on the client event id."
                        ),
                    ),
                ),
                transaction_mode=TransactionMode.PARTICIPANT,
            ),
        ),
        SOTService(
            name="communications.team_inbox_processing",
            module="app.services.team_inbox_processing",
            owns=("provider observation consequence coordination",),
            depends_on=(
                "ai.intake",
                "communications.team_inbox_observations",
                "communications.team_inbox_threads",
                "communications.team_inbox_contact_resolution",
                "communications.team_inbox_routing",
                "communications.team_inbox_delivery_receipts",
                "communications.conversation_lead_relationships",
                "sales.capture",
                "sales.fiber_feasibility",
            ),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_processing",
                concerns=(
                    (
                        "provider observation consequence coordination",
                        OwnerRole.APPLICATION_COORDINATOR,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="committed normalized observation",
                        owner="communications.team_inbox_observations",
                        kind=AuthorityKind.OBSERVATION,
                        source="Locked InboxProviderObservation recorded in an earlier owner transaction.",
                    ),
                    AuthorityInput(
                        name="conversation identity",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Canonical provider, channel, thread, conversation, and message identity.",
                    ),
                    AuthorityInput(
                        name="contact decision",
                        owner="communications.team_inbox_contact_resolution",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="Explicit matched, ambiguous, suppressed, or unmatched contact outcome.",
                    ),
                    AuthorityInput(
                        name="routing decision",
                        owner="communications.team_inbox_routing",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="Effective team, assignment, and escalation outcome.",
                    ),
                    AuthorityInput(
                        name="delivery receipt state",
                        owner="communications.team_inbox_delivery_receipts",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="Timestamp-monotonic provider delivery state.",
                    ),
                    AuthorityInput(
                        name="validated AI intake result",
                        owner="ai.intake",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="Bounded destination-team classification or explicit fallback status.",
                    ),
                    AuthorityInput(
                        name="fiber prospect capture result",
                        owner="sales.capture",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Party-first Lead capture for a signed unmatched fiber website inquiry; ambiguous identity is excluded.",
                    ),
                    AuthorityInput(
                        name="fiber conversation lead provenance",
                        owner="communications.conversation_lead_relationships",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Atomic Conversation-to-Lead-to-Party link created under the processing command.",
                    ),
                ),
                transaction_mode=TransactionMode.COORDINATOR_MANAGED,
                transaction_contract=TransactionContract(
                    mode=TransactionMode.COORDINATOR_MANAGED,
                    boundary="One execute_owner_command transaction; optional Fiber coverage uses execute_owner_savepoint and records technical_error evidence after rollback without discarding the captured Lead.",
                    locking="Lock the normalized provider observation and affected conversation identities.",
                    idempotency="Replay the exact observation and committed consequence; never repeat its Lead capture.",
                    retries="Retry the complete coordinator after rollback; optional coverage failure is recorded in the committed message and receipt.",
                ),
            ),
        ),
        SOTService(
            name="communications.team_inbox_integrator_envelope",
            module="app.services.team_inbox_integrator_envelope",
            owns=(
                "Integrator capability envelope normalization",
                "Integrator provider/channel capability discovery",
            ),
            depends_on=("communications.team_inbox_observations",),
            notes=(
                "Pure conversion of one provider-neutral Integrator envelope "
                "into the observation owner's typed command. It takes no "
                "session, writes no row, reaches no network, and decides "
                "nothing. It applies Sub's OWN identity conventions - the "
                "message:/receipt: prefix, the account-scope truncation - so an "
                "Integrator-fed observation and a webhook-fed observation for "
                "one upstream event land on one identity. It records the "
                "provider family, never a transport, as the provider: a "
                "transport recorded as a provider would give the same upstream "
                "event two identities either side of a cutover. Connector "
                "discovery derives its typed provider/channel catalog from the "
                "same fail-closed admission allowlist."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="Integrator capability envelope normalization",
                        role=OwnerRole.TRANSPORT,
                        input_names=("Integrator capability envelope",),
                    ),
                    ConcernContract(
                        name="Integrator provider/channel capability discovery",
                        role=OwnerRole.RESOLVER,
                        input_names=("provider/channel admission allowlist",),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="Integrator capability envelope",
                        owner="external:dotmac_integrator",
                        kind=AuthorityKind.EXTERNAL_OBSERVATION,
                        source=(
                            "Provider-neutral messaging.receive.v1 envelope "
                            "delivered by an authenticated machine principal, "
                            "carrying provider family, account scope, provider "
                            "event identity, observed_at, a canonical-JSON "
                            "transport fingerprint, and the Integrator binding "
                            "scope as provenance."
                        ),
                    ),
                    AuthorityInput(
                        name="provider/channel admission allowlist",
                        owner="communications.team_inbox_integrator_envelope",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "The code-owned PROVIDER_CHANNELS mapping used by "
                            "normalization to reject unknown or mismatched pairs."
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.NOT_APPLICABLE,
                    boundary=(
                        "Pure function. It is called by the port adapter before "
                        "any transaction is opened and completes no unit of work."
                    ),
                    locking="No rows are read or written, so nothing is locked.",
                    idempotency=(
                        "One envelope always normalizes to one byte-identical "
                        "command; the function holds no state between calls."
                    ),
                    retries=(
                        "Free to retry: a rejection is deterministic for one "
                        "envelope and never partially applied."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "communications.team_inbox_integrator_envelope.unknown_capability",
                        "communications.team_inbox_integrator_envelope.unsupported_contract_version",
                        "communications.team_inbox_integrator_envelope.invalid_envelope",
                        "communications.team_inbox_integrator_envelope.empty_observation",
                        "communications.team_inbox_integrator_envelope.payload_fingerprint_mismatch",
                        "communications.team_inbox_integrator_envelope.unknown_provider",
                        "communications.team_inbox_integrator_envelope.unsupported_provider",
                        "communications.team_inbox_integrator_envelope.unknown_channel",
                        "communications.team_inbox_integrator_envelope.channel_provider_mismatch",
                        "communications.team_inbox_integrator_envelope.invalid_observed_at",
                    ),
                    mapping_owner="app.api.integrator_observations",
                    fail_closed_on=(
                        "a capability this deployment does not accept",
                        "a contract version this deployment has not deployed",
                        "an observation body that does not match its fingerprint",
                        "a channel not carried by the declared provider family",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="communications.team_inbox_integrator_envelope",
                ),
                steward="customer experience platform",
                design_refs=(
                    "docs/INTEGRATOR_MESSAGING_RECEIVE_CUTOVER.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_integrator_observation_port.py",
                    "tests/architecture/test_integrator_port_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="communications.product_port_descriptor",
            module="app.services.integrations.product_port_descriptor",
            owns=("Sub product-port destination descriptor",),
            depends_on=(
                "communications.team_inbox_integrator_envelope",
                "integration.registry",
            ),
            notes=(
                "Read-only product-owned declaration of destination identity, "
                "capability meaning, payload schema or dated grace, product "
                "wire, endpoint paths, activation state, and opaque local "
                "stream scope. The Integrator reconciles an immutable digest "
                "snapshot; it never authors these facts."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="Sub product-port destination descriptor",
                        role=OwnerRole.RESOLVER,
                        input_names=("Integrator capability binding",),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="Integrator capability binding",
                        owner="integration.registry",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Exact Sub-owned installation and capability-binding "
                            "identity, lifecycle, and revision timestamps."
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary="One exact binding lookup; no mutation or network call.",
                    locking="No row lock; the result is a versioned digest snapshot.",
                    idempotency=(
                        "Identical binding facts produce an identical descriptor digest."
                    ),
                    retries="Safe to re-read; the service writes nothing.",
                ),
                errors=ErrorContract(
                    domain_codes=("communications.product_port_descriptor.not_found",),
                    mapping_owner="app.api.integrator_observations",
                    fail_closed_on=(
                        "unknown binding",
                        "binding not owned by the Integrator receive capability",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="communications.product_port_descriptor",
                ),
                steward="customer experience platform",
                design_refs=(
                    "docs/INTEGRATOR_MESSAGING_RECEIVE_CUTOVER.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_integrator_observation_port.py",
                    "tests/architecture/test_integrator_port_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="communications.team_inbox_integrator_mirror",
            module="app.services.team_inbox_integrator_mirror",
            owns=(
                "Integrator and webhook inbound observation parity",
                "Integrator producer cutover readiness",
            ),
            depends_on=(
                "communications.team_inbox_integrator_envelope",
                "communications.team_inbox_observations",
            ),
            notes=(
                "Read-only migration evidence. It normalizes an Integrator "
                "envelope exactly as the live port would, then compares it "
                "field by field against the observation Sub's own receiver "
                "already recorded. It writes no row, advances no processing "
                "status, and cannot authorize a cutover by itself. Its most "
                "valuable verdict is identity_shape_mismatch: a row recorded "
                "for the same upstream event under a different identity, which "
                "is what would double-record every message during the "
                "producer-overlap window. Reports are aggregate and PII-free, "
                "naming values only for provider and Sub identifiers."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="Integrator and webhook inbound observation parity",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "normalized Integrator command",
                            "committed webhook observation",
                        ),
                    ),
                    ConcernContract(
                        name="Integrator producer cutover readiness",
                        role=OwnerRole.POLICY,
                        input_names=(
                            "normalized Integrator command",
                            "committed webhook observation",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="normalized Integrator command",
                        owner="communications.team_inbox_integrator_envelope",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "The typed RecordProviderObservationCommand the live "
                            "port would submit for one envelope, produced by the "
                            "same normalization function so the comparison "
                            "cannot drift from the thing it measures."
                        ),
                    ),
                    AuthorityInput(
                        name="committed webhook observation",
                        owner="communications.team_inbox_observations",
                        kind=AuthorityKind.OBSERVATION,
                        source=(
                            "Immutable InboxProviderObservation rows recorded by "
                            "Sub's existing provider webhook receivers, with the "
                            "domain fingerprint computed by the observation "
                            "owner's own published rule."
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary=(
                        "The port or operator adapter opens one read-only "
                        "transaction, resolves the report, then rolls back."
                    ),
                    locking=(
                        "No row locks: one snapshot prevents a concurrent "
                        "webhook delivery from splitting the report."
                    ),
                    idempotency=(
                        "The sorted report is deterministic for one database "
                        "snapshot and stores no execution marker."
                    ),
                    retries=(
                        "Retry the complete report on a fresh snapshot; never "
                        "combine verdicts from separate attempts."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(),
                    mapping_owner="app.api.integrator_observations",
                    fail_closed_on=(
                        "one identity carrying two different domain fingerprints",
                        "an observation Sub recorded under a different identity",
                        "any normalized field on which the producers disagree",
                        "an empty comparison population, which proves nothing",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.SHADOWING,
                    old_owner=(
                        "Sub's direct provider webhook receivers "
                        "(app.api.inbox_webhooks, app.api.meta_inbox_webhooks)"
                    ),
                    new_owner="communications.team_inbox_integrator_mirror",
                    verification=(
                        "Stable per-event verdicts and PII-free aggregate "
                        "counts compare both producers on live traffic without "
                        "either being repointed."
                    ),
                    cutover_gate=(
                        "A non-empty population in which every blocking reason "
                        "count is zero, evidenced from production shadow data."
                    ),
                    fallback_retirement=(
                        "Retire the mirror only after the separately approved "
                        "callback repoint and its rollback window close, and "
                        "after Sub's own receiver and its credentials are "
                        "removed."
                    ),
                ),
                steward="customer experience platform",
                design_refs=(
                    "docs/INTEGRATOR_MESSAGING_RECEIVE_CUTOVER.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_integrator_observation_mirror.py",
                    "tests/architecture/test_integrator_port_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="communications.team_inbox_customer_completion_policy",
            module="app.services.team_inbox_customer_completion_policy",
            owns=("immutable Customer resolution-completion policy versions",),
            depends_on=("auth.permission_gate", "observability.audit_log"),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_customer_completion_policy",
                concerns=(
                    (
                        "immutable Customer resolution-completion policy versions",
                        OwnerRole.COMMAND_WRITER,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="authorized Inbox settings decision",
                        owner="auth.permission_gate",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "Typed administrator-selected Customer fields, identity-guard "
                            "decision, actor, decision source, and command provenance."
                        ),
                    ),
                ),
                transaction_mode=TransactionMode.OWNER_MANAGED,
                event_types=("team_inbox.customer_completion_policy_created.v1",),
                design_refs=(
                    "docs/designs/INBOX_CUSTOMER_COMPLETION_GATE.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/UI_INFORMATION_AND_ACTION_STANDARD.md",
                ),
                test_refs=("tests/test_inbox_customer_completion.py",),
            ),
        ),
        SOTService(
            name="communications.team_inbox_customer_completion",
            module="app.services.team_inbox_customer_completion",
            owns=(
                "Inbox Customer completion and classified-Lead resolution readiness",
                "canonical Inbox Customer profile completion coordination",
            ),
            depends_on=(
                "communications.team_inbox_customer_completion_policy",
                "communications.team_inbox_threads",
                "communications.conversation_lead_relationships",
                "ai.intake",
                "customer.accounts",
                "customer.canonical_profile_patch",
                "party.registry",
                "sales.lead_intake",
                "observability.audit_log",
            ),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_customer_completion",
                concerns=(
                    (
                        "Inbox Customer completion and classified-Lead resolution readiness",
                        OwnerRole.RESOLVER,
                    ),
                    (
                        "canonical Inbox Customer profile completion coordination",
                        OwnerRole.APPLICATION_COORDINATOR,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="snapshotted Customer completion policy",
                        owner="communications.team_inbox_customer_completion_policy",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Immutable policy version bound to the conversation at creation.",
                    ),
                    AuthorityInput(
                        name="conversation Customer or Lead identity",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Active conversation and explicit canonical Customer link.",
                    ),
                    AuthorityInput(
                        name="canonical Lead relationship",
                        owner="communications.conversation_lead_relationships",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Active reviewed conversation-to-Lead link.",
                    ),
                    AuthorityInput(
                        name="final Inbox sales classification",
                        owner="ai.intake",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "Final classified inbound message metadata for a "
                            "new-connection or coverage request with known party type."
                        ),
                    ),
                    AuthorityInput(
                        name="canonical Customer profile",
                        owner="customer.accounts",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Subscriber identity, contact, address, and Party binding.",
                    ),
                    AuthorityInput(
                        name="canonical Party profile",
                        owner="party.registry",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Party identity, profile metadata, and contact points.",
                    ),
                ),
                transaction_mode=TransactionMode.COORDINATOR_MANAGED,
                event_types=("subscriber.updated",),
                projections=("Customer resolution ActionReadiness verdict",),
                design_refs=(
                    "docs/designs/INBOX_CUSTOMER_COMPLETION_GATE.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/UI_INFORMATION_AND_ACTION_STANDARD.md",
                ),
                test_refs=(
                    "tests/test_inbox_customer_completion.py",
                    "tests/architecture/test_inbox_customer_completion_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="communications.team_inbox_threads",
            module="app.services.team_inbox_receive",
            owns=(
                "conversation identity and threading",
                "authoritative conversation and message records",
                "latest qualifying Meta inbound timestamp projection",
            ),
            depends_on=(
                "communications.team_inbox_observations",
                "communications.team_inbox_customer_completion_policy",
            ),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_threads",
                concerns=(
                    ("conversation identity and threading", OwnerRole.RESOLVER),
                    (
                        "authoritative conversation and message records",
                        OwnerRole.AUTHORITATIVE_RECORD,
                    ),
                    (
                        "latest qualifying Meta inbound timestamp projection",
                        OwnerRole.PROJECTION_WRITER,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="normalized inbound message fact",
                        owner="communications.team_inbox_observations",
                        kind=AuthorityKind.OBSERVATION,
                        source="Provider/account/message identity, channel, observed time, references, subject, participant address, and bounded content.",
                    ),
                    AuthorityInput(
                        name="active Customer completion policy",
                        owner="communications.team_inbox_customer_completion_policy",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Latest immutable policy ID captured only when a conversation is created.",
                    ),
                ),
                transaction_mode=TransactionMode.PARTICIPANT,
                event_types=(
                    "team_inbox.message_recorded.v1",
                    "team_inbox.conversation_opened.v1",
                ),
                projections=(
                    "transaction-current latest qualifying Meta inbound timestamp",
                ),
            ),
        ),
        SOTService(
            name="communications.team_inbox_contact_resolution",
            module="app.services.team_inbox_contact_links",
            owns=(
                "contact subscriber reseller and ticket association resolution",
                "reviewed contact association and projection repair",
                "bounded trusted support customer-identity projection",
                "conversation-aware lazy Customer link-option projection",
                "conversation-scoped representative customer association resolution",
                "exact provider-scoped Party identity evidence",
                "Inbox-origin Lead endpoint identity repair",
                "reviewed Inbox identity correction requests",
            ),
            depends_on=(
                "party.registry",
                "customer.identity_scope",
                "communications.team_inbox_threads",
                "communications.team_inbox_participants",
                "auth.staff_provisioning",
                "auth.system_user_assignments",
                "auth.permission_gate",
            ),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_contact_resolution",
                concerns=(
                    (
                        "contact subscriber reseller and ticket association resolution",
                        OwnerRole.RESOLVER,
                    ),
                    (
                        "reviewed contact association and projection repair",
                        OwnerRole.PROJECTION_WRITER,
                    ),
                    (
                        "bounded trusted support customer-identity projection",
                        OwnerRole.RESOLVER,
                    ),
                    (
                        "conversation-aware lazy Customer link-option projection",
                        OwnerRole.RESOLVER,
                    ),
                    (
                        "conversation-scoped representative customer association resolution",
                        OwnerRole.RESOLVER,
                    ),
                    (
                        "exact provider-scoped Party identity evidence",
                        OwnerRole.RESOLVER,
                    ),
                    (
                        "Inbox-origin Lead endpoint identity repair",
                        OwnerRole.RECONCILER,
                    ),
                    (
                        "reviewed Inbox identity correction requests",
                        OwnerRole.COMMAND_WRITER,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="canonical party contact facts",
                        owner="party.registry",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Reviewed Party, contact point, provider scope, and relationship evidence.",
                    ),
                    AuthorityInput(
                        name="customer identity scope",
                        owner="customer.identity_scope",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Active Subscriber identifiers and profile search fields plus reseller ownership identifiers; fuzzy discovery results never decide identity.",
                    ),
                    AuthorityInput(
                        name="conversation contact route",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Conversation channel and normalized contact address.",
                    ),
                    AuthorityInput(
                        name="conversation participant relationship",
                        owner="communications.team_inbox_participants",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="Exact active participant and reviewed conversation-scoped representative classification.",
                    ),
                    AuthorityInput(
                        name="canonical staff review identity",
                        owner="auth.staff_provisioning",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Authenticated staff principal and persisted display name for every correction decision.",
                    ),
                    AuthorityInput(
                        name="administrator role membership",
                        owner="auth.system_user_assignments",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Transaction-current canonical admin role required to correct or clear disputed contact ownership.",
                    ),
                ),
                transaction_mode=TransactionMode.OWNER_MANAGED,
                transaction_contract=TransactionContract(
                    mode=TransactionMode.OWNER_MANAGED,
                    boundary=(
                        "Operator adapters enter the Team Inbox command coordinator once; "
                        "reviewed repair enters the contact-resolution owner once; the "
                        "contact writer remains flush-only inside either boundary."
                    ),
                    locking=(
                        "Normalize the exact channel endpoint, acquire its PostgreSQL "
                        "transaction advisory lock, then lock the conversation, active "
                        "contact route, selected target, and eligible historical "
                        "conversations in stable order."
                    ),
                    idempotency=(
                        "An active route already pointing at the selected target is reused; "
                        "only missing conversation projections are repaired. A reviewed "
                        "different target preserves the old inactive row and creates one "
                        "replacement guarded by active-route uniqueness."
                    ),
                    retries=(
                        "Retry only the complete owner or coordinator command after rollback. "
                        "Stale route evidence is a domain refusal; the partial unique index "
                        "remains the final concurrent-winner arbiter."
                    ),
                ),
                domain_error_codes=(
                    "communications.team_inbox_contact_resolution.owner_command_required",
                    "communications.team_inbox_contact_resolution.stale_contact_route",
                    "communications.team_inbox_contact_resolution.stale_contact_link",
                ),
                event_types=(
                    "team_inbox.contact_link_changed.v1",
                    "team_inbox.identity_correction_requested.v1",
                    "team_inbox.identity_correction_cleared.v1",
                    "team_inbox.identity_correction_resolved_existing.v1",
                    "team_inbox.incorrect_party_contact_removed.v1",
                ),
                projections=(
                    "InboxContactLink canonical contact-point projection",
                    "bounded lazy Customer link options",
                    "conversation-scoped represented Customer association",
                    "exact sender match review and open administrator correction worklist",
                ),
                design_refs=(
                    "docs/designs/TEAM_INBOX_SOURCE_OF_TRUTH.md",
                    "docs/runbooks/TEAM_INBOX_SUBSCRIBER_LINK_REPAIR.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/UI_INFORMATION_AND_ACTION_STANDARD.md",
                    "docs/designs/INBOX_CONVERSATION_PARTICIPANTS.md",
                ),
                test_refs=(
                    "tests/test_team_inbox_contact_links.py",
                    "tests/test_team_inbox_admin_contact_links.py",
                    "tests/test_repair_team_inbox_subscriber_links.py",
                    "tests/architecture/test_team_inbox_sot_contracts.py",
                ),
            ),
        ),
        SOTService(
            name="communications.team_inbox_routing",
            module="app.services.team_inbox_assignment",
            owns=(
                "routing assignment and escalation policy",
                "routing assignment and escalation transitions",
                "immutable routing assignment and escalation evidence",
                "durable FIFO queue admission and promotion",
                "strict per-team FIFO head serialization",
                "current customer-visible queue position projection",
                "global per-agent active assignment capacity enforcement",
                "durable per-team round-robin cursor",
                "customer-visible FIFO queue notification evidence",
                "current agent presence state and freshness",
                "agent presence transitions",
                "immutable agent presence transition evidence",
                "expired WhatsApp assignment and FIFO release",
                "AI intake route configuration",
                "inbound mailbox route configuration",
            ),
            depends_on=(
                "ai.intake",
                "app_sessions.auth",
                "auth.staff_provisioning",
                "communications.team_inbox_threads",
                "communications.staff_notifications",
                "operations.sla_escalation",
                "auth.permission_gate",
                "control.settings_spec",
                "communications.team_inbox_reply_window",
            ),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_routing",
                concerns=(
                    ("AI intake route configuration", OwnerRole.COMMAND_WRITER),
                    ("inbound mailbox route configuration", OwnerRole.COMMAND_WRITER),
                    ("routing assignment and escalation policy", OwnerRole.POLICY),
                    (
                        "routing assignment and escalation transitions",
                        OwnerRole.COMMAND_WRITER,
                    ),
                    (
                        "immutable routing assignment and escalation evidence",
                        OwnerRole.AUTHORITATIVE_RECORD,
                    ),
                    (
                        "durable FIFO queue admission and promotion",
                        OwnerRole.COMMAND_WRITER,
                    ),
                    (
                        "strict per-team FIFO head serialization",
                        OwnerRole.POLICY,
                    ),
                    (
                        "current customer-visible queue position projection",
                        OwnerRole.RESOLVER,
                    ),
                    (
                        "global per-agent active assignment capacity enforcement",
                        OwnerRole.POLICY,
                    ),
                    (
                        "durable per-team round-robin cursor",
                        OwnerRole.AUTHORITATIVE_RECORD,
                    ),
                    (
                        "customer-visible FIFO queue notification evidence",
                        OwnerRole.COMMAND_WRITER,
                    ),
                    (
                        "current agent presence state and freshness",
                        OwnerRole.AUTHORITATIVE_RECORD,
                    ),
                    ("agent presence transitions", OwnerRole.COMMAND_WRITER),
                    (
                        "immutable agent presence transition evidence",
                        OwnerRole.AUTHORITATIVE_RECORD,
                    ),
                    (
                        "expired WhatsApp assignment and FIFO release",
                        OwnerRole.COMMAND_WRITER,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="conversation routing facts",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Recipients, current owner team, assignment, priority, "
                            "lifecycle, and locked prior-owner presence for "
                            "offline-owner reply takeover."
                        ),
                    ),
                    AuthorityInput(
                        name="operational escalation policy",
                        owner="operations.sla_escalation",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Configured Inbox event, severity, delay, participant, and level.",
                    ),
                    AuthorityInput(
                        name="operator authorization",
                        owner="auth.permission_gate",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Granular assignment and escalation permission evidence.",
                    ),
                    AuthorityInput(
                        name="typed staff assignment notification participant",
                        owner="communications.staff_notifications",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "The routing event and newly assigned active staff principal "
                            "used to stage one idempotent personal assignment notice."
                        ),
                    ),
                    AuthorityInput(
                        name="per-agent Inbox assignment notification preference",
                        owner="communications.team_inbox_agent_introduction",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "The newly assigned agent's independently selected in-app "
                            "and email choices, resolved by routing before notification."
                        ),
                    ),
                    AuthorityInput(
                        name="validated AI intake destination metadata",
                        owner="ai.intake",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="Approved intent, category, confidence, department, and fallback policy.",
                    ),
                    AuthorityInput(
                        name="active AI conversation ownership",
                        owner="ai.intake",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "Active-session ownership plus typed AI-handoff and "
                            "explicit-human-takeover provenance; ordinary and generic "
                            "assignment paths fail closed. Explicit takeover accepts "
                            "any active authorized staff actor independently of team "
                            "membership, presence, capacity, FIFO, or an existing owner."
                        ),
                    ),
                    AuthorityInput(
                        name="successful staff session issuance",
                        owner="app_sessions.auth",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "The exact active AuthSession UUID and bound active "
                            "SystemUser UUID after successful credential and MFA "
                            "verification."
                        ),
                    ),
                    AuthorityInput(
                        name="authenticated visible Inbox activity",
                        owner="app_sessions.auth",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "The exact active, unrevoked, unexpired staff AuthSession "
                            "bound to a permission-checked visible Inbox heartbeat. "
                            "The routing owner records one fresh lease per session; "
                            "it never overrides explicit away, on-break, or offline."
                        ),
                    ),
                    AuthorityInput(
                        name="active staff principal",
                        owner="auth.staff_provisioning",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "The active SystemUser accepted by staff authentication; "
                            "subscriber and reseller principals are excluded."
                        ),
                    ),
                    AuthorityInput(
                        name="agent capacity configuration",
                        owner="control.settings_spec",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "Comms default active-conversation capacity and the "
                            "existing per-agent presence override."
                        ),
                    ),
                    AuthorityInput(
                        name="WhatsApp service-window state",
                        owner="communications.team_inbox_reply_window",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "Canonical latest qualifying customer inbound and expiry "
                            "cutoff used by assignment, FIFO, release, and capacity."
                        ),
                    ),
                ),
                transaction_mode=TransactionMode.OWNER_MANAGED,
                event_types=(
                    "team_inbox.assignment_changed.v1",
                    "team_inbox.escalated.v1",
                    "team_inbox.queue_promoted.v1",
                    "team_inbox.agent_presence_changed.v1",
                ),
                projections=(
                    "team admission sequence, current visible FIFO position, "
                    "agent capacity and notification due state",
                    "session-scoped agent presence leases and effective availability",
                ),
                domain_error_codes=(
                    "communications.team_inbox_routing.invalid_route_threshold",
                    "communications.team_inbox_routing.route_not_found",
                    "communications.team_inbox_routing.route_changed",
                    "communications.team_inbox_routing.invalid_route_team",
                ),
                test_refs=(
                    "tests/test_admin_inbox_slice4_workflows.py",
                    "tests/test_auth_flow.py",
                    "tests/test_team_inbox_assignment.py",
                    "tests/test_team_inbox_commands.py",
                    "tests/test_team_inbox_fifo_queue.py",
                    "tests/test_team_inbox_queue_notifications.py",
                    "tests/integration/test_team_inbox_queue_concurrency.py",
                ),
            ),
        ),
        SOTService(
            name="communications.team_inbox_queue_notifications",
            module="app.services.team_inbox_queue_notifications",
            owns=(
                "queue notification delivery ledger writes",
                "queue notification lifecycle deduplication and suppression",
                "queue notification provider-dispatch validity decision",
            ),
            depends_on=(
                "communications.team_inbox_routing",
                "communications.team_inbox_outbound_intents",
            ),
            notes=(
                "Notification lifecycle, dedupe and dispatch preflight only. "
                "Queue membership, order, live position, capacity and promotion "
                "remain owned by communications.team_inbox_routing."
            ),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_queue_notifications",
                concerns=(
                    (
                        "queue notification delivery ledger writes",
                        OwnerRole.COMMAND_WRITER,
                    ),
                    (
                        "queue notification lifecycle deduplication and suppression",
                        OwnerRole.POLICY,
                    ),
                    (
                        "queue notification provider-dispatch validity decision",
                        OwnerRole.POLICY,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="FIFO queue entry state",
                        owner="communications.team_inbox_routing",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "InboxConversationQueueEntry admission generation, team, "
                            "admission sequence, live position and status."
                        ),
                    ),
                    AuthorityInput(
                        name="customer outbound delivery result",
                        owner="communications.team_inbox_outbound_intents",
                        kind=AuthorityKind.OBSERVATION,
                        source="Team Inbox outbound send result and dedupe identity.",
                    ),
                ),
                transaction_mode=TransactionMode.OWNER_MANAGED,
                event_types=("team_inbox.queue_notification.changed.v1",),
                projections=(
                    "queue notification next_due_at, durable notified position, "
                    "suppression reason and delivery status",
                ),
                test_refs=("tests/test_team_inbox_queue_notifications.py",),
            ),
        ),
        SOTService(
            name="communications.team_inbox_agent_introduction",
            module="app.services.team_inbox_agent_introduction",
            owns=(
                "per-agent introduction preference",
                "per-agent Inbox assignment notification preference",
                "chat-widget first-pickup introduction policy",
            ),
            depends_on=(
                "communications.team_inbox_outbound_intents",
                "auth.permission_gate",
            ),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_agent_introduction",
                concerns=(
                    ("per-agent introduction preference", OwnerRole.COMMAND_WRITER),
                    (
                        "per-agent Inbox assignment notification preference",
                        OwnerRole.COMMAND_WRITER,
                    ),
                    ("chat-widget first-pickup introduction policy", OwnerRole.POLICY),
                ),
                inputs=(
                    AuthorityInput(
                        name="agent pickup and channel",
                        owner="communications.team_inbox_routing",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Assigned system-user identity and exact conversation channel.",
                    ),
                ),
                transaction_mode=TransactionMode.PARTICIPANT,
                event_types=("team_inbox.agent_introduction_sent.v1",),
                test_refs=("tests/test_team_inbox_agent_introduction.py",),
            ),
        ),
        SOTService(
            name="communications.team_inbox_status",
            module="app.services.team_inbox_status",
            owns=(
                "conversation status transitions and immutable evidence",
                "audited expired conversation resolution",
            ),
            depends_on=(
                "communications.team_inbox_threads",
                "communications.team_inbox_customer_completion",
                "communications.team_inbox_reply_window",
                "auth.permission_gate",
            ),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_status",
                concerns=(
                    (
                        "conversation status transitions and immutable evidence",
                        OwnerRole.COMMAND_WRITER,
                    ),
                    (
                        "audited expired conversation resolution",
                        OwnerRole.COMMAND_WRITER,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="current conversation status",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Locked active conversation and current lifecycle status.",
                    ),
                    AuthorityInput(
                        name="typed status transition command",
                        owner="auth.permission_gate",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Actor, target status, typed reason, occurrence time and idempotency identity.",
                    ),
                    AuthorityInput(
                        name="Customer resolution readiness",
                        owner="communications.team_inbox_customer_completion",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "Transaction-current Customer/Lead classification and "
                            "ActionReadiness verdict; spam resolution admits only "
                            "unresolved identity without pending Lead materialization."
                        ),
                    ),
                    AuthorityInput(
                        name="Meta channel resolution state",
                        owner="communications.team_inbox_reply_window",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "Transaction-current active, expired, unavailable, or "
                            "not-applicable channel state."
                        ),
                    ),
                ),
                transaction_mode=TransactionMode.PARTICIPANT,
                event_types=("team_inbox.status_changed.v1",),
                projections=("current conversation status",),
                design_refs=(
                    "docs/designs/TEAM_INBOX_SOURCE_OF_TRUTH.md",
                    "docs/designs/INBOX_CUSTOMER_COMPLETION_GATE.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/UI_INFORMATION_AND_ACTION_STANDARD.md",
                ),
                test_refs=(
                    "tests/test_team_inbox_lifecycle_audit.py",
                    "tests/test_inbox_customer_completion.py",
                    "tests/architecture/test_inbox_customer_completion_boundary.py",
                    "tests/architecture/test_team_inbox_lifecycle_audit_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="communications.team_inbox_completion_override",
            module="app.services.team_inbox_completion_override",
            owns=("single-use legacy customer-completion resolution override",),
            depends_on=(
                "communications.team_inbox_threads",
                "communications.team_inbox_customer_completion",
                "communications.team_inbox_status",
                "auth.permission_gate",
            ),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_completion_override",
                concerns=(
                    (
                        "single-use legacy customer-completion resolution override",
                        OwnerRole.COMMAND_WRITER,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="pre-cutover eligibility marker",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Locked conversation and its immutable "
                            "completion_gate_precutover_at marker, written "
                            "exactly once by the legacy-override migration."
                        ),
                    ),
                    AuthorityInput(
                        name="live Customer resolution readiness",
                        owner="communications.team_inbox_customer_completion",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "Transaction-current missing-fields and "
                            "canonical-values verdict reviewed at grant time "
                            "and re-verified at consumption time."
                        ),
                    ),
                    AuthorityInput(
                        name="typed override grant/consumption command",
                        owner="auth.permission_gate",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "Actor holding support:inbox:completion_override, "
                            "typed reviewed reason, and command provenance."
                        ),
                    ),
                ),
                transaction_mode=TransactionMode.OWNER_MANAGED,
                # No dedicated event is emitted for issuance/consumption today
                # (deliberately not declaring `completion_override_granted.v1`
                # / `completion_override_consumed.v1` here, since neither is
                # actually wired to `emit_event` -- the grant row itself, plus
                # its FK to the resolved `InboxStatusTransitionEvent`, is the
                # durable evidence). Omitting `event_types` takes the shared
                # placeholder default like other non-event-emitting owners in
                # this domain (e.g. `team_inbox_audit_projection` above).
                projections=(
                    "single-use legacy customer-completion resolution override",
                ),
                domain_error_codes=(
                    "communications.team_inbox_completion_override.override_post_cutover_conversation",
                    "communications.team_inbox_completion_override.override_conversation_already_resolved",
                    "communications.team_inbox_completion_override.override_conversation_not_blocked",
                    "communications.team_inbox_completion_override.override_requires_customer_identity",
                    "communications.team_inbox_completion_override.override_stale_evidence",
                    "communications.team_inbox_completion_override.override_grant_already_pending",
                    "communications.team_inbox_completion_override.override_idempotency_key_required",
                    "communications.team_inbox_completion_override.override_idempotency_key_conflict",
                    "communications.team_inbox_completion_override.invalid_reason_code",
                    "communications.team_inbox_completion_override.permission_denied",
                    "communications.team_inbox_completion_override.override_absent",
                    "communications.team_inbox_completion_override.override_already_consumed",
                    "communications.team_inbox_completion_override.override_conversation_mismatch",
                    "communications.team_inbox_completion_override.override_superseded",
                    "communications.team_inbox_completion_override.override_expired",
                    "communications.team_inbox_completion_override.override_not_required",
                ),
                design_refs=(
                    "docs/designs/INBOX_CUSTOMER_COMPLETION_GATE.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/UI_INFORMATION_AND_ACTION_STANDARD.md",
                ),
                test_refs=(
                    "tests/test_team_inbox_completion_override.py",
                    "tests/architecture/test_inbox_completion_override_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="communications.team_inbox_audit_reconstruction",
            module="app.services.team_inbox_audit_reconstruction",
            owns=("reviewed Team Inbox historical audit reconstruction",),
            depends_on=(
                "communications.team_inbox_routing",
                "communications.team_inbox_reply_window",
                "communications.team_inbox_status",
            ),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_audit_reconstruction",
                concerns=(
                    (
                        "reviewed Team Inbox historical audit reconstruction",
                        OwnerRole.RECONCILER,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="reviewed historical evidence manifest",
                        owner="communications.team_inbox_audit_reconstruction",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Complete deterministic source watermark, SHA-256, operator and approval reference.",
                    ),
                    AuthorityInput(
                        name="legacy routing and status evidence",
                        owner="communications.team_inbox_routing",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Existing assignment rows and explicitly stored bounded history only; unknown facts remain unknown.",
                    ),
                ),
                transaction_mode=TransactionMode.OWNER_MANAGED,
                event_types=("team_inbox.historical_evidence_recorded.v1",),
                projections=("provenance-graded historical lifecycle evidence",),
                test_refs=(
                    "tests/test_team_inbox_lifecycle_audit.py",
                    "tests/architecture/test_team_inbox_lifecycle_audit_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="communications.team_inbox_audit_projection",
            module="app.services.team_inbox_audit",
            owns=("Team Inbox lifecycle audit timeline and drift projection",),
            depends_on=(
                "communications.team_inbox_routing",
                "communications.team_inbox_status",
            ),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_audit_projection",
                concerns=(
                    (
                        "Team Inbox lifecycle audit timeline and drift projection",
                        OwnerRole.RESOLVER,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="immutable routing evidence",
                        owner="communications.team_inbox_routing",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Native and provenance-graded historical routing events plus assignment intervals.",
                    ),
                    AuthorityInput(
                        name="immutable status evidence",
                        owner="communications.team_inbox_status",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Native and provenance-graded historical status transition events.",
                    ),
                ),
                transaction_mode=TransactionMode.READ_ONLY,
                projections=(
                    "chronological lifecycle audit timeline",
                    "current-state drift findings and audit coverage boundary",
                ),
                test_refs=(
                    "tests/test_team_inbox_lifecycle_audit.py",
                    "tests/architecture/test_team_inbox_lifecycle_audit_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="communications.team_inbox_operator_state",
            module="app.services.team_inbox_read_state",
            owns=("operator read cursor", "operator unread projection repair"),
            depends_on=(
                "communications.team_inbox_threads",
                "auth.permission_gate",
            ),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_operator_state",
                concerns=(
                    ("operator read cursor", OwnerRole.COMMAND_WRITER),
                    ("operator unread projection repair", OwnerRole.RECONCILER),
                ),
                inputs=(
                    AuthorityInput(
                        name="message chronology",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Inbound occurrence time and stable message/conversation identity.",
                    ),
                    AuthorityInput(
                        name="operator principal",
                        owner="auth.permission_gate",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Authenticated person UUID and granular Inbox update scope.",
                    ),
                ),
                transaction_mode=TransactionMode.OWNER_MANAGED,
                event_types=("team_inbox.operator_read_state_changed.v1",),
                projections=("set-based per-operator unread conversation projection",),
            ),
        ),
        SOTService(
            name="communications.team_inbox_reply_window",
            module="app.services.team_inbox_reply_window",
            owns=("Meta team-inbox free-form reply window eligibility",),
            depends_on=("communications.team_inbox_threads",),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_reply_window",
                concerns=(
                    (
                        "Meta team-inbox free-form reply window eligibility",
                        OwnerRole.POLICY,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="latest qualifying Meta inbound projection",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "Transaction-current, monotonically advanced conversation "
                            "timestamp derived from qualifying WhatsApp, Facebook "
                            "Messenger, and Instagram DM customer messages."
                        ),
                    ),
                ),
                transaction_mode=TransactionMode.READ_ONLY,
                projections=("reply-window eligibility and expiry projection",),
            ),
        ),
        SOTService(
            name="communications.team_inbox_outbound_intents",
            module="app.services.team_inbox_outbound",
            owns=(
                "transactional outbound communication intent",
                "outbound Inbox message attempt projection",
            ),
            depends_on=(
                "communications.team_inbox_threads",
                "communications.team_inbox_reply_window",
                "communications.intents",
                "communications.channel_policy",
                "ai.intake",
            ),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_outbound_intents",
                concerns=(
                    (
                        "transactional outbound communication intent",
                        OwnerRole.COMMAND_WRITER,
                    ),
                    (
                        "outbound Inbox message attempt projection",
                        OwnerRole.PROJECTION_WRITER,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="active AI conversation ownership",
                        owner="ai.intake",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "The referenced session must remain active and authoritative "
                            "immediately before provider delivery."
                        ),
                    ),
                    AuthorityInput(
                        name="conversation reply target",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Active unresolved conversation, channel, participant, "
                            "subject, team sender context, and exact prior email "
                            "Message-ID chronology."
                        ),
                    ),
                    AuthorityInput(
                        name="communication intent lifecycle",
                        owner="communications.intents",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Transactional intent, Notification outbox identity, eligibility, and queue outcome.",
                    ),
                    AuthorityInput(
                        name="effective channel policy",
                        owner="communications.channel_policy",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Provider-neutral channel and sender eligibility.",
                    ),
                    AuthorityInput(
                        name="accepted outbound provider message observation",
                        owner="external:communications_provider",
                        kind=AuthorityKind.EXTERNAL_OBSERVATION,
                        source=(
                            "Accepted provider message identity and bounded reusable "
                            "attachment receipt returned by the account-scoped transport."
                        ),
                    ),
                ),
                transaction_mode=TransactionMode.OWNER_MANAGED,
                event_types=("team_inbox.outbound_intent_recorded.v1",),
                projections=("outbound attempt and failed-worklist projection",),
            ),
            notes=(
                "A committed operator reply returns the exact Notification outbox UUID "
                "to the web transport, which schedules an after-response task on the "
                "dedicated notifications_immediate queue. The periodic delivery runner "
                "stays on notifications as the durable recovery sweep; each worker locks "
                "and claims the exact eligible row before provider delivery. Email "
                "intents persist the thread-owner-derived Message-ID, In-Reply-To and "
                "bounded References values; every retry serializes the same identity. "
                "Meta direct-message intents retain private Inbox asset IDs; the "
                "delivery worker materializes each asset, delegates account-scoped "
                "upload/send transport to meta.social, and checkpoints each accepted "
                "provider message leg before continuing."
            ),
        ),
        SOTService(
            name="communications.zeptomail_delivery_reconciliation",
            module="app.services.zeptomail_delivery_reconciliation",
            owns=("ZeptoMail provider delivery reconciliation",),
            depends_on=(
                "communications.notification_service",
                "communications.team_inbox_outbound_intents",
            ),
            contract=_team_inbox_contract(
                service_name="communications.zeptomail_delivery_reconciliation",
                concerns=(
                    (
                        "ZeptoMail provider delivery reconciliation",
                        OwnerRole.RECONCILER,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="authenticated ZeptoMail delivery observation",
                        owner="external:zeptomail",
                        kind=AuthorityKind.EXTERNAL_OBSERVATION,
                        source=(
                            "Signed webhook or OAuth email-log status, provider "
                            "references, observed time, and bounded failure reason."
                        ),
                    ),
                    AuthorityInput(
                        name="submitted notification client reference",
                        owner="communications.notification_service",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Notification UUID sent as X-TM-CLIENT-REF and its current "
                            "provider-submission state."
                        ),
                    ),
                ),
                transaction_mode=TransactionMode.OWNER_MANAGED,
                projections=(
                    "provider-confirmed Notification and Inbox delivery state",
                ),
                test_refs=("tests/test_zeptomail_delivery_tracking.py",),
            ),
            notes=(
                "SMTP acceptance is recorded as submitted, never delivered. Signed "
                "callbacks handle delivered and bounce outcomes; the OAuth log "
                "reconciler repairs missed callbacks and Process failed outcomes."
            ),
        ),
        SOTService(
            name="communications.team_inbox_delivery_receipts",
            module="app.services.team_inbox_delivery_receipts",
            owns=("provider delivery receipt reconciliation",),
            depends_on=(
                "communications.team_inbox_observations",
                "communications.team_inbox_outbound_intents",
            ),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_delivery_receipts",
                concerns=(
                    (
                        "provider delivery receipt reconciliation",
                        OwnerRole.PROJECTION_WRITER,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="normalized receipt",
                        owner="communications.team_inbox_observations",
                        kind=AuthorityKind.OBSERVATION,
                        source="Provider message identity, bounded status, observed time, recipient reference, and error codes.",
                    ),
                    AuthorityInput(
                        name="outbound attempt identity",
                        owner="communications.team_inbox_outbound_intents",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Inbox message and communication intent provider-message linkage.",
                    ),
                ),
                transaction_mode=TransactionMode.PARTICIPANT,
                event_types=("team_inbox.delivery_receipt_reconciled.v1",),
                projections=("timestamp-monotonic Inbox delivery state",),
            ),
        ),
        SOTService(
            name="communications.team_inbox_commands",
            module="app.services.team_inbox_commands",
            owns=(
                "operator conversation and collaboration commands",
                "customer field-job chat message commands",
                "queued AI outbound ownership revalidation and suppression",
            ),
            depends_on=(
                "operations.work_order_commands",
                "auth.permission_gate",
                "communications.nextcloud_talk_staff",
                "communications.staff_notifications",
                "communications.conversation_lead_relationships",
                "communications.team_inbox_threads",
                "communications.team_inbox_contact_resolution",
                "communications.team_inbox_routing",
                "communications.team_inbox_status",
                "communications.team_inbox_outbound_intents",
                "communications.team_inbox_operator_state",
                "communications.notification_service",
                "ai.intake",
            ),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_commands",
                concerns=(
                    (
                        "customer field-job chat message commands",
                        OwnerRole.APPLICATION_COORDINATOR,
                    ),
                    (
                        "operator conversation and collaboration commands",
                        OwnerRole.APPLICATION_COORDINATOR,
                    ),
                    (
                        "queued AI outbound ownership revalidation and suppression",
                        OwnerRole.APPLICATION_COORDINATOR,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="authenticated customer visit message",
                        owner="auth.permission_gate",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Typed customer subscriber UUID, body and subscriber-bound CommandContext; no trusted preflight authorization.",
                    ),
                    AuthorityInput(
                        name="locked native visit customer scope",
                        owner="operations.work_order_commands",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="WorkOrder locked before conversation; current subscriber and conversation subscriber must both match command actor.",
                    ),
                    AuthorityInput(
                        name="active AI conversation ownership",
                        owner="ai.intake",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "Authoritative active-session identity and state used for "
                            "mutation admission and expected-state takeover."
                        ),
                    ),
                    AuthorityInput(
                        name="authenticated operator command",
                        owner="auth.permission_gate",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="CommandContext, granular permission, typed targets, expected state, and reason.",
                    ),
                    AuthorityInput(
                        name="current conversation state",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Conversation snapshot followed, for replies, by the "
                            "routing owner's canonical team-agent-conversation lock "
                            "order and a late NOWAIT row lock for actor-bound "
                            "idempotency replay; collaboration records, labels, "
                            "comments, and message writes use their bounded locks."
                        ),
                    ),
                    AuthorityInput(
                        name="contact association decision",
                        owner="communications.team_inbox_contact_resolution",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "Reviewed subscriber/reseller/contact-point outcome or "
                            "conversation-scoped represented Customer association."
                        ),
                    ),
                    AuthorityInput(
                        name="conversation Lead relationship decision",
                        owner="communications.conversation_lead_relationships",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Durable represented-Lead selection with exact Lead "
                            "Party provenance and idempotent active link."
                        ),
                    ),
                    AuthorityInput(
                        name="routing transition decision",
                        owner="communications.team_inbox_routing",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "Assignment, escalation, and lifecycle eligibility, "
                            "including preserve-existing-owner reply auto-claim with "
                            "team membership, presence, capacity, and FIFO checks; "
                            "explicit human takeover is the typed exception that "
                            "bypasses those gates while preserving active-team "
                            "routing and audit attribution."
                        ),
                    ),
                    AuthorityInput(
                        name="outbound intent outcome",
                        owner="communications.team_inbox_outbound_intents",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Stable queued or suppressed intent and message identifiers.",
                    ),
                    AuthorityInput(
                        name="notification delivery state",
                        owner="communications.notification_service",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Locked queued, failed, or sending Notification state "
                            "suppressed before provider contact when AI authority ended."
                        ),
                    ),
                    AuthorityInput(
                        name="operator read state",
                        owner="communications.team_inbox_operator_state",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="Per-person read cursor and unread cohort.",
                    ),
                    AuthorityInput(
                        name="staff notification staging outcome",
                        owner="communications.staff_notifications",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Idempotent in-app and email Notification rows plus the "
                            "source-linked per-user AdminNotification row."
                        ),
                    ),
                    AuthorityInput(
                        name="optional staff Talk admission outcome",
                        owner="communications.nextcloud_talk_staff",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Feature-gated Nextcloud Talk notification staging result "
                            "isolated by the command owner's approved savepoint."
                        ),
                    ),
                ),
                event_types=("field_job.customer_message_created",),
                emits_events=True,
                design_refs=(
                    "docs/designs/TEAM_INBOX_SOURCE_OF_TRUTH.md",
                    "docs/designs/CUSTOMER_FIELD_CHAT_ADMISSION.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_team_inbox_sot_completion.py",
                    "tests/architecture/test_team_inbox_boundaries.py",
                    "tests/architecture/test_team_inbox_sot_contracts.py",
                    "tests/test_customer_field_chat_admission.py",
                ),
                transaction_mode=TransactionMode.COORDINATOR_MANAGED,
                domain_error_codes=(
                    "communications.team_inbox_commands.conversation_busy",
                    "communications.team_inbox_commands.assigned_to_other",
                    "communications.team_inbox_commands.command_rejected",
                    "communications.team_inbox_commands.ai_owned",
                    "communications.team_inbox_commands.takeover_conflict",
                    "communications.team_inbox_commands.takeover_permission_denied",
                ),
                retryable_codes=(
                    "communications.team_inbox_commands.conversation_busy",
                ),
            ),
        ),
        SOTService(
            name="communications.team_inbox_widget",
            module="app.services.team_inbox_widget",
            owns=(
                "visitor chat session, message, and read-state commands",
                "bounded public widget presentation projection",
            ),
            depends_on=(
                "customer.identity_scope",
                "communications.team_inbox_threads",
                "communications.team_inbox_contact_resolution",
                "communications.team_inbox_routing",
                "ai.intake",
                "communications.conversation_lead_relationships",
                "sales.capture",
                "party.registry",
                "control.settings_spec",
            ),
            notes=(
                "The SOLE live-chat authority for every portal and public "
                "surface. ADR 0006 temporarily assigned that authority to an "
                "external CRM behind a comms.chat_session_authority selector; "
                "the selector, the external transport and the setting were "
                "removed on 2026-08-30 and there is no second chat writer to "
                "arbitrate between. Anonymous fiber-site sessions are "
                "exact-origin and rate controlled by the adapter, use "
                "Party-first prospect capture only for unmatched identity, and "
                "retain ambiguous identity for human review. The first persisted "
                "widget visitor message requests optional, exact-scope AI intake; "
                "missing or inactive policy leaves the human Inbox path unchanged. "
                "Visitor photo messages are stored by the same owner with "
                "bounded image uploads and session-scoped private media reads. "
                "Public presentation values are resolved from declared, audited "
                "communications settings and exposed as a bounded, non-secret, "
                "exact-origin projection; this adds no chat writer."
            ),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_widget",
                concerns=(
                    (
                        "visitor chat session, message, and read-state commands",
                        OwnerRole.COMMAND_WRITER,
                    ),
                    (
                        "bounded public widget presentation projection",
                        OwnerRole.RESOLVER,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="declared widget presentation settings",
                        owner="control.settings_spec",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "Audited comms-domain text, colour, placement, offset, "
                            "button, placeholder, and agent-name defaults."
                        ),
                    ),
                    AuthorityInput(
                        name="authenticated visitor principal",
                        owner="customer.identity_scope",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "Exact Subscriber or reseller principal and a bounded "
                            "signed widget-session identity."
                        ),
                    ),
                    AuthorityInput(
                        name="anonymous fiber visitor command",
                        owner="communications.team_inbox_widget",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "Exact-origin typed name, email, optional phone, first "
                            "message, page provenance, client session id, and spam evidence."
                        ),
                    ),
                    AuthorityInput(
                        name="typed visitor message and photo command",
                        owner="communications.team_inbox_widget",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "Session-scoped text and up to five validated private "
                            "image uploads bound to one native Inbox message."
                        ),
                    ),
                    AuthorityInput(
                        name="fiber visitor contact resolution",
                        owner="communications.team_inbox_contact_resolution",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "Exact active Subscriber matches or fail-closed ambiguous "
                            "identity requiring human review."
                        ),
                    ),
                    AuthorityInput(
                        name="fiber visitor prospect capture",
                        owner="sales.capture",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Party-backed Lead and immutable website-chat origin for unmatched identity.",
                    ),
                    AuthorityInput(
                        name="widget conversation identity",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Native chat-widget conversation and message chronology.",
                    ),
                    AuthorityInput(
                        name="enabled matching AI intake configuration",
                        owner="ai.intake",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "Exact registered chat-widget surface policy and channel "
                            "AI-routing permission evaluated after the first visitor "
                            "message is persisted."
                        ),
                    ),
                ),
                transaction_mode=TransactionMode.OWNER_MANAGED,
                domain_error_codes=(
                    "communications.team_inbox_widget.message_required",
                    "communications.team_inbox_widget.message_too_long",
                    "communications.team_inbox_widget.too_many_photos",
                    "communications.team_inbox_widget.invalid_photo",
                    "communications.team_inbox_widget.invalid_message_id",
                    "communications.team_inbox_widget.message_id_conflict",
                    "communications.team_inbox_widget.media_not_found",
                    "communications.team_inbox_widget.session_mismatch",
                ),
                event_types=(
                    "team_inbox.widget_message_recorded.v1",
                    "team_inbox.widget_read_state_changed.v1",
                ),
                design_refs=(
                    "docs/designs/TEAM_INBOX_SOURCE_OF_TRUTH.md",
                    "docs/adr/0006-temporary-crm-chat-authority.md",
                    "docs/CHAT_LIVE_SETUP.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/UI_INFORMATION_AND_ACTION_STANDARD.md",
                ),
                test_refs=(
                    "tests/test_chat_session.py",
                    "tests/test_team_inbox_widget_native.py",
                    "tests/architecture/test_single_chat_authority.py",
                    "tests/architecture/test_team_inbox_boundaries.py",
                    "tests/architecture/test_team_inbox_sot_contracts.py",
                ),
            ),
        ),
        SOTService(
            name="communications.conversation_lead_relationships",
            module="app.services.conversation_lead_relationships",
            owns=("durable Inbox conversation-to-Lead provenance and drift reporting",),
            depends_on=(
                "communications.team_inbox_threads",
                "communications.team_inbox_contact_resolution",
                "party.registry",
                "sales.lead_lifecycle",
                "events.dispatcher",
            ),
            contract=_team_inbox_contract(
                service_name="communications.conversation_lead_relationships",
                concerns=(
                    (
                        "durable Inbox conversation-to-Lead provenance and drift reporting",
                        OwnerRole.AUTHORITATIVE_RECORD,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="conversation identity",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Exact native Inbox conversation identifier.",
                    ),
                    AuthorityInput(
                        name="reviewed Party identity",
                        owner="communications.team_inbox_contact_resolution",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="Subscriber Party or active participant contact-point relationship; contact equality is never authority.",
                    ),
                    AuthorityInput(
                        name="Party-bound Lead identity",
                        owner="sales.lead_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Exact Lead and Party foreign-key binding.",
                    ),
                ),
                transaction_mode=TransactionMode.PARTICIPANT,
                event_types=("team_inbox.conversation_lead_linked.v1",),
                projections=(
                    "one active Lead link per Inbox conversation with preserved audit provenance",
                ),
                design_refs=(
                    "docs/designs/INBOX_CUSTOMER_CONTEXT_AND_LEAD_ACTIONS.md",
                    "docs/designs/TEAM_INBOX_SOURCE_OF_TRUTH.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=("tests/test_inbox_contact_context.py",),
            ),
        ),
        SOTService(
            name="communications.inbox_lead_actions",
            module="app.services.inbox_lead_actions",
            owns=("identity-aware Inbox profile and Lead action resolution",),
            depends_on=(
                "communications.conversation_lead_relationships",
                "communications.team_inbox_contact_resolution",
                "sales.lead_lifecycle",
                "auth.permission_gate",
                "auth.staff_provisioning",
            ),
            contract=_team_inbox_contract(
                service_name="communications.inbox_lead_actions",
                concerns=(
                    (
                        "identity-aware Inbox profile and Lead action resolution",
                        OwnerRole.APPLICATION_COORDINATOR,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="conversation Party and Lead relationships",
                        owner="communications.conversation_lead_relationships",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Locked structural conversation, Party, pipeline, and Lead identities.",
                    ),
                    AuthorityInput(
                        name="operator permissions",
                        owner="auth.permission_gate",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Independent Inbox, customer-profile, and CRM permission decisions.",
                    ),
                    AuthorityInput(
                        name="canonical staff selection identity",
                        owner="auth.staff_provisioning",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Authenticated staff principal and canonical display name for reviewed Lead selection audit.",
                    ),
                ),
                transaction_mode=TransactionMode.COORDINATOR_MANAGED,
                event_types=("team_inbox.conversation_lead_linked.v1", "lead.created"),
                design_refs=(
                    "docs/designs/INBOX_CUSTOMER_CONTEXT_AND_LEAD_ACTIONS.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/UI_INFORMATION_AND_ACTION_STANDARD.md",
                ),
                test_refs=("tests/test_inbox_contact_context.py",),
            ),
        ),
        SOTService(
            name="communications.team_inbox_contact_context",
            module="app.services.team_inbox_contact_context",
            owns=("permission-scoped authoritative Inbox customer context projection",),
            depends_on=(
                "communications.conversation_lead_relationships",
                "communications.inbox_lead_actions",
                "communications.team_inbox_threads",
                "communications.team_inbox_participants",
                "communications.team_inbox_contact_resolution",
                "communications.team_inbox_customer_completion",
                "party.registry",
                "customer.identity_scope",
                "sales.lead_lifecycle",
                "support.ticket_lifecycle",
                "operations.project_lifecycle",
                "auth.permission_gate",
            ),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_contact_context",
                concerns=(
                    (
                        "permission-scoped authoritative Inbox customer context "
                        "projection",
                        OwnerRole.RESOLVER,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="exact customer relationships",
                        owner="communications.conversation_lead_relationships",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Exact conversation-to-Party, Subscriber, and Lead "
                            "relationships only."
                        ),
                    ),
                    AuthorityInput(
                        name="conversation history facts",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Active and resolved conversation identity, channel, "
                            "endpoint, continuation, status, and chronology facts."
                        ),
                    ),
                    AuthorityInput(
                        name="conversation participant evidence",
                        owner="communications.team_inbox_participants",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "Exact normalized inbound endpoint, provider account "
                            "scope, and reviewed Party contact-point binding."
                        ),
                    ),
                    AuthorityInput(
                        name="reviewed Inbox contact resolution",
                        owner="communications.team_inbox_contact_resolution",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "Active endpoint-to-Subscriber, Reseller, or canonical "
                            "Party contact-point resolution."
                        ),
                    ),
                    AuthorityInput(
                        name="canonical Party identity",
                        owner="party.registry",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Reviewed Party and active canonical contact-point facts."
                        ),
                    ),
                    AuthorityInput(
                        name="customer identity scope",
                        owner="customer.identity_scope",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Subscriber and Reseller identity, including reviewed "
                            "Party bindings."
                        ),
                    ),
                    AuthorityInput(
                        name="Lead records",
                        owner="sales.lead_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Permission-scoped Lead lifecycle records.",
                    ),
                    AuthorityInput(
                        name="Ticket records",
                        owner="support.ticket_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Permission-scoped active Ticket lifecycle records.",
                    ),
                    AuthorityInput(
                        name="Project and Task records",
                        owner="operations.project_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Permission-scoped Project and Project Task lifecycle "
                            "records."
                        ),
                    ),
                    AuthorityInput(
                        name="Customer resolution readiness",
                        owner="communications.team_inbox_customer_completion",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "Customer-only resolution verdict and canonical values; "
                            "Lead profile gaps remain advisory."
                        ),
                    ),
                    AuthorityInput(
                        name="operator authorization",
                        owner="auth.permission_gate",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "Section-specific profile, Lead, Ticket, Project, and "
                            "Task read permissions."
                        ),
                    ),
                ),
                transaction_mode=TransactionMode.READ_ONLY,
                projections=(
                    "truthful per-section Inbox customer context with availability "
                    "and freshness",
                ),
                design_refs=(
                    "docs/designs/INBOX_CUSTOMER_CONTEXT_AND_LEAD_ACTIONS.md",
                    "docs/designs/INBOX_CUSTOMER_COMPLETION_GATE.md",
                    "docs/designs/ADMIN_INBOX_WORKSPACE.md",
                    "docs/UI_INFORMATION_AND_ACTION_STANDARD.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_inbox_contact_context.py",
                    "tests/test_inbox_customer_completion.py",
                    "tests/test_admin_inbox_workspace_integrity.py",
                ),
            ),
        ),
        SOTService(
            name="communications.team_inbox_analysis_projection",
            module="app.services.team_inbox_analysis_projection",
            owns=(
                "authorized bounded Manager AI conversation analysis projection",
                "permission-filtered customer conversation history brief",
            ),
            depends_on=(
                "communications.team_inbox_threads",
                "communications.team_inbox_contact_context",
                "communications.team_inbox_routing",
                "communications.team_inbox_status",
                "operations.service_team_lifecycle",
                "auth.permission_gate",
            ),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_analysis_projection",
                concerns=(
                    (
                        "authorized bounded Manager AI conversation analysis projection",
                        OwnerRole.RESOLVER,
                    ),
                    (
                        "permission-filtered customer conversation history brief",
                        OwnerRole.RESOLVER,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="canonical Inbox chronology",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Messages and conversation identity with occurrence timestamps.",
                    ),
                    AuthorityInput(
                        name="reviewed customer conversation identity cohort",
                        owner="communications.team_inbox_contact_context",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "Reviewed Party, Subscriber, Reseller, or exact-endpoint "
                            "history scope; ambiguous identity fails closed."
                        ),
                    ),
                    AuthorityInput(
                        name="canonical Inbox lifecycle evidence",
                        owner="communications.team_inbox_status",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Immutable status-transition evidence.",
                    ),
                    AuthorityInput(
                        name="canonical Inbox routing evidence",
                        owner="communications.team_inbox_routing",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Immutable routing and escalation evidence.",
                    ),
                    AuthorityInput(
                        name="authorized staff Inbox scope",
                        owner="operations.service_team_lifecycle",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="Existing Workqueue scope resolved from staff membership, responsibility, and RBAC audience.",
                    ),
                    AuthorityInput(
                        name="operator authorization",
                        owner="auth.permission_gate",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "support:ticket:read gates the customer brief; Manager AI "
                            "analysis additionally requires its manager permission."
                        ),
                    ),
                ),
                transaction_mode=TransactionMode.READ_ONLY,
                projections=(
                    "bounded period conversation facts and authorized evidence for Manager AI",
                    "bounded factual customer history brief from public messages only",
                ),
                design_refs=(
                    "docs/designs/TEAM_INBOX_SOURCE_OF_TRUTH.md",
                    "docs/designs/AI_SOT.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_team_inbox_manager_ai_projection.py",
                    "tests/test_team_inbox_readiness_gate.py",
                    "tests/test_inbox_contact_context.py",
                    "tests/test_admin_inbox_routes_http.py",
                ),
            ),
        ),
        SOTService(
            name="communications.team_inbox_projection",
            module="app.services.team_inbox_projection",
            owns=(
                "Inbox list detail metrics response cohort unread and action projection",
                "Inbox outbound message sender identity projection",
                "Inbox email recipient envelope projection",
                "Inbox media browser presentation projection",
                "Inbox structured location browser presentation projection",
            ),
            depends_on=(
                "communications.team_inbox_threads",
                "communications.team_inbox_contact_resolution",
                "communications.team_inbox_routing",
                "communications.team_inbox_delivery_receipts",
                "communications.team_inbox_operator_state",
                "communications.conversation_ticket_handoff",
                "operations.service_team_lifecycle",
                "auth.staff_provisioning",
                "ai.intake",
            ),
            notes=(
                "Shared Inbox sidebar metrics are a non-authoritative Redis "
                "projection with a process-local fallback. Conversation, message, "
                "routing, delivery, and operator-state owners remain authoritative. "
                "The snapshot is fresh for 15 seconds, may be served stale for five "
                "minutes, is rebuilt deterministically by this projection owner, and "
                "uses one cross-process refresh lease to prevent request stampedes."
            ),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_projection",
                concerns=(
                    (
                        "Inbox list detail metrics response cohort unread and action projection",
                        OwnerRole.RESOLVER,
                    ),
                    (
                        "Inbox outbound message sender identity projection",
                        OwnerRole.RESOLVER,
                    ),
                    (
                        "Inbox email recipient envelope projection",
                        OwnerRole.RESOLVER,
                    ),
                    (
                        "Inbox media browser presentation projection",
                        OwnerRole.RESOLVER,
                    ),
                    (
                        "Inbox structured location browser presentation projection",
                        OwnerRole.RESOLVER,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="active AI conversation ownership",
                        owner="ai.intake",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "Active-session identity and state define AI Intake, "
                            "human-actionable, controls, badges, counts, and workload."
                        ),
                    ),
                    AuthorityInput(
                        name="conversation records",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Current conversation/message chronology, lifecycle, and "
                            "recorded From, To, CC, and internal BCC delivery evidence."
                        ),
                    ),
                    AuthorityInput(
                        name="contact projection",
                        owner="communications.team_inbox_contact_resolution",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="Reviewed link and explicit resolution state.",
                    ),
                    AuthorityInput(
                        name="routing state",
                        owner="communications.team_inbox_routing",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Team, assignee, escalation, priority, mute, and snooze state.",
                    ),
                    AuthorityInput(
                        name="delivery projection",
                        owner="communications.team_inbox_delivery_receipts",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="Current monotonic delivery state and bounded failure codes.",
                    ),
                    AuthorityInput(
                        name="unread projection",
                        owner="communications.team_inbox_operator_state",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="Per-person read cursor and unread decision.",
                    ),
                    AuthorityInput(
                        name="ticket handoff provenance",
                        owner="communications.conversation_ticket_handoff",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=("Ticket origin links issued from Inbox conversations."),
                    ),
                    AuthorityInput(
                        name="active service-team selector projection",
                        owner="operations.service_team_lifecycle",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="Current active native service-team identifiers and names.",
                    ),
                    AuthorityInput(
                        name="canonical staff display identity",
                        owner="auth.staff_provisioning",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "SystemUser identity resolved from outbound message "
                            "sent_by_person_id provenance, including inactive staff."
                        ),
                    ),
                    AuthorityInput(
                        name="Inbox media content facts",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Stored or provider-resolved media bytes, normalized MIME "
                            "type, and safe filename for one authorized Inbox asset."
                        ),
                    ),
                    AuthorityInput(
                        name="Inbox structured location facts",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Validated latitude, longitude, optional place name, and "
                            "address preserved on one Inbox message attachment."
                        ),
                    ),
                ),
                transaction_mode=TransactionMode.READ_ONLY,
                domain_error_codes=(
                    "communications.team_inbox_projection.invalid_filter",
                ),
                projections=(
                    "Inbox queue detail metrics response cohorts actions and unread cohorts",
                    "15-second shared Inbox sidebar metrics snapshot with five-minute stale fallback",
                    "Exact-message and filter-aware single-row Inbox UI fragments",
                    "Conversation-scoped bounded historical message page fragments",
                    "Outbound message sender display name initials and provenance source",
                    "Permission-scoped email From To CC and BCC recipient presentation",
                    "MIME-allowlisted inline image or download-only attachment presentation",
                    "Google Maps link presentation for a validated structured location attachment",
                ),
                test_refs=(
                    "tests/test_team_inbox_sot_completion.py",
                    "tests/test_team_inbox_read.py",
                    "tests/test_team_inbox_needs_attention.py",
                    "tests/test_team_inbox_filters.py",
                    "tests/test_team_inbox_attachments.py",
                    "tests/test_admin_inbox_workspace.py",
                    "tests/test_admin_inbox_routes_http.py",
                    "tests/test_admin_inbox_workspace_integrity.py",
                    "tests/architecture/test_team_inbox_boundaries.py",
                    "tests/architecture/test_team_inbox_sot_contracts.py",
                    "tests/architecture/test_team_inbox_ai_ownership_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="communications.team_inbox_metrics",
            module="app.services.team_inbox_metrics",
            owns=(
                "bounded Inbox team performance report projection",
                "bounded Inbox agent performance report projection",
                "current Inbox escalation candidate projection",
            ),
            depends_on=(
                "communications.team_inbox_threads",
                "communications.team_inbox_routing",
                "operations.service_team_lifecycle",
                "operations.service_team_composition",
                "auth.staff_provisioning",
            ),
            notes=(
                "Performance cohorts default to 30 days and reject ranges over "
                "366 days. "
                "Escalations are current unresolved facts and are paginated in SQL."
            ),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_metrics",
                concerns=(
                    (
                        "bounded Inbox team performance report projection",
                        OwnerRole.RESOLVER,
                    ),
                    (
                        "bounded Inbox agent performance report projection",
                        OwnerRole.RESOLVER,
                    ),
                    (
                        "current Inbox escalation candidate projection",
                        OwnerRole.RESOLVER,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="conversation and message chronology",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Conversation lifecycle and message direction, timestamp, "
                            "and recorded sender provenance within the typed cohort."
                        ),
                    ),
                    AuthorityInput(
                        name="assignment routing and presence state",
                        owner="communications.team_inbox_routing",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Current and historical assignments, team links, and "
                            "effective agent availability at the report "
                            "observation time."
                        ),
                    ),
                    AuthorityInput(
                        name="service-team identity and lifecycle",
                        owner="operations.service_team_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Canonical team identifiers, names, lifecycle, "
                            "and SLA policy."
                        ),
                    ),
                    AuthorityInput(
                        name="service-team capability projection",
                        owner="operations.service_team_composition",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="Canonical capability composition for each report team.",
                    ),
                    AuthorityInput(
                        name="staff identity",
                        owner="auth.staff_provisioning",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Canonical active staff and person identity for agent rows."
                        ),
                    ),
                ),
                transaction_mode=TransactionMode.READ_ONLY,
                domain_error_codes=("communications.team_inbox_metrics.invalid_query",),
                projections=(
                    "Thirty-day default bounded team response and queue cohort",
                    "Thirty-day default bounded agent assignment and response cohort",
                    "Current unresolved escalation reasons and aggregate counts",
                ),
                mapping_owner="Inbox report web and analytics API adapters",
                test_refs=(
                    "tests/test_team_inbox_metrics.py",
                    "tests/test_crm_reporting.py",
                    "tests/architecture/test_team_inbox_sot_contracts.py",
                ),
            ),
        ),
        SOTService(
            name="communications.team_inbox_ai_polish",
            module="app.services.team_inbox_ai_polish",
            owns=("context-aware Inbox composer polish advisory coordination",),
            depends_on=(
                "communications.team_inbox_projection",
                "communications.team_inbox_threads",
                "communications.team_inbox_routing",
                "ai.generation",
            ),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_ai_polish",
                concerns=(
                    (
                        "context-aware Inbox composer polish advisory coordination",
                        OwnerRole.APPLICATION_COORDINATOR,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="bounded Team Inbox reply context",
                        owner="communications.team_inbox_projection",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "Private-note-excluding recent customer and agent messages, "
                            "conversation metadata, labels, assignment display, and linked "
                            "ticket context from build_ai_reply_projection."
                        ),
                    ),
                    AuthorityInput(
                        name="canonical conversation identity",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Active customer-facing InboxConversation channel and lifecycle.",
                    ),
                    AuthorityInput(
                        name="conversation access facts",
                        owner="communications.team_inbox_routing",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Active assignment, service-team links, and active team membership.",
                    ),
                    AuthorityInput(
                        name="AI advisory generation control",
                        owner="ai.generation",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Existing AI engine, gateway, redaction, and AIInsight evidence path.",
                    ),
                ),
                transaction_mode=TransactionMode.COORDINATOR_MANAGED,
                domain_error_codes=(
                    "communications.team_inbox_ai_polish.access_denied",
                    "communications.team_inbox_ai_polish.unsupported_channel",
                    "communications.team_inbox_ai_polish.ai_unavailable",
                    "communications.team_inbox_ai_polish.invalid_ai_response",
                ),
                projections=("Temporary staff-facing composer polish suggestion",),
                design_refs=(
                    "docs/designs/AI_SOT.md",
                    "docs/designs/TEAM_INBOX_SOURCE_OF_TRUTH.md",
                    "docs/designs/TEAM_INBOX_AI_POLISH.md",
                ),
                test_refs=(
                    "tests/test_team_inbox_ai_polish.py",
                    "tests/test_admin_inbox_implemented_features.py",
                ),
            ),
        ),
        SOTService(
            name="communications.team_inbox_maintenance",
            module="app.services.team_inbox_maintenance",
            owns=(
                "scheduled Inbox projection maintenance and repair",
                "WhatsApp expiry routing-state convergence",
                "Meta reply-window timestamp projection reconciliation",
            ),
            depends_on=(
                "ai.intake",
                "communications.team_inbox_threads",
                "communications.team_inbox_outbound_intents",
                "communications.team_inbox_projection",
                "communications.team_inbox_routing",
                "communications.team_inbox_reply_window",
                "integration.inbox",
                "integration.runtime",
            ),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_maintenance",
                concerns=(
                    (
                        "scheduled Inbox projection maintenance and repair",
                        OwnerRole.RECONCILER,
                    ),
                    (
                        "WhatsApp expiry routing-state convergence",
                        OwnerRole.RECONCILER,
                    ),
                    (
                        "Meta reply-window timestamp projection reconciliation",
                        OwnerRole.RECONCILER,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="current Inbox projection",
                        owner="communications.team_inbox_projection",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "Failed outbound and unmaterialized media worklists, plus "
                            "locked stale-conversation candidates whose authoritative "
                            "routing state has no active assignment."
                        ),
                    ),
                    AuthorityInput(
                        name="canonical conversation identity",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Current conversation, message, lifecycle, and attachment metadata.",
                    ),
                    AuthorityInput(
                        name="reply-window projection and message chronology",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "Persisted latest qualifying Meta inbound timestamp "
                            "compared in bounded batches with authoritative inbound "
                            "message chronology."
                        ),
                    ),
                    AuthorityInput(
                        name="outbound intent state",
                        owner="communications.team_inbox_outbound_intents",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Retryable failed communication intent and message evidence.",
                    ),
                    AuthorityInput(
                        name="AI intake recovery state",
                        owner="ai.intake",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "Ten-minute AI awaiting-customer handoff, legacy deadline "
                            "normalization, and customer-reply or human-takeover race "
                            "evidence. A due wait enters normal agent assignment or "
                            "durable FIFO queue admission."
                        ),
                    ),
                    AuthorityInput(
                        name="normal human routing and FIFO state",
                        owner="communications.team_inbox_routing",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Active destination team, strict FIFO head, agent "
                            "presence, capacity, assignment, and durable queue state."
                        ),
                    ),
                    AuthorityInput(
                        name="WhatsApp expiry worklist",
                        owner="communications.team_inbox_reply_window",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "The canonical latest qualifying customer inbound SQL "
                            "projection and rollout-bounded expiry cutoff."
                        ),
                    ),
                    AuthorityInput(
                        name="verified WhatsApp webhook repair evidence",
                        owner="integration.inbox",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Exact processed receipt, consequence message identity, and "
                            "original structured location payload for explicitly scoped "
                            "historical repair."
                        ),
                    ),
                    AuthorityInput(
                        name="Meta contact profile observation",
                        owner="integration.runtime",
                        kind=AuthorityKind.OBSERVATION,
                        source=(
                            "Account-scoped Facebook or Instagram sender profile "
                            "retrieved for the exact conversation contact address."
                        ),
                    ),
                ),
                transaction_mode=TransactionMode.OWNER_MANAGED,
                domain_error_codes=(
                    "communications.team_inbox_maintenance.invalid_location_repair_scope",
                    "communications.team_inbox_maintenance.conversation_not_found",
                    "communications.team_inbox_maintenance.profile_target_changed",
                    "communications.team_inbox_maintenance.profile_name_missing",
                    "communications.team_inbox_maintenance.invalid_ai_wait_deadline",
                    "communications.team_inbox_maintenance.ai_intake_timeout_handoff_failed",
                ),
                event_types=("team_inbox.projection_repaired.v1",),
                projections=(
                    "repairable Inbox worklists and media projection",
                    "verified historical WhatsApp location attachment repair",
                    "Meta contact profile repair and failed reply retry",
                    "dry-run-first Meta reply-window projection reconciliation",
                ),
            ),
        ),
        SOTService(
            name="communications.team_inbox_realtime",
            module="app.services.team_inbox_realtime",
            owns=("best-effort realtime Inbox projection and rebuild",),
            depends_on=("communications.team_inbox_projection",),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_realtime",
                concerns=(
                    (
                        "best-effort realtime Inbox projection and rebuild",
                        OwnerRole.TRANSPORT,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="current Inbox projection",
                        owner="communications.team_inbox_projection",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="Committed conversation state serialized into the realtime v1 envelope.",
                    ),
                ),
                transaction_mode=TransactionMode.NOT_APPLICABLE,
                projections=("best-effort conversation topic projection",),
            ),
        ),
        SOTService(
            name="communications.team_inbox_smtp_transport",
            module="app.services.team_inbox_smtp_inbound",
            owns=("dedicated SMTP intake process and envelope transport",),
            depends_on=("communications.team_inbox_observations",),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_smtp_transport",
                concerns=(
                    (
                        "dedicated SMTP intake process and envelope transport",
                        OwnerRole.TRANSPORT,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="SMTP envelope and RFC822 bytes",
                        owner="external:customer_mail_server",
                        kind=AuthorityKind.EXTERNAL_OBSERVATION,
                        source=(
                            "Allowed recipient envelope and RFC822 bytes normalized; "
                            "validated attachment objects are stored privately before "
                            "observation admission."
                        ),
                    ),
                ),
                transaction_mode=TransactionMode.NOT_APPLICABLE,
            ),
        ),
        SOTService(
            name="communications.team_inbox_health",
            module="app.services.team_inbox_health",
            owns=("verified SMTP probe delivery projection",),
            depends_on=("communications.team_inbox_threads",),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_health",
                concerns=(
                    (
                        "verified SMTP probe delivery projection",
                        OwnerRole.PROJECTION_WRITER,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="exact synthetic provider-stable probe ID",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Exact runtime-generated probe ID and bounded probe marker "
                            "on the committed Inbox message, independent of a "
                            "provider-rewritten Message-ID."
                        ),
                    ),
                ),
                transaction_mode=TransactionMode.OWNER_MANAGED,
                projections=("verified SMTP delivery health evidence",),
            ),
        ),
        SOTService(
            name="communications.team_inbox_campaigns",
            module="app.services.team_inbox_campaigns",
            owns=("campaign-sourced conversation and message materialization",),
            depends_on=(
                "communications.team_inbox_threads",
                "communications.team_inbox_outbound_intents",
            ),
            contract=_team_inbox_contract(
                service_name="communications.team_inbox_campaigns",
                concerns=(
                    (
                        "campaign-sourced conversation and message materialization",
                        OwnerRole.PROJECTION_WRITER,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="canonical conversation identity",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Existing channel/subscriber thread or deterministic campaign thread identity.",
                    ),
                    AuthorityInput(
                        name="outbound intent",
                        owner="communications.team_inbox_outbound_intents",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Stable intent, Notification, channel, content, and delivery state.",
                    ),
                ),
                transaction_mode=TransactionMode.PARTICIPANT,
                event_types=("team_inbox.campaign_message_materialized.v1",),
                projections=("campaign conversation and outbound message projection",),
            ),
        ),
        SOTService(
            name="communications.conversation_ticket_handoff",
            module="app.services.conversation_ticket_handoff",
            owns=(
                "conversation-to-ticket issuance eligibility",
                "native conversation-to-ticket provenance",
            ),
            depends_on=(
                "communications.team_inbox_threads",
                "support.ticket_lifecycle",
                "observability.audit_log",
            ),
            notes=(
                "An agent holding support:ticket:update explicitly issues a "
                "ticket from an active conversation. Ticket identity, state "
                "and official timeline stay owned by "
                "support.ticket_lifecycle; this owner writes only "
                "Ticket.origin_conversation_id, through the keyword-only "
                "provenance argument on the Ticket create command. One "
                "conversation may issue many tickets. Issuance never "
                "transitions the conversation â€” opening a ticket and "
                "resolving a thread are separate decisions and conversation "
                "status belongs to communications.team_inbox. Replay is "
                "keyed on conversation, actor and title rather than the "
                "transport request id, so a double-submitted form replays "
                "instead of opening a second ticket."
            ),
            contract=_team_inbox_contract(
                service_name="communications.conversation_ticket_handoff",
                concerns=(
                    (
                        "conversation-to-ticket issuance eligibility",
                        OwnerRole.APPLICATION_COORDINATOR,
                    ),
                    (
                        "native conversation-to-ticket provenance",
                        OwnerRole.COMMAND_WRITER,
                    ),
                ),
                inputs=(
                    AuthorityInput(
                        name="canonical conversation state",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Active InboxConversation identity, status, "
                            "channel, resolved subscriber and primary "
                            "service team."
                        ),
                    ),
                    AuthorityInput(
                        name="typed issuance request",
                        owner="communications.conversation_ticket_handoff",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "ConversationTicketIssueCommand with explicit "
                            "actor, permission keys, title, reason and "
                            "derived idempotency key."
                        ),
                    ),
                    AuthorityInput(
                        name="ticket command result",
                        owner="support.ticket_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Ticket created by the canonical Ticket create "
                            "command, including number and status defaults."
                        ),
                    ),
                ),
                transaction_mode=TransactionMode.COORDINATOR_MANAGED,
                projections=("conversation-to-ticket provenance link",),
                design_refs=(
                    "docs/designs/TEAM_INBOX_ADMIN_UI_PORT.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_conversation_ticket_handoff.py",
                    "tests/architecture/test_conversation_ticket_handoff_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="communications.inbox_sla",
            module="app.services.inbox_sla",
            owns=(
                "Inbox SLA policy selection and clock state",
                "Inbox SLA transition evidence",
            ),
            depends_on=(
                "communications.team_inbox_threads",
                "operations.sla_escalation",
                "observability.audit_log",
                "events.dispatcher",
            ),
            notes="Native Inbox SLA state is distinct from retired CRM history; policy configuration is explicit and mapping-safe.",
            contract=_team_inbox_contract(
                service_name="communications.inbox_sla",
                concerns=(
                    (
                        "Inbox SLA policy selection and clock state",
                        OwnerRole.AUTHORITATIVE_RECORD,
                    ),
                    ("Inbox SLA transition evidence", OwnerRole.AUTHORITATIVE_RECORD),
                ),
                inputs=(
                    AuthorityInput(
                        name="Inbox conversation facts",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Inbox conversation and message rows",
                    ),
                    AuthorityInput(
                        name="Inbox SLA commands",
                        owner="communications.inbox_sla",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="validated policy and lifecycle commands",
                    ),
                ),
                transaction_mode=TransactionMode.OWNER_MANAGED,
                transaction_contract=TransactionContract(
                    mode=TransactionMode.OWNER_MANAGED,
                    boundary="Public policy and sweep commands enter execute_owner_command once; conversation lifecycle participants only flush in their caller's command.",
                    locking="Policy commands take one transaction-scoped PostgreSQL advisory lock before policy rows; sweeps lock eligible clocks with SKIP LOCKED in oldest-evaluation order.",
                    idempotency="Unique policy names reject repeated creates; unchanged activation is a no-op; clock/event-key uniqueness and persisted warning timestamps suppress repeated transition evidence.",
                    retries="Retry only after rollback. Clock sweeps revisit the least recently evaluated clocks; duplicate policy creation is a domain refusal, never a blind retry.",
                ),
                event_types=(
                    "inbox.sla.policy_changed.v1",
                    "inbox.sla.clock_changed.v1",
                ),
                domain_error_codes=(
                    "communications.inbox_sla.incomplete_policy",
                    "communications.inbox_sla.overlapping_rules",
                    "communications.inbox_sla.invalid_timezone",
                    "communications.inbox_sla.invalid_working_days",
                    "communications.inbox_sla.invalid_working_hours",
                    "communications.inbox_sla.invalid_target",
                    "communications.inbox_sla.invalid_warning",
                    "communications.inbox_sla.duplicate_policy",
                    "communications.inbox_sla.forbidden",
                ),
                design_refs=(
                    "docs/designs/INBOX_SLA.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/UI_INFORMATION_AND_ACTION_STANDARD.md",
                ),
                test_refs=(
                    "tests/test_inbox_sla.py",
                    "tests/architecture/test_inbox_sla_command_boundary.py",
                ),
            ),
        ),
    ),
    entrypoints=(
        "app.services.events.handlers.notification",
        "app.tasks.notifications",
        "app.api.me",
        "app.web.customer.routes",
        "app.web.admin.notifications",
        "app.web.admin.inbox",
        "app.services.team_inbox_*",
        "app.services.conversation_ticket_handoff",
        "app.web.admin.surveys",
        "app.web.public.surveys",
        "app.api.comms",
        "app.services.events.handlers.surveys",
    ),
    rule="Domain services request communication outcomes; channel choice, "
    "notification rows, and recipient read state stay inside "
    "communication services. Survey adapters delegate lifecycle, invitation "
    "and response writes to communications.surveys. Admin inbox mutation "
    "routes delegate to the committed team-inbox command boundary.",
    automation=AutomationDomainCapabilities(
        target_types=("automation.shared", "inbox.conversation"),
        triggers=(
            AutomationTriggerCapability(
                key="inbox.conversation.status_changed",
                label="Inbox conversation status changed",
                event_type="team_inbox.status_changed.v1",
                event_schema_version=1,
                entity_type="inbox.conversation",
                tenant_id_field="tenant_id",
                entity_id_field="conversation_id",
                fields=(
                    AutomationConditionField(
                        key="previous_status",
                        label="Previous status",
                        value_type=AutomationValueType.enum,
                        operators=(
                            AutomationOperator.equals,
                            AutomationOperator.not_equals,
                        ),
                        enum_values=("open", "pending", "snoozed", "resolved"),
                    ),
                    AutomationConditionField(
                        key="status",
                        label="New status",
                        value_type=AutomationValueType.enum,
                        operators=(
                            AutomationOperator.equals,
                            AutomationOperator.not_equals,
                        ),
                        enum_values=("open", "pending", "snoozed", "resolved"),
                    ),
                    AutomationConditionField(
                        key="channel",
                        label="Channel",
                        value_type=AutomationValueType.string,
                        operators=(
                            AutomationOperator.equals,
                            AutomationOperator.not_equals,
                            AutomationOperator.contains,
                        ),
                    ),
                    AutomationConditionField(
                        key="reason",
                        label="Change reason",
                        value_type=AutomationValueType.string,
                        operators=(
                            AutomationOperator.equals,
                            AutomationOperator.not_equals,
                        ),
                    ),
                ),
                author_permission="support:ticket:read",
                runtime_enabled=True,
            ),
        ),
        actions=(
            AutomationActionCapability(
                key="inbox.conversation.apply_label",
                label="Apply Inbox label",
                entity_type="inbox.conversation",
                command_owner="communications.team_inbox_commands",
                command_name="apply_conversation_label_from_automation",
                input_schema_version=1,
                inputs=(
                    AutomationActionInput(
                        key="label_id",
                        label="Label",
                        value_type=AutomationValueType.uuid,
                    ),
                ),
                author_permission="support:ticket:update",
                runtime_scope="support:ticket:update",
                idempotency="event, rule version, step, conversation, and label",
                runtime_enabled=True,
            ),
            AutomationActionCapability(
                key="inbox.conversation.set_priority",
                label="Set Inbox priority",
                entity_type="inbox.conversation",
                command_owner="communications.team_inbox_commands",
                command_name="set_conversation_priority_from_automation",
                input_schema_version=1,
                inputs=(
                    AutomationActionInput(
                        key="priority",
                        label="Priority (0-999)",
                        value_type=AutomationValueType.integer,
                    ),
                ),
                author_permission="support:ticket:update",
                runtime_scope="support:ticket:update",
                idempotency="automation run ledger and locked target priority",
                runtime_enabled=True,
            ),
            AutomationActionCapability(
                key="inbox.conversation.set_status",
                label="Set Inbox status",
                entity_type="inbox.conversation",
                command_owner="communications.team_inbox_commands",
                command_name="set_conversation_status_from_automation",
                input_schema_version=1,
                inputs=(
                    AutomationActionInput(
                        key="status",
                        label="Status",
                        value_type=AutomationValueType.enum,
                        enum_values=("open", "pending"),
                    ),
                ),
                author_permission="support:ticket:update",
                runtime_scope="support:ticket:update",
                idempotency="automation run ledger and locked target status",
                runtime_enabled=True,
            ),
            AutomationActionCapability(
                key="communications.send_notification",
                label="Send notification",
                entity_type="automation.shared",
                target_types=("*",),
                command_owner="communications.notification_service",
                command_name="queue_automation_notification",
                input_schema_version=1,
                inputs=(
                    AutomationActionInput(
                        key="channel",
                        label="Channel",
                        value_type=AutomationValueType.enum,
                        enum_values=("email", "in_app"),
                    ),
                    AutomationActionInput(
                        key="recipient",
                        label="Recipient",
                        value_type=AutomationValueType.string,
                    ),
                    AutomationActionInput(
                        key="subject",
                        label="Subject",
                        value_type=AutomationValueType.string,
                    ),
                    AutomationActionInput(
                        key="body",
                        label="Message body",
                        value_type=AutomationValueType.string,
                    ),
                    AutomationActionInput(
                        key="body_format",
                        label="Email body format",
                        value_type=AutomationValueType.enum,
                        required=False,
                        enum_values=("plain_text", "html"),
                    ),
                    AutomationActionInput(
                        key="target_url",
                        label="In-app target URL",
                        value_type=AutomationValueType.string,
                        required=False,
                    ),
                ),
                author_permission="notification:write",
                runtime_scope="one automation notification",
                idempotency="tenant/event/rule/version/step/recipient",
                runtime_enabled=True,
            ),
        ),
        catalog_items=(
            AutomationCatalogItem(
                key="inbox.conversation.status_notifications",
                label="Inbox status workflows",
                group="Inbox",
                state=AutomationCatalogState.available,
                explanation=(
                    "Status-change rules reuse the Inbox label and workflow owners "
                    "plus the shared notification action."
                ),
                trigger_keys=("inbox.conversation.status_changed",),
                action_keys=(
                    "inbox.conversation.apply_label",
                    "inbox.conversation.set_priority",
                    "inbox.conversation.set_status",
                    "communications.send_notification",
                ),
            ),
            AutomationCatalogItem(
                key="communications.event_notifications",
                label="Event-based customer notifications",
                group="Messaging",
                state=AutomationCatalogState.unavailable,
                explanation="Notifications are triggered by fixed application events today; configurable rule actions are not connected.",
            ),
            AutomationCatalogItem(
                key="communications.notification_delivery",
                label="Notification delivery queue",
                group="Messaging",
                state=AutomationCatalogState.unavailable,
                explanation="Delivery is managed by the notification service and cannot yet be configured as a rule.",
            ),
            AutomationCatalogItem(
                key="communications.zeptomail_reconciliation",
                label="ZeptoMail delivery reconciliation",
                group="Messaging",
                state=AutomationCatalogState.unavailable,
                explanation="This scheduled integration job has no Automation Center trigger or action yet.",
            ),
            AutomationCatalogItem(
                key="communications.campaign_processing",
                label="Campaign processing",
                group="Messaging",
                state=AutomationCatalogState.unavailable,
                explanation="Campaign processing is currently handled by its existing scheduled service.",
            ),
            AutomationCatalogItem(
                key="communications.operational_escalation_delivery",
                label="Operational escalation delivery",
                group="Messaging",
                state=AutomationCatalogState.unavailable,
                explanation="Escalation delivery is currently managed by its policy and delivery services.",
            ),
            AutomationCatalogItem(
                key="communications.outgoing_webhooks",
                label="Outgoing platform webhooks",
                group="Messaging",
                state=AutomationCatalogState.unavailable,
                explanation="Webhook delivery is governed by registered integrations, not configurable rule steps yet.",
            ),
            AutomationCatalogItem(
                key="communications.inbound_message_processing",
                label="Inbound message processing",
                group="Team Inbox",
                state=AutomationCatalogState.unavailable,
                explanation="Inbound messages use fixed identity, safety, and routing checks that are not rule steps yet.",
            ),
            AutomationCatalogItem(
                key="communications.fifo_queue_promotion",
                label="FIFO queue promotion",
                group="Team Inbox",
                state=AutomationCatalogState.unavailable,
                explanation="Queue promotion follows the current routing policy and is not configurable as a rule step.",
            ),
            AutomationCatalogItem(
                key="communications.queue_position_notification",
                label="Queue-position notification",
                group="Team Inbox",
                state=AutomationCatalogState.unavailable,
                explanation="Queue notices are produced by the queue owner and are not configurable rule actions yet.",
            ),
            AutomationCatalogItem(
                key="communications.scheduled_reply_release",
                label="Scheduled reply release",
                group="Team Inbox",
                state=AutomationCatalogState.unavailable,
                explanation="Scheduled replies are handled by the Inbox scheduler; no Center schedule trigger exists yet.",
            ),
            AutomationCatalogItem(
                key="communications.snooze_wakeup",
                label="Snooze wake-up",
                group="Team Inbox",
                state=AutomationCatalogState.unavailable,
                explanation="Snooze timing is owned by the Inbox lifecycle and is not a configurable rule step yet.",
            ),
            AutomationCatalogItem(
                key="communications.whatsapp_window_expiry",
                label="WhatsApp service-window expiry",
                group="Team Inbox",
                state=AutomationCatalogState.unavailable,
                explanation="The provider reply window is checked by existing message delivery safeguards.",
            ),
            AutomationCatalogItem(
                key="communications.ai_intake_processing",
                label="AI intake processing",
                group="Team Inbox",
                state=AutomationCatalogState.unavailable,
                explanation="AI ownership and hand-off checks are protected by the AI intake owner and are not configurable rule actions.",
            ),
            AutomationCatalogItem(
                key="communications.ai_intake_recovery",
                label="AI intake recovery",
                group="Team Inbox",
                state=AutomationCatalogState.unavailable,
                explanation="AI recovery is handled by its existing recovery worker and has no Center trigger yet.",
            ),
            AutomationCatalogItem(
                key="communications.failed_outbound_retry",
                label="Failed outbound message retry",
                group="Team Inbox",
                state=AutomationCatalogState.unavailable,
                explanation="Retry limits and exact-message safeguards are not exposed as configurable rule actions.",
            ),
            AutomationCatalogItem(
                key="communications.media_promotion",
                label="Media promotion",
                group="Team Inbox",
                state=AutomationCatalogState.unavailable,
                explanation="Media handling is performed by the existing upload and Inbox delivery services.",
            ),
            AutomationCatalogItem(
                key="communications.participant_backfill",
                label="Participant backfill",
                group="Team Inbox",
                state=AutomationCatalogState.unavailable,
                explanation="Participant repair is a maintenance action and is not available as a business rule step.",
            ),
            AutomationCatalogItem(
                key="communications.stale_conversation_resolution",
                label="Stale-conversation auto-resolution",
                group="Team Inbox",
                state=AutomationCatalogState.unavailable,
                explanation="The active policy is code-managed and does not yet expose a safe Center rule contract.",
            ),
            AutomationCatalogItem(
                key="communications.durable_timer_dispatcher",
                label="Durable timer dispatcher",
                group="Service levels",
                state=AutomationCatalogState.unavailable,
                explanation="Timer delivery is protected infrastructure; business timer rules are listed separately.",
            ),
            AutomationCatalogItem(
                key="communications.retired_stale_auto_resolution",
                label="Retired Team Inbox auto-resolution",
                group="Team Inbox",
                state=AutomationCatalogState.retired,
                explanation="This automation is retired. Developers must restore and review its code before it can become available.",
            ),
            AutomationCatalogItem(
                key="reports.ncc_weekly_report",
                label="NCC weekly report",
                group="Reports and exports",
                state=AutomationCatalogState.unavailable,
                explanation="The report delivery owner controls its local-time schedule and duplicate-send protection; the Center cannot reschedule it yet.",
            ),
        ),
    ),
    custom_fields=CustomFieldDomainCapabilities(
        targets=(
            CustomFieldTargetCapability(
                key="inbox.conversation",
                label="Inbox conversations",
                entity_id_type="uuid",
                read_permission="support:ticket:read",
                write_permission="support:ticket:update",
                detail_path_template="/admin/inbox?c={target_id}",
                maximum_active_fields=50,
            ),
        ),
    ),
)
