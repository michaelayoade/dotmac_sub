"""Canonical SOT declarations for the customer_context domain."""

from __future__ import annotations

from app.services.automation_contracts import (
    AutomationActionCapability,
    AutomationActionInput,
    AutomationConditionField,
    AutomationDomainCapabilities,
    AutomationOperator,
    AutomationScriptTargetCapability,
    AutomationTriggerCapability,
    AutomationValueType,
)
from app.services.custom_field_contracts import (
    CustomFieldDomainCapabilities,
    CustomFieldTargetCapability,
    LegacyCustomFieldSurface,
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

_CUSTOMER_STATUS_FIELD = AutomationConditionField(
    key="status",
    label="Account status",
    value_type=AutomationValueType.enum,
    operators=(AutomationOperator.equals, AutomationOperator.not_equals),
    enum_values=(
        "new",
        "active",
        "blocked",
        "suspended",
        "paused",
        "disabled",
        "canceled",
        "delinquent",
    ),
)

_CUSTOMER_PREVIOUS_STATUS_FIELD = AutomationConditionField(
    key="previous_status",
    label="Previous account status",
    value_type=AutomationValueType.enum,
    operators=(
        AutomationOperator.equals,
        AutomationOperator.not_equals,
        AutomationOperator.in_values,
        AutomationOperator.not_in_values,
    ),
    enum_values=(
        "new",
        "active",
        "blocked",
        "suspended",
        "paused",
        "disabled",
        "canceled",
        "delinquent",
    ),
)

_CUSTOMER_ACTION_FIELD = AutomationConditionField(
    key="action",
    label="Status action",
    value_type=AutomationValueType.enum,
    operators=(AutomationOperator.equals, AutomationOperator.not_equals),
    enum_values=("activate", "unsuspend", "suspend", "block", "disable"),
)


CUSTOMER_FIELD_IDENTITY_OWNER = "customer.field_identity"
CUSTOMER_FIELD_IDENTITY_CONCERN = (
    "current assignment approved field identity disclosure"
)
CUSTOMER_FIELD_IDENTITY_SERVICE = SOTService(
    name=CUSTOMER_FIELD_IDENTITY_OWNER,
    module="app.services.customer_field_identity",
    owns=(CUSTOMER_FIELD_IDENTITY_CONCERN,),
    depends_on=("operations.work_order_commands", "operations.field_identity"),
    notes="Subscriber-scoped card and private portrait queries revalidate current assignment generation and actual active SystemUser. Only explicitly selected active native vendor membership bound to an active SystemUser may supply crew identity; vendor ownership is never actual crew identity.",
    contract=ServiceContract(
        concerns=(
            ConcernContract(
                name=CUSTOMER_FIELD_IDENTITY_CONCERN,
                role=OwnerRole.RESOLVER,
                input_names=(
                    "current native customer assignment",
                    "reviewed field identity revision",
                ),
            ),
        ),
        authoritative_inputs=(
            AuthorityInput(
                name="current native customer assignment",
                owner="operations.work_order_commands",
                kind=AuthorityKind.AUTHORITATIVE_RECORD,
                source="Customer WorkOrder subscriber UUID, current_assignment typed query, queue generation and active TechnicianProfile.system_user_id or explicit assigned_vendor_user_id whose active unique FieldVendorUser/FieldVendor bridge links the active native Vendor and SystemUser.",
            ),
            AuthorityInput(
                name="reviewed field identity revision",
                owner="operations.field_identity",
                kind=AuthorityKind.AUTHORITATIVE_RECORD,
                source="approved_customer_card and approved_portrait for exact current reviewed revision of active SystemUser.",
            ),
        ),
        transaction=TransactionContract(
            mode=TransactionMode.READ_ONLY,
            boundary="Read-only customer query; adapters own session lifecycle. No business writes or commit.",
            locking="Unlocked candidate discovery followed by shared selected SystemUser, technician profile when applicable, and WorkOrder locks in that order. Refresh/recheck exact assignment and customer ownership after waiting; selected vendor membership/native vendor/bridge are then revalidated under their native locks without acquiring a new principal. Changed candidate or generation fails closed.",
            idempotency="Queries re-evaluate customer scope, current assignment generation and current approval on every request; no cached authority.",
            retries="Retry complete read on transient database errors; stale portrait generations and scope failures are refused.",
        ),
        errors=ErrorContract(
            domain_codes=(
                "customer.field_identity.not_found",
                "customer.field_identity.denied",
            ),
            mapping_owner="app.api.customer_field_identity",
            fail_closed_on=(
                "wrong subscriber",
                "missing generation",
                "unselected or invalid vendor crew",
                "inactive/ambiguous vendor membership or vendor bridge",
                "inactive actual person",
                "unapproved/revoked/replaced portrait",
                "changed assignment generation",
            ),
        ),
        migration=MigrationContract(
            state=AuthorityMigrationState.CUTOVER_READY,
            new_owner=CUSTOMER_FIELD_IDENTITY_OWNER,
            old_owner="No prior customer field identity disclosure",
            verification="Migration 674 plus focused customer technician and selected native vendor member reviewed-identity tests.",
            cutover_gate="Migrated PostgreSQL assignment and identity validation plus customer tests pass.",
            fallback_retirement="No vendor-owner portrait, neutral person UUID or public-avatar fallback. Migration 674 performs no inferred backfill; legacy vendor assignments disclose no attending person until explicit active member selection.",
        ),
        steward="customer operations",
        design_refs=("docs/designs/CUSTOMER_FIELD_IDENTITY.md",),
        test_refs=(
            "tests/test_customer_field_identity.py",
            "tests/test_vendor_attending_customer_identity.py",
            "tests/integration/test_vendor_attending_person_acceptance.py",
        ),
    ),
)

DOMAIN = DomainSOT(
    domain="customer_context",
    setting_domains=("subscriber",),
    services=(
        SOTService(
            name="customer.account_statement",
            module="app.services.customer_account_statement",
            owns=("customer account statement PDF projection",),
            depends_on=(
                "customer.accounts",
                "customer.branding",
                "customer.financial_position",
                "financial.ledger",
            ),
            notes="Customer-only branded document projection; canonical customer-facing identity is composed with financial facts, while pre-opening archive history is labelled unavailable and never affects balances.",
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="customer account statement PDF projection",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "canonical customer account",
                            "canonical customer-facing brand",
                            "canonical customer financial events",
                            "separate receivable and prepaid summaries",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="canonical customer account",
                        owner="customer.accounts",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Subscriber account ID and account number, scoped by the customer portal adapter.",
                    ),
                    AuthorityInput(
                        name="canonical customer-facing brand",
                        owner="customer.branding",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="Resolved organization, reseller, platform, or legacy legal identity, colors, contact details, and logo asset.",
                    ),
                    AuthorityInput(
                        name="canonical customer financial events",
                        owner="financial.ledger",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="customer_financial_ledger reviewed opening and native document events; archived mirror excluded.",
                    ),
                    AuthorityInput(
                        name="separate receivable and prepaid summaries",
                        owner="customer.financial_position",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="Currency-typed outstanding invoices and verified prepaid funding.",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary="Statement query and PDF rendering never write or commit; adapters own read session lifecycle.",
                    locking="No mutation locks.",
                    idempotency="The same committed facts and date window produce the same financial rows and balances.",
                    retries="Safe to repeat; unavailable funding remains unavailable.",
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "customer.account_statement.invalid_dates",
                        "customer.account_statement.account_not_found",
                    ),
                    mapping_owner="app.web.customer.routes",
                    fail_closed_on=("invalid dates", "missing account"),
                ),
                projections=(
                    ProjectionContract(
                        name="customer account statement PDF projection",
                        input_names=(
                            "canonical customer account",
                            "canonical customer-facing brand",
                            "canonical customer financial events",
                            "separate receivable and prepaid summaries",
                        ),
                        writer="customer.account_statement",
                        freshness="rebuilt from committed records for each request",
                        stale_behavior="Missing prepaid authority is labelled unavailable; archived history is never guessed.",
                        drift_signal="Statement identity disagrees with customer.branding, or rows and summaries disagree with canonical financial events and invoice/funding owners.",
                        rebuild_operation="Re-run read_customer_statement_document for the account and date window.",
                        repair_owner="customer.account_statement",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="customer.account_statement",
                    verification="Customer statement projection, scope, and PDF tests.",
                    fallback_retirement="No customer statement predecessor or archived-history fallback.",
                ),
                steward="finance operations",
                design_refs=(
                    "docs/designs/CUSTOMER_ACCOUNT_STATEMENT.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_customer_account_statement.py",
                    "tests/architecture/test_customer_statement_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="customer.account_statement_email",
            module="app.services.customer_account_statement_email",
            owns=("customer statement PDF email request",),
            depends_on=(
                "customer.account_statement",
                "customer.accounts",
                "customer.identity_scope",
                "communications.intents",
            ),
            notes="Only the signed-in principal's verified email receives the selected account's scoped PDF attachment; communication intents own delivery.",
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="customer statement PDF email request",
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=(
                            "canonical customer account",
                            "authenticated customer principal",
                            "customer email request",
                        ),
                        canonical_writer="customer.account_statement_email",
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="canonical customer account",
                        owner="customer.accounts",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Selected Subscriber billing account ID.",
                    ),
                    AuthorityInput(
                        name="authenticated customer principal",
                        owner="customer.identity_scope",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Authenticated portal Subscriber principal and current verified email address.",
                    ),
                    AuthorityInput(
                        name="customer email request",
                        owner="customer.account_statement_email",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Authenticated portal account, typed date window, and request UUID.",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.OWNER_MANAGED,
                    boundary="execute_owner_command commits the intent, audit, and event together.",
                    locking="Communication intent dedupe key serializes repeat requests; the current principal email is checked inside the owner command.",
                    idempotency="The same account, date window, and request UUID replays the existing intent without a second audit or event.",
                    retries="Retry the same typed command after a transient rollback.",
                ),
                errors=ErrorContract(
                    domain_codes=owner_command_boundary_error_codes(
                        "customer.account_statement_email"
                    )
                    + (
                        "customer.account_statement.account_not_found",
                        "customer.account_statement.email_unverified",
                        "customer.account_statement.email_unavailable",
                        "customer.account_statement.email_attachment_too_large",
                        "customer.account_statement.email_idempotency_conflict",
                    ),
                    mapping_owner="app.web.customer.routes",
                    fail_closed_on=(
                        "unverified address",
                        "suppressed delivery",
                        "ambiguous account",
                    ),
                ),
                events=EventContract(
                    event_types=("customer.account_statement.email_queued",),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility="Carries account and intent IDs only; PDF is resolved by the communication attachment owner.",
                    replay="Communication intent dedupe prevents a second send.",
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="customer.account_statement_email",
                    verification="Verified-address, scope, attachment, and replay tests.",
                    fallback_retirement="No text-only or arbitrary-recipient customer statement path.",
                ),
                steward="finance operations",
                design_refs=(
                    "docs/designs/CUSTOMER_ACCOUNT_STATEMENT.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_customer_account_statement.py",
                    "tests/architecture/test_customer_statement_boundary.py",
                ),
            ),
        ),
        CUSTOMER_FIELD_IDENTITY_SERVICE,
        SOTService(
            name="customer.legacy_address_display",
            module="app.services.customer_legacy_address_display",
            owns=("legacy inline customer address display",),
            depends_on=("customer.accounts",),
            notes=(
                "Pure, response-local display of retained inline address facts only "
                "when no canonical Address is available. It neither geocodes nor "
                "writes location facts; it does not register the whole customer "
                "detail presenter as a domain owner."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="legacy inline customer address display",
                        role=OwnerRole.RESOLVER,
                        input_names=("retained inline customer address facts",),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="retained inline customer address facts",
                        owner="customer.accounts",
                        kind=AuthorityKind.OBSERVATION,
                        source=(
                            "Immutable typed facts captured by the presenter from "
                            "the current Subscriber only when its canonical Address "
                            "list is empty; legacy metadata coordinates remain "
                            "unverified display evidence, never canonical location."
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.NOT_APPLICABLE,
                    boundary=(
                        "Pure typed query and immutable snapshot; no Session, "
                        "transaction completion, provider call or cache mutation."
                    ),
                    locking="None; consumes only supplied render-time facts.",
                    idempotency="Identical facts produce the same display snapshot.",
                    retries="No automatic retry or external operation.",
                ),
                errors=ErrorContract(
                    domain_codes=(),
                    mapping_owner="customer detail presenter",
                    fail_closed_on=(
                        "Missing or invalid coordinates cannot become a map pin.",
                        "Blank inline address text yields no fallback address.",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner=(
                        "web_customer_details read-time geocoding and Subscriber "
                        "metadata persistence"
                    ),
                    new_owner="customer.legacy_address_display",
                    verification=(
                        "Composed snapshot and render tests, exact writer ratchets, "
                        "and migrated PostgreSQL caller-transaction preservation."
                    ),
                    cutover_gate=(
                        "No location-fallback geocoding, metadata mutation, commit "
                        "or rollback; canonical Address precedence is unchanged. "
                        "Other legacy presenter error paths are not migrated."
                    ),
                    fallback_retirement=(
                        "Remove this display-only compatibility resolver after "
                        "evidenced inline-address backfill and reader cutover; this "
                        "slice does not backfill, repair geometry or move authority."
                    ),
                ),
                steward="customer operations",
                design_refs=("docs/designs/SUBSCRIBER_SERVICE_LOCATION_SOT.md",),
                test_refs=(
                    "tests/test_customer_legacy_address_display.py",
                    "tests/test_web_customer_details.py",
                    "tests/architecture/test_customer_detail_location_read_boundary.py",
                    "tests/integration/test_customer_detail_location_read_pg.py",
                ),
            ),
        ),
        SOTService(
            name="customer.account_deletion",
            module="app.services.customer_account_deletion",
            owns=("customer account hard deletion",),
            depends_on=(
                "customer.accounts",
                "auth.api_key_administration",
                "auth.credential_administration_mutation",
                "network.ip_assignment_lifecycle",
                "network.cpe_subscriber_retirement",
                "observability.audit_log",
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="customer account hard deletion",
                        role=OwnerRole.APPLICATION_COORDINATOR,
                        input_names=(
                            "authorized exact customer deletion",
                            "canonical customer and retained relationships",
                            "subscriber-bound API keys",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="authorized exact customer deletion",
                        owner="customer.account_deletion",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Typed UUID, trusted administrative AuditActor/context, explicit adapter policy and confirmed bulk eligibility expectations.",
                    ),
                    AuthorityInput(
                        name="canonical customer and retained relationships",
                        owner="customer.accounts",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Subscriber refreshed under its exact lock, existing subscription references, ORM cascades and database retention blockers; no linked financial or history ownership is migrated.",
                    ),
                    AuthorityInput(
                        name="subscriber-bound API keys",
                        owner="auth.api_key_administration",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Typed pre-parent key capture and lock outcome, fresh post-parent membership check and exact still-bound deletion participant.",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.COORDINATOR_MANAGED,
                    boundary="Exactly one execute_owner_command on a fresh per-item Session; auth/network/parent/canonical audit atomically commit or roll back.",
                    locking="Sorted captured ApiKey IDs NOWAIT before refreshed Subscriber NOWAIT; fresh nonlocking post-parent key query refuses uncaptured keys. Auth and network children NOWAIT; never acquire new key after parent.",
                    idempotency="Missing returns missing; repeats and bulk duplicates never count as another deletion. No durable replay claim.",
                    retries="Retry entire command on a new Session after rollback. Unknown commit outcome requires inspection.",
                ),
                errors=ErrorContract(
                    domain_codes=(
                        *owner_command_boundary_error_codes(
                            "customer.account_deletion"
                        ),
                        "customer.account_deletion.invalid_command",
                        "customer.account_deletion.invalid_participant",
                        "customer.account_deletion.blocked",
                        "customer.account_deletion.stale_impact",
                        "customer.account_deletion.busy",
                        "customer.account_deletion.unavailable",
                    ),
                    mapping_owner="customer HTTP/session adapters",
                    retryable_codes=("customer.account_deletion.busy",),
                    fail_closed_on=(
                        "linked financial, recovery or history records",
                        "unexplained concurrency",
                        "audit failure",
                    ),
                ),
                events=EventContract(
                    event_types=("customer.account.deleted",),
                    schema_version=1,
                    delivery_owner="observability.audit_log",
                    compatibility="Local canonical AuditEvent only: identifiers, policy and command correlation; no outbox or external event.",
                    replay="Audit evidence commits once with each actual deletion; no delivery side effect.",
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    new_owner="customer.account_deletion",
                    old_owner="web_customer_actions split commits and Subscribers/Accounts.delete",
                    verification="Focused fast owner guards and hosted migrated PostgreSQL deletion tests.",
                    cutover_gate="All administrative hard deletion adapters use one fresh Session per item.",
                    fallback_retirement="Legacy parent deletion and network helper removed; exact typed auth/network participants are flush-only.",
                ),
                steward="customer operations and platform security",
                design_refs=("docs/designs/CUSTOMER_ACCOUNT_DELETION.md",),
                test_refs=(
                    "tests/test_customer_account_deletion.py",
                    "tests/integration/test_customer_hard_delete_characterization_pg.py",
                    "tests/integration/test_customer_account_deletion_pg.py",
                ),
            ),
        ),
        SOTService(
            name="customer.period_purchase_finance_review",
            module="app.services.web_billing_period_reviews",
            owns=("period purchase Finance review projection",),
            depends_on=(
                "financial.prepaid_period_purchases",
                "financial.outage_compensation",
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="period purchase Finance review projection",
                        role=OwnerRole.RESOLVER,
                        input_names=("purchase and outage review facts",),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="purchase and outage review facts",
                        owner="financial.prepaid_period_purchases",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Typed purchase recovery previews, held receipts and outage approval previews from their financial owners.",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary="Read-only bounded Finance projection.",
                    locking="Commands revalidate under their account locks.",
                    idempotency="Same owner facts project the same actions.",
                    retries="Refresh after every command or stale preview.",
                ),
                errors=ErrorContract(
                    domain_codes=(),
                    mapping_owner="Finance route adapters",
                    fail_closed_on=("incomplete owner evidence",),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="customer.period_purchase_finance_review",
                    verification="Typed Finance projection and permission tests.",
                    cutover_gate="Finance views call owner queries only.",
                    fallback_retirement="Templates and routes do not decide payment or grant eligibility.",
                ),
                steward="billing and finance operations",
                design_refs=(
                    "docs/designs/PREPAID_PERIOD_PURCHASE_AND_OUTAGE_COMPENSATION.md",
                ),
                test_refs=("tests/test_period_purchase_completion.py",),
            ),
        ),
        SOTService(
            name="customer.avatar",
            module="app.services.avatar",
            owns=("subscriber avatar selection and durable metadata",),
            depends_on=("customer.accounts",),
            notes=(
                "Subscriber.avatar_url selects one public StoredFile. The storage "
                "participant writes S3 before SQL and stages metadata without commit; "
                "legacy static URLs remain readable until independently verified migration."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="subscriber avatar selection and durable metadata",
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=(
                            "typed avatar command",
                            "canonical subscriber account",
                        ),
                        canonical_writer="customer.avatar",
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="typed avatar command",
                        owner="customer.avatar",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="authenticated subscriber upload or removal request",
                    ),
                    AuthorityInput(
                        name="canonical subscriber account",
                        owner="customer.accounts",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="locked Subscriber row and selected avatar URL",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.OWNER_MANAGED,
                    boundary=(
                        "execute_owner_command commits Subscriber selection and "
                        "StoredFile metadata atomically; S3 upload precedes SQL."
                    ),
                    locking="Subscriber row is selected FOR UPDATE before selection changes.",
                    idempotency=(
                        "Object keys are content-addressed; deletion is metadata-only. "
                        "A retry may create another StoredFile row but selects one URL."
                    ),
                    retries="Retry the entire owner command after a rolled-back failure.",
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "customer.avatar.invalid_file",
                        "customer.avatar.stale_legacy_url",
                        "customer.avatar.subscriber_missing",
                        *owner_command_boundary_error_codes("customer.avatar"),
                    ),
                    mapping_owner="authenticated avatar API adapter",
                    fail_closed_on=(
                        "missing subscriber",
                        "invalid image",
                        "missing object",
                    ),
                ),
                events=EventContract(
                    event_types=("subscriber.updated",),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "The existing subscriber.updated envelope names only the "
                        "subscriber and avatar_url in updated_fields."
                    ),
                    replay=(
                        "The owner command stages a pending event in the same "
                        "transaction; the durable dispatcher replays delivery."
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.CUTOVER_READY,
                    old_owner="local static avatar writer",
                    new_owner="customer.avatar",
                    verification=(
                        "tests/test_avatar_services.py and "
                        "tests/test_avatar_migration_tools.py"
                    ),
                    cutover_gate=(
                        "digest-bound dry-run inventory, guarded backfill, and "
                        "per-object verification in docs/storage_s3.md"
                    ),
                    fallback_retirement="remove static compatibility only after all old URLs are migrated",
                ),
                steward="customer operations",
                design_refs=("docs/storage_s3.md", "docs/SOT_RELATIONSHIP_MAP.md"),
                test_refs=(
                    "tests/test_avatar_services.py",
                    "tests/test_avatar_migration_tools.py",
                    "tests/architecture/test_avatar_storage_boundary.py",
                    "tests/architecture/test_avatar_ingress_contract.py",
                ),
            ),
        ),
        SOTService(
            name="customer.accounts",
            module="app.services.subscriber",
            owns=(
                "Subscriber account creation",
                "transaction-neutral Subscriber account initialization",
                "Reseller record creation",
                "transaction-neutral Reseller record initialization",
            ),
            depends_on=(
                "access.subscription_lifecycle",
                "events.dispatcher",
            ),
            notes=(
                "Cross-domain coordinators may prepare an account through "
                "this owner, but new/cut-over callers must not construct "
                "Subscriber or Reseller rows or decide account lifecycle "
                "state themselves. "
                "Existing direct writers remain shrink-only migration debt."
            ),
        ),
        SOTService(
            name="customer.dashboard_overview",
            module="app.services.subscriber",
            owns=(
                "active subscriber dashboard projection",
                "customer onboarding attention projection",
            ),
            depends_on=(
                "customer.accounts",
                "access.subscription_lifecycle",
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="active subscriber dashboard projection",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "canonical customer account state",
                            "canonical subscription lifecycle state",
                        ),
                    ),
                    ConcernContract(
                        name="customer onboarding attention projection",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "canonical customer account state",
                            "dashboard onboarding aging window",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="canonical customer account state",
                        owner="customer.accounts",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Subscriber lifecycle status, visibility, active flag, and "
                            "creation time"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical subscription lifecycle state",
                        owner="access.subscription_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Subscriber Subscription rows and canonical active status",
                    ),
                    AuthorityInput(
                        name="dashboard onboarding aging window",
                        owner="customer.dashboard_overview",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "Typed OnboardingAttentionQuery observation time and "
                            "72-hour default waiting threshold"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary=(
                        "Typed dashboard queries read canonical customer and subscription "
                        "rows without mutation or transaction completion."
                    ),
                    locking="No locks; the projection is a point-in-time read.",
                    idempotency=(
                        "The same canonical rows, observation time, and aging window "
                        "produce the same counts."
                    ),
                    retries=(
                        "The dashboard adapter may retry the whole read after a transient "
                        "database failure."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(),
                    mapping_owner="admin dashboard adapter",
                    fail_closed_on=(
                        "unavailable canonical customer projection inputs",
                    ),
                ),
                projections=(
                    ProjectionContract(
                        name="active subscriber dashboard projection",
                        input_names=(
                            "canonical customer account state",
                            "canonical subscription lifecycle state",
                        ),
                        writer="customer.dashboard_overview",
                        freshness=(
                            "Computed from canonical rows and refreshed by the dashboard "
                            "KPI partial every 180 seconds."
                        ),
                        stale_behavior=(
                            "Retain the last successful dashboard snapshot; do not count "
                            "blocked, suspended, canceled, or subscription-less accounts."
                        ),
                        drift_signal=(
                            "Subscriber dashboard tests compare the projection against "
                            "account and subscription lifecycle fixtures."
                        ),
                        rebuild_operation=(
                            "Re-run Subscribers.get_dashboard_stats from canonical "
                            "Subscriber and Subscription rows."
                        ),
                        repair_owner="customer.dashboard_overview",
                    ),
                    ProjectionContract(
                        name="customer onboarding attention projection",
                        input_names=(
                            "canonical customer account state",
                            "dashboard onboarding aging window",
                        ),
                        writer="customer.dashboard_overview",
                        freshness=(
                            "Computed at query time and refreshed by the dashboard "
                            "attention partial every 60 seconds."
                        ),
                        stale_behavior=(
                            "Retain the last successful snapshot; never replace an "
                            "unavailable query with a zero count."
                        ),
                        drift_signal=(
                            "Onboarding projection tests compare the count with visible "
                            "new accounts older than the typed aging boundary."
                        ),
                        rebuild_operation=(
                            "Re-run onboarding_attention_summary from canonical Subscriber "
                            "rows for the requested observation time and aging window."
                        ),
                        repair_owner="customer.dashboard_overview",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="customer.dashboard_overview",
                    verification=(
                        "Dashboard subscriber and onboarding attention projection tests"
                    ),
                    cutover_gate=(
                        "Dashboard adapters consume only typed subscriber projection results"
                    ),
                    fallback_retirement=(
                        "No template or adapter re-derives active or aged onboarding counts"
                    ),
                ),
                steward="customer operations",
                design_refs=(
                    "docs/FRONTEND_SPEC.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_subscriber_splynx_soft_delete.py",
                    "tests/test_admin_attention.py",
                ),
            ),
        ),
        SOTService(
            name="customer.connection_types",
            module="app.services.customer_connection_types",
            owns=(
                "customer connection type definition lifecycle",
                "customer connection type assignment eligibility",
            ),
            depends_on=(
                "auth.permission_gate",
                "customer.accounts",
                "events.dispatcher",
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="customer connection type definition lifecycle",
                        role=OwnerRole.AUTHORITATIVE_RECORD,
                        input_names=("authorized connection type command",),
                        canonical_writer="customer.connection_types",
                    ),
                    ConcernContract(
                        name="customer connection type assignment eligibility",
                        role=OwnerRole.POLICY,
                        input_names=(
                            "configured customer connection types",
                            "requested customer connection type assignment",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="authorized connection type command",
                        owner="auth.permission_gate",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "typed SaveConnectionTypeCommand or "
                            "DisableConnectionTypeCommand authorized for "
                            "system:settings:write"
                        ),
                    ),
                    AuthorityInput(
                        name="configured customer connection types",
                        owner="customer.connection_types",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "customer_connection_types rows written only by this owner"
                        ),
                    ),
                    AuthorityInput(
                        name="requested customer connection type assignment",
                        owner="customer.accounts",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "explicit connection-type code submitted through a typed "
                            "Subscriber create or update contract"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.OWNER_MANAGED,
                    boundary=(
                        "one public connection-type definition command owns one "
                        "atomic transaction; assignment validation is read-only"
                    ),
                    locking=(
                        "updates and disables lock the selected definition; database "
                        "uniqueness arbitrates concurrent names and stable codes"
                    ),
                    idempotency=(
                        "disable replays preserve inactive state; immutable codes keep "
                        "existing customer assignments stable"
                    ),
                    retries=(
                        "retry the complete definition command after transient database "
                        "failure with the same business intent"
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        *owner_command_boundary_error_codes(
                            "customer.connection_types"
                        ),
                        "customer.connection_types.invalid_type",
                        "customer.connection_types.type_not_found",
                        "customer.connection_types.duplicate_type",
                        "customer.connection_types.unknown_type",
                        "customer.connection_types.inactive_type",
                    ),
                    mapping_owner="admin customer connection types web adapter",
                    fail_closed_on=(
                        "unknown or inactive new assignment",
                        "missing definition",
                        "duplicate name or stable code",
                    ),
                ),
                events=EventContract(
                    event_types=("customer.connection_type_changed",),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "additive payload changes only within schema version 1"
                    ),
                    replay="durable event-store delivery replays by event identity",
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    new_owner="customer.connection_types",
                    old_owner="hard-coded CustomerConnectionType enum",
                    verification=(
                        "managed-definition, customer-form, and regional-report tests"
                    ),
                    cutover_gate=(
                        "all customer assignments resolve through configured definitions"
                    ),
                    fallback_retirement=(
                        "customer forms and reports contain no hard-coded type choices"
                    ),
                ),
                steward="customer operations",
                design_refs=(
                    "docs/designs/CUSTOMER_CONNECTION_TYPES.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/UI_INFORMATION_AND_ACTION_STANDARD.md",
                ),
                test_refs=(
                    "tests/test_customer_connection_types.py",
                    "tests/test_web_regional_reports.py",
                ),
            ),
        ),
        SOTService(
            name="customer.search",
            module="app.services.customer_search",
            owns=("bounded active customer search and customer identity selection",),
            depends_on=("customer.accounts",),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="bounded active customer search and customer identity selection",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "typed customer search query",
                            "selected canonical customer identities",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="typed customer search query",
                        owner="customer.search",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "validated CustomerSearchQuery provided by an authorized adapter"
                        ),
                    ),
                    AuthorityInput(
                        name="selected canonical customer identities",
                        owner="customer.accounts",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="active Subscriber identities resolved by customer.search",
                    ),
                    AuthorityInput(
                        name="canonical customer accounts",
                        owner="customer.accounts",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="active Subscriber identity and account labels",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary=(
                        "Search and identity resolution read canonical customer rows; "
                        "they do not change customer state or commit writes."
                    ),
                    locking="Read projections acquire no mutation locks.",
                    idempotency=(
                        "The same normalized query and account snapshot produce the "
                        "same bounded customer matches."
                    ),
                    retries="Read-only search and identity resolution are safe to retry.",
                ),
                errors=ErrorContract(
                    domain_codes=(),
                    mapping_owner="customer search adapters",
                    fail_closed_on=("selected active customer no longer exists",),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="customer.search",
                    verification=(
                        "customer search service and Automation Center customer-scope checks"
                    ),
                    cutover_gate=(
                        "customer pickers resolve canonical active Subscriber identities"
                    ),
                    fallback_retirement=(
                        "no picker may infer customer identity from display labels"
                    ),
                ),
                steward="customer operations",
                design_refs=(
                    "docs/designs/AUTOMATION_CENTER_SOT.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_customer_search_services.py",
                    "tests/architecture/test_customer_search_performance.py",
                ),
            ),
        ),
        SOTService(
            name="customer.canonical_profile_patch",
            module="app.services.customer_canonical_profile_patch",
            owns=("typed transaction-neutral canonical Customer profile patches",),
            depends_on=(
                "customer.accounts",
                "events.dispatcher",
            ),
            notes=(
                "Registered coordinators use this participant to update an existing "
                "Subscriber and its service address. It cannot create a Customer, "
                "and it flushes without committing or rolling back."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name=(
                            "typed transaction-neutral canonical Customer profile patches"
                        ),
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=(
                            "typed canonical Customer profile patch",
                            "locked canonical Customer account",
                        ),
                        canonical_writer="customer.canonical_profile_patch",
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="typed canonical Customer profile patch",
                        owner="customer.canonical_profile_patch",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "explicit submitted field set, typed values, source, "
                            "and actor identifier from a registered coordinator"
                        ),
                    ),
                    AuthorityInput(
                        name="locked canonical Customer account",
                        owner="customer.accounts",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "existing Subscriber and primary service Address selected "
                            "FOR UPDATE"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.PARTICIPANT,
                    boundary=(
                        "Runs inside the calling owner's transaction, updates only "
                        "explicit fields, stages subscriber.updated, flushes, and "
                        "never commits or rolls back."
                    ),
                    locking=(
                        "The existing Subscriber and service Address are selected "
                        "FOR UPDATE before mutation. Canonical uniqueness constraints "
                        "arbitrate concurrent writes."
                    ),
                    idempotency=(
                        "Reapplying the same explicit values produces the same "
                        "canonical profile; the coordinator owns command replay."
                    ),
                    retries=(
                        "Retry only through the calling owner with the same command "
                        "context after a rolled-back transient failure."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "customer.accounts.customer_not_found",
                        "customer.accounts.invalid_email",
                        "customer.accounts.invalid_name",
                        "customer.accounts.verified_nin_locked",
                    ),
                    mapping_owner="the registered calling coordinator",
                    fail_closed_on=(
                        "missing Customer",
                        "invalid Customer profile data",
                        "attempted replacement of a verified NIN",
                    ),
                ),
                events=EventContract(
                    event_types=("subscriber.updated",),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "The event contains only Subscriber ID, explicit changed-field "
                        "names, and decision source; profile values remain canonical."
                    ),
                    replay=(
                        "The calling owner prevents duplicate command replay; an "
                        "entire rolled-back transaction leaves no outbox event."
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="customer.canonical_profile_patch",
                    verification=(
                        "Inbox completion tests assert canonical Subscriber and "
                        "service Address persistence through this participant."
                    ),
                ),
                steward="customer operations",
                design_refs=(
                    "docs/designs/INBOX_CUSTOMER_COMPLETION_GATE.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_inbox_customer_completion.py",
                    "tests/architecture/test_inbox_customer_completion_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="customer.account_visibility",
            module="app.services.customer_account_visibility",
            owns=("legacy imported Subscriber deletion classification",),
            depends_on=(
                "customer.accounts",
                "access.subscription_lifecycle",
            ),
            notes=(
                "An explicit retained splynx_deleted value is authoritative for "
                "legacy import deletion classification. The canceled/inactive "
                "historical-status compatibility inference runs only when that "
                "value is absent or unrecognized; historical Splynx status never "
                "overrides canonical current lifecycle state."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name=("legacy imported Subscriber deletion classification"),
                        role=OwnerRole.POLICY,
                        input_names=(
                            "canonical Subscriber account record",
                            "canonical Subscriber lifecycle projection",
                            "retained Splynx deletion observation",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="canonical Subscriber account record",
                        owner="customer.accounts",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "canonical Subscriber identity and retained legacy "
                            "system provenance"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical Subscriber lifecycle projection",
                        owner="access.subscription_lifecycle",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "Subscriber status and active flag projected from "
                            "canonical subscription lifecycle state"
                        ),
                    ),
                    AuthorityInput(
                        name="retained Splynx deletion observation",
                        owner="external:splynx_import",
                        kind=AuthorityKind.EXTERNAL_OBSERVATION,
                        source=(
                            "splynx_deleted and historical splynx_status values "
                            "retained in Subscriber metadata at migration"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary=(
                        "Callers own the session; object and SQL classifiers read "
                        "committed Subscriber facts without mutation or transaction "
                        "completion."
                    ),
                    locking=(
                        "No read locks are required because the classifier does not "
                        "write lifecycle or provenance state."
                    ),
                    idempotency=(
                        "The same account, lifecycle, and retained import evidence "
                        "produce the same deletion classification."
                    ),
                    retries="Read-only classification is safe to retry.",
                ),
                errors=ErrorContract(
                    domain_codes=(),
                    mapping_owner=(
                        "customer list, reporting, and subscriber query adapters"
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner=(
                        "inline legacy Splynx deletion inference in customer list "
                        "and reporting callers"
                    ),
                    new_owner="customer.account_visibility",
                    verification=(
                        "Object/SQL classifier parity and customer-list visibility "
                        "regression tests"
                    ),
                    cutover_gate=(
                        "All imported-customer visibility consumers use the shared "
                        "classifier and explicit false evidence wins"
                    ),
                    fallback_retirement=(
                        "Only absent or unrecognized deletion observations retain "
                        "the compatibility inference until those imports are "
                        "adjudicated or backfilled"
                    ),
                ),
                steward="customer operations",
                design_refs=(
                    "docs/designs/SPLYNX_RETIREMENT.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/UI_INFORMATION_AND_ACTION_STANDARD.md",
                ),
                test_refs=(
                    "tests/test_subscriber_splynx_soft_delete.py",
                    "tests/test_web_customer_lists.py",
                ),
            ),
        ),
        SOTService(
            name="customer.crm_subscriber_provisioning",
            module="app.services.crm_subscriber_provisioning",
            owns=("authenticated CRM Subscriber provisioning coordination",),
            depends_on=(
                "customer.accounts",
                "observability.audit_log",
                "events.dispatcher",
            ),
            notes=(
                "A separately authenticated CRM command may request one "
                "canonical Subscriber account. The verified CRM customer "
                "webhook remains observation-only and cannot invoke this owner."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name=("authenticated CRM Subscriber provisioning coordination"),
                        role=OwnerRole.APPLICATION_COORDINATOR,
                        input_names=(
                            "authenticated CRM provisioning command evidence",
                            "retained exact CRM Subscriber provenance",
                            "canonical Subscriber account state",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name=("authenticated CRM provisioning command evidence"),
                        owner="customer.crm_subscriber_provisioning",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "scoped CRM API key, typed customer payload, stable "
                            "Idempotency-Key, actor, command, and correlation "
                            "evidence"
                        ),
                    ),
                    AuthorityInput(
                        name="retained exact CRM Subscriber provenance",
                        owner="customer.crm_subscriber_provisioning",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "allowlisted crm_person_id, crm_sales_order_id, and "
                            "crm_quote_id retained on the canonical Subscriber"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical Subscriber account state",
                        owner="customer.accounts",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "locked existing Subscriber or transaction-neutral "
                            "canonical account initialization"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.COORDINATOR_MANAGED,
                    boundary=(
                        "The command enters execute_owner_command once on a "
                        "transaction-free API session. Exact-provenance reuse or "
                        "canonical account initialization, idempotency evidence, "
                        "audit, and subscriber.created commit or roll back together."
                    ),
                    locking=(
                        "A transaction-scoped advisory lock serializes the exact "
                        "idempotency key; the reservation and any matched Subscriber "
                        "are selected FOR UPDATE. Unique scope/key evidence and "
                        "canonical account constraints arbitrate concurrent winners."
                    ),
                    idempotency=(
                        "A mandatory caller key is fingerprinted against every "
                        "material command field. Exact replay returns the original "
                        "Subscriber; changed evidence fails closed."
                    ),
                    retries=(
                        "CRM may retry transient transport or database failures with "
                        "the same key and payload. Identity ambiguity, changed "
                        "evidence, and canonical conflicts require review."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        ("customer.crm_subscriber_provisioning.invalid_command"),
                        (
                            "customer.crm_subscriber_provisioning."
                            "missing_idempotency_key"
                        ),
                        ("customer.crm_subscriber_provisioning.idempotency_conflict"),
                        ("customer.crm_subscriber_provisioning.ambiguous_identity"),
                        ("customer.crm_subscriber_provisioning.identity_conflict"),
                        (
                            "customer.crm_subscriber_provisioning."
                            "invalid_command_context"
                        ),
                        (
                            "customer.crm_subscriber_provisioning."
                            "command_contract_violation"
                        ),
                        ("customer.crm_subscriber_provisioning.nested_owner_command"),
                        (
                            "customer.crm_subscriber_provisioning."
                            "active_caller_transaction"
                        ),
                        (
                            "customer.crm_subscriber_provisioning."
                            "nested_transaction_completion"
                        ),
                    ),
                    mapping_owner="app.api.crm adapter",
                    fail_closed_on=(
                        "missing or changed idempotency evidence",
                        "ambiguous retained CRM provenance",
                        "conflicting canonical customer state",
                        "active caller transaction or manifest mismatch",
                    ),
                ),
                events=EventContract(
                    event_types=("subscriber.created",),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "The existing PII-free subscriber.created schema remains "
                        "authoritative; CRM command evidence is retained in audit "
                        "and idempotency records."
                    ),
                    replay=(
                        "Command replay returns the reserved Subscriber without "
                        "emitting another event or audit record."
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.CUTOVER_READY,
                    old_owner=(
                        "CRM treating the observation-only customer.accepted "
                        "webhook as an account-creation command"
                    ),
                    new_owner="customer.crm_subscriber_provisioning",
                    verification=(
                        "Focused command, API, idempotency, concurrency, audit, "
                        "event, and observation-boundary tests."
                    ),
                    cutover_gate=(
                        "Dotmac CRM calls only the authenticated command endpoint "
                        "for creation and retains the returned canonical identity."
                    ),
                    fallback_retirement=(
                        "CRM no longer interprets an observation consequence as a "
                        "customer-creation result."
                    ),
                ),
                steward="customer operations",
                design_refs=(
                    "docs/PARTY_CUSTOMER_LIFECYCLE.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/CODING_STANDARD.md",
                ),
                test_refs=(
                    "tests/test_crm_subscriber_provisioning.py",
                    "tests/test_crm_api.py",
                    "tests/architecture/test_crm_customer_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="customer.billing_approval",
            module="app.services.account_billing_approval",
            owns=(
                "atomic account billing-approval and lifecycle transition",
                "account billing-approval drift reconciliation",
            ),
            depends_on=(
                "customer.accounts",
                "access.subscription_lifecycle",
                "financial.subscription_billing_treatments",
                "financial.customer_chargeability",
                "events.dispatcher",
                "observability.audit_log",
            ),
            notes=(
                "Subscriber.billing_enabled is an activation-admission fact, "
                "not an independent runtime switch. Revocation disables "
                "non-terminal service through access.subscription_lifecycle; "
                "re-approval restores only a disable created by this owner. "
                "Explicit billing treatments own account-specific complimentary "
                "or sponsored service. Canonical chargeability recognizes a "
                "genuinely free zero-priced catalog product without treating "
                "missing pricing as free."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name=(
                            "atomic account billing-approval and lifecycle transition"
                        ),
                        role=OwnerRole.APPLICATION_COORDINATOR,
                        input_names=(
                            "account billing-approval command evidence",
                            "canonical account billing-approval fact",
                            "canonical account lifecycle state",
                            "canonical subscription lifecycle state",
                        ),
                    ),
                    ConcernContract(
                        name="account billing-approval drift reconciliation",
                        role=OwnerRole.APPLICATION_COORDINATOR,
                        input_names=(
                            "account billing-approval command evidence",
                            "canonical account billing-approval fact",
                            "canonical account lifecycle state",
                            "canonical subscription lifecycle state",
                            "effective subscription billing treatment",
                            "canonical customer chargeability",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="account billing-approval command evidence",
                        owner="customer.billing_approval",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "typed approval, actor, scope, reason, command, "
                            "correlation, and idempotency context"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical account billing-approval fact",
                        owner="customer.billing_approval",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="locked Subscriber.billing_enabled",
                    ),
                    AuthorityInput(
                        name="canonical account lifecycle state",
                        owner="access.subscription_lifecycle",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "locked Subscriber lifecycle override and derived "
                            "account status"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical subscription lifecycle state",
                        owner="access.subscription_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="locked Subscription.status rows",
                    ),
                    AuthorityInput(
                        name="effective subscription billing treatment",
                        owner="financial.subscription_billing_treatments",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "effective, evidence-bound complimentary or sponsored "
                            "billing-treatment decision"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical customer chargeability",
                        owner="financial.customer_chargeability",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "current service scope, effective treatments, and "
                            "explicit catalog recurring-price evidence"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.COORDINATOR_MANAGED,
                    boundary=(
                        "Each approval change or per-account repair enters "
                        "execute_owner_command once; the approval fact, account "
                        "and subscription transitions, audit, and event evidence "
                        "commit or roll back together."
                    ),
                    locking=(
                        "The Subscriber locks first, followed by its Subscription "
                        "rows in stable UUID order; lifecycle participants reuse "
                        "those locks."
                    ),
                    idempotency=(
                        "An already aligned approval and lifecycle state returns "
                        "unchanged; a billing-owned disable carries an explicit "
                        "source so only its matching re-approval can restore it."
                    ),
                    retries=(
                        "Adapters retry transient transaction failures with the "
                        "same command evidence. Missing accounts, invalid scope, "
                        "and unrelated lifecycle disables fail closed."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "customer.billing_approval.active_caller_transaction",
                        "customer.billing_approval.command_contract_violation",
                        "customer.billing_approval.invalid_command_context",
                        "customer.billing_approval.nested_owner_command",
                        "customer.billing_approval.nested_transaction_completion",
                        "customer.billing_approval.account_not_found",
                        "customer.billing_approval.invalid_scope",
                        "customer.billing_approval.invalid_reason",
                    ),
                    mapping_owner="subscriber API, admin web, and task adapters",
                    fail_closed_on=(
                        "missing account",
                        "missing billing-approval scope or reason",
                        "active unapproved service without an effective treatment",
                        "unrelated administrative lifecycle disable",
                    ),
                ),
                events=EventContract(
                    event_types=("subscriber.billing_approval_changed",),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "Additive payload fields only within schema version 1."
                    ),
                    replay=(
                        "Replay consumes the committed approval and lifecycle "
                        "outcome; it never re-decides or rewrites source state."
                    ),
                ),
                projections=(
                    ProjectionContract(
                        name="account billing-approval alignment",
                        input_names=(
                            "canonical account billing-approval fact",
                            "canonical subscription lifecycle state",
                            "effective subscription billing treatment",
                            "canonical customer chargeability",
                        ),
                        writer="customer.billing_approval",
                        freshness="No scheduled reconciliation; residual cases are reviewed manually.",
                        stale_behavior=(
                            "An unapproved active service is fail-safe drift: an "
                            "effective treatment or genuinely free catalog evidence "
                            "repairs redundant approval to true; missing or "
                            "contradictory pricing remains review-only."
                        ),
                        drift_signal=(
                            "Subscriber.billing_enabled=false joined to a current "
                            "Subscription, including billing-owned disabled rows."
                        ),
                        rebuild_operation=(
                            "reconcile_account_billing_approval, operator-invoked per "
                            "account"
                        ),
                        repair_owner="customer.billing_approval",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner=(
                        "generic Subscriber updates, customer profile forms, and "
                        "bulk actions writing billing_enabled independently"
                    ),
                    new_owner="customer.billing_approval",
                    verification=(
                        "Owner command, activation guard, adapter, reconciliation, "
                        "scheduler permanence, and architecture tests."
                    ),
                    cutover_gate=(
                        "No active account can be excluded from billing without an "
                        "effective treatment or a disabled lifecycle state."
                    ),
                    fallback_retirement=(
                        "Raw update writers and active/unapproved runtime fallback "
                        "are removed."
                    ),
                ),
                steward="customer and billing operations",
                design_refs=(
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/FINANCIAL_ACCESS_ENFORCEMENT.md",
                    "docs/adr/0003-permanent-customer-financial-lifecycle.md",
                ),
                test_refs=(
                    "tests/test_account_billing_approval.py",
                    "tests/architecture/test_account_billing_approval_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="customer.identity_scope",
            module="app.services.customer_context",
            owns=(
                "portal/customer principal resolution",
                "allowed account/subscriber scope",
                "customer ownership checks",
            ),
        ),
        SOTService(
            name="customer.reseller_account_list",
            module="app.services.reseller_portal",
            owns=("reseller-scoped customer account list projection",),
            depends_on=(
                "customer.accounts",
                "customer.account_visibility",
                "customer.identity_scope",
                "access.subscription_lifecycle",
                "financial.invoices",
                "financial.payments",
                "ui.status_presentation",
            ),
            notes=(
                "The default reseller cohort excludes disabled and canceled "
                "accounts. An exact canceled filter exposes retained, non-legacy-"
                "deleted accounts as read-only list rows; it does not widen detail, "
                "impersonation, lifecycle-action, dashboard, revenue, or overdue "
                "scope."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="reseller-scoped customer account list projection",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "typed reseller account list query",
                            "canonical reseller account scope",
                            "canonical account lifecycle state",
                            "legacy imported deletion classification",
                            "canonical account invoice facts",
                            "canonical account payment facts",
                            "account status semantic presentation",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="typed reseller account list query",
                        owner="customer.reseller_account_list",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "immutable ResellerAccountListQuery constructed by "
                            "reseller web or API adapters"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical reseller account scope",
                        owner="customer.identity_scope",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="canonical Subscriber.reseller_id ownership",
                    ),
                    AuthorityInput(
                        name="canonical account lifecycle state",
                        owner="access.subscription_lifecycle",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="canonical Subscriber lifecycle status projection",
                    ),
                    AuthorityInput(
                        name="legacy imported deletion classification",
                        owner="customer.account_visibility",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "retained Splynx deletion evidence resolved by the "
                            "canonical visibility policy"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical account invoice facts",
                        owner="financial.invoices",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="active invoice balances and open-invoice counts",
                    ),
                    AuthorityInput(
                        name="canonical account payment facts",
                        owner="financial.payments",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="successful payment timestamps",
                    ),
                    AuthorityInput(
                        name="account status semantic presentation",
                        owner="ui.status_presentation",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="typed account status label, tone, and icon",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary=(
                        "Reseller web and API adapters own the session; list and "
                        "count read committed account, invoice, and payment facts "
                        "without writes or transaction completion."
                    ),
                    locking="No mutation locks are acquired for the list projection.",
                    idempotency=(
                        "The same typed filter and committed evidence produce the "
                        "same ordered page and matching count."
                    ),
                    retries="Transient database reads may be retried.",
                ),
                errors=ErrorContract(
                    domain_codes=(),
                    mapping_owner="reseller web and API adapters",
                    fail_closed_on=(
                        "missing or foreign reseller ownership",
                        "legacy imported deletion evidence",
                        "unknown account-list status filter",
                    ),
                ),
                projections=(
                    ProjectionContract(
                        name="reseller-scoped customer account list projection",
                        input_names=(
                            "typed reseller account list query",
                            "canonical reseller account scope",
                            "canonical account lifecycle state",
                            "legacy imported deletion classification",
                            "canonical account invoice facts",
                            "canonical account payment facts",
                            "account status semantic presentation",
                        ),
                        writer="customer.reseller_account_list",
                        freshness="rebuilt from committed source evidence on every query",
                        stale_behavior=(
                            "database failures remain visible; the query never widens "
                            "scope or falls back to an unscoped account list"
                        ),
                        drift_signal=(
                            "a default list contains canceled or disabled rows, an "
                            "exact canceled list contains foreign or legacy-deleted "
                            "rows, or canceled rows expose an action"
                        ),
                        rebuild_operation=(
                            "query_reseller_account_list recomputes the typed page "
                            "and matching count"
                        ),
                        repair_owner="customer.reseller_account_list",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner=(
                        "shared non-deleted account helper that made the canceled "
                        "filter permanently empty"
                    ),
                    new_owner="customer.reseller_account_list",
                    verification=(
                        "focused list, count, pagination, reseller-scope, legacy-"
                        "deletion, and read-only UI tests"
                    ),
                    cutover_gate=(
                        "Only the exact canceled list filter admits retained canceled "
                        "accounts, and every admitted row is read-only."
                    ),
                    fallback_retirement=(
                        "No reseller adapter bypasses the typed filter or reuses the "
                        "canceled cohort for detail, action, billing, or KPI reads."
                    ),
                ),
                steward="customer operations",
                design_refs=(
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/UI_INFORMATION_AND_ACTION_STANDARD.md",
                    "docs/USER_GUIDE.md",
                ),
                test_refs=(
                    "tests/test_reseller_soft_delete.py",
                    "tests/test_reseller_portal_contracts.py",
                    "tests/test_api_reseller_self_scoped.py",
                ),
            ),
        ),
        SOTService(
            name="customer.profile_commands",
            module="app.services.web_customer_actions",
            owns=(
                "admin customer profile edits",
                "person-to-business customer conversion",
                "approved legacy Subscriber name corrections",
                "governed NCC DOB/gender profile cleanup writes",
            ),
            depends_on=("customer.identity_scope",),
            notes=(
                "Business conversion is an explicit command. Generic "
                "person edits and form category controls must not change "
                "the customer account type. Approved legacy Subscriber "
                "name corrections remain here until explicit Party cutover. "
                "Customer portal profile writes are owned by "
                "customer.portal_profile_commands. "
                "AI-collected DOB/gender candidates are validated and saved "
                "only through this owner after direct residential-customer "
                "eligibility is rechecked."
            ),
        ),
        SOTService(
            name="customer.portal_profile_commands",
            module="app.services.customer_portal_profile_commands",
            owns=(
                "customer minimum age policy",
                "customer portal profile update",
            ),
            depends_on=(
                "control.settings_spec",
                "auth.email_verification",
                "customer.accounts",
                "customer.identity_scope",
                "events.dispatcher",
                "observability.audit_log",
                "gis.spatial_sync",
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="customer minimum age policy",
                        role=OwnerRole.POLICY,
                        input_names=("minimum customer age setting",),
                    ),
                    ConcernContract(
                        name="customer portal profile update",
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=(
                            "typed authenticated customer profile command",
                            "locked canonical Subscriber account",
                            "minimum customer age setting",
                        ),
                        canonical_writer="customer.portal_profile_commands",
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="minimum customer age setting",
                        owner="control.settings_spec",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "database-authoritative subscriber setting "
                            "customer_minimum_age_years"
                        ),
                    ),
                    AuthorityInput(
                        name="typed authenticated customer profile command",
                        owner="customer.portal_profile_commands",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "validated portal form values, authenticated subscriber "
                            "scope, actor, and command correlation context"
                        ),
                    ),
                    AuthorityInput(
                        name="locked canonical Subscriber account",
                        owner="customer.accounts",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Subscriber row selected FOR UPDATE",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.OWNER_MANAGED,
                    boundary=(
                        "execute_owner_command commits profile, identity index, "
                        "event, audit and verification intent evidence atomically; geocoding is a "
                        "best-effort spatial consequence."
                    ),
                    locking="The target Subscriber is selected FOR UPDATE before validation and mutation.",
                    idempotency=(
                        "Applying the same typed profile values converges to the "
                        "same Subscriber state; verification is staged in the "
                        "same transaction only on email change."
                    ),
                    retries="Retry the complete owner command after rollback using the same command context.",
                ),
                errors=ErrorContract(
                    domain_codes=(
                        *owner_command_boundary_error_codes(
                            "customer.portal_profile_commands"
                        ),
                        "customer.portal_profile_commands.invalid_scope",
                        "customer.portal_profile_commands.invalid_country",
                        "customer.portal_profile_commands.invalid_region",
                        "customer.portal_profile_commands.invalid_lga",
                        "customer.portal_profile_commands.invalid_profile",
                        "customer.portal_profile_commands.invalid_age_policy",
                        "customer.portal_profile_commands.invalid_date_of_birth",
                        "customer.portal_profile_commands.minimum_age_not_met",
                        "customer.portal_profile_commands.subscriber_not_found",
                        "customer.portal_profile_commands.invalid_biodata",
                    ),
                    mapping_owner="customer portal profile route",
                    fail_closed_on=(
                        "subscriber outside authenticated scope",
                        "unknown country code",
                        "invalid Nigerian state or FCT/LGA pairing",
                        "invalid or unavailable minimum customer age policy",
                        "future or underage date of birth",
                        "invalid profile or required biodata",
                    ),
                ),
                events=EventContract(
                    event_types=("subscriber.updated",),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "The event names the Subscriber, changed field names, "
                        "and command correlation IDs without profile values."
                    ),
                    replay=(
                        "The event is staged in the owner transaction and is "
                        "replayed through the durable dispatcher after commit."
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner="customer.profile_commands (web_customer_actions.update_customer_profile)",
                    new_owner="customer.portal_profile_commands",
                    verification=(
                        "tests/test_customer_profile_location.py and "
                        "tests/test_customer_portal_gaps.py and the legacy-writer absence guard"
                    ),
                    cutover_gate="The profile POST route calls the typed owner directly.",
                    fallback_retirement=(
                        "The unused compatibility profile writer and orphaned command/outcome conversion types are removed. Product adapters and migrated tests call the canonical typed owner with explicit actual actor provenance on a fresh session."
                    ),
                ),
                steward="customer operations",
                design_refs=(
                    "docs/designs/SUBSCRIBER_SERVICE_LOCATION_SOT.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/UI_INFORMATION_AND_ACTION_STANDARD.md",
                ),
                test_refs=(
                    "tests/test_customer_profile_location.py",
                    "tests/test_customer_portal_profile_age_policy.py",
                    "tests/test_customer_portal_gaps.py",
                ),
            ),
        ),
        SOTService(
            name="customer.name_remediation",
            module="app.services.crm_customer_name_repair",
            owns=(
                "July 20 CRM name remediation manifest execution",
                "PII-free CRM name repair manifest generation",
            ),
            depends_on=("customer.profile_commands",),
            notes=(
                "Historical repair is dry-run-first and applies only through "
                "the profile-command owner after exact digest confirmation."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="July 20 CRM name remediation manifest execution",
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=(
                            "CRM identity-change audit evidence",
                            "legacy Subscriber name state",
                        ),
                        canonical_writer="customer.name_remediation",
                    ),
                    ConcernContract(
                        name="PII-free CRM name repair manifest generation",
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=(
                            "CRM identity-change audit evidence",
                            "legacy Subscriber name state",
                        ),
                        canonical_writer="customer.name_remediation",
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="CRM identity-change audit evidence",
                        owner="observability.audit_log",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="immutable CRM customer identity update audit events",
                    ),
                    AuthorityInput(
                        name="legacy Subscriber name state",
                        owner="customer.accounts",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="locked Party-unbound Subscriber name columns",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.OWNER_MANAGED,
                    boundary=(
                        "The reviewed manifest is revalidated and its selected "
                        "Subscriber corrections commit atomically."
                    ),
                    locking="Selected Subscriber rows are locked before revalidation.",
                    idempotency=(
                        "The manifest digest marks an exact successfully applied "
                        "remediation replay."
                    ),
                    retries=(
                        "Stale, invalid, or Party-bound rows fail closed and may be "
                        "replanned from immutable evidence."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        *owner_command_boundary_error_codes(
                            "customer.name_remediation"
                        ),
                        "customer.name_remediation.invalid_manifest",
                        "customer.name_remediation.party_bound",
                        "customer.name_remediation.stale_manifest",
                    ),
                    mapping_owner="CRM remediation operations adapters",
                ),
                events=EventContract(
                    event_types=("subscriber.updated",),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "Existing subscriber update consumers receive the established "
                        "subscriber.updated event shape."
                    ),
                    replay=(
                        "The persisted manifest digest makes an exact replay a no-op."
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    new_owner="customer.name_remediation",
                    old_owner="ad-hoc CRM customer name repair scripts",
                    verification=(
                        "Plan, exact replay, Party-bound rejection, and drift "
                        "rollback tests verify the remediation boundary."
                    ),
                    cutover_gate=(
                        "Only an operator-confirmed digest may apply a generated plan."
                    ),
                    fallback_retirement=(
                        "Generic CRM webhooks observe rejected names and do not repair "
                        "Subscriber records."
                    ),
                ),
                steward="customer operations",
                design_refs=("docs/PARTY_CUSTOMER_LIFECYCLE.md",),
                test_refs=("tests/test_crm_customer_name_repair.py",),
            ),
        ),
        SOTService(
            name="customer.name_repairs",
            module="app.services.customer_name_repairs",
            owns=("evidence-bound legacy Subscriber name repair",),
            depends_on=(
                "customer.accounts",
                "party.registry",
                "observability.audit_log",
                "events.dispatcher",
            ),
            notes=(
                "This temporary repair owner corrects only legacy, Party-unbound "
                "Subscriber names from exact immutable incident audit evidence. "
                "Party-bound identities fail closed to party.registry."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="evidence-bound legacy Subscriber name repair",
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=(
                            "approved customer-name repair manifest",
                            "canonical legacy Subscriber name state",
                            "immutable CRM overwrite audit evidence",
                            "canonical Party identity binding",
                        ),
                        canonical_writer="customer.name_repairs",
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="approved customer-name repair manifest",
                        owner="customer.name_repairs",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "typed expected/replacement names, exact source audit "
                            "UUIDs, manifest digest, actor, reason, and named target"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical legacy Subscriber name state",
                        owner="customer.accounts",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="locked Party-unbound Subscriber name columns",
                    ),
                    AuthorityInput(
                        name="immutable CRM overwrite audit evidence",
                        owner="observability.audit_log",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=("crm_customer_identity_update old/new field evidence"),
                    ),
                    AuthorityInput(
                        name="canonical Party identity binding",
                        owner="party.registry",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Subscriber.party_id cutover boundary",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.OWNER_MANAGED,
                    boundary=(
                        "repair_customer_names enters execute_owner_command once; "
                        "name writes, identity-index rebuilds, audits, and events "
                        "commit or roll back together"
                    ),
                    locking=(
                        "All manifest Subscriber rows lock in stable UUID order; "
                        "current names are rechecked after locking."
                    ),
                    idempotency=(
                        "The SHA-256 manifest digest is the unique completed-batch "
                        "audit identity."
                    ),
                    retries=(
                        "An identical completed digest returns already_applied; "
                        "stale, missing, ambiguous, or Party-bound input fails closed."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "customer.name_repairs.active_caller_transaction",
                        "customer.name_repairs.command_contract_violation",
                        "customer.name_repairs.invalid_command_context",
                        "customer.name_repairs.nested_owner_command",
                        "customer.name_repairs.nested_transaction_completion",
                        "customer.name_repairs.invalid_manifest",
                        "customer.name_repairs.invalid_replacement",
                        "customer.name_repairs.missing_evidence",
                        "customer.name_repairs.invalid_evidence",
                        "customer.name_repairs.missing_subscriber",
                        "customer.name_repairs.party_bound",
                        "customer.name_repairs.stale_manifest",
                    ),
                    mapping_owner=("scripts.one_off.restore_crm_placeholder_identity"),
                    fail_closed_on=(
                        "missing or mismatched immutable audit evidence",
                        "stale current Subscriber name",
                        "Party-bound Subscriber identity",
                        "invalid or repeated repair manifest entry",
                    ),
                ),
                events=EventContract(
                    event_types=("subscriber.updated",),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "Existing subscriber.updated consumers receive an additive "
                        "changed_fields and remediation-reason payload."
                    ),
                    replay=(
                        "The completed manifest digest suppresses duplicate mutation "
                        "and event staging."
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner=(
                        "direct one-off CLI writes and web_customer_actions repair helper"
                    ),
                    new_owner="customer.name_repairs",
                    verification=(
                        "Owner-command, stale-manifest, immutable-evidence, Party-bound, "
                        "idempotency, audit, event, and architecture tests."
                    ),
                    cutover_gate=(
                        "The incident CLI constructs the typed command on a clean "
                        "session and never writes or commits directly."
                    ),
                    fallback_retirement=(
                        "No script, route, webhook, or generic profile helper writes "
                        "the repair outside customer.name_repairs."
                    ),
                ),
                steward="customer operations",
                design_refs=(
                    "docs/PARTY_CUSTOMER_LIFECYCLE.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/adr/0002-owner-command-transaction-boundary.md",
                ),
                test_refs=(
                    "tests/test_restore_crm_placeholder_identity.py",
                    "tests/architecture/test_crm_customer_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="customer.network_context",
            module="app.services.customer_network_context",
            owns=(
                "customer network footprint",
                "ONT/CPE/IP/session summary",
            ),
            depends_on=("customer.identity_scope", "network.access_path"),
        ),
        SOTService(
            name="customer.financial_position",
            module="app.services.customer_financial_position",
            implementation_modules=(
                "app.services.customer_financial_ledger",
                "app.services.customer_financial_event_page",
            ),
            owns=(
                "distinct invoice-receivable and prepaid-funding summaries",
                "customer-visible financial position",
                "bounded cohort financial projections",
                "currency-typed complete billing headline projection",
                "bounded customer financial event page",
            ),
            depends_on=(
                "financial.credit_notes",
                "financial.invoices",
                "financial.ledger",
                "financial.payments",
                "financial.prepaid_funding_reconstruction",
            ),
            notes=(
                "A structurally evidenced PaymentSettlement owns the net "
                "customer value credited by a payment; the gross gateway "
                "charge and provider fee remain cash/accounting evidence and "
                "cannot inflate prepaid funding. Historical payments without "
                "settlement evidence retain their explicit gross-minus-refund "
                "fallback until reviewed reconciliation. "
                "Purchase-reserved unallocated receipts remain cash evidence but "
                "are excluded from spendable prepaid funding until their exact "
                "purchase application or confirmed refund resolves them. "
                "Paid prepaid subscription invoices are non-AR documents but "
                "become exact customer-position service debits only when fully "
                "paid and backed by exact active settlement applications. "
                "When final paid status crosses a reviewed opening boundary, "
                "settlement applications recorded through that boundary are "
                "already absorbed by the opening and are excluded from the "
                "post-opening consumption debit. "
                "An exact direct-renewal adjustment and entitlement for the same "
                "account, subscription, period, amount, and currency takes "
                "precedence so a later documentary invoice cannot debit twice. "
                "After customer-subledger authority activates, the immutable "
                "finance-approved subledger opening becomes the verifier's temporal "
                "baseline. Pre-opening facts retain their reviewed meaning; only "
                "facts crossing the opening instant use current native semantics."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name=(
                            "distinct invoice-receivable and prepaid-funding summaries"
                        ),
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "reviewed prepaid reconstruction position",
                            "canonical payment and refund documents",
                            "canonical collectible invoice documents",
                            "canonical paid prepaid consumption documents",
                            "canonical renewal debit evidence",
                            "canonical credit and adjustment evidence",
                        ),
                    ),
                    ConcernContract(
                        name="customer-visible financial position",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "reviewed prepaid reconstruction position",
                            "canonical payment and refund documents",
                            "canonical collectible invoice documents",
                            "canonical paid prepaid consumption documents",
                            "canonical renewal debit evidence",
                            "canonical credit and adjustment evidence",
                        ),
                    ),
                    ConcernContract(
                        name="bounded cohort financial projections",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "reviewed prepaid reconstruction position",
                            "canonical payment and refund documents",
                            "canonical collectible invoice documents",
                            "canonical paid prepaid consumption documents",
                            "canonical renewal debit evidence",
                            "canonical credit and adjustment evidence",
                        ),
                    ),
                    ConcernContract(
                        name="currency-typed complete billing headline projection",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "canonical payment and refund documents",
                            "canonical collectible invoice documents",
                            "canonical paid prepaid consumption documents",
                            "canonical credit and adjustment evidence",
                        ),
                    ),
                    ConcernContract(
                        name="bounded customer financial event page",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "reviewed prepaid reconstruction position",
                            "canonical payment and refund documents",
                            "canonical collectible invoice documents",
                            "canonical paid prepaid consumption documents",
                            "canonical renewal debit evidence",
                            "canonical credit and adjustment evidence",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="reviewed prepaid reconstruction position",
                        owner="financial.prepaid_funding_reconstruction",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "verified_prepaid_funding_balances: active currency-bound "
                            "PrepaidFundingBaseline before subledger activation, then "
                            "the immutable approved CustomerSubledgerOpeningPosition "
                            "plus canonical facts crossing its occurred_at boundary"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical payment and refund documents",
                        owner="financial.payments",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "active succeeded or refunded Payment plus exact "
                            "PaymentSettlement net customer value and currency when "
                            "present, paid time, refund amount, and exact allocation "
                            "evidence; unreconciled historical payments retain the "
                            "gross Payment amount fallback"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical collectible invoice documents",
                        owner="financial.invoices",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "active non-proforma collectible Invoice lifecycle, total, "
                            "currency, issue time, and reviewed closure evidence"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical paid prepaid consumption documents",
                        owner="financial.invoices",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "active fully paid positive Invoice with an active exact "
                            "prepaid Subscription line whose total is fully backed by "
                            "active PaymentAllocation and/or CreditNoteApplication "
                            "evidence, application record times relative to any "
                            "reviewed opening, plus paid time, period, total, and "
                            "currency"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical renewal debit evidence",
                        owner="financial.ledger",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "unreversed prepaid_service_renewal AccountAdjustment and "
                            "its exact active debit-backed ServiceEntitlement"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical credit and adjustment evidence",
                        owner="financial.ledger",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "active customer-position ledger adjustments plus "
                            "financial.credit_notes document evidence"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary=(
                        "Callers own the session. Scalar and bounded cohort queries "
                        "rebuild the signed position from committed canonical evidence "
                        "without writes or transaction completion."
                    ),
                    locking=(
                        "No read locks. State-changing financial owners lock their "
                        "canonical rows and re-resolve this projection before writing."
                    ),
                    idempotency=(
                        "The same opening position, time bound, currency, and committed "
                        "financial evidence produce the same signed result."
                    ),
                    retries=(
                        "Transient reads may be retried; malformed, ambiguous, or "
                        "missing authority remains a deterministic fail-closed result."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=("customer.financial_position.invalid_page",),
                    mapping_owner=(
                        "billing, access, reporting, portal, and reconciliation adapters"
                    ),
                    fail_closed_on=(
                        "missing reviewed prepaid authority for a pre-cutover account",
                        "cross-currency automation input",
                        "prepaid invoice without an exact subscription line or complete "
                        "active settlement applications",
                    ),
                ),
                projections=(
                    ProjectionContract(
                        name="customer-visible financial position",
                        input_names=(
                            "reviewed prepaid reconstruction position",
                            "canonical payment and refund documents",
                            "canonical collectible invoice documents",
                            "canonical paid prepaid consumption documents",
                            "canonical renewal debit evidence",
                            "canonical credit and adjustment evidence",
                        ),
                        writer="customer.financial_position",
                        freshness="rebuilt from committed source evidence on every query",
                        stale_behavior=(
                            "missing authority and ambiguous currency fail closed; paid "
                            "prepaid consumption is never left as reusable funding"
                        ),
                        drift_signal=(
                            "scalar, bounded-cohort or paged financial results differ, or a paid prepaid "
                            "invoice total remains in spendable funding without an exact "
                            "direct-renewal precedence match, or a pre-opening settlement "
                            "application is debited again after the opening"
                        ),
                        rebuild_operation=(
                            "list_customer_financial_events and "
                            "customer_financial_balances_by_currency recompute the view; "
                            "customer_financial_event_page.page rebuilds bounded rows and "
                            "full currency totals from the same native cohorts"
                        ),
                        repair_owner="customer.financial_position",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner=(
                        "collectible-AR-only native balance projection that counted a "
                        "gross payment but omitted its paid prepaid invoice consumption"
                    ),
                    new_owner="customer.financial_position",
                    verification=(
                        "Scalar/bulk parity, reviewed-baseline, paid prepaid invoice, "
                        "direct-renewal precedence, settlement-net provider-fee, "
                        "refund, legacy fallback, and architecture tests."
                    ),
                    cutover_gate=(
                        "Every prepaid balance display and enforcement reader consumes "
                        "the rebuilt customer.financial_position projection."
                    ),
                    fallback_retirement=(
                        "No UI, enforcement path, or repair script subtracts invoice "
                        "applications locally or edits a stored customer balance."
                    ),
                ),
                steward="finance operations",
                design_refs=(
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/FINANCIAL_ACCESS_ENFORCEMENT.md",
                    "docs/designs/CUSTOMER_FINANCIAL_EVENT_PAGING.md",
                ),
                test_refs=(
                    "tests/test_customer_financial_ledger.py",
                    "tests/test_customer_financial_page.py",
                    "tests/architecture/test_customer_financial_page_boundary.py",
                    "tests/architecture/test_prepaid_funding_reconstruction_ownership.py",
                ),
            ),
        ),
        SOTService(
            name="customer.account_status_actions",
            module="app.services.account_status_commands",
            owns=(
                "administrative account-status impact preview",
                "administrative account-bound idempotent status confirmation",
            ),
            depends_on=(
                "customer.accounts",
                "customer.identity_scope",
                "access.subscription_lifecycle",
                "events.dispatcher",
            ),
            notes=(
                "Generic identity and contact edits cannot carry lifecycle state. "
                "Administrative account overrides require a reviewed, stale-safe "
                "confirmation. Unsuspend reverses only same-source administrative "
                "suspension consequences; disabled services and unrelated locks "
                "remain independently authoritative."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="administrative account-status impact preview",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "authenticated administrative status context",
                            "canonical account and subscription lifecycle state",
                            "account-status action protocol",
                        ),
                    ),
                    ConcernContract(
                        name=(
                            "administrative account-bound idempotent status "
                            "confirmation"
                        ),
                        role=OwnerRole.APPLICATION_COORDINATOR,
                        input_names=(
                            "authenticated administrative status context",
                            "canonical account and subscription lifecycle state",
                            "signed account-status preview evidence",
                            "account-bound status idempotency evidence",
                            "account-status action protocol",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="authenticated administrative status context",
                        owner="customer.identity_scope",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "authenticated actor, lifecycle write scope, reason, "
                            "command, correlation, and idempotency identifiers"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical account and subscription lifecycle state",
                        owner="access.subscription_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "locked Subscriber lifecycle override and every locked "
                            "Subscription identity, status, and active EnforcementLock "
                            "for the account"
                        ),
                    ),
                    AuthorityInput(
                        name="signed account-status preview evidence",
                        owner="customer.account_status_actions",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "SHA-256 fingerprint over account, billing approval, "
                            "override provenance, subscription, lock, target, "
                            "preservation, blocker, and projected status"
                        ),
                    ),
                    AuthorityInput(
                        name="account-bound status idempotency evidence",
                        owner="customer.account_status_actions",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "locked IdempotencyKey scope, key, account binding, and "
                            "persisted result reference"
                        ),
                    ),
                    AuthorityInput(
                        name="account-status action protocol",
                        owner="customer.account_status_actions",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "typed activate, unsuspend, suspend, block, or disable "
                            "action; unsuspend is provenance-scoped and never aliases "
                            "broad activation"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.COORDINATOR_MANAGED,
                    boundary=(
                        "A confirmed command enters execute_owner_command once on a "
                        "clean session, stages lifecycle, audit, event, and replay "
                        "evidence, then commits the complete decision once."
                    ),
                    locking=(
                        "The Subscriber, all account Subscription identities, active "
                        "EnforcementLock rows, and existing idempotency evidence are "
                        "selected FOR UPDATE in stable identity order before the "
                        "preview is rechecked."
                    ),
                    idempotency=(
                        "Action scope, caller key, and account identity replay the "
                        "stored outcome without reapplying the lifecycle transition."
                    ),
                    retries=(
                        "Completed commands replay; a concurrent unique-key conflict "
                        "rolls back the whole command and is safe to retry."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "customer.account_status_actions.account_not_found",
                        "customer.account_status_actions.invalid_idempotency_key",
                        "customer.account_status_actions.idempotency_account_mismatch",
                        "customer.account_status_actions.idempotency_conflict",
                        "customer.account_status_actions.invalid_replay_evidence",
                        "customer.account_status_actions.command_scope_mismatch",
                        "customer.account_status_actions.invalid_reason",
                        "customer.account_status_actions.invalid_preview_fingerprint",
                        "customer.account_status_actions.stale_preview",
                        "customer.account_status_actions.action_not_allowed",
                        "customer.account_status_actions.billing_approval_required",
                        "customer.account_status_actions.invalid_command_context",
                        "customer.account_status_actions.command_contract_violation",
                        "customer.account_status_actions.nested_owner_command",
                        "customer.account_status_actions.active_caller_transaction",
                        "customer.account_status_actions.nested_transaction_completion",
                    ),
                    mapping_owner=("app.api.subscribers and app.web.admin.customers"),
                    retryable_codes=(
                        "customer.account_status_actions.idempotency_conflict",
                    ),
                    fail_closed_on=(
                        "missing actor, reason, preview, or idempotency evidence",
                        "stale account or subscription lifecycle state",
                        "billing-unapproved activation",
                        "cross-account idempotency reuse",
                    ),
                ),
                events=EventContract(
                    event_types=(
                        "subscriber.updated",
                        "customer.account.status_changed",
                    ),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "The event retains subscriber identity and adds typed account-"
                        "status command, prior/current status, override, reason, and "
                        "preview evidence."
                    ),
                    replay=(
                        "The outbox replays delivery; command idempotency prevents "
                        "duplicate authoritative lifecycle mutation."
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner=(
                        "generic SubscriberUpdate and admin customer forms that "
                        "created or cleared account lifecycle overrides"
                    ),
                    new_owner="customer.account_status_actions",
                    verification=(
                        "Generic edit rejection, read-only form, preview, stale "
                        "confirmation, lock, replay, audit, and architecture tests."
                    ),
                    cutover_gate=(
                        "All post-creation administrative status changes use the "
                        "dedicated preview and confirmation owner."
                    ),
                    fallback_retirement=(
                        "Subscriber.update ignores no lifecycle fields and contains "
                        "no override writer; adapters cannot submit status or is_active."
                    ),
                ),
                steward="customer operations",
                design_refs=(
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/UI_INFORMATION_AND_ACTION_STANDARD.md",
                ),
                test_refs=(
                    "tests/test_account_status_commands.py",
                    "tests/test_web_customer_details.py",
                    "tests/architecture/test_generic_lifecycle_edit_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="customer.reseller_ticket_projection",
            module="app.services.reseller_ticket_projection",
            owns=("reseller-scoped native support ticket count and list projection",),
            depends_on=(
                "customer.identity_scope",
                "support.ticket_lifecycle",
                "ui.status_presentation",
            ),
            notes=(
                "Dashboard and account-ticket reads enforce reseller ownership "
                "and project native Support records without a retired CRM fallback."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name=(
                            "reseller-scoped native support ticket count and list "
                            "projection"
                        ),
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "canonical reseller account scope",
                            "canonical native support ticket facts",
                            "support-ticket semantic presentation",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="canonical reseller account scope",
                        owner="customer.identity_scope",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "canonical Reseller ownership of active Subscriber "
                            "accounts, checked for every requested account"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical native support ticket facts",
                        owner="support.ticket_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "committed native Ticket identity, subscriber scope, "
                            "lifecycle status, priority, title, and timestamps"
                        ),
                    ),
                    AuthorityInput(
                        name="support-ticket semantic presentation",
                        owner="ui.status_presentation",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "typed support-ticket status label, semantic tone, "
                            "and icon projection"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary=(
                        "Reseller web and API adapters own the session; this query "
                        "reads committed ownership and Ticket evidence without writes "
                        "or transaction completion."
                    ),
                    locking=(
                        "No read locks. Each requested account is admitted only after "
                        "canonical reseller ownership is resolved."
                    ),
                    idempotency=(
                        "The same reseller scope and committed Ticket evidence produce "
                        "the same count and ordered summaries."
                    ),
                    retries=(
                        "Transient database reads may be retried; missing or foreign "
                        "account scope deterministically produces no ticket rows."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(),
                    mapping_owner="reseller web and API adapters",
                    fail_closed_on=(
                        "missing or foreign reseller account ownership",
                        "unknown support-ticket status presentation",
                    ),
                ),
                projections=(
                    ProjectionContract(
                        name=(
                            "reseller-scoped native support ticket count and list "
                            "projection"
                        ),
                        input_names=(
                            "canonical reseller account scope",
                            "canonical native support ticket facts",
                            "support-ticket semantic presentation",
                        ),
                        writer="customer.reseller_ticket_projection",
                        freshness="rebuilt from committed source evidence on every query",
                        stale_behavior=(
                            "foreign scope returns no rows; database failures remain "
                            "visible and never fall back to retired CRM data"
                        ),
                        drift_signal=(
                            "reseller output contains a Ticket outside canonical "
                            "account ownership or any reseller path queries "
                            "crm.ticket_observation.v1"
                        ),
                        rebuild_operation=(
                            "native_open_ticket_count and "
                            "native_account_ticket_summaries recompute the view"
                        ),
                        repair_owner="customer.reseller_ticket_projection",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner=(
                        "retired crm.ticket_observation.v1 reseller dashboard and "
                        "account-ticket projection"
                    ),
                    new_owner="customer.reseller_ticket_projection",
                    verification=(
                        "native projection behavior and architecture tests prevent "
                        "reseller CRM ticket reads from returning"
                    ),
                    cutover_gate=(
                        "All reseller dashboard counts and account ticket lists read "
                        "canonical native Support records."
                    ),
                    fallback_retirement=(
                        "Reseller web and API adapters contain no CRM ticket imports, "
                        "capability calls, availability flags, or fallback paths."
                    ),
                ),
                steward="customer support operations",
                design_refs=(
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/UI_INFORMATION_AND_ACTION_STANDARD.md",
                ),
                test_refs=(
                    "tests/test_reseller_portal_services.py",
                    "tests/test_api_reseller_self_scoped.py",
                    "tests/architecture/test_crm_web_retirement.py",
                ),
            ),
        ),
        SOTService(
            name="customer.reseller_status_actions",
            module="app.services.reseller_portal",
            owns=(
                "reseller-scoped account-action impact preview",
                "lock-aware account-action eligibility",
                "account-action stale-preview fingerprint",
                "account-bound idempotent status confirmation",
            ),
            depends_on=(
                "customer.accounts",
                "customer.identity_scope",
                "access.subscription_lifecycle",
                "events.dispatcher",
            ),
            notes=(
                "The reseller adapter renders a distinct confirmation step "
                "bound to this preview and an account-scoped idempotency key. "
                "Subscription and account lifecycle mutation remains owned by "
                "access.subscription_lifecycle."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="reseller-scoped account-action impact preview",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "canonical reseller account scope",
                            "canonical account and subscription lifecycle state",
                            "reseller account-status action protocol",
                        ),
                    ),
                    ConcernContract(
                        name="lock-aware account-action eligibility",
                        role=OwnerRole.POLICY,
                        input_names=(
                            "canonical account and subscription lifecycle state",
                            "canonical enforcement lock and login-conflict state",
                            "reseller account-status action protocol",
                        ),
                    ),
                    ConcernContract(
                        name="account-action stale-preview fingerprint",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "canonical reseller account scope",
                            "canonical account and subscription lifecycle state",
                            "canonical enforcement lock and login-conflict state",
                            "reseller account-status action protocol",
                        ),
                    ),
                    ConcernContract(
                        name="account-bound idempotent status confirmation",
                        role=OwnerRole.APPLICATION_COORDINATOR,
                        input_names=(
                            "authenticated reseller status command context",
                            "canonical reseller account scope",
                            "canonical account and subscription lifecycle state",
                            "canonical enforcement lock and login-conflict state",
                            "signed status preview evidence",
                            "account-bound status idempotency evidence",
                            "reseller account-status action protocol",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="authenticated reseller status command context",
                        owner="customer.identity_scope",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "authenticated reseller principal, reseller/account scope, "
                            "reason, command, correlation, and idempotency identifiers"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical reseller account scope",
                        owner="customer.identity_scope",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "active non-reseller Subscriber selected only through its "
                            "canonical reseller_id ownership boundary"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical account and subscription lifecycle state",
                        owner="access.subscription_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "locked Subscriber lifecycle override plus all locked "
                            "Subscription identities and statuses for the account"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical enforcement lock and login-conflict state",
                        owner="access.subscription_lifecycle",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "active EnforcementLock evidence and duplicate-login "
                            "reactivation policy for each subscription"
                        ),
                    ),
                    AuthorityInput(
                        name="signed status preview evidence",
                        owner="customer.reseller_status_actions",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "SHA-256 fingerprint over account, override, subscription, "
                            "lock, eligibility, and affected-identity evidence"
                        ),
                    ),
                    AuthorityInput(
                        name="account-bound status idempotency evidence",
                        owner="customer.reseller_status_actions",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "locked IdempotencyKey scope/key/account binding and exact "
                            "persisted confirmation result reference"
                        ),
                    ),
                    AuthorityInput(
                        name="reseller account-status action protocol",
                        owner="customer.reseller_status_actions",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "typed deactivate, restore, or disable action and the "
                            "owner-defined eligibility and consequence vocabulary"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.COORDINATOR_MANAGED,
                    boundary=(
                        "A typed confirmation starts on a clean adapter session, locks "
                        "the account, subscriptions, and idempotency evidence, rechecks "
                        "the preview, stages lifecycle participants and their events, "
                        "records the replay result, then commits once."
                    ),
                    locking=(
                        "The reseller-owned Subscriber, every account Subscription, and "
                        "any existing scope/key IdempotencyKey are selected FOR UPDATE "
                        "before the confirmed consequence is staged."
                    ),
                    idempotency=(
                        "Scope, key, and account identity bind a confirmation to one "
                        "action; a completed replay returns the exact stored status and "
                        "changed/skipped counts without reapplying lifecycle changes."
                    ),
                    retries=(
                        "Stable completed confirmations replay. A concurrent unique-key "
                        "conflict rolls back the complete command and is retryable after "
                        "the winning confirmation records its result."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "customer.reseller_status_actions.invalid_preview_fingerprint",
                        "customer.reseller_status_actions.stale_preview",
                        "customer.reseller_status_actions.action_not_allowed",
                        "customer.reseller_status_actions.invalid_idempotency_key",
                        "customer.reseller_status_actions.idempotency_account_mismatch",
                        "customer.reseller_status_actions.confirmation_in_progress",
                        "customer.reseller_status_actions.idempotency_conflict",
                        "customer.reseller_status_actions.command_scope_mismatch",
                        "customer.reseller_status_actions.invalid_command_context",
                        "customer.reseller_status_actions.command_contract_violation",
                        "customer.reseller_status_actions.nested_owner_command",
                        "customer.reseller_status_actions.active_caller_transaction",
                        "customer.reseller_status_actions.nested_transaction_completion",
                    ),
                    mapping_owner="app.services.web_reseller_routes",
                    retryable_codes=(
                        "customer.reseller_status_actions.idempotency_conflict",
                        "customer.reseller_status_actions.confirmation_in_progress",
                    ),
                    fail_closed_on=(
                        "foreign reseller/account ownership",
                        "missing, malformed, or stale preview evidence",
                        "active enforcement locks or duplicate-login conflicts",
                        "idempotency key reuse across accounts",
                        "active caller transaction or manifest mismatch",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner=(
                        "reseller portal string actions with optional helper commits, "
                        "helper rollback/requery, and a public non-idempotent bypass"
                    ),
                    new_owner="customer.reseller_status_actions",
                    verification=(
                        "Typed preview/confirmation, reseller scope, stale fingerprint, "
                        "lock eligibility, replay, cross-account key, rollback, clean-"
                        "adapter, lifecycle consequence, and architecture tests."
                    ),
                    cutover_gate=(
                        "The reseller web adapter constructs typed requests and commands "
                        "on a clean session; every status mutation enters the one "
                        "idempotent coordinator boundary."
                    ),
                    fallback_retirement=(
                        "The public direct-update helper, optional commit flag, helper "
                        "commit/rollback, free-form action mutation, and cross-account "
                        "idempotency fallback are removed."
                    ),
                ),
                steward="customer operations",
                design_refs=(
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/adr/0002-owner-command-transaction-boundary.md",
                ),
                test_refs=(
                    "tests/test_reseller_gaps.py",
                    "tests/test_reseller_portal_services.py",
                    "tests/architecture/test_reseller_status_action_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="customer.service_level",
            module="app.services.customer_service_level",
            owns=(
                "per-subscription SLA policy resolution and period score",
                "customer Statistics latest-used service availability projection",
                "immutable effective-dated SLA policy versions",
                "immutable SLA period-score revisions and evidence snapshots",
            ),
            depends_on=(
                "customer.usage_summary",
                "access.subscription_lifecycle_evidence",
                "billing.contracts",
                "financial.prepaid_service_coverage",
                "network.customer_outage_accrual",
                "sessions.radius_resolution",
                "service_intent.catalog_policy",
                "control.settings_spec",
            ),
            notes=(
                "Shadow-phase read-time scorer (OUTAGE_SLA_SPINE §4): "
                "resolves persisted subscription, account, offer, "
                "SLA-enabled plan-family, and internal-measurement policy "
                "versions under one precedence order, with the mutable "
                "offer profile retained only as the shadow fallback; merges "
                "the accrual ledger's qualifying intervals per "
                "Africa/Lagos calendar month, and never invents a "
                "contractual SLA — no policy renders measured "
                "availability as no_contractual_sla. Eligibility is the "
                "intersection of immutable lifecycle evidence and exact "
                "prepaid entitlement or authoritative postpaid contract "
                "history. Positive subscription-bound RADIUS accounting "
                "proves monitored time; every remaining eligible gap is "
                "unknown, never uptime. Overlaps union, exclusions and "
                "estimated evidence report in their own bucket. Each run "
                "appends a reproducible score revision and exact evidence "
                "snapshots; incomplete evidence may prove a breach but can "
                "never produce passing or at-risk. The "
                "legacy topology.customer_availability stays the "
                "contractual SLA display authority until the shadow-comparison "
                "gate cuts over. Admin and portal Statistics separately project "
                "lifecycle-active time, exact confirmed outage intervals and "
                "positive subscription-bound monitoring through the same "
                "interval engine, then displays only the service whose exact-"
                "subscription RADIUS interval ends latest inside the selected "
                "window. Both Statistics adapters pass the usage owner's exact "
                "resolved UTC calculation bounds; the inclusive usage end is "
                "converted once to an exclusive interval end. Missing usage "
                "bounds never fall back to calendar-month availability. "
                "No monitoring means no selected service; equal "
                "timestamps use subscription UUID order. A future-only "
                "custom window returns an empty projection with its selected "
                "dates intact. This has no SLA "
                "verdict or entitlement claim. "
                "The restricted admin review compares one exact "
                "closed month and classifies missing, incomplete, unavailable, "
                "matching, and unreviewed-difference evidence without guessing "
                "a cause or tolerance. The selector vocabulary is deliberately "
                "legacy-only in this slice, so configuration cannot arm the "
                "candidate. SLA remains absent from customer portal/API "
                "surfaces; the shared operational cards are not SLA scores."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="immutable effective-dated SLA policy versions",
                        role=OwnerRole.AUTHORITATIVE_RECORD,
                        input_names=("contractual SLA terms",),
                        canonical_writer="customer.service_level",
                    ),
                    ConcernContract(
                        name=(
                            "per-subscription SLA policy resolution and period score"
                        ),
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "contractual SLA terms",
                            "period-scoped lifecycle evidence",
                            "period-scoped prepaid entitlement evidence",
                            "period-scoped postpaid contract evidence",
                            "positive subscription monitoring evidence",
                            "qualifying downtime intervals",
                            "offer SLA policy inputs",
                            "admin SLA display control",
                        ),
                    ),
                    ConcernContract(
                        name="customer Statistics latest-used service availability projection",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "resolved usage calculation window",
                            "period-scoped lifecycle evidence",
                            "positive subscription monitoring evidence",
                            "qualifying downtime intervals",
                        ),
                    ),
                    ConcernContract(
                        name=(
                            "immutable SLA period-score revisions and evidence "
                            "snapshots"
                        ),
                        role=OwnerRole.AUTHORITATIVE_RECORD,
                        input_names=(
                            "contractual SLA terms",
                            "period-scoped lifecycle evidence",
                            "period-scoped prepaid entitlement evidence",
                            "period-scoped postpaid contract evidence",
                            "positive subscription monitoring evidence",
                            "qualifying downtime intervals",
                        ),
                        canonical_writer="customer.service_level",
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="resolved usage calculation window",
                        owner="customer.usage_summary",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "typed usage-page effective_start_at and effective_end_at; "
                            "the UTC usage calculation owns Current, Last and inclusive "
                            "custom bounds for the shared Statistics screens"
                        ),
                    ),
                    AuthorityInput(
                        name="contractual SLA terms",
                        owner="customer.service_level",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "immutable effective-dated sla_policy_versions "
                            "rows, append-only, one version in force per "
                            "policy_key per instant. Scope precedence, highest "
                            "first: subscription_contract, account_contract, "
                            "offer_version, plan_family, internal_measurement. "
                            "The plan_family scope carries a commercial-family "
                            "default (unlimited/dedicated/home_flex) so a family "
                            "promise has one owner instead of being copied onto "
                            "every offer in it"
                        ),
                    ),
                    AuthorityInput(
                        name="period-scoped lifecycle evidence",
                        owner="access.subscription_lifecycle_evidence",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "trusted append-only lifecycle transitions projected "
                            "into proven-active intervals with explicit coverage "
                            "issues"
                        ),
                    ),
                    AuthorityInput(
                        name="period-scoped prepaid entitlement evidence",
                        owner="financial.prepaid_service_coverage",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "exact funded ServiceEntitlement and applied service-"
                            "extension grant intervals with unresolved paid-through "
                            "projection diagnostics"
                        ),
                    ),
                    AuthorityInput(
                        name="period-scoped postpaid contract evidence",
                        owner="billing.contracts",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "authoritative effective/superseded billing-contract "
                            "versions; shadow rows are explicit incomplete evidence"
                        ),
                    ),
                    AuthorityInput(
                        name="positive subscription monitoring evidence",
                        owner="sessions.radius_resolution",
                        kind=AuthorityKind.OBSERVATION,
                        source=(
                            "exact-subscription RADIUS accounting session start to "
                            "stop/last-observation intervals; unbound sessions and "
                            "unobserved gaps prove nothing"
                        ),
                    ),
                    AuthorityInput(
                        name="qualifying downtime intervals",
                        owner="network.customer_outage_accrual",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "customer_outage_intervals with state, "
                            "quality, exclusion candidates, and "
                            "provisional/finalized ends"
                        ),
                    ),
                    AuthorityInput(
                        name="offer SLA policy inputs",
                        owner="service_intent.catalog_policy",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "CatalogOffer.plan_family classification plus "
                            "CatalogOffer.sla_profile_id and SlaProfile "
                            "uptime/credit fields as display-only fallback "
                            "evidence during shadow verification"
                        ),
                    ),
                    AuthorityInput(
                        name="admin SLA display control",
                        owner="control.settings_spec",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "subscriber.sla_admin_display_authority; the allowed "
                            "vocabulary is legacy_availability only until a later "
                            "accepted-review activation change"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.OWNER_MANAGED,
                    boundary=(
                        "record_policy_version appends one immutable "
                        "version and closes the version it supersedes in "
                        "a single owner-managed transaction, staging its "
                        "typed output with the write. record_period_score locks "
                        "one subscription, calculates from typed owner facts, "
                        "appends one revision plus its eligibility/monitoring "
                        "snapshots, and stages its event in one transaction. The "
                        "read scorer performs the same calculation without writes."
                    ),
                    locking=(
                        "The writer locks the target policy series "
                        "(SELECT ... FOR UPDATE on sla_policy_versions "
                        "for one policy_key, ordered by version desc) "
                        "before reading the version in force, so "
                        "concurrent writers on one scope serialise "
                        "instead of both acting on a stale current "
                        "version. No other table is locked, so the "
                        "single-resource order cannot deadlock against "
                        "the accrual ledger. Period-score writers lock only the "
                        "Subscription row before reading the latest revision; source "
                        "owners never lock score rows. Read scoring acquires no "
                        "mutation locks."
                    ),
                    idempotency=(
                        "When a key is supplied it, not the fingerprint, "
                        "is the identity: the same key with the same "
                        "fingerprint replays, the same key with different "
                        "terms raises idempotency_conflict, and identical "
                        "terms submitted under a NEW key raise "
                        "duplicate_policy_terms rather than reporting "
                        "success under a key that reserves nothing. With "
                        "no key supplied the fingerprint is the only "
                        "identity and replays on match. "
                        "A durable command fingerprint over derived "
                        "policy key, source, effective_from and terms is "
                        "stored on the row under a unique constraint; a "
                        "replay returns the original PolicyVersionOutcome "
                        "with replayed=True rather than raising against "
                        "the row it already created. Scoring is "
                        "naturally idempotent: canonical JSON over the exact "
                        "intervals, policy segments, lineage and measured-through "
                        "instant yields one evidence digest. The same command/key "
                        "and digest replays; changed evidence under the same identity "
                        "conflicts; exact evidence under another identity is rejected "
                        "instead of reporting an unreserved success."
                    ),
                    retries=(
                        "A writer that loses the race surfaces "
                        "customer.service_level.concurrent_version_"
                        "conflict for the named race constraints, "
                        "including the idempotency key: a raw collision "
                        "does not reveal whether the winner wrote the "
                        "same terms, so the retry re-reads the winner and "
                        "decides replay-or-conflict from evidence. Named "
                        "input constraints surface as "
                        "invalid_policy_version, since retrying those "
                        "would loop forever. Any UNRECOGNISED constraint "
                        "or driver failure is re-raised unchanged — an "
                        "unexpected defect must stay unexpected. Scope "
                        "and parent existence are validated before the "
                        "database sees the row. Period-score uniqueness races "
                        "surface concurrent_score_conflict; reads are always safe "
                        "to retry."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        *owner_command_boundary_error_codes("customer.service_level"),
                        "customer.service_level.contractual_target_required",
                        "customer.service_level.missing_effective_from",
                        "customer.service_level.not_after_current",
                        "customer.service_level.would_rewrite_closed_period",
                        "customer.service_level.scope_required",
                        "customer.service_level.invalid_scope",
                        "customer.service_level.unknown_scope",
                        "customer.service_level.unknown_plan_family",
                        "customer.service_level.idempotency_conflict",
                        "customer.service_level.duplicate_policy_terms",
                        "customer.service_level.invalid_policy_version",
                        "customer.service_level.concurrent_version_conflict",
                        "customer.service_level.unknown_subscription",
                        "customer.service_level.score_idempotency_conflict",
                        "customer.service_level.duplicate_score_evidence",
                        "customer.service_level.concurrent_score_conflict",
                        "customer.service_level.invalid_review_period",
                        "customer.service_level.review_period_not_closed",
                        "customer.service_level.unknown_review_subscription",
                        "customer.service_level.invalid_display_authority",
                        "customer.service_level.candidate_display_not_armed",
                    ),
                    mapping_owner="app.services.web_customer_details",
                    fail_closed_on=(
                        "contractual source without an availability target",
                        "effective_from at or before the version in force",
                        "backdating behind an already-closed version",
                        "a precedence claim with no matching scope",
                        "a scope id that does not belong to the source",
                        "a scope id with no such parent record",
                        "a plan-family scope outside the SLA-enabled protocol",
                        "an idempotency key reused for different terms",
                        "identical terms already recorded under another key",
                        "a concurrent writer winning the series race",
                        "missing subscription identity for period scoring",
                        "a score command identity reused after evidence changes",
                        "exact score evidence submitted under another identity",
                        "a concurrent writer winning the score revision race",
                        "an open or non-calendar discrepancy-review period",
                        "a subscription outside the requested customer scope",
                        "an invalid or prematurely armed admin display selector",
                    ),
                ),
                events=EventContract(
                    event_types=(
                        "sla_policy_version.recorded",
                        "sla_period_score.recorded",
                    ),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "Version 1 policy events carry key, version, source and "
                        "supersession; score events carry revision identity, period, "
                        "verdict, completeness and digest. Fields are additive. The "
                        "immutable rows, not these breadcrumbs, are authoritative."
                    ),
                    replay=(
                        "No projection handler consumes it; replay writes nothing."
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.SHADOWING,
                    old_owner=(
                        "mutable SlaProfile terms and the read-time "
                        "topology.customer_availability "
                        "trailing-window calculation"
                    ),
                    new_owner="customer.service_level",
                    verification=(
                        "The admin-only exact-period review classifies candidate "
                        "and legacy evidence without guessing, while focused "
                        "tests pin missing/incomplete/unavailable/match/difference "
                        "states, staff-only routing and the inert selector."
                    ),
                    cutover_gate=(
                        "The operational admin display switches only in a later "
                        "change after the discrepancy review and evidence-coverage "
                        "threshold are explicitly accepted. Customer presentation "
                        "is out of scope; two operational admin scores never coexist."
                    ),
                    fallback_retirement=(
                        "The legacy trailing-window admin derivation is retired "
                        "after the approved admin cutover and rollback window."
                    ),
                ),
                steward="customer operations",
                design_refs=(
                    "docs/designs/OUTAGE_SLA_SPINE.md",
                    "docs/PLAN_FAMILY_ARCHITECTURE.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_customer_service_level.py",
                    "tests/integration/test_sla_policy_versions_postgres.py",
                    "tests/integration/test_sla_period_scores_postgres.py",
                    "tests/architecture/test_customer_service_level_boundary.py",
                    "tests/test_sla_admin_review.py",
                    "tests/architecture/test_sla_admin_only_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="customer.service_status",
            module="app.services.service_status",
            owns=(
                "customer-visible service health",
                "customer financial action hints",
                "payment-restores-service claims",
            ),
            depends_on=(
                "access.subscription_lifecycle",
                "customer.accounts",
                "financial.access_resolution",
                "financial.billing_profile",
                "customer.financial_position",
                "financial.grace_policy",
            ),
            notes=(
                "This read owner consumes the lifecycle-owned operationally-current "
                "cohort at one explicit evaluation instant. Past-ended disabled or "
                "stopped rows remain lifecycle history but cannot override a healthy "
                "current service. It never repairs lifecycle state."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="customer-visible service health",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "canonical account state",
                            "operationally-current subscription cohort",
                            "canonical billing profile",
                            "canonical customer financial position",
                            "canonical service access decision",
                            "canonical grace decision",
                        ),
                    ),
                    ConcernContract(
                        name="customer financial action hints",
                        role=OwnerRole.POLICY,
                        input_names=(
                            "canonical billing profile",
                            "canonical customer financial position",
                            "canonical service access decision",
                            "canonical grace decision",
                        ),
                    ),
                    ConcernContract(
                        name="payment-restores-service claims",
                        role=OwnerRole.POLICY,
                        input_names=(
                            "canonical customer financial position",
                            "canonical service access decision",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="canonical account state",
                        owner="customer.accounts",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Subscriber identity, lifecycle, and account state",
                    ),
                    AuthorityInput(
                        name="operationally-current subscription cohort",
                        owner="access.subscription_lifecycle",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "typed lifecycle status plus explicit end instant, "
                            "classified by subscription_lifecycle_policy at one "
                            "timezone-aware as_of instant"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical billing profile",
                        owner="financial.billing_profile",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="effective account billing mode and provenance",
                    ),
                    AuthorityInput(
                        name="canonical customer financial position",
                        owner="customer.financial_position",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "reviewed prepaid funding and currency-separated open "
                            "receivables"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical service access decision",
                        owner="financial.access_resolution",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "subscription access restriction plus exact active "
                            "enforcement-lock evidence"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical grace decision",
                        owner="financial.grace_policy",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="effective prepaid grace interval at evaluation time",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary=(
                        "The resolver reads on the adapter session and never mutates, "
                        "commits, rolls back, or transitions subscription state."
                    ),
                    locking="Read projections acquire no mutation locks.",
                    idempotency=(
                        "The same subscriber, authoritative evidence, and explicit "
                        "as_of instant produce the same cohort and actions."
                    ),
                    retries="Read-only status and drift reports are safe to retry.",
                ),
                errors=ErrorContract(
                    domain_codes=(),
                    mapping_owner="customer and reseller portal adapters",
                    fail_closed_on=(
                        "a naive or otherwise ambiguous evaluation instant",
                    ),
                ),
                projections=(
                    ProjectionContract(
                        name="customer service-health projection",
                        input_names=(
                            "canonical account state",
                            "operationally-current subscription cohort",
                            "canonical billing profile",
                            "canonical customer financial position",
                            "canonical service access decision",
                            "canonical grace decision",
                        ),
                        writer="customer.service_status",
                        freshness=(
                            "Computed on demand at the caller-supplied timezone-aware "
                            "as_of instant; no result cache is authoritative."
                        ),
                        stale_behavior=(
                            "Historical ended paused rows are omitted from health only; "
                            "other past-ended non-terminal rows remain visible for "
                            "operator review."
                        ),
                        drift_signal=(
                            "build_subscription_end_drift_report returns a stable "
                            "fingerprint and fail-closed replacement classification "
                            "for every non-terminal row past its explicit end."
                        ),
                        rebuild_operation=(
                            "Re-run build_service_status with the same subscriber and "
                            "explicit as_of instant."
                        ),
                        repair_owner="access.subscription_lifecycle",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner=(
                        "service_status._CURRENT_STATUSES plus an independent Account "
                        "Health current-subscription read"
                    ),
                    new_owner="customer.service_status",
                    verification=(
                        "Focused tests pin historical sibling exclusion, current "
                        "disabled warnings, action parity, shared Account Health "
                        "cohort use, stable drift evidence, and ambiguous repair "
                        "classification."
                    ),
                    cutover_gate=(
                        "Service Status and Account Health consume the same typed "
                        "lifecycle policy with one evaluation instant."
                    ),
                    fallback_retirement=(
                        "The private status tuple and Account Health's independently "
                        "timed cohort rule are absent."
                    ),
                ),
                steward="customer operations",
                design_refs=(
                    "docs/designs/PORTAL_ACCOUNT_SERVICE_HEALTH.md",
                    "docs/designs/CUSTOMER_SELF_SERVICE_LIFECYCLE.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_shared_policy_services.py",
                    "tests/test_service_status.py",
                    "tests/test_portal_account_health.py",
                    "tests/architecture/test_operational_subscription_cohort_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="customer.usage_summary",
            module="app.services.usage_summary",
            owns=(
                "customer usage window definitions",
                "customer usage headline totals",
                "customer usage total provenance",
            ),
            depends_on=(
                "sessions.radius_reconciliation",
                "customer.accounts",
                "access.subscription_lifecycle",
            ),
            notes=(
                "Authoritative zero is a valid total. Customer clients do "
                "not replace server totals with loaded-session pages or "
                "retention-limited chart series. Customer-selected custom "
                "date ranges are inclusive calendar-day windows; the Stats "
                "Records total, download, upload, and daily average use the "
                "complete filtered daily record set before pagination. The "
                "CSV uses the same typed window and exports the full filtered "
                "result rather than the visible page. Admin report usage "
                "prefers RADIUS session bytes over imported daily bytes on "
                "overlapping days, with a labeled bandwidth estimate for "
                "days without either recorded source. Admin and portal Statistics "
                "adapters send the usage result's exact resolved UTC bounds to "
                "customer.service_level's typed operational availability read; "
                "it does not reinterpret their period as a Lagos calendar month. Usage "
                "summary retains its own window and does not interpret outage "
                "evidence."
            ),
            contract=ServiceContract(
                concerns=tuple(
                    ConcernContract(
                        name=name,
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "typed usage window and customer scope",
                            "native RADIUS session bytes",
                            "historical daily usage bytes",
                            "bandwidth sample observations",
                        ),
                    )
                    for name in (
                        "customer usage window definitions",
                        "customer usage headline totals",
                        "customer usage total provenance",
                    )
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="typed usage window and customer scope",
                        owner="customer.usage_summary",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="PeriodUsageQuery carries customer UUIDs and a half-open UTC interval.",
                    ),
                    AuthorityInput(
                        name="native RADIUS session bytes",
                        owner="sessions.radius_reconciliation",
                        kind=AuthorityKind.OBSERVATION,
                        source="Cumulative session octets attributed to session-start day.",
                    ),
                    AuthorityInput(
                        name="historical daily usage bytes",
                        owner="external:splynx_traffic_counter",
                        kind=AuthorityKind.EXTERNAL_OBSERVATION,
                        source="Imported SubscriberDailyUsage daily byte records.",
                    ),
                    AuthorityInput(
                        name="bandwidth sample observations",
                        owner="sessions.radius_reconciliation",
                        kind=AuthorityKind.OBSERVATION,
                        source="Retained BandwidthSample throughput rows for labeled fallback estimates.",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary="The adapter supplies a read session; usage queries never flush or commit.",
                    locking="Committed usage observations require no mutation lock.",
                    idempotency="The same recorded observations and typed window yield the same total and provenance.",
                    retries="Read-only usage aggregation is safe to retry.",
                ),
                errors=ErrorContract(
                    domain_codes=("usage_date_range_reversed",),
                    mapping_owner="customer and admin usage adapters",
                    fail_closed_on=("end at or before start",),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="customer.usage_summary",
                    verification="Recorded-byte priority, estimate fallback, and filtered-period tests.",
                ),
                steward="customer operations",
                design_refs=(
                    "docs/designs/CUSTOMER_REPORT_PAGE.md",
                    "docs/designs/CUSTOMER_SELF_SERVICE_LIFECYCLE.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_usage_summary.py",
                    "tests/test_web_reports_customer_filters.py",
                ),
            ),
        ),
        SOTService(
            name="customer.experience_lifecycle",
            module="app.services.customer_experience_lifecycle",
            owns=(
                "read-only Project to ProjectTask to WorkOrder to Ticket composition",
                "customer experience-state projection",
                "server-owned customer self-care action projection",
            ),
            depends_on=(
                "customer.identity_scope",
                "operations.project_lifecycle",
                "operations.work_orders",
                "support.ticket_lifecycle",
                "operations.service_order_lifecycle",
                "customer.work_order_tracking",
                "customer.field_job_chat",
                "customer.work_order_selfcare",
            ),
            notes="Typed customer lifecycle queries compose native roots and delegate departure-based tracking eligibility to customer.work_order_tracking.",
            contract=ServiceContract(
                concerns=tuple(
                    ConcernContract(
                        name=name,
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "subscriber scope",
                            "project state",
                            "work-order state",
                            "support state",
                            "provisioning state",
                            "tracking eligibility",
                            "native rating eligibility",
                            "job conversation availability",
                        ),
                    )
                    for name in (
                        "read-only Project to ProjectTask to WorkOrder to Ticket composition",
                        "customer experience-state projection",
                        "server-owned customer self-care action projection",
                    )
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="native rating eligibility",
                        owner="customer.work_order_selfcare",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="Typed customer-owned native rating eligibility and bound staff name/phone; vendor organization strings never represent a technician.",
                    ),
                    AuthorityInput(
                        name="subscriber scope",
                        owner="customer.identity_scope",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="CustomerLifecycleQuery, CustomerProjectQuery or CustomerWorkOrderQuery carries the authenticated/authorized subscriber UUID.",
                    ),
                    AuthorityInput(
                        name="project state",
                        owner="operations.project_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Active native Project and ProjectTask records.",
                    ),
                    AuthorityInput(
                        name="work-order state",
                        owner="operations.work_orders",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="Native active WorkOrder read model and project/task/ticket links.",
                    ),
                    AuthorityInput(
                        name="support state",
                        owner="support.ticket_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Linked native Ticket state and customer resolution actions.",
                    ),
                    AuthorityInput(
                        name="provisioning state",
                        owner="operations.service_order_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Linked ServiceOrder readiness decisions and checks.",
                    ),
                    AuthorityInput(
                        name="job conversation availability",
                        owner="customer.field_job_chat",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="Typed availability checks actual owner-controlled conversation existence and open/closed state; completed history never depends on a status guess.",
                    ),
                    AuthorityInput(
                        name="tracking eligibility",
                        owner="customer.work_order_tracking",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="Typed current-assignment departure eligibility, never inferred from dispatched status alone.",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary="Read-only typed queries never complete transactions or mutate domain records.",
                    locking="Tracking reads hold a shared WorkOrder lock while reading assignment and departure; roots otherwise use database read semantics.",
                    idempotency="Repeated typed queries rebuild the same projection from current authoritative inputs.",
                    retries="Retry the read after transient database failures; no write repair occurs here.",
                ),
                errors=ErrorContract(
                    domain_codes=(),
                    mapping_owner="customer/reseller API and web adapters",
                    fail_closed_on=("missing subscriber scope returns an empty list",),
                ),
                projections=(
                    ProjectionContract(
                        name="customer lifecycle and self-care actions",
                        input_names=(
                            "subscriber scope",
                            "project state",
                            "work-order state",
                            "support state",
                            "provisioning state",
                            "tracking eligibility",
                            "native rating eligibility",
                        ),
                        writer="customer.experience_lifecycle",
                        freshness="Recomputed from native roots for every request; no retained customer lifecycle cache.",
                        stale_behavior="Tracking eligibility requires current-generation departure and all reads remain subscriber scoped.",
                        drift_signal="Focused lifecycle/action contract tests compare server actions with native evidence.",
                        rebuild_operation="Repeat the typed lifecycle query after canonical owners update their records.",
                        repair_owner="customer.experience_lifecycle",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="customer.experience_lifecycle",
                ),
                steward="customer experience platform",
                design_refs=("docs/designs/WORK_ORDER_ASSIGNMENT_CUSTOMER_UPDATES.md",),
                test_refs=(
                    "tests/test_projects_portal_payload.py",
                    "tests/test_customer_work_order_selfcare.py",
                    "tests/architecture/test_customer_experience_lifecycle_sot.py",
                ),
            ),
        ),
        SOTService(
            name="customer.work_order_tracking",
            module="app.services.customer_work_order_selfcare",
            owns=(
                "subscriber-scoped live technician-location read",
                "current-assignment departure tracking eligibility",
            ),
            depends_on=(
                "customer.identity_scope",
                "operations.work_order_commands",
                "operations.field_completion",
                "operations.field_location_ingest",
            ),
            notes="Typed read owner requires same-job, same-technician, same-generation departure and fixes; UUID provenance is never reconstructed from timestamps or JSON.",
            contract=ServiceContract(
                concerns=tuple(
                    ConcernContract(
                        name=name,
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "subscriber scope",
                            "current assignment",
                            "departure evidence",
                            "location evidence",
                        ),
                    )
                    for name in (
                        "subscriber-scoped live technician-location read",
                        "current-assignment departure tracking eligibility",
                    )
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="subscriber scope",
                        owner="customer.identity_scope",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="TechnicianLocationQuery subscriber UUID and native WorkOrder subscriber binding.",
                    ),
                    AuthorityInput(
                        name="current assignment",
                        owner="operations.work_order_commands",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Typed CurrentWorkOrderAssignment query: current target, assignment_generation UUID and effective_at.",
                    ),
                    AuthorityInput(
                        name="departure evidence",
                        owner="operations.field_completion",
                        kind=AuthorityKind.OBSERVATION,
                        source="FieldJobEvent en_route bound to the current technician, job and assignment UUID; terminal WorkOrder status closes eligibility.",
                    ),
                    AuthorityInput(
                        name="location evidence",
                        owner="operations.field_location_ingest",
                        kind=AuthorityKind.OBSERVATION,
                        source="FieldTechPresence sharing grant and same-job same-generation FieldTechLocationPing capture time and coordinates.",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary="Typed tracking queries never write or complete transactions.",
                    locking="Shared lock on the subscriber-owned WorkOrder precedes current assignment and observation reads; assignment writers lock that same root exclusively.",
                    idempotency="Read-only projection rebuilt from canonical generation-bound observations.",
                    retries="Retry complete read after a transient database error; absent evidence fails closed.",
                ),
                errors=ErrorContract(
                    domain_codes=(),
                    mapping_owner="customer/reseller tracking adapters",
                    fail_closed_on=(
                        "unowned or terminal work order",
                        "no current technician departure",
                        "sharing disabled",
                        "no current-generation fix",
                        "fix older than two minutes or captured in the future",
                    ),
                ),
                projections=(
                    ProjectionContract(
                        name="private customer technician position",
                        input_names=(
                            "subscriber scope",
                            "current assignment",
                            "departure evidence",
                            "location evidence",
                        ),
                        writer="customer.work_order_tracking",
                        freshness="Fix capture time must be within the preceding two minutes; received_at never refreshes an offline fix.",
                        stale_behavior="Unavailable outcome hides all coordinates. Legacy NULL assignments consume only NULL-generation evidence; any explicit assignment rotates to UUID-required evidence.",
                        drift_signal="Generation, reassignment, stale, sharing-off, cross-job and terminal-state focused tests.",
                        rebuild_operation="Admit a matching-generation departure and fresh job-scoped ping, then repeat the typed query.",
                        repair_owner="operations.field_location_ingest",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner="customer.work_order_selfcare",
                    new_owner="customer.work_order_tracking",
                    verification="All tracking adapters use TechnicianLocationQuery; old positional read signature removed.",
                    cutover_gate="Generation matching and private projection tests pass; deployed schema acceptance uses the real migration chain.",
                    fallback_retirement="No timestamps, presence snapshot or metadata can substitute for matching UUID evidence.",
                ),
                steward="customer experience platform",
                design_refs=("docs/designs/WORK_ORDER_ASSIGNMENT_CUSTOMER_UPDATES.md",),
                test_refs=(
                    "tests/test_customer_work_order_selfcare.py",
                    "tests/test_field_location_tracking.py",
                    "tests/architecture/test_customer_experience_lifecycle_sot.py",
                ),
            ),
        ),
        SOTService(
            name="customer.work_order_selfcare",
            module="app.services.customer_work_order_selfcare",
            owns=(
                "canonical customer technician rating",
                "native technician rating eligibility and attribution",
            ),
            depends_on=(
                "customer.identity_scope",
                "operations.work_orders",
                "operations.work_order_commands",
                "auth.staff_provisioning",
                "observability.audit_log",
                "events.store",
            ),
            notes="Typed rating command freezes native attribution. Historical unattributed scores remain readable by their customer, but are never inferred from current assignment.",
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="canonical customer technician rating",
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=(
                            "subscriber ownership",
                            "representative account scope",
                            "current native assignment",
                            "native technician identity",
                            "customer feedback",
                        ),
                        canonical_writer="customer.work_order_selfcare",
                    ),
                    ConcernContract(
                        name="native technician rating eligibility and attribution",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "subscriber ownership",
                            "current native assignment",
                            "native technician identity",
                            "customer feedback",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="representative account scope",
                        owner="customer.identity_scope",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Optional typed ResellerRatingScope from canonical reseller authentication; owner locks Subscriber then active Reseller and current active ResellerUser binding before WorkOrder or replay.",
                    ),
                    AuthorityInput(
                        name="subscriber ownership",
                        owner="operations.work_orders",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Active WorkOrder subscriber UUID and public id, checked under root lock.",
                    ),
                    AuthorityInput(
                        name="current native assignment",
                        owner="operations.work_order_commands",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Typed current assignment query; vendor and unassigned are not technicians.",
                    ),
                    AuthorityInput(
                        name="native technician identity",
                        owner="auth.staff_provisioning",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Active native TechnicianProfile with an actual bound active SystemUser, never vendor display strings or inferred CRM identity.",
                    ),
                    AuthorityInput(
                        name="customer feedback",
                        owner="customer.work_order_selfcare",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="RateTechnicianCommand and canonical WorkOrder rating metadata with frozen technician, queue and generation provenance.",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.OWNER_MANAGED,
                    boundary="rate_technician enters execute_owner_command exactly once; feedback, audit and event commit atomically. Eligibility and recorded attribution are read-only.",
                    locking="Subscriber-before-WorkOrder locks protect ownership and replay. Representative commands also hold shared Reseller and current ResellerUser binding locks after Subscriber and before WorkOrder; eligibility query holds a shared WorkOrder lock.",
                    idempotency="First owned rating wins across distinct command ids. Replay returns that score without new audit/event even after assignment changes.",
                    retries="Retry the entire typed command after rollback; never retry only event or audit staging.",
                ),
                errors=ErrorContract(
                    domain_codes=owner_command_boundary_error_codes(
                        "customer.work_order_selfcare"
                    )
                    + tuple(
                        "customer.work_order_selfcare." + code
                        for code in (
                            "work_order_not_found",
                            "work_order_not_completed",
                            "native_technician_unavailable",
                            "invalid_rating",
                        )
                    ),
                    mapping_owner="Customer API and portal rating adapters",
                    fail_closed_on=(
                        "foreign or missing subscriber ownership",
                        "vendor or unassigned visit",
                        "missing or inactive bound native staff",
                        "transferred account or revoked representative binding",
                        "unfinished visit",
                    ),
                ),
                events=EventContract(
                    event_types=("custom:work_order.technician_rated",),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility="Native work-order/subscriber/technician/queue/generation identifiers and score; no free-text comment.",
                    replay="Already-rated replay stages no event or audit.",
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner="customer.work_order_selfcare legacy positional writer",
                    new_owner="customer.work_order_selfcare",
                    verification="Typed adapter, native eligibility, rollback and PostgreSQL concurrent submission tests.",
                    cutover_gate="Only native assignment can receive new technician feedback.",
                    fallback_retirement="No primitive rating write boundary or inferred legacy score attribution remains; existing scores remain visible in owned customer history.",
                ),
                steward="customer experience platform",
                design_refs=("docs/designs/WORK_ORDER_ASSIGNMENT_CUSTOMER_UPDATES.md",),
                test_refs=(
                    "tests/test_customer_work_order_selfcare.py",
                    "tests/test_customer_technician_rating_api.py",
                    "tests/integration/test_customer_technician_rating_acceptance.py",
                    "tests/architecture/test_customer_experience_lifecycle_sot.py",
                ),
            ),
        ),
        SOTService(
            name="customer.technician_satisfaction",
            module="app.services.technician_satisfaction",
            owns=("native attributed technician satisfaction scorecards",),
            depends_on=("customer.work_order_selfcare", "auth.staff_provisioning"),
            notes="Read-only scorecards consume rating-time provenance; historical unattributed feedback is excluded rather than assigned to latest technician.",
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="native attributed technician satisfaction scorecards",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "recorded native technician feedback",
                            "native technician identity",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="recorded native technician feedback",
                        owner="customer.work_order_selfcare",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Typed recorded_rating_attribution and canonical completed WorkOrder score and timestamp.",
                    ),
                    AuthorityInput(
                        name="native technician identity",
                        owner="auth.staff_provisioning",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Native technician profiles and staff display names.",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary="Typed scorecard queries never write or complete transactions.",
                    locking="Database read semantics; assignment does not participate in attribution.",
                    idempotency="Same canonical feedback and reporting window produce the same scorecard.",
                    retries="Retry the read after transient database failures.",
                ),
                errors=ErrorContract(
                    domain_codes=(),
                    mapping_owner="Staff scorecard adapters",
                    fail_closed_on=(
                        "missing or invalid recorded attribution is excluded",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner="latest-assignment scorecard inference",
                    new_owner="customer.technician_satisfaction",
                    verification="Legacy unattributed exclusion and reassignment invariance tests.",
                    cutover_gate="Only recorded native attribution counts.",
                    fallback_retirement="No backfill or current-assignment inference; unrated score remains None.",
                ),
                steward="customer experience platform",
                design_refs=("docs/designs/WORK_ORDER_ASSIGNMENT_CUSTOMER_UPDATES.md",),
                test_refs=(
                    "tests/test_technician_satisfaction.py",
                    "tests/architecture/test_customer_experience_lifecycle_sot.py",
                ),
            ),
        ),
        SOTService(
            name="customer.field_job_chat",
            module="app.services.customer_field_job_chat",
            owns=("subscriber-scoped job chat read and send",),
            depends_on=(
                "customer.identity_scope",
                "communications.team_inbox_field_job",
                "communications.team_inbox_commands",
                "operations.work_orders",
            ),
            notes=(
                "Portal adapter for the technician chat. It scopes every "
                "call to the caller's own work order and delegates the "
                "inbox write to communications.team_inbox_commands; it "
                "decides nothing about when a chat exists."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="subscriber-scoped job chat read and send",
                        role=OwnerRole.TRANSPORT,
                        input_names=(
                            "authenticated subscriber identity",
                            "canonical job chat conversation",
                            "canonical work order ownership",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="authenticated subscriber identity",
                        owner="customer.identity_scope",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Portal session principal id.",
                    ),
                    AuthorityInput(
                        name="canonical job chat conversation",
                        owner="communications.team_inbox_field_job",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "field_job conversation keyed by work order, with "
                            "its open/closed lifecycle."
                        ),
                    ),
                    AuthorityInput(
                        name="canonical work order ownership",
                        owner="operations.work_orders",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="WorkOrder.subscriber_id and public_id.",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.NOT_APPLICABLE,
                    boundary=(
                        "Holds no transaction. The inbox owner writes and "
                        "commits the message and returns an inert snapshot; "
                        "this service only scopes the request and broadcasts "
                        "afterwards, which never rolls the write back."
                    ),
                    locking="None: it takes no locks of its own.",
                    idempotency=(
                        "Typed request UUID and actor survive the facade unchanged. "
                        "The canonical command replays the same body once; a "
                        "different body with the same identity fails closed."
                    ),
                    retries=(
                        "A closed or undeparted visit fails closed rather than "
                        "creating a conversation the technician never opened."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "customer.field_job_chat.empty_body",
                        "customer.field_job_chat.invalid_request",
                        "customer.field_job_chat.idempotency_conflict",
                        "customer.field_job_chat.not_found",
                        "customer.field_job_chat.not_departed",
                        "customer.field_job_chat.closed",
                    ),
                    mapping_owner="app.api.me",
                    fail_closed_on=(
                        "customer.field_job_chat.not_found",
                        "customer.field_job_chat.not_departed",
                        "customer.field_job_chat.closed",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="customer.field_job_chat",
                    verification=(
                        "tests/test_field_job_chat.py asserts subscriber "
                        "scoping and the not-departed and closed refusals."
                    ),
                ),
                steward="customer experience platform",
                design_refs=(
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/designs/CUSTOMER_FIELD_CHAT_ADMISSION.md",
                ),
                test_refs=(
                    "tests/test_field_job_chat.py",
                    "tests/test_customer_chat_typed_api.py",
                    "tests/test_customer_field_chat_admission.py",
                ),
            ),
        ),
        SOTService(
            name="subscriber.growth_reports",
            module="app.services.subscriber_growth",
            owns=(
                "admin subscriber growth and churn report figures",
                "period-aware subscriber growth and monthly churn series",
                "derived subscriber-status report counts",
            ),
            depends_on=("customer.accounts", "access.subscription_lifecycle"),
            notes=(
                "Domain read owner for the admin /reports growth, churn, "
                "and status figures. The web report layer composes these "
                "reads and owns presentation only."
            ),
            contract=ServiceContract(
                concerns=tuple(
                    ConcernContract(
                        name=name,
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "visible customer signup and status facts",
                            "report window and status scope",
                            "trusted subscription lifecycle facts",
                        ),
                    )
                    for name in (
                        "admin subscriber growth and churn report figures",
                        "period-aware subscriber growth and monthly churn series",
                        "derived subscriber-status report counts",
                    )
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="visible customer signup and status facts",
                        owner="customer.accounts",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Visible Subscriber created_at and current AccountStatus.",
                    ),
                    AuthorityInput(
                        name="report window and status scope",
                        owner="subscriber.growth_reports",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Typed CustomerGrowthQuery with optional inclusive report dates and AccountStatus.",
                    ),
                    AuthorityInput(
                        name="trusted subscription lifecycle facts",
                        owner="access.subscription_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Trusted subscription lifecycle transitions for churn reporting.",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary="The adapter supplies a read session; report queries never flush or commit.",
                    locking="Committed report facts require no mutation lock.",
                    idempotency="The same committed facts, window, and status yield the same series.",
                    retries="Read-only report aggregates are safe to retry.",
                ),
                errors=ErrorContract(
                    domain_codes=(),
                    mapping_owner="app.web.admin.reports customer-report adapter",
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="subscriber.growth_reports",
                    verification="Filtered growth buckets and status scope have focused report tests.",
                ),
                steward="customer operations",
                design_refs=(
                    "docs/designs/CUSTOMER_REPORT_PAGE.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_reports_contracts.py",
                    "tests/test_web_reports_customer_filters.py",
                ),
            ),
        ),
        SOTService(
            name="customer.data_completeness",
            module="app.services.subscriber_data_completeness",
            owns=(
                "purpose-specific subscriber data requirements",
                "derived completeness and revalidation state",
                "subscriber capture backlog and filing-readiness counts",
            ),
            depends_on=("customer.identity_scope",),
            notes=(
                "Read-only policy owner. It reports absent, inferred, "
                "captured, and stale state; it never fills a field or "
                "writes a capture fact."
            ),
        ),
        SOTService(
            name="customer.profile_cleanup",
            module="app.services.subscriber_profile_cleanup",
            owns=(
                "bounded subscriber profile cleanup eligibility projection",
                "governed subscriber DOB and gender cleanup command",
                "subscriber profile cleanup field verification evidence",
            ),
            depends_on=("customer.identity_scope",),
            notes=(
                "The only writer for AI-collected DOB/gender candidates. It "
                "revalidates direct residential customer eligibility and never "
                "overwrites verified profile values."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="bounded subscriber profile cleanup eligibility projection",
                        role=OwnerRole.RESOLVER,
                        input_names=("subscriber identity and type",),
                    ),
                    ConcernContract(
                        name="governed subscriber DOB and gender cleanup command",
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=(
                            "subscriber identity and type",
                            "customer-supplied cleanup candidate",
                        ),
                        canonical_writer="customer.profile_cleanup",
                    ),
                    ConcernContract(
                        name="subscriber profile cleanup field verification evidence",
                        role=OwnerRole.AUTHORITATIVE_RECORD,
                        input_names=(
                            "subscriber identity and type",
                            "customer-supplied cleanup candidate",
                        ),
                        canonical_writer="customer.profile_cleanup",
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="subscriber identity and type",
                        owner="customer.identity_scope",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Subscriber, reseller-management and customer type relationships.",
                    ),
                    AuthorityInput(
                        name="customer-supplied cleanup candidate",
                        owner="communications.team_inbox_threads",
                        kind=AuthorityKind.OBSERVATION,
                        source="Bounded private-message response captured by AI intake.",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.OWNER_MANAGED,
                    boundary="Profile cleanup enters execute_owner_command and explicitly updates only allowed fields.",
                    locking="The subscriber row is locked before checking missing and verified values.",
                    idempotency="Existing verified values are not overwritten; repeated commands return the same refusal or no-op outcome.",
                    retries="Retry only by replaying the typed command after rollback with the same source conversation evidence.",
                ),
                errors=ErrorContract(
                    domain_codes=owner_command_boundary_error_codes(
                        "customer.profile_cleanup"
                    ),
                    mapping_owner="AI intake cleanup workflow and future profile admin adapters",
                    fail_closed_on=(
                        "ambiguous identity",
                        "reseller-managed subscriber",
                        "verified existing value",
                    ),
                ),
                events=EventContract(
                    event_types=("customer.profile_cleanup.saved.v1",),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility="Version 1 carries field keys and source evidence, not raw prompt context.",
                    replay="Verified subscriber values make replay a no-op.",
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="customer.profile_cleanup",
                    verification="Subscriber profile cleanup eligibility, validation and privacy tests.",
                    cutover_gate="Production collection remains disabled until compliance activation.",
                    fallback_retirement="No legacy AI profile cleanup writer exists.",
                ),
                steward="customer experience platform",
                design_refs=("docs/SOT_RELATIONSHIP_MAP.md",),
                test_refs=("tests/test_subscriber_profile_cleanup.py",),
            ),
        ),
        SOTService(
            name="customer.location_verification",
            module="app.services.geocode_reconciler",
            owns=(
                "subscriber location verification ledger writes",
                "reconciliation of a captured pin against claimed location",
            ),
            depends_on=("customer.identity_scope",),
            notes=(
                "Captured location facts flow through this owner. The "
                "reconciler adjudicates a GPS pin against what was claimed "
                "and writes ledger rows only for what agrees; a "
                "disagreement is flagged for a human, never auto-applied. "
                "It never writes Subscriber columns — projecting a captured "
                "fact onto the profile stays the subscriber owner's job. "
                "Only the location-capture owner invokes this writer."
            ),
        ),
        SOTService(
            name="customer.location_capture",
            module="app.services.location_capture",
            owns=(
                "location-capture rollout and source authorization",
                "location prompt eligibility and snooze lifecycle",
                "field, portal, and agent capture orchestration",
            ),
            depends_on=(
                "customer.identity_scope",
                "customer.data_completeness",
                "customer.location_verification",
            ),
            notes=(
                "The field-arrival, portal, and agent adapters call this "
                "owner. It enforces the default-off controls before "
                "delegating adjudication and ledger writes to location "
                "verification; it never writes Subscriber columns."
            ),
        ),
        SOTService(
            name="customer.portal_location_commands",
            module="app.services.customer_portal_location_commands",
            owns=(
                "customer portal service-address and pin update coordination",
                "customer portal location confirmation coordination",
                "customer portal location-prompt snooze coordination",
            ),
            depends_on=(
                "customer.accounts",
                "customer.location_capture",
                "gis.spatial_sync",
                "events.dispatcher",
                "observability.audit_log",
            ),
            notes=(
                "Customer portal mutation adapters release their read transaction "
                "and invoke this typed coordinator. It owns the atomic command "
                "boundary while canonical address, spatial, capture-ledger, and "
                "prompt-state facts remain with their declared domain owners."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name=(
                            "customer portal service-address and pin update coordination"
                        ),
                        role=OwnerRole.APPLICATION_COORDINATOR,
                        input_names=(
                            "authenticated customer location command evidence",
                            "canonical Subscriber account and service address",
                            "canonical service-address spatial projection",
                        ),
                    ),
                    ConcernContract(
                        name="customer portal location confirmation coordination",
                        role=OwnerRole.APPLICATION_COORDINATOR,
                        input_names=(
                            "authenticated customer location command evidence",
                            "canonical Subscriber account and service address",
                            "location capture and verification protocol",
                        ),
                    ),
                    ConcernContract(
                        name=("customer portal location-prompt snooze coordination"),
                        role=OwnerRole.APPLICATION_COORDINATOR,
                        input_names=(
                            "authenticated customer location command evidence",
                            "canonical Subscriber account and service address",
                            "location capture and verification protocol",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="authenticated customer location command evidence",
                        owner="customer.portal_location_commands",
                        kind=AuthorityKind.OBSERVATION,
                        source=(
                            "typed command context and customer-scoped location "
                            "input admitted by the portal adapter"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical Subscriber account and service address",
                        owner="customer.accounts",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "the authenticated Subscriber and its canonical service "
                            "Address"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical service-address spatial projection",
                        owner="gis.spatial_sync",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "Address latitude, longitude, geometry, and GeoLocation "
                            "projection maintained by the spatial owner"
                        ),
                    ),
                    AuthorityInput(
                        name="location capture and verification protocol",
                        owner="customer.location_capture",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "default-off capture controls, adjudicated capture ledger, "
                            "and customer prompt-snooze state"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.COORDINATOR_MANAGED,
                    boundary=(
                        "Each public command enters execute_owner_command exactly once "
                        "on a transaction-free portal session and commits address, "
                        "spatial, capture, audit, and event evidence atomically."
                    ),
                    locking=(
                        "The coordinator locks the target Subscriber before calling "
                        "transaction-neutral address, capture, or snooze participants."
                    ),
                    idempotency=(
                        "Address updates converge on one service Address; portal "
                        "confirmation and snooze submissions use one command identity "
                        "per deliberate customer action and are not transport-retried."
                    ),
                    retries=(
                        "The portal does not automatically retry commands; a customer "
                        "may explicitly resubmit after a mapped failure."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        *owner_command_boundary_error_codes(
                            "customer.portal_location_commands"
                        ),
                        "customer.portal_location_commands.invalid_scope",
                        "customer.portal_location_commands.subscriber_not_found",
                        "customer.portal_location_commands.capture_disabled",
                    ),
                    mapping_owner="customer portal location HTTP adapter",
                    fail_closed_on=(
                        "wrong command scope",
                        "missing Subscriber",
                        "disabled location-capture control",
                    ),
                ),
                events=EventContract(
                    event_types=(
                        "subscriber.service_location_updated.v1",
                        "subscriber.location_confirmed.v1",
                        "subscriber.location_prompt_snoozed.v1",
                    ),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "Version 1 carries canonical identifiers, bounded location "
                        "outcomes, and command provenance without customer address text."
                    ),
                    replay=(
                        "Service-address updates converge by target identity; capture "
                        "and snooze events replay consequences from their durable event "
                        "identity without repeating the command."
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner="customer portal route-level transaction completion",
                    new_owner="customer.portal_location_commands",
                    verification=(
                        "Portal location behavior tests and the adapter transaction "
                        "ownership architecture guard"
                    ),
                    cutover_gate=(
                        "Every customer portal location mutation delegates to a typed "
                        "coordinator on a transaction-free session"
                    ),
                    fallback_retirement=(
                        "Direct commit and rollback operations were removed from the "
                        "customer location adapter"
                    ),
                ),
                steward="customer experience platform",
                design_refs=(
                    "docs/designs/SUBSCRIBER_SERVICE_LOCATION_SOT.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/CODING_STANDARD.md",
                ),
                test_refs=(
                    "tests/test_customer_location_page.py",
                    "tests/architecture/test_adapter_transaction_ownership.py",
                ),
            ),
        ),
        SOTService(
            name="customer.branding",
            module="app.services.brand_profiles",
            owns=(
                "platform/reseller/organization brand profiles",
                "customer-facing brand precedence",
                "brand primary, secondary, and semantic UI color roles",
                "runtime web theme token generation",
                "legacy branding convergence",
            ),
            depends_on=("customer.identity_scope", "control.domain_settings"),
        ),
    ),
    entrypoints=(
        "app.web.customer",
        "app.api.me",
        "app.api.subscribers",
        "app.web.admin.customers",
        "mobile",
        "app.services.customer_portal_*",
        "app.services.crm_api",
    ),
    rule="Customer-facing surfaces resolve scope once through customer context "
    "and compose network/financial summaries through services. Clients "
    "consume service-status action hints instead of inferring restoration "
    "policy from subscription status or invoice rows, and consume usage "
    "totals with their server-owned provenance instead of reconstructing "
    "headlines from partial client data.",
    automation=AutomationDomainCapabilities(
        target_types=("customer.account",),
        triggers=(
            AutomationTriggerCapability(
                key="customer.account.status_changed",
                label="Customer account status changed",
                event_type="customer.account.status_changed",
                event_schema_version=1,
                entity_type="customer.account",
                tenant_id_field="tenant_id",
                entity_id_field="subscriber_id",
                fields=(
                    _CUSTOMER_STATUS_FIELD,
                    _CUSTOMER_PREVIOUS_STATUS_FIELD,
                    _CUSTOMER_ACTION_FIELD,
                ),
                author_permission="customer:read",
                runtime_enabled=True,
            ),
            AutomationTriggerCapability(
                key="customer.account.created",
                label="Customer account created",
                event_type="subscriber.created",
                event_schema_version=1,
                entity_type="customer.account",
                tenant_id_field="tenant_id",
                entity_id_field="subscriber_id",
                fields=(),
                author_permission="customer:read",
                runtime_enabled=True,
            ),
            AutomationTriggerCapability(
                key="customer.account.updated",
                label="Customer account updated",
                event_type="subscriber.updated",
                event_schema_version=1,
                entity_type="customer.account",
                tenant_id_field="tenant_id",
                entity_id_field="subscriber_id",
                fields=(),
                author_permission="customer:read",
                runtime_enabled=True,
            ),
            AutomationTriggerCapability(
                key="customer.account.suspended",
                label="Customer account suspended",
                event_type="subscriber.suspended",
                event_schema_version=1,
                entity_type="customer.account",
                tenant_id_field="tenant_id",
                entity_id_field="subscriber_id",
                fields=(),
                author_permission="customer:read",
                runtime_enabled=True,
            ),
            AutomationTriggerCapability(
                key="customer.account.reactivated",
                label="Customer account reactivated",
                event_type="subscriber.reactivated",
                event_schema_version=1,
                entity_type="customer.account",
                tenant_id_field="tenant_id",
                entity_id_field="subscriber_id",
                fields=(),
                author_permission="customer:read",
                runtime_enabled=True,
            ),
            AutomationTriggerCapability(
                key="customer.account.scheduled",
                label="Customer account scheduled evaluation",
                event_type="customer.account.scheduled",
                event_schema_version=1,
                entity_type="customer.account",
                tenant_id_field="tenant_id",
                entity_id_field="subscriber_id",
                fields=(_CUSTOMER_STATUS_FIELD,),
                author_permission="customer:read",
                runtime_enabled=True,
                scheduled=True,
                schedule_adapter_key="customer.account",
            ),
        ),
        actions=(
            AutomationActionCapability(
                key="customer.account.set_status",
                label="Apply customer account status action",
                entity_type="customer.account",
                command_owner="customer.account_status_actions",
                command_name="confirm_account_status_change",
                input_schema_version=1,
                inputs=(
                    AutomationActionInput(
                        key="action",
                        label="Action",
                        value_type=AutomationValueType.enum,
                        enum_values=(
                            "activate",
                            "unsuspend",
                            "suspend",
                            "block",
                            "disable",
                        ),
                    ),
                ),
                author_permission="customer:update",
                runtime_scope="one customer account",
                idempotency="tenant/customer/status/version",
                runtime_enabled=True,
            ),
        ),
        script_targets=(
            AutomationScriptTargetCapability(
                key="customer.account",
                label="Customer",
                entity_type="customer.account",
                client_events=("form.load", "field.change", "form.validate"),
                server_events=(
                    "customer.account.status_changed",
                    "subscriber.created",
                    "subscriber.updated",
                    "subscriber.suspended",
                    "subscriber.reactivated",
                ),
                read_permission="customer:read",
                write_permission="customer:update",
                tenant_id_field="tenant_id",
                entity_id_field="subscriber_id",
            ),
        ),
    ),
    custom_fields=CustomFieldDomainCapabilities(
        targets=(
            CustomFieldTargetCapability(
                key="subscriber",
                label="Subscribers",
                entity_id_type="uuid",
                read_permission="customer:read",
                write_permission="customer:update",
                create_permission="customer:write",
                detail_path_template="/admin/customers/person/{target_id}",
                maximum_active_fields=50,
            ),
        ),
        legacy_surfaces=(
            LegacyCustomFieldSurface(
                key="subscriber.operator_defined_fields",
                label="Legacy subscriber custom fields",
                owner_service="customer.accounts",
                management_path="/api/v1/subscribers/{target_id}/custom-fields",
                migration_state="retained_no_migration",
            ),
        ),
    ),
)
