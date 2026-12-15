"""Durable conversational intake session helpers.

The AI intake owner records AI lifecycle, policy/version provenance and
generation evidence. Team Inbox remains the owner for conversation status,
routing, queueing, assignment and outbound delivery.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import cast
from uuid import UUID, uuid4, uuid5

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.ai_intake import (
    AiIntakeConfig,
    AiIntakeGenerationAttempt,
    AiIntakePolicy,
    AiIntakePolicyVersion,
    AiIntakeSession,
)
from app.models.event_store import EventStore
from app.models.service_team import ServiceTeam
from app.models.team_inbox import (
    InboxChannelType,
    InboxConversation,
    InboxConversationAssignment,
    InboxConversationStatus,
    InboxMessage,
    InboxMessageDirection,
)
from app.schemas.ai_intake import (
    APPROVED_ISP_INFORMATION_MAX_CHARS,
    DEFAULT_CLARIFICATION_QUESTIONS,
    PROSPECT_GUIDE_HEADING,
    PROSPECT_GUIDE_MAX_CHARS,
    AiClassifierAttemptStatus,
    AiCustomerResponseCompositionRequest,
    AiIntakeAffectAssessment,
    AiIntakeAffectSource,
    AiIntakeCategory,
    AiIntakeClassification,
    AiIntakeConnectionDiagnosisContext,
    AiIntakeContextMessage,
    AiIntakeExtractedFacts,
    AiIntakeIntent,
    AiIntakeMessageRole,
    AiIntakeMonitoringContext,
    AiIntakeNextAction,
    AiIntakeOntContext,
    AiIntakeOutcome,
    AiIntakePlaybookStepContext,
    AiIntakePortalGuideLink,
    AiIntakeRadiusContext,
    AiIntakeSafeCustomerIdentity,
    AiIntakeStatus,
    normalize_clarification_questions,
)
from app.schemas.ai_operations import (
    AiIntakeConfigMetadata,
    AiIntakeConfigUpsert,
    AiIntakeDepartmentMapping,
)
from app.schemas.chat import NATIVE_WIDGET_SURFACE_VALUES
from app.schemas.lead_intake import (
    AiLeadCandidateClassifiedEvent,
    AiLeadIntakeClassification,
    LeadCandidateAttribution,
    LeadCandidateReviewReason,
    LeadIntakeIntent,
    LeadIntakePartyType,
)
from app.services import (
    ai_intake,
    ai_intake_conversation_engine,
    ai_intake_graph,
    ai_intake_portal_guide,
    team_inbox_customer_completion,
    team_inbox_operations,
    team_inbox_routing,
    team_inbox_status,
)
from app.services.ai_intake_text import human_impersonation_violations
from app.services.events import emit_event
from app.services.events.types import EventType
from app.services.integrations import (
    installations,
    meta_social_capability,
    whatsapp_capability,
)
from app.services.integrations.connectors.meta_social_runtime import (
    META_SOCIAL_RECEIVE_CAPABILITY,
    META_SOCIAL_SEND_CAPABILITY,
)
from app.services.integrations.connectors.whatsapp_runtime import WHATSAPP_PROVIDER_META
from app.services.integrations.meta_social_installation import (
    get_meta_social_installation_projection,
)
from app.services.operator_tenant import OPERATOR_TENANT_ID
from app.services.owner_commands import (
    CommandContext,
    OwnerCommandDefinition,
    execute_owner_command,
)
from app.version import get_app_revision

SUPPORTED_CONVERSATIONAL_CHANNELS = frozenset(
    {
        InboxChannelType.whatsapp.value,
        InboxChannelType.facebook_messenger.value,
        InboxChannelType.instagram_dm.value,
        InboxChannelType.chat_widget.value,
    }
)
LEAD_IDENTITY_REQUIRED_INTENTS = frozenset({"new_connection", "coverage_request"})
# Outbound AI messages that show an account name carry this flag, so they are
# never replayed to a model as conversation history.
ACCOUNT_NAME_MESSAGE_FLAG = "ai_intake_contains_account_name"
ACCOUNT_CONFIRMATION_PROMPT_KEY = "account_confirmation_prompt_id"
ACCOUNT_CONFIRMATION_CLAIM_KEY = "account_confirmation_claim_id"
_CONFIRMATION_SENT_STATUSES = frozenset({"sent", "delivered", "read"})
_ACCOUNT_HISTORY_START_KEY = "account_history_start"
ACCOUNT_NAME_CONTEXT_PLACEHOLDER = (
    "[The assistant asked the customer to confirm the account it found.]"
)
AI_INTAKE_LINK_ACTOR = "ai:dotmac-virtual-assistant"
logger = logging.getLogger(__name__)
SUPPORTED_CONVERSATION_ENGINE_MODES = frozenset(
    {
        ai_intake_graph.CUSTOM_ENGINE_MODE,
        ai_intake_graph.LANGGRAPH_ENGINE_MODE,
    }
)
TERMINAL_SESSION_STATES = frozenset(
    {
        "completed",
        "stopped_human_takeover",
        "fallback_escalated",
        "resolved",
        "expired",
        "failed",
        "ineligible",
    }
)
DEFAULT_DISPLAY_NAME = "Dotmac Virtual Assistant"
DEFAULT_WELCOME_MESSAGE = (
    "Hello, I am Dotmac Virtual Assistant. I can help understand your request "
    "and connect you to the right team."
)
DEFAULT_QUEUE_POSITION_UPDATE_MINUTES = 10
DEFAULT_QUEUE_HEARTBEAT_MINUTES = 30
DEFAULT_QUEUE_HEARTBEAT_ENABLED = False
DEFAULT_CUSTOMER_RESPONSE_TIMEOUT_MINUTES = 5
DEFAULT_CUSTOMER_WAIT_HANDOFF_MINUTES = 10
MIN_CUSTOMER_WAIT_HANDOFF_MINUTES = 1
MAX_CUSTOMER_WAIT_HANDOFF_MINUTES = 1440
DEFAULT_QUEUE_TEMPLATES = {
    "initial": (
        "All our agents are currently engaged. You are number {position} in the "
        "queue. We will update you as your position changes."
    ),
    "position_update": "Quick update: you are now number {position} in the queue.",
    "heartbeat": (
        "We are still working to connect you with an agent. Thank you for "
        "your patience."
    ),
    "handoff": "Thanks for waiting. An agent has joined and will continue from here.",
}
APPROVED_QUEUE_TEMPLATE_VARIABLES = frozenset(
    {"current_visible_position", "position", "queue_position", "team_name"}
)
SUPPORTED_AI_INTENT_KEYS = frozenset(item.value for item in AiIntakeIntent)
SUPPORTED_AI_CATEGORY_KEYS = frozenset(item.value for item in AiIntakeCategory)
DEFAULT_DATA_CLEANUP_PROMPT = (
    "For NCC compliance, Dotmac needs your {fields}. You can share only the "
    "missing details, or tell us if you prefer not to disclose."
)
DEFAULT_DATA_CLEANUP_TEMPLATES = {
    "ask": DEFAULT_DATA_CLEANUP_PROMPT,
    "invalid_retry": (
        "I could not safely validate that detail. Please send only your "
        "{fields}, or tell us if you prefer not to disclose."
    ),
    "refused": ("No problem. I will leave that for the team to follow up if needed."),
    "saved": "Thank you. I have recorded the submitted profile details for review.",
    "follow_up": (
        "I will leave this for the team to follow up because I could not "
        "validate the requested details."
    ),
}
DEFAULT_GENDER_CHOICES = {
    "male": "male",
    "female": "female",
    "non_binary": "non_binary",
    "other": "other",
    "prefer_not_to_say": "unknown",
}
_AI_SESSION_COMMAND = OwnerCommandDefinition(
    owner="ai.intake",
    concern="AI conversational intake session lifecycle",
    name="execute_ai_intake_session_command",
)
_AI_POLICY_VERSION_COMMAND = OwnerCommandDefinition(
    owner="ai.intake",
    concern="AI conversational intake policy-version lifecycle",
    name="execute_ai_intake_policy_version_command",
)
_AI_POLICY_DRAFT_COMMAND = OwnerCommandDefinition(
    owner="ai.intake",
    concern="AI conversational intake configuration lifecycle",
    name="create_ai_intake_draft_policy",
)


def _lead_candidate_attribution(
    metadata: Mapping[str, object],
) -> LeadCandidateAttribution:
    raw = metadata.get("meta_referral_observation")
    values = dict(raw) if isinstance(raw, Mapping) else {}
    return LeadCandidateAttribution.model_validate(values)


def _native_campaign_attributed(metadata: Mapping[str, object]) -> bool:
    """Keep native campaign suppression separate from Meta acquisition evidence."""

    return any(
        metadata.get(key) not in (None, "", False, [], {})
        for key in (
            "campaign_id",
            "campaign_attributed",
            "campaign_attribution",
            "campaign_ref",
            "referral_campaign_id",
        )
    )


def _stage_lead_candidate_classified(
    db: Session,
    *,
    inbound: InboxMessage,
    conversation: InboxConversation,
    outcome: AiIntakeOutcome,
    metadata: dict[str, object],
) -> None:
    """Capture confident sales evidence before clarification or routing can lose it."""

    classification = outcome.classification
    if (
        conversation.channel_type
        not in {
            InboxChannelType.whatsapp.value,
            InboxChannelType.facebook_messenger.value,
            InboxChannelType.instagram_dm.value,
        }
        or outcome.status
        not in {
            AiIntakeStatus.classified,
            AiIntakeStatus.awaiting_follow_up,
            AiIntakeStatus.fallback,
        }
        or classification is None
        or classification.intent.value not in LEAD_IDENTITY_REQUIRED_INTENTS
        or conversation.subscriber_id is not None
    ):
        return
    config = db.get(AiIntakeConfig, outcome.config_id) if outcome.config_id else None
    threshold = float(config.confidence_threshold) if config else 0.75
    if classification.confidence < threshold:
        return
    review_reason = (
        LeadCandidateReviewReason.customer_type_required
        if classification.party_type.value == LeadIntakePartyType.unknown.value
        else LeadCandidateReviewReason.customer_type_low_confidence
        if classification.party_type_confidence < threshold
        else None
    )
    if review_reason is not None:
        metadata["ai_sales_candidate_review_reason"] = review_reason.value
        return
    metadata.pop("ai_sales_candidate_review_reason", None)
    event_id = uuid5(inbound.id, "ai-intake-lead-candidate-classified-v1")
    payload = AiLeadCandidateClassifiedEvent(
        tenant_id=OPERATOR_TENANT_ID,
        conversation_id=conversation.id,
        message_id=inbound.id,
        classification=AiLeadIntakeClassification(
            intent=LeadIntakeIntent(classification.intent.value),
            intent_confidence=classification.confidence,
            party_type=LeadIntakePartyType(classification.party_type.value),
            party_type_confidence=classification.party_type_confidence,
        ),
        provider_label=outcome.provider,
        model_label=outcome.model,
        attribution=_lead_candidate_attribution(metadata),
    )
    if db.scalar(select(EventStore.id).where(EventStore.event_id == event_id)) is None:
        emit_event(
            db,
            EventType.ai_intake_lead_candidate_classified,
            payload.model_dump(mode="json"),
            event_id=event_id,
            actor="ai.intake",
        )
    metadata["ai_lead_candidate_event_id"] = str(event_id)


@dataclass(frozen=True, slots=True)
class AiSessionProcessCommand:
    context: CommandContext
    limit: int = 100
    now: datetime | None = None


@dataclass(frozen=True, slots=True)
class AiSessionProcessResult:
    processed: int
    skipped: int
    failed: int


@dataclass(frozen=True, slots=True)
class AiSessionContext:
    session: AiIntakeSession
    policy: AiIntakePolicy | None
    version: AiIntakePolicyVersion | None


@dataclass(frozen=True, slots=True)
class AiMediaFirstHandoffPolicy:
    policy_id: UUID
    policy_version_id: UUID
    display_name: str
    customer_message: str
    fallback_team_id: UUID | None


def resolve_media_first_handoff_policy(
    db: Session,
    *,
    channel_type: str,
    provider: str,
    account_scope: str,
) -> AiMediaFirstHandoffPolicy | None:
    policy = (
        db.query(AiIntakePolicy)
        .filter(AiIntakePolicy.channel_type == channel_type)
        .filter(AiIntakePolicy.provider == provider)
        .filter(AiIntakePolicy.account_scope == account_scope)
        .filter(AiIntakePolicy.is_enabled.is_(True))
        .one_or_none()
    )
    if policy is None or policy.active_version_id is None:
        return None
    version = db.get(AiIntakePolicyVersion, policy.active_version_id)
    if version is None or not version.is_active or version.status != "activated":
        return None
    metadata = dict(version.metadata_ or {})
    templates = _mapping_dict(metadata.get("conversation_templates"))
    message = str(templates.get("media_first_handoff") or "").strip()
    if not message:
        message = (
            "Thanks for sending that. I cannot review attachments here, so I "
            "am passing this to our support team to take a closer look."
        )
    return AiMediaFirstHandoffPolicy(
        policy_id=policy.id,
        policy_version_id=version.id,
        display_name=version.display_name or DEFAULT_DISPLAY_NAME,
        customer_message=message[
            : ai_intake_conversation_engine.HANDOFF_MESSAGE_MAX_CHARS
        ],
        fallback_team_id=policy.fallback_team_id,
    )


@dataclass(slots=True)
class _PreviewConversation:
    id: UUID
    channel_type: str
    status: str
    metadata_: dict[str, object]
    subscriber_id: UUID | None = None
    contact_address: str | None = None
    external_thread_id: str | None = None


@dataclass(frozen=True, slots=True)
class CustomerWaitHandoffPolicy:
    """Typed policy for handing an inactive AI conversation to humans."""

    handoff_minutes: int = DEFAULT_CUSTOMER_WAIT_HANDOFF_MINUTES

    def __post_init__(self) -> None:
        if isinstance(self.handoff_minutes, bool) or not isinstance(
            self.handoff_minutes, int
        ):
            raise ValueError("Customer wait handoff must be a whole number of minutes")
        if not (
            MIN_CUSTOMER_WAIT_HANDOFF_MINUTES
            <= self.handoff_minutes
            <= MAX_CUSTOMER_WAIT_HANDOFF_MINUTES
        ):
            raise ValueError("Customer wait handoff must be between 1 and 1440 minutes")


@dataclass(frozen=True, slots=True)
class AiPolicyDraftRevision:
    """Which draft, at which save count, an editor was showing."""

    version_id: UUID
    revision: int


@dataclass(frozen=True, slots=True)
class AiPolicyVersionDraftCommand:
    context: CommandContext
    policy_id: UUID
    base_version_id: UUID | None = None
    display_name: str | None = None
    welcome_message: str | None = None
    business_tone: str | None = None
    business_instructions: str | None = None
    approved_isp_information: str | None = None
    intent_definitions: tuple[Mapping[str, object], ...] = ()
    clarification_questions: tuple[str, str] | None = None
    intent_team_mappings: tuple[Mapping[str, object], ...] = ()
    queue_templates: Mapping[str, object] | None = None
    escalation_rules: Mapping[str, object] | None = None
    customer_wait_handoff_policy: CustomerWaitHandoffPolicy | None = None
    data_cleanup_policy: Mapping[str, object] | None = None
    conversational_engine_enabled: bool | None = None
    conversation_engine_mode: str | None = None
    permitted_identifiers: tuple[str, ...] | None = None
    tool_config: Mapping[str, object] | None = None
    conversation_policy: Mapping[str, object] | None = None
    conversation_templates: Mapping[str, object] | None = None
    channel_overrides: Mapping[str, object] | None = None
    replace_existing_draft: bool = True
    expected_draft: AiPolicyDraftRevision | None = None


@dataclass(frozen=True, slots=True)
class AiDraftPolicyCommand:
    context: CommandContext
    channel_type: str
    provider: str
    account_scope: str
    display_name: str | None = None
    fallback_team_id: UUID | None = None
    base_version_id: UUID | None = None
    welcome_message: str | None = None
    business_tone: str | None = None
    business_instructions: str | None = None
    approved_isp_information: str | None = None
    intent_definitions: tuple[Mapping[str, object], ...] = ()
    clarification_questions: tuple[str, str] | None = None
    intent_team_mappings: tuple[Mapping[str, object], ...] = ()
    queue_templates: Mapping[str, object] | None = None
    escalation_rules: Mapping[str, object] | None = None
    customer_wait_handoff_policy: CustomerWaitHandoffPolicy | None = None
    data_cleanup_policy: Mapping[str, object] | None = None
    conversational_engine_enabled: bool | None = None
    conversation_engine_mode: str | None = None
    permitted_identifiers: tuple[str, ...] | None = None
    tool_config: Mapping[str, object] | None = None
    conversation_policy: Mapping[str, object] | None = None
    conversation_templates: Mapping[str, object] | None = None
    channel_overrides: Mapping[str, object] | None = None
    replace_existing_draft: bool = False
    expected_draft: AiPolicyDraftRevision | None = None


@dataclass(frozen=True, slots=True)
class AiPolicyVersionActivateCommand:
    context: CommandContext
    version_id: UUID
    actor_person_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class AiPolicyDisableCommand:
    context: CommandContext
    policy_id: UUID | None = None
    channel_type: str | None = None
    provider: str | None = None
    account_scope: str | None = None


@dataclass(frozen=True, slots=True)
class AiPolicyVersionValidationOutcome:
    policy_id: UUID
    version_id: UUID
    valid: bool
    errors: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AiPolicyPreviewCommand:
    context: CommandContext
    version_id: UUID
    customer_message: str
    channel_type: str | None = None
    preview_mode: str = "simulation"


PREVIEW_CLASSIFICATION_SOURCE_CLASSIFIER = "classifier"
PREVIEW_CLASSIFICATION_SOURCE_OFFLINE_RULES = "offline_rules"


@dataclass(frozen=True, slots=True)
class AiPolicyPreviewResult:
    version_id: UUID
    interpreted_intent: str | None
    category: str | None
    confidence: float | None
    current_state: dict[str, object]
    next_action: str
    response_text: str | None
    handoff_decision: bool
    destination_team_id: str | None
    destination_team_name: str | None
    tool_executions: tuple[dict[str, object], ...]
    preview_mode: str
    classification_source: str = PREVIEW_CLASSIFICATION_SOURCE_CLASSIFIER


@dataclass(frozen=True, slots=True)
class AiPolicyVersionOutcome:
    policy_id: UUID
    version_id: UUID
    version_number: int
    status: str
    active_version_id: UUID | None


@dataclass(frozen=True, slots=True)
class AiDraftPolicyOutcome:
    policy_id: UUID
    version_id: UUID
    version_number: int
    policy_enabled: bool
    version_status: str
    active_version_id: UUID | None
    channel_type: str
    provider: str
    account_scope: str
    scope_key: str


@dataclass(frozen=True, slots=True)
class AiPolicyDisableOutcome:
    policy_id: UUID
    active_version_id: UUID | None
    policy_enabled: bool
    legacy_config_id: UUID | None
    legacy_config_enabled: bool | None


@dataclass(frozen=True, slots=True)
class AiPolicyVersionHistoryRow:
    """Bounded, non-editable evidence for the policy administration screen."""

    version_id: UUID
    version_number: int
    status: str
    is_active: bool
    created_at: datetime
    activated_at: datetime | None
    superseded_at: datetime | None


def is_supported_channel(channel_type: str | None) -> bool:
    return str(channel_type or "").strip() in SUPPORTED_CONVERSATIONAL_CHANNELS


def _normalize_text(value: str | None, *, field: str, limit: int = 160) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"AI intake {field} is required")
    return text[:limit]


def _normalize_conversation_engine_mode(value: str | None) -> str:
    mode = str(value or ai_intake_graph.CUSTOM_ENGINE_MODE).strip()
    if mode not in SUPPORTED_CONVERSATION_ENGINE_MODES:
        raise ValueError("AI intake conversation engine mode is unsupported")
    return mode


def _provider_scope_key(provider: str, account_scope: str) -> str:
    return f"{provider}:{account_scope}"


def _active_service_team_id(
    db: Session, team_id: UUID | None, *, field: str
) -> UUID | None:
    if team_id is None:
        return None
    team = db.get(ServiceTeam, team_id)
    if team is None or not team.is_active:
        raise ValueError(f"AI intake {field} must reference an active team")
    return team.id


#: ``AiIntakePolicyVersion.metadata`` key holding the fallback team the version
#: was drafted with. Activation copies it onto the live policy.
VERSION_FALLBACK_TEAM_KEY = "fallback_team_id"


def version_fallback_team_id(
    policy: AiIntakePolicy, version: AiIntakePolicyVersion | None
) -> UUID | None:
    """Return the fallback team carried by a policy version.

    Versions drafted before the team was versioned have no key and inherit the
    policy's live team. A malformed stored value resolves to no team, so
    activation fails closed instead of guessing.
    """

    metadata = (
        dict(version.metadata_ or {})
        if version is not None and isinstance(version.metadata_, Mapping)
        else {}
    )
    if VERSION_FALLBACK_TEAM_KEY not in metadata:
        return policy.fallback_team_id
    raw = metadata.get(VERSION_FALLBACK_TEAM_KEY)
    if raw in (None, ""):
        return None
    try:
        return UUID(str(raw))
    except (TypeError, ValueError):
        return None


def _validate_mapping_team_references(
    db: Session, mappings: tuple[Mapping[str, object], ...]
) -> None:
    for mapping in mappings:
        if mapping.get("enabled") is False:
            continue
        raw_team_id = mapping.get("service_team_id") or mapping.get("team_id")
        if raw_team_id in (None, ""):
            continue
        try:
            team_id = UUID(str(raw_team_id))
        except (TypeError, ValueError) as exc:
            raise ValueError("AI intake intent mapping team id is invalid") from exc
        _active_service_team_id(db, team_id, field="intent mapping team")


def _validate_whatsapp_provider_scope(
    db: Session, *, provider: str, account_scope: str
) -> None:
    if provider != WHATSAPP_PROVIDER_META:
        raise ValueError("WhatsApp AI intake provider scope is unsupported")
    try:
        send_binding = whatsapp_capability.require_binding(
            db, capability_id=whatsapp_capability.WHATSAPP_SEND_CAPABILITY
        )
        receive_binding = whatsapp_capability.require_binding(
            db, capability_id=whatsapp_capability.WHATSAPP_RECEIVE_CAPABILITY
        )
    except installations.InstallationError as exc:
        raise ValueError(
            "WhatsApp AI intake requires enabled send and receive capabilities"
        ) from exc
    send_revision = send_binding.installation.current_config_revision
    receive_revision = receive_binding.installation.current_config_revision
    if send_revision is None or receive_revision is None:
        raise ValueError(
            "WhatsApp AI intake requires validated configuration revisions"
        )
    config = dict(send_revision.config_json or {})
    configured_phone_number_id = str(config.get("phone_number_id") or "").strip()
    if not configured_phone_number_id:
        raise ValueError("WhatsApp AI intake requires a configured phone number id")
    if configured_phone_number_id != account_scope:
        raise ValueError("WhatsApp AI intake account scope must match phone number id")
    receive_config = dict(receive_revision.config_json or {})
    receive_phone_number_id = str(receive_config.get("phone_number_id") or "").strip()
    if receive_phone_number_id and receive_phone_number_id != account_scope:
        raise ValueError("WhatsApp inbound capability uses a different account scope")


def _validate_meta_social_provider_scope(
    db: Session, *, channel_type: str, provider: str, account_scope: str
) -> None:
    if provider != meta_social_capability.META_SOCIAL_CONNECTOR_KEY:
        raise ValueError("Meta private-message AI intake provider scope is unsupported")
    try:
        meta_social_capability.require_binding(
            db, capability_id=META_SOCIAL_SEND_CAPABILITY
        )
        meta_social_capability.require_binding(
            db, capability_id=META_SOCIAL_RECEIVE_CAPABILITY
        )
    except installations.InstallationError as exc:
        raise ValueError(
            "Meta private-message AI intake requires enabled send and receive capabilities"
        ) from exc
    projection = get_meta_social_installation_projection(db)
    expected_scope = (
        projection.facebook_page_id
        if channel_type == InboxChannelType.facebook_messenger.value
        else projection.instagram_account_id
    )
    if not expected_scope or expected_scope != account_scope:
        raise ValueError(
            "Meta private-message AI intake account scope is not configured"
        )


def _validate_provider_scope(
    db: Session, *, channel_type: str, provider: str, account_scope: str
) -> None:
    if channel_type not in SUPPORTED_CONVERSATIONAL_CHANNELS:
        raise ValueError(
            "AI intake supports only WhatsApp, Messenger, Instagram DM, and chat widget"
        )
    if account_scope.lower() in {"any", "global", "default"}:
        raise ValueError("AI intake draft policy requires an explicit account scope")
    if channel_type == InboxChannelType.whatsapp.value:
        _validate_whatsapp_provider_scope(
            db, provider=provider, account_scope=account_scope
        )
        return
    if channel_type == InboxChannelType.chat_widget.value:
        fiber_scope = provider == "fiber_website" and account_scope == "fiber.dotmac.ng"
        native_scope = (
            provider == "native_widget"
            and account_scope in NATIVE_WIDGET_SURFACE_VALUES
        )
        if not fiber_scope and not native_scope:
            raise ValueError(
                "Chat widget AI intake requires a registered Fiber, portal, or "
                "mobile-app scope"
            )
        return
    _validate_meta_social_provider_scope(
        db,
        channel_type=channel_type,
        provider=provider,
        account_scope=account_scope,
    )


def create_draft_policy(
    db: Session, command: AiDraftPolicyCommand
) -> AiDraftPolicyOutcome:
    """Create or update an inactive policy shell and one editable draft version."""

    def _operation() -> AiDraftPolicyOutcome:
        channel = _normalize_text(command.channel_type, field="channel", limit=40)
        provider = _normalize_text(command.provider, field="provider", limit=80)
        account_scope = _normalize_text(
            command.account_scope, field="account scope", limit=160
        )
        _validate_provider_scope(
            db,
            channel_type=channel,
            provider=provider,
            account_scope=account_scope,
        )
        fallback_team_id = _active_service_team_id(
            db, command.fallback_team_id, field="fallback team"
        )
        _validate_mapping_team_references(db, command.intent_team_mappings)
        scope_key = _provider_scope_key(provider, account_scope)
        conflicting_policy = (
            db.query(AiIntakePolicy)
            .filter(AiIntakePolicy.scope_key == scope_key)
            .filter(AiIntakePolicy.channel_type == channel)
            .filter(
                (AiIntakePolicy.provider != provider)
                | (AiIntakePolicy.account_scope != account_scope)
            )
            .one_or_none()
        )
        if conflicting_policy is not None:
            raise ValueError(
                "AI intake policy identity conflicts with an existing policy"
            )
        policy = (
            db.query(AiIntakePolicy)
            .filter(AiIntakePolicy.scope_key == scope_key)
            .filter(AiIntakePolicy.channel_type == channel)
            .filter(AiIntakePolicy.provider == provider)
            .filter(AiIntakePolicy.account_scope == account_scope)
            .with_for_update()
            .one_or_none()
        )
        if policy is None:
            draft_display_name = (
                str(command.display_name or DEFAULT_DISPLAY_NAME).strip()[:120]
                or DEFAULT_DISPLAY_NAME
            )
            policy = AiIntakePolicy(
                legacy_config_id=None,
                scope_key=scope_key,
                channel_type=channel,
                provider=provider,
                account_scope=account_scope,
                display_name=draft_display_name,
                is_enabled=False,
                active_version_id=None,
                fallback_team_id=fallback_team_id,
                metadata_={
                    "created_reason": command.context.reason,
                    "created_from": "canonical_draft_policy_command",
                },
            )
            db.add(policy)
            db.flush()
        else:
            draft_display_name = (
                str(
                    command.display_name or policy.display_name or DEFAULT_DISPLAY_NAME
                ).strip()[:120]
                or DEFAULT_DISPLAY_NAME
            )
            if not policy.is_enabled and policy.active_version_id is None:
                policy.display_name = draft_display_name
            if policy.active_version_id is None:
                policy.fallback_team_id = fallback_team_id
            policy.metadata_ = {
                **dict(policy.metadata_ or {}),
                "last_draft_reason": command.context.reason,
            }
        outcome = _create_or_update_draft_policy_version_locked(
            db,
            command=AiPolicyVersionDraftCommand(
                context=command.context,
                policy_id=policy.id,
                base_version_id=command.base_version_id,
                display_name=draft_display_name,
                welcome_message=command.welcome_message,
                business_tone=command.business_tone,
                business_instructions=command.business_instructions,
                approved_isp_information=command.approved_isp_information,
                intent_definitions=command.intent_definitions,
                clarification_questions=command.clarification_questions,
                intent_team_mappings=command.intent_team_mappings,
                queue_templates=command.queue_templates,
                escalation_rules=command.escalation_rules,
                customer_wait_handoff_policy=command.customer_wait_handoff_policy,
                data_cleanup_policy=command.data_cleanup_policy,
                conversational_engine_enabled=command.conversational_engine_enabled,
                conversation_engine_mode=command.conversation_engine_mode,
                permitted_identifiers=command.permitted_identifiers,
                tool_config=command.tool_config,
                conversation_policy=command.conversation_policy,
                conversation_templates=command.conversation_templates,
                channel_overrides=command.channel_overrides,
                replace_existing_draft=command.replace_existing_draft,
                expected_draft=command.expected_draft,
            ),
        )
        draft_version = db.get(AiIntakePolicyVersion, outcome.version_id)
        if draft_version is not None:
            draft_version.metadata_ = {
                **dict(draft_version.metadata_ or {}),
                VERSION_FALLBACK_TEAM_KEY: (
                    str(fallback_team_id) if fallback_team_id is not None else None
                ),
            }
        if policy.active_version_id is None:
            policy.is_enabled = False
        db.flush()
        return AiDraftPolicyOutcome(
            policy_id=policy.id,
            version_id=outcome.version_id,
            version_number=outcome.version_number,
            policy_enabled=policy.is_enabled,
            version_status=outcome.status,
            active_version_id=policy.active_version_id,
            channel_type=policy.channel_type,
            provider=policy.provider,
            account_scope=policy.account_scope,
            scope_key=policy.scope_key,
        )

    return execute_owner_command(
        db,
        definition=_AI_POLICY_DRAFT_COMMAND,
        context=command.context,
        operation=_operation,
    )


DRAFT_REVISION_KEY = "draft_revision"


def _refuse_stale_draft_edit(
    db: Session,
    *,
    policy: AiIntakePolicy,
    existing_draft: AiIntakePolicyVersion | None,
    expected: AiPolicyDraftRevision | None,
) -> None:
    if expected is None or existing_draft is None:
        return
    expected_version = db.get(AiIntakePolicyVersion, expected.version_id)
    if expected_version is None or expected_version.policy_id != policy.id:
        return
    if (
        existing_draft.id != expected.version_id
        or draft_revision(existing_draft) != expected.revision
    ):
        raise ValueError(
            "This draft was saved by someone else after you opened it. "
            "Reload the page to see their changes, then apply yours again."
        )


def draft_revision(version: AiIntakePolicyVersion | None) -> int:
    """How many times a draft has been saved; 0 for drafts saved before counting."""

    if version is None:
        return 0
    raw = _mapping_dict(version.metadata_).get(DRAFT_REVISION_KEY)
    if isinstance(raw, bool) or not isinstance(raw, int):
        return 0
    return max(0, raw)


def _next_policy_version_number(db: Session, policy_id: UUID) -> int:
    latest = (
        db.query(func.max(AiIntakePolicyVersion.version_number))
        .filter(AiIntakePolicyVersion.policy_id == policy_id)
        .scalar()
        or 0
    )
    return int(latest) + 1


def _mapping_dict(value: object) -> dict[str, object]:
    if isinstance(value, Mapping):
        return dict(value)
    return {}


#: (minimum, maximum) for each numeric escalation rule the runtime reads. The
#: same bounds the admin form offers; the owner refuses anything outside them
#: rather than letting the runtime projection clamp it silently.
ESCALATION_RULE_BOUNDS: dict[str, tuple[float, float]] = {
    "confidence_threshold": (0.0, 1.0),
    "max_clarification_turns": (0, 5),
    "escalate_after_minutes": (1, 1440),
    "customer_response_timeout_minutes": (1, 1440),
    "customer_wait_handoff_minutes": (
        MIN_CUSTOMER_WAIT_HANDOFF_MINUTES,
        MAX_CUSTOMER_WAIT_HANDOFF_MINUTES,
    ),
}
_ESCALATION_RULE_LABELS = {
    "confidence_threshold": "Confidence threshold",
    "max_clarification_turns": "Clarification turns",
    "escalate_after_minutes": "Escalate after minutes",
    "customer_response_timeout_minutes": "Customer response timeout",
    "customer_wait_handoff_minutes": "Customer wait before handoff",
}


def _validate_escalation_rules(rules: Mapping[str, object] | None) -> None:
    for key, (low, high) in ESCALATION_RULE_BOUNDS.items():
        if rules is None or rules.get(key) is None:
            continue
        raw = rules.get(key)
        label = _ESCALATION_RULE_LABELS[key]
        if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
            raise ValueError(f"{label} must be a number")
        try:
            value = float(raw)
        except ValueError as exc:
            raise ValueError(f"{label} must be a number") from exc
        if key != "confidence_threshold" and not value.is_integer():
            raise ValueError(f"{label} must be a whole number")
        if not low <= value <= high:
            raise ValueError(
                f"{label} must be between {_format_bound(low)} and {_format_bound(high)}"
            )


def _format_bound(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def _validate_channel_overrides(overrides: object) -> None:
    if overrides is None:
        return
    if not isinstance(overrides, Mapping):
        raise ValueError("Channel overrides must be an object keyed by channel")
    allowed_keys = set(ai_intake_conversation_engine.CHANNEL_OVERRIDE_KEYS)
    for channel, override in overrides.items():
        if str(channel) not in SUPPORTED_CONVERSATIONAL_CHANNELS:
            raise ValueError(
                f"Channel override '{channel}' is not a supported AI intake channel"
            )
        if not isinstance(override, Mapping):
            raise ValueError(f"Channel override '{channel}' must be an object")
        unknown = sorted(str(key) for key in override if str(key) not in allowed_keys)
        if unknown:
            raise ValueError(
                f"Channel override '{channel}' has unsupported settings: "
                + ", ".join(unknown)
                + ". Supported: "
                + ", ".join(ai_intake_conversation_engine.CHANNEL_OVERRIDE_KEYS)
            )


#: Rule actions the editor offers, in display order. ``respond`` and
#: ``invoke_tool`` are stored aliases of ``provide_guidance`` and
#: ``execute_tool``.
RULE_ACTION_ALIASES = {"respond": "provide_guidance", "invoke_tool": "execute_tool"}
RULE_EDITOR_ACTIONS: tuple[str, ...] = (
    "handoff",
    "provide_guidance",
    "request_field",
    "execute_tool",
    "mark_resolved",
)
RULE_EDITOR_CONDITIONS: tuple[str, ...] = (
    "intent",
    "category",
    "customer_identified",
    "human_requested",
    "turn_count",
    "field_present",
    "field_value",
    "monitoring_status",
    "radius_status",
    "ont_status",
    "tool_result",
)
_BOOLEAN_RULE_CONDITIONS = frozenset({"customer_identified", "human_requested"})
_FIELD_RULE_CONDITIONS = frozenset({"field_present", "field_value"})
_TRUE_TEXT = frozenset({"true", "1", "yes", "on"})


def rule_field_options() -> tuple[str, ...]:
    """Facts a rule condition can name.

    Only the portal ID is readable as an identifier; email and phone are
    satisfied by a confirmed account, not by a stored value, so a condition
    on them could never match.
    """

    return tuple(
        dict.fromkeys(
            (
                "portal_id",
                *ai_intake_conversation_engine.SAFE_FALLBACK_QUESTION_COPY.keys(),
                *ai_intake_conversation_engine.EXTRACTED_CONDITION_FACT_KEYS,
            )
        )
    )


def request_field_options() -> tuple[str, ...]:
    """Fields a ``request_field`` rule can ask the customer for."""

    return (
        *ai_intake_conversation_engine.DEFAULT_IDENTIFIER_REQUEST_ORDER,
        *ai_intake_conversation_engine.SAFE_FALLBACK_QUESTION_COPY.keys(),
    )


def _rule_flag(value: object, *, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in _TRUE_TEXT


def normalize_troubleshooting_rule(
    raw: Mapping[str, object], *, strict: bool
) -> dict[str, object]:
    """Return a rule in the one shape the editor shows and the engine reads.

    Older shapes are converted: legacy ``fact`` / ``intent`` / ``category``
    conditions without a type, and the earlier editor's ``action`` object.
    Keys the editor does not show (``reason``, ``priority``,
    ``question_purpose`` ...) are kept. ``strict`` refuses a condition or
    action the engine does not support instead of passing it through.
    """

    rule: dict[str, object] = {
        str(key): value for key, value in raw.items() if key != "condition"
    }
    raw_action = raw.get("action")
    if isinstance(raw_action, Mapping):
        for key in ("tool", "destination_team_id", "field"):
            if raw_action.get(key) and not rule.get(key):
                rule[key] = raw_action.get(key)
        raw_action = raw_action.get("type")
    action = str(raw_action or "").strip()
    action = RULE_ACTION_ALIASES.get(action, action)
    raw_condition = raw.get("condition")
    source = dict(raw_condition) if isinstance(raw_condition, Mapping) else {}
    condition_type = str(source.get("type") or "").strip()
    if not condition_type:
        if "fact" in source:
            source["field"] = source.get("fact")
            if "equals" in source:
                condition_type = "field_value"
                source["value"] = source.get("equals")
            else:
                condition_type = "field_present"
        elif "intent" in source:
            condition_type = "intent"
        elif "category" in source:
            condition_type = "category"
    value = source.get("value")
    if value is None:
        for key in (condition_type, "status", "equals"):
            if key and key in source:
                value = source.get(key)
                break
    operator = str(source.get("operator") or "").strip() or (
        ">=" if condition_type == "turn_count" else "equals"
    )
    condition: dict[str, object] = {"type": condition_type, "operator": operator}
    if condition_type in _BOOLEAN_RULE_CONDITIONS:
        flag = _rule_flag(value, default=True)
        condition[condition_type] = flag
        condition["value"] = "true" if flag else "false"
    elif condition_type == "turn_count":
        try:
            condition["value"] = int(str(value if value is not None else 0))
        except ValueError as exc:
            if strict:
                raise ValueError(
                    "A troubleshooting rule turn count must be a whole number"
                ) from exc
            condition["value"] = 0
    else:
        condition["value"] = "" if value is None else value
    if condition_type in _FIELD_RULE_CONDITIONS:
        condition["field"] = str(source.get("field") or "").strip()
    if condition_type == "tool_result":
        condition["tool"] = str(source.get("tool") or "").strip()
    rule["condition"] = condition
    rule["action"] = action
    rule["enabled"] = _rule_flag(raw.get("enabled"), default=True)
    rule["response"] = str(raw.get("response") or "").strip()
    for key in ("tool", "field", "destination_team_id"):
        rule[key] = str(rule.get(key) or "").strip()
    if strict:
        _refuse_unsupported_rule(rule)
    return rule


def _refuse_unsupported_rule(
    rule: Mapping[str, object],
    *,
    label: str = "Troubleshooting rule",
    condition_required: bool = True,
) -> None:
    lower = label[0].lower() + label[1:]
    condition = _mapping_dict(rule.get("condition"))
    condition_type = str(condition.get("type") or "")
    action = str(rule.get("action") or "")
    if (condition_required or "condition" in rule) and (
        condition_type not in ai_intake_conversation_engine.SUPPORTED_RULE_CONDITIONS
    ):
        raise ValueError(
            f"{label} condition '{condition_type or 'none'}' is not "
            "supported. Choose one of: " + ", ".join(RULE_EDITOR_CONDITIONS)
        )
    if action not in ai_intake_conversation_engine.SUPPORTED_RULE_ACTIONS:
        raise ValueError(
            f"{label} action '{action or 'none'}' is not supported. "
            "Choose one of: " + ", ".join(RULE_EDITOR_ACTIONS)
        )
    if condition_type in _FIELD_RULE_CONDITIONS and (
        str(condition.get("field") or "") not in rule_field_options()
    ):
        raise ValueError(f"A {lower} field condition needs a valid field")
    if condition_type == "tool_result" and (
        str(condition.get("tool") or "")
        not in ai_intake_conversation_engine.TOOL_CATALOG
    ):
        raise ValueError(f"A {lower} tool-result condition needs a tool")
    if action == "execute_tool" and (
        str(rule.get("tool") or "") not in ai_intake_conversation_engine.TOOL_CATALOG
    ):
        raise ValueError(f"A {lower} tool action needs a tool")
    if action == "request_field" and (
        str(rule.get("field") or "") not in request_field_options()
    ):
        raise ValueError(f"A {lower} field request needs a field")
    if action == "provide_guidance" and not str(rule.get("response") or ""):
        raise ValueError(f"A {lower} that gives guidance needs the guidance text")


def normalize_troubleshooting_rules(
    raw: object, *, strict: bool
) -> list[dict[str, object]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        if strict:
            raise ValueError("Troubleshooting rules must be a list")
        return []
    rules: list[dict[str, object]] = []
    for item in raw:
        if isinstance(item, Mapping):
            rules.append(normalize_troubleshooting_rule(item, strict=strict))
        elif strict:
            raise ValueError("Each troubleshooting rule must be an object")
    return rules


# --- Behaviour settings ----------------------------------------------------
# Defaults that used to be fixed in code. Each is read from the version's
# conversation_policy, normalized and bounded here on every save, and
# re-checked at activation for versions saved earlier.

TOOL_FAILURE_HANDOFF_STATUSES: tuple[str, ...] = ("unavailable", "unauthorized")
BEHAVIOUR_SETTING_KEYS: tuple[str, ...] = (
    "fact_questions",
    "inquiry_plans",
    "playbooks",
    "tool_failure_handoff_statuses",
    "allow_category_menu_clarification",
    "require_identity_before_tools",
    "identity_lookup_limit",
    "classifier_history_messages",
    "additional_handoff_phrases",
    "portal_guide",
)


def _clean_text(value: object) -> str:
    return " ".join(str(value or "").split())


def _bounded_setting(value: object, *, low: int, high: int, message: str) -> int:
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError(message) from exc
    if not low <= parsed <= high:
        raise ValueError(message)
    return parsed


def normalize_fact_questions(raw: object, *, strict: bool) -> dict[str, object]:
    """Keep only wording that differs from the built-in default."""

    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        if strict:
            raise ValueError("Question wording must be an object keyed by fact")
        return {}
    engine = ai_intake_conversation_engine
    result: dict[str, object] = {}
    for raw_key, raw_value in raw.items():
        key = str(raw_key or "").strip()
        if key not in engine.SAFE_FALLBACK_QUESTION_COPY:
            if strict:
                raise ValueError(f"Question wording names an unknown fact '{key}'")
            continue
        value = raw_value if isinstance(raw_value, Mapping) else {}
        question = _clean_text(value.get("question"))
        purpose = _clean_text(value.get("purpose"))
        if strict and len(question) > engine.FACT_QUESTION_MAX_CHARS:
            raise ValueError(
                f"The question for '{key}' is longer than "
                f"{engine.FACT_QUESTION_MAX_CHARS} characters"
            )
        if strict and len(purpose) > engine.FACT_PURPOSE_MAX_CHARS:
            raise ValueError(
                f"The purpose for '{key}' is longer than "
                f"{engine.FACT_PURPOSE_MAX_CHARS} characters"
            )
        if question == engine.SAFE_FALLBACK_QUESTION_COPY[key]:
            question = ""
        if purpose == engine.DEFAULT_FACT_PURPOSES.get(key, ""):
            purpose = ""
        if question or purpose:
            result[key] = {"question": question, "purpose": purpose}
    return result


def normalize_inquiry_plans(raw: object, *, strict: bool) -> list[dict[str, object]]:
    """Coerce editor values into the plan shape the engine reads."""

    if raw is None:
        return []
    if not isinstance(raw, list):
        if strict:
            raise ValueError("AI intake inquiry plans must be a list")
        return []
    engine = ai_intake_conversation_engine
    plans: list[dict[str, object]] = []
    for raw_plan in raw:
        if not isinstance(raw_plan, Mapping):
            if strict:
                raise ValueError("AI intake inquiry plan entries must be objects")
            continue
        plan: dict[str, object] = {str(key): value for key, value in raw_plan.items()}
        intent = str(raw_plan.get("intent") or "").strip()
        category = str(raw_plan.get("category") or "").strip()
        plan["intent"] = intent
        if category:
            plan["category"] = category
        else:
            plan.pop("category", None)
        plan["key"] = (
            str(raw_plan.get("key") or "").strip() or f"{intent}_{category or 'any'}"
        )[:80]
        raw_tools = raw_plan.get("allowed_tools")
        plan["allowed_tools"] = [
            str(tool).strip()
            for tool in (raw_tools if isinstance(raw_tools, list) else [])
            if str(tool).strip()
        ]
        tone = _clean_text(raw_plan.get("tone_requirements"))
        if tone:
            plan["tone_requirements"] = tone
        else:
            plan.pop("tone_requirements", None)
        facts: list[dict[str, object]] = []
        raw_facts = raw_plan.get("facts")
        for index, raw_fact in enumerate(
            raw_facts if isinstance(raw_facts, list) else []
        ):
            if not isinstance(raw_fact, Mapping):
                if strict:
                    raise ValueError("AI intake inquiry plan facts must be objects")
                continue
            fact: dict[str, object] = {
                str(key): value for key, value in raw_fact.items()
            }
            fact["key"] = str(
                raw_fact.get("key") or raw_fact.get("field") or ""
            ).strip()
            fact.pop("field", None)
            try:
                fact["priority"] = int(str(raw_fact.get("priority")).strip())
            except (TypeError, ValueError) as exc:
                if strict:
                    raise ValueError(
                        "AI intake inquiry plan fact priority must be an integer"
                    ) from exc
                fact["priority"] = max(0, 100 - index * 10)
            fact["required"] = _rule_flag(raw_fact.get("required"), default=True)
            for text_key, limit in (
                ("purpose", engine.FACT_PURPOSE_MAX_CHARS),
                ("fallback_prompt", engine.FACT_QUESTION_MAX_CHARS),
            ):
                text = _clean_text(raw_fact.get(text_key))
                if strict and len(text) > limit:
                    raise ValueError(
                        f"AI intake inquiry plan fact {text_key.replace('_', ' ')} "
                        f"is longer than {limit} characters"
                    )
                # Wording equal to the default is not stored, so later edits
                # to the fact's wording still reach this plan.
                default_text = (
                    engine.DEFAULT_FACT_PURPOSES.get(str(fact["key"]), "")
                    if text_key == "purpose"
                    else engine.SAFE_FALLBACK_QUESTION_COPY.get(str(fact["key"]), "")
                )
                if text == default_text:
                    text = ""
                if text:
                    fact[text_key] = text
                else:
                    fact.pop(text_key, None)
            facts.append(fact)
        plan["facts"] = facts
        plans.append(plan)
    if strict:
        if not plans:
            raise ValueError(
                "Add at least one question plan, or switch custom question plans "
                "off to use the built-in plans"
            )
        _validate_inquiry_plans({"inquiry_plans": plans})
    return plans


def normalize_playbooks(raw: object, *, strict: bool) -> list[dict[str, object]]:
    """Playbooks in the editor's shape; steps share the rule shape."""

    if raw is None:
        return []
    if not isinstance(raw, list):
        if strict:
            raise ValueError("AI intake playbooks must be a list")
        return []
    playbooks: list[dict[str, object]] = []
    for raw_playbook in raw:
        if not isinstance(raw_playbook, Mapping):
            if strict:
                raise ValueError("AI intake playbook entries must be objects")
            continue
        playbook: dict[str, object] = {
            str(key): value for key, value in raw_playbook.items()
        }
        intent = str(raw_playbook.get("intent") or "").strip()
        category = str(raw_playbook.get("category") or "").strip()
        if strict and intent and intent not in SUPPORTED_AI_INTENT_KEYS:
            raise ValueError(f"Playbook intent '{intent}' is not supported")
        if strict and category and category not in SUPPORTED_AI_CATEGORY_KEYS:
            raise ValueError(f"Playbook category '{category}' is not supported")
        playbook["intent"] = intent
        playbook["category"] = category
        playbook["key"] = (
            str(raw_playbook.get("key") or "").strip()
            or f"{intent or 'any'}_{category or 'any'}"
        )[:80]
        acknowledgement = _clean_text(
            raw_playbook.get("acknowledgement") or raw_playbook.get("empathy_prefix")
        )
        playbook.pop("empathy_prefix", None)
        if strict and len(acknowledgement) > 300:
            raise ValueError("A playbook acknowledgement is longer than 300 characters")
        playbook["acknowledgement"] = acknowledgement
        steps: list[dict[str, object]] = []
        raw_steps = raw_playbook.get("steps")
        for raw_step in raw_steps if isinstance(raw_steps, list) else []:
            if not isinstance(raw_step, Mapping):
                if strict:
                    raise ValueError("AI intake playbook steps must be objects")
                continue
            steps.append(normalize_playbook_step(raw_step, strict=strict))
        if strict and not steps:
            raise ValueError(f"Playbook '{playbook['key']}' needs at least one step")
        playbook["steps"] = steps
        playbooks.append(playbook)
    return playbooks


def normalize_playbook_step(
    raw: Mapping[str, object], *, strict: bool
) -> dict[str, object]:
    """A playbook step is a rule whose condition is optional."""

    raw_condition = raw.get("condition")
    has_condition = isinstance(raw_condition, Mapping) and bool(
        str(raw_condition.get("type") or "").strip()
        or any(key in raw_condition for key in ("fact", "intent", "category"))
    )
    step = normalize_troubleshooting_rule(raw, strict=False)
    if not has_condition:
        step.pop("condition", None)
    if strict:
        _refuse_unsupported_rule(step, label="Playbook step", condition_required=False)
    return step


def normalize_portal_guide(raw: object, *, strict: bool) -> dict[str, object]:
    """Keep only portal-guide wording that differs from the reviewed copy."""

    guide = ai_intake_portal_guide
    source = raw if isinstance(raw, Mapping) else {}
    if raw is not None and not isinstance(raw, Mapping) and strict:
        raise ValueError("Portal guide settings must be an object")
    intro = _clean_text(source.get("intro"))
    if strict and len(intro) > guide.PORTAL_GUIDE_INTRO_MAX_CHARS:
        raise ValueError(
            "The portal guide introduction is longer than "
            f"{guide.PORTAL_GUIDE_INTRO_MAX_CHARS} characters"
        )
    defaults = {guide.entry_key(entry): entry for entry in guide.PORTAL_GUIDE}
    entries: dict[str, object] = {}
    raw_entries = source.get("entries")
    if raw_entries is not None and not isinstance(raw_entries, Mapping) and strict:
        raise ValueError("Portal guide entries must be an object")
    entry_items: list[tuple[object, object]] = (
        list(raw_entries.items()) if isinstance(raw_entries, Mapping) else []
    )
    for raw_key, raw_value in entry_items:
        key = str(raw_key)
        default = defaults.get(key)
        if default is None:
            if strict:
                raise ValueError(f"Portal guide entry '{key}' does not exist")
            continue
        value = raw_value if isinstance(raw_value, Mapping) else {}
        title = _clean_text(value.get("title"))
        raw_steps = value.get("steps")
        if isinstance(raw_steps, str):
            raw_steps = raw_steps.splitlines()
        steps = [
            text
            for text in (
                _clean_text(item)
                for item in (raw_steps if isinstance(raw_steps, list) else [])
            )
            if text
        ]
        if strict and len(title) > guide.PORTAL_GUIDE_TITLE_MAX_CHARS:
            raise ValueError(f"The portal guide title for '{key}' is too long")
        if strict and len(steps) > guide.PORTAL_GUIDE_MAX_STEPS:
            raise ValueError(
                f"The portal guide entry '{key}' has more than "
                f"{guide.PORTAL_GUIDE_MAX_STEPS} steps"
            )
        if strict and any(
            len(step) > guide.PORTAL_GUIDE_STEP_MAX_CHARS for step in steps
        ):
            raise ValueError(f"A portal guide step for '{key}' is too long")
        enabled = _rule_flag(value.get("enabled"), default=True)
        if title == default.title:
            title = ""
        if tuple(steps) == default.steps:
            steps = []
        if title or steps or not enabled:
            entries[key] = {"title": title, "steps": steps, "enabled": enabled}
    return {
        "enabled": _rule_flag(source.get("enabled"), default=True),
        "intro": "" if intro == guide.DEFAULT_PORTAL_GUIDE_INTRO else intro,
        "entries": entries,
    }


def _normalize_tool_failure_handoffs(raw: object) -> dict[str, list[str]]:
    if not isinstance(raw, Mapping):
        raise ValueError("Tool failure handoff settings must be an object")
    result: dict[str, list[str]] = {}
    for raw_tool, raw_statuses in raw.items():
        tool = str(raw_tool)
        if tool not in ai_intake_conversation_engine.TOOL_CATALOG:
            raise ValueError(f"Tool failure handoff names an unknown tool '{tool}'")
        if not isinstance(raw_statuses, list | tuple):
            raise ValueError("Tool failure handoff statuses must be a list")
        statuses = [str(item).strip() for item in raw_statuses if str(item).strip()]
        if any(item not in TOOL_FAILURE_HANDOFF_STATUSES for item in statuses):
            raise ValueError(
                "Tool failure handoff statuses must be unavailable or unauthorized"
            )
        if statuses:
            result[tool] = list(dict.fromkeys(statuses))
    return result


def _normalize_handoff_phrases(raw: object) -> list[str]:
    engine = ai_intake_conversation_engine
    if not isinstance(raw, list | tuple):
        raise ValueError("Additional handoff phrases must be a list")
    phrases: list[str] = []
    for item in raw:
        phrase = _clean_text(item).lower()
        if not phrase:
            continue
        if not (
            engine.HANDOFF_PHRASE_MIN_CHARS
            <= len(phrase)
            <= engine.HANDOFF_PHRASE_MAX_CHARS
        ):
            raise ValueError(
                "Each additional handoff phrase must be between "
                f"{engine.HANDOFF_PHRASE_MIN_CHARS} and "
                f"{engine.HANDOFF_PHRASE_MAX_CHARS} characters"
            )
        if phrase not in phrases:
            phrases.append(phrase)
    if len(phrases) > engine.HANDOFF_PHRASES_MAX_COUNT:
        raise ValueError(
            f"Add at most {engine.HANDOFF_PHRASES_MAX_COUNT} handoff phrases"
        )
    return phrases


def normalize_behaviour_settings(
    policy: Mapping[str, object], *, keys: Collection[str]
) -> dict[str, object]:
    """Return the named behaviour settings normalized, refusing bad values."""

    engine = ai_intake_conversation_engine
    result: dict[str, object] = {}
    for key in keys:
        if key not in policy:
            continue
        value = policy[key]
        if key == "fact_questions":
            result[key] = normalize_fact_questions(value, strict=True)
        elif key == "inquiry_plans":
            result[key] = normalize_inquiry_plans(value, strict=True)
        elif key == "playbooks":
            result[key] = normalize_playbooks(value, strict=True)
        elif key == "tool_failure_handoff_statuses":
            result[key] = _normalize_tool_failure_handoffs(value)
        elif key in {
            "allow_category_menu_clarification",
            "require_identity_before_tools",
        }:
            if not isinstance(value, bool):
                raise ValueError(f"{key.replace('_', ' ')} must be true or false")
            result[key] = value
        elif key == "identity_lookup_limit":
            result[key] = _bounded_setting(
                value,
                low=1,
                high=engine.IDENTITY_LOOKUP_LIMIT_MAX,
                message=(
                    "Account lookups per conversation must be between 1 and "
                    f"{engine.IDENTITY_LOOKUP_LIMIT_MAX}"
                ),
            )
        elif key == "classifier_history_messages":
            result[key] = _bounded_setting(
                value,
                low=1,
                high=ai_intake.CLASSIFIER_HISTORY_MAX_MESSAGES,
                message=(
                    "Earlier messages sent to the classifier must be between 1 and "
                    f"{ai_intake.CLASSIFIER_HISTORY_MAX_MESSAGES}"
                ),
            )
        elif key == "additional_handoff_phrases":
            result[key] = _normalize_handoff_phrases(value)
        elif key == "portal_guide":
            result[key] = normalize_portal_guide(value, strict=True)
    return result


def _validate_resolved_message(templates: Mapping[str, object]) -> None:
    message = _clean_text(templates.get("resolved_message"))
    if len(message) > ai_intake_conversation_engine.RESOLVED_MESSAGE_MAX_CHARS:
        raise ValueError(
            "The resolved message is longer than "
            f"{ai_intake_conversation_engine.RESOLVED_MESSAGE_MAX_CHARS} characters"
        )


def _normalize_supplied_rules(
    metadata: dict[str, object], *, rules_supplied: bool, overrides_supplied: bool
) -> None:
    """Normalize and validate the rules this save supplied, in place."""

    if rules_supplied:
        policy = _mapping_dict(metadata.get("conversation_policy"))
        if "troubleshooting_rules" in policy:
            policy["troubleshooting_rules"] = normalize_troubleshooting_rules(
                policy["troubleshooting_rules"], strict=True
            )
            metadata["conversation_policy"] = policy
    if overrides_supplied:
        overrides = _mapping_dict(metadata.get("channel_overrides"))
        for channel, override in list(overrides.items()):
            if isinstance(override, Mapping) and "troubleshooting_rules" in override:
                overrides[channel] = {
                    **dict(override),
                    "troubleshooting_rules": normalize_troubleshooting_rules(
                        override.get("troubleshooting_rules"), strict=True
                    ),
                }
        metadata["channel_overrides"] = overrides


def _troubleshooting_rule_team_ids(metadata: Mapping[str, object]) -> set[str]:
    policy = _mapping_dict(metadata.get("conversation_policy"))
    rule_sets: list[object] = [policy.get("troubleshooting_rules")]
    for override in _mapping_dict(metadata.get("channel_overrides")).values():
        if isinstance(override, Mapping):
            rule_sets.append(override.get("troubleshooting_rules"))
    for playbook_key in ai_intake_conversation_engine.PLAYBOOK_POLICY_KEYS:
        playbooks = policy.get(playbook_key)
        for playbook in playbooks if isinstance(playbooks, list) else []:
            if isinstance(playbook, Mapping):
                rule_sets.append(playbook.get("steps"))
    team_ids: set[str] = set()
    for rules in rule_sets:
        if not isinstance(rules, list):
            continue
        for rule in rules:
            if not isinstance(rule, Mapping) or rule.get("enabled") is False:
                continue
            raw = str(rule.get("destination_team_id") or "").strip()
            if raw:
                team_ids.add(raw)
    return team_ids


def _validate_troubleshooting_destinations(
    db: Session, metadata: Mapping[str, object]
) -> None:
    for raw_team_id in sorted(_troubleshooting_rule_team_ids(metadata)):
        try:
            team_id = UUID(raw_team_id)
        except ValueError as exc:
            raise ValueError(
                "Troubleshooting rule destination team id is invalid"
            ) from exc
        team = db.get(ServiceTeam, team_id)
        if team is None or not team.is_active:
            raise ValueError("Troubleshooting rule destination team must be active")


def _canonical_escalation_rules(
    rules: Mapping[str, object] | None,
    *,
    customer_wait_handoff_policy: CustomerWaitHandoffPolicy | None,
) -> dict[str, object]:
    canonical = dict(rules or {})
    canonical.pop("customer_wait_expiry_hours", None)
    canonical.pop("customer_wait_expiry_minutes", None)
    handoff_minutes = (
        customer_wait_handoff_policy.handoff_minutes
        if customer_wait_handoff_policy is not None
        else _customer_wait_handoff_minutes(canonical)
    )
    canonical["customer_wait_handoff_minutes"] = handoff_minutes
    return canonical


def _copy_version_payload(
    base: AiIntakePolicyVersion | None,
    command: AiPolicyVersionDraftCommand,
) -> dict[str, object | None]:
    base_escalation_rules = (
        base.escalation_rules
        if base is not None and isinstance(base.escalation_rules, Mapping)
        else None
    )
    if command.escalation_rules is not None:
        _validate_escalation_rules(command.escalation_rules)
    _validate_channel_overrides(command.channel_overrides)
    customer_wait_handoff_policy = command.customer_wait_handoff_policy
    if customer_wait_handoff_policy is None and command.escalation_rules is None:
        customer_wait_handoff_policy = CustomerWaitHandoffPolicy(
            handoff_minutes=_customer_wait_handoff_minutes(base_escalation_rules)
        )
    policy_text: dict[str, object] = {
        "display_name": command.display_name,
        "welcome_message": command.welcome_message,
        "business_tone": command.business_tone,
        "business_instructions": command.business_instructions,
        "approved_isp_information": command.approved_isp_information,
    }
    if command.queue_templates is not None:
        policy_text.update(
            {
                f"queue_templates.{key}": value
                for key, value in command.queue_templates.items()
            }
        )
    if command.conversation_policy is not None:
        policy_text.update(
            {
                f"conversation_policy.{key}": value
                for key, value in command.conversation_policy.items()
            }
        )
    if command.conversation_templates is not None:
        policy_text.update(
            {
                f"conversation_templates.{key}": value
                for key, value in command.conversation_templates.items()
            }
        )
    if violations := human_impersonation_violations(policy_text):
        raise ValueError(
            "AI intake policy text cannot impersonate a human employee: "
            + ", ".join(violations)
        )
    clarification_source: object = command.clarification_questions
    if clarification_source is None and base is not None:
        clarification_source = base.clarification_questions
    clarification_questions = normalize_clarification_questions(clarification_source)
    metadata = dict(base.metadata_ or {}) if base is not None else {}
    if command.conversational_engine_enabled is not None:
        metadata["conversational_engine_enabled"] = bool(
            command.conversational_engine_enabled
        )
    if command.conversation_engine_mode is not None:
        metadata["conversation_engine_mode"] = _normalize_conversation_engine_mode(
            command.conversation_engine_mode
        )
    if command.permitted_identifiers is not None:
        if not command.permitted_identifiers:
            raise ValueError(
                "Select at least one identifier the assistant may ask customers for"
            )
        metadata["permitted_identifiers"] = list(command.permitted_identifiers)
    if command.tool_config is not None:
        metadata["tools"] = dict(command.tool_config)
    if command.conversation_policy is not None:
        merged_policy = {
            **_mapping_dict(metadata.get("conversation_policy")),
            **dict(command.conversation_policy),
        }
        merged_policy = {
            key: value for key, value in merged_policy.items() if value is not None
        }
        merged_policy.update(
            normalize_behaviour_settings(
                merged_policy,
                keys=[
                    key
                    for key in BEHAVIOUR_SETTING_KEYS
                    if command.conversation_policy.get(key) is not None
                ],
            )
        )
        metadata["conversation_policy"] = merged_policy
        if "inquiry_plans" in command.conversation_policy:
            metadata.pop("inquiry_plans", None)
        if "playbooks" in command.conversation_policy:
            for playbook_key in ai_intake_conversation_engine.PLAYBOOK_POLICY_KEYS:
                metadata.pop(playbook_key, None)
    if command.conversation_templates is not None:
        _validate_resolved_message(command.conversation_templates)
        metadata["conversation_templates"] = {
            **_mapping_dict(metadata.get("conversation_templates")),
            **dict(command.conversation_templates),
        }
    if command.channel_overrides is not None:
        metadata["channel_overrides"] = dict(command.channel_overrides)
    _normalize_supplied_rules(
        metadata,
        rules_supplied=command.conversation_policy is not None
        and "troubleshooting_rules" in command.conversation_policy,
        overrides_supplied=command.channel_overrides is not None,
    )
    return {
        "display_name": command.display_name
        or (base.display_name if base is not None else DEFAULT_DISPLAY_NAME),
        "welcome_message": command.welcome_message
        or (base.welcome_message if base is not None else DEFAULT_WELCOME_MESSAGE),
        "business_tone": command.business_tone
        if command.business_tone is not None
        else (base.business_tone if base is not None else None),
        "business_instructions": command.business_instructions
        if command.business_instructions is not None
        else (base.business_instructions if base is not None else None),
        "approved_isp_information": command.approved_isp_information
        if command.approved_isp_information is not None
        else (base.approved_isp_information if base is not None else None),
        "intent_definitions": list(command.intent_definitions)
        if command.intent_definitions
        else (list(base.intent_definitions or []) if base is not None else None),
        "clarification_questions": list(clarification_questions),
        "intent_team_mappings": list(command.intent_team_mappings)
        if command.intent_team_mappings
        else (list(base.intent_team_mappings or []) if base is not None else None),
        "queue_templates": dict(command.queue_templates or {})
        if command.queue_templates is not None
        else (dict(base.queue_templates or {}) if base is not None else None),
        "escalation_rules": _canonical_escalation_rules(
            command.escalation_rules
            if command.escalation_rules is not None
            else base_escalation_rules,
            customer_wait_handoff_policy=(
                customer_wait_handoff_policy or CustomerWaitHandoffPolicy()
            ),
        ),
        "data_cleanup_policy": dict(command.data_cleanup_policy or {})
        if command.data_cleanup_policy is not None
        else (dict(base.data_cleanup_policy or {}) if base is not None else None),
        "metadata_": metadata,
    }


def _create_or_update_draft_policy_version_locked(
    db: Session, *, command: AiPolicyVersionDraftCommand
) -> AiPolicyVersionOutcome:
    policy = (
        db.query(AiIntakePolicy)
        .filter(AiIntakePolicy.id == command.policy_id)
        .with_for_update()
        .one_or_none()
    )
    if policy is None:
        raise ValueError("AI intake policy was not found")
    base = (
        db.get(AiIntakePolicyVersion, command.base_version_id)
        if command.base_version_id is not None
        else None
    )
    if base is not None and base.policy_id != policy.id:
        raise ValueError("Base AI intake policy version does not belong to policy")
    existing_draft = (
        db.query(AiIntakePolicyVersion)
        .filter(AiIntakePolicyVersion.policy_id == policy.id)
        .filter(AiIntakePolicyVersion.status == "draft")
        .with_for_update()
        .one_or_none()
    )
    if existing_draft is not None and not command.replace_existing_draft:
        raise ValueError("AI intake policy already has an editable draft")
    _refuse_stale_draft_edit(
        db,
        policy=policy,
        existing_draft=existing_draft,
        expected=command.expected_draft,
    )
    effective_base = base or existing_draft
    if effective_base is None and policy.active_version_id is not None:
        effective_base = db.get(AiIntakePolicyVersion, policy.active_version_id)
    payload = _copy_version_payload(effective_base, command)
    version = existing_draft
    if version is None:
        payload_metadata = _mapping_dict(payload.pop("metadata_", {}))
        version = AiIntakePolicyVersion(
            policy_id=policy.id,
            version_number=_next_policy_version_number(db, policy.id),
            status="draft",
            is_active=False,
            created_by_person_id=None,
            metadata_={
                **payload_metadata,
                DRAFT_REVISION_KEY: 1,
                "created_reason": command.context.reason,
                "base_version_id": (
                    str(effective_base.id) if effective_base is not None else None
                ),
            },
            **payload,
        )
        db.add(version)
    else:
        for field, value in payload.items():
            if field == "metadata_":
                version.metadata_ = {
                    **_mapping_dict(value),
                    DRAFT_REVISION_KEY: draft_revision(version) + 1,
                    "updated_reason": command.context.reason,
                }
            else:
                setattr(version, field, value)
    db.flush()
    return AiPolicyVersionOutcome(
        policy_id=policy.id,
        version_id=version.id,
        version_number=version.version_number,
        status=version.status,
        active_version_id=policy.active_version_id,
    )


def create_or_update_draft_policy_version(
    db: Session, command: AiPolicyVersionDraftCommand
) -> AiPolicyVersionOutcome:
    """Create a new editable draft; activated versions are never mutated."""

    def _operation() -> AiPolicyVersionOutcome:
        return _create_or_update_draft_policy_version_locked(db, command=command)

    return execute_owner_command(
        db,
        definition=_AI_POLICY_VERSION_COMMAND,
        context=command.context,
        operation=_operation,
    )


def _template_variables(template: object) -> set[str]:
    text = str(template or "")
    names = set(re.findall(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}", text))
    names.update(re.findall(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}", text))
    names.update(re.findall(r"\$([a-zA-Z_][a-zA-Z0-9_]*)", text))
    return names


def _validate_queue_templates(queue_templates: object) -> None:
    if queue_templates is None:
        return
    if not isinstance(queue_templates, Mapping):
        raise ValueError("AI intake queue templates must be an object")
    for key in DEFAULT_QUEUE_TEMPLATES:
        unknown = _template_variables(queue_templates.get(key)) - (
            APPROVED_QUEUE_TEMPLATE_VARIABLES
        )
        if unknown:
            raise ValueError(
                "AI intake queue templates support only "
                "{{current_visible_position}}, {{position}}, "
                "{{queue_position}} and {{team_name}}"
            )
    update_minutes = _bounded_int(
        queue_templates.get("position_update_minutes"),
        default=DEFAULT_QUEUE_POSITION_UPDATE_MINUTES,
        minimum=1,
        maximum=120,
    )
    heartbeat_minutes = _bounded_int(
        queue_templates.get("heartbeat_minutes"),
        default=DEFAULT_QUEUE_HEARTBEAT_MINUTES,
        minimum=5,
        maximum=240,
    )
    if update_minutes < 1 or heartbeat_minutes < 5:
        raise ValueError("AI intake queue notification minutes are invalid")
    heartbeat_enabled = bool(
        queue_templates.get("heartbeat_enabled", DEFAULT_QUEUE_HEARTBEAT_ENABLED)
    )
    if heartbeat_enabled and (
        _template_variables(queue_templates.get("heartbeat"))
        & {"current_visible_position", "position", "queue_position"}
    ):
        raise ValueError(
            "Queue heartbeat templates cannot repeat the customer position"
        )


def _validate_engine_playbooks(
    policy: Mapping[str, object], tools: Mapping[str, object]
) -> None:
    for playbook_key in ai_intake_conversation_engine.PLAYBOOK_POLICY_KEYS:
        raw_playbooks = policy.get(playbook_key)
        if raw_playbooks is None:
            continue
        if not isinstance(raw_playbooks, list):
            raise ValueError("AI intake playbooks must be a list")
        for raw_playbook in raw_playbooks:
            if not isinstance(raw_playbook, Mapping):
                raise ValueError("AI intake playbook entries must be objects")
            intent = str(raw_playbook.get("intent") or "").strip()
            if intent and intent not in SUPPORTED_AI_INTENT_KEYS:
                raise ValueError("AI intake playbook intent is unsupported")
            category = str(raw_playbook.get("category") or "").strip()
            if category and category not in SUPPORTED_AI_CATEGORY_KEYS:
                raise ValueError("AI intake playbook category is unsupported")
            steps = raw_playbook.get("steps")
            if not isinstance(steps, list) or not steps:
                raise ValueError("AI intake playbook steps must be a non-empty list")
            for raw_step in steps:
                if not isinstance(raw_step, Mapping):
                    raise ValueError("AI intake playbook steps must be objects")
                condition = raw_step.get("condition")
                if condition is not None:
                    if not isinstance(condition, Mapping):
                        raise ValueError(
                            "AI intake playbook condition must be an object"
                        )
                    condition_type = str(condition.get("type") or "").strip()
                    legacy_condition = any(
                        key in condition for key in ("fact", "intent", "category")
                    )
                    if (
                        condition_type
                        and condition_type
                        not in ai_intake_conversation_engine.SUPPORTED_RULE_CONDITIONS
                    ):
                        raise ValueError("AI intake playbook condition is unsupported")
                    if not condition_type and not legacy_condition:
                        raise ValueError("AI intake playbook condition is unsupported")
                action = str(raw_step.get("action") or "").strip()
                if not action:
                    raise ValueError("AI intake playbook action is required")
                if action not in ai_intake_conversation_engine.SUPPORTED_RULE_ACTIONS:
                    raise ValueError("AI intake playbook action is unsupported")
                tool_key = str(raw_step.get("tool") or "").strip()
                if action in {"execute_tool", "invoke_tool"} and not tool_key:
                    raise ValueError("AI intake playbook tool action requires a tool")
                if action == "request_field" and not (
                    raw_step.get("field") or raw_step.get("tool")
                ):
                    raise ValueError(
                        "AI intake playbook field request requires a field"
                    )
                if (
                    action in {"execute_tool", "invoke_tool"}
                    and tool_key
                    and tool_key not in ai_intake_conversation_engine.TOOL_CATALOG
                ):
                    raise ValueError("AI intake playbook references an unknown tool")
                tool_value = tools.get(tool_key)
                tool_enabled = (
                    bool(tool_value.get("enabled", False))
                    if isinstance(tool_value, Mapping)
                    else bool(tool_value)
                )
                if (
                    action in {"execute_tool", "invoke_tool"}
                    and tool_key
                    and not tool_enabled
                ):
                    raise ValueError("AI intake playbook references a disabled tool")


def _validate_inquiry_plans(policy: Mapping[str, object]) -> None:
    def validate_condition(condition: Mapping[str, object]) -> None:
        condition_type = str(condition.get("type") or "").strip()
        legacy_condition = any(
            key in condition for key in ("fact", "intent", "category")
        )
        if (
            condition_type
            and condition_type
            not in ai_intake_conversation_engine.SUPPORTED_RULE_CONDITIONS
        ) or (not condition_type and not legacy_condition):
            raise ValueError("AI intake inquiry plan condition is unsupported")

    raw_plans = policy.get("inquiry_plans")
    if raw_plans is None:
        return
    if not isinstance(raw_plans, list):
        raise ValueError("AI intake inquiry plans must be a list")
    seen_scopes: set[tuple[str, str]] = set()
    for raw_plan in raw_plans:
        if not isinstance(raw_plan, Mapping):
            raise ValueError("AI intake inquiry plan entries must be objects")
        intent = str(raw_plan.get("intent") or "").strip()
        category = str(raw_plan.get("category") or "").strip()
        if intent not in SUPPORTED_AI_INTENT_KEYS:
            raise ValueError("AI intake inquiry plan intent is unsupported")
        if category and category not in SUPPORTED_AI_CATEGORY_KEYS:
            raise ValueError("AI intake inquiry plan category is unsupported")
        tone_requirements = raw_plan.get("tone_requirements")
        if tone_requirements is not None and (
            not isinstance(tone_requirements, str) or len(tone_requirements) > 500
        ):
            raise ValueError(
                "AI intake inquiry plan tone_requirements must be text up to 500 characters"
            )
        scope = (intent, category)
        if scope in seen_scopes:
            raise ValueError("AI intake inquiry plan scope must be unique")
        seen_scopes.add(scope)
        allowed_tools = raw_plan.get("allowed_tools")
        if not isinstance(allowed_tools, list):
            raise ValueError("AI intake inquiry plan allowed_tools must be a list")
        if any(
            str(tool) not in ai_intake_conversation_engine.TOOL_CATALOG
            for tool in allowed_tools
        ):
            raise ValueError("AI intake inquiry plan references an unknown tool")
        facts = raw_plan.get("facts")
        if not isinstance(facts, list):
            raise ValueError("AI intake inquiry plan facts must be a list")
        seen_facts: set[str] = set()
        for raw_fact in facts:
            if not isinstance(raw_fact, Mapping):
                raise ValueError("AI intake inquiry plan facts must be objects")
            fact_key = str(raw_fact.get("key") or raw_fact.get("field") or "").strip()
            if (
                fact_key
                not in ai_intake_conversation_engine.SAFE_FALLBACK_QUESTION_COPY
            ):
                raise ValueError("AI intake inquiry plan fact is unsupported")
            if fact_key in seen_facts:
                raise ValueError("AI intake inquiry plan fact keys must be unique")
            seen_facts.add(fact_key)
            if (
                len(str(raw_fact.get("purpose") or ""))
                > ai_intake_conversation_engine.FACT_PURPOSE_MAX_CHARS
            ):
                raise ValueError("AI intake inquiry plan fact purpose is too long")
            try:
                priority = int(str(raw_fact.get("priority")))
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    "AI intake inquiry plan fact priority must be an integer"
                ) from exc
            if not 0 <= priority <= 1000:
                raise ValueError(
                    "AI intake inquiry plan fact priority must be between 0 and 1000"
                )
            required = raw_fact.get("required")
            if required is not None and not isinstance(required, bool):
                raise ValueError(
                    "AI intake inquiry plan fact required must be a boolean"
                )
            for condition_key in ("when", "skip_when"):
                condition = raw_fact.get(condition_key)
                if condition is not None and not isinstance(condition, Mapping):
                    raise ValueError(
                        "AI intake inquiry plan fact conditions must be objects"
                    )
                if isinstance(condition, Mapping):
                    validate_condition(condition)
        escalation_conditions = raw_plan.get("escalation_conditions")
        if escalation_conditions is not None:
            if not isinstance(escalation_conditions, list):
                raise ValueError(
                    "AI intake inquiry plan escalation_conditions must be a list"
                )
            for raw_condition in escalation_conditions:
                if not isinstance(raw_condition, Mapping):
                    raise ValueError(
                        "AI intake inquiry plan escalation conditions must be objects"
                    )
                condition = raw_condition.get("condition", raw_condition)
                if not isinstance(condition, Mapping):
                    raise ValueError(
                        "AI intake inquiry plan escalation condition is required"
                    )
                validate_condition(condition)


def _validate_engine_policy(version: AiIntakePolicyVersion) -> None:
    metadata = (
        dict(version.metadata_ or {}) if isinstance(version.metadata_, dict) else {}
    )
    if not metadata.get("conversational_engine_enabled"):
        return
    mode = _normalize_conversation_engine_mode(
        str(
            metadata.get("conversation_engine_mode")
            or ai_intake_graph.CUSTOM_ENGINE_MODE
        )
    )
    if mode == ai_intake_graph.LANGGRAPH_ENGINE_MODE and not (
        ai_intake_graph.langgraph_available()
    ):
        raise ValueError("AI intake LangGraph engine requires the langgraph package")
    raw_policy = metadata.get("conversation_policy")
    policy = dict(raw_policy) if isinstance(raw_policy, Mapping) else {}
    if "inquiry_plans" not in policy and isinstance(
        metadata.get("inquiry_plans"), list
    ):
        policy["inquiry_plans"] = metadata["inquiry_plans"]
    raw_tools = metadata.get("tools")
    tools = dict(raw_tools) if isinstance(raw_tools, Mapping) else {}
    permitted = metadata.get("permitted_identifiers") or []
    if not isinstance(permitted, (list, tuple)):
        raise ValueError("AI intake permitted identifiers must be a list")
    unsupported = set(permitted) - {
        "portal_id",
        "registered_email",
        "registered_phone",
    }
    if unsupported:
        raise ValueError("AI intake permitted identifiers include an unsupported value")
    if not permitted:
        raise ValueError("AI intake requires at least one permitted identifier")
    try:
        raw_max_turns = int(policy.get("max_turns") or 6)
    except (TypeError, ValueError):
        raw_max_turns = -1
    max_turns = _bounded_int(raw_max_turns, default=6, minimum=1, maximum=10)
    if max_turns != raw_max_turns:
        raise ValueError("AI intake max conversation turns must be between 1 and 10")
    for key in tools:
        if key not in ai_intake_conversation_engine.TOOL_CATALOG:
            raise ValueError("AI intake tool configuration contains an unknown tool")
    failure_handoffs = policy.get("tool_failure_handoff_statuses")
    if failure_handoffs is not None:
        if not isinstance(failure_handoffs, Mapping):
            raise ValueError("AI intake tool failure handoff policy must be an object")
        for tool_key, raw_statuses in failure_handoffs.items():
            if str(tool_key) not in ai_intake_conversation_engine.TOOL_CATALOG:
                raise ValueError(
                    "AI intake tool failure handoff policy references an unknown tool"
                )
            if not isinstance(raw_statuses, list | tuple) or any(
                str(status) not in {"unavailable", "unauthorized"}
                for status in raw_statuses
            ):
                raise ValueError(
                    "AI intake tool failure handoff statuses must be unavailable "
                    "or unauthorized"
                )
    _validate_engine_playbooks(policy, tools)
    _validate_inquiry_plans(policy)
    normalize_behaviour_settings(
        policy,
        keys=[key for key in BEHAVIOUR_SETTING_KEYS if key != "inquiry_plans"],
    )
    _validate_resolved_message(_mapping_dict(metadata.get("conversation_templates")))
    rules = policy.get("troubleshooting_rules")
    if rules is not None:
        if not isinstance(rules, list):
            raise ValueError("AI intake troubleshooting rules must be a list")
        for raw in rules:
            if not isinstance(raw, Mapping):
                raise ValueError(
                    "AI intake troubleshooting rule entries must be objects"
                )
            condition = raw.get("condition")
            if not isinstance(condition, Mapping):
                raise ValueError("AI intake troubleshooting rule condition is required")
            condition_type = str(condition.get("type") or "").strip()
            legacy_condition = any(
                key in condition for key in ("fact", "intent", "category")
            )
            if (
                condition_type
                and condition_type
                not in ai_intake_conversation_engine.SUPPORTED_RULE_CONDITIONS
            ):
                raise ValueError(
                    "AI intake troubleshooting rule condition is unsupported"
                )
            if not condition_type and not legacy_condition:
                raise ValueError(
                    "AI intake troubleshooting rule condition is unsupported"
                )
            action = str(raw.get("action") or "").strip()
            if not action:
                raise ValueError("AI intake troubleshooting rule action is required")
            if (
                action
                and action not in ai_intake_conversation_engine.SUPPORTED_RULE_ACTIONS
            ):
                raise ValueError("AI intake troubleshooting rule action is unsupported")
            if ai_intake_conversation_engine._handoff_rule_matches_first_turn(
                action,
                condition,
            ):
                raise ValueError(
                    "AI intake handoff troubleshooting rule must not match the first turn"
                )
            tool_key = str(raw.get("tool") or "").strip()
            if action in {"execute_tool", "invoke_tool"} and not tool_key:
                raise ValueError(
                    "AI intake troubleshooting tool action requires a tool"
                )
            if action == "request_field" and not (raw.get("field") or raw.get("tool")):
                raise ValueError(
                    "AI intake troubleshooting field request requires a field"
                )
            if (
                action in {"execute_tool", "invoke_tool"}
                and tool_key
                and tool_key not in ai_intake_conversation_engine.TOOL_CATALOG
            ):
                raise ValueError(
                    "AI intake troubleshooting rule references an unknown tool"
                )
            tool_value = tools.get(tool_key)
            tool_enabled = (
                bool(tool_value.get("enabled", False))
                if isinstance(tool_value, Mapping)
                else bool(tool_value)
            )
            if (
                action in {"execute_tool", "invoke_tool"}
                and tool_key
                and not tool_enabled
            ):
                raise ValueError("AI intake troubleshooting references a disabled tool")
    handoff = policy.get("handoff")
    if handoff is not None and not isinstance(handoff, Mapping):
        raise ValueError("AI intake handoff policy must be an object")
    if isinstance(handoff, Mapping):
        unknown = _template_variables(handoff.get("summary_template")) - (
            ai_intake_conversation_engine.APPROVED_HANDOFF_SUMMARY_VARIABLES
        )
        if unknown:
            raise ValueError(
                "AI intake handoff summary template contains unsupported variables"
            )


def _validate_intent_definitions(version: AiIntakePolicyVersion) -> None:
    definitions = version.intent_definitions or []
    if not definitions:
        return
    if not isinstance(definitions, list):
        raise ValueError("AI intake intent definitions must be a list")
    seen: set[str] = set()
    for raw in definitions:
        if not isinstance(raw, Mapping):
            raise ValueError("AI intake intent definition entries must be objects")
        key = str(raw.get("key") or "").strip()
        if key not in SUPPORTED_AI_INTENT_KEYS:
            raise ValueError("AI intake intent definition key is unsupported")
        if key in seen:
            raise ValueError("AI intake intent definition keys must be unique")
        seen.add(key)
        category = str(raw.get("category") or "").strip()
        if category and category not in SUPPORTED_AI_CATEGORY_KEYS:
            raise ValueError("AI intake intent category is unsupported")
        for tool_key in raw.get("allowed_tools") or []:
            if tool_key not in ai_intake_conversation_engine.TOOL_CATALOG:
                raise ValueError("AI intake intent references an unknown tool")
        _validate_intent_guidance_text(key, raw)


def _validate_intent_guidance_text(key: str, raw: Mapping[str, object]) -> None:
    """Refuse guidance the classifier would otherwise have to cut short."""

    description = " ".join(str(raw.get("description") or "").split())
    if len(description) > ai_intake.INTENT_GUIDANCE_DESCRIPTION_MAX_CHARS:
        raise ValueError(
            f"The {key} intent description is longer than "
            f"{ai_intake.INTENT_GUIDANCE_DESCRIPTION_MAX_CHARS} characters"
        )
    examples = raw.get("examples") or []
    if not isinstance(examples, list):
        raise ValueError(f"The {key} intent examples must be a list")
    filled = [str(item) for item in examples if str(item).strip()]
    if len(filled) > ai_intake.INTENT_GUIDANCE_MAX_EXAMPLES:
        raise ValueError(
            f"The {key} intent has more than "
            f"{ai_intake.INTENT_GUIDANCE_MAX_EXAMPLES} examples"
        )
    for example in filled:
        if len(" ".join(example.split())) > ai_intake.INTENT_GUIDANCE_EXAMPLE_MAX_CHARS:
            raise ValueError(
                f"A {key} intent example is longer than "
                f"{ai_intake.INTENT_GUIDANCE_EXAMPLE_MAX_CHARS} characters"
            )


def _validate_activation(
    db: Session, *, policy: AiIntakePolicy, version: AiIntakePolicyVersion
) -> None:
    if str(policy.scope_key or "").strip().lower() in {"", "global", "default", "any"}:
        raise ValueError("AI intake activation requires an explicit provider scope")
    _validate_provider_scope(
        db,
        channel_type=policy.channel_type,
        provider=policy.provider,
        account_scope=policy.account_scope,
    )
    fallback_team_id = version_fallback_team_id(policy, version)
    if fallback_team_id is None:
        raise ValueError("AI intake activation requires a fallback team")
    fallback = db.get(ServiceTeam, fallback_team_id)
    if fallback is None or not fallback.is_active:
        raise ValueError("AI intake fallback team must be active")
    if not (version.welcome_message or "").strip():
        raise ValueError("AI intake activation requires a welcome message")
    _validate_queue_templates(version.queue_templates)
    _validate_intent_definitions(version)
    _validate_engine_policy(version)
    _validate_escalation_rules(_mapping_dict(version.escalation_rules))
    version_metadata = _mapping_dict(version.metadata_)
    _validate_channel_overrides(version_metadata.get("channel_overrides"))
    _validate_troubleshooting_destinations(db, version_metadata)
    cleanup_policy = _mapping_dict(version.data_cleanup_policy)
    if cleanup_policy.get("support_team_id"):
        support_team_id = _uuid_or_none(cleanup_policy.get("support_team_id"))
        support_team = db.get(ServiceTeam, support_team_id) if support_team_id else None
        if support_team is None or not support_team.is_active:
            raise ValueError("The profile-completion support team must be active")
    mappings = version.intent_team_mappings or []
    if not isinstance(mappings, list):
        raise ValueError("AI intake intent mappings must be a list")
    enabled_mapping_count = 0
    for mapping in mappings:
        if not isinstance(mapping, Mapping):
            raise ValueError("AI intake intent mapping entries must be objects")
        if mapping.get("enabled") is False:
            continue
        raw_team_id = mapping.get("service_team_id") or mapping.get("team_id")
        if not raw_team_id:
            continue
        try:
            team_id = UUID(str(raw_team_id))
        except (TypeError, ValueError) as exc:
            raise ValueError("AI intake intent mapping team id is invalid") from exc
        team = db.get(ServiceTeam, team_id)
        if team is None or not team.is_active:
            raise ValueError("AI intake intent mapping team must be active")
        enabled_mapping_count += 1
    if enabled_mapping_count == 0:
        raise ValueError("AI intake activation requires an active intent mapping")


def validate_policy_version(
    db: Session, command: AiPolicyVersionActivateCommand
) -> AiPolicyVersionValidationOutcome:
    """Validate a draft for activation without mutating policy state."""

    version = db.get(AiIntakePolicyVersion, command.version_id)
    if version is None:
        return AiPolicyVersionValidationOutcome(
            policy_id=command.version_id,
            version_id=command.version_id,
            valid=False,
            errors=("AI intake policy version was not found",),
        )
    policy = db.get(AiIntakePolicy, version.policy_id)
    if policy is None:
        return AiPolicyVersionValidationOutcome(
            policy_id=version.policy_id,
            version_id=version.id,
            valid=False,
            errors=("AI intake policy was not found",),
        )
    if version.status != "draft":
        return AiPolicyVersionValidationOutcome(
            policy_id=policy.id,
            version_id=version.id,
            valid=False,
            errors=("Only draft AI intake policy versions can be activated",),
        )
    try:
        _validate_activation(db, policy=policy, version=version)
    except ValueError as exc:
        return AiPolicyVersionValidationOutcome(
            policy_id=policy.id,
            version_id=version.id,
            valid=False,
            errors=(str(exc),),
        )
    return AiPolicyVersionValidationOutcome(
        policy_id=policy.id,
        version_id=version.id,
        valid=True,
        errors=(),
    )


def _preview_classification(message: str) -> AiIntakeClassification:
    facts = ai_intake_conversation_engine.extract_facts(message)
    if facts.get("slow_internet"):
        return AiIntakeClassification(
            intent=AiIntakeIntent.technical_support,
            category=AiIntakeCategory.slow_internet,
            confidence=0.86,
            requires_follow_up=False,
        )
    if facts.get("connectivity_problem") or facts.get("los_red"):
        return AiIntakeClassification(
            intent=AiIntakeIntent.technical_support,
            category=AiIntakeCategory.no_internet,
            confidence=0.86,
            requires_follow_up=False,
        )
    return AiIntakeClassification(
        intent=AiIntakeIntent.unknown,
        category=AiIntakeCategory.unknown,
        confidence=0.35,
        requires_follow_up=True,
        follow_up_question=DEFAULT_CLARIFICATION_QUESTIONS[0],
    )


def _version_department_mappings(
    version: AiIntakePolicyVersion,
) -> tuple[AiIntakeDepartmentMapping, ...]:
    mappings: list[AiIntakeDepartmentMapping] = []
    for raw in version.intent_team_mappings or []:
        if not isinstance(raw, Mapping) or raw.get("enabled") is False:
            continue
        team_id = raw.get("service_team_id") or raw.get("team_id")
        intent = raw.get("intent") or raw.get("keyword")
        department = raw.get("department") or raw.get("team") or intent
        mappings.append(
            AiIntakeDepartmentMapping.model_validate(
                {
                    "intent": str(intent or "").strip(),
                    "department": str(department or "").strip(),
                    "service_team_id": str(team_id) if team_id else None,
                }
            )
        )
    return tuple(mappings)


def _classify_preview(
    db: Session,
    *,
    policy: AiIntakePolicy,
    version: AiIntakePolicyVersion,
    channel: str,
    body: str,
) -> tuple[AiIntakeClassification, str]:
    """Classify a preview message the way live traffic would be classified."""

    escalation_rules = _mapping_dict(version.escalation_rules)
    conversation_policy = _mapping_dict(
        dict(version.metadata_ or {}).get("conversation_policy")
    )
    outcome = ai_intake.classify_preview_message(
        db,
        ai_intake.AiIntakePreviewClassificationQuery(
            policy_id=policy.id,
            scope_key=policy.scope_key,
            channel_type=channel,
            provider=policy.provider,
            account_scope=policy.account_scope,
            body=body,
            instructions=version.business_instructions,
            confidence_threshold=_version_confidence_threshold(version),
            allow_follow_up_questions=bool(
                escalation_rules.get("allow_followup_questions", True)
            ),
            clarification_questions=normalize_clarification_questions(
                version.clarification_questions
            ),
            allow_category_menu_clarification=bool(
                conversation_policy.get("allow_category_menu_clarification")
            ),
            department_mappings=tuple(
                ai_intake.DepartmentMapping(
                    intent=mapping.intent,
                    department=mapping.department,
                    service_team_id=mapping.service_team_id,
                )
                for mapping in _version_department_mappings(version)
            ),
            intent_guidance=ai_intake.intent_guidance_from_definitions(
                version.intent_definitions
            ),
        ),
    )
    if outcome.classification is not None:
        return outcome.classification, PREVIEW_CLASSIFICATION_SOURCE_CLASSIFIER
    return (
        _preview_classification(body),
        PREVIEW_CLASSIFICATION_SOURCE_OFFLINE_RULES,
    )


def preview_policy_version(
    db: Session, command: AiPolicyPreviewCommand
) -> AiPolicyPreviewResult:
    """Run a draft/saved policy against one example message without live side effects."""

    version = db.get(AiIntakePolicyVersion, command.version_id)
    if version is None:
        raise ValueError("AI intake policy version was not found")
    policy = db.get(AiIntakePolicy, version.policy_id)
    if policy is None:
        raise ValueError("AI intake policy was not found")
    body = str(command.customer_message or "").strip()
    if not body:
        raise ValueError("Enter a customer message to preview")
    preview_mode = str(command.preview_mode or "simulation").strip()
    if preview_mode not in {"simulation", "live_read_only"}:
        raise ValueError("AI intake preview mode is invalid")
    channel = command.channel_type or policy.channel_type
    version_metadata = (
        dict(version.metadata_ or {})
        if version is not None and isinstance(version.metadata_, Mapping)
        else {}
    )
    raw_conversation_policy = version_metadata.get("conversation_policy")
    conversation_policy = (
        dict(raw_conversation_policy)
        if isinstance(raw_conversation_policy, Mapping)
        else {}
    )
    conversation = cast(
        InboxConversation,
        _PreviewConversation(
            id=uuid4(),
            channel_type=channel,
            status=InboxConversationStatus.pending.value,
            metadata_={},
        ),
    )
    session = AiIntakeSession(
        id=uuid4(),
        conversation_id=conversation.id,
        policy_id=policy.id,
        policy_version_id=version.id,
        legacy_config_id=policy.legacy_config_id,
        state="collecting_intent",
        channel_type=channel,
        provider=policy.provider,
        account_scope=policy.account_scope,
        display_name=version.display_name,
        turn_count=0,
        max_turns=session_max_turns(policy, version),
        confidence_threshold=_version_confidence_threshold(version),
        fallback_team_id=version_fallback_team_id(policy, version),
        metadata_={},
    )
    classification, classification_source = _classify_preview(
        db, policy=policy, version=version, channel=channel, body=body
    )
    if ai_intake_graph.langgraph_engine_enabled(version):
        decision = ai_intake_graph.run_ai_intake_graph(
            db,
            conversation=conversation,
            session=session,
            version=version,
            latest_body=body,
            classification=classification,
            recent_messages=(),
            tool_mode=preview_mode,
        )
    else:
        decision = ai_intake_conversation_engine.run_conversational_turn(
            db,
            conversation=conversation,
            session=session,
            version=version,
            latest_body=body,
            classification=classification,
            tool_mode=preview_mode,
        )
    routing_metadata: dict[str, object] = {
        "ai_intake_status": "classified",
        "ai_intent": decision.state.current_intent,
        "ai_category": decision.state.category,
        "ai_confidence": decision.state.confidence,
        "ai_department_team_id": decision.state.destination_team_id,
    }
    routing = team_inbox_routing.resolve_channel_routing_decision(
        db,
        channel_type=channel,
        provider=policy.provider,
        account_scope=policy.account_scope,
        fallback_service_team_id=version_fallback_team_id(policy, version),
        metadata=routing_metadata,
    )
    destination_name = None
    if routing.primary_service_team_id:
        team = db.get(ServiceTeam, UUID(str(routing.primary_service_team_id)))
        destination_name = team.name if team is not None else None
    return AiPolicyPreviewResult(
        version_id=version.id,
        interpreted_intent=decision.state.current_intent,
        category=decision.state.category,
        confidence=decision.state.confidence,
        current_state=decision.state.to_dict(),
        next_action=decision.action,
        response_text=decision.response_text,
        handoff_decision=decision.action == "handoff",
        destination_team_id=routing.primary_service_team_id,
        destination_team_name=destination_name,
        tool_executions=tuple(decision.state.tool_executions),
        preview_mode=preview_mode,
        classification_source=classification_source,
    )


def _policy_status(policy: AiIntakePolicy, draft: AiIntakePolicyVersion | None) -> str:
    if not policy.is_enabled and policy.active_version_id is not None:
        return "Disabled"
    if policy.is_enabled:
        return "Active"
    if draft is not None:
        return "Draft"
    return "Disabled"


_ADMIN_POLICY_VERSION_HISTORY_LIMIT = 20


def _admin_policy_testing_context(
    db: Session,
    *,
    selected_policy: AiIntakePolicy | None,
    selected_active: AiIntakePolicyVersion | None,
) -> dict[str, object]:
    from app.services import ai_intake_canary_library, ai_intake_rollout_readiness

    history_versions = (
        db.query(AiIntakePolicyVersion)
        .filter(AiIntakePolicyVersion.policy_id == selected_policy.id)
        .order_by(AiIntakePolicyVersion.version_number.desc())
        .limit(_ADMIN_POLICY_VERSION_HISTORY_LIMIT)
        .all()
        if selected_policy is not None
        else []
    )
    version_history = tuple(
        AiPolicyVersionHistoryRow(
            version_id=version.id,
            version_number=version.version_number,
            status=version.status,
            is_active=(
                selected_policy is not None
                and selected_policy.active_version_id == version.id
            ),
            created_at=version.created_at,
            activated_at=version.activated_at,
            superseded_at=version.superseded_at,
        )
        for version in history_versions
    )
    return {
        "ai_intake_policy_version_history": version_history,
        "ai_intake_policy_version_history_limit": _ADMIN_POLICY_VERSION_HISTORY_LIMIT,
        "ai_intake_canary_matrix": (
            ai_intake_rollout_readiness.data_driven_scenario_matrix()
        ),
        "ai_intake_canary_library": ai_intake_rollout_readiness.canary_library_rows(),
        "ai_intake_canary_suites": ai_intake_canary_library.list_suites(db),
        "ai_intake_canary_assertion_types": tuple(
            sorted(
                ai_intake_rollout_readiness.ai_intake_canary_runner.SUPPORTED_ASSERTION_TYPES
            )
        ),
        "ai_intake_pre_activation_gate": (
            ai_intake_rollout_readiness.pre_activation_gate_report(
                db=db,
                policy_version_id=selected_active.id if selected_active else None,
            )
        ),
        "ai_intake_activation_plan": ai_intake_rollout_readiness.CONTROLLED_ACTIVATION_PLAN,
    }


def admin_policy_testing_context(db: Session) -> dict[str, object]:
    """Build only the expensive read-only testing projection for admin settings."""

    selected_policy = (
        db.query(AiIntakePolicy)
        .order_by(AiIntakePolicy.updated_at.desc(), AiIntakePolicy.created_at.desc())
        .first()
    )
    selected_active = (
        db.get(AiIntakePolicyVersion, selected_policy.active_version_id)
        if selected_policy and selected_policy.active_version_id is not None
        else None
    )
    return _admin_policy_testing_context(
        db,
        selected_policy=selected_policy,
        selected_active=selected_active,
    )


def admin_policy_context(
    db: Session,
    *,
    include_testing_data: bool = True,
) -> dict[str, object]:
    """Build the admin AI intake policy read model for the settings template."""

    rows = (
        db.query(AiIntakePolicy)
        .order_by(AiIntakePolicy.updated_at.desc(), AiIntakePolicy.created_at.desc())
        .all()
    )
    versions_by_policy: dict[UUID, list[AiIntakePolicyVersion]] = {}
    if rows:
        versions = (
            db.query(AiIntakePolicyVersion)
            .filter(AiIntakePolicyVersion.policy_id.in_([row.id for row in rows]))
            .order_by(
                AiIntakePolicyVersion.policy_id.asc(),
                AiIntakePolicyVersion.version_number.desc(),
            )
            .all()
        )
        for version in versions:
            versions_by_policy.setdefault(version.policy_id, []).append(version)
    selected_policy = rows[0] if rows else None
    selected_versions = (
        versions_by_policy.get(selected_policy.id, []) if selected_policy else []
    )
    selected_draft = next(
        (version for version in selected_versions if version.status == "draft"),
        None,
    )
    selected_active = (
        db.get(AiIntakePolicyVersion, selected_policy.active_version_id)
        if selected_policy and selected_policy.active_version_id is not None
        else None
    )
    editable_version = selected_draft or selected_active
    escalation_rules = (
        dict(editable_version.escalation_rules or {})
        if editable_version is not None
        and isinstance(editable_version.escalation_rules, dict)
        else {}
    )
    escalation_rules.setdefault(
        "customer_response_timeout_minutes",
        _customer_response_timeout_minutes(escalation_rules),
    )
    escalation_rules.pop("customer_wait_expiry_hours", None)
    escalation_rules.pop("customer_wait_expiry_minutes", None)
    escalation_rules.setdefault(
        "customer_wait_handoff_minutes",
        _customer_wait_handoff_minutes(escalation_rules),
    )
    queue_templates = (
        dict(editable_version.queue_templates or {})
        if editable_version is not None
        and isinstance(editable_version.queue_templates, dict)
        else {}
    )
    data_cleanup_policy = (
        dict(editable_version.data_cleanup_policy or {})
        if editable_version is not None
        and isinstance(editable_version.data_cleanup_policy, dict)
        else {}
    )
    version_metadata = (
        dict(editable_version.metadata_ or {})
        if editable_version is not None and isinstance(editable_version.metadata_, dict)
        else {}
    )
    conversation_policy = dict(version_metadata.get("conversation_policy") or {})
    conversation_templates = dict(version_metadata.get("conversation_templates") or {})
    channel_overrides = dict(version_metadata.get("channel_overrides") or {})
    conversation_engine_mode = _normalize_conversation_engine_mode(
        str(
            version_metadata.get("conversation_engine_mode")
            or ai_intake_graph.CUSTOM_ENGINE_MODE
        )
    )
    tool_config = dict(version_metadata.get("tools") or {})
    permitted_identifiers = version_metadata.get("permitted_identifiers")
    if not isinstance(permitted_identifiers, list):
        permitted_identifiers = list(
            ai_intake_conversation_engine.DEFAULT_IDENTIFIER_REQUEST_ORDER
        )
    mapping_json = "[]"
    if editable_version is not None:
        mapping_json = json.dumps(editable_version.intent_team_mappings or [], indent=2)
    intent_definitions = (
        list(editable_version.intent_definitions or [])
        if editable_version is not None
        and isinstance(editable_version.intent_definitions, list)
        else []
    )
    try:
        clarification_questions = normalize_clarification_questions(
            editable_version.clarification_questions
            if editable_version is not None
            else None
        )
    except ValueError:
        clarification_questions = DEFAULT_CLARIFICATION_QUESTIONS
    context: dict[str, object] = {
        "ai_intake_policies": [
            {
                "id": str(policy.id),
                "scope_key": policy.scope_key,
                "channel_type": policy.channel_type,
                "provider": policy.provider,
                "account_scope": policy.account_scope,
                "status": _policy_status(
                    policy,
                    next(
                        (
                            version
                            for version in versions_by_policy.get(policy.id, [])
                            if version.status == "draft"
                        ),
                        None,
                    ),
                ),
                "active_version_id": str(policy.active_version_id)
                if policy.active_version_id
                else None,
            }
            for policy in rows
        ],
        "ai_intake_policy": selected_policy,
        "ai_intake_draft_version": selected_draft,
        "ai_intake_active_version": selected_active,
        "ai_intake_edit_version": editable_version,
        "ai_intake_default_display_name": DEFAULT_DISPLAY_NAME,
        "ai_intake_draft_revision": (
            draft_revision(selected_draft) if selected_draft is not None else None
        ),
        "ai_intake_fallback_team_id": (
            version_fallback_team_id(selected_policy, editable_version)
            if selected_policy is not None
            else None
        ),
        "ai_intake_policy_status": (
            _policy_status(selected_policy, selected_draft)
            if selected_policy
            else "Draft"
        ),
        "ai_intake_mapping_json": mapping_json,
        "ai_intake_intent_definitions": intent_definitions,
        "ai_intake_supported_intent_keys": tuple(sorted(SUPPORTED_AI_INTENT_KEYS)),
        "ai_intake_supported_category_keys": tuple(sorted(SUPPORTED_AI_CATEGORY_KEYS)),
        "ai_intake_supported_rule_conditions": tuple(
            sorted(ai_intake_conversation_engine.SUPPORTED_RULE_CONDITIONS)
        ),
        "ai_intake_supported_rule_actions": tuple(
            sorted(ai_intake_conversation_engine.SUPPORTED_RULE_ACTIONS)
        ),
        "ai_intake_supported_engine_modes": tuple(
            sorted(SUPPORTED_CONVERSATION_ENGINE_MODES)
        ),
        "ai_intake_clarification_questions": clarification_questions,
        "ai_intake_escalation_rules": escalation_rules,
        "ai_intake_queue_templates": queue_templates,
        "ai_intake_data_cleanup_policy": data_cleanup_policy,
        "ai_intake_engine_metadata": version_metadata,
        "ai_intake_conversation_engine_mode": conversation_engine_mode,
        "ai_intake_conversation_policy": conversation_policy,
        "ai_intake_conversation_templates": conversation_templates,
        "ai_intake_channel_overrides_json": json.dumps(
            channel_overrides,
            indent=2,
            sort_keys=True,
        ),
        "ai_intake_tool_config": tool_config,
        "ai_intake_troubleshooting_rules": normalize_troubleshooting_rules(
            conversation_policy["troubleshooting_rules"]
            if "troubleshooting_rules" in conversation_policy
            else [
                dict(rule)
                for rule in ai_intake_conversation_engine.DEFAULT_TROUBLESHOOTING_RULES
            ],
            strict=False,
        ),
        "ai_intake_rule_conditions": RULE_EDITOR_CONDITIONS,
        "ai_intake_rule_actions": RULE_EDITOR_ACTIONS,
        "ai_intake_rule_field_options": rule_field_options(),
        "ai_intake_request_field_options": request_field_options(),
        "ai_intake_required_field_options": tuple(
            ai_intake_conversation_engine.SAFE_FALLBACK_QUESTION_COPY.keys()
        ),
        "ai_intake_intent_route_team_ids": {
            str(mapping.get("intent") or ""): str(
                mapping.get("service_team_id") or mapping.get("team_id") or ""
            )
            for mapping in (
                editable_version.intent_team_mappings
                if editable_version is not None
                and isinstance(editable_version.intent_team_mappings, list)
                else []
            )
            if isinstance(mapping, Mapping)
        },
        "ai_intake_permitted_identifiers": permitted_identifiers,
        "ai_intake_tool_catalogue": (
            ai_intake_conversation_engine.tool_catalogue_snapshot()
        ),
        **_behaviour_editor_context(version_metadata, conversation_policy),
    }
    if include_testing_data:
        context.update(
            _admin_policy_testing_context(
                db,
                selected_policy=selected_policy,
                selected_active=selected_active,
            )
        )
    return context


def _behaviour_editor_context(
    version_metadata: Mapping[str, object], conversation_policy: Mapping[str, object]
) -> dict[str, object]:
    """Editor values for the settings that used to be fixed in code."""

    engine = ai_intake_conversation_engine
    guide = ai_intake_portal_guide
    fact_questions = normalize_fact_questions(
        conversation_policy.get("fact_questions"), strict=False
    )
    saved_plans = conversation_policy.get("inquiry_plans")
    if saved_plans is None and isinstance(version_metadata.get("inquiry_plans"), list):
        saved_plans = version_metadata.get("inquiry_plans")
    plans_enabled = saved_plans is not None
    playbook_source = next(
        (
            key
            for key in engine.PLAYBOOK_POLICY_KEYS
            if isinstance(conversation_policy.get(key), list)
        ),
        None,
    )
    guide_settings = normalize_portal_guide(
        conversation_policy.get("portal_guide"), strict=False
    )
    guide_entries = _mapping_dict(guide_settings.get("entries"))
    permitted = [
        str(item)
        for item in _list_value(version_metadata.get("permitted_identifiers"))
        if str(item) in engine.SUPPORTED_IDENTIFIER_TYPES
    ] or list(engine.DEFAULT_IDENTIFIER_REQUEST_ORDER)
    try:
        failure_handoffs = _normalize_tool_failure_handoffs(
            conversation_policy.get("tool_failure_handoff_statuses") or {}
        )
    except ValueError:
        failure_handoffs = {}
    return {
        "ai_intake_fact_keys": tuple(engine.SAFE_FALLBACK_QUESTION_COPY),
        "ai_intake_fact_question_rows": [
            {
                "key": key,
                "default_question": default_question,
                "default_purpose": engine.DEFAULT_FACT_PURPOSES.get(key, ""),
                "question": str(
                    _mapping_dict(fact_questions.get(key)).get("question") or ""
                )
                or default_question,
                "purpose": str(
                    _mapping_dict(fact_questions.get(key)).get("purpose") or ""
                )
                or engine.DEFAULT_FACT_PURPOSES.get(key, ""),
            }
            for key, default_question in engine.SAFE_FALLBACK_QUESTION_COPY.items()
        ],
        "ai_intake_inquiry_plans_enabled": plans_enabled,
        "ai_intake_inquiry_plans": normalize_inquiry_plans(
            saved_plans if plans_enabled else list(engine.DEFAULT_INQUIRY_PLANS),
            strict=False,
        ),
        "ai_intake_playbooks": normalize_playbooks(
            conversation_policy.get(playbook_source) if playbook_source else [],
            strict=False,
        ),
        "ai_intake_tool_failure_handoffs": failure_handoffs,
        "ai_intake_tool_failure_statuses": TOOL_FAILURE_HANDOFF_STATUSES,
        "ai_intake_identifier_order": [
            *permitted,
            *(
                item
                for item in engine.DEFAULT_IDENTIFIER_REQUEST_ORDER
                if item not in permitted
            ),
        ],
        "ai_intake_identity_lookup_limit": _bounded_int(
            conversation_policy.get("identity_lookup_limit"),
            default=engine.IDENTITY_LOOKUP_LIMIT,
            minimum=1,
            maximum=engine.IDENTITY_LOOKUP_LIMIT_MAX,
        ),
        "ai_intake_identity_lookup_limit_max": engine.IDENTITY_LOOKUP_LIMIT_MAX,
        "ai_intake_classifier_history_messages": ai_intake.classifier_history_messages(
            conversation_policy.get("classifier_history_messages")
        ),
        "ai_intake_classifier_history_max": ai_intake.CLASSIFIER_HISTORY_MAX_MESSAGES,
        "ai_intake_additional_handoff_phrases": list(
            engine.normalized_handoff_phrases(
                conversation_policy.get("additional_handoff_phrases")
            )
        ),
        "ai_intake_handoff_phrases_max": engine.HANDOFF_PHRASES_MAX_COUNT,
        "ai_intake_default_resolved_message": engine.DEFAULT_RESOLVED_MESSAGE,
        "ai_intake_portal_guide_enabled": bool(guide_settings.get("enabled")),
        "ai_intake_portal_guide_intro": str(guide_settings.get("intro") or "")
        or guide.DEFAULT_PORTAL_GUIDE_INTRO,
        "ai_intake_portal_guide_rows": [
            {
                "key": guide.entry_key(entry),
                "audience": entry.audience.value,
                "path": entry.path,
                "default_title": entry.title,
                "default_steps": "\n".join(entry.steps),
                "title": str(
                    _mapping_dict(guide_entries.get(guide.entry_key(entry))).get(
                        "title"
                    )
                    or ""
                )
                or entry.title,
                "steps": "\n".join(
                    str(step)
                    for step in (
                        _list_value(
                            _mapping_dict(
                                guide_entries.get(guide.entry_key(entry))
                            ).get("steps")
                        )
                        or entry.steps
                    )
                ),
                "enabled": _mapping_dict(guide_entries.get(guide.entry_key(entry))).get(
                    "enabled", True
                )
                is not False,
            }
            for entry in guide.PORTAL_GUIDE
        ],
    }


def _list_value(value: object) -> list[object]:
    return list(value) if isinstance(value, list | tuple) else []


def _bounded_int(value: object, *, default: int, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        parsed = default
    else:
        try:
            parsed = int(value)
        except ValueError:
            parsed = default
    return max(minimum, min(parsed, maximum))


def _customer_response_timeout_minutes(
    rules: Mapping[str, object] | None,
) -> int:
    source = dict(rules or {})
    raw_value = source.get("customer_response_timeout_minutes")
    if raw_value is None:
        raw_value = source.get("escalate_after_minutes")
    return _bounded_int(
        raw_value,
        default=DEFAULT_CUSTOMER_RESPONSE_TIMEOUT_MINUTES,
        minimum=1,
        maximum=1440,
    )


def _customer_wait_handoff_minutes(rules: Mapping[str, object] | None) -> int:
    source = dict(rules or {})
    return _bounded_int(
        source.get("customer_wait_handoff_minutes"),
        default=DEFAULT_CUSTOMER_WAIT_HANDOFF_MINUTES,
        minimum=MIN_CUSTOMER_WAIT_HANDOFF_MINUTES,
        maximum=MAX_CUSTOMER_WAIT_HANDOFF_MINUTES,
    )


def configured_customer_response_timeout_minutes(
    db: Session,
    *,
    channel_type: str,
    provider: str,
    account_scope: str,
) -> int:
    """Return the editable policy timeout for admin form omission fallback."""

    channel = _normalize_text(channel_type, field="channel", limit=40)
    normalized_provider = _normalize_text(provider, field="provider", limit=80)
    normalized_scope = _normalize_text(account_scope, field="account scope", limit=160)
    policy = (
        db.query(AiIntakePolicy)
        .filter(
            AiIntakePolicy.scope_key
            == _provider_scope_key(normalized_provider, normalized_scope)
        )
        .filter(AiIntakePolicy.channel_type == channel)
        .filter(AiIntakePolicy.provider == normalized_provider)
        .filter(AiIntakePolicy.account_scope == normalized_scope)
        .one_or_none()
    )
    if policy is None:
        return DEFAULT_CUSTOMER_RESPONSE_TIMEOUT_MINUTES
    editable_version = (
        db.get(AiIntakePolicyVersion, policy.active_version_id)
        if policy.active_version_id is not None
        else None
    )
    draft = (
        db.query(AiIntakePolicyVersion)
        .filter(AiIntakePolicyVersion.policy_id == policy.id)
        .filter(AiIntakePolicyVersion.status == "draft")
        .order_by(AiIntakePolicyVersion.version_number.desc())
        .first()
    )
    editable_version = draft or editable_version
    rules = (
        editable_version.escalation_rules
        if editable_version is not None
        and isinstance(editable_version.escalation_rules, Mapping)
        else None
    )
    return _customer_response_timeout_minutes(rules)


def _session_customer_response_timeout_minutes(
    session: AiIntakeSession,
    *,
    version: AiIntakePolicyVersion | None = None,
) -> int:
    if version is not None and isinstance(version.escalation_rules, Mapping):
        return _customer_response_timeout_minutes(version.escalation_rules)
    metadata = dict(session.metadata_ or {})
    return _bounded_int(
        metadata.get("customer_response_timeout_minutes"),
        default=DEFAULT_CUSTOMER_RESPONSE_TIMEOUT_MINUTES,
        minimum=1,
        maximum=1440,
    )


def _session_customer_wait_handoff_minutes(
    session: AiIntakeSession,
    *,
    version: AiIntakePolicyVersion | None = None,
) -> int:
    if version is not None and isinstance(version.escalation_rules, Mapping):
        return _customer_wait_handoff_minutes(version.escalation_rules)
    metadata = dict(session.metadata_ or {})
    return _bounded_int(
        metadata.get("customer_wait_handoff_minutes"),
        default=DEFAULT_CUSTOMER_WAIT_HANDOFF_MINUTES,
        minimum=MIN_CUSTOMER_WAIT_HANDOFF_MINUTES,
        maximum=MAX_CUSTOMER_WAIT_HANDOFF_MINUTES,
    )


def record_customer_wait(
    session: AiIntakeSession,
    *,
    version: AiIntakePolicyVersion | None = None,
    inbound_message_id: UUID | None = None,
    reason: str,
    now: datetime | None = None,
) -> datetime:
    started_at = (now or datetime.now(UTC)).astimezone(UTC)
    handoff_minutes = _session_customer_wait_handoff_minutes(session, version=version)
    expires_at = started_at + timedelta(minutes=handoff_minutes)
    session.customer_wait_started_at = started_at
    # Keep the compatibility deadline aligned while ``expires_at`` remains the
    # indexed lifecycle selector for the scheduled handoff owner.
    session.customer_wait_expires_at = expires_at
    session.expires_at = expires_at
    metadata = dict(session.metadata_ or {})
    metadata.pop("customer_wait_expiry_hours", None)
    metadata.pop("customer_wait_expiry_minutes", None)
    metadata.update(
        {
            "customer_wait_started_at": started_at.isoformat(),
            "customer_wait_expires_at": expires_at.isoformat(),
            "customer_wait_handoff_minutes": handoff_minutes,
            "customer_wait_reason": reason,
            "waiting_reason": "awaiting_customer",
        }
    )
    if inbound_message_id is not None:
        metadata["customer_wait_inbound_message_id"] = str(inbound_message_id)
    session.metadata_ = metadata
    logger.info(
        "ai intake customer wait deadline recorded",
        extra={
            "event": "ai_intake_customer_wait_deadline_recorded",
            "session_id": str(session.id),
            "conversation_id": str(session.conversation_id),
            "inbound_message_id": str(inbound_message_id)
            if inbound_message_id is not None
            else None,
            "customer_wait_started_at": started_at.isoformat(),
            "customer_wait_expires_at": expires_at.isoformat(),
            "session_expires_at": expires_at.isoformat(),
            "handoff_minutes": handoff_minutes,
            "reason": reason,
        },
    )
    return expires_at


def clear_customer_wait(
    session: AiIntakeSession,
    *,
    reason: str,
    now: datetime | None = None,
) -> None:
    had_wait = bool(
        session.customer_wait_started_at or session.customer_wait_expires_at
    )
    session.customer_wait_started_at = None
    session.customer_wait_expires_at = None
    metadata = dict(session.metadata_ or {})
    for key in (
        "customer_wait_started_at",
        "customer_wait_expires_at",
        "customer_wait_reason",
        "customer_wait_inbound_message_id",
    ):
        metadata.pop(key, None)
    metadata["customer_wait_cleared_reason"] = reason
    metadata["customer_wait_cleared_at"] = (now or datetime.now(UTC)).isoformat()
    session.metadata_ = metadata
    if had_wait:
        logger.info(
            "ai intake customer wait cleared",
            extra={
                "event": "ai_intake_customer_wait_cleared",
                "session_id": str(session.id),
                "conversation_id": str(session.conversation_id),
                "reason": reason,
            },
        )


def mark_inbound_processed(
    session: AiIntakeSession,
    *,
    inbound_message_id: UUID,
    generation_attempt_id: UUID | None = None,
) -> None:
    metadata = dict(session.metadata_ or {})
    metadata[f"processed_inbound:{inbound_message_id}"] = True
    if generation_attempt_id is not None:
        metadata["last_generation_attempt_id"] = str(generation_attempt_id)
    session.metadata_ = metadata

    logger.info(
        "ai intake inbound turn completed",
        extra={
            "event": "ai_intake_inbound_turn_completed",
            "session_id": str(session.id),
            "conversation_id": str(session.conversation_id),
            "inbound_message_id": str(inbound_message_id),
            "generation_attempt_id": str(generation_attempt_id)
            if generation_attempt_id is not None
            else None,
            "turn_count": session.turn_count,
            "is_initial_turn": session.turn_count <= 1,
            "session_state": session.state,
        },
    )


SESSION_MAX_TURNS_LIMIT = 10


def session_max_turns(policy: AiIntakePolicy, version: AiIntakePolicyVersion) -> int:
    """The session turn budget: the version's clarification turns plus one.

    It bounds classifier retries and is the fallback conversation limit; the
    engines read the conversation policy's own ``max_turns`` first. This is
    the meaning the legacy config projection already gives it, now taken from
    the activated version so the admin's "clarification turns" setting
    applies to canonical policies too.
    """

    rules = _mapping_dict(version.escalation_rules)
    if rules.get("max_clarification_turns") is not None:
        return (
            _bounded_int(
                rules.get("max_clarification_turns"),
                default=1,
                minimum=0,
                maximum=5,
            )
            + 1
        )
    return _bounded_int(
        dict(policy.metadata_ or {}).get("max_turns"),
        default=2,
        minimum=1,
        maximum=SESSION_MAX_TURNS_LIMIT,
    )


def _version_confidence_threshold(version: AiIntakePolicyVersion) -> float:
    rules = _mapping_dict(version.escalation_rules)
    return _bounded_float(
        rules.get("confidence_threshold"), default=0.75, minimum=0.0, maximum=1.0
    )


def _bounded_float(
    value: object, *, default: float, minimum: float, maximum: float
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        parsed = default
    else:
        try:
            parsed = float(value)
        except ValueError:
            parsed = default
    return max(minimum, min(parsed, maximum))


def _uuid_or_none(value: object) -> UUID | None:
    if value in (None, ""):
        return None
    try:
        return UUID(str(value))
    except ValueError:
        return None


def _sync_active_policy_to_legacy_config(
    db: Session, *, policy: AiIntakePolicy, version: AiIntakePolicyVersion
) -> AiIntakeConfig:
    """Project the activated canonical policy into the current receive-path row."""
    escalation_rules = (
        dict(version.escalation_rules or {})
        if isinstance(version.escalation_rules, Mapping)
        else {}
    )
    queue_templates = (
        dict(version.queue_templates or {})
        if isinstance(version.queue_templates, Mapping)
        else {}
    )
    data_cleanup_policy = (
        dict(version.data_cleanup_policy or {})
        if isinstance(version.data_cleanup_policy, Mapping)
        else {}
    )
    version_metadata = (
        dict(version.metadata_ or {})
        if version is not None and isinstance(version.metadata_, Mapping)
        else {}
    )
    raw_conversation_policy = version_metadata.get("conversation_policy")
    conversation_policy = (
        dict(raw_conversation_policy)
        if isinstance(raw_conversation_policy, Mapping)
        else {}
    )
    mappings = _version_department_mappings(version)
    outcome = ai_intake.project_config_from_canonical_policy(
        db,
        ai_intake.UpsertAiIntakeConfigCommand(
            context=CommandContext.system(
                actor="service:ai.conversation_intake",
                scope=ai_intake.CONFIG_SCOPE,
                reason="project activated canonical AI intake policy",
            ),
            policy=AiIntakeConfigUpsert(
                scope_key=policy.scope_key,
                channel_type=policy.channel_type,
                is_enabled=True,
                confidence_threshold=_bounded_float(
                    escalation_rules.get("confidence_threshold"),
                    default=0.75,
                    minimum=0.0,
                    maximum=1.0,
                ),
                allow_followup_questions=bool(
                    escalation_rules.get("allow_followup_questions", True)
                ),
                max_clarification_turns=_bounded_int(
                    escalation_rules.get("max_clarification_turns"),
                    default=1,
                    minimum=0,
                    maximum=5,
                ),
                escalate_after_minutes=_bounded_int(
                    escalation_rules.get("escalate_after_minutes"),
                    default=5,
                    minimum=1,
                    maximum=1440,
                ),
                customer_response_timeout_minutes=(
                    _customer_response_timeout_minutes(escalation_rules)
                ),
                exclude_campaign_attribution=bool(
                    escalation_rules.get("exclude_campaign_attribution", True)
                ),
                fallback_team_id=policy.fallback_team_id,
                instructions=version.business_instructions,
                department_mappings=tuple(mappings),
                metadata=AiIntakeConfigMetadata(
                    data_cleaning_support_team_id=_uuid_or_none(
                        data_cleanup_policy.get("support_team_id")
                    ),
                    display_name=version.display_name,
                    welcome_message=version.welcome_message,
                    business_tone=version.business_tone,
                    approved_isp_information=version.approved_isp_information,
                    intent_definitions=version.intent_definitions or [],
                    clarification_questions=version.clarification_questions or [],
                    allow_category_menu_clarification=bool(
                        conversation_policy.get("allow_category_menu_clarification")
                    ),
                    classifier_history_messages=ai_intake.classifier_history_messages(
                        conversation_policy.get("classifier_history_messages")
                    ),
                    queue_templates=queue_templates,
                    conversation_templates=version_metadata.get(
                        "conversation_templates"
                    )
                    or {},
                    channel_overrides=version_metadata.get("channel_overrides") or {},
                    escalation_rules=escalation_rules,
                    data_cleanup_enabled=bool(
                        data_cleanup_policy.get("production_collection_enabled", False)
                    ),
                    data_cleanup_policy=data_cleanup_policy,
                ),
            ),
        ),
    )
    config = db.get(AiIntakeConfig, outcome.id)
    if config is None:
        raise ValueError("Projected AI intake runtime config was not found")
    config.metadata_ = {
        **dict(config.metadata_ or {}),
        "compatibility_source": ai_intake.CANONICAL_POLICY_COMPATIBILITY_SOURCE,
        "policy_id": str(policy.id),
        "policy_version_id": str(version.id),
        "provider": policy.provider,
        "account_scope": policy.account_scope,
        "queue_position_update_minutes": _bounded_int(
            queue_templates.get("position_update_minutes"),
            default=DEFAULT_QUEUE_POSITION_UPDATE_MINUTES,
            minimum=1,
            maximum=120,
        ),
        "queue_heartbeat_minutes": _bounded_int(
            queue_templates.get("heartbeat_minutes"),
            default=DEFAULT_QUEUE_HEARTBEAT_MINUTES,
            minimum=5,
            maximum=240,
        ),
        "customer_response_timeout_minutes": _customer_response_timeout_minutes(
            escalation_rules
        ),
        "conversational_engine_enabled": bool(
            version_metadata.get("conversational_engine_enabled")
        ),
        "conversation_engine_mode": _normalize_conversation_engine_mode(
            str(
                version_metadata.get("conversation_engine_mode")
                or ai_intake_graph.CUSTOM_ENGINE_MODE
            )
        ),
        "conversation_policy": version_metadata.get("conversation_policy") or {},
        "conversation_templates": version_metadata.get("conversation_templates") or {},
        "channel_overrides": version_metadata.get("channel_overrides") or {},
        "tools": version_metadata.get("tools") or {},
        "permitted_identifiers": version_metadata.get("permitted_identifiers") or [],
    }
    policy.legacy_config_id = config.id
    db.flush()
    return config


def activate_policy_version(
    db: Session, command: AiPolicyVersionActivateCommand
) -> AiPolicyVersionOutcome:
    """Activate one draft version and supersede the previous active version."""

    def _operation() -> AiPolicyVersionOutcome:
        version = (
            db.query(AiIntakePolicyVersion)
            .filter(AiIntakePolicyVersion.id == command.version_id)
            .with_for_update()
            .one_or_none()
        )
        if version is None:
            raise ValueError("AI intake policy version was not found")
        policy = (
            db.query(AiIntakePolicy)
            .filter(AiIntakePolicy.id == version.policy_id)
            .with_for_update()
            .one()
        )
        if version.status != "draft":
            raise ValueError("Only draft AI intake policy versions can be activated")
        _validate_activation(db, policy=policy, version=version)
        policy.fallback_team_id = version_fallback_team_id(policy, version)
        previous = (
            db.get(AiIntakePolicyVersion, policy.active_version_id)
            if policy.active_version_id is not None
            else None
        )
        now = datetime.now(UTC)
        version.status = "activated"
        version.is_active = True
        version.activated_at = now
        version.activated_by_person_id = command.actor_person_id
        policy.active_version_id = version.id
        policy.is_enabled = True
        if previous is not None and previous.id != version.id:
            previous.status = "superseded"
            previous.is_active = False
            previous.superseded_at = now
            previous.superseded_by_version_id = version.id
        _sync_active_policy_to_legacy_config(db, policy=policy, version=version)
        db.flush()
        return AiPolicyVersionOutcome(
            policy_id=policy.id,
            version_id=version.id,
            version_number=version.version_number,
            status=version.status,
            active_version_id=policy.active_version_id,
        )

    return execute_owner_command(
        db,
        definition=_AI_POLICY_VERSION_COMMAND,
        context=command.context,
        operation=_operation,
    )


def disable_policy(
    db: Session, command: AiPolicyDisableCommand
) -> AiPolicyDisableOutcome:
    """Disable a canonical policy or exact provider/account scope for new sessions.

    Active sessions keep their pinned policy version and continue through their
    established handoff, expiry, or completion path. No version or session
    evidence is deleted.
    """

    def _operation() -> AiPolicyDisableOutcome:
        query = db.query(AiIntakePolicy).with_for_update()
        if command.policy_id is not None:
            query = query.filter(AiIntakePolicy.id == command.policy_id)
        else:
            if (
                command.channel_type is None
                or command.provider is None
                or command.account_scope is None
            ):
                raise ValueError(
                    "AI intake disable requires a policy id or exact provider scope"
                )
            channel = _normalize_text(command.channel_type, field="channel", limit=40)
            provider = _normalize_text(command.provider, field="provider", limit=80)
            account_scope = _normalize_text(
                command.account_scope, field="account scope", limit=160
            )
            query = (
                query.filter(
                    AiIntakePolicy.scope_key
                    == _provider_scope_key(provider, account_scope)
                )
                .filter(AiIntakePolicy.channel_type == channel)
                .filter(AiIntakePolicy.provider == provider)
                .filter(AiIntakePolicy.account_scope == account_scope)
            )
        policy = query.one_or_none()
        if policy is None:
            raise ValueError("AI intake policy was not found")
        policy.is_enabled = False
        policy.metadata_ = {
            **dict(policy.metadata_ or {}),
            "disabled_reason": command.context.reason,
            "disabled_at": datetime.now(UTC).isoformat(),
        }
        legacy_config_enabled: bool | None = None
        legacy_config_id = policy.legacy_config_id
        if policy.legacy_config_id is not None:
            disabled = ai_intake.disable_projected_config(
                db,
                context=CommandContext.system(
                    actor="service:ai.conversation_intake",
                    scope=ai_intake.CONFIG_SCOPE,
                    reason=command.context.reason,
                ),
                config_id=policy.legacy_config_id,
            )
            if disabled is not None:
                legacy_config_id = disabled.id
                legacy_config_enabled = disabled.is_enabled
        db.flush()
        return AiPolicyDisableOutcome(
            policy_id=policy.id,
            active_version_id=policy.active_version_id,
            policy_enabled=policy.is_enabled,
            legacy_config_id=legacy_config_id,
            legacy_config_enabled=legacy_config_enabled,
        )

    return execute_owner_command(
        db,
        definition=_AI_POLICY_DRAFT_COMMAND,
        context=command.context,
        operation=_operation,
    )


def active_session_for_conversation(
    db: Session, conversation_id: UUID
) -> AiIntakeSession | None:
    from app.services import ai_conversation_ownership

    return ai_conversation_ownership.active_session(
        db,
        conversation_id=conversation_id,
        for_update=True,
    )


def has_human_takeover(db: Session, conversation: InboxConversation) -> bool:
    if (
        not conversation.is_active
        or conversation.status == InboxConversationStatus.resolved.value
        or not is_supported_channel(conversation.channel_type)
    ):
        return True
    active_assignment = (
        db.query(InboxConversationAssignment.id)
        .filter(InboxConversationAssignment.conversation_id == conversation.id)
        .filter(InboxConversationAssignment.is_active.is_(True))
        .first()
    )
    if active_assignment is not None:
        return True
    outbound_rows = (
        db.query(InboxMessage.metadata_)
        .filter(InboxMessage.conversation_id == conversation.id)
        .filter(InboxMessage.direction == InboxMessageDirection.outbound.value)
        .all()
    )
    for (message_metadata,) in outbound_rows:
        metadata = (
            dict(message_metadata or {})
            if isinstance(message_metadata, Mapping)
            else {}
        )
        sent_by_person_id = str(metadata.get("sent_by_person_id") or "").strip().lower()
        if sent_by_person_id in {"", "null", "none"}:
            continue
        sender_type = str(metadata.get("sender_type") or "").strip().lower()
        author_type = str(metadata.get("author_type") or "").strip().lower()
        automation_kind = str(metadata.get("automation_kind") or "").strip().lower()
        if sender_type == "ai" or author_type == "ai" or automation_kind == "ai_intake":
            continue
        return True
    return False


def ensure_policy_version_from_legacy_config(
    db: Session,
    *,
    config_id: UUID,
    provider: str,
    account_scope: str,
) -> tuple[AiIntakePolicy, AiIntakePolicyVersion]:
    config = db.get(AiIntakeConfig, config_id)
    if config is None:
        raise ValueError("AI intake config was not found")
    metadata = dict(config.metadata_ or {})
    if (
        metadata.get("compatibility_source")
        == ai_intake.CANONICAL_POLICY_COMPATIBILITY_SOURCE
    ):
        try:
            policy_id = UUID(str(metadata.get("policy_id")))
            version_id = UUID(str(metadata.get("policy_version_id")))
        except (TypeError, ValueError) as exc:
            raise ValueError(
                "AI intake compatibility policy metadata is invalid"
            ) from exc
        policy = db.get(AiIntakePolicy, policy_id)
        version = db.get(AiIntakePolicyVersion, version_id)
        if (
            policy is None
            or version is None
            or version.policy_id != policy.id
            or policy.legacy_config_id != config.id
            or policy.active_version_id != version.id
        ):
            raise ValueError("AI intake compatibility policy projection is stale")
        return policy, version
    display_name = str(metadata.get("display_name") or DEFAULT_DISPLAY_NAME).strip()
    if not display_name:
        display_name = DEFAULT_DISPLAY_NAME
    welcome_message = str(
        metadata.get("welcome_message") or DEFAULT_WELCOME_MESSAGE
    ).strip()
    if not welcome_message:
        welcome_message = DEFAULT_WELCOME_MESSAGE
    policy = (
        db.query(AiIntakePolicy)
        .filter(AiIntakePolicy.legacy_config_id == config.id)
        .filter(AiIntakePolicy.scope_key == config.scope_key)
        .filter(AiIntakePolicy.channel_type == config.channel_type)
        .filter(AiIntakePolicy.provider == "any")
        .filter(AiIntakePolicy.account_scope == "any")
        .one_or_none()
    )
    if policy is None:
        policy = AiIntakePolicy(
            legacy_config_id=config.id,
            scope_key=config.scope_key,
            channel_type=config.channel_type,
            provider="any",
            account_scope="any",
            display_name=display_name,
            is_enabled=config.is_enabled,
            fallback_team_id=config.fallback_team_id,
            metadata_={"compatibility_source": "ai_intake_configs"},
        )
        db.add(policy)
        db.flush()
    policy.display_name = display_name
    policy.is_enabled = config.is_enabled
    policy.fallback_team_id = config.fallback_team_id
    policy.metadata_ = {
        **dict(policy.metadata_ or {}),
        "compatibility_source": "ai_intake_configs",
        "max_turns": int(config.max_clarification_turns or 1) + 1,
        "confidence_threshold": float(config.confidence_threshold),
        "max_intake_duration_minutes": int(config.escalate_after_minutes or 5),
        "customer_response_timeout_minutes": int(
            config.customer_response_timeout_minutes
            or config.escalate_after_minutes
            or DEFAULT_CUSTOMER_RESPONSE_TIMEOUT_MINUTES
        ),
        "data_cleanup_enabled": bool(metadata.get("data_cleanup_enabled") or False),
    }

    last_version = (
        db.query(AiIntakePolicyVersion)
        .filter(AiIntakePolicyVersion.policy_id == policy.id)
        .order_by(AiIntakePolicyVersion.version_number.desc())
        .first()
    )
    queue_templates = metadata.get("queue_templates")
    if not isinstance(queue_templates, dict):
        queue_templates = {}
    queue_templates = {
        **DEFAULT_QUEUE_TEMPLATES,
        **{
            str(key): str(value)
            for key, value in queue_templates.items()
            if key in DEFAULT_QUEUE_TEMPLATES and str(value).strip()
        },
        "position_update_minutes": int(
            metadata.get("queue_position_update_minutes")
            or DEFAULT_QUEUE_POSITION_UPDATE_MINUTES
        ),
        "heartbeat_minutes": int(
            metadata.get("queue_heartbeat_minutes") or DEFAULT_QUEUE_HEARTBEAT_MINUTES
        ),
        "heartbeat_enabled": bool(
            metadata.get("queue_heartbeat_enabled", DEFAULT_QUEUE_HEARTBEAT_ENABLED)
        ),
    }
    data_cleanup_policy = metadata.get("data_cleanup_policy")
    if not isinstance(data_cleanup_policy, dict):
        data_cleanup_policy = {}
    data_cleanup_policy = {
        **data_cleanup_policy,
        "prompt": str(
            data_cleanup_policy.get("prompt")
            or metadata.get("data_cleanup_prompt")
            or DEFAULT_DATA_CLEANUP_PROMPT
        ),
        "templates": {
            **DEFAULT_DATA_CLEANUP_TEMPLATES,
            **{
                str(key): str(value)
                for key, value in dict(
                    data_cleanup_policy.get("templates") or {}
                ).items()
                if key in DEFAULT_DATA_CLEANUP_TEMPLATES and str(value).strip()
            },
        },
        "max_attempts": 2,
        "gender_choices": data_cleanup_policy.get("gender_choices")
        or DEFAULT_GENDER_CHOICES,
        "dob_formats": data_cleanup_policy.get("dob_formats")
        or ["%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"],
        "production_collection_enabled": bool(
            metadata.get("data_cleanup_enabled") or False
        ),
    }
    runtime_metadata = {
        key: metadata[key]
        for key in (
            "conversational_engine_enabled",
            "conversation_engine_mode",
            "conversation_policy",
            "conversation_templates",
            "channel_overrides",
            "tools",
            "permitted_identifiers",
        )
        if key in metadata
    }
    version_signature = {
        "instructions": config.instructions or "",
        "welcome_message": welcome_message,
        "department_mappings": config.department_mappings or [],
        "metadata": {
            key: value
            for key, value in metadata.items()
            if key
            not in {
                "preview_last_input",
                "preview_last_output",
                "last_prompt",
                "raw_prompt",
            }
        },
    }
    last_signature = (
        dict(last_version.metadata_ or {}).get("compatibility_signature")
        if last_version is not None
        else None
    )
    if last_version is None or last_signature != version_signature:
        version = AiIntakePolicyVersion(
            policy_id=policy.id,
            version_number=(last_version.version_number + 1 if last_version else 1),
            status="activated",
            is_active=True,
            activated_at=datetime.now(UTC),
            display_name=display_name,
            welcome_message=welcome_message,
            business_tone=str(
                metadata.get("business_tone")
                or "Business casual, empathetic, smart and concise for a Nigerian ISP."
            ),
            business_instructions=config.instructions,
            approved_isp_information=str(metadata.get("approved_isp_information") or "")
            or None,
            intent_definitions=metadata.get("intent_definitions"),
            clarification_questions=list(
                normalize_clarification_questions(
                    metadata.get("clarification_questions")
                )
            ),
            intent_team_mappings=config.department_mappings,
            queue_templates=queue_templates,
            escalation_rules=metadata.get("escalation_rules"),
            data_cleanup_policy=data_cleanup_policy,
            metadata_={
                "compatibility_signature": version_signature,
                "provider_scope_observed": provider,
                "account_scope_observed": account_scope,
                **runtime_metadata,
            },
        )
        if last_version is not None:
            last_version.status = "superseded"
            last_version.is_active = False
            last_version.superseded_at = datetime.now(UTC)
        db.add(version)
        db.flush()
        if last_version is not None:
            last_version.superseded_by_version_id = version.id
        policy.active_version_id = version.id
    else:
        version = last_version
        policy.active_version_id = version.id
    db.flush()
    return policy, version


def ensure_session_for_outcome(
    db: Session,
    *,
    conversation: InboxConversation,
    outcome: AiIntakeOutcome,
    provider: str,
    account_scope: str,
    created_conversation: bool,
    initial_inbound_message_id: UUID,
) -> AiSessionContext | None:
    if not created_conversation or outcome.config_id is None:
        return None
    if outcome.status in {AiIntakeStatus.skipped, AiIntakeStatus.failed}:
        return None
    if not is_supported_channel(conversation.channel_type):
        return None
    if has_human_takeover(db, conversation):
        return None
    policy, version = ensure_policy_version_from_legacy_config(
        db,
        config_id=outcome.config_id,
        provider=provider,
        account_scope=account_scope,
    )
    session = active_session_for_conversation(db, conversation.id)
    now = datetime.now(UTC)
    if session is None:
        # A fresh conversation must receive the configured introduction before
        # classification can produce a clarification question or handoff.
        state = "welcome_pending"
        policy_metadata = dict(policy.metadata_ or {})
        handoff_minutes = _customer_wait_handoff_minutes(version.escalation_rules)
        session = AiIntakeSession(
            conversation_id=conversation.id,
            policy_id=policy.id,
            policy_version_id=version.id,
            legacy_config_id=outcome.config_id,
            state=state,
            channel_type=conversation.channel_type,
            provider=provider,
            account_scope=account_scope,
            display_name=version.display_name,
            turn_count=outcome.follow_up_count,
            max_turns=session_max_turns(policy, version),
            confidence_threshold=outcome.classification.confidence
            if outcome.classification
            else float(policy_metadata.get("confidence_threshold") or 0),
            fallback_team_id=outcome.fallback_team_id or policy.fallback_team_id,
            expires_at=now + timedelta(minutes=handoff_minutes),
            metadata_={
                "ai_handling": True,
                "created_from": "team_inbox_receive",
                "customer_wait_handoff_minutes": handoff_minutes,
                "initial_inbound_message_id": str(initial_inbound_message_id),
            },
        )
        db.add(session)
    else:
        session_metadata = dict(session.metadata_ or {})
        session_metadata.setdefault(
            "initial_inbound_message_id", str(initial_inbound_message_id)
        )
        session.metadata_ = session_metadata
    session.policy_id = policy.id
    session.policy_version_id = version.id
    session.legacy_config_id = outcome.config_id
    session.display_name = version.display_name
    session.turn_count = max(session.turn_count, outcome.follow_up_count)
    if outcome.classification is not None:
        session.final_intent = outcome.classification.intent.value
        session.final_category = outcome.classification.category.value
        session.final_confidence = outcome.classification.confidence
    db.flush()
    return AiSessionContext(session=session, policy=policy, version=version)


def ai_message_metadata(
    *,
    session: AiIntakeSession,
    version: AiIntakePolicyVersion | None,
    purpose: str,
    turn_id: UUID | None = None,
    provider: str | None = None,
    model: str | None = None,
    provider_request_id: str | None = None,
) -> dict[str, object | None]:
    return {
        "sender_type": "ai",
        "author_type": "ai",
        "automation_kind": "ai_intake",
        "ai_display_name": session.display_name or DEFAULT_DISPLAY_NAME,
        "author_name": session.display_name or DEFAULT_DISPLAY_NAME,
        "ai_intake_session_id": str(session.id),
        "ai_intake_policy_id": str(session.policy_id) if session.policy_id else None,
        "ai_intake_policy_version_id": (
            str(session.policy_version_id) if session.policy_version_id else None
        ),
        "ai_intake_legacy_config_id": (
            str(session.legacy_config_id) if session.legacy_config_id else None
        ),
        "ai_message_purpose": purpose,
        "ai_turn_id": str(turn_id) if turn_id else None,
        "ai_provider": provider,
        "ai_model": model,
        "ai_provider_request_id": provider_request_id,
        "ai_generated_at": datetime.now(UTC).isoformat(),
        "ai_human_takeover_status": session.state,
        "ai_policy_version_number": version.version_number if version else None,
    }


def record_generation_attempt(
    db: Session,
    *,
    session: AiIntakeSession,
    purpose: str,
    status: str,
    inbound_message_id: UUID | None = None,
    outbound_message_id: UUID | None = None,
    provider: str | None = None,
    model: str | None = None,
    duration_ms: int | None = None,
    error_code: str | None = None,
    provider_request_id: str | None = None,
    metadata: Mapping[str, object] | None = None,
) -> AiIntakeGenerationAttempt:
    turn_number = max(1, session.turn_count or 1)
    dedupe = (
        f"ai-intake-generation:{session.id}:"
        f"{inbound_message_id or 'system'}:{purpose}:{turn_number}"
    )
    existing = (
        db.query(AiIntakeGenerationAttempt)
        .filter(AiIntakeGenerationAttempt.idempotency_key == dedupe)
        .one_or_none()
    )
    if existing is not None:
        if outbound_message_id and existing.outbound_message_id is None:
            existing.outbound_message_id = outbound_message_id
        return existing
    attempt = AiIntakeGenerationAttempt(
        session_id=session.id,
        inbound_message_id=inbound_message_id,
        outbound_message_id=outbound_message_id,
        turn_number=turn_number,
        message_purpose=purpose,
        provider=provider,
        model=model,
        provider_request_id=provider_request_id,
        status=status,
        duration_ms=duration_ms,
        error_code=error_code,
        metadata_=dict(metadata or {}),
        idempotency_key=dedupe,
        generated_at=(
            datetime.now(UTC)
            if status in {"queued", "generated", "safe_fallback"}
            else None
        ),
    )
    db.add(attempt)
    db.flush()
    return attempt


def _session_engine_enabled(
    db: Session,
    *,
    session: AiIntakeSession,
    version: AiIntakePolicyVersion | None,
) -> bool:
    version_metadata = (
        dict(version.metadata_ or {})
        if version is not None and isinstance(version.metadata_, Mapping)
        else {}
    )
    if "conversational_engine_enabled" in version_metadata:
        return bool(version_metadata.get("conversational_engine_enabled"))
    legacy_config = (
        db.get(AiIntakeConfig, session.legacy_config_id)
        if session.legacy_config_id is not None
        else None
    )
    legacy_metadata = (
        dict(legacy_config.metadata_ or {})
        if legacy_config is not None and isinstance(legacy_config.metadata_, Mapping)
        else {}
    )
    return bool(legacy_metadata.get("conversational_engine_enabled"))


def _safe_enum(enum_type: type[AiIntakeIntent] | type[AiIntakeCategory], value: str):
    try:
        return enum_type(value)
    except ValueError:
        return enum_type("unknown")


_COMPOSITION_WITHHELD_FACTS = frozenset({"registered_email", "registered_phone"})


def _composition_facts(
    state: ai_intake_conversation_engine.ConversationalState,
) -> AiIntakeExtractedFacts:
    raw = dict(state.collected_facts)
    # The model recognises the customer only by the confirmed portal ID; it
    # never receives a phone number or email address the customer typed.
    values = {
        key: raw.get(key)
        for key in AiIntakeExtractedFacts.model_fields
        if key in raw and key not in _COMPOSITION_WITHHELD_FACTS
    }
    values.update(
        {
            "portal_id": state.portal_id,
            "human_requested": state.human_requested,
        }
    )
    try:
        return AiIntakeExtractedFacts.model_validate(values)
    except (TypeError, ValueError):
        return AiIntakeExtractedFacts(
            human_requested=state.human_requested,
            portal_id=state.portal_id,
        )


def _composition_monitoring(
    state: ai_intake_conversation_engine.ConversationalState,
) -> AiIntakeMonitoringContext | None:
    if not state.monitoring_results:
        return None
    latest = state.monitoring_results[-1]
    radius_raw = latest.get("radius_observation")
    radius = None
    if isinstance(radius_raw, Mapping):
        radius = AiIntakeRadiusContext(
            state=str(radius_raw.get("state") or "") or None,
            active_session_count=(
                int(radius_raw["active_session_count"])
                if radius_raw.get("active_session_count") is not None
                else None
            ),
            observed_at=radius_raw.get("observed_at"),
        )
    onts_raw = latest.get("ont_observations")
    onts = tuple(
        AiIntakeOntContext(
            effective_state=str(item.get("effective_state") or "") or None
        )
        for item in (onts_raw if isinstance(onts_raw, list) else [])
        if isinstance(item, Mapping)
    )
    return AiIntakeMonitoringContext(
        status=str(latest.get("status") or "") or None,
        radius=radius,
        onts=onts,
    )


def _composition_portal_guide(
    decision: ai_intake_conversation_engine.ConversationEngineDecision,
) -> tuple[AiIntakePortalGuideLink, ...]:
    """The approved portal pages the engine selected for this reply."""

    raw = decision.metadata.get("portal_guide")
    if not isinstance(raw, list | tuple):
        return ()
    links: list[AiIntakePortalGuideLink] = []
    for item in raw[:3]:
        if not isinstance(item, Mapping):
            continue
        steps = item.get("steps")
        try:
            links.append(
                AiIntakePortalGuideLink(
                    title=str(item.get("title") or "")[:120],
                    link=str(item.get("link") or "")[:300],
                    steps=tuple(
                        str(step)[:240]
                        for step in (steps if isinstance(steps, list | tuple) else ())
                    )[:6],
                )
            )
        except ValueError:
            continue
    return tuple(links)


# A diagnosis older than this is not used in a reply: an outage it reported
# may already have cleared, and the reply must not state a cause that the
# portal no longer shows.
CONNECTION_DIAGNOSIS_MAX_AGE = timedelta(minutes=5)


def _diagnosis_is_fresh(item: Mapping[str, object], *, now: datetime) -> bool:
    """Whether a stored diagnosis was checked recently enough to repeat.

    A missing or unreadable check time cannot be verified, so it is not fresh.
    """

    raw = item.get("checked_at")
    if not isinstance(raw, str) or not raw.strip():
        return False
    try:
        checked_at = datetime.fromisoformat(raw)
    except ValueError:
        return False
    if checked_at.tzinfo is None:
        return False
    age = now - checked_at
    # Allow a minute of clock skew between workers; reject anything older.
    return -timedelta(minutes=1) <= age <= CONNECTION_DIAGNOSIS_MAX_AGE


def _composition_connection_diagnosis(
    state: ai_intake_conversation_engine.ConversationalState,
    *,
    now: datetime,
) -> tuple[AiIntakeConnectionDiagnosisContext, ...]:
    """Customer-safe diagnosis from the latest monitoring result, if fresh.

    Only diagnoses checked within ``CONNECTION_DIAGNOSIS_MAX_AGE`` of ``now``
    are returned; anything older, or without a verifiable check time, is
    left out so the reply states no cause or outage at all.
    """

    if not state.monitoring_results:
        return ()
    raw = state.monitoring_results[-1].get("connection_diagnosis")
    if not isinstance(raw, list | tuple):
        return ()
    diagnoses: list[AiIntakeConnectionDiagnosisContext] = []
    for item in raw[:4]:
        if not isinstance(item, Mapping) or not _diagnosis_is_fresh(item, now=now):
            continue

        def _text(
            key: str, limit: int, source: Mapping[str, object] = item
        ) -> str | None:
            value = str(source.get(key) or "").strip()
            return value[:limit] or None

        diagnoses.append(
            AiIntakeConnectionDiagnosisContext(
                headline=_text("headline", 160),
                message=_text("message", 400),
                advice=_text("advice", 400),
                area_outage=bool(item.get("area_outage")),
            )
        )
    return tuple(diagnoses)


def _reviewable_claimed_account(
    state: ai_intake_conversation_engine.ConversationalState,
) -> dict[str, str] | None:
    """The unverified account a sender claimed, for staff review only.

    Kept only while the conversation is unlinked, and only as identifiers, so
    an agent can open the account and decide whether to link it.
    """

    claim = state.claimed_account
    if state.subscriber_id or not claim.get("subscriber_id"):
        return None
    reviewable = {
        "subscriber_id": str(claim["subscriber_id"]),
        "account_number": str(claim.get("account_number") or ""),
        "identifier_type": str(claim.get("identifier_type") or ""),
    }
    if claim_id := claim.get("claim_id"):
        reviewable["claim_id"] = str(claim_id)
    return reviewable


def _approved_information(
    policy: Mapping[str, object],
    *,
    state: ai_intake_conversation_engine.ConversationalState,
) -> str | None:
    """Approved public information, plus the prospect guide for prospects.

    The prospect guide is written by the manager for people who are not
    customers yet; it is offered only for new-connection and coverage needs.
    """

    approved = str(policy.get("approved_isp_information") or "").strip()[
        :APPROVED_ISP_INFORMATION_MAX_CHARS
    ]
    guide = str(policy.get("prospect_guide") or "").strip()[:PROSPECT_GUIDE_MAX_CHARS]
    if guide and (state.current_intent or "") in LEAD_IDENTITY_REQUIRED_INTENTS:
        approved = f"{approved}{PROSPECT_GUIDE_HEADING}{guide}".strip()
    return approved or None


def _composition_request(
    *,
    version: AiIntakePolicyVersion | None,
    inbound: InboxMessage,
    recent: tuple[AiIntakeContextMessage, ...],
    decision: ai_intake_conversation_engine.ConversationEngineDecision,
) -> AiCustomerResponseCompositionRequest:
    state = decision.state
    next_action_value = str(decision.metadata.get("next_action") or "")
    if not next_action_value:
        next_action_value = {
            "resolved": AiIntakeNextAction.resolve.value,
            "handoff": AiIntakeNextAction.handoff.value,
        }.get(decision.action, AiIntakeNextAction.provide_guidance.value)
    next_action = AiIntakeNextAction(next_action_value)
    question_key = str(decision.metadata.get("question_key") or "").strip() or None
    expected_fact = (
        str(decision.metadata.get("expected_fact") or question_key or "").strip()
        or None
    )
    policy = ai_intake_conversation_engine._policy(
        version, channel=str(inbound.channel_type)
    )
    question_purpose = (
        str(decision.metadata.get("question_purpose") or "").strip()
        or ai_intake_conversation_engine.fact_purpose(policy, str(expected_fact or ""))
        or (
            "clarify the customer's current support need"
            if next_action is AiIntakeNextAction.ask_question
            else ""
        )
    )
    return AiCustomerResponseCompositionRequest(
        intent=_safe_enum(AiIntakeIntent, state.current_intent or "unknown"),
        category=_safe_enum(AiIntakeCategory, state.category or "unknown"),
        latest_customer_statement=str(inbound.body or "")[:1200],
        recent_messages=recent,
        facts=_composition_facts(state),
        missing_fact_keys=tuple(
            dict.fromkeys(
                [
                    *state.missing_facts[-12:],
                    *([expected_fact] if expected_fact else []),
                    *([question_key] if question_key else []),
                ]
            )
        ),
        asked_question_keys=tuple(item.key for item in state.question_history[-12:]),
        troubleshooting_completed=tuple(state.troubleshooting_completed[-12:]),
        customer_identity=AiIntakeSafeCustomerIdentity(
            identified=bool(state.subscriber_id),
            subscriber_status=str(
                state.service_account_identity.get("subscriber_status") or ""
            )
            or None,
        ),
        monitoring=_composition_monitoring(state),
        playbook_step=AiIntakePlaybookStepContext(
            key=question_key,
            action=next_action,
            approved_instruction=(
                question_purpose
                if next_action is AiIntakeNextAction.ask_question
                else (decision.response_text or "Continue safely.")
            )[:800],
            question_purpose=question_purpose or None,
            expected_fact=expected_fact,
        ),
        business_tone=" ".join(
            item
            for item in (
                str(
                    policy.get("business_tone")
                    or "Warm, calm, concise, practical, and proportionate."
                ).strip(),
                str(decision.metadata.get("tone_requirements") or "").strip(),
            )
            if item
        )[:1000],
        approved_isp_information=_approved_information(policy, state=state),
        portal_guide=_composition_portal_guide(decision),
        connection_diagnosis=_composition_connection_diagnosis(
            state, now=datetime.now(UTC)
        ),
        affect=AiIntakeAffectAssessment(
            frustration_level=state.frustration_level,
            agitation_level=state.agitation_level,
            repeated_complaint=state.repeated_complaint,
            repeated_failed_steps=state.repeated_failed_steps,
            prior_failed_interaction=state.prior_failed_interaction,
            sources=tuple(
                AiIntakeAffectSource(item)
                for item in state.affect_sources
                if item in {source.value for source in AiIntakeAffectSource}
            ),
        ),
        acknowledgement_required=state.acknowledgement_required,
        issue_acknowledgement_required=state.issue_acknowledgement_required,
        issue_acknowledged=state.issue_acknowledged,
        frustration_acknowledged=state.frustration_acknowledged,
    )


def _conversation_link_owner(
    db: Session,
    *,
    session: AiIntakeSession,
    conversation: InboxConversation,
) -> ai_intake_conversation_engine.AccountLinker:
    """The engine's only way to link a confirmed account to this conversation.

    The engine calls it when the sender confirms the account (or a reseller
    names its own Customer), *before* it reads anything about the account.
    The link belongs to ``communications.team_inbox_contact_resolution``; a
    refusal is reported back so the engine hands off without account data.
    Database errors propagate to the owner command.
    """

    from app.services import team_inbox_contact_links

    def _link(
        request: ai_intake_conversation_engine.ConfirmedAccountLinkRequest,
    ) -> ai_intake_conversation_engine.AccountLinkOutcome:
        try:
            link = team_inbox_contact_links.link_conversation_only(
                db,
                team_inbox_contact_links.LinkConversationOnlyCommand(
                    context=CommandContext.system(
                        actor=AI_INTAKE_LINK_ACTOR,
                        scope="communications:conversation-only-link",
                        reason=(
                            "link the conversation to the account the sender confirmed"
                        ),
                    ),
                    conversation_id=conversation.id,
                    subscriber_id=request.subscriber_id,
                    provenance=team_inbox_contact_links.ConversationOnlyLinkProvenance(
                        request.provenance.value
                    ),
                    ai_session_id=session.id,
                    reseller_id=request.reseller_id,
                ),
            )
        except team_inbox_contact_links.ContactLinkError as exc:
            logger.warning(
                "ai intake conversation-only link rejected",
                extra={
                    "event": "ai_intake_conversation_only_link_rejected",
                    "conversation_id": str(conversation.id),
                    "session_id": str(session.id),
                    "provenance": request.provenance.value,
                    "error_code": exc.code,
                },
            )
            return ai_intake_conversation_engine.AccountLinkOutcome.rejected
        logger.info(
            "ai intake conversation-only link created",
            extra={
                "event": "ai_intake_conversation_only_link_created",
                "conversation_id": str(conversation.id),
                "session_id": str(session.id),
                "provenance": link.provenance.value,
                "already_linked": link.already_linked,
            },
        )
        return ai_intake_conversation_engine.AccountLinkOutcome.linked

    return _link


# An identified account in one of these statuses is routed as a billing need,
# whatever the sender reported: service is stopped because of the account.
ACCOUNT_STATUS_ROUTING_INTENT = "billing_issue"


def mark_handoff_requested(
    session: AiIntakeSession,
    *,
    destination_team_id: str | UUID | None,
) -> None:
    session.state = "handoff_requested"
    session.handoff_requested_at = datetime.now(UTC)
    clear_customer_wait(session, reason="handoff_requested")
    metadata = dict(session.metadata_ or {})
    metadata["destination_team_id"] = (
        str(destination_team_id) if destination_team_id else None
    )
    session.metadata_ = metadata


def complete_session(session: AiIntakeSession, *, state: str = "completed") -> None:
    if state not in TERMINAL_SESSION_STATES:
        raise ValueError("AI intake terminal state is invalid")
    clear_customer_wait(session, reason=state)
    session.state = state
    now = datetime.now(UTC)
    session.completed_at = now
    if state == "stopped_human_takeover":
        session.takeover_at = now
    metadata = dict(session.metadata_ or {})
    metadata["ai_handling"] = False
    session.metadata_ = metadata


def transition_conversation_status(
    db: Session,
    *,
    conversation: InboxConversation,
    status: InboxConversationStatus,
    reason: team_inbox_status.InboxStatusReason,
    source_id: str,
    occurred_at: datetime | None = None,
) -> None:
    """Request a Team Inbox-owned status transition for AI intake consequences."""

    team_inbox_status.apply_status_transition(
        db,
        conversation=conversation,
        status=status,
        actor_person_id=None,
        reason=reason,
        source_id=source_id,
        occurred_at=occurred_at,
        compatibility_source=reason.value,
    )


def mark_conversation_ai_metadata(
    conversation: InboxConversation,
    *,
    session: AiIntakeSession | None,
    active: bool,
) -> None:
    metadata = dict(conversation.metadata_ or {})
    metadata["ai_handling"] = bool(active)
    if session is not None:
        metadata["ai_intake_session_id"] = str(session.id)
        metadata["ai_intake_state"] = session.state
        metadata["ai_intake_display_name"] = session.display_name
    conversation.metadata_ = metadata


def process_ready_sessions(
    db: Session, command: AiSessionProcessCommand
) -> AiSessionProcessResult:
    """Classify pending sessions and request Team Inbox consequences."""

    def _operation() -> AiSessionProcessResult:
        processed = 0
        skipped = 0
        failed = 0
        rows = (
            db.query(AiIntakeSession)
            .filter(AiIntakeSession.completed_at.is_(None))
            .filter(
                AiIntakeSession.state.in_(
                    (
                        "collecting_intent",
                        "awaiting_customer",
                        "eligible",
                        "welcome_pending",
                        "handoff_requested",
                    )
                )
            )
            .order_by(AiIntakeSession.created_at.asc())
            .limit(command.limit)
            .with_for_update(skip_locked=True)
            .all()
        )
        for session in rows:
            conversation = db.get(InboxConversation, session.conversation_id)
            if conversation is None or has_human_takeover(db, conversation):
                complete_session(session, state="stopped_human_takeover")
                if conversation is not None:
                    mark_conversation_ai_metadata(
                        conversation, session=session, active=False
                    )
                skipped += 1
                continue
            try:
                if _process_one_session(db, session=session, conversation=conversation):
                    processed += 1
                else:
                    skipped += 1
            except SQLAlchemyError:
                # Database failures invalidate the owner transaction. They cannot
                # be converted into a per-session AI failure because the public
                # command boundary must own rollback and the task adapter must
                # retain the original retry classification.
                raise
            except Exception:
                session.state = "failed"
                session.completed_at = datetime.now(UTC)
                failed += 1
        return AiSessionProcessResult(
            processed=processed, skipped=skipped, failed=failed
        )

    return execute_owner_command(
        db,
        definition=_AI_SESSION_COMMAND,
        context=command.context,
        operation=_operation,
    )


def _next_unprocessed_inbound(
    db: Session, *, session: AiIntakeSession, conversation: InboxConversation
) -> InboxMessage | None:
    metadata = dict(session.metadata_ or {})
    initial: InboxMessage | None = None
    raw_initial_id = metadata.get("initial_inbound_message_id")
    if raw_initial_id:
        try:
            initial_id = UUID(str(raw_initial_id))
        except ValueError:
            initial_id = None
        if initial_id is not None:
            candidate = db.get(InboxMessage, initial_id)
            if (
                candidate is not None
                and candidate.conversation_id == conversation.id
                and candidate.direction == InboxMessageDirection.inbound.value
            ):
                initial = candidate
                if not metadata.get(f"processed_inbound:{candidate.id}"):
                    return candidate
    lower_bound = (
        initial.created_at
        if initial is not None
        else session.created_at - timedelta(minutes=5)
    )
    rows = (
        db.query(InboxMessage)
        .filter(InboxMessage.conversation_id == conversation.id)
        .filter(InboxMessage.direction == InboxMessageDirection.inbound.value)
        .filter(InboxMessage.created_at >= lower_bound)
        .order_by(InboxMessage.created_at.asc(), InboxMessage.id.asc())
        .all()
    )
    return next(
        (row for row in rows if not metadata.get(f"processed_inbound:{row.id}")),
        None,
    )


def _current_account_confirmation_prompt(
    db: Session, *, session: AiIntakeSession, claim_id: UUID | None
) -> InboxMessage | None:
    if claim_id is None:
        return None
    raw_id = (session.metadata_ or {}).get(ACCOUNT_CONFIRMATION_PROMPT_KEY)
    try:
        prompt_id = UUID(str(raw_id))
    except ValueError:
        return None
    prompt = db.get(InboxMessage, prompt_id, populate_existing=True)
    if (
        prompt is None
        or prompt.conversation_id != session.conversation_id
        or prompt.direction != InboxMessageDirection.outbound.value
    ):
        return None
    metadata = prompt.metadata_ or {}
    if (
        not metadata.get(ACCOUNT_NAME_MESSAGE_FLAG)
        or metadata.get("ai_intake_session_id") != str(session.id)
        or metadata.get(ACCOUNT_CONFIRMATION_CLAIM_KEY) != str(claim_id)
    ):
        return None
    return prompt


def _inbound_follows_confirmation_prompt(
    *, prompt: InboxMessage, inbound: InboxMessage
) -> bool:
    sent_at = prompt.sent_at
    if (
        sent_at is None
        or (prompt.metadata_ or {}).get("delivery_status")
        not in _CONFIRMATION_SENT_STATUSES
    ):
        return False
    # SQLite's fast test lane can return naive UTC datetimes.
    sent_at = sent_at if sent_at.tzinfo is not None else sent_at.replace(tzinfo=UTC)
    return all(
        (value if value.tzinfo is not None else value.replace(tzinfo=UTC)) > sent_at
        for value in (inbound.created_at, inbound.received_at or inbound.created_at)
    )


def _process_one_session(
    db: Session, *, session: AiIntakeSession, conversation: InboxConversation
) -> bool:
    turn_started = time.perf_counter()
    from app.schemas.ai_intake import AiIntakeRequest
    from app.services import (
        ai_intake,
        team_inbox_assignment,
        team_inbox_outbound,
        team_inbox_routing,
    )

    inbound = _next_unprocessed_inbound(
        db,
        session=session,
        conversation=conversation,
    )
    if inbound is None or not inbound.body:
        return False
    intake_state = ai_intake_conversation_engine.ConversationalState.load(
        conversation=conversation, session=session
    )
    previous_subscriber_id = intake_state.subscriber_id
    if previous_subscriber_id or conversation.subscriber_id:
        ai_intake_conversation_engine.refresh_linked_account(
            intake_state, conversation, db
        )
        if (
            previous_subscriber_id
            and previous_subscriber_id != intake_state.subscriber_id
        ):
            ai_intake_conversation_engine.persist_state(session, intake_state)
            session.metadata_ = {
                **(session.metadata_ or {}),
                _ACCOUNT_HISTORY_START_KEY: inbound.created_at.isoformat(),
            }

    confirmation_reply_eligible = False
    if (
        conversation.subscriber_id is None
        and intake_state.identity_stage
        == ai_intake_conversation_engine.IDENTITY_STAGE_AWAITING_CONFIRMATION
    ):
        try:
            claim_id = UUID(str(intake_state.claimed_account.get("claim_id")))
        except ValueError:
            claim_id = None
        prompt = _current_account_confirmation_prompt(
            db, session=session, claim_id=claim_id
        )
        if prompt is not None:
            delivery_status = (prompt.metadata_ or {}).get("delivery_status")
            if delivery_status in {"queued", "sending", "retried", "submitted"}:
                return False
            confirmation_reply_eligible = _inbound_follows_confirmation_prompt(
                prompt=prompt, inbound=inbound
            )
            if (
                delivery_status in _CONFIRMATION_SENT_STATUSES
                and not confirmation_reply_eligible
            ):
                mark_inbound_processed(session, inbound_message_id=inbound.id)
                return True
    initial_welcome_turn = session.state == "welcome_pending"
    version = (
        db.get(AiIntakePolicyVersion, session.policy_version_id)
        if session.policy_version_id
        else None
    )
    if session.state == "welcome_pending":
        if version is None or not version.welcome_message:
            session.state = "collecting_intent"
        else:
            welcome_body = version.welcome_message
            welcome_metadata = ai_message_metadata(
                session=session,
                version=version,
                purpose="welcome",
            )
            delivery = team_inbox_outbound.send_ai_intake_message(
                db,
                conversation=conversation,
                body_text=welcome_body,
                metadata=welcome_metadata,
                dedupe_key=f"ai-intake-welcome:{session.id}",
            )
            record_generation_attempt(
                db,
                session=session,
                purpose="welcome",
                status="queued" if delivery.kind == "queued" else "failed",
                inbound_message_id=inbound.id,
                outbound_message_id=UUID(delivery.message_id)
                if delivery.message_id
                else None,
                error_code=delivery.reason,
            )
            logger.info(
                "ai intake welcome delivery resolved",
                extra={
                    "event": "ai_intake_welcome_delivery_resolved",
                    "conversation_id": str(conversation.id),
                    "session_id": str(session.id),
                    "inbound_message_id": str(inbound.id),
                    "delivery_kind": delivery.kind,
                    "delivery_reason": delivery.reason,
                    "outbound_message_id": delivery.message_id,
                },
            )
            if delivery.kind != "queued":
                session.state = "failed"
                complete_session(session, state="failed")
                mark_conversation_ai_metadata(
                    conversation, session=session, active=False
                )
                return True
            session.state = "collecting_intent"
        mark_conversation_ai_metadata(conversation, session=session, active=True)
        logger.info(
            "ai intake initial inbound selected as turn one",
            extra={
                "event": "ai_intake_initial_turn_selected",
                "conversation_id": str(conversation.id),
                "session_id": str(session.id),
                "inbound_message_id": str(inbound.id),
                "session_state": session.state,
            },
        )
    cleanup_only = session.state == "handoff_requested"
    cleanup_open = not ai_intake_conversation_engine.account_status_requires_billing(
        intake_state
    ) and _process_data_cleanup_turn(
        db,
        session=session,
        version=version,
        conversation=conversation,
        inbound=inbound,
    )
    if cleanup_only:
        if not cleanup_open:
            complete_session(session)
            mark_conversation_ai_metadata(conversation, session=session, active=False)
        return True
    metadata = dict(inbound.metadata_ or {})
    processed_key = f"processed_inbound:{inbound.id}"
    if dict(session.metadata_ or {}).get(processed_key):
        return False
    session_metadata = dict(session.metadata_ or {})
    session_metadata.update(
        {
            "selected_inbound_message_id": str(inbound.id),
            "selected_inbound_external_id": str(inbound.external_message_id or "")[:255]
            or None,
            "selected_inbound_at": datetime.now(UTC).isoformat(),
        }
    )
    session.metadata_ = session_metadata
    logger.info(
        "ai intake inbound selected for turn",
        extra={
            "event": "ai_intake_inbound_selected",
            "conversation_id": str(conversation.id),
            "session_id": str(session.id),
            "inbound_message_id": str(inbound.id),
            "external_message_id": str(inbound.external_message_id or "") or None,
            "session_state": session.state,
        },
    )
    if (
        initial_welcome_turn
        and ai_intake_conversation_engine.is_greeting_only(str(inbound.body or ""))
        and not ai_intake_conversation_engine.category_menu_clarification_enabled(
            version
        )
    ):
        session.turn_count += 1
        session.state = "awaiting_customer"
        metadata.update(
            {
                "ai_intake_status": "awaiting_customer",
                "ai_intake_engine_action": "wait_for_customer",
                "ai_intake_engine_reason": "greeting_only",
                "ai_intake_response_source": "welcome",
            }
        )
        inbound.metadata_ = metadata
        generation = record_generation_attempt(
            db,
            session=session,
            purpose="conversation",
            status="greeting_only_wait",
            inbound_message_id=inbound.id,
            metadata={
                "selected_action": "wait_for_customer",
                "response_source": "welcome",
                "policy_version_id": (
                    str(session.policy_version_id)
                    if session.policy_version_id
                    else None
                ),
                "app_revision": get_app_revision(),
            },
        )
        record_customer_wait(
            session,
            version=version,
            inbound_message_id=inbound.id,
            reason="greeting_only",
        )
        transition_conversation_status(
            db,
            conversation=conversation,
            status=InboxConversationStatus.pending,
            reason=team_inbox_status.InboxStatusReason.ai_awaiting_clarification,
            source_id=f"ai-intake-greeting:{session.id}:{inbound.id}",
        )
        mark_conversation_ai_metadata(conversation, session=session, active=True)
        mark_inbound_processed(
            session,
            inbound_message_id=inbound.id,
            generation_attempt_id=generation.id,
        )
        logger.info(
            "ai intake greeting entered natural customer wait",
            extra={
                "event": "ai_intake_greeting_awaiting_customer",
                "conversation_id": str(conversation.id),
                "session_id": str(session.id),
                "inbound_message_id": str(inbound.id),
                "policy_version_id": (
                    str(session.policy_version_id)
                    if session.policy_version_id
                    else None
                ),
                "selected_action": "wait_for_customer",
                "response_source": "welcome",
                "session_state": session.state,
            },
        )
        return True
    was_awaiting_customer = session.state == "awaiting_customer"
    if was_awaiting_customer:
        clear_customer_wait(session, reason="customer_response")
        session.state = "collecting_intent"
        mark_conversation_ai_metadata(conversation, session=session, active=True)
        logger.info(
            "ai intake customer response resumed session",
            extra={
                "event": "ai_intake_customer_response_resumed",
                "conversation_id": str(conversation.id),
                "session_id": str(session.id),
                "inbound_message_id": str(inbound.id),
            },
        )
    recent_query = db.query(InboxMessage).filter(
        InboxMessage.conversation_id == conversation.id
    )
    history_start = (session.metadata_ or {}).get(_ACCOUNT_HISTORY_START_KEY)
    if isinstance(history_start, str):
        recent_query = recent_query.filter(
            InboxMessage.created_at >= datetime.fromisoformat(history_start)
        )
    recent_rows = (
        recent_query.filter(
            or_(
                InboxMessage.created_at < inbound.created_at,
                and_(
                    InboxMessage.created_at == inbound.created_at,
                    InboxMessage.id <= inbound.id,
                ),
            )
        )
        .order_by(InboxMessage.created_at.desc(), InboxMessage.id.desc())
        .limit(ai_intake.CLASSIFIER_HISTORY_MAX_MESSAGES)
        .all()
    )
    recent_items: list[AiIntakeContextMessage] = []
    for row in reversed(recent_rows):
        body = str(row.body or "").strip()
        if not body or row.direction == InboxMessageDirection.internal.value:
            continue
        if row.direction == InboxMessageDirection.inbound.value:
            role = AiIntakeMessageRole.customer
        else:
            row_metadata = dict(row.metadata_ or {})
            if (
                str(row_metadata.get("sender_type") or "").lower() == "ai"
                or str(row_metadata.get("author_type") or "").lower() == "ai"
            ):
                role = AiIntakeMessageRole.ai
                if row_metadata.get(ACCOUNT_NAME_MESSAGE_FLAG):
                    body = ACCOUNT_NAME_CONTEXT_PLACEHOLDER
            elif row_metadata.get("sent_by_person_id"):
                role = AiIntakeMessageRole.human_agent
            else:
                continue
        recent_items.append(
            AiIntakeContextMessage(
                role=role,
                body=body[: ai_intake.MAX_CONTEXT_CHARS],
            )
        )
    recent = tuple(recent_items)
    prior_classifier_failure_count = _bounded_int(
        dict(session.metadata_ or {}).get("classifier_failure_count"),
        default=0,
        minimum=0,
        maximum=10,
    )
    request = AiIntakeRequest(
        channel_type=conversation.channel_type,
        provider=session.provider,
        account_scope=session.account_scope,
        inbound_message_id=str(inbound.external_message_id or inbound.id)[:255],
        body=str(inbound.body or "")[:4000],
        conversation_id=conversation.id,
        session_id=session.id,
        policy_version_id=session.policy_version_id,
        persisted_inbound_message_id=inbound.id,
        recent_messages=recent,
        campaign_attributed=_native_campaign_attributed(metadata),
        routing_allows_ai=True,
        created_conversation=True,
        active_ai_session=True,
        has_active_assignment=False,
        awaiting_follow_up=was_awaiting_customer,
        follow_up_count=session.turn_count,
        classifier_failure_count=prior_classifier_failure_count,
    )
    outcome = ai_intake.classify_message(db, request)
    engine_enabled = _session_engine_enabled(db, session=session, version=version)
    legacy_classifier_clarification = not engine_enabled and (
        outcome.status is AiIntakeStatus.awaiting_follow_up
        or (
            outcome.status is AiIntakeStatus.classification_unavailable
            and not outcome.classifier_attempt.retries_exhausted
        )
    )
    metadata.update(ai_intake.route_metadata(outcome))
    _stage_lead_candidate_classified(
        db,
        inbound=inbound,
        conversation=conversation,
        outcome=outcome,
        metadata=metadata,
    )
    if legacy_classifier_clarification:
        metadata.setdefault("ai_intake_engine_action", "legacy_clarification")
        metadata.setdefault(
            "ai_intake_engine_reason",
            (
                "classifier_unavailable"
                if outcome.status is AiIntakeStatus.classification_unavailable
                else "legacy_classifier_clarification"
            ),
        )
    inbound.metadata_ = metadata
    conversation_metadata = dict(conversation.metadata_ or {})
    conversation_metadata["ai_intake"] = ai_intake.conversation_state(request, outcome)
    conversation.metadata_ = conversation_metadata
    session.turn_count = outcome.follow_up_count
    if outcome.classification is not None:
        session.final_intent = outcome.classification.intent.value
        session.final_category = outcome.classification.category.value
        session.final_confidence = outcome.classification.confidence
    generation = record_generation_attempt(
        db,
        session=session,
        purpose="classification",
        status=outcome.status.value,
        inbound_message_id=inbound.id,
        provider=outcome.provider,
        model=outcome.model,
        duration_ms=outcome.duration_ms,
        error_code=outcome.reason.value,
        metadata={
            "classifier_attempt_status": outcome.classifier_attempt.status.value,
            "classifier_failure_reason": (
                outcome.classifier_attempt.reason.value
                if outcome.classifier_attempt.reason is not None
                else None
            ),
            "classifier_failure_kind": (
                outcome.classifier_attempt.failure_kind.value
                if outcome.classifier_attempt.failure_kind is not None
                else None
            ),
            "classifier_retry_count": outcome.classifier_attempt.retry_count,
            "classifier_retry_limit": outcome.classifier_attempt.retry_limit,
            "classifier_retries_exhausted": (
                outcome.classifier_attempt.retries_exhausted
            ),
            "classifier_attempt_number": outcome.classifier_attempt.retry_count,
            "app_revision": get_app_revision(),
            "validation_issues": [
                issue.model_dump(mode="json")
                for issue in outcome.classifier_attempt.validation_issues
            ],
        },
    )
    session_metadata = dict(session.metadata_ or {})
    session_metadata["last_generation_attempt_id"] = str(generation.id)
    session_metadata["classifier_attempt_status"] = (
        outcome.classifier_attempt.status.value
    )
    session_metadata["classifier_failure_reason"] = (
        outcome.classifier_attempt.reason.value
        if outcome.classifier_attempt.reason is not None
        else None
    )
    session_metadata["classifier_failure_kind"] = (
        outcome.classifier_attempt.failure_kind.value
        if outcome.classifier_attempt.failure_kind is not None
        else None
    )
    session_metadata["classifier_retry_count"] = outcome.classifier_attempt.retry_count
    session_metadata["classifier_retry_limit"] = outcome.classifier_attempt.retry_limit
    session_metadata["classifier_retries_exhausted"] = (
        outcome.classifier_attempt.retries_exhausted
    )
    if outcome.classifier_attempt.status is AiClassifierAttemptStatus.accepted:
        session_metadata["classifier_failure_count"] = 0
        if prior_classifier_failure_count:
            session_metadata["classifier_recovered_after_failures"] = (
                prior_classifier_failure_count
            )
    else:
        session_metadata["classifier_failure_count"] = (
            outcome.classifier_attempt.retry_count
        )
    session.metadata_ = session_metadata
    logger.info(
        "ai intake classifier attempt recorded",
        extra={
            "event": "ai_intake_classifier_attempt_recorded",
            "conversation_id": str(conversation.id),
            "session_id": str(session.id),
            "inbound_message_id": str(inbound.id),
            "policy_version_id": (
                str(session.policy_version_id) if session.policy_version_id else None
            ),
            "provider": outcome.classifier_attempt.provider,
            "model": outcome.classifier_attempt.model,
            "classifier_attempt_status": outcome.classifier_attempt.status.value,
            "classifier_failure_reason": (
                outcome.classifier_attempt.reason.value
                if outcome.classifier_attempt.reason is not None
                else None
            ),
            "classifier_failure_kind": (
                outcome.classifier_attempt.failure_kind.value
                if outcome.classifier_attempt.failure_kind is not None
                else None
            ),
            "classifier_retry_count": outcome.classifier_attempt.retry_count,
            "classifier_retry_limit": outcome.classifier_attempt.retry_limit,
            "classifier_retries_exhausted": (
                outcome.classifier_attempt.retries_exhausted
            ),
            "classifier_attempt_number": outcome.classifier_attempt.retry_count,
            "validation_issues": [
                issue.model_dump(mode="json")
                for issue in outcome.classifier_attempt.validation_issues
            ],
            "app_revision": get_app_revision(),
        },
    )
    if (
        outcome.classifier_attempt.status is AiClassifierAttemptStatus.accepted
        and prior_classifier_failure_count
    ):
        logger.info(
            "ai intake classifier recovered",
            extra={
                "event": "ai_intake_classifier_recovered",
                "conversation_id": str(conversation.id),
                "session_id": str(session.id),
                "inbound_message_id": str(inbound.id),
                "policy_version_id": (
                    str(session.policy_version_id)
                    if session.policy_version_id
                    else None
                ),
                "provider": outcome.classifier_attempt.provider,
                "model": outcome.classifier_attempt.model,
                "recovered_after_failures": prior_classifier_failure_count,
            },
        )
    engine_forced_handoff = False
    engine_handoff_state: ai_intake_conversation_engine.ConversationalState | None = (
        None
    )
    if legacy_classifier_clarification:
        delivery_question = " ".join(
            str(
                metadata.get("ai_intake_follow_up_question")
                or (
                    outcome.classification.follow_up_question
                    if outcome.classification is not None
                    else ""
                )
            ).split()
        )
        if not delivery_question:
            delivery_question = DEFAULT_CLARIFICATION_QUESTIONS[0]
        metadata["ai_intake_follow_up_question"] = delivery_question
        inbound.metadata_ = metadata
        delivery = team_inbox_outbound.send_ai_intake_follow_up(
            db,
            conversation=conversation,
            payload=team_inbox_outbound.AiIntakeFollowUpPayload(
                question=delivery_question,
                inbound_message_id=inbound.id,
                config_id=outcome.config_id,
                follow_up_count=outcome.follow_up_count,
                session_id=session.id,
                policy_id=session.policy_id,
                policy_version_id=session.policy_version_id,
                display_name=session.display_name,
            ),
        )
        logger.info(
            "ai intake follow-up delivery resolved",
            extra={
                "event": "ai_intake_follow_up_delivery_resolved",
                "conversation_id": str(conversation.id),
                "session_id": str(session.id),
                "inbound_message_id": str(inbound.id),
                "delivery_kind": delivery.kind,
                "delivery_reason": delivery.reason,
                "outbound_message_id": delivery.message_id,
                "notification_id": str(delivery.notification_id)
                if delivery.notification_id is not None
                else None,
            },
        )
        generation.outbound_message_id = (
            UUID(delivery.message_id) if delivery.message_id else None
        )
        conversation_metadata = dict(conversation.metadata_ or {})
        intake_metadata = dict(conversation_metadata.get("ai_intake") or {})
        intake_metadata["follow_up_delivery_status"] = delivery.kind
        intake_metadata["follow_up_delivery_reason"] = delivery.reason
        conversation_metadata["ai_intake"] = intake_metadata
        conversation.metadata_ = conversation_metadata
        if delivery.kind == "queued":
            session.state = "awaiting_customer"
            record_customer_wait(
                session,
                version=version,
                inbound_message_id=inbound.id,
                reason="awaiting_customer",
            )
            transition_conversation_status(
                db,
                conversation=conversation,
                status=InboxConversationStatus.pending,
                reason=team_inbox_status.InboxStatusReason.ai_awaiting_clarification,
                source_id=f"ai-intake-awaiting-clarification:{session.id}:{inbound.id}",
            )
            mark_conversation_ai_metadata(conversation, session=session, active=True)
            mark_inbound_processed(
                session,
                inbound_message_id=inbound.id,
                generation_attempt_id=generation.id,
            )
            return True
        metadata["ai_intake_engine_action"] = "handoff"
        metadata["ai_intake_engine_reason"] = "follow_up_delivery_failed"
        metadata["ai_intake_status"] = "escalated"
        metadata["ai_intake_escalation_reason"] = "follow_up_delivery_failed"
        inbound.metadata_ = metadata
        logger.warning(
            "AI intake follow-up delivery failed; escalating",
            extra={
                "event": "ai_intake_follow_up_delivery_failed",
                "conversation_id": str(conversation.id),
                "session_id": str(session.id),
                "inbound_message_id": str(inbound.id),
                "delivery_kind": delivery.kind,
                "delivery_reason": delivery.reason,
            },
        )
        engine_forced_handoff = True
        engine_handoff_state = ai_intake_conversation_engine.ConversationalState.load(
            conversation=conversation,
            session=session,
        )
        engine_handoff_state.escalation_reason = "follow_up_delivery_failed"
        engine_handoff_state.handoff_status = "requested"
        if outcome.classification is not None:
            engine_handoff_state.current_intent = outcome.classification.intent.value
            engine_handoff_state.category = outcome.classification.category.value
            engine_handoff_state.confidence = outcome.classification.confidence
        ai_intake_conversation_engine.persist_state(session, engine_handoff_state)

    if engine_enabled and not engine_forced_handoff:
        engine_name = "composable_v1"
        account_linker = _conversation_link_owner(
            db, session=session, conversation=conversation
        )
        if ai_intake_graph.langgraph_engine_enabled(version):
            requested_engine_name = ai_intake_graph.LANGGRAPH_ENGINE_MODE
            try:
                decision = ai_intake_graph.run_ai_intake_graph(
                    db,
                    conversation=conversation,
                    session=session,
                    version=version,
                    latest_body=str(inbound.body or ""),
                    classification=outcome.classification,
                    classifier_attempt=outcome.classifier_attempt,
                    recent_messages=recent,
                    account_linker=account_linker,
                    confirmation_reply_eligible=confirmation_reply_eligible,
                )
                engine_name = ai_intake_graph.LANGGRAPH_ENGINE_MODE
            except ai_intake_graph.LangGraphUnavailableError as exc:
                logger.warning(
                    "ai_intake_langgraph_unavailable_falling_back",
                    extra={
                        "event": "ai_intake_langgraph_unavailable_falling_back",
                        "conversation_id": str(conversation.id),
                        "session_id": str(session.id),
                        "policy_version_id": str(version.id)
                        if version is not None
                        else None,
                        "requested_engine": requested_engine_name,
                        "fallback_engine": "composable_v1",
                        "error_type": type(exc).__name__,
                    },
                )
                decision = ai_intake_conversation_engine.run_conversational_turn(
                    db,
                    conversation=conversation,
                    session=session,
                    version=version,
                    latest_body=str(inbound.body or ""),
                    classification=outcome.classification,
                    classifier_attempt=outcome.classifier_attempt,
                    account_linker=account_linker,
                    confirmation_reply_eligible=confirmation_reply_eligible,
                )
                engine_name = "composable_v1_fallback"
        else:
            requested_engine_name = "composable_v1"
            decision = ai_intake_conversation_engine.run_conversational_turn(
                db,
                conversation=conversation,
                session=session,
                version=version,
                latest_body=str(inbound.body or ""),
                classification=outcome.classification,
                classifier_attempt=outcome.classifier_attempt,
                account_linker=account_linker,
                confirmation_reply_eligible=confirmation_reply_eligible,
            )
        ai_intake_conversation_engine.persist_state(session, decision.state)
        metadata["ai_intake_engine_requested"] = requested_engine_name
        metadata["ai_intake_engine"] = engine_name
        metadata["ai_intake_engine_action"] = decision.action
        metadata["ai_intake_selected_action"] = (
            decision.metadata.get("next_action") or decision.action
        )
        metadata["ai_intake_engine_reason"] = decision.metadata.get("reason")
        metadata["ai_intake_classifier_attempt_status"] = (
            outcome.classifier_attempt.status.value
        )
        metadata["ai_intake_classifier_failure_reason"] = (
            outcome.classifier_attempt.reason.value
            if outcome.classifier_attempt.reason is not None
            else None
        )
        metadata["ai_intake_classifier_failure_kind"] = (
            outcome.classifier_attempt.failure_kind.value
            if outcome.classifier_attempt.failure_kind is not None
            else None
        )
        metadata["ai_intake_classifier_retry_count"] = (
            outcome.classifier_attempt.retry_count
        )
        metadata["ai_intake_classifier_retry_limit"] = (
            outcome.classifier_attempt.retry_limit
        )
        raw_node_trace = decision.metadata.get("node_trace")
        node_trace = (
            [str(item) for item in raw_node_trace if str(item)][-40:]
            if isinstance(raw_node_trace, list | tuple)
            else []
        )
        metadata["ai_intake_graph_node_trace"] = node_trace
        metadata["ai_intake_graph_transition_trace"] = [
            f"{source}->{target}"
            for source, target in zip(node_trace, node_trace[1:], strict=False)
        ]
        metadata["ai_intake_question_key"] = decision.metadata.get("question_key")
        metadata["ai_intake_answer_status"] = decision.metadata.get("answer_status")
        metadata["ai_intake_affect"] = {
            "frustration_level": decision.state.frustration_level.value,
            "agitation_level": decision.state.agitation_level.value,
            "repeated_complaint": decision.state.repeated_complaint,
            "repeated_failed_steps": decision.state.repeated_failed_steps,
            "prior_failed_interaction": decision.state.prior_failed_interaction,
            "sources": list(decision.state.affect_sources),
        }
        metadata["ai_intake_acknowledgement_required"] = (
            decision.state.acknowledgement_required
        )
        metadata["ai_intake_issue_acknowledged"] = decision.state.issue_acknowledged
        metadata["ai_intake_frustration_acknowledged"] = (
            decision.state.frustration_acknowledged
        )
        metadata["ai_intake_candidate_question_keys"] = list(
            decision.state.candidate_question_keys
        )
        metadata["ai_intake_effective_question_order"] = list(
            decision.state.effective_question_order
        )
        metadata["ai_intake_question_priority"] = decision.metadata.get(
            "question_priority"
        )
        metadata["ai_intake_priority_source"] = decision.metadata.get("priority_source")
        metadata["ai_intake_tool_results"] = [
            {
                "tool": item.get("tool"),
                "status": item.get("status"),
                "latency_ms": item.get("latency_ms"),
            }
            for item in decision.state.tool_executions[-6:]
        ]
        # Keep the evidence that staged Sales capture stable for repair and
        # resolution checks. Engine state separately records later routing intent.
        sales_candidate_staged = bool(
            metadata.get("ai_lead_candidate_event_id")
            or metadata.get("ai_sales_candidate_review_reason")
        )
        if decision.state.current_intent and not sales_candidate_staged:
            metadata["ai_intent"] = decision.state.current_intent
        if decision.state.category and not sales_candidate_staged:
            metadata["ai_category"] = decision.state.category
        if decision.state.confidence is not None and not sales_candidate_staged:
            metadata["ai_confidence"] = decision.state.confidence
        if decision.state.destination_team_id:
            metadata["ai_department_team_id"] = decision.state.destination_team_id
        inbound.metadata_ = metadata
        conversation_metadata = dict(conversation.metadata_ or {})
        intake_metadata = dict(conversation_metadata.get("ai_intake") or {})
        intake_metadata.update(
            {
                "engine": engine_name,
                "engine_mode": engine_name,
                "requested_engine": requested_engine_name,
                "engine_action": decision.action,
                "selected_action": (
                    decision.metadata.get("next_action") or decision.action
                ),
                "engine_reason": decision.metadata.get("reason"),
                "classifier_attempt_status": outcome.classifier_attempt.status.value,
                "classifier_failure_reason": (
                    outcome.classifier_attempt.reason.value
                    if outcome.classifier_attempt.reason is not None
                    else None
                ),
                "classifier_failure_kind": (
                    outcome.classifier_attempt.failure_kind.value
                    if outcome.classifier_attempt.failure_kind is not None
                    else None
                ),
                "classifier_retry_count": outcome.classifier_attempt.retry_count,
                "classifier_retry_limit": outcome.classifier_attempt.retry_limit,
                "classifier_retries_exhausted": (
                    outcome.classifier_attempt.retries_exhausted
                ),
                "human_requested": decision.state.human_requested,
                "current_intent": decision.state.current_intent,
                "previous_intent": decision.state.previous_intent,
                "category": decision.state.category,
                "subscriber_id": decision.state.subscriber_id,
                "missing_facts": decision.state.missing_facts,
                "affect": metadata["ai_intake_affect"],
                "acknowledgement_required": (decision.state.acknowledgement_required),
                "issue_acknowledged": decision.state.issue_acknowledged,
                "frustration_acknowledged": (decision.state.frustration_acknowledged),
                "candidate_question_keys": list(decision.state.candidate_question_keys),
                "effective_question_order": list(
                    decision.state.effective_question_order
                ),
                "selected_question_key": decision.state.selected_question_key,
                "selected_question_priority": (
                    decision.state.selected_question_priority
                ),
                "priority_source": decision.state.selected_priority_source,
                "escalation_reason": decision.state.escalation_reason,
                "identity_status": (
                    decision.state.identity_outcome or decision.state.identity_stage
                ),
                "claimed_account": _reviewable_claimed_account(decision.state),
            }
        )
        conversation_metadata["ai_intake"] = intake_metadata
        conversation.metadata_ = conversation_metadata
        logger.info(
            "ai intake conversation decision selected",
            extra={
                "event": "ai_intake_conversation_decision_selected",
                "conversation_id": str(conversation.id),
                "session_id": str(session.id),
                "inbound_message_id": str(inbound.id),
                "policy_version_id": (
                    str(session.policy_version_id)
                    if session.policy_version_id
                    else None
                ),
                "requested_engine": requested_engine_name,
                "actual_engine": engine_name,
                "selected_action": (
                    decision.metadata.get("next_action") or decision.action
                ),
                "delivery_action": decision.action,
                "reason": decision.metadata.get("reason"),
                "identity_stage": decision.state.identity_stage,
                "identity_outcome": decision.state.identity_outcome,
                "sender_kind": decision.state.sender_kind,
                "portal_guide_given": bool(decision.metadata.get("portal_guide")),
                "connection_diagnosis_count": len(
                    _composition_connection_diagnosis(
                        decision.state, now=datetime.now(UTC)
                    )
                ),
                "classifier_attempt_status": outcome.classifier_attempt.status.value,
                "classifier_failure_reason": (
                    outcome.classifier_attempt.reason.value
                    if outcome.classifier_attempt.reason is not None
                    else None
                ),
                "classifier_failure_kind": (
                    outcome.classifier_attempt.failure_kind.value
                    if outcome.classifier_attempt.failure_kind is not None
                    else None
                ),
                "classifier_retry_count": outcome.classifier_attempt.retry_count,
                "classifier_retry_limit": outcome.classifier_attempt.retry_limit,
                "classifier_retries_exhausted": (
                    outcome.classifier_attempt.retries_exhausted
                ),
            },
        )
        composition_attempt: AiIntakeGenerationAttempt | None = None
        composition = None
        verbatim_purpose = decision.metadata.get("verbatim_reply_purpose")
        if (
            decision.action in {"respond", "handoff", "resolved"}
            and decision.response_text
            and not verbatim_purpose
        ):
            composition_request = _composition_request(
                version=version,
                inbound=inbound,
                recent=recent,
                decision=decision,
            )
            composition = ai_intake.compose_customer_response(
                db,
                request=composition_request,
                fallback_text=decision.response_text,
                fallback_source=str(
                    decision.metadata.get("response_source") or "template"
                ),
            )
            decision = ai_intake_conversation_engine.ConversationEngineDecision(
                action=decision.action,
                state=decision.state,
                response_text=composition.response_text,
                handoff_summary=decision.handoff_summary,
                metadata={
                    **decision.metadata,
                    "response_source": composition.response_source,
                    "composition_template_version": (
                        ai_intake.RESPONSE_COMPOSITION_VERSION
                    ),
                    "composition_safety_reason": composition.safety_reason,
                },
            )
            if composition.acknowledges_issue:
                decision.state.acknowledged_issue_key = (
                    decision.state.category or decision.state.current_intent
                )
                decision.state.issue_acknowledged = True
                decision.state.issue_acknowledgement_required = False
            if composition.acknowledges_frustration:
                decision.state.frustration_acknowledged = True
                decision.state.acknowledgement_required = False
            decision.state.response_validator_result = (
                "accepted" if composition.response_source == "model" else "rejected"
            )
            decision.state.response_validator_reason = composition.safety_reason
            decision.state.last_response_source = composition.response_source
            ai_intake_conversation_engine.persist_state(session, decision.state)
            composition_attempt = record_generation_attempt(
                db,
                session=session,
                purpose="response_composition",
                status=(
                    "generated"
                    if composition.response_source == "model"
                    else "safe_fallback"
                ),
                inbound_message_id=inbound.id,
                provider=composition.provider,
                model=composition.model,
                duration_ms=composition.duration_ms,
                error_code=composition.safety_reason,
                metadata={
                    "endpoint": composition.endpoint,
                    "fallback_used": composition.fallback_used,
                    "response_source": composition.response_source,
                    "template_version": ai_intake.RESPONSE_COMPOSITION_VERSION,
                    "question_key": decision.metadata.get("question_key"),
                    "candidate_question_keys": list(
                        decision.state.candidate_question_keys
                    ),
                    "effective_question_order": list(
                        decision.state.effective_question_order
                    ),
                    "question_priority": decision.metadata.get("question_priority"),
                    "priority_source": decision.metadata.get("priority_source"),
                    "acknowledgement_required": (
                        bool(decision.metadata.get("acknowledgement_required"))
                    ),
                    "issue_acknowledgement_required": (
                        composition_request.issue_acknowledgement_required
                    ),
                    "issue_acknowledged": decision.state.issue_acknowledged,
                    "frustration_acknowledged": (
                        decision.state.frustration_acknowledged
                    ),
                    "tokens_in": composition.tokens_in,
                    "tokens_out": composition.tokens_out,
                    "app_revision": get_app_revision(),
                },
            )
            logger.info(
                "ai intake response composition resolved",
                extra={
                    "event": "ai_intake_response_composition_resolved",
                    "conversation_id": str(conversation.id),
                    "session_id": str(session.id),
                    "inbound_message_id": str(inbound.id),
                    "policy_version_id": (
                        str(session.policy_version_id)
                        if session.policy_version_id
                        else None
                    ),
                    "provider": composition.provider,
                    "model": composition.model,
                    "response_source": composition.response_source,
                    "validator_result": decision.state.response_validator_result,
                    "validator_reason": decision.state.response_validator_reason,
                    "selected_action": (
                        decision.metadata.get("next_action") or decision.action
                    ),
                    "acknowledgement_required": (
                        bool(decision.metadata.get("acknowledgement_required"))
                    ),
                    "issue_acknowledgement_required": (
                        composition_request.issue_acknowledgement_required
                    ),
                    "selected_question_key": decision.metadata.get("question_key"),
                },
            )
            metadata["ai_intake_response_source"] = composition.response_source
            metadata["ai_intake_validator_result"] = (
                decision.state.response_validator_result
            )
            metadata["ai_intake_validator_reason"] = composition.safety_reason
            metadata["ai_intake_question_key"] = decision.metadata.get("question_key")
            metadata["ai_intake_issue_acknowledged"] = decision.state.issue_acknowledged
            metadata["ai_intake_frustration_acknowledged"] = (
                decision.state.frustration_acknowledged
            )
            metadata["ai_intake_composition_template_version"] = (
                ai_intake.RESPONSE_COMPOSITION_VERSION
            )
            metadata["ai_intake_turn_latency_ms"] = max(
                0, int((time.perf_counter() - turn_started) * 1000)
            )
            inbound.metadata_ = metadata
            intake_metadata.update(
                {
                    "issue_acknowledged": decision.state.issue_acknowledged,
                    "frustration_acknowledged": (
                        decision.state.frustration_acknowledged
                    ),
                    "response_source": composition.response_source,
                    "validator_result": decision.state.response_validator_result,
                    "validator_reason": decision.state.response_validator_reason,
                }
            )
            conversation_metadata["ai_intake"] = intake_metadata
            conversation.metadata_ = conversation_metadata
        if decision.action == "respond":
            response_metadata = ai_message_metadata(
                session=session,
                version=version,
                purpose="conversation",
                provider=composition.provider if composition is not None else None,
                model=composition.model if composition is not None else None,
            )
            response_metadata.update(
                {
                    "ai_response_source": (
                        composition.response_source
                        if composition is not None
                        else decision.metadata.get("response_source")
                    ),
                    "ai_question_key": decision.metadata.get("question_key"),
                    "ai_answer_status": decision.metadata.get("answer_status"),
                    "ai_acknowledgement_required": (
                        bool(decision.metadata.get("acknowledgement_required"))
                    ),
                    "ai_validator_result": decision.state.response_validator_result,
                    "ai_validator_reason": decision.state.response_validator_reason,
                    "ai_composition_template_version": (
                        ai_intake.RESPONSE_COMPOSITION_VERSION
                    ),
                }
            )
            if verbatim_purpose == (
                ai_intake_conversation_engine.ACCOUNT_NAME_CONFIRMATION_PURPOSE
            ):
                response_metadata[ACCOUNT_NAME_MESSAGE_FLAG] = True
                response_metadata[ACCOUNT_CONFIRMATION_CLAIM_KEY] = (
                    decision.state.claimed_account.get("claim_id")
                )
                response_metadata["ai_response_source"] = "template"
            delivery = team_inbox_outbound.send_ai_intake_message(
                db,
                conversation=conversation,
                body_text=decision.response_text or "",
                metadata=response_metadata,
                dedupe_key=f"ai-intake-conversation:{session.id}:{inbound.id}",
            )
            generation.outbound_message_id = (
                UUID(delivery.message_id) if delivery.message_id else None
            )
            if composition_attempt is not None and delivery.message_id:
                composition_attempt.outbound_message_id = UUID(delivery.message_id)
            logger.info(
                "ai intake response delivery resolved",
                extra={
                    "event": "ai_intake_response_delivery_resolved",
                    "conversation_id": str(conversation.id),
                    "session_id": str(session.id),
                    "inbound_message_id": str(inbound.id),
                    "delivery_kind": delivery.kind,
                    "delivery_reason": delivery.reason,
                    "outbound_message_id": delivery.message_id,
                },
            )
            conversation_metadata = dict(conversation.metadata_ or {})
            intake_metadata = dict(conversation_metadata.get("ai_intake") or {})
            intake_metadata["response_delivery_status"] = delivery.kind
            intake_metadata["response_delivery_reason"] = delivery.reason
            conversation_metadata["ai_intake"] = intake_metadata
            conversation.metadata_ = conversation_metadata
            if delivery.kind == "queued":
                if response_metadata.get(ACCOUNT_NAME_MESSAGE_FLAG):
                    session.metadata_ = {
                        **(session.metadata_ or {}),
                        ACCOUNT_CONFIRMATION_PROMPT_KEY: delivery.message_id,
                    }
                session.state = "awaiting_customer"
                record_customer_wait(
                    session,
                    version=version,
                    inbound_message_id=inbound.id,
                    reason="conversation_response",
                )
                transition_conversation_status(
                    db,
                    conversation=conversation,
                    status=InboxConversationStatus.pending,
                    reason=team_inbox_status.InboxStatusReason.ai_awaiting_clarification,
                    source_id=f"ai-intake-conversation:{session.id}:{inbound.id}",
                )
                mark_conversation_ai_metadata(
                    conversation, session=session, active=True
                )
                if decision.metadata.get("reason") == "classifier_unavailable":
                    logger.info(
                        "ai intake classifier clarification awaiting customer",
                        extra={
                            "event": (
                                "ai_intake_classifier_clarification_awaiting_customer"
                            ),
                            "conversation_id": str(conversation.id),
                            "session_id": str(session.id),
                            "inbound_message_id": str(inbound.id),
                            "policy_version_id": (
                                str(session.policy_version_id)
                                if session.policy_version_id
                                else None
                            ),
                            "requested_engine": requested_engine_name,
                            "actual_engine": engine_name,
                            "selected_action": "ask_question",
                            "reason": "classifier_unavailable",
                            "classifier_failure_reason": (
                                outcome.classifier_attempt.reason.value
                                if outcome.classifier_attempt.reason is not None
                                else None
                            ),
                            "classifier_failure_kind": (
                                outcome.classifier_attempt.failure_kind.value
                                if outcome.classifier_attempt.failure_kind is not None
                                else None
                            ),
                            "classifier_retry_count": (
                                outcome.classifier_attempt.retry_count
                            ),
                            "classifier_retry_limit": (
                                outcome.classifier_attempt.retry_limit
                            ),
                            "session_state": "awaiting_customer",
                        },
                    )
                mark_inbound_processed(
                    session,
                    inbound_message_id=inbound.id,
                    generation_attempt_id=generation.id,
                )
                return True
            metadata["ai_intake_engine_action"] = "handoff"
            metadata["ai_intake_engine_reason"] = "response_delivery_failed"
            metadata["ai_intake_status"] = "escalated"
            metadata["ai_intake_escalation_reason"] = "response_delivery_failed"
            inbound.metadata_ = metadata
            logger.warning(
                "AI intake response delivery failed; escalating",
                extra={
                    "event": "ai_intake_response_delivery_failed",
                    "conversation_id": str(conversation.id),
                    "session_id": str(session.id),
                    "inbound_message_id": str(inbound.id),
                    "delivery_kind": delivery.kind,
                    "delivery_reason": delivery.reason,
                },
            )
            engine_forced_handoff = True
            engine_handoff_state = decision.state
            engine_handoff_state.escalation_reason = "response_delivery_failed"
            engine_handoff_state.handoff_status = "requested"
        identity_readiness = (
            team_inbox_customer_completion.resolution_readiness(db, conversation)
            if decision.action == "resolved"
            and decision.state.current_intent in LEAD_IDENTITY_REQUIRED_INTENTS
            else None
        )
        lead_identity_required = (
            identity_readiness is not None
            and identity_readiness.classification
            is not team_inbox_customer_completion.InboxIdentityClassification.lead
        )
        if lead_identity_required:
            metadata["ai_intake_engine_action"] = "handoff"
            metadata["ai_intake_engine_reason"] = "lead_identity_required"
            metadata["ai_intake_status"] = "escalated"
            metadata["ai_intake_escalation_reason"] = "lead_identity_required"
            inbound.metadata_ = metadata
            engine_forced_handoff = True
            engine_handoff_state = decision.state
            engine_handoff_state.escalation_reason = "lead_identity_required"
            engine_handoff_state.handoff_status = "requested"
        elif decision.action == "resolved":
            resolution_metadata = ai_message_metadata(
                session=session,
                version=version,
                purpose="resolution",
                provider=composition.provider if composition is not None else None,
                model=composition.model if composition is not None else None,
            )
            resolution_metadata["ai_response_source"] = (
                composition.response_source
                if composition is not None
                else decision.metadata.get("response_source")
            )
            resolution_metadata["ai_composition_template_version"] = (
                ai_intake.RESPONSE_COMPOSITION_VERSION
            )
            delivery = team_inbox_outbound.send_ai_intake_message(
                db,
                conversation=conversation,
                body_text=decision.response_text or "",
                metadata=resolution_metadata,
                dedupe_key=f"ai-intake-resolution:{session.id}:{inbound.id}",
            )
            if delivery.kind != "queued":
                engine_forced_handoff = True
                engine_handoff_state = decision.state
                engine_handoff_state.escalation_reason = "resolution_delivery_failed"
                engine_handoff_state.handoff_status = "requested"
            else:
                outbound_id = UUID(delivery.message_id) if delivery.message_id else None
                generation.outbound_message_id = outbound_id
                if composition_attempt is not None:
                    composition_attempt.outbound_message_id = outbound_id
                session_metadata = dict(session.metadata_ or {})
                session_metadata.update(
                    {
                        "resolution_reason": decision.metadata.get("reason"),
                        "resolved_inbound_message_id": str(inbound.id),
                    }
                )
                session.metadata_ = session_metadata
                complete_session(session, state="resolved")
                transition_conversation_status(
                    db,
                    conversation=conversation,
                    status=InboxConversationStatus.resolved,
                    reason=team_inbox_status.InboxStatusReason.ai_intake_resolved,
                    source_id=f"ai-intake-resolved:{session.id}:{inbound.id}",
                )
                mark_conversation_ai_metadata(
                    conversation, session=session, active=False
                )
                mark_inbound_processed(
                    session,
                    inbound_message_id=inbound.id,
                    generation_attempt_id=(
                        composition_attempt.id
                        if composition_attempt is not None
                        else generation.id
                    ),
                )
                return True
        if decision.action == "handoff":
            metadata["ai_intake_status"] = "classified"
            inbound.metadata_ = metadata
            if decision.response_text:
                handoff_metadata = ai_message_metadata(
                    session=session,
                    version=version,
                    purpose="handoff",
                    provider=(
                        composition.provider if composition is not None else None
                    ),
                    model=composition.model if composition is not None else None,
                )
                handoff_metadata.update(
                    {
                        "ai_response_source": (
                            composition.response_source
                            if composition is not None
                            else decision.metadata.get("response_source")
                        ),
                        "ai_composition_template_version": (
                            ai_intake.RESPONSE_COMPOSITION_VERSION
                        ),
                    }
                )
                team_inbox_outbound.send_ai_intake_message(
                    db,
                    conversation=conversation,
                    body_text=decision.response_text,
                    metadata=handoff_metadata,
                    dedupe_key=f"ai-intake-handoff-message:{session.id}:{inbound.id}",
                )
            engine_forced_handoff = True
            engine_handoff_state = decision.state
        elif not engine_forced_handoff:
            metadata["ai_intake_engine_action"] = "handoff"
            metadata["ai_intake_engine_reason"] = "unsupported_engine_action"
            inbound.metadata_ = metadata
            decision.state.escalation_reason = "unsupported_engine_action"
            decision.state.handoff_status = "requested"
            engine_forced_handoff = True
            engine_handoff_state = decision.state
    follow_up_question = (
        outcome.classification.follow_up_question
        if outcome.classification is not None
        else None
    )
    if outcome.classification is not None and outcome.classification.requires_follow_up:
        follow_up_question = " ".join(str(follow_up_question or "").split())
        if not follow_up_question:
            follow_up_question = DEFAULT_CLARIFICATION_QUESTIONS[0]
        metadata["ai_intake_follow_up_question"] = follow_up_question
        inbound.metadata_ = metadata
    should_deliver_follow_up = not engine_forced_handoff and (
        outcome.status is AiIntakeStatus.awaiting_follow_up
        or (
            outcome.status is AiIntakeStatus.classification_unavailable
            and not outcome.classifier_attempt.retries_exhausted
        )
    )
    if should_deliver_follow_up:
        delivery_question = " ".join(
            str(
                metadata.get("ai_intake_follow_up_question") or follow_up_question or ""
            ).split()
        )
        if not delivery_question:
            delivery_question = DEFAULT_CLARIFICATION_QUESTIONS[0]
        metadata.setdefault("ai_intake_engine_action", "legacy_clarification")
        metadata.setdefault(
            "ai_intake_engine_reason", "legacy_classifier_clarification"
        )
        inbound.metadata_ = metadata
        delivery = team_inbox_outbound.send_ai_intake_follow_up(
            db,
            conversation=conversation,
            payload=team_inbox_outbound.AiIntakeFollowUpPayload(
                question=delivery_question,
                inbound_message_id=inbound.id,
                config_id=outcome.config_id,
                follow_up_count=outcome.follow_up_count,
                session_id=session.id,
                policy_id=session.policy_id,
                policy_version_id=session.policy_version_id,
                display_name=session.display_name,
            ),
        )
        logger.info(
            "ai intake follow-up delivery resolved",
            extra={
                "event": "ai_intake_follow_up_delivery_resolved",
                "conversation_id": str(conversation.id),
                "session_id": str(session.id),
                "inbound_message_id": str(inbound.id),
                "delivery_kind": delivery.kind,
                "delivery_reason": delivery.reason,
                "outbound_message_id": delivery.message_id,
                "notification_id": str(delivery.notification_id)
                if delivery.notification_id is not None
                else None,
            },
        )
        generation.outbound_message_id = (
            UUID(delivery.message_id) if delivery.message_id else None
        )
        conversation_metadata = dict(conversation.metadata_ or {})
        intake_metadata = dict(conversation_metadata.get("ai_intake") or {})
        intake_metadata["follow_up_delivery_status"] = delivery.kind
        intake_metadata["follow_up_delivery_reason"] = delivery.reason
        conversation_metadata["ai_intake"] = intake_metadata
        conversation.metadata_ = conversation_metadata
        if delivery.kind == "queued":
            session.state = "awaiting_customer"
            record_customer_wait(
                session,
                version=version,
                inbound_message_id=inbound.id,
                reason="awaiting_customer",
            )
            transition_conversation_status(
                db,
                conversation=conversation,
                status=InboxConversationStatus.pending,
                reason=team_inbox_status.InboxStatusReason.ai_awaiting_clarification,
                source_id=f"ai-intake-awaiting-clarification:{session.id}:{inbound.id}",
            )
            mark_conversation_ai_metadata(conversation, session=session, active=True)
            mark_inbound_processed(
                session,
                inbound_message_id=inbound.id,
                generation_attempt_id=generation.id,
            )
            return True
        metadata["ai_intake_engine_action"] = "handoff"
        metadata["ai_intake_engine_reason"] = "follow_up_delivery_failed"
        metadata["ai_intake_status"] = "escalated"
        metadata["ai_intake_escalation_reason"] = "follow_up_delivery_failed"
        inbound.metadata_ = metadata
        logger.warning(
            "AI intake follow-up delivery failed; escalating",
            extra={
                "event": "ai_intake_follow_up_delivery_failed",
                "conversation_id": str(conversation.id),
                "session_id": str(session.id),
                "inbound_message_id": str(inbound.id),
                "delivery_kind": delivery.kind,
                "delivery_reason": delivery.reason,
            },
        )
        engine_forced_handoff = True
        engine_handoff_state = ai_intake_conversation_engine.ConversationalState.load(
            conversation=conversation,
            session=session,
        )
        engine_handoff_state.escalation_reason = "follow_up_delivery_failed"
        engine_handoff_state.handoff_status = "requested"
        if outcome.classification is not None:
            engine_handoff_state.current_intent = outcome.classification.intent.value
            engine_handoff_state.category = outcome.classification.category.value
            engine_handoff_state.confidence = outcome.classification.confidence
        ai_intake_conversation_engine.persist_state(session, engine_handoff_state)
    if has_human_takeover(db, conversation):
        logger.info(
            "ai intake stopped by human takeover",
            extra={
                "event": "ai_intake_human_takeover_detected",
                "conversation_id": str(conversation.id),
                "session_id": str(session.id),
                "inbound_message_id": str(inbound.id),
            },
        )
        complete_session(session, state="stopped_human_takeover")
        mark_conversation_ai_metadata(conversation, session=session, active=False)
        return True
    routing_state = ai_intake_conversation_engine.ConversationalState.load(
        conversation=conversation, session=session
    )
    ai_intake_conversation_engine.refresh_linked_account(
        routing_state, conversation, db
    )
    status_routed = ai_intake_conversation_engine.account_status_requires_billing(
        routing_state
    )
    if status_routed:
        # The account's status, not the classifier, decides the destination:
        # confidence and the suggested department are ignored, and the
        # routing owner applies an explicit billing route or fallback team.
        routing = team_inbox_routing.resolve_account_status_routing_decision(
            db,
            channel_type=conversation.channel_type,
            provider=session.provider,
            account_scope=session.account_scope,
            fallback_service_team_id=session.fallback_team_id,
            intent_key=ACCOUNT_STATUS_ROUTING_INTENT,
        )
    else:
        routing = team_inbox_routing.resolve_channel_routing_decision(
            db,
            channel_type=conversation.channel_type,
            provider=session.provider,
            account_scope=session.account_scope,
            fallback_service_team_id=session.fallback_team_id,
            metadata=metadata,
        )
    inbound_metadata = dict(inbound.metadata_ or {})
    inbound_metadata["routing"] = {
        "primary_service_team_id": routing.primary_service_team_id,
        "channel_service_team_id": routing.channel_service_team_id,
        "ai_service_team_id": routing.ai_service_team_id,
        "channel_route_id": routing.channel_route_id,
        "ai_route_id": routing.ai_route_id,
        "ai_routing_allowed": routing.ai_routing_allowed,
        "ai_intent_key": routing.ai_intent_key,
        "ai_confidence": routing.ai_confidence,
        "reason": routing.reason,
        "account_status_routed": status_routed,
    }
    inbound.metadata_ = inbound_metadata
    conversation_metadata = dict(conversation.metadata_ or {})
    intake_metadata = dict(conversation_metadata.get("ai_intake") or {})
    intake_metadata["destination_team_id"] = routing.primary_service_team_id
    intake_metadata["routing_reason"] = routing.reason
    conversation_metadata["ai_intake"] = intake_metadata
    conversation.metadata_ = conversation_metadata
    destination_team_name = None
    if routing.primary_service_team_id:
        destination_team = db.get(
            ServiceTeam,
            UUID(str(routing.primary_service_team_id)),
        )
        destination_team_name = (
            destination_team.name if destination_team is not None else None
        )
    if engine_handoff_state is not None:
        engine_handoff_state.destination_team_id = routing.primary_service_team_id
        ai_intake_conversation_engine.persist_state(session, engine_handoff_state)
        note_key = f"handoff_note_created:{inbound.id}"
        latest_session_metadata = dict(session.metadata_ or {})
        if not latest_session_metadata.get(note_key):
            note = team_inbox_operations.create_internal_note(
                db,
                conversation=conversation,
                body=ai_intake_conversation_engine.render_handoff_summary(
                    engine_handoff_state,
                    version=version,
                    channel=conversation.channel_type,
                    destination_team_name=destination_team_name,
                ),
                actor_person_id=None,
                metadata={
                    "source": "ai_intake_handoff",
                    "ai_intake_session_id": str(session.id),
                    "ai_intake_policy_version_id": str(version.id)
                    if version is not None
                    else None,
                    "destination_team_id": routing.primary_service_team_id,
                    "routing_reason": routing.reason,
                },
            )
            latest_session_metadata[note_key] = str(note.id)
            session.metadata_ = latest_session_metadata
    if routing.primary_service_team_id:
        team_inbox_routing.apply_email_routing_plan(
            db,
            conversation=conversation,
            plan=team_inbox_routing.EmailTeamRoutingPlan(
                primary_service_team_id=routing.primary_service_team_id,
                participant_service_team_ids=[routing.primary_service_team_id],
                matches=[],
                unmatched_recipients=[],
            ),
        )
        mark_handoff_requested(
            session, destination_team_id=routing.primary_service_team_id
        )
        transition_conversation_status(
            db,
            conversation=conversation,
            status=InboxConversationStatus.open,
            reason=team_inbox_status.InboxStatusReason.ai_handoff_accepted,
            source_id=f"ai-intake-handoff:{session.id}",
        )
        assignment = team_inbox_assignment.assign_conversation_to_available_agent(
            db,
            conversation=conversation,
            service_team_id=routing.primary_service_team_id,
            reason="AI intake handoff",
            source="routing_rule",
            provenance=(
                team_inbox_assignment.InboxAssignmentProvenance.ai_intake_handoff
            ),
        )
        if assignment.kind == "assigned" or not cleanup_open:
            complete_session(session)
            mark_conversation_ai_metadata(conversation, session=session, active=False)
        else:
            mark_conversation_ai_metadata(conversation, session=session, active=True)
    else:
        session.state = "fallback_escalated"
        complete_session(session, state="fallback_escalated")
        mark_conversation_ai_metadata(conversation, session=session, active=False)
    mark_inbound_processed(
        session,
        inbound_message_id=inbound.id,
        generation_attempt_id=generation.id,
    )
    return True


def _data_cleanup_policy(version: AiIntakePolicyVersion | None) -> dict[str, object]:
    raw = dict(version.data_cleanup_policy or {}) if version is not None else {}
    templates = raw.get("templates")
    if not isinstance(templates, dict):
        templates = {}
    return {
        **raw,
        "templates": {
            **DEFAULT_DATA_CLEANUP_TEMPLATES,
            **{
                str(key): str(value)
                for key, value in templates.items()
                if key in DEFAULT_DATA_CLEANUP_TEMPLATES and str(value).strip()
            },
        },
        "gender_choices": raw.get("gender_choices") or DEFAULT_GENDER_CHOICES,
        "dob_formats": raw.get("dob_formats") or ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"),
        "max_attempts": min(max(int(raw.get("max_attempts") or 2), 1), 2),
        "production_collection_enabled": bool(raw.get("production_collection_enabled")),
    }


def _cleanup_gender_choices(policy: Mapping[str, object]) -> Mapping[str, str]:
    value = policy.get("gender_choices")
    if not isinstance(value, Mapping):
        return DEFAULT_GENDER_CHOICES
    return {str(key): str(mapped) for key, mapped in value.items()}


def _cleanup_dob_formats(policy: Mapping[str, object]) -> tuple[str, ...]:
    value = policy.get("dob_formats")
    if isinstance(value, (list, tuple)):
        return tuple(str(item) for item in value)
    return ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y")


def _cleanup_max_attempts(policy: Mapping[str, object]) -> int:
    value = policy.get("max_attempts")
    try:
        raw = int(value) if isinstance(value, (str, int, float)) else 2
        return min(max(raw, 1), 2)
    except (TypeError, ValueError):
        return 2


def _cleanup_attempt_count(state: Mapping[str, object]) -> int:
    value = state.get("attempts")
    try:
        return int(value) if isinstance(value, (str, int, float)) else 0
    except (TypeError, ValueError):
        return 0


def _format_cleanup_fields(fields: tuple[str, ...]) -> str:
    labels = {
        "gender": "gender",
        "date_of_birth": "date of birth",
    }
    return " and ".join(labels.get(field, field) for field in fields)


def _cleanup_state(session: AiIntakeSession) -> dict[str, object]:
    metadata = dict(session.metadata_ or {})
    state = metadata.get("data_cleanup")
    return dict(state) if isinstance(state, dict) else {}


def _store_cleanup_state(session: AiIntakeSession, state: Mapping[str, object]) -> None:
    metadata = dict(session.metadata_ or {})
    metadata["data_cleanup"] = dict(state)
    session.metadata_ = metadata


def _send_cleanup_message(
    db: Session,
    *,
    session: AiIntakeSession,
    version: AiIntakePolicyVersion | None,
    conversation: InboxConversation,
    body: str,
    purpose: str,
    dedupe_suffix: str,
) -> None:
    from app.services import team_inbox_outbound

    team_inbox_outbound.send_ai_intake_message(
        db,
        conversation=conversation,
        body_text=body,
        metadata=ai_message_metadata(
            session=session,
            version=version,
            purpose=purpose,
        ),
        dedupe_key=f"ai-intake-cleanup:{session.id}:{dedupe_suffix}",
    )


def _parse_cleanup_response(
    body: str,
    *,
    missing_fields: tuple[str, ...],
    policy: Mapping[str, object],
) -> tuple[str, str | None, date | None]:
    text = body.strip()
    normalized = text.lower()
    if re.search(r"\b(no|decline|refuse|prefer not|not disclose|skip)\b", normalized):
        return "refused", None, None
    gender: str | None = None
    choices = _cleanup_gender_choices(policy)
    for public_value in choices:
        token = str(public_value).strip().lower().replace("_", " ")
        if token and re.search(rf"\b{re.escape(token)}\b", normalized):
            gender = str(public_value)
            break
    dob: date | None = None
    if "date_of_birth" in missing_fields:
        candidates = re.findall(
            r"\b\d{4}-\d{2}-\d{2}\b|\b\d{2}/\d{2}/\d{4}\b|\b\d{2}-\d{2}-\d{4}\b", text
        )
        formats = _cleanup_dob_formats(policy)
        for candidate in candidates:
            for fmt in formats:
                try:
                    parsed = datetime.strptime(candidate, fmt).date()
                except ValueError:
                    continue
                if parsed < date.today():
                    dob = parsed
                    break
            if dob is not None:
                break
    has_gender = "gender" not in missing_fields or gender is not None
    has_dob = "date_of_birth" not in missing_fields or dob is not None
    if has_gender and has_dob:
        return "valid", gender, dob
    return "invalid", gender, dob


def _process_data_cleanup_turn(
    db: Session,
    *,
    session: AiIntakeSession,
    version: AiIntakePolicyVersion | None,
    conversation: InboxConversation,
    inbound: InboxMessage,
) -> bool:
    from app.services import subscriber_profile_cleanup
    from app.services.team_inbox_contact_links import (
        conversation_only_link_provenance,
    )

    policy = _data_cleanup_policy(version)
    if not policy.get("production_collection_enabled"):
        return False
    if conversation.subscriber_id is None:
        return False
    if conversation_only_link_provenance(conversation) is not None:
        # A sender who only confirmed an account name in chat, or a reseller
        # acting for its Customer, is not the account holder's proven
        # endpoint: profile cleanup (date of birth, gender) is never asked.
        # The decision is read from its own field, which later inbound
        # messages do not overwrite.
        return False
    eligibility = subscriber_profile_cleanup.resolve_profile_cleanup_eligibility(
        db,
        subscriber_profile_cleanup.ProfileCleanupEligibilityQuery(
            subscriber_id=conversation.subscriber_id
        ),
    )
    if (
        eligibility.status
        is not subscriber_profile_cleanup.ProfileCleanupEligibilityStatus.eligible
    ):
        return False
    missing = eligibility.missing_fields
    if not missing:
        return False
    state = _cleanup_state(session)
    processed = state.get("processed_inbound_message_ids")
    processed_ids = list(processed) if isinstance(processed, list) else []
    if str(inbound.id) in processed_ids:
        return state.get("status") == "awaiting_response"
    attempts = _cleanup_attempt_count(state)
    templates = policy["templates"]
    assert isinstance(templates, Mapping)
    field_text = _format_cleanup_fields(missing)
    if state.get("status") != "awaiting_response":
        attempts += 1
        body = str(templates["ask"]).format(fields=field_text)
        _send_cleanup_message(
            db,
            session=session,
            version=version,
            conversation=conversation,
            body=body,
            purpose="data_cleanup",
            dedupe_suffix=f"ask:{attempts}",
        )
        _store_cleanup_state(
            session,
            {
                "status": "awaiting_response",
                "attempts": attempts,
                "missing_fields": list(missing),
                "processed_inbound_message_ids": processed_ids,
            },
        )
        return True
    outcome, gender, dob = _parse_cleanup_response(
        str(inbound.body or ""),
        missing_fields=missing,
        policy=policy,
    )
    processed_ids.append(str(inbound.id))
    if outcome == "valid":
        result = subscriber_profile_cleanup.submit_profile_cleanup(
            db,
            subscriber_profile_cleanup.SubmitProfileCleanupCommand(
                context=CommandContext.system(
                    actor="ai:dotmac-virtual-assistant",
                    scope="customer:profile-cleanup",
                    reason="save AI-collected NCC profile cleanup candidates",
                ),
                subscriber_id=eligibility.subscriber_id,
                source_conversation_id=conversation.id,
                candidate_gender=gender,
                candidate_date_of_birth=dob,
                gender_mapping=_cleanup_gender_choices(policy),
                consent_text="customer supplied profile cleanup candidate",
                attempt_count=attempts,
                activation_enabled=bool(policy.get("production_collection_enabled")),
            ),
        )
        _send_cleanup_message(
            db,
            session=session,
            version=version,
            conversation=conversation,
            body=str(templates["saved"]),
            purpose="data_cleanup",
            dedupe_suffix="saved",
        )
        _store_cleanup_state(
            session,
            {
                "status": result.outcome.value,
                "attempts": attempts,
                "missing_fields": list(missing),
                "saved_fields": list(result.saved_fields),
                "processed_inbound_message_ids": processed_ids[-10:],
            },
        )
        return False
    if outcome == "refused":
        _send_cleanup_message(
            db,
            session=session,
            version=version,
            conversation=conversation,
            body=str(templates["refused"]),
            purpose="data_cleanup",
            dedupe_suffix="refused",
        )
        _store_cleanup_state(
            session,
            {
                "status": "refused",
                "attempts": attempts,
                "missing_fields": list(missing),
                "processed_inbound_message_ids": processed_ids[-10:],
            },
        )
        return False
    if attempts >= _cleanup_max_attempts(policy):
        _send_cleanup_message(
            db,
            session=session,
            version=version,
            conversation=conversation,
            body=str(templates["follow_up"]),
            purpose="data_cleanup",
            dedupe_suffix="human-follow-up",
        )
        _store_cleanup_state(
            session,
            {
                "status": "human_follow_up_required",
                "attempts": attempts,
                "missing_fields": list(missing),
                "processed_inbound_message_ids": processed_ids[-10:],
            },
        )
        return False
    attempts += 1
    _send_cleanup_message(
        db,
        session=session,
        version=version,
        conversation=conversation,
        body=str(templates["invalid_retry"]).format(fields=field_text),
        purpose="data_cleanup",
        dedupe_suffix=f"invalid:{attempts}",
    )
    _store_cleanup_state(
        session,
        {
            "status": "awaiting_response",
            "attempts": attempts,
            "missing_fields": list(missing),
            "processed_inbound_message_ids": processed_ids[-10:],
        },
    )
    return True
