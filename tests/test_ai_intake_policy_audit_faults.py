"""Reproductions of the AI intake policy audit findings (Phase 1).

Each test states the behaviour an administrator should be able to rely on
when configuring AI intake from the Team Inbox settings page. While the
corresponding fault exists the test FAILS; the fix that resolves the finding
turns it green. Test names carry the audit finding identifier (H = high,
M = medium, L = low) so a CI run reads as a confirmed/refuted list.

Where more than one correct fix is reasonable (for example, refusing an
invalid value versus bounding it), the assertion accepts either, so these
tests prove the fault without prescribing the repair.

This module lives on the ``audit/ai-intake-policy-faults`` branch and is not
intended to merge until the findings are fixed.
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from app.models.ai_intake import (
    AiIntakeConfig,
    AiIntakePolicy,
    AiIntakePolicyVersion,
    AiIntakeSession,
)
from app.models.team_inbox import InboxChannelType, InboxConversation
from app.schemas.ai_intake import (
    AiIntakeCategory,
    AiIntakeClassification,
    AiIntakeExtractedFacts,
    AiIntakeIntent,
)
from app.schemas.ai_operations import AiIntakeConfigUpsert, AiIntakeDepartmentMapping
from app.services import (
    ai_conversation_intake,
    ai_intake,
    ai_intake_conversation_engine,
    team_inbox_channel_receive,
)
from app.services.db_session_adapter import db_session_adapter
from app.services.domain_errors import DomainError
from app.services.integrations.connectors.whatsapp_runtime import WHATSAPP_PROVIDER_META
from app.services.operator_tenant import provision_operator_tenant
from app.services.owner_commands import CommandContext
from app.web.admin import inbox as inbox_routes
from tests.test_team_inbox_ai_intake_flow import (
    _Gateway,
    _install_whatsapp_scope,
    _process_ai,
    _team,
)

_OWNER_BOUNDARY_SUFFIXES = (
    ".active_caller_transaction",
    ".nested_owner_command",
    ".nested_transaction_completion",
    ".invalid_command_context",
    ".command_contract_violation",
)


@pytest.fixture(autouse=True)
def _operator_tenant(db_session):
    provision_operator_tenant(db_session)


def _context(reason: str = "AI intake policy audit") -> CommandContext:
    return CommandContext.system(
        actor="test", scope="ai:intake-policy-draft", reason=reason
    )


class _Scope:
    """One registered WhatsApp scope with fallback and technical teams."""

    def __init__(self, db_session):
        self.account_scope = f"audit-phone-{uuid4().hex}"
        _install_whatsapp_scope(db_session, account_scope=self.account_scope)
        self.fallback_id = _team(db_session, f"Audit Fallback {uuid4()}").id
        self.other_fallback_id = _team(db_session, f"Audit Fallback B {uuid4()}").id
        self.technical_id = _team(db_session, f"Audit Technical {uuid4()}").id
        db_session.commit()

    def draft_command(self, **overrides) -> ai_conversation_intake.AiDraftPolicyCommand:
        values: dict[str, object] = {
            "context": _context(),
            "channel_type": InboxChannelType.whatsapp.value,
            "provider": WHATSAPP_PROVIDER_META,
            "account_scope": self.account_scope,
            "fallback_team_id": self.fallback_id,
            "welcome_message": "Hello from the audit policy.",
            "intent_team_mappings": (
                {
                    "intent": "technical_support",
                    "service_team_id": str(self.technical_id),
                    "enabled": True,
                },
            ),
            "replace_existing_draft": True,
        }
        values.update(overrides)
        return ai_conversation_intake.AiDraftPolicyCommand(**values)

    def activate(self, db_session, version_id: UUID) -> None:
        db_session_adapter.release_read_transaction(db_session)
        ai_conversation_intake.activate_policy_version(
            db_session,
            ai_conversation_intake.AiPolicyVersionActivateCommand(
                context=_context("activate audit policy"), version_id=version_id
            ),
        )

    def draft(self, db_session, **overrides):
        db_session_adapter.release_read_transaction(db_session)
        return ai_conversation_intake.create_draft_policy(
            db_session, self.draft_command(**overrides)
        )

    def activated(self, db_session, **overrides):
        outcome = self.draft(db_session, **overrides)
        self.activate(db_session, outcome.version_id)
        return outcome


# --- Admin form adapter -----------------------------------------------------


def _form_defaults() -> dict[str, object]:
    """Plain-value defaults of the draft route, as the browser would submit."""

    defaults: dict[str, object] = {}
    signature = inspect.signature(inbox_routes.team_inbox_ai_intake_policy_draft_update)
    for name, parameter in signature.parameters.items():
        if name in {"request", "db"}:
            continue
        default = parameter.default
        if hasattr(default, "default"):
            default = default.default
        defaults[name] = default
    return defaults


def _save_form(db_session, monkeypatch, scope: _Scope, **fields) -> str:
    """Submit the admin draft form and return the redirect location."""

    monkeypatch.setattr(inbox_routes, "_actor_uuid_from_request", lambda _r: uuid4())
    values = _form_defaults()
    values.update(
        {
            "channel_type": InboxChannelType.whatsapp.value,
            "provider": WHATSAPP_PROVIDER_META,
            "account_scope": scope.account_scope,
            "fallback_team_id": str(scope.fallback_id),
            "welcome_message": "Hello from the audit form.",
            "intent_key": ["technical_support"],
            "intent_display_name": ["Technical support"],
            "intent_description": [""],
            "intent_category": ["no_internet"],
            "intent_examples": [""],
            "intent_enabled": ["true"],
            "intent_priority": [1],
            "intent_route_team_id": [str(scope.technical_id)],
            "intent_allowed_tools": [""],
            "intent_required_fields": [""],
            "intent_handoff": ["false"],
            # Required, prefilled textareas: the browser always submits them.
            "generic_clarification_question": (
                ai_conversation_intake.DEFAULT_CLARIFICATION_QUESTIONS[0]
            ),
            "customer_type_clarification_question": (
                ai_conversation_intake.DEFAULT_CLARIFICATION_QUESTIONS[1]
            ),
        }
    )
    values.update(fields)
    db_session.commit()
    response = inbox_routes.team_inbox_ai_intake_policy_draft_update(
        SimpleNamespace(state=SimpleNamespace()), db=db_session, **values
    )
    return str(response.headers["location"])


def _draft_version(db_session, scope: _Scope) -> AiIntakePolicyVersion:
    db_session.expire_all()
    policy = (
        db_session.query(AiIntakePolicy)
        .filter(AiIntakePolicy.account_scope == scope.account_scope)
        .one()
    )
    return (
        db_session.query(AiIntakePolicyVersion)
        .filter(AiIntakePolicyVersion.policy_id == policy.id)
        .filter(AiIntakePolicyVersion.status == "draft")
        .one()
    )


def _conversation_policy(version: AiIntakePolicyVersion) -> dict[str, object]:
    return dict(dict(version.metadata_ or {}).get("conversation_policy") or {})


# --- H1: legacy config API must not detach a live canonical policy ----------


def test_h1_legacy_config_api_cannot_detach_live_canonical_policy(db_session):
    scope = _Scope(db_session)
    activated = scope.activated(db_session)
    policy = db_session.get(AiIntakePolicy, activated.policy_id)
    config_id = policy.legacy_config_id
    assert config_id is not None
    # Build the command BEFORE releasing the read transaction: reading an
    # expired ORM attribute afterwards would reopen a transaction and make the
    # owner command refuse for an unrelated reason.
    command = ai_intake.UpsertAiIntakeConfigCommand(
        context=CommandContext.system(
            actor="user:audit",
            scope=ai_intake.CONFIG_SCOPE,
            reason="legacy API write to a canonically owned scope",
        ),
        policy=AiIntakeConfigUpsert(
            scope_key=policy.scope_key,
            channel_type=InboxChannelType.whatsapp.value,
            is_enabled=True,
            fallback_team_id=scope.fallback_id,
            instructions="Written through the legacy JSON API.",
            department_mappings=(
                AiIntakeDepartmentMapping(
                    intent=AiIntakeIntent.technical_support,
                    department="Technical",
                    service_team_id=scope.technical_id,
                ),
            ),
        ),
    )

    db_session_adapter.release_read_transaction(db_session)
    try:
        ai_intake.upsert_config(db_session, command)
    except (DomainError, ValueError) as exc:
        # Only a deliberate refusal counts as a fix. A transaction-boundary
        # error means the test itself is misbuilt, so surface it.
        code = str(getattr(exc, "code", ""))
        if code.endswith(_OWNER_BOUNDARY_SUFFIXES):
            raise
        return

    db_session.commit()
    resolved_policy, resolved_version = (
        ai_conversation_intake.ensure_policy_version_from_legacy_config(
            db_session,
            config_id=config_id,
            provider=WHATSAPP_PROVIDER_META,
            account_scope=scope.account_scope,
        )
    )
    assert resolved_policy.id == activated.policy_id, (
        "Inbound AI intake no longer runs the activated canonical policy after "
        "a legacy /intake-configs write"
    )
    assert resolved_version.id == activated.version_id


# --- H2: fallback team is part of the reviewed, activated policy ------------


def test_h2_saving_a_draft_does_not_change_the_live_fallback_team(db_session):
    scope = _Scope(db_session)
    scope.activated(db_session)

    scope.draft(db_session, fallback_team_id=scope.other_fallback_id)

    live = ai_conversation_intake.resolve_media_first_handoff_policy(
        db_session,
        channel_type=InboxChannelType.whatsapp.value,
        provider=WHATSAPP_PROVIDER_META,
        account_scope=scope.account_scope,
    )
    assert live is not None
    assert live.fallback_team_id == scope.fallback_id, (
        "An unactivated draft changed the live fallback team"
    )


def test_h2_draft_fallback_team_survives_inbound_traffic_until_activation(
    db_session,
):
    scope = _Scope(db_session)
    activated = scope.activated(db_session)
    draft = scope.draft(db_session, fallback_team_id=scope.other_fallback_id)

    # An inbound message resolves the runtime config before activation.
    policy = db_session.get(AiIntakePolicy, activated.policy_id)
    ai_conversation_intake.ensure_policy_version_from_legacy_config(
        db_session,
        config_id=policy.legacy_config_id,
        provider=WHATSAPP_PROVIDER_META,
        account_scope=scope.account_scope,
    )
    db_session.commit()

    scope.activate(db_session, draft.version_id)

    db_session.expire_all()
    policy = db_session.get(AiIntakePolicy, activated.policy_id)
    config = db_session.get(AiIntakeConfig, policy.legacy_config_id)
    assert policy.fallback_team_id == scope.other_fallback_id, (
        "The draft's fallback team was reverted before activation"
    )
    assert config.fallback_team_id == scope.other_fallback_id


# --- H3: removals made in the admin form are applied ------------------------


def test_h3_admin_can_delete_the_last_troubleshooting_rule(db_session, monkeypatch):
    scope = _Scope(db_session)
    first = _save_form(
        db_session,
        monkeypatch,
        scope,
        rule_condition_type=["intent"],
        rule_condition_value=["technical_support"],
        rule_condition_operator=["equals"],
        rule_action=["provide_guidance"],
        rule_tool=[""],
        rule_guidance=["AUDIT-RULE-TO-DELETE"],
        rule_destination_team_id=[""],
        rule_enabled=["true"],
    )
    assert "status=success" in first
    saved_rules = _conversation_policy(_draft_version(db_session, scope)).get(
        "troubleshooting_rules"
    )
    assert any(rule.get("response") == "AUDIT-RULE-TO-DELETE" for rule in saved_rules)

    second = _save_form(db_session, monkeypatch, scope)

    assert "status=success" in second
    remaining = (
        _conversation_policy(_draft_version(db_session, scope)).get(
            "troubleshooting_rules"
        )
        or []
    )
    assert not any(
        isinstance(rule, dict) and rule.get("response") == "AUDIT-RULE-TO-DELETE"
        for rule in remaining
    ), "The deleted troubleshooting rule is still in the saved draft"


def test_h3_unticking_every_identifier_is_applied_or_refused(db_session, monkeypatch):
    scope = _Scope(db_session)
    _save_form(
        db_session,
        monkeypatch,
        scope,
        request_portal_id=True,
        request_registered_email=False,
        request_registered_phone=False,
    )
    assert dict(_draft_version(db_session, scope).metadata_ or {}).get(
        "permitted_identifiers"
    ) == ["portal_id"]

    location = _save_form(
        db_session,
        monkeypatch,
        scope,
        request_portal_id=False,
        request_registered_email=False,
        request_registered_phone=False,
    )

    if "status=error" in location:
        return  # Refusing an empty identifier set is a correct fix.
    saved = dict(_draft_version(db_session, scope).metadata_ or {}).get(
        "permitted_identifiers"
    )
    assert not saved, (
        "Saving with no identifiers reported success but kept the old "
        f"identifiers {saved!r}"
    )


def test_h3_admin_can_remove_a_channel_override(db_session, monkeypatch):
    scope = _Scope(db_session)
    _save_form(
        db_session,
        monkeypatch,
        scope,
        channel_overrides_json='{"whatsapp": {"business_tone": "AUDIT-TONE"}}',
    )
    overrides = dict(_draft_version(db_session, scope).metadata_ or {}).get(
        "channel_overrides"
    )
    assert "whatsapp" in overrides

    location = _save_form(db_session, monkeypatch, scope, channel_overrides_json="{}")

    assert "status=success" in location
    overrides = (
        dict(_draft_version(db_session, scope).metadata_ or {}).get("channel_overrides")
        or {}
    )
    assert "whatsapp" not in overrides, (
        "The removed channel override is still in the saved draft"
    )


# --- M1: settings that are saved must take effect ---------------------------


def _engine_state(*, intent: str = "technical_support", turn_count: int = 2):
    state = ai_intake_conversation_engine.ConversationalState(
        conversation_id=str(uuid4()),
        session_id=str(uuid4()),
        policy_version_id=str(uuid4()),
        channel=InboxChannelType.whatsapp.value,
    )
    state.current_intent = intent
    state.category = "no_internet"
    state.turn_count = turn_count
    return state


def test_m1_disabled_intent_does_not_impose_its_required_fields():
    policy = {
        "intent_definitions": [
            {
                "key": "technical_support",
                "enabled": False,
                "required_fields": ["los_state"],
            }
        ]
    }

    candidates = ai_intake_conversation_engine._question_candidates(
        _engine_state(), policy
    )

    assert not any(
        candidate.priority_source == "required_fields" for candidate in candidates
    ), "A disabled intent definition still dictates which questions are asked"


def _handoff_rule_decision(db_session, *, rule: dict[str, object]):
    policy = {
        "troubleshooting_rules": [rule],
        "handoff": {
            "customer_message": "AUDIT-GLOBAL-HANDOFF",
            "summary_template": "",
            "announce_destination": False,
        },
        "tools": {},
    }
    conversation = InboxConversation(
        id=uuid4(), channel_type=InboxChannelType.whatsapp.value
    )
    return ai_intake_conversation_engine._configured_troubleshooting_decision(
        db_session,
        _engine_state(),
        policy,
        conversation=conversation,
        tool_mode="simulation",
    )


def test_m1_troubleshooting_handoff_routes_to_the_rule_destination_team(db_session):
    destination = str(uuid4())

    decision = _handoff_rule_decision(
        db_session,
        rule={
            "condition": {"type": "intent", "intent": "technical_support"},
            "action": "handoff",
            "destination_team_id": destination,
            "enabled": True,
        },
    )

    assert decision is not None and decision.action == "handoff"
    assert decision.state.destination_team_id == destination, (
        "The rule's destination team is ignored on handoff"
    )


def test_m1_troubleshooting_handoff_uses_the_rule_response(db_session):
    decision = _handoff_rule_decision(
        db_session,
        rule={
            "condition": {"type": "intent", "intent": "technical_support"},
            "action": "handoff",
            "response": "AUDIT-RULE-SPECIFIC-HANDOFF",
            "enabled": True,
        },
    )

    assert decision is not None and decision.action == "handoff"
    assert decision.response_text == "AUDIT-RULE-SPECIFIC-HANDOFF", (
        "The rule's own handoff wording is replaced by the global handoff message"
    )


def test_m1_direct_ai_question_template_is_sent(db_session):
    policy = AiIntakePolicy(
        scope_key=f"meta_cloud_api:{uuid4().hex}",
        channel_type=InboxChannelType.whatsapp.value,
        provider="meta_cloud_api",
        account_scope=f"phone-{uuid4().hex}",
        display_name="Dotmac Virtual Assistant",
        is_enabled=True,
    )
    db_session.add(policy)
    db_session.flush()
    version = AiIntakePolicyVersion(
        policy_id=policy.id,
        version_number=1,
        status="activated",
        is_active=True,
        display_name="Dotmac Virtual Assistant",
        welcome_message="Hello",
        metadata_={
            "conversational_engine_enabled": True,
            "tools": {
                "customer_lookup": {"enabled": False},
                "subscriber_monitoring": {"enabled": False},
            },
            "permitted_identifiers": ["portal_id"],
            "conversation_policy": {"max_turns": 6},
            "conversation_templates": {
                "direct_ai_question": "AUDIT-AUTOMATED-ASSISTANT-ANSWER"
            },
        },
    )
    db_session.add(version)
    db_session.flush()
    conversation = InboxConversation(
        channel_type=InboxChannelType.whatsapp.value,
        status="pending",
        contact_address="2348012345678",
        external_thread_id=f"thread-{uuid4()}",
        metadata_={},
    )
    db_session.add(conversation)
    db_session.flush()
    session = AiIntakeSession(
        conversation_id=conversation.id,
        policy_id=policy.id,
        policy_version_id=version.id,
        state="collecting_intent",
        channel_type=conversation.channel_type,
        provider="meta_cloud_api",
        account_scope="phone-1",
        display_name="Dotmac Virtual Assistant",
        max_turns=6,
        confidence_threshold=0.75,
        metadata_={},
    )
    db_session.add(session)
    db_session.flush()

    decision = ai_intake_conversation_engine.run_conversational_turn(
        db_session,
        conversation=conversation,
        session=session,
        version=version,
        latest_body="Are you a bot or a real person?",
        classification=AiIntakeClassification(
            intent=AiIntakeIntent.general_enquiry,
            category=AiIntakeCategory.general_enquiry,
            confidence=0.9,
            department=None,
            requires_follow_up=False,
            follow_up_question=None,
            summary="Customer asks whether the responder is automated.",
            message_facts=AiIntakeExtractedFacts(),
        ),
    )

    assert decision.response_text == "AUDIT-AUTOMATED-ASSISTANT-ANSWER", (
        "The configured 'Are you AI?' reply is never used"
    )


# --- M2: the preview simulator matches live classification ------------------


def test_m2_preview_classifies_with_the_live_classifier(db_session, monkeypatch):
    scope = _Scope(db_session)
    draft = scope.draft(db_session)
    gateway = _Gateway(
        intent="billing_issue",
        category="other_billing_issue",
        confidence=0.95,
    )
    monkeypatch.setattr(ai_intake, "_gateway", lambda: gateway)

    result = ai_conversation_intake.preview_policy_version(
        db_session,
        ai_conversation_intake.AiPolicyPreviewCommand(
            context=_context("audit preview"),
            version_id=draft.version_id,
            customer_message="I was charged twice for this month.",
        ),
    )

    assert result.interpreted_intent == "billing_issue", (
        "The preview classified the message differently from the live "
        f"classifier ({result.interpreted_intent!r})"
    )


# --- M3: configured text is not silently dropped ----------------------------


def test_m3_prospect_guide_survives_long_approved_information():
    state = _engine_state(intent="new_connection")
    policy = {
        "approved_isp_information": "A" * 3990,
        "prospect_guide": "AUDIT-PROSPECT-GUIDE: ask about our business fibre plans.",
    }

    combined = ai_conversation_intake._approved_information(policy, state=state)

    assert combined is not None
    assert "AUDIT-PROSPECT-GUIDE" in combined, (
        "A long approved-information text pushes the prospect guide out"
    )


# --- M4: the owner, not only the web form, enforces policy bounds -----------


def test_m4_owner_refuses_or_bounds_out_of_range_escalation_rules(db_session):
    scope = _Scope(db_session)
    try:
        outcome = scope.draft(
            db_session,
            escalation_rules={
                "confidence_threshold": 5.0,
                "max_clarification_turns": 99,
                "escalate_after_minutes": 0,
            },
        )
    except (DomainError, ValueError):
        return  # Refusing invalid values is a correct fix.

    rules = dict(
        db_session.get(AiIntakePolicyVersion, outcome.version_id).escalation_rules or {}
    )
    assert 0.0 <= float(rules["confidence_threshold"]) <= 1.0
    assert 0 <= int(rules["max_clarification_turns"]) <= 5
    assert 1 <= int(rules["escalate_after_minutes"]) <= 1440


def test_m4_activation_rejects_unknown_channel_override_keys(db_session):
    scope = _Scope(db_session)
    clean = scope.draft(db_session)
    sanity = ai_conversation_intake.validate_policy_version(
        db_session,
        ai_conversation_intake.AiPolicyVersionActivateCommand(
            context=_context(), version_id=clean.version_id
        ),
    )
    assert sanity.valid, f"Baseline draft should be valid: {sanity.errors}"

    typo = scope.draft(
        db_session,
        channel_overrides={"whatsapp": {"buisness_tone": "misspelled key"}},
    )
    result = ai_conversation_intake.validate_policy_version(
        db_session,
        ai_conversation_intake.AiPolicyVersionActivateCommand(
            context=_context(), version_id=typo.version_id
        ),
    )

    assert not result.valid, (
        "A channel override with an unknown key validates and would silently do nothing"
    )


# --- L1: the session turn limit follows the activated policy ----------------


def test_l1_session_turn_limit_follows_the_activated_policy(db_session, monkeypatch):
    scope = _Scope(db_session)
    scope.activated(
        db_session,
        conversational_engine_enabled=True,
        permitted_identifiers=("portal_id",),
        tool_config={
            "customer_lookup": {"enabled": False},
            "subscriber_monitoring": {"enabled": False},
        },
        conversation_policy={"max_turns": 7},
    )
    monkeypatch.setattr(ai_intake, "_gateway", lambda: _Gateway())
    db_session_adapter.release_read_transaction(db_session)

    received = team_inbox_channel_receive.receive_inbound_channel(
        db_session,
        team_inbox_channel_receive.InboundChannelPayload(
            channel_type=InboxChannelType.whatsapp.value,
            contact_address="2348012345678",
            body="My internet is not working",
            external_message_id=f"wamid-audit-{uuid4().hex}",
            external_thread_id=f"thread-{uuid4()}",
            metadata={
                "provider": WHATSAPP_PROVIDER_META,
                "provider_account_scope": scope.account_scope,
            },
        ),
    )
    _process_ai(db_session)

    session = (
        db_session.query(AiIntakeSession)
        .filter(AiIntakeSession.conversation_id == UUID(received.conversation_id))
        .one()
    )
    assert session.max_turns == 7, (
        f"Session turn limit is {session.max_turns}, not the policy's 7"
    )
