"""Canonical SOT declarations for the network_access_control_plane domain."""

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
    ProjectionContract,
    ServiceContract,
    SOTService,
    TransactionContract,
    TransactionMode,
    owner_command_boundary_error_codes,
)
from app.services.sot_registry.captive_access_contracts import (
    SERVICES as CAPTIVE_ACCESS_SERVICES,
)
from app.services.sot_registry.domains.financial_access.test_connections import (
    ACTIONS as TEST_CONNECTION_ACTIONS,
)
from app.services.sot_registry.model import DomainSOT
from app.services.sot_registry.rate_switch_contract import (
    SERVICES as RATE_SWITCH_SERVICES,
)
from app.services.sot_registry.test_connection_contracts import (
    SERVICE as TEST_CONNECTION_SERVICE,
)
from app.services.sot_registry.test_connection_contracts import (
    TRIGGERS as TEST_CONNECTION_TRIGGERS,
)

DOMAIN = DomainSOT(
    domain="network_access_control_plane",
    setting_domains=("radius",),
    authentication_mechanisms=("radius",),
    services=(
        TEST_CONNECTION_SERVICE,
        SOTService(
            name="access.subscription_lifecycle",
            module="app.services.account_lifecycle",
            owns=(
                "enforcement lock lifecycle",
                "persisted access restriction intent",
                "subscription access-status transitions",
                "subscription pause episodes and independently releasable causes",
                "scheduled customer-vacation pause and resume evidence",
                "reviewed administrative pause and resume evidence",
                "prepaid pause-compensation entitlement evidence",
                "exact pause-duration billing-anchor adjustment",
                "subscription billing-anchor projection",
                "active subscription billing-anchor invariant",
                "subscriber access-status projection",
                "subscriber portal/account-active projection",
                "atomic account and child-service access projection",
                "sole persisted Subscription.access_state writes",
            ),
            depends_on=(
                "events.dispatcher",
                "financial.prepaid_enforcement_state",
                "financial.compensated_service_time",
            ),
            notes=(
                "Locks, subscriber status, subscriber account-active state, "
                "subscription status and every child access-state projection are "
                "derived under the lifecycle transaction. "
                "Adapters request a lifecycle command or reconciliation; they do not "
                "write the access-state projection. Subscription creation enters "
                "active state through this owner, and every service-period, grant, "
                "settlement, and reviewed-repair decision submits a typed, locked "
                "compare-and-set billing-anchor projection to its one writer. "
                "Expiry status transitions also use NO KEY UPDATE: status writers "
                "serialize while immutable bandwidth foreign-key references remain "
                "non-blocking. Its SELECT bypasses compiled caching to preserve the "
                "key_share flag omitted by pinned SQLAlchemy's cache traversal. "
                "Expiry audit, lock resolution, IP release, and access "
                "projections stay in the same lifecycle transaction. "
                "Only an explicit fixed-term end_at is eligible for terminal "
                "expiry. A due prepaid billing anchor is handled by renewal "
                "and financial enforcement, leaving existing suspended service "
                "and locks intact for payment recovery. "
                "When service history is terminal without an explicit account "
                "deletion, the derived account status remains login-capable "
                "(suspended); only the explicit account-deletion transition may "
                "project the account as canceled. "
                "That non-key projection uses a PostgreSQL NO KEY UPDATE lock: "
                "competing anchor writers serialize without blocking KEY SHARE "
                "foreign-key checks from concurrent observations. The typed "
                "operationally-current customer-health cohort policy lives in "
                "subscription_lifecycle_policy: a disabled or stopped service is "
                "historical only after its explicit end instant has passed. This "
                "read classification never transitions lifecycle state. Pending-to-active "
                "transitions invoke the typed PPPoE credential participant before the "
                "active status and activation event are staged. A pause preserves "
                "service configuration while denying access; resume releases one "
                "cause at a time and moves the billing anchor by the exact effective "
                "pause interval only after the final cause is released. For prepaid "
                "service it first stages one zero-value ServiceEntitlement linked "
                "uniquely to the pause episode, preserving paid invoice periods and "
                "failing closed when canonical coverage evidence is ambiguous."
                " Customer vacation holds use the same pause episode owner with a "
                "typed customer cause and scheduled resume instant; they never "
                "create an enforcement lock or project the service as suspended."
                " Administrative Pause uses the typed administrative cause and "
                "extends the billing anchor by exact elapsed pause time on resume; "
                "Suspend is an enforcement lock that stops access and future "
                "recurring billing without preserving unused period time."
                " Each lock persists the requested treatment "
                "(requested_access_mode) and the effective one (access_mode); "
                "reevaluate_enforcement_lock_access_modes is the only post-"
                "creation writer of access_mode, called by "
                "access.captive_access_policy_change, and never raises a lock "
                "above its request."
            ),
        ),
        SOTService(
            name="access.prepaid_expiry_lock_repair",
            module="app.services.prepaid_expiry_lock_repair",
            owns=("reviewed expiry-cleared prepaid lock recovery",),
            depends_on=(
                "access.subscription_lifecycle",
                "access.walled_garden_policy",
                "financial.prepaid_service_coverage",
            ),
            notes=(
                "This coordinator admits an operator-reviewed exact historical "
                "prepaid lock resolved by expiry only when its subscription "
                "remains suspended, due, and uncovered. It locks and rechecks "
                "the fingerprint, then asks access.subscription_lifecycle to "
                "recreate that one prepaid lock. It never moves money, grants "
                "coverage, clears other holds, or changes terminal state."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="reviewed expiry-cleared prepaid lock recovery",
                        role=OwnerRole.APPLICATION_COORDINATOR,
                        input_names=(
                            "reviewed exact-lock repair command",
                            "canonical subscription and account state",
                            "historical expiry-resolved enforcement lock",
                            "current prepaid service coverage",
                            "current restriction policy",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="reviewed exact-lock repair command",
                        owner="access.prepaid_expiry_lock_repair",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "Operator-selected subscription and historical lock IDs, "
                            "as-of, fingerprint, actor, reason, and idempotency key"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical subscription and account state",
                        owner="access.subscription_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Locked Subscription and Subscriber lifecycle state",
                    ),
                    AuthorityInput(
                        name="historical expiry-resolved enforcement lock",
                        owner="access.subscription_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Exact inactive prepaid EnforcementLock with "
                            "resolved_by=expired and resolved_at evidence"
                        ),
                    ),
                    AuthorityInput(
                        name="current prepaid service coverage",
                        owner="financial.prepaid_service_coverage",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="Current entitlement and applied-grant classification",
                    ),
                    AuthorityInput(
                        name="current restriction policy",
                        owner="access.walled_garden_policy",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "Current per-subscription captive or hard-reject "
                            "decision for a financial suspension request"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.COORDINATOR_MANAGED,
                    boundary=(
                        "One public owner command holds the root transaction; "
                        "the lifecycle lock participant only stages and flushes."
                    ),
                    locking=(
                        "Lock account, subscription, and selected historical lock "
                        "before fingerprint recheck and prepaid lock creation."
                    ),
                    idempotency=(
                        "Historical lock ID, operator key and preview fingerprint "
                        "determine the repair source; an exact replay returns its "
                        "active lock and a conflicting prepaid lock blocks repair."
                    ),
                    retries=(
                        "Retry transient database failures with the same key; "
                        "changed or ambiguous evidence needs a fresh preview."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        *owner_command_boundary_error_codes(
                            "access.prepaid_expiry_lock_repair"
                        ),
                        "access.prepaid_expiry_lock_repair.naive_as_of",
                        "access.prepaid_expiry_lock_repair.future_as_of",
                        "access.prepaid_expiry_lock_repair.stale_as_of",
                        "access.prepaid_expiry_lock_repair.invalid_discovery",
                        "access.prepaid_expiry_lock_repair.idempotency_required",
                        "access.prepaid_expiry_lock_repair.invalid_preview_fingerprint",
                        "access.prepaid_expiry_lock_repair.stale_preview",
                        "access.prepaid_expiry_lock_repair.repair_blocked",
                    ),
                    mapping_owner="reviewed lock-repair CLI adapter",
                    fail_closed_on=(
                        "missing or ambiguous historical expiry lock",
                        "covered or unresolved current prepaid service",
                        "changed restriction policy or network readiness",
                        "terminal or non-prepaid subscription",
                        "changed preview fingerprint",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="access.prepaid_expiry_lock_repair",
                    verification=(
                        "Exact-lock preview, stale-preview, replay, payment "
                        "eligibility, and unrelated-lock preservation tests"
                    ),
                ),
                steward="billing and network access operations",
                design_refs=(
                    "docs/FINANCIAL_ACCESS_ENFORCEMENT.md",
                    "docs/runbooks/PREPAID_EXPIRY_LOCK_REPAIR.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_prepaid_expiry_lock_repair.py",
                    "tests/architecture/test_prepaid_expiry_lock_repair_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="access.subscription_lifecycle_evidence",
            module="app.services.subscription_lifecycle_evidence",
            owns=(
                "immutable subscription lifecycle transition evidence",
                "period-scoped subscription lifecycle evidence history",
            ),
            depends_on=(
                "access.subscription_lifecycle",
                "events.dispatcher",
            ),
            notes=(
                "The subscription lifecycle owner applies status and invokes this "
                "flush-only participant in the same transaction. Effective time, "
                "recorded time, admitted source, source identity and fingerprint "
                "are all required before a row can support a contractual period. "
                "A RESTRICT parent link retains subscription identity, so catalog "
                "deletion cannot erase evidence or its scored-period lineage. "
                "Legacy rows and asynchronous event observations remain diagnostic; "
                "prospective baselines repair coverage without inventing history."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="immutable subscription lifecycle transition evidence",
                        role=OwnerRole.AUTHORITATIVE_RECORD,
                        input_names=(
                            "canonical subscription lifecycle state",
                            "typed lifecycle command evidence",
                        ),
                        canonical_writer="access.subscription_lifecycle_evidence",
                    ),
                    ConcernContract(
                        name="period-scoped subscription lifecycle evidence history",
                        role=OwnerRole.RESOLVER,
                        input_names=("immutable subscription lifecycle evidence rows",),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="canonical subscription lifecycle state",
                        owner="access.subscription_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "The locked Subscription row after the lifecycle owner "
                            "has applied its reviewed status transition"
                        ),
                    ),
                    AuthorityInput(
                        name="typed lifecycle command evidence",
                        owner="access.subscription_lifecycle",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "CommandContext actor, scope, reason, command identity, "
                            "correlation and idempotency evidence plus an aware "
                            "effective instant"
                        ),
                    ),
                    AuthorityInput(
                        name="immutable subscription lifecycle evidence rows",
                        owner="access.subscription_lifecycle_evidence",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Append-only subscription_lifecycle_events admitted by "
                            "source, grade, identity, effective and recorded times, "
                            "and fingerprint"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.PARTICIPANT,
                    boundary=(
                        "The lifecycle, catalog-creation, or reviewed recovery owner "
                        "controls completion; this participant validates, appends, "
                        "and flushes only."
                    ),
                    locking=(
                        "The parent owner locks or exclusively creates the "
                        "Subscription before applying status and appending evidence; "
                        "the source-identity unique constraint arbitrates retries."
                    ),
                    idempotency=(
                        "One (evidence_source, source_id) stores one exact fingerprint; "
                        "an identical replay returns the row and changed material "
                        "fails closed."
                    ),
                    retries=(
                        "A database collision is retried only by rerunning the complete "
                        "parent owner transaction, which re-reads the winner and proves "
                        "replay or conflict."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "access.subscription_lifecycle_evidence.naive_effective_at",
                        "access.subscription_lifecycle_evidence.untrusted_source",
                        "access.subscription_lifecycle_evidence.untrusted_grade",
                        "access.subscription_lifecycle_evidence.no_state_change",
                        "access.subscription_lifecycle_evidence.baseline_has_from_status",
                        (
                            "access.subscription_lifecycle_evidence."
                            "incomplete_replay_state"
                        ),
                        "access.subscription_lifecycle_evidence.idempotency_conflict",
                        (
                            "access.subscription_lifecycle_evidence."
                            "subscription_not_found"
                        ),
                        "access.subscription_lifecycle_evidence.status_not_applied",
                        (
                            "access.subscription_lifecycle_evidence."
                            "invalid_baseline_source"
                        ),
                    ),
                    mapping_owner=(
                        "subscription lifecycle, catalog creation, and reviewed "
                        "recovery owners"
                    ),
                    fail_closed_on=(
                        "untrusted source or grade",
                        "missing or naive effective time",
                        "status not yet applied",
                        "source identity reused for different evidence",
                        "subscription deletion with retained lifecycle evidence",
                    ),
                ),
                events=EventContract(
                    event_types=(
                        "subscription.created",
                        "subscription.activated",
                        "subscription.suspended",
                        "subscription.resumed",
                        "subscription.disabled",
                        "subscription.expired",
                        "subscription.canceled",
                    ),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "Lifecycle events remain transport consequences of the status "
                        "owner; they are never an evidence ingestion path."
                    ),
                    replay=(
                        "Evidence replay is resolved from its database source identity "
                        "and fingerprint; event redelivery creates no lifecycle row."
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    new_owner="access.subscription_lifecycle_evidence",
                    old_owner=(
                        "generic lifecycle CRUD plus asynchronous lifecycle-event "
                        "handler reconstruction using handler time"
                    ),
                    verification=(
                        "Behavior, architecture, append-only PostgreSQL, and fresh plus "
                        "incremental migration tests prove admission and period coverage."
                    ),
                    cutover_gate=(
                        "All lifecycle status paths append admitted evidence or an "
                        "explicit prospective baseline in their owning transaction."
                    ),
                    fallback_retirement=(
                        "Generic creation and event-handler writes are removed; legacy "
                        "rows remain immutable and explicitly unsupported."
                    ),
                ),
                steward="Access lifecycle and customer service-level owners",
                design_refs=("docs/designs/OUTAGE_SLA_SPINE.md",),
                test_refs=(
                    "tests/test_subscription_lifecycle_evidence.py",
                    "tests/test_subscription_lifecycle_history.py",
                    "tests/integration/test_lifecycle_events_append_only_postgres.py",
                    "tests/integration/test_lifecycle_evidence_authority_migration.py",
                ),
            ),
        ),
        SOTService(
            name="access.pppoe_credentials",
            module="app.services.pppoe_credentials",
            owns=(
                "canonical PPPoE access credential identity and secret",
                "subscription PPPoE login projection",
            ),
            depends_on=(
                "access.subscription_lifecycle",
                "control.settings_spec",
                "customer.accounts",
                "events.dispatcher",
                "secrets.credential_crypto",
                "service_intent.catalog_policy",
            ),
            notes=(
                "This typed, flush-only participant ensures one active credential for "
                "an exact subscriber and optional subscription. Activation invokes it "
                "before staging active status, so missing credentials fail closed and "
                "subscription.login always follows the bound credential. Secrets never "
                "leave the owner outcome or enter events and logs."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="canonical PPPoE access credential identity and secret",
                        role=OwnerRole.AUTHORITATIVE_RECORD,
                        input_names=(
                            "canonical subscriber identity",
                            "canonical subscription lifecycle state",
                            "catalog-linked target RADIUS profile",
                            "PPPoE credential generation settings",
                            "credential encryption policy",
                            "typed PPPoE credential command",
                        ),
                        canonical_writer="access.pppoe_credentials",
                    ),
                    ConcernContract(
                        name="subscription PPPoE login projection",
                        role=OwnerRole.PROJECTION_WRITER,
                        input_names=(
                            "canonical PPPoE credential record",
                            "canonical subscription lifecycle state",
                        ),
                        canonical_writer="access.pppoe_credentials",
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="canonical subscriber identity",
                        owner="customer.accounts",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Locked Subscriber identity and canonical subscriber number",
                    ),
                    AuthorityInput(
                        name="canonical subscription lifecycle state",
                        owner="access.subscription_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Locked Subscription identity, subscriber, status, and profile",
                    ),
                    AuthorityInput(
                        name="catalog-linked target RADIUS profile",
                        owner="service_intent.catalog_policy",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Optional active RadiusProfile selected for the subscription",
                    ),
                    AuthorityInput(
                        name="PPPoE credential generation settings",
                        owner="control.settings_spec",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Typed username sequence and password-length settings",
                    ),
                    AuthorityInput(
                        name="credential encryption policy",
                        owner="secrets.credential_crypto",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Application credential encryption boundary",
                    ),
                    AuthorityInput(
                        name="typed PPPoE credential command",
                        owner="access.pppoe_credentials",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "Exact subscriber, optional subscription, and optional profile "
                            "UUIDs admitted by the coordinating owner"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical PPPoE credential record",
                        owner="access.pppoe_credentials",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "The active AccessCredential row bound to the exact subscriber "
                            "and service"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.PARTICIPANT,
                    boundary=(
                        "The lifecycle, catalog, or provisioning coordinator owns "
                        "completion; this participant locks, stages, and flushes only."
                    ),
                    locking=(
                        "Lock the target subscription and existing exact or legacy active "
                        "credential before reuse, binding, or creation."
                    ),
                    idempotency=(
                        "An existing exact active credential is reused without rotating its "
                        "secret; one legacy unbound credential is deterministically bound."
                    ),
                    retries=(
                        "Retry only through the coordinating command; identity, profile, "
                        "and username ambiguity fail closed."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "access.pppoe_credentials.radius_profile_unavailable",
                        "access.pppoe_credentials.subscriber_missing",
                        "access.pppoe_credentials.subscriber_mismatch",
                        "access.pppoe_credentials.subscription_missing",
                        "access.pppoe_credentials.username_conflict",
                        "access.pppoe_credentials.username_unavailable",
                    ),
                    mapping_owner="subscription lifecycle and provisioning adapters",
                    fail_closed_on=(
                        "missing subscriber or missing or mismatched subscription",
                        "missing or inactive RADIUS profile",
                        "unavailable or conflicting username",
                    ),
                ),
                events=EventContract(
                    event_types=("access_credential.ensured",),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "Version 1 contains credential, subscriber, service, profile, "
                        "and disposition identifiers only; username and secret are omitted."
                    ),
                    replay=(
                        "Exact unchanged credentials emit no second event; coordinating "
                        "command idempotency prevents duplicate mutation events."
                    ),
                ),
                projections=(
                    ProjectionContract(
                        name="subscription PPPoE login projection",
                        input_names=(
                            "canonical PPPoE credential record",
                            "canonical subscription lifecycle state",
                        ),
                        writer="access.pppoe_credentials",
                        freshness="Updated in the credential participant transaction",
                        stale_behavior="Activation fails before active status is staged",
                        drift_signal=(
                            "Subscription.login differs from the exact active bound "
                            "AccessCredential.username"
                        ),
                        rebuild_operation=(
                            "Replay EnsurePppoeCredentialCommand for the exact service"
                        ),
                        repair_owner="access.pppoe_credentials",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.SHADOWING,
                    new_owner="access.pppoe_credentials",
                    old_owner=(
                        "generic AccessCredential CRUD and external credential import "
                        "paths outside subscription activation"
                    ),
                    verification=(
                        "Focused lifecycle and credential tests prove exact binding, "
                        "idempotent reuse, login projection, and fail-closed activation."
                    ),
                    cutover_gate=(
                        "All subscription activation, catalog, and sales provisioning "
                        "callers use EnsurePppoeCredentialCommand."
                    ),
                    fallback_retirement=(
                        "The untyped auto_generate_pppoe_credential boundary and "
                        "create-form activation fallback are removed in this slice; "
                        "remaining generic credential CRUD and import writers require a "
                        "separate reviewed credential-lifecycle migration."
                    ),
                ),
                steward="network access",
                design_refs=(
                    "docs/designs/PROVISIONING_LIFECYCLE_SOT.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_pppoe_auto_generation.py",
                    "tests/test_web_catalog_subscriptions.py",
                    "tests/architecture/test_pppoe_activation_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="access.credential_binding",
            module="app.services.access_credential_binding",
            owns=("access credential subscription and RADIUS-profile binding",),
            depends_on=(
                "access.subscription_lifecycle",
                "access.pppoe_credentials",
                "service_intent.catalog_policy",
                "events.dispatcher",
            ),
            notes=(
                "This flush-only participant changes only the service/profile "
                "binding of one existing active credential. Username and secret "
                "authority remain unchanged; RADIUS tables remain projections."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name=(
                            "access credential subscription and RADIUS-profile binding"
                        ),
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=(
                            "canonical subscriber access credential",
                            "canonical subscription lifecycle state",
                            "catalog-linked target RADIUS profile",
                            "typed credential binding command evidence",
                        ),
                        canonical_writer="access.credential_binding",
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="canonical subscriber access credential",
                        owner="access.pppoe_credentials",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Active AccessCredential identity, subscriber, username, "
                            "and secret state"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical subscription lifecycle state",
                        owner="access.subscription_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Locked Subscription identity, subscriber, and status",
                    ),
                    AuthorityInput(
                        name="catalog-linked target RADIUS profile",
                        owner="service_intent.catalog_policy",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "Exact active subscription override or unambiguous active "
                            "OfferRadiusProfile link"
                        ),
                    ),
                    AuthorityInput(
                        name="typed credential binding command evidence",
                        owner="access.credential_binding",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Exact credential, subscriber, target subscription, and "
                            "profile identifiers admitted only inside the active "
                            "subscription-correction owner command"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.PARTICIPANT,
                    boundary=(
                        "The subscription-correction coordinator owns completion; "
                        "this participant locks, stages an event, and flushes only."
                    ),
                    locking=(
                        "Lock the selected AccessCredential after the coordinator "
                        "locks both subscription rows in stable UUID order."
                    ),
                    idempotency=(
                        "Assigning the same target subscription and profile is a "
                        "deterministic no-drift write and emits the reviewed evidence "
                        "only within the parent correction."
                    ),
                    retries=(
                        "Retry only through the parent correction idempotency key; "
                        "missing, inactive, or changed binding evidence fails closed."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "access.credential_binding.coordinator_required",
                        "access.credential_binding.credential_missing",
                        "access.credential_binding.account_mismatch",
                        "access.credential_binding.radius_profile_inactive",
                    ),
                    mapping_owner="admin catalog subscription correction adapter",
                    fail_closed_on=(
                        "missing or inactive credential",
                        "subscriber mismatch",
                        "missing or inactive target profile",
                        "call outside the named coordinator transaction",
                    ),
                ),
                events=EventContract(
                    event_types=("access_credential.binding_changed",),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "Version 1 contains credential and binding identifiers only; "
                        "it never contains the credential secret."
                    ),
                    replay=(
                        "The parent correction idempotency reservation reproduces the "
                        "same binding outcome without a second transition."
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    new_owner="access.credential_binding",
                    old_owner=(
                        "generic AccessCredentials.update followed by an uncommitted "
                        "best-effort RADIUS synchronization"
                    ),
                    verification=(
                        "Correction behavior and architecture tests prove exact binding, "
                        "flush-only transaction participation, and secret-safe events."
                    ),
                    cutover_gate=(
                        "Mistaken-subscription repair uses only this typed participant."
                    ),
                    fallback_retirement=(
                        "The correction UI and coordinator never call generic credential "
                        "CRUD or write AccessCredential binding fields directly."
                    ),
                ),
                steward="network access",
                design_refs=(
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/UI_INFORMATION_AND_ACTION_STANDARD.md",
                ),
                test_refs=(
                    "tests/test_subscription_correction.py",
                    "tests/architecture/test_subscription_correction_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="access.subscription_correction",
            module="app.services.subscription_correction",
            owns=("atomic mistaken-subscription correction coordination",),
            depends_on=(
                "access.subscription_lifecycle",
                "access.credential_binding",
                "access.fup_runtime_state",
                "access.radius_projection",
                "financial.invoices",
                "service_intent.catalog_policy",
                "events.dispatcher",
            ),
            notes=(
                "The reviewed coordinator never guesses the correct plan and never "
                "hard-deletes history. It fails closed on billing history or ambiguous "
                "credential/profile evidence, active target locks, or malformed legacy "
                "served-IP projection evidence, then commits lifecycle, binding, FUP, "
                "and durable event evidence once. It validates but never writes IP "
                "projection fields."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="atomic mistaken-subscription correction coordination",
                        role=OwnerRole.APPLICATION_COORDINATOR,
                        input_names=(
                            "canonical subscription lifecycle state",
                            "canonical access credential binding",
                            "canonical FUP runtime state",
                            "canonical invoice-line history",
                            "catalog-linked target RADIUS profile",
                            "reviewed correction preview",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="canonical subscription lifecycle state",
                        owner="access.subscription_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Locked mistaken and target Subscription rows and locks; "
                            "legacy served-IP scalars are checked only as non-authoritative "
                            "resume-provisioning evidence pending explicit IPv6 projection "
                            "ownership"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical access credential binding",
                        owner="access.credential_binding",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Exactly one active subscriber credential and its current "
                            "subscription/profile binding"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical FUP runtime state",
                        owner="access.fup_runtime_state",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Per-subscription FupState rows and active lock evidence",
                    ),
                    AuthorityInput(
                        name="canonical invoice-line history",
                        owner="financial.invoices",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Any InvoiceLine record linked to the mistaken subscription"
                        ),
                    ),
                    AuthorityInput(
                        name="catalog-linked target RADIUS profile",
                        owner="service_intent.catalog_policy",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "Exact active subscription override or one active offer profile"
                        ),
                    ),
                    AuthorityInput(
                        name="reviewed correction preview",
                        owner="access.subscription_correction",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Server-calculated fingerprint over both subscriptions, "
                            "credential, profile, FUP, locks, and invoice evidence"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.COORDINATOR_MANAGED,
                    boundary=(
                        "The public command enters execute_owner_command once on a "
                        "transaction-free session; lifecycle, credential-binding, and "
                        "FUP participants flush and the coordinator commits once."
                    ),
                    locking=(
                        "Lock both Subscription rows in stable UUID order, then the one "
                        "active credential and FUP states; revalidate the preview before writes."
                    ),
                    idempotency=(
                        "A scoped idempotency key stores the reviewed preview fingerprint; "
                        "same-input retry returns the original binding while key reuse with "
                        "different evidence fails closed."
                    ),
                    retries=(
                        "Preview drift and business ambiguity require operator re-review; "
                        "transient transaction failures may retry with the same key."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "access.subscription_correction.invalid_active_subscription_id",
                        "access.subscription_correction.invalid_target_subscription_id",
                        "access.subscription_correction.invalid_idempotency_key",
                        "access.subscription_correction.same_subscription",
                        "access.subscription_correction.subscription_not_found",
                        "access.subscription_correction.account_mismatch",
                        "access.subscription_correction.active_subscription_required",
                        "access.subscription_correction.target_not_restorable",
                        "access.subscription_correction.target_not_prior",
                        "access.subscription_correction.billing_approval_required",
                        "access.subscription_correction.account_lifecycle_override",
                        "access.subscription_correction.financial_history_present",
                        "access.subscription_correction.credential_missing",
                        "access.subscription_correction.credential_ambiguous",
                        "access.subscription_correction.credential_binding_conflict",
                        "access.subscription_correction.credential_username_missing",
                        "access.subscription_correction.target_login_missing",
                        "access.subscription_correction.credential_target_login_mismatch",
                        "access.subscription_correction.credential_active_login_mismatch",
                        "access.subscription_correction.radius_profile_missing",
                        "access.subscription_correction.radius_profile_ambiguous",
                        "access.subscription_correction.radius_profile_inactive",
                        "access.subscription_correction.radius_profile_speed_invalid",
                        (
                            "access.subscription_correction."
                            "radius_profile_speed_unconfigured"
                        ),
                        "access.subscription_correction.active_ipv4_invalid",
                        "access.subscription_correction.active_ipv6_invalid",
                        "access.subscription_correction.target_ipv4_invalid",
                        "access.subscription_correction.target_ipv6_invalid",
                        (
                            "access.subscription_correction."
                            "target_enforcement_lock_present"
                        ),
                        "access.subscription_correction.preview_changed",
                        "access.subscription_correction.correction_ineligible",
                        "access.subscription_correction.correction_not_applied",
                        "access.subscription_correction.idempotency_conflict",
                        "access.subscription_correction.replay_state_missing",
                    )
                    + owner_command_boundary_error_codes(
                        "access.subscription_correction"
                    ),
                    mapping_owner="admin catalog subscription correction adapter",
                    fail_closed_on=(
                        "changed preview evidence",
                        "any existing invoice line",
                        "ambiguous credential or target profile",
                        "missing or mismatched PPPoE identity",
                        "unconfigured target speed or malformed served-IP projection",
                        "active enforcement lock on the target subscription",
                        "account/subscription mismatch or lifecycle override",
                    ),
                ),
                events=EventContract(
                    event_types=("subscription.correction_applied",),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "Version 1 names the replaced and restored subscriptions, "
                        "credential/profile identifiers, cleared FUP scopes, and preview "
                        "fingerprint without secrets or customer identity data."
                    ),
                    replay=(
                        "The scoped idempotency record prevents duplicate correction; "
                        "lifecycle and RADIUS reconcilers remain independently idempotent."
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    new_owner="access.subscription_correction",
                    old_owner=(
                        "separate admin cancel/restore clicks plus manual credential, "
                        "profile, FUP, and RADIUS repair"
                    ),
                    verification=(
                        "Focused preview, transaction rollback, idempotency, UI, event, "
                        "and architecture tests plus staging acceptance."
                    ),
                    cutover_gate=(
                        "The correction action appears only for an active subscription "
                        "with an explicit restorable sibling and executes this owner; "
                        "generic restore previews reject a same-login active sibling."
                    ),
                    fallback_retirement=(
                        "No correction route performs direct ORM writes or generic CRUD; "
                        "financially linked subscriptions remain blocked for finance review."
                    ),
                ),
                steward="network access and billing operations",
                design_refs=(
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/UI_INFORMATION_AND_ACTION_STANDARD.md",
                ),
                test_refs=(
                    "tests/test_subscription_correction.py",
                    "tests/test_subscription_lifecycle_ui.py",
                    "tests/playwright/e2e/test_subscription_correction.py",
                    "tests/architecture/test_subscription_correction_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="access.event_policy",
            module="app.services.enforcement_event_policy",
            owns=(
                "event-driven enforcement feature policy",
                "FUP enforcement action settings",
            ),
            depends_on=(
                "access.fup_enforcement_sweep",
                "control.settings_spec",
            ),
            notes=(
                "Resolves canonical settings and typed usage-exhausted action "
                "evidence. Invoice-overdue events are observations only; the "
                "financial dunning owner decides their consequences."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="event-driven enforcement feature policy",
                        role=OwnerRole.EVENT_POLICY,
                        input_names=("canonical RADIUS event settings",),
                    ),
                    ConcernContract(
                        name="FUP enforcement action settings",
                        role=OwnerRole.EVENT_POLICY,
                        input_names=(
                            "canonical FUP event settings",
                            "usage-exhausted action evidence",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="canonical RADIUS event settings",
                        owner="control.settings_spec",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "typed radius.group_routing_enabled and "
                            "radius.refresh_sessions_on_profile_change values"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical FUP event settings",
                        owner="control.settings_spec",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "typed usage.fup_action and "
                            "usage.fup_throttle_radius_profile_id values"
                        ),
                    ),
                    AuthorityInput(
                        name="usage-exhausted action evidence",
                        owner="access.fup_enforcement_sweep",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "versioned usage.exhausted event action emitted from the "
                            "canonical FUP sweep decision"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary=(
                        "Caller creates and closes the session; typed policy "
                        "resolvers read canonical settings and perform no writes or "
                        "transaction completion."
                    ),
                    locking=(
                        "No row lock; each decision reflects the canonical settings "
                        "snapshot visible to the caller transaction."
                    ),
                    idempotency=(
                        "The same typed action evidence and visible settings snapshot "
                        "produce the same policy outcome."
                    ),
                    retries=(
                        "Adapters may retry transient setting reads. Invalid or "
                        "incomplete policy evidence is terminal until corrected."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "access.event_policy.invalid_boolean_setting",
                        "access.event_policy.invalid_requested_fup_action",
                        "access.event_policy.invalid_configured_fup_action",
                        "access.event_policy.throttle_profile_required",
                        "access.event_policy.invalid_throttle_profile_id",
                        "access.event_policy.invalid_throttle_decision",
                        "access.event_policy.subscription_required",
                    ),
                    mapping_owner=("event dispatcher and RADIUS projection adapters"),
                    fail_closed_on=(
                        "invalid event action evidence",
                        "invalid canonical boolean or action settings",
                        # An ABSENT global throttle profile is not fail-closed:
                        # it is the fallback, and the per-subscriber derived
                        # profile is the primary path. Only an invalid value,
                        # or a throttle that can be derived from neither, fails.
                        "invalid throttle RADIUS profile evidence",
                        "no derivable throttle rate and no configured fallback",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner=(
                        "string-based enforcement helpers with duplicated setting "
                        "defaults and silent missing-profile no-op behavior"
                    ),
                    new_owner="access.event_policy",
                    verification=(
                        "Typed policy, invalid-input, missing-profile, caller, and "
                        "architecture tests."
                    ),
                    cutover_gate=(
                        "Enforcement event and RADIUS projection callers consume "
                        "typed decisions only."
                    ),
                    fallback_retirement=(
                        "Primitive helper returns, duplicated defaults, permissive "
                        "invalid-action fallback, and silent throttle no-op are "
                        "removed."
                    ),
                ),
                steward="network access",
                design_refs=(
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/designs/SOT_CODING_STANDARDS_REFACTOR.md",
                ),
                test_refs=(
                    "tests/test_enforcement_event_policy.py",
                    "tests/test_events_enforcement_services.py",
                    "tests/test_radius_shadow_handler_integration.py",
                    "tests/architecture/test_enforcement_event_policy_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="access.walled_garden_policy",
            module="app.services.walled_garden_policy",
            owns=(
                "captive safety rails",
                "captive network readiness",
                "effective hard-reject/captive restriction",
                "most-restrictive-active-lock resolution",
            ),
            depends_on=(
                "access.subscription_lifecycle",
                "access.captive_access_policy",
                "access.captive_router_gate",
                "control.settings_spec",
                "customer.accounts",
                "customer.identity_scope",
            ),
            notes=(
                "Hard reject is the fail-closed default. Captive access for a "
                "subscription requires a captive request, the fixed safety rails "
                "(customer principal, active service-eligible account, non-"
                "terminal service), an allow from access.captive_access_policy, "
                "ready network settings, every serving router ready per "
                "access.captive_router_gate, and no more-restrictive active lock."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="captive safety rails",
                        role=OwnerRole.POLICY,
                        input_names=(
                            "canonical subscriber access identity",
                            "canonical subscription lifecycle state",
                            "captive restriction protocol",
                        ),
                    ),
                    ConcernContract(
                        name="captive network readiness",
                        role=OwnerRole.POLICY,
                        input_names=(
                            "canonical captive network settings",
                            "captive restriction protocol",
                        ),
                    ),
                    ConcernContract(
                        name="effective hard-reject/captive restriction",
                        role=OwnerRole.POLICY,
                        input_names=(
                            "canonical subscriber access identity",
                            "canonical reseller scope",
                            "canonical captive network settings",
                            "canonical enforcement locks",
                            "captive access policy resolution",
                            "serving-router walled-garden readiness",
                            "captive restriction protocol",
                        ),
                    ),
                    ConcernContract(
                        name="most-restrictive-active-lock resolution",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "canonical subscription lifecycle state",
                            "canonical enforcement locks",
                            "captive restriction protocol",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="canonical subscriber access identity",
                        owner="customer.accounts",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "Subscriber user type, active and lifecycle state, "
                            "and explicit category evidence"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical reseller scope",
                        owner="customer.identity_scope",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "active Reseller relationship with explicit direct-house "
                            "classification"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical captive network settings",
                        owner="control.settings_spec",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "typed radius.captive_redirect_enabled, captive_portal_ip, "
                            "and captive_portal_url values"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical subscription lifecycle state",
                        owner="access.subscription_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Subscription identity, account, and lifecycle status",
                    ),
                    AuthorityInput(
                        name="canonical enforcement locks",
                        owner="access.subscription_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=("active per-subscription EnforcementLock access modes"),
                    ),
                    AuthorityInput(
                        name="captive access policy resolution",
                        owner="access.captive_access_policy",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "per-subscription rule resolution: account > "
                            "customer_set > plan_family > global, deny beats "
                            "allow, default deny"
                        ),
                    ),
                    AuthorityInput(
                        name="serving-router walled-garden readiness",
                        owner="access.captive_router_gate",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "every router serving the subscription is ready "
                            "per access.walled_garden_router_readiness"
                        ),
                    ),
                    AuthorityInput(
                        name="captive restriction protocol",
                        owner="access.walled_garden_policy",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "typed reason vocabulary, eligibility statuses, HTTPS "
                            "portal requirement, and most-restrictive-wins ordering"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary=(
                        "Caller creates and closes the session; the policy reads "
                        "canonical account, lock, and setting evidence without writes "
                        "or transaction completion."
                    ),
                    locking=(
                        "No row lock; callers requiring a command decision lock source "
                        "state before invoking the policy. Read projections reflect the "
                        "visible active-lock snapshot."
                    ),
                    idempotency=(
                        "The same requested mode and visible account, reseller, lock, "
                        "and network-setting snapshot produce the same typed decision."
                    ),
                    retries=(
                        "Transient reads may be retried. Missing, stale, invalid, or "
                        "ambiguous captive evidence deterministically resolves to hard "
                        "reject and needs no retry."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(),
                    mapping_owner=(
                        "financial, lifecycle, event, RADIUS, and status adapters"
                    ),
                    fail_closed_on=(
                        "non-customer principal or inactive/ineligible account",
                        "no allow rule (default deny) or a winning deny rule",
                        "disabled or invalid captive network settings",
                        "unresolved or not-ready serving router",
                        "terminal subscription state or ambiguous active locks",
                        "a request without subscription scope",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner=(
                        "raw captive account flags and caller-local restriction "
                        "interpretation"
                    ),
                    new_owner="access.walled_garden_policy",
                    verification=(
                        "Safety-rail, policy-precedence, network readiness, "
                        "router-gate, terminal status, most-restrictive-lock, "
                        "RADIUS projection, and architecture tests."
                    ),
                    cutover_gate=(
                        "Financial, event, RADIUS, connectivity, and service-status "
                        "callers consume the canonical typed decision."
                    ),
                    fallback_retirement=(
                        "Raw opt-in authority, caller-local captive readiness, and "
                        "permissive missing-evidence fallbacks are removed."
                    ),
                ),
                steward="network access",
                design_refs=(
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/audits/BILLING_SOT_AUDIT_2026-07-12.md",
                    "docs/designs/SOT_CODING_STANDARDS_REFACTOR.md",
                ),
                test_refs=(
                    "tests/test_walled_garden_policy.py",
                    "tests/test_captive_access_policy.py",
                    "tests/test_radius_shadow_handler_integration.py",
                    "tests/architecture/test_grace_walled_garden_ownership.py",
                    "tests/architecture/test_walled_garden_policy_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="access.walled_garden_router_module",
            module="app.services.walled_garden_router_module",
            owns=(
                "versioned walled-garden RouterOS module desired configuration",
                "walled-garden allowed-resource address-list projection",
                "legacy suspended-quarantine retirement worklist",
            ),
            depends_on=(
                "control.settings_spec",
                "network.routeros_sot",
            ),
            notes=(
                "Pure renderer. Every element carries a dotmac-wg:v1:<element> "
                "comment tag; the operator script removes and re-adds only "
                "those tags. Allowed resources are named, individually enabled "
                "entries in radius.walled_garden_allowed_resources (validated on "
                "every settings write); the portal entry is derived from "
                "captive_portal_url/captive_portal_ip and always present. Legacy "
                "hand-made quarantine rules are returned as a typed retirement "
                "worklist and never removed by this owner. It does not connect "
                "to routers and has no push wiring."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name=(
                            "versioned walled-garden RouterOS module desired "
                            "configuration"
                        ),
                        role=OwnerRole.POLICY,
                        input_names=(
                            "canonical captive network settings",
                            "canonical suspended address-list name",
                            "walled-garden module protocol",
                        ),
                    ),
                    ConcernContract(
                        name="walled-garden allowed-resource address-list projection",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "canonical captive network settings",
                            "canonical walled-garden allowed resources",
                            "walled-garden module protocol",
                        ),
                    ),
                    ConcernContract(
                        name="legacy suspended-quarantine retirement worklist",
                        role=OwnerRole.POLICY,
                        input_names=("walled-garden module protocol",),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="canonical captive network settings",
                        owner="control.settings_spec",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="typed radius.captive_portal_url and captive_portal_ip",
                    ),
                    AuthorityInput(
                        name="canonical suspended address-list name",
                        owner="control.settings_spec",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="typed radius.suspended_address_list",
                    ),
                    AuthorityInput(
                        name="canonical walled-garden allowed resources",
                        owner="control.settings_spec",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "radius.walled_garden_allowed_resources validated by "
                            "app.schemas.walled_garden.WalledGardenAllowedResources"
                        ),
                    ),
                    AuthorityInput(
                        name="walled-garden module protocol",
                        owner="access.walled_garden_router_module",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "module version, dotmac-wg tag vocabulary, chain and "
                            "allow-list names, placement directive, and legacy "
                            "quarantine comment set"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary=(
                        "Caller creates and closes the session; the renderer only "
                        "reads settings and returns an immutable module."
                    ),
                    locking="none",
                    idempotency=(
                        "The same settings snapshot renders byte-identical REST "
                        "and script output; toggling one allowed-resource entry "
                        "changes only that entry's tagged elements."
                    ),
                    retries=(
                        "Not retried: invalid settings or an unsafe render raise a "
                        "typed refusal deterministically."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "portal_url_invalid",
                        "portal_ip_invalid",
                        "suspended_address_list_invalid",
                        "allowed_resources_invalid",
                        "unsafe_render",
                    ),
                    mapping_owner="scripts.network.walled_garden_router_module",
                    fail_closed_on=(
                        "non-https or hostless captive_portal_url",
                        "captive_portal_ip that is not one IPv4 host",
                        "invalid allowed-resource entries or hostnames",
                        "any rendered command outside the tagged module surface",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.SHADOWING,
                    old_owner=(
                        "hand-made per-router dotmac-suspended quarantine and the "
                        "empty splynx-allowed-resources list"
                    ),
                    new_owner="access.walled_garden_router_module",
                    verification=(
                        "Readiness verifier compares each router's latest config "
                        "snapshot with the rendered module and counts legacy rules."
                    ),
                    cutover_gate=(
                        "Module applied ahead of the legacy jump on every serving "
                        "router and reported ready by "
                        "access.walled_garden_router_readiness."
                    ),
                    fallback_retirement=(
                        "Legacy rules in legacy_elements_to_retire are removed in a "
                        "separately approved operator step; static suspended "
                        "address-list entries are retired separately."
                    ),
                ),
                steward="network access",
                design_refs=(
                    "docs/FINANCIAL_ACCESS_ENFORCEMENT.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_walled_garden_router_module.py",
                    "tests/test_walled_garden_allowed_resources_setting.py",
                    "tests/architecture/test_walled_garden_router_module_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="access.walled_garden_router_readiness",
            module="app.services.walled_garden_router_readiness",
            owns=(
                "per-router walled-garden module readiness",
                "fleet walled-garden module readiness",
            ),
            depends_on=(
                "access.walled_garden_router_module",
                "network.identity",
            ),
            notes=(
                "Reads the latest router_config_snapshots export (no router "
                "contact) and returns ready, not_ready (typed findings), stale, "
                "no_snapshot, or not_configured, plus legacy-rule and static "
                "suspended-entry counts. Captive policy consumers must treat "
                "anything but ready as not ready."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="per-router walled-garden module readiness",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "rendered walled-garden module",
                            "router inventory identity",
                            "router configuration export snapshots",
                        ),
                    ),
                    ConcernContract(
                        name="fleet walled-garden module readiness",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "rendered walled-garden module",
                            "router inventory identity",
                            "router configuration export snapshots",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="rendered walled-garden module",
                        owner="access.walled_garden_router_module",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source="render_walled_garden_module_from_settings",
                    ),
                    AuthorityInput(
                        name="router inventory identity",
                        owner="network.identity",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="routers rows (id, name, is_active)",
                    ),
                    AuthorityInput(
                        name="router configuration export snapshots",
                        owner="external:mikrotik_routeros",
                        kind=AuthorityKind.EXTERNAL_OBSERVATION,
                        source=(
                            "latest router_config_snapshots /export text captured "
                            "by the scheduled router snapshot task"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary=(
                        "Caller creates and closes the session; the resolver reads "
                        "routers, snapshots, and settings without writes."
                    ),
                    locking="none",
                    idempotency=(
                        "The same settings, snapshot rows, threshold, and "
                        "evaluation instant produce the same typed outcome."
                    ),
                    retries=(
                        "Transient reads may be retried; stale, missing, or "
                        "unrenderable evidence is a typed outcome, not an error."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=("router_not_found",),
                    mapping_owner="scripts.network.walled_garden_router_module",
                    fail_closed_on=(
                        "snapshot older than the freshness threshold",
                        "no snapshot for the router",
                        "settings that cannot render the module",
                        "any missing, drifted, duplicated, disabled, misplaced, "
                        "or unexpected module element",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="access.walled_garden_router_readiness",
                ),
                steward="network access",
                design_refs=(
                    "docs/FINANCIAL_ACCESS_ENFORCEMENT.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_walled_garden_router_readiness.py",
                    "tests/architecture/test_walled_garden_router_module_boundary.py",
                ),
            ),
        ),
        *CAPTIVE_ACCESS_SERVICES,
        *RATE_SWITCH_SERVICES,
        SOTService(
            name="access.rate_profile",
            module="app.services.access_rate_profile",
            owns=("effective access limit",),
            depends_on=(
                "service_intent.catalog_policy",
                "access.fup_runtime_state",
                "control.settings_spec",
                "financial.dunning",
                "service_intent.subscription_change_execution",
                "access.subscription_lifecycle",
            ),
            notes=(
                "Resolve the ordinary or restricted rate for RADIUS and live sessions. "
                "Only eligible active subscriptions can receive a timed FUP increase."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="effective access limit",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "plan rate",
                            "FUP state",
                            "rate control settings",
                            "collections marker",
                            "staged plan",
                            "subscription status",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="plan rate",
                        owner="service_intent.catalog_policy",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Offer speed and linked RADIUS profile",
                    ),
                    AuthorityInput(
                        name="FUP state",
                        owner="access.fup_runtime_state",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "FupState restriction and separate boost rule, percent, "
                            "direction and expiry evaluated at RateContext.as_of"
                        ),
                    ),
                    AuthorityInput(
                        name="rate control settings",
                        owner="control.settings_spec",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source="Collections throttle profile configuration",
                    ),
                    AuthorityInput(
                        name="collections marker",
                        owner="financial.dunning",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Credential pre-throttle profile marker",
                    ),
                    AuthorityInput(
                        name="staged plan",
                        owner="service_intent.subscription_change_execution",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="In-flight remote plan change",
                    ),
                    AuthorityInput(
                        name="subscription status",
                        owner="access.subscription_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Subscription status and current offer identity",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary="Derive a rate from the caller's loaded subscription and rate context.",
                    locking="Read only. Callers own row locks.",
                    idempotency="Equal inputs at the same instant yield the same effective rate.",
                    retries="Reload inputs and evaluate at the new instant.",
                ),
                errors=ErrorContract(
                    domain_codes=(),
                    mapping_owner="access.rate_profile",
                    fail_closed_on=(
                        "ambiguous plan or unparseable base rate for an increase",
                        "missing rule link, expired boost or conflicting offer",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="access.rate_profile",
                ),
                steward="network access",
                design_refs=("docs/designs/FUP_CONSUMPTION_WINDOWS.md",),
                test_refs=(
                    "tests/test_fup_increase_enforcement.py",
                    "tests/architecture/test_rate_owner_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="access.radius_state",
            module="app.services.radius_access_state",
            owns=("pure desired RADIUS access-state mapping",),
            depends_on=(
                "access.subscription_lifecycle",
                "access.walled_garden_policy",
                "financial.access_resolution",
            ),
            notes=(
                "Maps canonical lifecycle status and effective restriction to an "
                "AccessState. It writes neither lifecycle rows nor external RADIUS."
            ),
        ),
        SOTService(
            name="access.radius_reject",
            module="app.services.radius_reject",
            owns=("reject address allocation", "reject IP lifecycle"),
            depends_on=("access.radius_state",),
        ),
        SOTService(
            name="access.radius_target_registry",
            module="app.services.external_radius_targets",
            owns=(
                "configured external RADIUS database target selection",
                "per-target capability and schema configuration",
                "legacy environment bootstrap and cutover verification",
            ),
            depends_on=("control.settings_spec", "runtime.db_sessions"),
            notes=(
                "Active RadiusSyncJob and encrypted ConnectorConfig rows are "
                "the runtime authority. The environment DSN is bootstrap and "
                "cutover-shadow input only, never a runtime fallback."
            ),
        ),
        SOTService(
            name="access.radius_projection",
            module="app.services.radius_population",
            owns=(
                "canonical per-login RADIUS projection plan",
                "radcheck/radreply/radusergroup customer projection",
                "radcheck_admin/radreply_admin device-login projection",
                "idempotent per-target advisory-locked RADIUS auth projection",
                "credential-independent hard-reject projection",
                "unbuildable active/captive login classification and preservation",
                "secret-safe exact RADIUS-row projection fingerprint",
                "walled-garden/reject radreply on blocked/suspended access",
                "RADIUS simultaneous-session check/control placement and cutover",
                "bidirectional desired-versus-observed projection drift",
            ),
            depends_on=(
                "access.subscription_lifecycle",
                "access.radius_state",
                "access.radius_reject",
                "access.radius_target_registry",
                "access.test_connection",
                "access.rate_profile",
                "control.settings_spec",
            ),
            notes=(
                "Single writer of the FreeRADIUS auth tables across every "
                "configured runtime target. Event-time and per-user callers "
                "request a full or scoped projection; they do not write auth "
                "tables directly. Scoped projection loads only the requested "
                "duplicate-login cohort and bounded service counts for affected "
                "subscribers; it does not hydrate unrelated fleet state. The "
                "permanent account-access reconciler is the "
                "only periodic drift detector and requests the full writer only "
                "when drift exists; the writer is never independently scheduled. "
                "Hard reject does not depend on a recoverable "
                "customer password. An active/captive login that cannot be built "
                "is preserved and reported, never treated as a successful refresh. "
                "The writer and reconciler consume the same exact, secret-safe "
                "per-login fingerprint and therefore cannot reinterpret lifecycle "
                "statuses or silently ignore attribute drift. "
                "Simultaneous-Use is projected to radcheck only after the "
                "database-owned cutover gate is enabled; radacct remains observed "
                "session evidence and never owns credential or service identity."
            ),
        ),
        SOTService(
            name="access.projection_secret_fetch",
            module="app.services.integrations.projection_secret_fetch",
            owns=("single-use projection secret fetch authorizations",),
            depends_on=("access.radius_projection",),
            notes=(
                "Credential-owner side of the ADR-0076 section 7 fetch: a "
                "request is opened when a projection plan is authored and "
                "burned by the one redeem that releases the secret, with "
                "every refusal collapsed to one opaque outcome. The request "
                "rows name the credential and secret version only; no secret "
                "material is persisted here or in any plan. Replaced at the "
                "suite cutover by the access-credentials module's native "
                "secret versions."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="single-use projection secret fetch authorizations",
                        role=OwnerRole.AUTHORITATIVE_RECORD,
                        input_names=(
                            "owner-authored projection plan",
                            "single-use redeem request",
                        ),
                        canonical_writer="access.projection_secret_fetch",
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="owner-authored projection plan",
                        owner="access.radius_projection",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "Translated per-login work item naming the "
                            "credential and the secret version planned against"
                        ),
                    ),
                    AuthorityInput(
                        name="single-use redeem request",
                        owner="access.projection_secret_fetch",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "Integrator machine principal presenting the "
                            "request ref, credential id and secret version"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.OWNER_MANAGED,
                    boundary=(
                        "Opening joins the plan author's transaction (flush "
                        "only); redeem enters the typed owner-command boundary "
                        "on a transaction-free session. Decryption stays in "
                        "memory; burn and pending reveal event commit together "
                        "before cleartext is returned. Pre-commit failures "
                        "roll back both; an uncertain commit may already have "
                        "spent the authorization without returning cleartext."
                    ),
                    locking=(
                        "Lock and refresh the credential, then the request, "
                        "through owner completion. Check version, active state "
                        "and expiry after lock waits; a concurrent redeem "
                        "observes the committed redeemed_at burn."
                    ),
                    idempotency=(
                        "One redeem per request ref, ever. Refusals are one "
                        "opaque outcome so the endpoint cannot probe "
                        "credential state."
                    ),
                    retries=(
                        "No retry of a burned ref; the plan author opens a "
                        "fresh request and replans."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        *owner_command_boundary_error_codes(
                            "access.projection_secret_fetch"
                        ),
                        "access.projection_secret_fetch.refused",
                    ),
                    mapping_owner="integrator observations API adapter",
                    fail_closed_on=(
                        "unknown, expired or already-redeemed request ref",
                        "credential rotated since the plan was authored",
                        "credential inactive, missing or reference-typed",
                    ),
                ),
                events=EventContract(
                    event_types=("access_projection_secret.revealed",),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "Version 1 carries credential id, secret version and "
                        "request ref only; the secret and username are omitted."
                    ),
                    replay=(
                        "One pending event per committed reveal and burn, "
                        "delivered by the durable dispatcher. It is not a "
                        "connector receipt; replay cannot release the secret "
                        "again after the burn."
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="access.projection_secret_fetch",
                    verification=(
                        "Migrated PostgreSQL concurrent redeem, rotation, "
                        "post-lock expiry and rollback canaries; replaced by the "
                        "access-credentials module"
                    ),
                ),
                steward="network access operations",
                design_refs=(
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/designs/PROJECTION_SECRET_FETCH_ATOMICITY.md",
                ),
                test_refs=(
                    "tests/test_projection_secret_fetch.py",
                    "tests/test_projection_secret_fetch_api.py",
                    "tests/integration/test_projection_secret_fetch_concurrency_pg.py",
                    "tests/architecture/test_projection_secret_fetch_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="access.session_enforcement",
            module="app.services.enforcement",
            owns=("typed access-state CoA/disconnect execution",),
            depends_on=(
                "access.radius_projection",
                "access.radius_state",
                "sessions.radius_resolution",
            ),
            notes=(
                "Read-only transport of access-state consequences to NAS devices: "
                "RADIUS Disconnect/CoA, RouterOS API/SSH session kicks and "
                "address-list blocks. Disconnect ACK, RFC 5176 session-not-found, "
                "rejection, timeout and configuration failure remain distinct "
                "outcomes. Exact-old-IP projection repair issues one disconnect "
                "and bounded-polls authoritative radacct for up to 15 seconds "
                "without a second customer interruption. This concern (the "
                "transport functions: update_subscription_sessions, "
                "disconnect_subscription_sessions[_confirmed], "
                "disconnect_account_sessions, the CoA senders and the "
                "address-list block/unblock paths) writes no database row; each "
                "final per-NAS outcome is recorded by access.enforcement_evidence "
                "(ADR 0017). The same module ALSO performs state writes that are "
                "not this concern (credential RADIUS profiles, cancel/suspend/"
                "restore activation, served-IPv4 release, the FUP-lift step); "
                "they are declared under sessions.enforcement as migration "
                "debt, with NAS-evidenced closure and single-flight recovery."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="typed access-state CoA/disconnect execution",
                        role=OwnerRole.TRANSPORT,
                        input_names=(
                            "subscription service identity",
                            "open RADIUS accounting sessions",
                            "NAS device inventory",
                            "NAS response to the enforcement command",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="subscription service identity",
                        owner="access.subscription_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="subscriptions and access_credentials",
                    ),
                    AuthorityInput(
                        name="open RADIUS accounting sessions",
                        owner="external:freeradius",
                        kind=AuthorityKind.EXTERNAL_OBSERVATION,
                        source="authoritative radacct rows with acctstoptime IS NULL",
                    ),
                    AuthorityInput(
                        name="NAS device inventory",
                        owner="network.nas_inventory",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="nas_devices",
                    ),
                    AuthorityInput(
                        name="NAS response to the enforcement command",
                        owner="external:routeros",
                        kind=AuthorityKind.EXTERNAL_OBSERVATION,
                        source=(
                            "Disconnect-ACK/NAK Error-Cause and RouterOS API read-back"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary=(
                        "the transport functions read through the caller's "
                        "session and never flush or commit; per-NAS outcome "
                        "evidence is written by access.enforcement_evidence on "
                        "its own unit of work (ADR 0017). Other writes in the "
                        "same module belong to the debt concerns declared under "
                        "sessions.enforcement, not to this contract"
                    ),
                    locking=(
                        "none; a process-local CoA negative cache avoids repeating "
                        "known-unsupported CoA"
                    ),
                    idempotency=(
                        "none: each call is a new customer interruption; the "
                        "confirmed path sends one disconnect and then only polls"
                    ),
                    retries=(
                        "caller-owned; the confirmed poll is bounded to 15 seconds "
                        "and never re-sends"
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "access.session_enforcement.accounting_target_unavailable",
                        "access.session_enforcement.accounting_observation_unavailable",
                        "access.session_enforcement.terminal_session_timeout",
                        "access.session_enforcement.subscription_not_found",
                    ),
                    mapping_owner=(
                        "app.services.events.handlers (enforcement, "
                        "ip_assignment_projection)"
                    ),
                    fail_closed_on=(
                        "access.session_enforcement.accounting_target_unavailable",
                        "access.session_enforcement.accounting_observation_unavailable",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="access.session_enforcement",
                ),
                steward="network operations",
                design_refs=(
                    "docs/adr/0017-enforcement-application-evidence.md",
                    "docs/FINANCIAL_ACCESS_ENFORCEMENT.md",
                ),
                test_refs=(
                    "tests/test_ip_assignment_projection_handler.py",
                    "tests/test_enforcement_gaps.py",
                    "tests/integration/test_enforcement_application_evidence_durability.py",
                ),
            ),
        ),
        SOTService(
            name="access.enforcement_evidence",
            module="app.services.enforcement_evidence",
            owns=("enforcement application evidence observation",),
            notes=(
                "One current-state EnforcementApplication row per "
                "(subscription, NAS device, effect): the typed outcome of each "
                "address-list block/unblock and session-kick attempt. Written "
                "out-of-band so the evidence of an irreversible device effect "
                "survives the caller's rollback. It is evidence, never the "
                "intended access state."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="enforcement application evidence observation",
                        role=OwnerRole.OBSERVATION_COLLECTOR,
                        input_names=(
                            "final per-NAS enforcement attempt outcome",
                            "NAS device response to the enforcement command",
                        ),
                        canonical_writer="access.enforcement_evidence",
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="final per-NAS enforcement attempt outcome",
                        owner="access.session_enforcement",
                        kind=AuthorityKind.OBSERVATION,
                        source=(
                            "typed EnforcementOutcome from the per-NAS helpers in "
                            "app/services/enforcement.py"
                        ),
                    ),
                    AuthorityInput(
                        name="NAS device response to the enforcement command",
                        owner="external:routeros",
                        kind=AuthorityKind.EXTERNAL_OBSERVATION,
                        source=(
                            "RouterOS API/SSH result or exception, classified once "
                            "by app/services/nas/enforcement_failure.py"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.OUT_OF_BAND_EVIDENCE,
                    boundary=(
                        "one db_session_adapter.create_session() unit of work "
                        "per record, independent of the caller (ADR 0017)"
                    ),
                    locking=(
                        "no foreign keys; SET LOCAL lock_timeout 2s; never waits "
                        "on the caller's subscription row lock"
                    ),
                    idempotency=(
                        "upsert ON CONFLICT (subscription_id, nas_device_id, "
                        "effect); the row is current state, not a log"
                    ),
                    retries=(
                        "none; a failed write logs ERROR and is dropped, except "
                        "a Celery soft time limit, which is re-raised"
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(),
                    mapping_owner="access.enforcement_evidence",
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.NATIVE,
                    new_owner="access.enforcement_evidence",
                ),
                steward="network access",
                design_refs=(
                    "docs/adr/0017-enforcement-application-evidence.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_enforcement_application_writer.py",
                    "tests/test_enforcement_application_outcomes.py",
                    "tests/test_enforcement_failure_classifier.py",
                    "tests/architecture/test_enforcement_application_single_writer.py",
                    "tests/integration/test_enforcement_application_evidence_durability.py",
                ),
            ),
        ),
        SOTService(
            name="access.fup_rule_engine",
            module="app.services.fup",
            owns=(
                "FUP policy and rule definitions (CRUD)",
                "FUP rule evaluation and simulation",
            ),
            depends_on=(
                "access.fup_usage_windows",
                "auth.permission_gate",
                "events.dispatcher",
                "service_intent.catalog_policy",
            ),
            notes=(
                "Canonical policy/rule definitions and a side-effect-free "
                "decision engine shared by enforcement and simulation. It "
                "never writes per-subscription enforcement state."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="FUP policy and rule definitions (CRUD)",
                        role=OwnerRole.COMMAND_WRITER,
                        input_names=(
                            "authenticated FUP policy command context",
                            "canonical catalog offer",
                            "FUP policy mutation protocol",
                        ),
                        canonical_writer="access.fup_rule_engine",
                    ),
                    ConcernContract(
                        name="FUP rule evaluation and simulation",
                        role=OwnerRole.POLICY,
                        input_names=(
                            "canonical FUP policy and rule definitions",
                            "period-scoped FUP usage observations",
                            "FUP rule evaluation protocol",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="authenticated FUP policy command context",
                        owner="auth.permission_gate",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "authenticated actor, offer scope, reason, command, and "
                            "correlation identifiers"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical catalog offer",
                        owner="service_intent.catalog_policy",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="locked CatalogOffer identity and lifecycle row",
                    ),
                    AuthorityInput(
                        name="canonical FUP policy and rule definitions",
                        owner="access.fup_rule_engine",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "FupPolicy and ordered FupRule rows including windows, "
                            "thresholds, chaining, cooldown, action, and active state"
                        ),
                    ),
                    AuthorityInput(
                        name="period-scoped FUP usage observations",
                        owner="access.fup_usage_windows",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "daily, weekly, and monthly usage windows with source and "
                            "authority evidence"
                        ),
                    ),
                    AuthorityInput(
                        name="FUP policy mutation protocol",
                        owner="access.fup_rule_engine",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "typed policy/rule commands, positive thresholds, enum, "
                            "day, cooldown, reduction, ordering, and chain invariants"
                        ),
                    ),
                    AuthorityInput(
                        name="FUP rule evaluation protocol",
                        owner="access.fup_rule_engine",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "ordered rule activation, prerequisite, time/day window, "
                            "period usage, threshold, severity, and simulation rules"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.OWNER_MANAGED,
                    boundary=(
                        "Each typed FUP policy mutation enters one verified owner "
                        "transaction; evaluation and simulation are read-only."
                    ),
                    locking=(
                        "Policy creation locks CatalogOffer; rule commands lock the "
                        "policy, target rule, and prerequisite rules before mutation."
                    ),
                    idempotency=(
                        "Ensure-policy replays to the offer's existing policy; other "
                        "mutations require explicit source identifiers and command "
                        "evidence."
                    ),
                    retries=(
                        "Validation failures are terminal. Concurrency failures retry "
                        "the complete typed command with the original context."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "access.fup_rule_engine.offer_not_found",
                        "access.fup_rule_engine.policy_not_found",
                        "access.fup_rule_engine.source_policy_not_found",
                        "access.fup_rule_engine.rule_not_found",
                        "access.fup_rule_engine.invalid_rule",
                        "access.fup_rule_engine.invalid_rule_chain",
                        "access.fup_rule_engine.invalid_command_context",
                        "access.fup_rule_engine.command_contract_violation",
                        "access.fup_rule_engine.nested_owner_command",
                        "access.fup_rule_engine.active_caller_transaction",
                        "access.fup_rule_engine.nested_transaction_completion",
                    ),
                    mapping_owner="app.web.admin.catalog",
                    fail_closed_on=(
                        "missing offer, policy, rule, or prerequisite",
                        "invalid enum, threshold, reduction, day, cooldown, or chain",
                        "active caller transaction or manifest mismatch",
                    ),
                ),
                events=EventContract(
                    event_types=("fup_policy.changed",),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "Version 1 is additive and carries action, policy, offer, "
                        "optional rule, command, and correlation identifiers."
                    ),
                    replay=(
                        "Canonical FupPolicy and ordered FupRule rows rebuild current "
                        "policy; events retain mutation evidence."
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner=(
                        "FupPolicies helpers with transport exceptions, generic "
                        "attribute mutation, helper commits, and GET-time policy writes"
                    ),
                    new_owner="access.fup_rule_engine",
                    verification=(
                        "Typed command, clean adapter, lock, event, rollback, no-GET-"
                        "write, evaluation, simulation, and architecture tests."
                    ),
                    cutover_gate=(
                        "Admin mutations construct typed commands on clean sessions and "
                        "all enforcement/simulation callers share evaluate_rules."
                    ),
                    fallback_retirement=(
                        "Service HTTP exceptions, generic setattr, helper commits, "
                        "untyped kwargs writers, and get_or_create reads are removed."
                    ),
                ),
                steward="network access",
                design_refs=(
                    "docs/designs/FUP_CONSUMPTION_WINDOWS.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/adr/0002-owner-command-transaction-boundary.md",
                ),
                test_refs=(
                    "tests/test_fup_ui_gaps.py",
                    "tests/test_fup_period_aware_evaluation.py",
                    "tests/test_fup_submonthly_safeguards.py",
                    "tests/architecture/test_fup_rule_engine_boundary.py",
                ),
            ),
        ),
        SOTService(
            name="access.fup_runtime_state",
            module="app.services.fup_state",
            owns=("FUP per-subscription runtime state rows",),
            depends_on=("events.dispatcher",),
            notes=(
                "One writer for restrictions, notifications and independent timed increases. Decisions live in "
                "the rule engine and the enforcement sweep."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="FUP per-subscription runtime state rows",
                        role=OwnerRole.PROJECTION_WRITER,
                        input_names=(
                            "canonical subscription offer state",
                            "resolved FUP enforcement consequence",
                            "applied access consequence evidence",
                        ),
                        canonical_writer="access.fup_runtime_state",
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="canonical subscription offer state",
                        owner="access.subscription_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="Subscription.id and Subscription.offer_id",
                    ),
                    AuthorityInput(
                        name="resolved FUP enforcement consequence",
                        owner="access.fup_enforcement_sweep",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "Rule, action, cap reset, evaluation time and optional boost "
                            "rule, percentage, direction and expiry from the FUP sweep"
                        ),
                    ),
                    AuthorityInput(
                        name="applied access consequence evidence",
                        owner="access.session_enforcement",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "successfully applied throttle, block, suspend, "
                            "restore, or reset consequence"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.PARTICIPANT,
                    boundary=(
                        "FUP enforcement owners pass a typed transition. The "
                        "participant locks the Subscription and FupState rows, "
                        "then flushes state and event evidence without commit."
                    ),
                    locking=(
                        "The canonical Subscription row serializes creation and "
                        "the FupState row is selected FOR UPDATE before change."
                    ),
                    idempotency=(
                        "An exact typed transition replay is a no-op; clear is a "
                        "no-op when the runtime projection is already neutral."
                    ),
                    retries=(
                        "The surrounding enforcement owner retries the complete "
                        "consequence transaction; the participant never retries "
                        "or commits independently."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "access.fup_runtime_state.invalid_subscription_id",
                        "access.fup_runtime_state.invalid_evaluated_at",
                        "access.fup_runtime_state.invalid_cap_resets_at",
                        "access.fup_runtime_state.invalid_boost_until",
                        "access.fup_runtime_state.invalid_before",
                        "access.fup_runtime_state.invalid_event_evidence",
                        "access.fup_runtime_state.subscription_not_found",
                        "access.fup_runtime_state.offer_required",
                        "access.fup_runtime_state.offer_mismatch",
                        "access.fup_runtime_state.state_offer_mismatch",
                    ),
                    mapping_owner=(
                        "access.fup_enforcement_sweep and enforcement event "
                        "consequence owners"
                    ),
                    fail_closed_on=(
                        "missing or mismatched subscription/offer identity",
                        "naive evaluation or reset time",
                        "runtime state persistence failure",
                    ),
                ),
                events=EventContract(
                    event_types=("fup.runtime_state_changed",),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "Version 1 is additive and contains subscription, offer, "
                        "transition, and action vocabulary without usage values. "
                        "The boost_changed transition requests projection from current state."
                    ),
                    replay=(
                        "Exact transition replay is idempotent. The current row "
                        "is rebuilt from subscription, rule, usage, and applied "
                        "access consequence evidence."
                    ),
                ),
                projections=(
                    ProjectionContract(
                        name="current per-subscription FUP enforcement posture",
                        input_names=(
                            "canonical subscription offer state",
                            "resolved FUP enforcement consequence",
                            "applied access consequence evidence",
                        ),
                        writer="access.fup_runtime_state",
                        freshness="FupState.last_evaluated_at for usage, FupState.boost_until for speed increases",
                        stale_behavior=(
                            "Never relax access from stale state; expose the stale "
                            "projection and request enforcement reconciliation."
                        ),
                        drift_signal=(
                            "Compare runtime action/profile/reset and boost evidence with "
                            "canonical rules, usage window, access locks, and "
                            "RADIUS projection."
                        ),
                        rebuild_operation=(
                            "Run the scoped FUP enforcement reconciliation for "
                            "the subscription and reapply or clear exact state."
                        ),
                        repair_owner="access.fup_enforcement_sweep",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner=(
                        "event-handler and sweep-local free-form FupState writes "
                        "with implicit wall-clock time"
                    ),
                    new_owner="access.fup_runtime_state",
                    verification=(
                        "Typed transition, locking, idempotency, atomic-event, "
                        "reset, lift, sweep, and single-writer tests."
                    ),
                    cutover_gate=(
                        "All FupState mutations pass typed commands with owner-"
                        "supplied evaluation time through the participant."
                    ),
                    fallback_retirement=(
                        "Free-form state mutation, implicit datetime.now, silent "
                        "offer mismatch, and parallel FupState writers are removed."
                    ),
                ),
                steward="network access",
                design_refs=(
                    "docs/designs/FUP_CONSUMPTION_WINDOWS.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/adr/0002-owner-command-transaction-boundary.md",
                ),
                test_refs=(
                    "tests/test_fup_runtime_state_owner.py",
                    "tests/test_fup_increase_enforcement.py",
                    "tests/architecture/test_fup_runtime_state_boundary.py",
                    "tests/test_fup_lift_enforcement.py",
                    "tests/test_fup_evaluate_commits.py",
                ),
            ),
        ),
        SOTService(
            name="access.fup_throttle_rate",
            module="app.services.fup_throttle_profile",
            owns=(
                "derived FUP throttle RADIUS profiles",
                "resolved FUP throttle rate per subscription",
            ),
            depends_on=("access.fup_rule_engine",),
            notes=(
                "How hard a throttle bites. fup_rules.speed_reduction_percent "
                "is the decision; this derives the rate from the subscriber's "
                "effective profile and materialises the fup-throttle-* profile "
                "expressing it. Sole writer of those rows."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="resolved FUP throttle rate per subscription",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "FUP rule throttle depth",
                            "subscriber effective rate",
                        ),
                    ),
                    ConcernContract(
                        name="derived FUP throttle RADIUS profiles",
                        role=OwnerRole.PROJECTION_WRITER,
                        input_names=(
                            "FUP rule throttle depth",
                            "subscriber effective rate",
                        ),
                        canonical_writer="access.fup_throttle_rate",
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="FUP rule throttle depth",
                        owner="access.fup_rule_engine",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="FupRule.speed_reduction_percent",
                    ),
                    AuthorityInput(
                        name="subscriber effective rate",
                        owner="access.session_enforcement",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "RadiusProfile.download_speed/upload_speed of the "
                            "credential-, subscription-, or offer-effective "
                            "profile"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.PARTICIPANT,
                    boundary=(
                        "Runs inside the enforcement consequence transaction "
                        "and flushes without commit."
                    ),
                    locking=(
                        "None taken. The RadiusProfile.code unique constraint "
                        "serializes concurrent creation of the same rate."
                    ),
                    idempotency=(
                        "Keyed on the derived rate pair, so the same rule and "
                        "rate always resolve the same row rather than forking "
                        "the projection."
                    ),
                    retries=(
                        "The surrounding enforcement owner retries; this never "
                        "retries or commits independently."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "access.fup_throttle_rate.invalid_reduction_percent",
                        "access.fup_throttle_rate.invalid_full_rate",
                        "access.fup_throttle_rate.no_throttle_profile_available",
                    ),
                    mapping_owner="access.session_enforcement",
                    fail_closed_on=(
                        "a reduction percentage outside 1..99, which would "
                        "produce either a no-op or a disconnection",
                        "a non-positive rate to reduce",
                        "no derivable rate AND no configured fallback profile, "
                        "which would otherwise leave a breaching subscriber at "
                        "full speed while the sweep counted the enforcement as "
                        "done",
                    ),
                ),
                events=EventContract(
                    event_types=("fup.throttle_profile_derived",),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "Version 1 carries the derived profile identity and "
                        "its rate pair; no subscriber or usage values."
                    ),
                    replay=(
                        "Emitted only on first creation of a rate pair; reuse "
                        "is a read. Rows are rebuilt by deleting them and "
                        "letting enforcement recreate the rates in use."
                    ),
                ),
                projections=(
                    ProjectionContract(
                        name="derived FUP throttle RADIUS profiles",
                        input_names=(
                            "FUP rule throttle depth",
                            "subscriber effective rate",
                        ),
                        writer="access.fup_throttle_rate",
                        freshness="RadiusProfile.updated_at",
                        stale_behavior=(
                            "A rate with no derived profile falls back to the "
                            "globally configured throttle profile and the "
                            "fallback is logged; enforcement is never skipped."
                        ),
                        drift_signal=(
                            "A fup-throttle-* profile whose download/upload "
                            "speed disagrees with its own code, or one edited "
                            "outside this module."
                        ),
                        rebuild_operation=(
                            "Delete the derived profiles; the next enforcement "
                            "recreates exactly the rates in use."
                        ),
                        repair_owner="access.fup_throttle_rate",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner=(
                        "usage.fup_throttle_radius_profile_id, one global "
                        "profile for every plan, plus a decorative "
                        "speed_reduction_percent and a never-read "
                        "usage_allowances.throttle_rate_mbps"
                    ),
                    new_owner="access.fup_throttle_rate",
                    verification=(
                        "Proportionality across tiers, reduction-is-a-cut, "
                        "floor, and rate-limit rx/tx ordering tests."
                    ),
                    cutover_gate=(
                        "Enforcement resolves the profile through this module; "
                        "the global setting is reached only as a logged "
                        "fallback."
                    ),
                    fallback_retirement=(
                        "usage_allowances.throttle_rate_mbps is dropped. The "
                        "global setting is retained deliberately, for offers "
                        "with no rate to reduce."
                    ),
                ),
                steward="network access",
                design_refs=(
                    "docs/PLAN_FAMILY_ARCHITECTURE.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_fup_free_night.py",
                    "tests/test_fup_free_night_release.py",
                ),
            ),
        ),
        SOTService(
            name="usage.quota_cycle_policy",
            module="app.services.usage",
            owns=("catalogue-driven quota cycle and rollover policy resolution",),
            depends_on=(
                "access.subscription_lifecycle",
                "financial.prepaid_service_renewals",
                "service_intent.catalog_policy",
                "sessions.radius_reconciliation",
            ),
            notes=(
                "Resolves calendar-month versus funded renewal intervals, "
                "one-cycle fresh-base rollover, and open-session counter deltas. "
                "The prepaid renewal and usage-metering owners persist its result."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name=(
                            "catalogue-driven quota cycle and rollover policy "
                            "resolution"
                        ),
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "usage allowance reset policy",
                            "funded subscription interval",
                            "RADIUS accounting facts",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="usage allowance reset policy",
                        owner="service_intent.catalog_policy",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "UsageAllowance reset_basis, validity_days, "
                            "rollover_enabled, and rollover_validity_cycles"
                        ),
                    ),
                    AuthorityInput(
                        name="funded subscription interval",
                        owner="financial.prepaid_service_renewals",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="latest active ServiceEntitlement containing the observation",
                    ),
                    AuthorityInput(
                        name="RADIUS accounting facts",
                        owner="sessions.radius_reconciliation",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source="session start/end and cumulative octet counters",
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary=(
                        "Resolution is deterministic over catalogue, entitlement, "
                        "prior-bucket, and accounting facts; callers own persistence."
                    ),
                    locking="The caller locks its renewal or metering scope.",
                    idempotency="The same evidence returns the same interval and grants.",
                    retries="Callers may repeat resolution before flushing.",
                ),
                errors=ErrorContract(
                    domain_codes=(),
                    mapping_owner="prepaid renewal and usage task adapters",
                    fail_closed_on=("missing funded interval for renewal-cycle usage",),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner="hard-coded UTC calendar-month quota arithmetic",
                    new_owner="usage.quota_cycle_policy",
                    verification=(
                        "Renewal boundary, rollover provenance, and crossing-session "
                        "baseline regression tests."
                    ),
                    cutover_gate=(
                        "High-speed capped allowances are classified as 30-day "
                        "renewal cycles by migration 618."
                    ),
                    fallback_retirement=(
                        "Calendar-month arithmetic remains only for allowances "
                        "whose catalogue reset_basis explicitly selects it."
                    ),
                ),
                steward="billing and network access",
                design_refs=(
                    "docs/designs/USAGE_ALLOWANCE_RESET_CYCLES.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_usage_metering.py",
                    "tests/test_usage_rollover.py",
                    "tests/test_prepaid_service_renewals.py",
                ),
            ),
        ),
        SOTService(
            name="access.fup_usage_windows",
            module="app.services.fup_usage",
            owns=(
                "FUP consumption window bounds",
                "windowed FUP usage aggregation",
            ),
            depends_on=(
                "sessions.radius_reconciliation",
                "usage.quota_cycle_policy",
            ),
            notes=(
                "Single source of truth for FUP consumption windows and "
                "windowed usage reads; read-only over usage facts."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="FUP consumption window bounds",
                        role=OwnerRole.RESOLVER,
                        input_names=("FUP consumption period policy",),
                    ),
                    ConcernContract(
                        name="windowed FUP usage aggregation",
                        role=OwnerRole.RESOLVER,
                        input_names=(
                            "FUP consumption period policy",
                            "rated quota and session usage facts",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="FUP consumption period policy",
                        owner="access.fup_usage_windows",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "typed period argument normalized to the supported "
                            "daily, weekly, or monthly vocabulary"
                        ),
                    ),
                    AuthorityInput(
                        name="rated quota and session usage facts",
                        owner="sessions.radius_reconciliation",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "rated QuotaBucket totals, exact bucket interval, and "
                            "crossing-session baselines"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.READ_ONLY,
                    boundary=(
                        "Window resolution and aggregation read usage facts on "
                        "the caller session and never flush or complete a "
                        "transaction."
                    ),
                    locking="Read-only aggregation requires no mutation lock.",
                    idempotency=(
                        "The same period, timezone, timestamp, and usage facts "
                        "produce the same aligned window and total."
                    ),
                    retries=(
                        "Callers may retry reads; unavailable sample evidence "
                        "returns an explicit non-authoritative no-data result."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(),
                    mapping_owner="FUP enforcement and usage-summary adapters",
                    fail_closed_on=(
                        "missing or unavailable non-monthly usage evidence",
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner=(
                        "call-site-local FUP period arithmetic and direct usage reads"
                    ),
                    new_owner="access.fup_usage_windows",
                    verification=(
                        "Window-boundary, authoritative-source, and no-data "
                        "behavior tests cover every supported period."
                    ),
                    cutover_gate=(
                        "FUP evaluation, usage summaries, and notifications use "
                        "the shared windowed reader."
                    ),
                    fallback_retirement=(
                        "Independent daily, weekly, and monthly window "
                        "calculations are removed from callers."
                    ),
                ),
                steward="network access",
                design_refs=(
                    "docs/designs/FUP_CONSUMPTION_WINDOWS.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                ),
                test_refs=(
                    "tests/test_fup_window_bounds.py",
                    "tests/test_fup_usage_reader.py",
                ),
            ),
        ),
        SOTService(
            name="access.fup_enforcement_sweep",
            module="app.services.fup_enforcement",
            owns=(
                "FUP sweep enforce/warn/reset decisions",
                "FUP enforcement transition and cooldown hysteresis",
                "FUP repeat-upsell nudge policy",
                "FUP customer notification fan-out",
            ),
            depends_on=(
                "access.fup_rule_engine",
                "access.fup_runtime_state",
                "access.fup_usage_windows",
                "access.session_enforcement",
                "access.subscription_lifecycle",
                "communications.notification_service",
                "control.settings_spec",
                "events.dispatcher",
            ),
            notes=(
                "Celery tasks keep only the advisory-lock plumbing, task "
                "names, and queue chaining; the sweep owns every "
                "enforce/warn/reset/repeat-upsell decision and the selection or "
                "withdrawal of a single timed increase."
            ),
            contract=ServiceContract(
                concerns=(
                    ConcernContract(
                        name="FUP sweep enforce/warn/reset decisions",
                        role=OwnerRole.APPLICATION_COORDINATOR,
                        input_names=(
                            "canonical subscription offer state",
                            "canonical FUP rule decisions",
                            "period-scoped FUP usage observations",
                            "canonical FUP runtime state",
                            "FUP enforcement control settings",
                            "FUP sweep command protocol",
                        ),
                    ),
                    ConcernContract(
                        name="FUP enforcement transition and cooldown hysteresis",
                        role=OwnerRole.POLICY,
                        input_names=(
                            "canonical FUP rule decisions",
                            "canonical FUP runtime state",
                            "FUP sweep command protocol",
                        ),
                    ),
                    ConcernContract(
                        name="FUP repeat-upsell nudge policy",
                        role=OwnerRole.POLICY,
                        input_names=(
                            "canonical FUP rule decisions",
                            "canonical FUP notification history",
                            "period-scoped FUP usage observations",
                        ),
                    ),
                    ConcernContract(
                        name="FUP customer notification fan-out",
                        role=OwnerRole.POLICY,
                        input_names=(
                            "resolved FUP enforcement decision",
                            "FUP communication channel policy",
                        ),
                    ),
                ),
                authoritative_inputs=(
                    AuthorityInput(
                        name="canonical subscription offer state",
                        owner="access.subscription_lifecycle",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "locked Subscription identity, subscriber, offer, and "
                            "lifecycle state"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical FUP rule decisions",
                        owner="access.fup_rule_engine",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "ordered rule evaluation including action, threshold, "
                            "window, usage authority, reset, cooldown and timed increase evidence"
                        ),
                    ),
                    AuthorityInput(
                        name="period-scoped FUP usage observations",
                        owner="access.fup_usage_windows",
                        kind=AuthorityKind.DERIVED_PROJECTION,
                        source=(
                            "metering-owned current QuotaBucket plus daily, weekly, "
                            "and monthly usage-window evidence"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical FUP runtime state",
                        owner="access.fup_runtime_state",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "locked per-subscription action, active rule, cooldown, "
                            "cap reset and current boost evidence"
                        ),
                    ),
                    AuthorityInput(
                        name="FUP enforcement control settings",
                        owner="control.settings_spec",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "usage warning enablement and thresholds plus canonical "
                            "throttle RADIUS profile configuration"
                        ),
                    ),
                    AuthorityInput(
                        name="canonical FUP notification history",
                        owner="communications.notification_service",
                        kind=AuthorityKind.AUTHORITATIVE_RECORD,
                        source=(
                            "prior fup_throttled, fup_blocked, and repeat-upsell "
                            "notification evidence"
                        ),
                    ),
                    AuthorityInput(
                        name="FUP communication channel policy",
                        owner="communications.notification_service",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "customer eligibility, recipient, template, channel, and "
                            "suppression policy"
                        ),
                    ),
                    AuthorityInput(
                        name="resolved FUP enforcement decision",
                        owner="access.fup_enforcement_sweep",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "enforce, warn, reset, notify, or repeat-upsell consequence "
                            "selected for one locked subscription"
                        ),
                    ),
                    AuthorityInput(
                        name="FUP sweep command protocol",
                        owner="access.fup_enforcement_sweep",
                        kind=AuthorityKind.CONTROL_INPUT,
                        source=(
                            "typed per-subscription command, source, actor, evaluation "
                            "time, command, and correlation evidence"
                        ),
                    ),
                ),
                transaction=TransactionContract(
                    mode=TransactionMode.COORDINATOR_MANAGED,
                    boundary=(
                        "Discovery is read-only; each candidate enters one verified "
                        "per-subscription coordinator transaction containing decision, "
                        "locked runtime evidence, any participant write, event, and "
                        "communication intent."
                    ),
                    locking=(
                        "Each command locks Subscription and existing FupState before "
                        "evaluating transition, cooldown, warning, or reset state."
                    ),
                    idempotency=(
                        "State/status comparisons suppress repeat transitions; cooldown "
                        "and notification history bound reassertion and upsell frequency; "
                        "expired lifts are idempotent."
                    ),
                    retries=(
                        "Known PostgreSQL lock/deadlock/serialization contention retries "
                        "one rolled-back subscription command at most once. A typed "
                        "sweep outcome identifies only deferred subscriptions for one "
                        "delayed targeted task; later full sweeps remain the safety net. "
                        "Other failures propagate and earlier commands remain committed."
                    ),
                ),
                errors=ErrorContract(
                    domain_codes=(
                        "access.fup_enforcement_sweep.invalid_source",
                        "access.fup_enforcement_sweep.subscription_not_found",
                        "access.fup_enforcement_sweep.invalid_command_context",
                        "access.fup_enforcement_sweep.command_contract_violation",
                        "access.fup_enforcement_sweep.nested_owner_command",
                        "access.fup_enforcement_sweep.active_caller_transaction",
                        "access.fup_enforcement_sweep.nested_transaction_completion",
                    ),
                    mapping_owner="app.tasks.usage",
                    retryable_codes=(),
                    fail_closed_on=(
                        "missing locked subscription or conflicting runtime state",
                        "missing authoritative usage observation for a consumption threshold",
                        "missing throttle profile for a reduce-speed decision",
                        "active caller transaction or manifest mismatch",
                    ),
                ),
                events=EventContract(
                    event_types=("usage.exhausted",),
                    schema_version=1,
                    delivery_owner="events.dispatcher",
                    compatibility=(
                        "Version 1 is additive and carries subscription, offer, rule, "
                        "action, usage, threshold, and cap-reset evidence."
                    ),
                    replay=(
                        "FupPolicy/FupRule, metered usage, FupState, enforcement locks, "
                        "and notification intents reconstruct decisions and outcomes."
                    ),
                ),
                migration=MigrationContract(
                    state=AuthorityMigrationState.COMPLETE,
                    old_owner=(
                        "one service-managed loop with implicit session lifecycle, "
                        "quota creation, direct commits, split notification commits, "
                        "and reset decisions in the Celery task"
                    ),
                    new_owner="access.fup_enforcement_sweep",
                    verification=(
                        "Per-subscription command, clean discovery, no quota write, "
                        "hysteresis, missing-profile, notification, reset, rollback, "
                        "task-adapter, and architecture tests."
                    ),
                    cutover_gate=(
                        "Tasks retain only advisory-lock/session plumbing and invoke "
                        "typed sweep requests; all decisions enter owner commands."
                    ),
                    fallback_retirement=(
                        "Direct service/task commits, helper rollbacks, quota-bucket "
                        "creation, split notification commits, and task-side reset loops "
                        "are removed."
                    ),
                ),
                steward="network access",
                design_refs=(
                    "docs/designs/FUP_CONSUMPTION_WINDOWS.md",
                    "docs/SOT_RELATIONSHIP_MAP.md",
                    "docs/adr/0002-owner-command-transaction-boundary.md",
                ),
                test_refs=(
                    "tests/test_fup_evaluate_commits.py",
                    "tests/test_fup_contention_isolation.py",
                    "tests/test_fup_enforcement_hardening.py",
                    "tests/test_fup_increase_enforcement.py",
                    "tests/test_fup_hysteresis.py",
                    "tests/test_fup_notifications.py",
                    "tests/architecture/test_fup_enforcement_boundary.py",
                ),
            ),
        ),
    ),
    entrypoints=(
        "app.services.events.handlers.enforcement",
        "app.tasks.enforcement",
        "app.services.collections.*",
        "app.services.usage",
    ),
    rule="Billing, FUP, and admin actions resolve the desired access outcome "
    "once, map it to RADIUS state once, then let enforcement apply the "
    "network-side change.",
    automation=AutomationDomainCapabilities(
        target_types=("access.test_connection",),
        triggers=TEST_CONNECTION_TRIGGERS,
        actions=TEST_CONNECTION_ACTIONS,
        catalog_items=(
            AutomationCatalogItem(
                key="billing.test_connection.finance_review",
                label="Repeated Test Connection Finance review",
                group="Usage and access",
                state=AutomationCatalogState.available,
                explanation="Native customer Test Connection creation counts with staff Finance review notifications.",
                management_path="/admin/automation/workflows",
                trigger_keys=("billing.test_connection.created",),
                action_keys=("billing.test_connection.notify_finance",),
            ),
            AutomationCatalogItem(
                key="usage.radius_accounting_import",
                label="RADIUS accounting import",
                group="Usage and access",
                state=AutomationCatalogState.unavailable,
                explanation="The existing importer reads network usage on its configured schedule; no Center schedule trigger or import action is registered.",
            ),
            AutomationCatalogItem(
                key="usage.metering",
                label="Usage metering",
                group="Usage and access",
                state=AutomationCatalogState.unavailable,
                explanation="Usage totals are written by the existing metering owner; rules cannot yet start or change metering safely.",
            ),
            AutomationCatalogItem(
                key="usage.rating",
                label="Usage rating",
                group="Usage and access",
                state=AutomationCatalogState.unavailable,
                explanation="Usage rating remains an existing scheduled owner process and has no Center trigger or action contract.",
            ),
            AutomationCatalogItem(
                key="usage.fup_evaluation",
                label="Fair Usage Policy evaluation",
                group="Usage and access",
                state=AutomationCatalogState.unavailable,
                explanation="FUP decisions can change service access and remain under the existing policy and enforcement owners.",
            ),
            AutomationCatalogItem(
                key="usage.expired_fup_removal",
                label="Expired FUP removal",
                group="Usage and access",
                state=AutomationCatalogState.unavailable,
                explanation="Expiry and removal continue through the FUP owner; no Automation Center action is registered.",
            ),
            AutomationCatalogItem(
                key="usage.data_bundle_warning",
                label="Expiring data-bundle warning",
                group="Usage and access",
                state=AutomationCatalogState.unavailable,
                explanation="Warning timing and delivery remain managed by the existing usage and notification owners.",
            ),
            AutomationCatalogItem(
                key="access.stale_session_cleanup",
                label="Stale session cleanup",
                group="Usage and access",
                state=AutomationCatalogState.unavailable,
                explanation="Session cleanup is a protected maintenance job and has no business-rule action in the Center.",
            ),
            AutomationCatalogItem(
                key="access.active_session_reconstruction",
                label="Active-session reconstruction",
                group="Usage and access",
                state=AutomationCatalogState.unavailable,
                explanation="Session reconstruction repairs access observations through its existing owner; it is not a configurable action.",
            ),
            AutomationCatalogItem(
                key="access.device_login_radius_sync",
                label="Device-login RADIUS synchronization",
                group="Usage and access",
                state=AutomationCatalogState.unavailable,
                explanation="The synchronization process remains in the existing access service and has no Center trigger/action contract.",
            ),
            AutomationCatalogItem(
                key="access.enforcement_reconciliation",
                label="Access enforcement reconciliation",
                group="Usage and access",
                state=AutomationCatalogState.unavailable,
                explanation="Reconciliation may restrict or restore access and remains protected by the access lifecycle owner.",
            ),
            AutomationCatalogItem(
                key="access.consistency_audits",
                label="Access consistency audits",
                group="Usage and access",
                state=AutomationCatalogState.unavailable,
                explanation="These audits remain in their existing schedule; the Center does not yet provide approved schedule rules.",
            ),
        ),
    ),
)
