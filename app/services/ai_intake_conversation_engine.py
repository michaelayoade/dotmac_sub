"""Composable conversational AI intake engine.

The engine owns AI intake state interpretation only. Team Inbox remains the
owner for routing, queueing, assignment, outbound delivery, and human takeover.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from string import Template
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.ai_intake import AiIntakePolicyVersion, AiIntakeSession
from app.models.team_inbox import InboxConversation
from app.schemas.ai_intake import (
    DEFAULT_CLARIFICATION_QUESTIONS,
    GENERIC_FOLLOW_UP_QUESTION,
    NATURAL_CLARIFICATION_QUESTION,
    AiClassifierAttempt,
    AiClassifierAttemptStatus,
    AiClassifierFailureKind,
    AiIntakeAffectAssessment,
    AiIntakeAffectLevel,
    AiIntakeAffectSource,
    AiIntakeAnswerStatus,
    AiIntakeClassification,
    AiIntakeExtractedFacts,
    AiIntakeReason,
)
from app.services.common import coerce_uuid
from app.services.customer_identity_normalization import (
    normalize_email_identifier,
    normalize_phone_identifier,
)
from app.services.network import support_monitoring
from app.services.team_inbox_support_identity import (
    ClaimedAccountQuery,
    ClaimedAccountStatus,
    ConversationSenderKind,
    CustomerIdentifierKind,
    CustomerIdentityQuery,
    CustomerIdentityStatus,
    SupportReadContext,
    classify_conversation_sender,
    find_claimed_account,
    resolve_customer_identity,
)

logger = logging.getLogger(__name__)
STATE_KEY = "conversation_state"
EVENTS_KEY = "conversation_events"
CUSTOMER_IDENTIFIER_REQUEST = "customer_identifier"

EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
PHONE_RE = re.compile(r"(?:\+?234|0)?[789][01]\d{8}\b")
HIGH_FRUSTRATION_RE = re.compile(
    r"\b(?:fuck(?:ing|ed)?|fucking|shit|bullshit|fed\s+up|furious|enraged)\b",
    re.I,
)
MODERATE_FRUSTRATION_RE = re.compile(
    r"\b(?:frustrat(?:ed|ing)|angry|annoyed|upset|unacceptable|ridiculous)\b",
    re.I,
)
REPEATED_FAILURE_RE = re.compile(
    r"\b(?:again|already|multiple times|several times|\d+\s+times|"
    r"restarted?\s+(?:it\s+)?(?:twice|three times|\d+\s+times))\b",
    re.I,
)
PRIOR_INTERACTION_RE = re.compile(
    r"\b(?:contacted|called|reported|complained|messaged)\s+(?:you|support)\s+before\b",
    re.I,
)
OUTAGE_CONTEXT_RE = re.compile(
    r"\b(?:since|for)\s+([a-z0-9][a-z0-9\s-]{0,60}?)"
    r"(?=(?:\s+(?:and|but|so|because)\b)|[,.!?;]|$)",
    re.I,
)
CONNECTIVITY_DOWN_RE = re.compile(
    r"\b(?:no\s+(?:internet|service)|(?:internet|network)\s+(?:is\s+)?down|"
    r"not\s+browsing|not\s+working)\b",
    re.I,
)
DURATION_SHORTHAND_RE = re.compile(
    r"\b(?:(?:for|since)\s+)?(?P<count>[1-9]\d{0,2})\s*"
    r"(?P<unit>dys?|days?|hrs?|hours?|wks?|weeks?)\b",
    re.I,
)
GREETING_ONLY_RE = re.compile(
    r"^(?:hi|hello|hey|good\s+(?:morning|afternoon|evening))(?:\s+there)?[!.?]*$",
    re.I,
)
BARE_PORTAL_ID_RE = re.compile(
    r"^\s*#?(?=[A-Z0-9_-]*\d)([A-Z0-9][A-Z0-9_-]{2,31})\s*[.!]?\s*$",
    re.I,
)
CONFIRM_YES_RE = re.compile(
    r"\s*(?:(?:yes|yeah|yea|yep|yup)(?:,?\s+(?:that(?:'s| is) (?:me|mine|my account)|"
    r"it(?:'s| is) (?:me|mine)|it is))?|y|correct|confirmed|"
    r"that(?:'s| is) (?:me|mine|my account)|it(?:'s| is) (?:me|mine))[.!]?\s*",
    re.I,
)
CONFIRM_NO_RE = re.compile(
    r"\s*(?:(?:no|nope|nah|n)(?:,?\s+(?:it is not|it isn['’]t|not mine))?|"
    r"not (?:me|mine|my account|correct|right)|wrong|incorrect|"
    r"that(?:'s| is) not (?:me|mine|my account|right|correct))[.!]?\s*",
    re.I,
)
PORTAL_RE = re.compile(
    r"\b(?:portal(?:\s+id)?|customer\s+id|account\s+(?:id|number)|acct)\s*"
    r"(?:is|=|[:#-])?\s*([A-Z0-9][A-Z0-9_-]{2,31})\b",
    re.I,
)
HUMAN_RE = re.compile(
    r"\b(?:agent|human|person|operator|representative|customer\s+care|"
    r"speak\s+(?:to|with)\s+someone|talk\s+(?:to|with)\s+someone)\b",
    re.I,
)
# A customer asking what they are talking to is a question about the responder,
# not a request for staff. Explicit transfer wording still wins (see
# EXPLICIT_HUMAN_TRANSFER_RE) so "can I talk to a person?" keeps handing off.
AUTOMATION_QUESTION_RE = re.compile(
    r"\b(?:are\s+(?:you|u)|is\s+this|am\s+i\s+(?:talking|chatting|speaking)\s+"
    r"(?:to|with))\s+(?:an?\s+)?(?:ai|a\.i\.?|bot|robot|chat\s*bot|machine|"
    r"automated|computer)\b",
    re.I,
)
HUMAN_IDENTITY_QUESTION_RE = re.compile(
    r"\b(?:are\s+(?:you|u)|is\s+this|am\s+i\s+(?:talking|chatting|speaking)\s+"
    r"(?:to|with))\s+(?:an?\s+)?(?:real\s+)?(?:human|person|staff|agent)\b",
    re.I,
)
EXPLICIT_HUMAN_TRANSFER_RE = re.compile(
    r"\b(?:speak|talk|chat|connect|transfer|put)\s+(?:me\s+)?(?:to|with|through)\b|"
    r"\b(?:i\s+)?(?:want|need|prefer)\s+(?:a|an|to\s+(?:speak|talk))\b",
    re.I,
)
AUTOMATION_QUESTION_MAX_CHARS = 160
AUTOMATION_QUESTION_REPLY_PURPOSE = "automation_question_answer"
CHANNEL_OVERRIDE_KEYS: tuple[str, ...] = (
    "business_tone",
    "approved_isp_information",
    "troubleshooting_rules",
    "playbooks",
    "first_line_playbooks",
    "inquiry_plans",
    "handoff",
)
HANDOFF_MESSAGE_MAX_CHARS = 1200
SPEED_TEST_RE = re.compile(
    r"\b(?:(?P<down>\d+(?:\.\d+)?)\s*(?:mbps|mb/s)\s*(?:down(?:load)?)?)"
    r"(?:\s*(?:and|,|/)\s*(?P<up>\d+(?:\.\d+)?)\s*(?:mbps|mb/s)\s*"
    r"(?:up(?:load)?)?)?",
    re.I,
)
APPROVED_HANDOFF_SUMMARY_VARIABLES = frozenset(
    {
        "customer",
        "account",
        "portal_id",
        "channel",
        "issue",
        "intent",
        "category",
        "customer_details",
        "collected_facts",
        "monitoring_findings",
        "troubleshooting",
        "tool_results",
        "escalation_reason",
        "destination_team",
        "claimed_account",
        "identity_status",
    }
)
SUPPORTED_RULE_CONDITIONS = frozenset(
    {
        "intent",
        "category",
        "customer_identified",
        "field_present",
        "field_value",
        "monitoring_status",
        "radius_status",
        "ont_status",
        "tool_result",
        "turn_count",
        "human_requested",
    }
)
SUPPORTED_RULE_ACTIONS = frozenset(
    {
        "request_field",
        "execute_tool",
        "invoke_tool",
        "provide_guidance",
        "respond",
        "handoff",
        "mark_resolved",
    }
)
SUPPORTED_IDENTIFIER_TYPES: frozenset[str] = frozenset(
    {
        "portal_id",
        "registered_email",
        "registered_phone",
    }
)
DEFAULT_IDENTIFIER_REQUEST_ORDER: tuple[str, ...] = (
    "portal_id",
    "registered_phone",
    "registered_email",
)
# A sender may look up at most this many typed identifiers per conversation.
# The policy may lower or raise it within IDENTITY_LOOKUP_LIMIT_MAX: each
# lookup tests a claimed identifier, so the cap bounds account enumeration.
IDENTITY_LOOKUP_LIMIT = 2
IDENTITY_LOOKUP_LIMIT_MAX = 3
DEFAULT_RESOLVED_MESSAGE = (
    "Thanks. I have recorded this as resolved from the details provided."
)
RESOLVED_MESSAGE_MAX_CHARS = 800
FACT_QUESTION_MAX_CHARS = 300
FACT_PURPOSE_MAX_CHARS = 500
HANDOFF_PHRASES_MAX_COUNT = 20
HANDOFF_PHRASE_MIN_CHARS = 3
HANDOFF_PHRASE_MAX_CHARS = 60
IDENTITY_STAGE_NOT_STARTED = "not_started"
IDENTITY_STAGE_AWAITING_IDENTIFIER = "awaiting_identifier"
IDENTITY_STAGE_AWAITING_CONFIRMATION = "awaiting_confirmation"
IDENTITY_STAGE_CONFIRMED = "confirmed"
IDENTITY_STAGES = frozenset(
    {
        IDENTITY_STAGE_NOT_STARTED,
        IDENTITY_STAGE_AWAITING_IDENTIFIER,
        IDENTITY_STAGE_AWAITING_CONFIRMATION,
        IDENTITY_STAGE_CONFIRMED,
    }
)
# Link provenance requested by the engine and applied by the contact-resolution
# owner (``team_inbox_contact_links.link_conversation_only``).
LINK_PROVENANCE_CUSTOMER_CONFIRMED = "customer_confirmed_in_chat"
LINK_PROVENANCE_RESELLER_REPRESENTED = "reseller_represented_customer"


class AccountLinkProvenance(StrEnum):
    """Why the engine asks for a conversation-only link."""

    customer_confirmed_in_chat = LINK_PROVENANCE_CUSTOMER_CONFIRMED
    reseller_represented_customer = LINK_PROVENANCE_RESELLER_REPRESENTED


@dataclass(frozen=True, slots=True)
class ConfirmedAccountLinkRequest:
    """The account the sender confirmed, to be linked before any account read.

    ``reseller_id`` is the reseller recorded for the trusted sender endpoint,
    never a value taken from the claimed account.
    """

    subscriber_id: UUID
    provenance: AccountLinkProvenance
    reseller_id: UUID | None = None


class AccountLinkOutcome(StrEnum):
    linked = "linked"
    rejected = "rejected"


# Supplied by the AI intake owner, which alone may ask the contact-resolution
# owner for the link.  The engine reads no account data until it returns
# ``linked``.
AccountLinker = Callable[[ConfirmedAccountLinkRequest], AccountLinkOutcome]
# Decision purpose for a reply that contains the account name: it is sent
# exactly as written and is never shown to a model.
ACCOUNT_NAME_CONFIRMATION_PURPOSE = "account_name_confirmation"
_IDENTIFIER_KIND_BY_FIELD: dict[str, CustomerIdentifierKind] = {
    "portal_id": CustomerIdentifierKind.account_number,
    "registered_phone": CustomerIdentifierKind.phone,
    "registered_email": CustomerIdentifierKind.email,
}
_IDENTIFIER_LABELS: dict[str, str] = {
    "portal_id": "Portal ID",
    "registered_phone": "registered phone number",
    "registered_email": "registered email address",
}
PLAYBOOK_POLICY_KEYS: tuple[str, ...] = ("first_line_playbooks", "playbooks")

# These are semantic policy defaults, not primary response copy. Activated policy
# versions may replace them through ``conversation_policy.inquiry_plans``.
DEFAULT_FACT_PURPOSES: dict[str, str] = {
    "issue_started_when": "Establish when the current problem began.",
    "device_scope": (
        "Determine whether the problem is isolated to the device being used or "
        "also occurs on another device the customer can test, without assuming "
        "that the customer owns multiple devices."
    ),
    "connection_medium": "Determine whether the problem differs between Wi-Fi and a wired connection.",
    "connection_pattern": "Determine whether the problem is constant or intermittent.",
    "router_powered": "Confirm whether the router or ONU currently has power.",
    "restart_attempted": "Establish whether a restart has already been attempted.",
    "los_state": "Establish the observed LOS indicator state without diagnosing its cause.",
    "billing_concern": "Clarify which bill, invoice, charge, or balance the customer is asking about.",
    "invoice_or_charge_reference": "Identify the relevant invoice or charge reference if the customer has it.",
    "payment_reference": "Obtain the payment reference needed to locate the payment.",
    "payment_date": "Establish when the payment was made.",
    "payment_amount": "Establish the amount the customer reports paying.",
    "renewal_service": "Clarify which service the customer wants to renew.",
    "desired_renewal_period": "Clarify the renewal period the customer wants.",
    "desired_plan": "Clarify which plan the customer wants to change to.",
    "coverage_location": "Obtain the location where the customer wants coverage checked.",
    "installation_location": "Obtain the proposed installation location.",
    "service_interest": "Clarify which available service the customer is interested in.",
    "account_access_problem": "Clarify what prevents the customer from accessing the account.",
    "complaint_subject": "Clarify the concrete service or interaction the complaint concerns.",
    "desired_resolution": "Clarify what outcome the customer is seeking without promising it.",
    "enquiry_topic": "Clarify the service or topic the customer wants information about.",
}

SAFE_FALLBACK_QUESTION_COPY: dict[str, str] = {
    "issue_started_when": "When did the problem start?",
    "device_scope": "Are you able to check whether the same issue happens on another device?",
    "connection_medium": "Does the issue differ between Wi-Fi and a wired connection?",
    "connection_pattern": "Is the issue constant, or does it come and go?",
    "router_powered": "Is the router or ONU powered on right now?",
    "restart_attempted": "Has the router already been restarted since the issue began?",
    "los_state": "What is the LOS light currently showing?",
    "billing_concern": "Which bill, invoice, charge, or balance would you like help with?",
    "invoice_or_charge_reference": "Do you have the relevant invoice or charge reference?",
    "payment_reference": "What payment reference was provided for the transaction?",
    "payment_date": "When was the payment made?",
    "payment_amount": "What amount was paid?",
    "renewal_service": "Which service would you like to renew?",
    "desired_renewal_period": "What renewal period would you prefer?",
    "desired_plan": "Which plan would you like to move to?",
    "coverage_location": "What location would you like us to check for coverage?",
    "installation_location": "Where would you like the new connection installed?",
    "service_interest": "Which of our services would you like to know more about?",
    "account_access_problem": "What happens when you try to access the account?",
    "complaint_subject": "What service or interaction is your complaint about?",
    "desired_resolution": "What outcome would you like the team to consider?",
    "enquiry_topic": "What service or topic would you like information about?",
}


def _default_fact(
    key: str, priority: int, *, required: bool = True
) -> dict[str, object]:
    if key not in DEFAULT_FACT_PURPOSES:
        raise KeyError(key)
    return {"key": key, "priority": priority, "required": required}


DEFAULT_INQUIRY_PLANS: tuple[dict[str, object], ...] = (
    {
        "key": "technical_no_browsing",
        "intent": "technical_support",
        "category": "no_internet",
        "allowed_tools": ["customer_lookup", "subscriber_monitoring"],
        "facts": [
            _default_fact("issue_started_when", 100),
            _default_fact("device_scope", 90),
            _default_fact("router_powered", 80),
            _default_fact("los_state", 70),
        ],
    },
    {
        "key": "technical_slow_browsing",
        "intent": "technical_support",
        "category": "slow_internet",
        "allowed_tools": ["customer_lookup", "subscriber_monitoring"],
        "facts": [
            _default_fact("device_scope", 100),
            _default_fact("issue_started_when", 90),
            _default_fact("connection_medium", 80),
            _default_fact("connection_pattern", 70),
        ],
    },
    {
        "key": "technical_intermittent",
        "intent": "technical_support",
        "category": "intermittent_connection",
        "allowed_tools": ["customer_lookup", "subscriber_monitoring"],
        "facts": [
            _default_fact("issue_started_when", 100),
            _default_fact("device_scope", 90),
            _default_fact("connection_medium", 80),
        ],
    },
    {
        "key": "technical_default",
        "intent": "technical_support",
        "allowed_tools": ["customer_lookup", "subscriber_monitoring"],
        "facts": [
            _default_fact("issue_started_when", 100),
            _default_fact("device_scope", 90),
            _default_fact("router_powered", 80),
            _default_fact("los_state", 70),
        ],
    },
    {
        "key": "billing_issue",
        "intent": "billing_issue",
        "allowed_tools": ["customer_lookup"],
        "facts": [
            _default_fact("billing_concern", 100),
            _default_fact("invoice_or_charge_reference", 80, required=False),
        ],
    },
    {
        "key": "payment_confirmation",
        "intent": "payment_confirmation",
        "allowed_tools": ["customer_lookup"],
        "facts": [
            _default_fact("payment_reference", 100),
            _default_fact("payment_date", 90),
            _default_fact("payment_amount", 80),
        ],
    },
    {
        "key": "subscription_renewal",
        "intent": "subscription_renewal",
        "allowed_tools": ["customer_lookup"],
        "facts": [
            _default_fact("renewal_service", 100),
            _default_fact("desired_renewal_period", 80, required=False),
        ],
    },
    {
        "key": "plan_change",
        "intent": "plan_change",
        "allowed_tools": ["customer_lookup"],
        "facts": [_default_fact("desired_plan", 100)],
    },
    {
        "key": "coverage_request",
        "intent": "coverage_request",
        "allowed_tools": [],
        "facts": [
            _default_fact("coverage_location", 100),
            _default_fact("service_interest", 80, required=False),
        ],
    },
    {
        "key": "new_connection",
        "intent": "new_connection",
        "allowed_tools": [],
        "facts": [
            _default_fact("installation_location", 100),
            _default_fact("service_interest", 80),
        ],
    },
    {
        "key": "account_access",
        "intent": "account_access",
        "allowed_tools": ["customer_lookup"],
        "facts": [_default_fact("account_access_problem", 100)],
    },
    {
        "key": "complaint",
        "intent": "complaint",
        "allowed_tools": [],
        "facts": [
            _default_fact("complaint_subject", 100),
            _default_fact("desired_resolution", 80, required=False),
        ],
    },
    {
        "key": "general_enquiry",
        "intent": "general_enquiry",
        "allowed_tools": [],
        "facts": [
            _default_fact("service_interest", 100),
            _default_fact("enquiry_topic", 80, required=False),
        ],
    },
    {
        "key": "unknown",
        "intent": "unknown",
        "allowed_tools": [],
        "facts": [_default_fact("enquiry_topic", 100)],
    },
)
ACCOUNT_BOUND_INTENTS = frozenset(
    {
        "billing_issue",
        "payment_confirmation",
        "subscription_renewal",
        "plan_change",
        "account_access",
    }
)
ACCOUNT_BOUND_CATEGORIES = frozenset(
    {
        "payment_not_reflected",
        "invoice_request",
        "subscription_expired",
        "renewal_request",
        "plan_change_request",
        "login_problem",
        "account_information",
        "other_billing_issue",
        "payment_confirmation",
    }
)


@dataclass(frozen=True, slots=True)
class ToolDescriptor:
    key: str
    display_name: str
    description: str
    input_schema: dict[str, object]
    output_schema: dict[str, object]
    permission_requirements: tuple[str, ...]
    timeout_seconds: int
    read_only: bool
    allowed_contexts: tuple[str, ...]
    enabled: bool = True


@dataclass(slots=True)
class QuestionState:
    key: str
    expected_fact: str
    prompt: str
    purpose: str = ""
    priority: int = 0
    priority_source: str = "default_policy"
    required: bool = True
    answer_status: AiIntakeAnswerStatus = AiIntakeAnswerStatus.pending
    attempts: int = 1
    asked_at: str | None = None
    answered_at: str | None = None

    @classmethod
    def from_dict(cls, value: dict[str, object]) -> QuestionState | None:
        key = str(value.get("key") or "").strip()
        expected = str(value.get("expected_fact") or key).strip()
        prompt = str(value.get("prompt") or "").strip()
        if not key or not expected or not prompt:
            return None
        try:
            answer_status = AiIntakeAnswerStatus(
                str(value.get("answer_status") or AiIntakeAnswerStatus.pending.value)
            )
        except ValueError:
            answer_status = AiIntakeAnswerStatus.unclear
        try:
            attempts = int(str(value.get("attempts") or 1))
        except (TypeError, ValueError):
            attempts = 1
        return cls(
            key=key,
            expected_fact=expected,
            prompt=prompt,
            purpose=str(value.get("purpose") or "").strip(),
            priority=_bounded_int(value.get("priority"), default=0, low=0, high=1000),
            priority_source=str(value.get("priority_source") or "default_policy")[:40],
            required=bool(value.get("required", True)),
            answer_status=answer_status,
            attempts=max(1, min(attempts, 2)),
            asked_at=_text_or_none(value.get("asked_at")),
            answered_at=_text_or_none(value.get("answered_at")),
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "expected_fact": self.expected_fact,
            "prompt": self.prompt,
            "purpose": self.purpose,
            "priority": self.priority,
            "priority_source": self.priority_source,
            "required": self.required,
            "answer_status": self.answer_status.value,
            "attempts": self.attempts,
            "asked_at": self.asked_at,
            "answered_at": self.answered_at,
        }


@dataclass(slots=True)
class ConversationalState:
    conversation_id: str
    session_id: str
    policy_version_id: str | None
    channel: str
    current_intent: str | None = None
    previous_intent: str | None = None
    category: str | None = None
    confidence: float | None = None
    classification_requires_follow_up: bool = False
    classification_follow_up_question: str | None = None
    classifier_attempt_status: AiClassifierAttemptStatus = (
        AiClassifierAttemptStatus.not_attempted
    )
    classifier_failure_reason: AiIntakeReason | None = None
    classifier_failure_kind: AiClassifierFailureKind | None = None
    classifier_retry_count: int = 0
    classifier_retry_limit: int = 0
    classifier_retries_exhausted: bool = False
    subscriber_id: str | None = None
    contact_identity: dict[str, object] = field(default_factory=dict)
    # The confirmed account's portal/account ID only; never a typed claim.
    portal_id: str | None = None
    service_account_identity: dict[str, object] = field(default_factory=dict)
    collected_facts: dict[str, object] = field(default_factory=dict)
    missing_facts: list[str] = field(default_factory=list)
    already_requested_fields: list[str] = field(default_factory=list)
    customer_statements: list[str] = field(default_factory=list)
    troubleshooting_completed: list[str] = field(default_factory=list)
    monitoring_results: list[dict[str, object]] = field(default_factory=list)
    tool_executions: list[dict[str, object]] = field(default_factory=list)
    tool_errors: list[dict[str, object]] = field(default_factory=list)
    resolution_status: str = "open"
    escalation_reason: str | None = None
    destination_team_id: str | None = None
    human_requested: bool = False
    handoff_status: str = "not_requested"
    start_time: str | None = None
    turn_count: int = 0
    clarification_count: int = 0
    question_history: list[QuestionState] = field(default_factory=list)
    acknowledged_issue_key: str | None = None
    issue_acknowledged: bool = False
    issue_acknowledgement_required: bool = False
    frustration_level: AiIntakeAffectLevel = AiIntakeAffectLevel.none
    agitation_level: AiIntakeAffectLevel = AiIntakeAffectLevel.none
    repeated_complaint: bool = False
    repeated_failed_steps: bool = False
    prior_failed_interaction: bool = False
    affect_sources: list[str] = field(default_factory=list)
    acknowledgement_required: bool = False
    frustration_acknowledged: bool = False
    candidate_question_keys: list[str] = field(default_factory=list)
    effective_question_order: list[dict[str, object]] = field(default_factory=list)
    selected_question_key: str | None = None
    selected_question_priority: int | None = None
    selected_priority_source: str | None = None
    response_validator_result: str | None = None
    response_validator_reason: str | None = None
    last_response_source: str | None = None
    sender_kind: str | None = None
    sender_reseller_id: str | None = None
    identity_stage: str = IDENTITY_STAGE_NOT_STARTED
    identity_lookup_count: int = 0
    identity_denial_count: int = 0
    identity_unclear_count: int = 0
    identity_reply_retry_count: int = 0
    identity_turn_count: int = 0
    claimed_account: dict[str, object] = field(default_factory=dict)
    identity_link_request: dict[str, object] = field(default_factory=dict)
    identity_outcome: str | None = None

    @classmethod
    def load(
        cls,
        *,
        conversation: InboxConversation,
        session: AiIntakeSession,
    ) -> ConversationalState:
        raw = dict(session.metadata_ or {}).get(STATE_KEY)
        if isinstance(raw, dict):
            question_history = [
                parsed
                for item in _dict_list(raw.get("question_history"))
                if (parsed := QuestionState.from_dict(item)) is not None
            ]
            return cls(
                conversation_id=str(raw.get("conversation_id") or conversation.id),
                session_id=str(raw.get("session_id") or session.id),
                policy_version_id=(
                    str(raw["policy_version_id"])
                    if raw.get("policy_version_id")
                    else (
                        str(session.policy_version_id)
                        if session.policy_version_id
                        else None
                    )
                ),
                channel=str(raw.get("channel") or conversation.channel_type),
                current_intent=_text_or_none(raw.get("current_intent")),
                previous_intent=_text_or_none(raw.get("previous_intent")),
                category=_text_or_none(raw.get("category")),
                confidence=_float_or_none(raw.get("confidence")),
                classification_requires_follow_up=bool(
                    raw.get("classification_requires_follow_up")
                ),
                classification_follow_up_question=_text_or_none(
                    raw.get("classification_follow_up_question")
                ),
                classifier_attempt_status=_classifier_attempt_status(
                    raw.get("classifier_attempt_status")
                ),
                classifier_failure_reason=_classifier_failure_reason(
                    raw.get("classifier_failure_reason")
                ),
                classifier_failure_kind=_classifier_failure_kind(
                    raw.get("classifier_failure_kind")
                ),
                classifier_retry_count=_bounded_int(
                    raw.get("classifier_retry_count"), default=0, low=0, high=10
                ),
                classifier_retry_limit=_bounded_int(
                    raw.get("classifier_retry_limit"), default=0, low=0, high=5
                ),
                classifier_retries_exhausted=bool(
                    raw.get("classifier_retries_exhausted")
                ),
                subscriber_id=_text_or_none(raw.get("subscriber_id")),
                contact_identity=_dict(raw.get("contact_identity")),
                portal_id=_text_or_none(raw.get("portal_id")),
                service_account_identity=_dict(raw.get("service_account_identity")),
                collected_facts=_dict(raw.get("collected_facts")),
                missing_facts=list(_list(raw.get("missing_facts"))),
                already_requested_fields=list(
                    _list(raw.get("already_requested_fields"))
                ),
                customer_statements=list(_list(raw.get("customer_statements"))),
                troubleshooting_completed=list(
                    _list(raw.get("troubleshooting_completed"))
                ),
                monitoring_results=list(_dict_list(raw.get("monitoring_results"))),
                tool_executions=list(_dict_list(raw.get("tool_executions"))),
                tool_errors=list(_dict_list(raw.get("tool_errors"))),
                resolution_status=str(raw.get("resolution_status") or "open"),
                escalation_reason=_text_or_none(raw.get("escalation_reason")),
                destination_team_id=_text_or_none(raw.get("destination_team_id")),
                human_requested=bool(raw.get("human_requested")),
                handoff_status=str(raw.get("handoff_status") or "not_requested"),
                start_time=_text_or_none(raw.get("start_time")),
                turn_count=int(raw.get("turn_count") or 0),
                clarification_count=int(raw.get("clarification_count") or 0),
                question_history=question_history,
                acknowledged_issue_key=_text_or_none(raw.get("acknowledged_issue_key")),
                issue_acknowledged=bool(
                    raw.get("issue_acknowledged") or raw.get("acknowledged_issue_key")
                ),
                issue_acknowledgement_required=bool(
                    raw.get("issue_acknowledgement_required")
                ),
                frustration_level=_affect_level(raw.get("frustration_level")),
                agitation_level=_affect_level(raw.get("agitation_level")),
                repeated_complaint=bool(raw.get("repeated_complaint")),
                repeated_failed_steps=bool(raw.get("repeated_failed_steps")),
                prior_failed_interaction=bool(raw.get("prior_failed_interaction")),
                affect_sources=list(_list(raw.get("affect_sources"))),
                acknowledgement_required=bool(raw.get("acknowledgement_required")),
                frustration_acknowledged=bool(raw.get("frustration_acknowledged")),
                candidate_question_keys=list(_list(raw.get("candidate_question_keys"))),
                effective_question_order=list(
                    _dict_list(raw.get("effective_question_order"))
                ),
                selected_question_key=_text_or_none(raw.get("selected_question_key")),
                selected_question_priority=_int_or_none(
                    raw.get("selected_question_priority")
                ),
                selected_priority_source=_text_or_none(
                    raw.get("selected_priority_source")
                ),
                response_validator_result=_text_or_none(
                    raw.get("response_validator_result")
                ),
                response_validator_reason=_text_or_none(
                    raw.get("response_validator_reason")
                ),
                last_response_source=_text_or_none(raw.get("last_response_source")),
                sender_kind=_text_or_none(raw.get("sender_kind")),
                sender_reseller_id=_text_or_none(raw.get("sender_reseller_id")),
                identity_stage=(
                    str(raw.get("identity_stage"))
                    if raw.get("identity_stage") in IDENTITY_STAGES
                    else IDENTITY_STAGE_NOT_STARTED
                ),
                identity_lookup_count=_bounded_int(
                    raw.get("identity_lookup_count"), default=0, low=0, high=10
                ),
                identity_denial_count=_bounded_int(
                    raw.get("identity_denial_count"), default=0, low=0, high=10
                ),
                identity_unclear_count=_bounded_int(
                    raw.get("identity_unclear_count"), default=0, low=0, high=10
                ),
                identity_reply_retry_count=_bounded_int(
                    raw.get("identity_reply_retry_count"), default=0, low=0, high=10
                ),
                identity_turn_count=_bounded_int(
                    raw.get("identity_turn_count"), default=0, low=0, high=20
                ),
                claimed_account=_dict(raw.get("claimed_account")),
                identity_link_request=_dict(raw.get("identity_link_request")),
                identity_outcome=_text_or_none(raw.get("identity_outcome")),
            )
        return cls(
            conversation_id=str(conversation.id),
            session_id=str(session.id),
            policy_version_id=(
                str(session.policy_version_id) if session.policy_version_id else None
            ),
            channel=conversation.channel_type,
            start_time=datetime.now(UTC).isoformat(),
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "conversation_id": self.conversation_id,
            "session_id": self.session_id,
            "policy_version_id": self.policy_version_id,
            "channel": self.channel,
            "current_intent": self.current_intent,
            "previous_intent": self.previous_intent,
            "category": self.category,
            "confidence": self.confidence,
            "classification_requires_follow_up": (
                self.classification_requires_follow_up
            ),
            "classification_follow_up_question": self.classification_follow_up_question,
            "classifier_attempt_status": self.classifier_attempt_status.value,
            "classifier_failure_reason": (
                self.classifier_failure_reason.value
                if self.classifier_failure_reason is not None
                else None
            ),
            "classifier_failure_kind": (
                self.classifier_failure_kind.value
                if self.classifier_failure_kind is not None
                else None
            ),
            "classifier_retry_count": self.classifier_retry_count,
            "classifier_retry_limit": self.classifier_retry_limit,
            "classifier_retries_exhausted": self.classifier_retries_exhausted,
            "subscriber_id": self.subscriber_id,
            "contact_identity": self.contact_identity,
            "portal_id": self.portal_id,
            "service_account_identity": self.service_account_identity,
            "collected_facts": self.collected_facts,
            "missing_facts": self.missing_facts,
            "already_requested_fields": self.already_requested_fields,
            "customer_statements": self.customer_statements[-12:],
            "troubleshooting_completed": self.troubleshooting_completed,
            "monitoring_results": self.monitoring_results[-8:],
            "tool_executions": self.tool_executions[-20:],
            "tool_errors": self.tool_errors[-12:],
            "resolution_status": self.resolution_status,
            "escalation_reason": self.escalation_reason,
            "destination_team_id": self.destination_team_id,
            "human_requested": self.human_requested,
            "handoff_status": self.handoff_status,
            "start_time": self.start_time,
            "turn_count": self.turn_count,
            "clarification_count": self.clarification_count,
            "question_history": [
                question.to_dict() for question in self.question_history[-12:]
            ],
            "acknowledged_issue_key": self.acknowledged_issue_key,
            "issue_acknowledged": self.issue_acknowledged,
            "issue_acknowledgement_required": self.issue_acknowledgement_required,
            "frustration_level": self.frustration_level.value,
            "agitation_level": self.agitation_level.value,
            "repeated_complaint": self.repeated_complaint,
            "repeated_failed_steps": self.repeated_failed_steps,
            "prior_failed_interaction": self.prior_failed_interaction,
            "affect_sources": self.affect_sources,
            "acknowledgement_required": self.acknowledgement_required,
            "frustration_acknowledged": self.frustration_acknowledged,
            "candidate_question_keys": self.candidate_question_keys,
            "effective_question_order": self.effective_question_order,
            "selected_question_key": self.selected_question_key,
            "selected_question_priority": self.selected_question_priority,
            "selected_priority_source": self.selected_priority_source,
            "response_validator_result": self.response_validator_result,
            "response_validator_reason": self.response_validator_reason,
            "last_response_source": self.last_response_source,
            "sender_kind": self.sender_kind,
            "sender_reseller_id": self.sender_reseller_id,
            "identity_stage": self.identity_stage,
            "identity_lookup_count": self.identity_lookup_count,
            "identity_denial_count": self.identity_denial_count,
            "identity_unclear_count": self.identity_unclear_count,
            "identity_reply_retry_count": self.identity_reply_retry_count,
            "identity_turn_count": self.identity_turn_count,
            "claimed_account": self.claimed_account,
            "identity_link_request": self.identity_link_request,
            "identity_outcome": self.identity_outcome,
        }


@dataclass(frozen=True, slots=True)
class ConversationEngineDecision:
    action: str
    state: ConversationalState
    response_text: str | None = None
    handoff_summary: str | None = None
    metadata: dict[str, object] = field(default_factory=dict)


TOOL_CATALOG: dict[str, ToolDescriptor] = {
    "customer_lookup": ToolDescriptor(
        key="customer_lookup",
        display_name="Customer lookup",
        description=(
            "Resolve one identifier the sender typed to at most one active "
            "Customer, as an unverified claim the sender must confirm."
        ),
        input_schema={
            "identifier_type": "portal_id|registered_email|registered_phone",
            "identifier_value": "string",
            "reseller_id": "uuid|null",
        },
        output_schema={
            "status": (
                "found|not_found|ambiguous|not_reseller_customer|"
                "unavailable|unauthorized"
            )
        },
        permission_requirements=("support:ticket:read",),
        timeout_seconds=5,
        read_only=True,
        allowed_contexts=("ai_intake",),
    ),
    "subscriber_monitoring": ToolDescriptor(
        key="subscriber_monitoring",
        display_name="Subscriber monitoring",
        description="Read current subscriber network footprint and session state.",
        input_schema={"subscriber_id": "uuid"},
        output_schema={"status": "available|unavailable|unauthorized"},
        permission_requirements=("support:ticket:read",),
        timeout_seconds=5,
        read_only=True,
        allowed_contexts=("ai_intake",),
    ),
}


def conversational_engine_enabled(version: AiIntakePolicyVersion | None) -> bool:
    metadata = dict(version.metadata_ or {}) if version is not None else {}
    return bool(metadata.get("conversational_engine_enabled"))


def run_conversational_turn(
    db: Session,
    *,
    conversation: InboxConversation,
    session: AiIntakeSession,
    version: AiIntakePolicyVersion | None,
    latest_body: str,
    classification: AiIntakeClassification | None,
    classifier_attempt: AiClassifierAttempt | None = None,
    now: datetime | None = None,
    tool_mode: str = "live_read_only",
    account_linker: AccountLinker | None = None,
    confirmation_reply_eligible: bool = False,
) -> ConversationEngineDecision:
    state = ConversationalState.load(conversation=conversation, session=session)
    _reset_turn_planner_evidence(state)
    policy = _policy(version, channel=conversation.channel_type)
    now = now or datetime.now(UTC)
    state.turn_count += 1
    _append_statement(state, latest_body)
    human_requested_before_turn = state.human_requested
    resolved_classifier_attempt = _resolve_classifier_attempt(
        classification=classification,
        classifier_attempt=classifier_attempt,
        retry_limit=max(0, min(session.max_turns - 1, 5)),
    )
    _merge_classifier_attempt(state, resolved_classifier_attempt)
    facts = extract_facts(
        latest_body,
        handoff_phrases=_handoff_phrases(policy),
    )
    _merge_facts(state, facts)
    _merge_affect(state, detect_affect(latest_body, state=state), fresh_signal=True)
    _merge_classification(state, classification)
    _refresh_issue_acknowledgement_requirement(state)
    latest_facts = dict(facts)
    if classification is not None:
        latest_facts.update(
            _meaningful_understanding_facts(classification.message_facts)
        )
    _link_latest_answer(
        state, latest_body=latest_body, latest_facts=latest_facts, now=now
    )

    if state.current_intent != state.previous_intent and state.previous_intent:
        _record_event(session, "intent_changed", now, state=state)

    refresh_linked_account(state, conversation, db, tool_mode=tool_mode)
    billing_decision = account_status_handoff(state, policy)
    if billing_decision is not None:
        return billing_decision

    automation_decision = automation_question_decision(
        state,
        policy,
        latest_body=latest_body,
        human_requested_before_turn=human_requested_before_turn,
    )
    if automation_decision is not None:
        return automation_decision

    if state.human_requested:
        return _handoff_decision(
            policy,
            state,
            reason="human_requested",
            response=_handoff_response(
                policy,
                default="I will pass this to a support agent now.",
            ),
        )

    if classifier_attempt_unavailable(resolved_classifier_attempt):
        return classifier_unavailable_decision(
            state=state,
            policy=policy,
            classifier_attempt=resolved_classifier_attempt,
            question=_classifier_unavailable_question(version),
            now=now,
        )

    guidance_decision = portal_guidance_step(
        db, state=state, conversation=conversation, policy=policy
    )
    if guidance_decision is not None:
        return guidance_decision

    prior_subscriber_id = state.subscriber_id
    identity_decision = identity_step(
        db,
        state=state,
        policy=policy,
        conversation=conversation,
        latest_body=latest_body,
        latest_facts=latest_facts,
        tool_mode=tool_mode,
        now=now,
        account_linker=account_linker,
        confirmation_reply_eligible=confirmation_reply_eligible,
    )
    if identity_decision is not None:
        return identity_decision
    if (
        prior_subscriber_id != state.subscriber_id
        and conversation.subscriber_id is not None
    ):
        refresh_linked_account(state, conversation, db, tool_mode=tool_mode)
    billing_decision = account_status_handoff(state, policy)
    if billing_decision is not None:
        return billing_decision

    max_turns = _bounded_int(
        policy.get("max_turns"), default=session.max_turns, low=1, high=10
    )
    if _support_turn_count(state) > max_turns:
        return _handoff_decision(
            policy,
            state,
            reason="turn_limit",
            response=_handoff_response(
                policy,
                default="I will pass the details I have collected to the support team.",
            ),
        )

    playbook_decision = _configured_playbook_decision(
        db,
        state,
        policy,
        conversation=conversation,
        tool_mode=tool_mode,
    )
    if playbook_decision is not None:
        return playbook_decision

    rule_decision = _configured_troubleshooting_decision(
        db,
        state,
        policy,
        conversation=conversation,
        tool_mode=tool_mode,
    )
    if rule_decision is not None:
        return rule_decision

    if _should_run_monitoring(state, policy):
        result, latency_ms = _execute_timed_tool(
            db,
            "subscriber_monitoring",
            {"subscriber_id": state.subscriber_id},
            policy=policy,
            conversation=conversation,
            tool_mode=tool_mode,
        )
        _record_tool_result(
            state, "subscriber_monitoring", result, latency_ms=latency_ms
        )
        if result["status"] == "unavailable" and _tool_failure_requires_handoff(
            policy,
            tool_key="subscriber_monitoring",
            status="unavailable",
        ):
            return _handoff_decision(
                policy,
                state,
                reason="monitoring_unavailable",
                response=_handoff_response(
                    policy,
                    default=(
                        "I could not complete the connection check right now. "
                        "I will pass the details I have collected to the support team."
                    ),
                ),
            )
        if result["status"] == "unauthorized" and _tool_failure_requires_handoff(
            policy,
            tool_key="subscriber_monitoring",
            status="unauthorized",
        ):
            return _handoff_decision(
                policy,
                state,
                reason="monitoring_unauthorized",
                response=_handoff_response(
                    policy,
                    default="I will pass this to the support team for investigation.",
                ),
            )

    if _technical_issue(state) and _monitoring_offline(state):
        state.troubleshooting_completed = _with_unique(
            state.troubleshooting_completed, "monitoring_checked"
        )

    inquiry_escalation = _inquiry_escalation_reason(state, policy)
    if inquiry_escalation is not None:
        return _handoff_decision(
            policy,
            state,
            reason=inquiry_escalation,
            response=_handoff_response(
                policy,
                default="I will pass this to the support team for investigation.",
            ),
        )

    if state.classification_requires_follow_up:
        question = _record_question(
            state,
            key="intent_clarification",
            expected_fact="intent",
            prompt=(
                state.classification_follow_up_question
                or "Could you briefly tell me what you need help with?"
            ),
            now=now,
        )
        return ConversationEngineDecision(
            action="respond",
            state=state,
            response_text=question.prompt,
            metadata={
                "reason": "classifier_clarification",
                "question_key": question.key,
                "expected_fact": question.expected_fact,
                "next_action": "ask_question",
                "response_source": "template",
            },
        )

    follow_up = _next_useful_question(state, policy, now=now)
    if follow_up is not None:
        return ConversationEngineDecision(
            action="respond",
            state=state,
            response_text=follow_up.prompt,
            metadata={
                "reason": "useful_missing_fact",
                "question_key": follow_up.key,
                "expected_fact": follow_up.expected_fact,
                "question_purpose": follow_up.purpose,
                "question_priority": follow_up.priority,
                "priority_source": follow_up.priority_source,
                "question_required": follow_up.required,
                "candidate_question_keys": list(state.candidate_question_keys),
                "effective_question_order": list(state.effective_question_order),
                "acknowledgement_required": state.acknowledgement_required,
                "tone_requirements": _inquiry_tone_requirements(state, policy),
                "answer_status": follow_up.answer_status.value,
                "next_action": "ask_question",
                "response_source": "template",
            },
        )

    if _should_handoff_after_classification(state, policy):
        return _handoff_decision(
            policy,
            state,
            reason="classified_ready_for_handoff",
            response=_handoff_response(
                policy,
                default="I have the details needed and will pass this to the right team.",
            ),
        )

    return _handoff_decision(
        policy,
        state,
        reason="unsupported_or_troubleshooting_exhausted",
        response=_handoff_response(
            policy,
            default="I will pass the details I have collected to the support team.",
        ),
    )


def persist_state(session: AiIntakeSession, state: ConversationalState) -> None:
    metadata = dict(session.metadata_ or {})
    metadata[STATE_KEY] = state.to_dict()
    session.metadata_ = metadata


def render_handoff_summary(
    state: ConversationalState,
    *,
    version: AiIntakePolicyVersion | None,
    channel: str,
    destination_team_name: str | None = None,
) -> str:
    policy = _policy(version, channel=channel)
    handoff_policy = _dict(policy.get("handoff"))
    template = str(handoff_policy.get("summary_template") or "").strip()
    values = _summary_values(
        state,
        channel=channel,
        destination_team_name=destination_team_name,
    )
    if not template:
        return _default_handoff_summary(values)
    rendered = _render_safe_template(template, values)
    return _strip_empty_summary_lines(rendered)[:2000]


def tool_catalogue_snapshot() -> list[dict[str, object]]:
    return [
        {
            "key": descriptor.key,
            "display_name": descriptor.display_name,
            "description": descriptor.description,
            "input_schema": descriptor.input_schema,
            "output_schema": descriptor.output_schema,
            "permission_requirements": descriptor.permission_requirements,
            "timeout_seconds": descriptor.timeout_seconds,
            "read_only": descriptor.read_only,
            "allowed_contexts": descriptor.allowed_contexts,
            "enabled": descriptor.enabled,
        }
        for descriptor in TOOL_CATALOG.values()
    ]


def handoff_phrase_matches(text: str, phrases: Sequence[str]) -> bool:
    """True when an operator-added handoff phrase occurs as whole words."""

    value = " ".join(str(text or "").lower().split())
    for phrase in phrases:
        clean = " ".join(str(phrase or "").lower().split())
        if clean and re.search(rf"(?<!\w){re.escape(clean)}(?!\w)", value):
            return True
    return False


def extract_facts(
    text: str, *, handoff_phrases: Sequence[str] = ()
) -> dict[str, object]:
    value = str(text or "")
    lowered = value.lower()
    facts: dict[str, object] = {}
    email = EMAIL_RE.search(value)
    if email:
        facts["registered_email"] = normalize_email_identifier(email.group(0))
    phone = PHONE_RE.search(value)
    if phone:
        facts["registered_phone"] = normalize_phone_identifier(phone.group(0))
    portal = PORTAL_RE.search(value)
    if portal:
        facts["portal_id"] = portal.group(1).strip()
    if HUMAN_RE.search(value) or handoff_phrase_matches(value, handoff_phrases):
        facts["human_requested"] = True
    if CONNECTIVITY_DOWN_RE.search(value):
        facts["connectivity_problem"] = True
        facts["connectivity_state"] = "down"
    if "slow" in lowered:
        facts["slow_internet"] = True
        facts["connectivity_problem"] = False
        facts["connectivity_state"] = "slow"
    if any(
        item in lowered for item in ("intermittent", "keeps dropping", "on and off")
    ):
        facts["connection_pattern"] = "intermittent"
        facts["connectivity_state"] = "intermittent"
    elif any(item in lowered for item in ("all the time", "constantly", "constant")):
        facts["connection_pattern"] = "constant"
    if any(
        item in lowered for item in ("all devices", "every device", "all my devices")
    ):
        facts["device_scope"] = "all_devices"
    elif any(
        item in lowered for item in ("one device", "only my phone", "only my laptop")
    ):
        facts["device_scope"] = "one_device"
    has_wifi = "wi-fi" in lowered or "wifi" in lowered or "wireless" in lowered
    has_ethernet = any(item in lowered for item in ("ethernet", "wired", "cable"))
    if has_wifi and has_ethernet:
        facts["connection_medium"] = "both"
    elif has_wifi:
        facts["connection_medium"] = "wifi"
    elif has_ethernet:
        facts["connection_medium"] = "ethernet"
    if any(
        item in lowered
        for item in (
            "suspend",
            "suspended",
            "suspending",
            "disconnect",
            "disconnected",
            "barred",
        )
    ):
        facts["account_status_problem"] = True
    if any(
        item in lowered
        for item in (
            "outstanding bill",
            "outstanding balance",
            "what bill",
            "which bill",
            "why are you charging",
        )
    ):
        facts["billing_dispute"] = True
    if "office account" in lowered or "company account" in lowered:
        facts["organization_account"] = True
    if "restart" in lowered or "reboot" in lowered:
        facts["router_restarted"] = True
        facts["restart_attempted"] = True
    shorthand_duration = DURATION_SHORTHAND_RE.search(value)
    if shorthand_duration:
        count = int(shorthand_duration.group("count"))
        raw_unit = shorthand_duration.group("unit").lower()
        unit = (
            "day"
            if raw_unit.startswith("d")
            else "hour"
            if raw_unit.startswith("h")
            else "week"
        )
        bounded = (
            (unit == "hour" and count <= 168)
            or (unit == "day" and count <= 365)
            or (unit == "week" and count <= 52)
        )
        issue_started_when = (
            f"for {count} {unit}{'' if count == 1 else 's'}" if bounded else None
        )
    elif re.search(r"\bsince\s+yesterday\b", value, re.I):
        issue_started_when = "since yesterday"
    else:
        outage_context = OUTAGE_CONTEXT_RE.search(value)
        issue_started_when = (
            outage_context.group(0).strip()[:80] if outage_context else None
        )
    if issue_started_when:
        facts["outage_context"] = issue_started_when
        facts["issue_started_when"] = issue_started_when
    if (
        "router is on" in lowered
        or "router on" in lowered
        or "powered on" in lowered
        or "router is powered" in lowered
        or "router powered" in lowered
    ):
        facts["router_powered"] = True
    if "los" in lowered and "red" in lowered:
        if any(item in lowered for item in ("not red", "isn't red", "is not red")):
            facts["los_red"] = False
            facts["los_state"] = "not_red"
        else:
            facts["los_red"] = True
            facts["los_state"] = "red"
    if any(item in lowered for item in ("router is off", "router off", "not powered")):
        facts["router_powered"] = False
    speed = SPEED_TEST_RE.search(value)
    if speed:
        facts["speed_test_download_mbps"] = float(speed.group("down"))
        if speed.group("up"):
            facts["speed_test_upload_mbps"] = float(speed.group("up"))
    if "actually" in lowered and "slow" in lowered and "works" in lowered:
        facts["connectivity_problem"] = False
        facts["slow_internet"] = True
        facts["connectivity_state"] = "slow"
    return facts


def is_greeting_only(text: str) -> bool:
    """Return true only for a short, bounded greeting with no support content."""

    normalized = " ".join(str(text or "").strip().split())
    return bool(
        normalized and len(normalized) <= 40 and GREETING_ONLY_RE.fullmatch(normalized)
    )


def detect_affect(
    text: str, *, state: ConversationalState | None = None
) -> AiIntakeAffectAssessment:
    """Return only bounded affect directly supported by message/context evidence."""

    value = " ".join(str(text or "").split())
    high = bool(HIGH_FRUSTRATION_RE.search(value))
    moderate = bool(MODERATE_FRUSTRATION_RE.search(value))
    repeated_failed_steps = bool(REPEATED_FAILURE_RE.search(value)) and bool(
        re.search(r"\b(?:restart|reboot|tried|checked|called|reported)\b", value, re.I)
    )
    prior_failed_interaction = bool(PRIOR_INTERACTION_RE.search(value))
    repeated_complaint = bool(
        re.search(
            r"\b(?:again|still|fed\s+up|keeps? happening|not fixed)\b", value, re.I
        )
    ) and bool(state and (len(state.customer_statements) > 1 or state.turn_count > 1))
    frustration = (
        AiIntakeAffectLevel.high
        if high
        else AiIntakeAffectLevel.moderate
        if moderate or repeated_failed_steps or repeated_complaint
        else AiIntakeAffectLevel.none
    )
    agitation = (
        AiIntakeAffectLevel.high
        if high
        and bool(re.search(r"\b(?:furious|enraged|fuck(?:ing|ed)?)\b", value, re.I))
        else AiIntakeAffectLevel.moderate
        if high or moderate
        else AiIntakeAffectLevel.none
    )
    sources: list[AiIntakeAffectSource] = []
    if (
        frustration is not AiIntakeAffectLevel.none
        or agitation is not AiIntakeAffectLevel.none
        or repeated_failed_steps
        or prior_failed_interaction
    ):
        sources.append(AiIntakeAffectSource.deterministic)
    if repeated_complaint:
        sources.append(AiIntakeAffectSource.conversation_context)
    return AiIntakeAffectAssessment(
        frustration_level=frustration,
        agitation_level=agitation,
        repeated_complaint=repeated_complaint,
        repeated_failed_steps=repeated_failed_steps,
        prior_failed_interaction=prior_failed_interaction,
        sources=tuple(sources),
    )


def _merge_affect(
    state: ConversationalState,
    affect: AiIntakeAffectAssessment,
    *,
    fresh_signal: bool,
) -> None:
    state.frustration_level = max(
        state.frustration_level, affect.frustration_level, key=_affect_rank
    )
    state.agitation_level = max(
        state.agitation_level, affect.agitation_level, key=_affect_rank
    )
    state.repeated_complaint = state.repeated_complaint or affect.repeated_complaint
    state.repeated_failed_steps = (
        state.repeated_failed_steps or affect.repeated_failed_steps
    )
    state.prior_failed_interaction = (
        state.prior_failed_interaction or affect.prior_failed_interaction
    )
    for source in affect.sources:
        state.affect_sources = _with_unique(state.affect_sources, source.value)
    current_requires_ack = any(
        _affect_rank(level) >= _affect_rank(AiIntakeAffectLevel.moderate)
        for level in (affect.frustration_level, affect.agitation_level)
    )
    if fresh_signal and current_requires_ack:
        state.frustration_acknowledged = False
    state.acknowledgement_required = (
        any(
            _affect_rank(level) >= _affect_rank(AiIntakeAffectLevel.moderate)
            for level in (state.frustration_level, state.agitation_level)
        )
        and not state.frustration_acknowledged
    )


def _affect_rank(level: AiIntakeAffectLevel) -> int:
    return {
        AiIntakeAffectLevel.none: 0,
        AiIntakeAffectLevel.mild: 1,
        AiIntakeAffectLevel.moderate: 2,
        AiIntakeAffectLevel.high: 3,
    }[level]


def _meaningful_understanding_facts(
    facts: AiIntakeExtractedFacts,
) -> dict[str, object]:
    values = facts.model_dump(mode="json", exclude_none=True)
    meaningful: dict[str, object] = {}
    for key, value in values.items():
        if value in {"unknown", ""} or (key == "human_requested" and value is False):
            continue
        meaningful[key] = value
    return meaningful


def execute_tool(
    db: Session,
    key: str,
    inputs: dict[str, object],
    *,
    policy: dict[str, object],
    conversation: InboxConversation | None = None,
    tool_mode: str = "live_read_only",
) -> dict[str, object]:
    descriptor = TOOL_CATALOG.get(key)
    if descriptor is None or not descriptor.enabled:
        return {"status": "unavailable", "reason": "tool_not_registered"}
    if not _tool_enabled(policy, key):
        return {"status": "unauthorized", "reason": "tool_disabled_by_policy"}
    if tool_mode == "simulation":
        configured_results = policy.get("simulated_tool_results")
        if isinstance(configured_results, dict):
            configured = configured_results.get(key)
            if isinstance(configured, dict):
                return dict(configured)
        return _simulated_tool_result(key, inputs)
    if key == "customer_lookup":
        return _customer_lookup(db, inputs, conversation=conversation)
    if key == "subscriber_monitoring":
        return _subscriber_monitoring(db, inputs)
    return {"status": "unavailable", "reason": "tool_not_implemented"}


def _execute_timed_tool(
    db: Session,
    key: str,
    inputs: dict[str, object],
    *,
    policy: dict[str, object],
    conversation: InboxConversation | None = None,
    tool_mode: str = "live_read_only",
) -> tuple[dict[str, object], int]:
    started = time.perf_counter()
    result = execute_tool(
        db,
        key,
        inputs,
        policy=policy,
        conversation=conversation,
        tool_mode=tool_mode,
    )
    return result, max(0, int((time.perf_counter() - started) * 1000))


def _simulated_tool_result(key: str, inputs: dict[str, object]) -> dict[str, object]:
    if key == "customer_lookup":
        identifier_value = str(inputs.get("identifier_value") or "").strip()
        if not identifier_value:
            return {"status": "not_found", "simulated": True}
        return {
            "status": "found",
            "subscriber_id": "00000000-0000-0000-0000-000000000001",
            "account_name": "Preview customer",
            "account_number": identifier_value,
            "reseller_id": inputs.get("reseller_id") or None,
            "subscriber_status": "preview",
            "simulated": True,
        }
    if key == "subscriber_monitoring":
        return {
            "status": "available",
            "radius_observation": {
                "source": "network.radius_sessions",
                "state": "offline",
                "active_session_count": 0,
                "framed_ip_addresses": [],
                "observed_at": None,
            },
            "ont_observations": [
                {
                    "source": "network.ont_runtime_status",
                    "reference": "preview-ont",
                    "serial_number": None,
                    "effective_state": "offline",
                }
            ],
            "simulated": True,
        }
    return {"status": "unavailable", "reason": "simulation_not_available"}


def _customer_lookup(
    db: Session,
    inputs: dict[str, object],
    *,
    conversation: InboxConversation | None,
) -> dict[str, object]:
    """Resolve a typed identifier to an unverified account claim.

    The result is a claim only.  The conversation is linked later, by the
    contact-resolution owner, and only after the sender confirms the account
    name or the reseller ownership check below passes.
    """
    if conversation is None:
        return {"status": "unavailable", "reason": "trusted_context_required"}
    identifier_type = str(inputs.get("identifier_type") or "").strip()
    identifier_value = str(inputs.get("identifier_value") or "").strip()
    if not identifier_type or not identifier_value:
        return {"status": "unavailable", "reason": "missing_identifier"}
    identifier_kind = _IDENTIFIER_KIND_BY_FIELD.get(identifier_type)
    if identifier_kind is None:
        return {"status": "unauthorized", "reason": "identifier_not_permitted"}
    try:
        result = find_claimed_account(
            db,
            ClaimedAccountQuery(
                context=_support_read_context(conversation),
                identifier_kind=identifier_kind,
                identifier_value=identifier_value,
                reseller_id=coerce_uuid(inputs.get("reseller_id")),
            ),
        )
    except SQLAlchemyError:
        raise
    except Exception:
        return {"status": "unavailable", "reason": "lookup_failed"}
    if result.status is not ClaimedAccountStatus.found or result.account is None:
        return {"status": result.status.value}
    return {
        "status": result.status.value,
        "subscriber_id": str(result.account.subscriber_id),
        "account_name": result.account.account_name,
        "account_number": result.account.account_number,
        "reseller_id": (
            str(result.account.reseller_id) if result.account.reseller_id else None
        ),
        "subscriber_status": result.account.subscriber_status,
    }


def _subscriber_monitoring(db: Session, inputs: dict[str, object]) -> dict[str, object]:
    subscriber_id = coerce_uuid(inputs.get("subscriber_id"))
    if subscriber_id is None:
        return {"status": "unavailable", "reason": "subscriber_required"}
    try:
        projection = support_monitoring.project_support_monitoring(
            db,
            support_monitoring.SupportMonitoringQuery(
                subscriber_id=subscriber_id,
                authorized=True,
            ),
        )
    except Exception:
        return {"status": "unavailable", "reason": "monitoring_query_failed"}
    result: dict[str, object] = {"status": projection.status.value}
    if projection.radius is not None:
        result["radius_observation"] = {
            "source": projection.radius.source,
            "state": projection.radius.state,
            "active_session_count": projection.radius.active_session_count,
            "framed_ip_addresses": list(projection.radius.framed_ip_addresses),
            "observed_at": (
                projection.radius.observed_at.isoformat()
                if projection.radius.observed_at is not None
                else None
            ),
        }
    if projection.onts:
        result["ont_observations"] = [
            {
                "source": observation.source,
                "reference": observation.reference,
                "serial_number": observation.serial_number,
                "effective_state": observation.effective_state,
            }
            for observation in projection.onts
        ]
    diagnoses = _connection_diagnoses(db, subscriber_id)
    if diagnoses:
        result["connection_diagnosis"] = diagnoses
    return result


def _connection_diagnoses(
    db: Session, subscriber_id: object
) -> list[dict[str, object]]:
    """The portal's own customer-safe diagnosis for each active service.

    This is the only source the assistant may use to explain the cause of a
    fault, so the chat can never say more than, or differ from, the portal.
    """

    from app.services import portal_account_health

    resolved = coerce_uuid(subscriber_id)
    if resolved is None:
        return []
    try:
        diagnoses = portal_account_health.project_support_connection_diagnosis(
            db, resolved
        )
    except SQLAlchemyError:
        # A database failure invalidates the owner transaction; it must reach
        # the owner command rather than become a missing diagnosis.
        raise
    except Exception:
        logger.warning(
            "ai intake connection diagnosis unavailable",
            extra={
                "event": "ai_intake_connection_diagnosis_unavailable",
                "subscriber_id": str(resolved),
            },
        )
        return []
    return [
        {
            "state": item.state,
            "headline": item.headline,
            "message": item.message,
            "advice": item.advice,
            "area_outage": item.area_outage,
            "checked_at": item.checked_at.isoformat(),
        }
        for item in diagnoses
    ]


#: Rules a version runs when it has never saved any. The policy editor shows
#: them, so saving the editor keeps them unless the admin removes them.
DEFAULT_TROUBLESHOOTING_RULES: tuple[dict[str, object], ...] = (
    {
        "condition": {"fact": "los_red", "equals": True},
        "action": "handoff",
        "reason": "red_los",
        "response": (
            "Thanks for confirming. A red LOS light usually needs "
            "technical support, so I will pass this to the team now."
        ),
    },
)
#: Facts the deterministic extractor records that a rule condition may test,
#: in addition to the classifier fact keys in SAFE_FALLBACK_QUESTION_COPY.
EXTRACTED_CONDITION_FACT_KEYS: tuple[str, ...] = (
    "connectivity_problem",
    "connectivity_state",
    "slow_internet",
    "los_red",
    "router_restarted",
    "speed_test_download_mbps",
    "speed_test_upload_mbps",
    "account_status_problem",
    "billing_dispute",
    "organization_account",
)


def _policy(
    version: AiIntakePolicyVersion | None, *, channel: str | None = None
) -> dict[str, object]:
    metadata = dict(version.metadata_ or {}) if version is not None else {}
    policy = dict(metadata.get("conversation_policy") or {})
    conversation_templates = _dict(metadata.get("conversation_templates"))
    standard_handoff = str(conversation_templates.get("standard_handoff") or "").strip()
    policy["tools"] = metadata.get("tools") or policy.get("tools") or {}
    policy["direct_question_templates"] = {
        key: str(conversation_templates.get(key) or "").strip()
        for key in ("direct_ai_question", "direct_human_question")
    }
    policy["intent_definitions"] = (
        (version.intent_definitions if version is not None else None)
        or metadata.get("intent_definitions")
        or policy.get("intent_definitions")
        or []
    )
    policy["business_tone"] = str(
        (version.business_tone if version is not None else None)
        or metadata.get("business_tone")
        or policy.get("business_tone")
        or ""
    ).strip()
    policy["approved_isp_information"] = str(
        (version.approved_isp_information if version is not None else None)
        or metadata.get("approved_isp_information")
        or policy.get("approved_isp_information")
        or ""
    ).strip()
    for key in PLAYBOOK_POLICY_KEYS:
        if key not in policy and isinstance(metadata.get(key), list):
            policy[key] = metadata[key]
    if "inquiry_plans" not in policy and isinstance(
        metadata.get("inquiry_plans"), list
    ):
        policy["inquiry_plans"] = metadata["inquiry_plans"]
    if channel:
        overrides = _dict(metadata.get("channel_overrides"))
        channel_override = _dict(overrides.get(channel))
        for key in CHANNEL_OVERRIDE_KEYS:
            if key in channel_override:
                policy[key] = channel_override[key]
    policy["permitted_identifiers"] = (
        metadata.get("permitted_identifiers")
        or policy.get("permitted_identifiers")
        or DEFAULT_IDENTIFIER_REQUEST_ORDER
    )
    policy["require_identity_before_tools"] = bool(
        policy.get("require_identity_before_tools", True)
    )
    handoff_policy = _dict(policy.get("handoff"))
    policy["handoff"] = {
        "customer_message": str(
            handoff_policy.get("customer_message") or standard_handoff
        ).strip(),
        "summary_template": str(handoff_policy.get("summary_template") or "").strip(),
        "announce_destination": bool(handoff_policy.get("announce_destination")),
    }
    if "troubleshooting_rules" not in policy:
        policy["troubleshooting_rules"] = [
            dict(rule) for rule in DEFAULT_TROUBLESHOOTING_RULES
        ]
    policy["resolved_message"] = (
        " ".join(str(conversation_templates.get("resolved_message") or "").split())[
            :RESOLVED_MESSAGE_MAX_CHARS
        ]
        or DEFAULT_RESOLVED_MESSAGE
    )
    policy["fact_questions"] = normalized_fact_questions(policy.get("fact_questions"))
    policy["identity_lookup_limit"] = _bounded_int(
        policy.get("identity_lookup_limit"),
        default=IDENTITY_LOOKUP_LIMIT,
        low=1,
        high=IDENTITY_LOOKUP_LIMIT_MAX,
    )
    policy["additional_handoff_phrases"] = list(
        normalized_handoff_phrases(policy.get("additional_handoff_phrases"))
    )
    return policy


def normalized_fact_questions(raw: object) -> dict[str, dict[str, str]]:
    """Operator wording per fact key, bounded; unknown keys are dropped."""

    if not isinstance(raw, Mapping):
        return {}
    result: dict[str, dict[str, str]] = {}
    for key, value in raw.items():
        fact_key = str(key or "").strip()
        if fact_key not in SAFE_FALLBACK_QUESTION_COPY or not isinstance(
            value, Mapping
        ):
            continue
        entry = {
            "question": " ".join(str(value.get("question") or "").split())[
                :FACT_QUESTION_MAX_CHARS
            ],
            "purpose": " ".join(str(value.get("purpose") or "").split())[
                :FACT_PURPOSE_MAX_CHARS
            ],
        }
        if entry["question"] or entry["purpose"]:
            result[fact_key] = entry
    return result


def normalized_handoff_phrases(raw: object) -> tuple[str, ...]:
    phrases: list[str] = []
    for item in _list(raw):
        clean = " ".join(str(item or "").lower().split())
        if (
            HANDOFF_PHRASE_MIN_CHARS <= len(clean) <= HANDOFF_PHRASE_MAX_CHARS
            and clean not in phrases
        ):
            phrases.append(clean)
    return tuple(phrases[:HANDOFF_PHRASES_MAX_COUNT])


def fact_question(policy: Mapping[str, object], key: str) -> str:
    """The wording used when the question can't be composed: policy first."""

    configured = _dict(_dict(policy.get("fact_questions")).get(key))
    return str(configured.get("question") or "") or SAFE_FALLBACK_QUESTION_COPY.get(
        key, ""
    )


def fact_purpose(policy: Mapping[str, object], key: str) -> str:
    """What the question must establish: policy first, then the default."""

    configured = _dict(_dict(policy.get("fact_questions")).get(key))
    return str(configured.get("purpose") or "") or DEFAULT_FACT_PURPOSES.get(key, "")


def _handoff_phrases(policy: Mapping[str, object]) -> tuple[str, ...]:
    return normalized_handoff_phrases(policy.get("additional_handoff_phrases"))


def _identity_lookup_limit(policy: Mapping[str, object]) -> int:
    return _bounded_int(
        policy.get("identity_lookup_limit"),
        default=IDENTITY_LOOKUP_LIMIT,
        low=1,
        high=IDENTITY_LOOKUP_LIMIT_MAX,
    )


def refresh_linked_account(
    state: ConversationalState,
    conversation: InboxConversation,
    db: Session,
    *,
    tool_mode: str = "live_read_only",
) -> None:
    # Simulations use only the account already supplied by their fixture.
    if tool_mode == "simulation":
        if state.subscriber_id is None and conversation.subscriber_id is not None:
            state.subscriber_id = str(conversation.subscriber_id)
        return
    result = resolve_customer_identity(
        db,
        CustomerIdentityQuery(
            context=_support_read_context(conversation),
            identifier_kind=CustomerIdentifierKind.inbox_linked,
        ),
    )
    customer = result.customer
    current_id = str(customer.subscriber_id) if customer else None
    if state.subscriber_id != current_id or (
        current_id is None and state.monitoring_results
    ):
        state.monitoring_results.clear()
        state.tool_executions.clear()
        state.tool_errors.clear()
        state.troubleshooting_completed.clear()
        state.claimed_account.clear()
        state.identity_link_request.clear()
        state.identity_stage = IDENTITY_STAGE_NOT_STARTED
        state.identity_outcome = None
    state.subscriber_id = current_id
    state.portal_id = customer.account_number if customer else None
    if result.status is not CustomerIdentityStatus.found or customer is None:
        state.service_account_identity.clear()
        return
    state.service_account_identity = {
        "subscriber_id": state.subscriber_id,
        "display_name": customer.display_name,
        "subscriber_status": customer.status,
    }


def _support_read_context(conversation: InboxConversation) -> SupportReadContext:
    """Build owner input from the trusted Team Inbox runtime context, never AI output."""
    return SupportReadContext(
        conversation_id=conversation.id,
        actor_person_id=None,
        can_read_support_context=True,
    )


def _merge_facts(state: ConversationalState, facts: dict[str, object]) -> None:
    for key, value in facts.items():
        if key in _IDENTIFIER_KIND_BY_FIELD:
            continue
        if key == "human_requested":
            if value:
                state.human_requested = True
        else:
            state.collected_facts[key] = value
    connectivity_state = str(facts.get("connectivity_state") or "")
    if connectivity_state == "working":
        state.collected_facts["connectivity_problem"] = False
        state.collected_facts["slow_internet"] = False
    elif connectivity_state == "slow":
        state.collected_facts["connectivity_problem"] = False
        state.collected_facts["slow_internet"] = True
    elif connectivity_state == "down":
        state.collected_facts["connectivity_problem"] = True
        state.collected_facts["slow_internet"] = False


def _resolve_classifier_attempt(
    *,
    classification: AiIntakeClassification | None,
    classifier_attempt: AiClassifierAttempt | None,
    retry_limit: int,
) -> AiClassifierAttempt:
    if classifier_attempt is not None:
        if classifier_attempt.status is AiClassifierAttemptStatus.accepted:
            if classification is not None:
                return classifier_attempt
            return AiClassifierAttempt(
                status=AiClassifierAttemptStatus.no_accepted_intent,
                reason=AiIntakeReason.classifier_unavailable,
                failure_kind=AiClassifierFailureKind.no_accepted_intent,
                retry_count=max(1, classifier_attempt.retry_count),
                retry_limit=classifier_attempt.retry_limit,
                retries_exhausted=classifier_attempt.retry_limit == 0,
                provider=classifier_attempt.provider,
                model=classifier_attempt.model,
            )
        if classifier_attempt.status is not AiClassifierAttemptStatus.not_attempted:
            return classifier_attempt
    if classification is not None:
        return AiClassifierAttempt(
            status=AiClassifierAttemptStatus.accepted,
            retry_limit=retry_limit,
        )
    return AiClassifierAttempt(
        status=AiClassifierAttemptStatus.unavailable,
        reason=AiIntakeReason.classifier_unavailable,
        failure_kind=AiClassifierFailureKind.classifier_unavailable,
        retry_count=1,
        retry_limit=retry_limit,
        retries_exhausted=retry_limit == 0,
    )


def classifier_attempt_unavailable(attempt: AiClassifierAttempt) -> bool:
    return attempt.status in {
        AiClassifierAttemptStatus.invalid_output,
        AiClassifierAttemptStatus.unavailable,
        AiClassifierAttemptStatus.no_accepted_intent,
    }


def _merge_classifier_attempt(
    state: ConversationalState, attempt: AiClassifierAttempt
) -> None:
    state.classifier_attempt_status = attempt.status
    state.classifier_failure_reason = attempt.reason
    state.classifier_failure_kind = attempt.failure_kind
    state.classifier_retry_count = attempt.retry_count
    state.classifier_retry_limit = attempt.retry_limit
    state.classifier_retries_exhausted = attempt.retries_exhausted
    if classifier_attempt_unavailable(attempt):
        state.classification_requires_follow_up = not attempt.retries_exhausted
        state.classification_follow_up_question = None


def _classifier_unavailable_question(
    version: AiIntakePolicyVersion | None,
) -> str:
    allow_category_menu = category_menu_clarification_enabled(version)
    raw = version.clarification_questions if version is not None else None
    if isinstance(raw, list | tuple) and raw:
        question = str(raw[0] or "").strip()
        if question:
            if question == GENERIC_FOLLOW_UP_QUESTION and not allow_category_menu:
                return NATURAL_CLARIFICATION_QUESTION
            return question[:300]
    return DEFAULT_CLARIFICATION_QUESTIONS[0]


def category_menu_clarification_enabled(
    version: AiIntakePolicyVersion | None,
) -> bool:
    metadata = dict(version.metadata_ or {}) if version is not None else {}
    conversation_policy = metadata.get("conversation_policy")
    return bool(
        isinstance(conversation_policy, Mapping)
        and conversation_policy.get("allow_category_menu_clarification")
    )


def classifier_unavailable_decision(
    *,
    state: ConversationalState,
    policy: dict[str, object],
    classifier_attempt: AiClassifierAttempt,
    question: str,
    now: datetime,
) -> ConversationEngineDecision:
    if classifier_attempt.retries_exhausted:
        return _handoff_decision(
            policy,
            state,
            reason=AiIntakeReason.classifier_unavailable_after_retries.value,
            response=_handoff_response(
                policy,
                default=(
                    "I could not reliably understand the request after the "
                    "available clarification attempts, so I will pass it to "
                    "the support team."
                ),
            ),
        )
    fact_path = _deterministic_support_path(state)
    if fact_path is not None:
        state.current_intent, state.category = fact_path
        clarification = _next_useful_question(state, policy, now=now)
        if clarification is not None:
            return ConversationEngineDecision(
                action="respond",
                state=state,
                response_text=clarification.prompt,
                metadata={
                    "reason": AiIntakeReason.classifier_unavailable.value,
                    "classifier_attempt_status": classifier_attempt.status.value,
                    "classifier_failure_kind": (
                        classifier_attempt.failure_kind.value
                        if classifier_attempt.failure_kind is not None
                        else None
                    ),
                    "classifier_retry_count": classifier_attempt.retry_count,
                    "classifier_retry_limit": classifier_attempt.retry_limit,
                    "classifier_retries_exhausted": False,
                    "fact_driven_path": True,
                    "question_key": clarification.key,
                    "expected_fact": clarification.expected_fact,
                    "question_purpose": clarification.purpose,
                    "question_priority": clarification.priority,
                    "priority_source": clarification.priority_source,
                    "candidate_question_keys": list(state.candidate_question_keys),
                    "effective_question_order": list(state.effective_question_order),
                    "acknowledgement_required": state.acknowledgement_required,
                    "issue_acknowledgement_required": (
                        state.issue_acknowledgement_required
                    ),
                    "next_action": "ask_question",
                    "response_source": "template",
                },
            )
    clarification = _record_question(
        state,
        key="classifier_unavailable_clarification",
        expected_fact="intent",
        prompt=question,
        now=now,
    )
    return ConversationEngineDecision(
        action="respond",
        state=state,
        response_text=clarification.prompt,
        metadata={
            "reason": AiIntakeReason.classifier_unavailable.value,
            "classifier_failure_reason": (
                classifier_attempt.reason.value
                if classifier_attempt.reason is not None
                else None
            ),
            "classifier_attempt_status": classifier_attempt.status.value,
            "classifier_failure_kind": (
                classifier_attempt.failure_kind.value
                if classifier_attempt.failure_kind is not None
                else None
            ),
            "classifier_retry_count": classifier_attempt.retry_count,
            "classifier_retry_limit": classifier_attempt.retry_limit,
            "classifier_retries_exhausted": False,
            "question_key": clarification.key,
            "expected_fact": clarification.expected_fact,
            "answer_status": clarification.answer_status.value,
            "next_action": "ask_question",
            "response_source": "template",
        },
    )


def _deterministic_support_path(
    state: ConversationalState,
) -> tuple[str, str] | None:
    connectivity_state = str(state.collected_facts.get("connectivity_state") or "")
    category = {
        "down": "no_internet",
        "slow": "slow_internet",
        "intermittent": "intermittent_connection",
    }.get(connectivity_state)
    if category is None:
        return None
    return "technical_support", category


def _refresh_issue_acknowledgement_requirement(state: ConversationalState) -> None:
    state.issue_acknowledgement_required = bool(
        not state.issue_acknowledged
        and (
            _deterministic_support_path(state) is not None
            or (state.category or "")
            in {
                "no_internet",
                "slow_internet",
                "intermittent_connection",
                "router_issue",
            }
        )
    )


def _reset_turn_planner_evidence(state: ConversationalState) -> None:
    state.candidate_question_keys = []
    state.effective_question_order = []
    state.selected_question_key = None
    state.selected_question_priority = None
    state.selected_priority_source = None


def _merge_classification(
    state: ConversationalState, classification: AiIntakeClassification | None
) -> None:
    if classification is None:
        return
    next_intent = classification.intent.value
    if state.current_intent and state.current_intent != next_intent:
        state.previous_intent = state.current_intent
    next_category = classification.category.value
    issue_changed = bool(
        (state.current_intent and state.current_intent != next_intent)
        or (state.category and state.category != next_category)
    )
    state.current_intent = next_intent
    state.category = next_category
    if issue_changed:
        state.acknowledged_issue_key = None
        state.issue_acknowledged = False
    state.confidence = classification.confidence
    state.classification_requires_follow_up = classification.requires_follow_up
    state.classification_follow_up_question = classification.follow_up_question
    _merge_facts(state, _meaningful_understanding_facts(classification.message_facts))
    _merge_affect(state, classification.message_affect, fresh_signal=True)


@dataclass(frozen=True, slots=True)
class QuestionCandidate:
    key: str
    expected_fact: str
    purpose: str
    priority: int
    priority_source: str
    required: bool
    fallback_prompt: str


def _canonical_fact_key(field: str) -> str:
    return {
        "outage_context": "issue_started_when",
        "los_status": "los_state",
        "router_restarted": "restart_attempted",
    }.get(field, field)


def _fact_is_known(state: ConversationalState, field: str) -> bool:
    key = _canonical_fact_key(field)
    if key in _IDENTIFIER_KIND_BY_FIELD:
        # Identifiers are satisfied by a confirmed account, not by typed text.
        return bool(state.subscriber_id)
    value = state.collected_facts.get(key)
    return value not in (None, "", "unknown")


def _link_latest_answer(
    state: ConversationalState,
    *,
    latest_body: str,
    latest_facts: dict[str, object],
    now: datetime,
) -> None:
    pending = next(
        (
            question
            for question in reversed(state.question_history)
            if question.answer_status
            in {AiIntakeAnswerStatus.pending, AiIntakeAnswerStatus.unclear}
        ),
        None,
    )
    if pending is None:
        return
    expected = _canonical_fact_key(pending.expected_fact)
    if _fact_is_known(state, expected) and (
        expected in latest_facts
        or pending.expected_fact in latest_facts
        or expected in _meaningful_latest_model_fact_keys(state, expected)
    ):
        pending.answer_status = (
            AiIntakeAnswerStatus.corrected
            if "actually" in latest_body.lower()
            else AiIntakeAnswerStatus.answered
        )
        pending.answered_at = now.isoformat()
        state.missing_facts = [
            item
            for item in state.missing_facts
            if _canonical_fact_key(item) != expected
        ]
        return
    lowered = latest_body.strip().lower()
    if any(
        phrase in lowered
        for phrase in ("don't know", "do not know", "not sure", "no idea")
    ):
        pending.answer_status = AiIntakeAnswerStatus.unclear
    elif any(
        phrase in lowered
        for phrase in ("rather not", "prefer not", "won't say", "will not say")
    ):
        pending.answer_status = AiIntakeAnswerStatus.declined
        pending.answered_at = now.isoformat()
    else:
        pending.answer_status = AiIntakeAnswerStatus.partially_answered


def _meaningful_latest_model_fact_keys(
    state: ConversationalState, expected: str
) -> set[str]:
    # The merged state is authoritative; this hook deliberately does not infer
    # that an unrelated sentence answered the pending question.
    return {expected} if expected == "intent" and bool(state.current_intent) else set()


def _record_question(
    state: ConversationalState,
    *,
    key: str,
    expected_fact: str,
    prompt: str,
    purpose: str = "",
    priority: int = 0,
    priority_source: str = "default_policy",
    required: bool = True,
    now: datetime,
) -> QuestionState:
    existing = next(
        (item for item in reversed(state.question_history) if item.key == key), None
    )
    if existing is not None:
        existing.attempts = min(2, existing.attempts + 1)
        existing.answer_status = AiIntakeAnswerStatus.pending
        existing.asked_at = now.isoformat()
        existing.prompt = prompt
        existing.purpose = purpose or existing.purpose
        existing.priority = priority or existing.priority
        existing.priority_source = priority_source or existing.priority_source
        existing.required = required
        state.selected_question_key = existing.key
        state.selected_question_priority = existing.priority
        state.selected_priority_source = existing.priority_source
        return existing
    question = QuestionState(
        key=key,
        expected_fact=expected_fact,
        prompt=prompt,
        purpose=purpose,
        priority=priority,
        priority_source=priority_source,
        required=required,
        asked_at=now.isoformat(),
    )
    state.question_history.append(question)
    state.already_requested_fields = _with_unique(
        state.already_requested_fields, expected_fact
    )
    state.missing_facts = _with_unique(state.missing_facts, expected_fact)
    state.clarification_count += 1
    state.selected_question_key = question.key
    state.selected_question_priority = question.priority
    state.selected_priority_source = question.priority_source
    return question


def _matching_inquiry_plan(
    state: ConversationalState, policy: dict[str, object]
) -> tuple[dict[str, object] | None, str]:
    configured_plans = policy.get("inquiry_plans")
    if isinstance(configured_plans, list):
        matches = [
            _dict(raw)
            for raw in configured_plans
            if isinstance(raw, dict)
            and str(raw.get("intent") or "") == str(state.current_intent or "unknown")
            and str(raw.get("category") or "") in {"", str(state.category or "")}
        ]
        matches.sort(
            key=lambda item: bool(str(item.get("category") or "")), reverse=True
        )
        selected = matches[0] if matches else None
        return selected, str((selected or {}).get("_priority_source") or "playbook")
    return None, "default_policy"


def _has_explicit_inquiry_policy(policy: Mapping[str, object]) -> bool:
    return "inquiry_plans" in policy


def _inquiry_tone_requirements(
    state: ConversationalState, policy: dict[str, object]
) -> str:
    plan, _source = _matching_inquiry_plan(state, policy)
    return str((plan or {}).get("tone_requirements") or "").strip()[:500]


def _inquiry_escalation_reason(
    state: ConversationalState, policy: dict[str, object]
) -> str | None:
    plan, _source = _matching_inquiry_plan(state, policy)
    for raw in _list((plan or {}).get("escalation_conditions")):
        item = _dict(raw)
        condition = _dict(item.get("condition")) or item
        if _condition_matches(state, condition):
            return str(item.get("reason") or "inquiry_plan_escalation")[:120]
    return None


def _question_candidates(
    state: ConversationalState, policy: dict[str, object]
) -> tuple[QuestionCandidate, ...]:
    plan, source = _matching_inquiry_plan(state, policy)
    raw_facts = plan.get("facts") if plan is not None else None
    candidates: list[QuestionCandidate] = []
    if isinstance(raw_facts, list):
        for index, raw in enumerate(raw_facts):
            item = _dict(raw)
            key = _canonical_fact_key(str(item.get("key") or item.get("field") or ""))
            purpose = str(item.get("purpose") or fact_purpose(policy, key) or "")
            if not key or not purpose or key not in SAFE_FALLBACK_QUESTION_COPY:
                continue
            when = item.get("when")
            if isinstance(when, dict) and not _condition_matches(state, when):
                continue
            skip_when = item.get("skip_when")
            if isinstance(skip_when, dict) and _condition_matches(state, skip_when):
                continue
            candidates.append(
                QuestionCandidate(
                    key=key,
                    expected_fact=key,
                    purpose=purpose[:500],
                    priority=_bounded_int(
                        item.get("priority"),
                        default=max(1, 100 - index),
                        low=0,
                        high=1000,
                    ),
                    priority_source=source,
                    required=bool(item.get("required", True)),
                    fallback_prompt=str(
                        item.get("fallback_prompt") or fact_question(policy, key)
                    )[:800],
                )
            )
        return tuple(sorted(candidates, key=lambda item: -item.priority))

    # Once a version declares inquiry_plans, absence is itself policy. Do not
    # silently resurrect legacy required fields or implementation defaults.
    if _has_explicit_inquiry_policy(policy):
        return ()

    # Backward-compatible policy versions keep their declared required-field
    # order. This path is lower authority than inquiry_plans and above defaults.
    for raw in _enabled_intent_definitions(policy):
        definition = _dict(raw)
        if str(definition.get("intent") or definition.get("key") or "") != str(
            state.current_intent or ""
        ):
            continue
        required_fields = _list(definition.get("required_fields"))
        for index, raw_field in enumerate(required_fields):
            key = _canonical_fact_key(str(raw_field).strip())
            if key not in SAFE_FALLBACK_QUESTION_COPY:
                continue
            candidates.append(
                QuestionCandidate(
                    key=key,
                    expected_fact=key,
                    purpose=fact_purpose(policy, key),
                    priority=max(1, len(required_fields) - index),
                    priority_source="required_fields",
                    required=True,
                    fallback_prompt=fact_question(policy, key),
                )
            )
        if candidates:
            return tuple(candidates)
    defaults = [
        item
        for item in DEFAULT_INQUIRY_PLANS
        if str(item.get("intent") or "") == str(state.current_intent or "unknown")
        and str(item.get("category") or "") in {"", str(state.category or "")}
    ]
    defaults.sort(key=lambda item: bool(str(item.get("category") or "")), reverse=True)
    if not defaults:
        return ()
    default_policy = {
        **policy,
        "inquiry_plans": [{**dict(defaults[0]), "_priority_source": "default_policy"}],
    }
    return _question_candidates(state, default_policy)


def _next_useful_question(
    state: ConversationalState, policy: dict[str, object], *, now: datetime
) -> QuestionState | None:
    candidates = _question_candidates(state, policy)
    state.effective_question_order = [
        {
            "key": candidate.key,
            "priority": candidate.priority,
            "source": candidate.priority_source,
            "required": candidate.required,
        }
        for candidate in candidates
    ]
    state.candidate_question_keys = [
        candidate.key
        for candidate in candidates
        if not _fact_is_known(state, candidate.expected_fact)
    ]
    pending = next(
        (
            question
            for question in reversed(state.question_history)
            if question.answer_status
            in {
                AiIntakeAnswerStatus.pending,
                AiIntakeAnswerStatus.unclear,
                AiIntakeAnswerStatus.partially_answered,
            }
        ),
        None,
    )
    if pending is not None and not _fact_is_known(state, pending.expected_fact):
        if pending.attempts < 2 and pending.answer_status in {
            AiIntakeAnswerStatus.unclear,
            AiIntakeAnswerStatus.partially_answered,
        }:
            retry = _record_question(
                state,
                key=pending.key,
                expected_fact=pending.expected_fact,
                prompt=pending.prompt,
                purpose=pending.purpose,
                priority=pending.priority,
                priority_source=pending.priority_source,
                required=pending.required,
                now=now,
            )
            state.selected_question_key = retry.key
            state.selected_question_priority = retry.priority
            state.selected_priority_source = retry.priority_source
            return retry
        if pending.answer_status is AiIntakeAnswerStatus.pending:
            state.selected_question_key = pending.key
            state.selected_question_priority = pending.priority
            state.selected_priority_source = pending.priority_source
            return pending
    for candidate in candidates:
        if _fact_is_known(state, candidate.expected_fact):
            continue
        prior = next(
            (
                item
                for item in reversed(state.question_history)
                if item.key == candidate.key
            ),
            None,
        )
        if prior is not None and (
            prior.attempts >= 2 or prior.answer_status is AiIntakeAnswerStatus.declined
        ):
            continue
        state.selected_question_key = candidate.key
        state.selected_question_priority = candidate.priority
        state.selected_priority_source = candidate.priority_source
        return _record_question(
            state,
            key=candidate.key,
            expected_fact=candidate.expected_fact,
            prompt=candidate.fallback_prompt,
            purpose=candidate.purpose,
            priority=candidate.priority,
            priority_source=candidate.priority_source,
            required=candidate.required,
            now=now,
        )
    return None


def identity_step(
    db: Session,
    *,
    state: ConversationalState,
    policy: dict[str, object],
    conversation: InboxConversation,
    latest_body: str,
    latest_facts: Mapping[str, object],
    tool_mode: str,
    now: datetime,
    account_linker: AccountLinker | None = None,
    confirmation_reply_eligible: bool = False,
) -> ConversationEngineDecision | None:
    """Identify an unlinked sender whose need is about an existing account.

    Returns a decision while identification is in progress or has failed, and
    ``None`` when no identification is needed or it has just completed, so the
    caller continues the support flow in the same turn.

    Flow (shared by both engines):

    * ask once for the first permitted identifier, offering the others;
    * look each typed identifier up as an unverified claim (at most
      ``identity_lookup_limit`` lookups per conversation, default
      ``IDENTITY_LOOKUP_LIMIT``, never above ``IDENTITY_LOOKUP_LIMIT_MAX``);
    * a reseller sender gets the Customer only if the reseller owns it, and
      may identify it by Portal ID only;
    * any other sender must confirm the account name;
    * the conversation-only link is made through ``account_linker`` *before*
      the account is treated as identified, so no account data (monitoring,
      diagnosis) is read for an account whose link is refused;
    * everything else ends in a handoff carrying only identifiers that exist.
    """

    _classify_sender(db, state, conversation)
    if state.subscriber_id or not _requires_identity_before_tools(state, policy):
        return None
    if state.identity_stage in {
        IDENTITY_STAGE_AWAITING_IDENTIFIER,
        IDENTITY_STAGE_AWAITING_CONFIRMATION,
    }:
        # The sender is answering an identity prompt; this turn is not a
        # support turn and does not count towards the policy turn limit.
        state.identity_turn_count += 1
    reseller_sender = state.sender_kind == ConversationSenderKind.reseller.value
    identifiers = _claimable_identifiers(state, policy)
    if not identifiers:
        return _identity_handoff(
            policy, state, reason="customer_identifier_not_permitted"
        )
    supplied = _supplied_identifier(state, latest_facts, latest_body, identifiers)

    if state.identity_stage == IDENTITY_STAGE_AWAITING_CONFIRMATION:
        if not confirmation_reply_eligible and tool_mode != "simulation":
            return _confirmation_decision(state, now=now)
        answer = _confirmation_answer(latest_body)
        if answer is True:
            return _link_claimed_account(
                state,
                policy,
                provenance=AccountLinkProvenance.customer_confirmed_in_chat,
                account_linker=account_linker,
                tool_mode=tool_mode,
            )
        if answer is False:
            state.identity_denial_count += 1
            state.claimed_account = {}
            state.identity_stage = IDENTITY_STAGE_AWAITING_IDENTIFIER
            if supplied is None:
                if (
                    state.identity_denial_count >= 2
                    or state.identity_lookup_count >= _identity_lookup_limit(policy)
                ):
                    return _identity_handoff(
                        policy, state, reason="customer_account_not_confirmed"
                    )
                return _identity_question(
                    state,
                    text=_identifier_after_denial_question(identifiers),
                    reason="customer_account_denied",
                    now=now,
                )
        elif supplied is None:
            state.identity_unclear_count += 1
            if state.identity_unclear_count >= 2:
                return _identity_handoff(
                    policy, state, reason="customer_confirmation_unclear"
                )
            return _confirmation_decision(state, now=now)
        else:
            # A new identifier instead of yes/no replaces the claim.
            state.claimed_account = {}
            state.identity_stage = IDENTITY_STAGE_AWAITING_IDENTIFIER

    if supplied is not None:
        if state.identity_lookup_count >= _identity_lookup_limit(policy):
            return _identity_handoff(policy, state, reason="customer_unidentified")
        identifier_type, identifier_value = supplied
        result, latency_ms = _execute_timed_tool(
            db,
            "customer_lookup",
            {
                "identifier_type": identifier_type,
                "identifier_value": identifier_value,
                "conversation_id": str(conversation.id),
                "reseller_id": state.sender_reseller_id if reseller_sender else None,
            },
            policy=policy,
            conversation=conversation,
            tool_mode=tool_mode,
        )
        _record_tool_result(state, "customer_lookup", result, latency_ms=latency_ms)
        state.identity_lookup_count += 1
        status = str(result.get("status") or "")
        logger.info(
            "ai intake customer lookup completed",
            extra={
                "event": "ai_intake_customer_lookup_completed",
                "conversation_id": str(conversation.id),
                "identifier_type": identifier_type,
                "status": status,
                "lookup_count": state.identity_lookup_count,
                "sender_kind": state.sender_kind,
            },
        )
        if status == ClaimedAccountStatus.found.value and result.get("subscriber_id"):
            state.claimed_account = {
                "claim_id": str(uuid4()),
                "subscriber_id": str(result["subscriber_id"]),
                "account_number": _text_or_none(result.get("account_number")),
                "account_name": _text_or_none(result.get("account_name")),
                "reseller_id": _text_or_none(result.get("reseller_id")),
                "subscriber_status": _text_or_none(result.get("subscriber_status")),
                "identifier_type": identifier_type,
            }
            if reseller_sender:
                return _link_claimed_account(
                    state,
                    policy,
                    provenance=AccountLinkProvenance.reseller_represented_customer,
                    account_linker=account_linker,
                    tool_mode=tool_mode,
                )
            state.identity_stage = IDENTITY_STAGE_AWAITING_CONFIRMATION
            return _confirmation_decision(state, now=now)
        if status == ClaimedAccountStatus.not_reseller_customer.value:
            return _identity_handoff(policy, state, reason="reseller_customer_mismatch")
        if status in {
            ClaimedAccountStatus.not_found.value,
            ClaimedAccountStatus.ambiguous.value,
        }:
            if state.identity_lookup_count >= _identity_lookup_limit(policy):
                return _identity_handoff(policy, state, reason="customer_unidentified")
            state.identity_stage = IDENTITY_STAGE_AWAITING_IDENTIFIER
            return _identity_question(
                state,
                text=_identifier_not_found_question(identifiers),
                reason="customer_identifier_not_found",
                now=now,
            )
        return _identity_handoff(policy, state, reason="customer_lookup_unavailable")

    if state.identity_stage == IDENTITY_STAGE_NOT_STARTED:
        state.identity_stage = IDENTITY_STAGE_AWAITING_IDENTIFIER
        return _identity_question(
            state,
            text=_identifier_request_question(state, identifiers),
            reason="missing_customer_identifier",
            now=now,
        )
    state.identity_reply_retry_count += 1
    if state.identity_reply_retry_count > 1:
        return _identity_handoff(policy, state, reason="customer_unidentified")
    return _identity_question(
        state,
        text=_identifier_retry_question(identifiers),
        reason="identifier_reply_missing_value",
        now=now,
    )


# Needs answered by pointing to the portal, before any identification: the
# portal itself shows the balance, invoices and plan, so the assistant never
# needs the account for them.  Disputes (payment not reflected, payment
# confirmation) still go to an agent with the account identified.
PORTAL_GUIDANCE_CATEGORIES = frozenset(
    {
        "invoice_request",
        "login_problem",
        "renewal_request",
        "plan_change_request",
        "account_information",
        "subscription_expired",
        "other_billing_issue",
    }
)
PORTAL_GUIDANCE_INTENTS = frozenset(
    {"billing_issue", "subscription_renewal", "plan_change", "account_access"}
)
PORTAL_GUIDANCE_GIVEN_FACT = "portal_guidance_given"


def portal_guidance_step(
    db: Session | None,
    *,
    state: ConversationalState,
    conversation: InboxConversation,
    policy: Mapping[str, object] | None = None,
) -> ConversationEngineDecision | None:
    """Point the sender to the right portal page once for a portal need.

    If the sender still needs help afterwards, the normal flow continues
    (identification, then an agent) on the next turn.
    """

    from app.services import ai_intake_portal_guide

    guide_settings = ai_intake_portal_guide.portal_guide_settings(
        _dict((policy or {}).get("portal_guide"))
    )
    if not guide_settings.enabled:
        return None
    if state.collected_facts.get(PORTAL_GUIDANCE_GIVEN_FACT):
        return None
    if state.collected_facts.get("account_status_problem") or state.collected_facts.get(
        "billing_dispute"
    ):
        # A complaint about the account's status or a disputed charge needs an
        # agent with the account identified, not a portal link.
        return None
    category = str(state.category or "")
    intent = str(state.current_intent or "")
    if category not in PORTAL_GUIDANCE_CATEGORIES and not (
        category in {"", "unknown"} and intent in PORTAL_GUIDANCE_INTENTS
    ):
        return None
    _classify_sender(db, state, conversation)
    audience = (
        ai_intake_portal_guide.PortalAudience.reseller
        if state.sender_kind == ConversationSenderKind.reseller.value
        else ai_intake_portal_guide.PortalAudience.customer
    )
    entries = ai_intake_portal_guide.guide_entries(
        audience, intent=intent, category=category, settings=guide_settings
    )
    if not entries:
        return None
    origin = _portal_origin(db, audience)
    guide = [
        {
            "title": entry.title,
            "link": ai_intake_portal_guide.absolute_link(origin, entry.path),
            "steps": list(entry.steps),
        }
        for entry in entries
    ]
    state.collected_facts[PORTAL_GUIDANCE_GIVEN_FACT] = True
    first = guide[0]
    text = f"{guide_settings.intro} {first['title']}: {first['link']}. " + " ".join(
        first["steps"]
    )
    return ConversationEngineDecision(
        action="respond",
        state=state,
        response_text=text[:800],
        metadata={
            "reason": "portal_guidance",
            "next_action": "provide_guidance",
            "response_source": "template",
            "portal_guide_audience": audience.value,
            "portal_guide": guide,
            "acknowledgement_required": state.acknowledgement_required,
        },
    )


def _portal_origin(db: Session | None, audience: object) -> str:
    from app.services import ai_intake_portal_guide, email

    try:
        if audience is ai_intake_portal_guide.PortalAudience.reseller:
            return str(email._get_app_url(db, next_login_path="/reseller/dashboard"))
        return str(email.customer_portal_origin(db))
    except Exception:
        return ""


def _classify_sender(
    db: Session | None,
    state: ConversationalState,
    conversation: InboxConversation,
) -> None:
    """Record who the trusted channel endpoint says is writing."""

    if db is None:
        state.sender_kind = state.sender_kind or ConversationSenderKind.unknown.value
        return
    try:
        sender = classify_conversation_sender(db, _support_read_context(conversation))
    except SQLAlchemyError:
        raise
    except Exception:
        state.sender_kind = state.sender_kind or ConversationSenderKind.unknown.value
        return
    state.sender_kind = sender.kind.value
    state.sender_reseller_id = str(sender.reseller_id) if sender.reseller_id else None


def _claimable_identifiers(
    state: ConversationalState, policy: dict[str, object]
) -> tuple[str, ...]:
    """Permitted identifiers in policy order; Portal ID only for shared senders.

    A reseller's or shared number covers several Customers, so a phone number
    or email cannot tell them apart: only the Portal ID can.
    """

    permitted = _permitted_identifiers(policy)
    if state.sender_kind in {
        ConversationSenderKind.reseller.value,
        ConversationSenderKind.shared_number.value,
    }:
        return tuple(item for item in permitted if item == "portal_id")
    return permitted


def _supplied_identifier(
    state: ConversationalState,
    latest_facts: Mapping[str, object],
    latest_body: str,
    identifiers: tuple[str, ...],
) -> tuple[str, str] | None:
    """The first permitted identifier in the latest message, in policy order."""

    for identifier_type in identifiers:
        value = str(latest_facts.get(identifier_type) or "").strip()
        if value:
            return identifier_type, value[:255]
    if "portal_id" in identifiers and state.identity_stage in {
        IDENTITY_STAGE_AWAITING_IDENTIFIER,
        IDENTITY_STAGE_AWAITING_CONFIRMATION,
    }:
        bare = BARE_PORTAL_ID_RE.match(latest_body or "")
        if bare is not None:
            return "portal_id", bare.group(1)
    return None


def _confirmation_answer(text: str) -> bool | None:
    """Return True for yes, False for no, None when the reply is unclear."""

    yes = CONFIRM_YES_RE.fullmatch(text or "") is not None
    no = CONFIRM_NO_RE.fullmatch(text or "") is not None
    if yes == no:
        return None
    return yes


def _link_claimed_account(
    state: ConversationalState,
    policy: dict[str, object],
    *,
    provenance: AccountLinkProvenance,
    account_linker: AccountLinker | None,
    tool_mode: str,
) -> ConversationEngineDecision | None:
    """Link the confirmed account, then (only then) treat it as identified.

    Returns ``None`` to continue the support flow in the same turn, or a
    handoff when the link cannot be made.  Without a linker only a simulated
    preview may continue; a live turn never reads an unlinked account.
    """

    subscriber_id = coerce_uuid(state.claimed_account.get("subscriber_id"))
    if subscriber_id is None:
        state.claimed_account = {}
        return _identity_handoff(policy, state, reason="customer_lookup_unavailable")
    if account_linker is None:
        if tool_mode == "simulation":
            _accept_claimed_account(state, provenance.value)
            return None
        return _identity_handoff(policy, state, reason="conversation_link_unavailable")
    outcome = account_linker(
        ConfirmedAccountLinkRequest(
            subscriber_id=subscriber_id,
            provenance=provenance,
            reseller_id=(
                coerce_uuid(state.sender_reseller_id)
                if provenance is AccountLinkProvenance.reseller_represented_customer
                else None
            ),
        )
    )
    if outcome is not AccountLinkOutcome.linked:
        state.claimed_account = {}
        state.identity_link_request = {}
        return _identity_handoff(policy, state, reason="conversation_link_rejected")
    _accept_claimed_account(state, provenance.value)
    state.identity_link_request = {**state.identity_link_request, "applied": True}
    return None


def _accept_claimed_account(state: ConversationalState, provenance: str) -> None:
    """Treat the claim as the conversation's account and request the link."""

    claim = state.claimed_account
    subscriber_id = str(claim.get("subscriber_id") or "")
    state.subscriber_id = subscriber_id
    state.portal_id = _text_or_none(claim.get("account_number"))
    state.service_account_identity = {
        "subscriber_id": subscriber_id,
        "display_name": claim.get("account_name"),
        "subscriber_status": claim.get("subscriber_status"),
    }
    state.identity_stage = IDENTITY_STAGE_CONFIRMED
    state.identity_outcome = provenance
    state.identity_link_request = {
        "provenance": provenance,
        "subscriber_id": subscriber_id,
        "reseller_id": claim.get("reseller_id"),
        "applied": False,
    }


def _support_turn_count(state: ConversationalState) -> int:
    """Turns spent on the support need itself, excluding identity prompts."""

    return max(0, state.turn_count - state.identity_turn_count)


def _identity_question(
    state: ConversationalState,
    *,
    text: str,
    reason: str,
    now: datetime,
) -> ConversationEngineDecision:
    question = _record_question(
        state,
        key=CUSTOMER_IDENTIFIER_REQUEST,
        expected_fact=CUSTOMER_IDENTIFIER_REQUEST,
        prompt=text,
        purpose=(
            "Ask for one account identifier so the account can be found, without "
            "requesting a password, PIN, OTP, token, or payment credential."
        ),
        priority=1000,
        priority_source="playbook",
        required=True,
        now=now,
    )
    state.candidate_question_keys = [question.key]
    state.effective_question_order = [
        {
            "key": question.key,
            "priority": question.priority,
            "source": question.priority_source,
            "required": question.required,
        }
    ]
    return ConversationEngineDecision(
        action="respond",
        state=state,
        response_text=question.prompt,
        metadata={
            "reason": reason,
            "question_key": question.key,
            "expected_fact": question.expected_fact,
            "question_purpose": question.purpose,
            "question_priority": question.priority,
            "priority_source": question.priority_source,
            "question_required": question.required,
            "candidate_question_keys": list(state.candidate_question_keys),
            "effective_question_order": list(state.effective_question_order),
            "acknowledgement_required": state.acknowledgement_required,
            "next_action": "ask_question",
            "response_source": "template",
        },
    )


def _confirmation_decision(
    state: ConversationalState, *, now: datetime
) -> ConversationEngineDecision:
    """Ask the sender to confirm the account name, sent exactly as written.

    The reply contains the account name, so it is marked for verbatim
    delivery: it is never given to a model to rephrase and never replayed to a
    model as conversation history.
    """

    if not state.claimed_account.get("claim_id"):
        state.claimed_account["claim_id"] = str(uuid4())
    name = str(state.claimed_account.get("account_name") or "this account")
    text = (
        f"I found an account under the name {name}. Is this your account? "
        "Please reply yes or no."
    )
    question = _record_question(
        state,
        key="account_confirmation",
        expected_fact="account_confirmation",
        prompt=text,
        purpose="Confirm that the account found belongs to the sender.",
        priority=1000,
        priority_source="playbook",
        required=True,
        now=now,
    )
    return ConversationEngineDecision(
        action="respond",
        state=state,
        response_text=question.prompt,
        metadata={
            "reason": "customer_account_confirmation",
            "question_key": question.key,
            "expected_fact": question.expected_fact,
            "question_purpose": ACCOUNT_NAME_CONFIRMATION_PURPOSE,
            "verbatim_reply_purpose": ACCOUNT_NAME_CONFIRMATION_PURPOSE,
            "next_action": "ask_question",
            "response_source": "template",
        },
    )


def _identity_handoff(
    policy: dict[str, object], state: ConversationalState, *, reason: str
) -> ConversationEngineDecision:
    state.identity_outcome = reason
    return _handoff_decision(
        policy,
        state,
        reason=reason,
        response=_handoff_response(
            policy,
            default=(
                "I couldn't confirm the account, so I'm passing you to a member "
                "of the team who can help."
            ),
        ),
    )


def _identifier_phrase(identifiers: tuple[str, ...]) -> str:
    labels = [_IDENTIFIER_LABELS[item] for item in identifiers]
    if len(labels) == 1:
        return labels[0]
    return ", ".join(labels[:-1]) + f" or {labels[-1]}"


def _identifier_request_question(
    state: ConversationalState, identifiers: tuple[str, ...]
) -> str:
    if state.sender_kind == ConversationSenderKind.reseller.value:
        return "Please send the Portal ID of the customer account you are asking about."
    first = _IDENTIFIER_LABELS[identifiers[0]]
    if len(identifiers) == 1:
        return f"To check this for you, please send your {first}."
    others = _identifier_phrase(identifiers[1:])
    return (
        f"To check this for you, please send your {first}. If you don't have it, "
        f"your {others} works too."
    )


def _identifier_retry_question(identifiers: tuple[str, ...]) -> str:
    return (
        f"I still need your {_identifier_phrase(identifiers)} to find the account. "
        "Please send one of those details."
    )


def _identifier_not_found_question(identifiers: tuple[str, ...]) -> str:
    return (
        "I couldn't find an account with that. Please check it and send your "
        f"{_identifier_phrase(identifiers)} again."
    )


def _identifier_after_denial_question(identifiers: tuple[str, ...]) -> str:
    return (
        "No problem. Please check the details and send your "
        f"{_identifier_phrase(identifiers)} again."
    )


def _record_tool_result(
    state: ConversationalState,
    key: str,
    result: dict[str, object],
    *,
    latency_ms: int | None = None,
) -> None:
    result_payload: dict[str, object] = {
        item_key: item_value
        for item_key, item_value in result.items()
        # Contact details and the account name are never kept in tool
        # history; the claim lives only in ``state.claimed_account``.
        if item_key not in {"email", "phone", "account_name"}
    }
    entry: dict[str, object] = {
        "tool": key,
        "status": result.get("status"),
        "at": datetime.now(UTC).isoformat(),
        "result": result_payload,
        "latency_ms": latency_ms,
    }
    state.tool_executions.append(entry)
    if result.get("status") in {"unavailable", "unauthorized"}:
        state.tool_errors.append(entry)
    if key == "subscriber_monitoring":
        state.monitoring_results.append(result_payload)


def _requires_identity_before_tools(
    state: ConversationalState, policy: dict[str, object]
) -> bool:
    return (
        _account_context_required(state)
        and not state.subscriber_id
        and bool(policy.get("require_identity_before_tools", True))
        and _tool_allowed_for_state(policy, "customer_lookup", state)
    )


def _account_context_required(state: ConversationalState) -> bool:
    return (
        _technical_issue(state)
        or (state.current_intent or "") in ACCOUNT_BOUND_INTENTS
        or (state.category or "") in ACCOUNT_BOUND_CATEGORIES
        or bool(
            state.collected_facts.get("account_status_problem")
            or state.collected_facts.get("billing_dispute")
        )
    )


def _should_run_monitoring(
    state: ConversationalState, policy: dict[str, object]
) -> bool:
    if not _technical_issue(state) or not state.subscriber_id:
        return False
    if any(
        item.get("tool") == "subscriber_monitoring" for item in state.tool_executions
    ):
        return False
    return _tool_allowed_for_state(policy, "subscriber_monitoring", state)


def _technical_issue(state: ConversationalState) -> bool:
    return state.current_intent == "technical_support" or bool(
        state.collected_facts.get("connectivity_problem")
        or state.collected_facts.get("slow_internet")
    )


def _monitoring_offline(state: ConversationalState) -> bool:
    latest = state.monitoring_results[-1] if state.monitoring_results else {}
    radius = latest.get("radius_observation")
    return isinstance(radius, dict) and radius.get("state") == "offline"


def _configured_playbook_decision(
    db: Session,
    state: ConversationalState,
    policy: dict[str, object],
    *,
    conversation: InboxConversation,
    tool_mode: str,
) -> ConversationEngineDecision | None:
    for playbook in _matching_playbooks(state, policy):
        steps = playbook.get("steps")
        if not isinstance(steps, list):
            continue
        playbook_key = _playbook_key(playbook)
        for index, raw_step in enumerate(steps):
            if not isinstance(raw_step, dict) or raw_step.get("enabled") is False:
                continue
            condition = raw_step.get("condition")
            if isinstance(condition, dict) and not _condition_matches(state, condition):
                continue
            action = str(raw_step.get("action") or "").strip()
            if action in {"execute_tool", "invoke_tool"}:
                tool_key = str(raw_step.get("tool") or "").strip()
                if not tool_key:
                    continue
                if not _tool_allowed_for_state(policy, tool_key, state):
                    continue
                if any(item.get("tool") == tool_key for item in state.tool_executions):
                    continue
                inputs: dict[str, object] = {}
                if tool_key == "subscriber_monitoring":
                    if not state.subscriber_id:
                        continue
                    inputs["subscriber_id"] = state.subscriber_id
                result, latency_ms = _execute_timed_tool(
                    db,
                    tool_key,
                    inputs,
                    policy=policy,
                    conversation=conversation,
                    tool_mode=tool_mode,
                )
                _record_tool_result(state, tool_key, result, latency_ms=latency_ms)
                continue
            if action in {"respond", "provide_guidance"}:
                step_key = _playbook_step_key(playbook_key, index, raw_step)
                if step_key in state.troubleshooting_completed:
                    continue
                response = str(raw_step.get("response") or "").strip()
                if response:
                    state.troubleshooting_completed = _with_unique(
                        state.troubleshooting_completed,
                        step_key,
                    )
                    return ConversationEngineDecision(
                        action="respond",
                        state=state,
                        response_text=_playbook_response(playbook, state, response),
                        metadata={
                            "reason": str(
                                raw_step.get("reason") or "playbook_guidance"
                            ),
                            "playbook": playbook_key,
                            "next_action": "provide_guidance",
                            "response_source": "playbook",
                        },
                    )
            if action == "request_field":
                field = str(raw_step.get("field") or raw_step.get("tool") or "").strip()
                if not field:
                    continue
                if _field_value(state, field) not in (None, "", False):
                    continue
                if _fact_is_known(state, field):
                    continue
                prior = next(
                    (
                        item
                        for item in reversed(state.question_history)
                        if item.key == field
                    ),
                    None,
                )
                if prior is not None and prior.attempts >= 2:
                    return None
                response = str(
                    raw_step.get("fallback_response")
                    or raw_step.get("response")
                    or _field_question(policy, field)
                )
                purpose = str(
                    raw_step.get("question_purpose")
                    or fact_purpose(policy, _canonical_fact_key(field))
                    or "Obtain the policy-required fact without assuming its value."
                )[:500]
                priority = _bounded_int(
                    raw_step.get("priority"), default=1000 - index, low=0, high=1000
                )
                question = _record_question(
                    state,
                    key=field,
                    expected_fact=_canonical_fact_key(field),
                    prompt=_playbook_response(playbook, state, response),
                    purpose=purpose,
                    priority=priority,
                    priority_source="playbook",
                    required=bool(raw_step.get("required", True)),
                    now=datetime.now(UTC),
                )
                return ConversationEngineDecision(
                    action="respond",
                    state=state,
                    response_text=question.prompt,
                    metadata={
                        "reason": str(
                            raw_step.get("reason") or "playbook_required_field"
                        ),
                        "playbook": playbook_key,
                        "question_key": question.key,
                        "expected_fact": question.expected_fact,
                        "question_purpose": question.purpose,
                        "question_priority": question.priority,
                        "priority_source": question.priority_source,
                        "question_required": question.required,
                        "candidate_question_keys": [question.key],
                        "effective_question_order": [
                            {
                                "key": question.key,
                                "priority": question.priority,
                                "source": question.priority_source,
                                "required": question.required,
                            }
                        ],
                        "acknowledgement_required": state.acknowledgement_required,
                        "next_action": "ask_question",
                        "response_source": "playbook",
                    },
                )
            if action == "mark_resolved":
                state.resolution_status = "resolved"
                response = str(raw_step.get("response") or "").strip()
                return ConversationEngineDecision(
                    action="resolved",
                    state=state,
                    response_text=response or _resolved_message(policy),
                    metadata={
                        "reason": str(raw_step.get("reason") or "playbook_resolved"),
                        "playbook": playbook_key,
                        "acknowledgement_required": state.acknowledgement_required,
                        "next_action": "resolve",
                        "response_source": "playbook",
                    },
                )
            if action == "handoff":
                destination_team_id = _text_or_none(raw_step.get("destination_team_id"))
                if destination_team_id:
                    state.destination_team_id = destination_team_id
                step_response = " ".join(str(raw_step.get("response") or "").split())
                return _handoff_decision(
                    policy,
                    state,
                    reason=str(raw_step.get("reason") or "playbook_handoff"),
                    response=step_response[:HANDOFF_MESSAGE_MAX_CHARS]
                    if step_response
                    else _handoff_response(
                        policy,
                        default="I will pass this to the support team for investigation.",
                    ),
                )
    return None


def _matching_playbooks(
    state: ConversationalState, policy: dict[str, object]
) -> tuple[dict[str, object], ...]:
    raw_playbooks: object = None
    for key in PLAYBOOK_POLICY_KEYS:
        raw_playbooks = policy.get(key)
        if isinstance(raw_playbooks, list):
            break
    if not isinstance(raw_playbooks, list):
        return ()
    matched: list[dict[str, object]] = []
    for raw in raw_playbooks:
        if not isinstance(raw, dict):
            continue
        intent = str(raw.get("intent") or "").strip()
        if intent and intent != state.current_intent:
            continue
        category = str(raw.get("category") or "").strip()
        if category and category != state.category:
            continue
        matched.append(raw)
    return tuple(matched)


def _playbook_key(playbook: dict[str, object]) -> str:
    return str(
        playbook.get("key")
        or playbook.get("name")
        or playbook.get("category")
        or playbook.get("intent")
        or "default"
    ).strip()[:80]


def _playbook_step_key(playbook_key: str, index: int, step: dict[str, object]) -> str:
    raw_key = str(step.get("key") or step.get("id") or "").strip()
    if raw_key:
        return f"playbook:{playbook_key}:{raw_key}"[:120]
    return f"playbook:{playbook_key}:step:{index}"


def _playbook_response(
    playbook: dict[str, object], state: ConversationalState, response: str
) -> str:
    text = " ".join(str(response or "").split())[:800]
    prefix = str(
        playbook.get("acknowledgement") or playbook.get("empathy_prefix") or ""
    ).strip()
    prefix_key = f"playbook_ack:{_playbook_key(playbook)}"
    if prefix and prefix_key not in state.troubleshooting_completed:
        state.troubleshooting_completed = _with_unique(
            state.troubleshooting_completed,
            prefix_key,
        )
        if not text.lower().startswith(prefix.lower()):
            text = f"{prefix} {text}".strip()
    return text[:800]


def _field_question(policy: Mapping[str, object], field: str) -> str:
    if field in SUPPORTED_IDENTIFIER_TYPES:
        return f"Please send your {_IDENTIFIER_LABELS[field]}."
    return (
        fact_question(policy, _canonical_fact_key(field))
        or "Please share that detail so I can continue safely."
    )


def _resolved_message(policy: Mapping[str, object]) -> str:
    return str(policy.get("resolved_message") or "") or DEFAULT_RESOLVED_MESSAGE


def _configured_troubleshooting_decision(
    db: Session,
    state: ConversationalState,
    policy: dict[str, object],
    *,
    conversation: InboxConversation,
    tool_mode: str,
) -> ConversationEngineDecision | None:
    rules = policy.get("troubleshooting_rules")
    if not isinstance(rules, list):
        return None
    for raw in rules:
        if not isinstance(raw, dict):
            continue
        if raw.get("enabled") is False:
            continue
        condition = raw.get("condition")
        if not isinstance(condition, dict):
            continue
        action = str(raw.get("action") or "").strip()
        if state.turn_count <= 1 and _handoff_rule_matches_first_turn(
            action, condition
        ):
            continue
        if not _condition_matches(state, condition):
            continue
        if action in {"execute_tool", "invoke_tool"}:
            tool_key = str(raw.get("tool") or "").strip()
            if not tool_key:
                continue
            if not _tool_allowed_for_state(policy, tool_key, state):
                continue
            if any(item.get("tool") == tool_key for item in state.tool_executions):
                continue
            inputs: dict[str, object] = {}
            if tool_key == "subscriber_monitoring":
                if not state.subscriber_id:
                    continue
                inputs["subscriber_id"] = state.subscriber_id
            result, latency_ms = _execute_timed_tool(
                db,
                tool_key,
                inputs,
                policy=policy,
                conversation=conversation,
                tool_mode=tool_mode,
            )
            _record_tool_result(state, tool_key, result, latency_ms=latency_ms)
            continue
        if action in {"respond", "provide_guidance"}:
            response = str(raw.get("response") or "").strip()
            if response:
                return ConversationEngineDecision(
                    action="respond",
                    state=state,
                    response_text=response[:800],
                    metadata={
                        "reason": "troubleshooting_guidance",
                        "next_action": "provide_guidance",
                        "response_source": "playbook",
                    },
                )
        if action == "request_field":
            field = str(raw.get("field") or raw.get("tool") or "").strip()
            if field and not _fact_is_known(state, field):
                response = str(
                    raw.get("fallback_response")
                    or raw.get("response")
                    or _field_question(policy, field)
                )
                purpose = str(
                    raw.get("question_purpose")
                    or fact_purpose(policy, _canonical_fact_key(field))
                    or "Obtain the policy-required fact without assuming its value."
                )[:500]
                question = _record_question(
                    state,
                    key=field,
                    expected_fact=_canonical_fact_key(field),
                    prompt=response,
                    purpose=purpose,
                    priority=_bounded_int(
                        raw.get("priority"), default=100, low=0, high=1000
                    ),
                    priority_source="playbook",
                    required=bool(raw.get("required", True)),
                    now=datetime.now(UTC),
                )
                return ConversationEngineDecision(
                    action="respond",
                    state=state,
                    response_text=question.prompt,
                    metadata={
                        "reason": "troubleshooting_required_field",
                        "question_key": question.key,
                        "expected_fact": question.expected_fact,
                        "question_purpose": question.purpose,
                        "question_priority": question.priority,
                        "priority_source": question.priority_source,
                        "question_required": question.required,
                        "candidate_question_keys": [question.key],
                        "effective_question_order": [
                            {
                                "key": question.key,
                                "priority": question.priority,
                                "source": question.priority_source,
                                "required": question.required,
                            }
                        ],
                        "acknowledgement_required": state.acknowledgement_required,
                        "next_action": "ask_question",
                        "response_source": "playbook",
                    },
                )
        if action == "mark_resolved":
            state.resolution_status = "resolved"
            response = str(raw.get("response") or "").strip()
            return ConversationEngineDecision(
                action="resolved",
                state=state,
                response_text=response or _resolved_message(policy),
                metadata={
                    "reason": "troubleshooting_resolved",
                    "acknowledgement_required": state.acknowledgement_required,
                    "next_action": "resolve",
                    "response_source": "playbook",
                },
            )
        if action == "handoff":
            destination_team_id = _text_or_none(raw.get("destination_team_id"))
            if destination_team_id:
                state.destination_team_id = destination_team_id
            rule_response = " ".join(str(raw.get("response") or "").split())
            return _handoff_decision(
                policy,
                state,
                reason=str(raw.get("reason") or "troubleshooting_rule"),
                response=rule_response[:HANDOFF_MESSAGE_MAX_CHARS]
                if rule_response
                else _handoff_response(
                    policy,
                    default="I will pass this to the support team for investigation.",
                ),
            )
    return None


def _handoff_rule_matches_first_turn(
    action: str, condition: dict[str, object] | Mapping[str, object]
) -> bool:
    if action != "handoff":
        return False
    if str(condition.get("type") or "").strip() != "turn_count":
        return False
    return _compare_number(1, dict(condition))


def _condition_matches(
    state: ConversationalState, condition: dict[str, object]
) -> bool:
    condition_type = str(condition.get("type") or "").strip()
    if condition_type == "intent":
        return _compare_value(
            state.current_intent,
            {**condition, "value": condition.get("value", condition.get("intent"))},
        )
    if condition_type == "category":
        return _compare_value(
            state.category,
            {**condition, "value": condition.get("value", condition.get("category"))},
        )
    if condition_type == "customer_identified":
        return bool(state.subscriber_id) is bool(condition.get("customer_identified"))
    if condition_type == "human_requested":
        return state.human_requested is bool(condition.get("human_requested"))
    if condition_type == "turn_count":
        return _compare_number(state.turn_count, condition)
    if condition_type == "field_present":
        field = str(condition.get("field") or "").strip()
        return _field_value(state, field) not in (None, "", False)
    if condition_type == "field_value":
        return _compare_value(
            _field_value(state, str(condition.get("field") or "").strip()),
            condition,
        )
    if condition_type == "monitoring_status":
        latest = state.monitoring_results[-1] if state.monitoring_results else {}
        return _compare_value(
            str(latest.get("status") or "") or None,
            {
                **condition,
                "value": condition.get("value", condition.get("monitoring_status")),
            },
        )
    if condition_type == "radius_status":
        latest = state.monitoring_results[-1] if state.monitoring_results else {}
        radius = latest.get("radius_observation")
        radius_state = (
            str(radius.get("state") or "") if isinstance(radius, dict) else ""
        )
        return _compare_value(radius_state or None, condition)
    if condition_type == "ont_status":
        latest = state.monitoring_results[-1] if state.monitoring_results else {}
        onts = latest.get("ont_observations")
        return isinstance(onts, list) and any(
            _compare_value(str(item.get("effective_state") or "") or None, condition)
            for item in onts
            if isinstance(item, dict)
        )
    if condition_type == "tool_result":
        tool = str(condition.get("tool") or "").strip()
        status = str(condition.get("status") or condition.get("value") or "").strip()
        return any(
            item.get("tool") == tool and str(item.get("status") or "") == status
            for item in state.tool_executions
        )
    recognized = False
    fact_key = str(condition.get("fact") or "").strip()
    if fact_key:
        recognized = True
        value = state.collected_facts.get(fact_key)
        expected = condition.get("equals")
        return value == expected if "equals" in condition else bool(value)
    intent = condition.get("intent")
    if intent is not None:
        recognized = True
    if intent is not None and state.current_intent != str(intent):
        return False
    category = condition.get("category")
    if category is not None:
        recognized = True
    if category is not None and state.category != str(category):
        return False
    return recognized


def _field_value(state: ConversationalState, field: str) -> object:
    if field == "portal_id":
        return state.portal_id
    if field in _IDENTIFIER_KIND_BY_FIELD:
        return None
    return state.collected_facts.get(field)


def _compare_value(value: object, condition: dict[str, object]) -> bool:
    expected = condition.get("value", condition.get("equals"))
    operator = str(condition.get("operator") or "equals").strip()
    if operator in {"is", "equals", "=="}:
        if isinstance(value, bool) or isinstance(expected, bool):
            # Facts such as router_powered are booleans; the editor stores
            # the expected value as text ("true" / "false").
            return str(value).strip().lower() == str(expected).strip().lower()
        return str(value or "").strip() == str(expected or "").strip()
    if operator == "contains":
        return str(expected or "").strip().lower() in str(value or "").lower()
    if operator == "present":
        return value not in (None, "", False)
    return False


def _compare_number(value: int, condition: dict[str, object]) -> bool:
    try:
        expected = int(str(condition.get("turn_count", condition.get("value", 0))))
    except (TypeError, ValueError):
        return False
    operator = str(condition.get("operator") or ">=").strip()
    if operator == ">=":
        return value >= expected
    if operator == ">":
        return value > expected
    if operator in {"=", "==", "equals"}:
        return value == expected
    if operator == "<=":
        return value <= expected
    if operator == "<":
        return value < expected
    return False


def _should_handoff_after_classification(
    state: ConversationalState, policy: dict[str, object]
) -> bool:
    if state.classification_requires_follow_up:
        return False
    if not (state.current_intent and state.confidence is not None):
        return False
    if bool(policy.get("handoff_after_classification", False)):
        return True
    return _intent_hands_off(policy, state.current_intent)


def _intent_hands_off(policy: Mapping[str, object], intent: str) -> bool:
    """An enabled intent definition marked "hand off" skips AI troubleshooting."""

    for raw in _enabled_intent_definitions(policy):
        definition = _dict(raw)
        if str(definition.get("intent") or definition.get("key") or "") != intent:
            continue
        handoff = definition.get("handoff")
        if isinstance(handoff, Mapping):
            return bool(handoff.get("enabled"))
        return bool(handoff)
    return False


def automation_question_kind(text: str) -> str | None:
    """Which configured direct-question reply a message asks for, if any.

    Only a short message that is itself the question qualifies; a question
    embedded in a support report is left to the normal flow, and an explicit
    request to be transferred is a human request, not a question.
    """

    value = " ".join(str(text or "").split())
    if not value or len(value) > AUTOMATION_QUESTION_MAX_CHARS:
        return None
    if EXPLICIT_HUMAN_TRANSFER_RE.search(value):
        return None
    if AUTOMATION_QUESTION_RE.search(value):
        return "direct_ai_question"
    if HUMAN_IDENTITY_QUESTION_RE.search(value):
        return "direct_human_question"
    return None


def automation_question_decision(
    state: ConversationalState,
    policy: dict[str, object],
    *,
    latest_body: str,
    human_requested_before_turn: bool,
) -> ConversationEngineDecision | None:
    if human_requested_before_turn:
        return None
    kind = automation_question_kind(latest_body)
    if kind is None:
        return None
    templates = _dict(policy.get("direct_question_templates"))
    response = " ".join(str(templates.get(kind) or "").split())
    if not response:
        return None
    state.human_requested = False
    return ConversationEngineDecision(
        action="respond",
        state=state,
        response_text=response[:HANDOFF_MESSAGE_MAX_CHARS],
        metadata={
            "reason": kind,
            "acknowledgement_required": state.acknowledgement_required,
            "next_action": "answer_automation_question",
            "response_source": "policy_template",
            "verbatim_reply_purpose": AUTOMATION_QUESTION_REPLY_PURPOSE,
        },
    )


def account_status_requires_billing(state: ConversationalState) -> bool:
    status = str(state.service_account_identity.get("subscriber_status") or "")
    return bool(state.subscriber_id) and status in {"blocked", "suspended"}


def account_status_handoff(
    state: ConversationalState, policy: dict[str, object]
) -> ConversationEngineDecision | None:
    if not account_status_requires_billing(state):
        return None
    return _handoff_decision(
        policy,
        state,
        reason="account_status_billing",
        response=_handoff_response(
            policy, default="I'll pass this to our billing team so they can help."
        ),
    )


def _handoff_decision(
    policy: dict[str, object], state: ConversationalState, *, reason: str, response: str
) -> ConversationEngineDecision:
    state.escalation_reason = reason
    state.handoff_status = "requested"
    state.resolution_status = "escalated"
    return ConversationEngineDecision(
        action="handoff",
        state=state,
        response_text=response,
        handoff_summary=render_handoff_summary(
            state,
            version=None,
            channel=state.channel,
            destination_team_name=None,
        )
        if not _dict(policy.get("handoff")).get("summary_template")
        else None,
        metadata={
            "reason": reason,
            "acknowledgement_required": state.acknowledgement_required,
            "next_action": "handoff",
            "response_source": "playbook",
        },
    )


def _handoff_response(policy: dict[str, object], *, default: str) -> str:
    configured = _dict(policy.get("handoff")).get("customer_message")
    text = str(configured or "").strip()
    return text[:HANDOFF_MESSAGE_MAX_CHARS] if text else default


def _summary_values(
    state: ConversationalState,
    *,
    channel: str,
    destination_team_name: str | None,
) -> dict[str, str]:
    details = "\n".join(f"- {item}" for item in state.customer_statements[-5:])
    facts = ", ".join(
        f"{key}={value}" for key, value in sorted(state.collected_facts.items())
    )
    latest_monitoring = state.monitoring_results[-1] if state.monitoring_results else {}
    monitoring = ""
    if latest_monitoring:
        radius = _dict(latest_monitoring.get("radius_observation"))
        ont_states = sorted(
            {
                str(item.get("effective_state") or "").strip()
                for item in _list(latest_monitoring.get("ont_observations"))
                if isinstance(item, Mapping)
                and str(item.get("effective_state") or "").strip()
            }
        )
        monitoring = "; ".join(
            f"{key}={value}"
            for key, value in (
                ("status", latest_monitoring.get("status")),
                ("radius_state", radius.get("state")),
                ("ont_states", ",".join(ont_states) if ont_states else None),
            )
            if value is not None
        )
    tool_results = []
    for execution in state.tool_executions[-6:]:
        result = _dict(execution.get("result"))
        tool_results.append(
            f"{execution.get('tool')}: {execution.get('status')}"
            + (f" ({result.get('reason')})" if result.get("reason") is not None else "")
        )
    customer = (
        str(state.service_account_identity.get("display_name") or "").strip()
        or str(state.contact_identity.get("display_name") or "").strip()
    )
    account = (
        state.portal_id
        or str(state.service_account_identity.get("subscriber_id") or "").strip()
    )
    issue = state.category or state.current_intent or facts
    return {
        "customer": customer,
        "account": account,
        "claimed_account": _claimed_account_summary(state),
        "identity_status": _identity_status_summary(state),
        "portal_id": state.portal_id or "",
        "channel": channel,
        "issue": str(issue or ""),
        "intent": state.current_intent or "",
        "category": state.category or "",
        "customer_details": details,
        "collected_facts": facts,
        "monitoring_findings": monitoring,
        "troubleshooting": ", ".join(state.troubleshooting_completed),
        "tool_results": "\n".join(f"- {item}" for item in tool_results),
        "escalation_reason": state.escalation_reason or "",
        "destination_team": destination_team_name or state.destination_team_id or "",
    }


_IDENTITY_STATUS_LABELS: dict[str, str] = {
    LINK_PROVENANCE_CUSTOMER_CONFIRMED: "Linked: customer confirmed the account name in chat",
    LINK_PROVENANCE_RESELLER_REPRESENTED: "Linked: represented by the reseller that owns it",
    "customer_account_not_confirmed": "Not verified: customer did not confirm the account",
    "customer_confirmation_unclear": "Not verified: confirmation answer was unclear",
    "customer_unidentified": "Not verified: no account found for the details given",
    "reseller_customer_mismatch": "Not verified: account is not one of this reseller's customers",
    "customer_identifier_not_permitted": "Not verified: no permitted identifier for this sender",
    "customer_lookup_unavailable": "Not verified: account lookup was unavailable",
}


def _identity_status_summary(state: ConversationalState) -> str:
    if not state.identity_outcome:
        return ""
    return _IDENTITY_STATUS_LABELS.get(
        state.identity_outcome, f"Not verified: {state.identity_outcome}"
    )


def _claimed_account_summary(state: ConversationalState) -> str:
    """An account the sender claimed but did not confirm; only real accounts."""

    claim = state.claimed_account
    if state.subscriber_id or not claim.get("subscriber_id"):
        return ""
    parts = [
        str(claim.get("account_number") or "").strip(),
        str(claim.get("account_name") or "").strip(),
        (
            f"status {claim.get('subscriber_status')}"
            if claim.get("subscriber_status")
            else ""
        ),
    ]
    return ", ".join(part for part in parts if part)


def _default_handoff_summary(values: dict[str, str]) -> str:
    sections = [
        ("AI Intake Summary", "AI Intake Summary"),
        ("Customer", values["customer"]),
        ("Account / Portal ID", values["account"] or values["portal_id"]),
        ("Identity", values["identity_status"]),
        ("Claimed account (not verified)", values["claimed_account"]),
        ("Channel", values["channel"]),
        ("Issue", values["issue"]),
        ("Detected intent", values["intent"]),
        ("Customer-provided details", values["customer_details"]),
        ("Monitoring findings", values["monitoring_findings"]),
        ("Troubleshooting already performed", values["troubleshooting"]),
        ("Relevant tool results", values["tool_results"]),
        ("Reason for escalation", values["escalation_reason"]),
        ("Recommended destination", values["destination_team"]),
    ]
    lines: list[str] = []
    for label, value in sections:
        if label == value:
            lines.append(value)
        elif value:
            lines.append(f"{label}: {value}")
    return "\n\n".join(lines)[:2000]


def _render_safe_template(template: str, values: dict[str, str]) -> str:
    rendered = template
    for key, value in values.items():
        rendered = rendered.replace("{{" + key + "}}", value)
    try:
        rendered = Template(rendered).safe_substitute(values)
    except ValueError:
        pass
    return rendered


def _strip_empty_summary_lines(text: str) -> str:
    lines = []
    for raw in str(text or "").splitlines():
        line = raw.rstrip()
        if ":" in line and not line.split(":", 1)[1].strip():
            continue
        if line.strip():
            lines.append(line)
    return "\n".join(lines)


def _permitted_identifiers(policy: dict[str, object]) -> tuple[str, ...]:
    """Return the identifier order the policy declared.

    The declared order is authoritative and is the single source consumed by
    both the identifier question (`_identifier_request_question`) and the
    choice of which typed identifier to look up (`_supplied_identifier`).
    Values are kept in declaration order, de-duplicated by first occurrence,
    and unsupported values are dropped without reordering the valid ones. The
    engine never imposes a canonical order over a declared one; when no order
    is configured the default (Portal ID, phone, email) applies.
    """
    raw = policy.get("permitted_identifiers")
    if isinstance(raw, str):
        raw = [raw]
    declared: list[str] = []
    for item in _list(raw):
        if item in SUPPORTED_IDENTIFIER_TYPES and item not in declared:
            declared.append(item)
    return tuple(declared) or DEFAULT_IDENTIFIER_REQUEST_ORDER


def _tool_enabled(policy: dict[str, object], key: str) -> bool:
    tools = policy.get("tools")
    if tools is None:
        return key == "customer_lookup"
    if isinstance(tools, dict):
        raw = tools.get(key)
        if isinstance(raw, dict):
            return bool(raw.get("enabled", False))
        return bool(raw)
    if isinstance(tools, list):
        return key in tools
    return False


def _tool_enabled_for_intent(
    policy: dict[str, object], key: str, intent: str | None
) -> bool:
    if not _tool_enabled(policy, key):
        return False
    for raw in _enabled_intent_definitions(policy):
        definition = _dict(raw)
        definition_intent = str(
            definition.get("intent") or definition.get("key") or ""
        ).strip()
        if definition_intent != str(intent or ""):
            continue
        allowed = [str(item).strip() for item in _list(definition.get("allowed_tools"))]
        return not allowed or key in allowed
    return True


def _tool_allowed_for_state(
    policy: dict[str, object], key: str, state: ConversationalState
) -> bool:
    if not _tool_enabled(policy, key):
        return False
    plan, source = _matching_inquiry_plan(state, policy)
    if plan is None and _has_explicit_inquiry_policy(policy):
        return False
    if plan is None and source == "default_policy":
        for raw in _enabled_intent_definitions(policy):
            definition = _dict(raw)
            if str(definition.get("intent") or definition.get("key") or "") != str(
                state.current_intent or ""
            ):
                continue
            allowed = [str(item) for item in _list(definition.get("allowed_tools"))]
            return not allowed or key in allowed
        defaults = [
            item
            for item in DEFAULT_INQUIRY_PLANS
            if str(item.get("intent") or "") == str(state.current_intent or "unknown")
            and str(item.get("category") or "") in {"", str(state.category or "")}
        ]
        defaults.sort(
            key=lambda item: bool(str(item.get("category") or "")), reverse=True
        )
        plan = dict(defaults[0]) if defaults else None
    if plan is not None:
        allowed = [str(item) for item in _list(plan.get("allowed_tools"))]
        return key in allowed
    return _tool_enabled_for_intent(policy, key, state.current_intent)


def _tool_failure_requires_handoff(
    policy: Mapping[str, object], *, tool_key: str, status: str
) -> bool:
    configured = policy.get("tool_failure_handoff_statuses")
    if not isinstance(configured, Mapping):
        return False
    raw_statuses = configured.get(tool_key)
    if not isinstance(raw_statuses, list | tuple):
        return False
    return status in {str(item).strip() for item in raw_statuses if str(item).strip()}


def _append_statement(state: ConversationalState, text: str) -> None:
    clean = " ".join(str(text or "").split())[:500]
    if clean:
        state.customer_statements.append(clean)


def _record_event(
    session: AiIntakeSession,
    event_type: str,
    at: datetime,
    *,
    state: ConversationalState,
) -> None:
    metadata = dict(session.metadata_ or {})
    events = list(_dict_list(metadata.get(EVENTS_KEY)))
    events.append(
        {
            "event_type": event_type,
            "at": at.isoformat(),
            "current_intent": state.current_intent,
            "previous_intent": state.previous_intent,
        }
    )
    metadata[EVENTS_KEY] = events[-40:]
    session.metadata_ = metadata


def _with_unique(values: list[str], value: str) -> list[str]:
    return list(dict.fromkeys([*values, value]))


def _dict(value: object) -> dict[str, object]:
    return dict(value) if isinstance(value, dict) else {}


def _dict_list(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list):
        return []
    return [dict(item) for item in value if isinstance(item, dict)]


def _enabled_intent_definitions(policy: Mapping[str, object]) -> list[object]:
    """Intent definitions that take effect at runtime.

    A definition the admin switched off is kept on the version but neither
    dictates questions nor narrows tools.
    """

    return [
        raw
        for raw in _list(policy.get("intent_definitions"))
        if not (isinstance(raw, Mapping) and raw.get("enabled") is False)
    ]


def _list(value: object) -> list[Any]:
    return list(value) if isinstance(value, (list, tuple)) else []


def _text_or_none(value: object) -> str | None:
    text = str(value or "").strip()
    return text or None


def _float_or_none(value: object) -> float | None:
    try:
        return float(str(value)) if value is not None else None
    except (TypeError, ValueError):
        return None


def _int_or_none(value: object) -> int | None:
    try:
        return int(str(value)) if value is not None else None
    except (TypeError, ValueError):
        return None


def _affect_level(value: object) -> AiIntakeAffectLevel:
    try:
        return AiIntakeAffectLevel(str(value or AiIntakeAffectLevel.none.value))
    except ValueError:
        return AiIntakeAffectLevel.none


def _classifier_attempt_status(value: object) -> AiClassifierAttemptStatus:
    try:
        return AiClassifierAttemptStatus(str(value or "not_attempted"))
    except ValueError:
        return AiClassifierAttemptStatus.not_attempted


def _classifier_failure_reason(value: object) -> AiIntakeReason | None:
    if value is None:
        return None
    try:
        return AiIntakeReason(str(value))
    except ValueError:
        return None


def _classifier_failure_kind(value: object) -> AiClassifierFailureKind | None:
    if value is None:
        return None
    try:
        return AiClassifierFailureKind(str(value))
    except ValueError:
        return None


def _bounded_int(value: object, *, default: int, low: int, high: int) -> int:
    try:
        parsed = int(str(value)) if value is not None else int(str(default))
    except (TypeError, ValueError):
        parsed = int(str(default))
    return max(low, min(parsed, high))
