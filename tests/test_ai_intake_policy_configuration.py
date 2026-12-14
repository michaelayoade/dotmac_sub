"""Admin-configurable AI intake policy: ownership, versioning and removals.

These regression tests cover the AI intake policy audit findings fixed in
this slice:

* H1 - a canonical policy's runtime projection has one writer (activation);
  the legacy ``/intake-configs`` writer refuses it.
* H2 - the fallback team belongs to the policy version: saving a draft does
  not change live routing, and inbound traffic cannot revert it.
* H3 - removals made in the admin form are applied or explicitly refused,
  never silently ignored.
* M1 - saved settings take effect: disabled intents, a rule's own handoff
  wording and destination team, and the direct "are you AI?" replies.
* M2 - the preview classifies with the live classifier and says when it could
  not.
* M3 - approved information and the prospect guide are bounded separately.
* M4 - the policy owner, not only the web form, refuses out-of-range
  escalation rules and unsupported channel overrides.
* M5 - a stale draft edit cannot overwrite a newer save.
* L1 - a session's turn budget follows the activated version.
* M6 and former code defaults - question wording, question plans,
  playbooks, tool-failure handoffs, the category menu, the identity
  requirement, identifier order, account lookups, classifier history, extra
  handoff phrases, the resolved message and the portal guide are edited,
  bounded by the owner, and read at runtime.
"""

from __future__ import annotations

import inspect
import json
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
    COMPOSITION_APPROVED_INFORMATION_MAX_CHARS,
    AiIntakeCategory,
    AiIntakeClassification,
    AiIntakeContextMessage,
    AiIntakeExtractedFacts,
    AiIntakeIntent,
    AiIntakeMessageRole,
    AiIntakeRequest,
)
from app.schemas.ai_operations import AiIntakeConfigUpsert, AiIntakeDepartmentMapping
from app.services import (
    ai_conversation_intake,
    ai_intake,
    ai_intake_conversation_engine,
    ai_intake_graph,
    team_inbox_channel_receive,
)
from app.services.db_session_adapter import db_session_adapter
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


@pytest.fixture(autouse=True)
def _operator_tenant(db_session):
    provision_operator_tenant(db_session)


def _context(reason: str = "AI intake policy configuration test") -> CommandContext:
    return CommandContext.system(
        actor="test", scope="ai:intake-policy-draft", reason=reason
    )


class _Scope:
    """One registered WhatsApp scope with fallback and technical teams."""

    def __init__(self, db_session):
        self.account_scope = f"policy-phone-{uuid4().hex}"
        _install_whatsapp_scope(db_session, account_scope=self.account_scope)
        self.fallback_id = _team(db_session, f"Policy Fallback {uuid4()}").id
        self.other_fallback_id = _team(db_session, f"Policy Fallback B {uuid4()}").id
        self.technical_id = _team(db_session, f"Policy Technical {uuid4()}").id
        db_session.commit()

    def draft_command(self, **overrides) -> ai_conversation_intake.AiDraftPolicyCommand:
        values: dict[str, object] = {
            "context": _context(),
            "channel_type": InboxChannelType.whatsapp.value,
            "provider": WHATSAPP_PROVIDER_META,
            "account_scope": self.account_scope,
            "fallback_team_id": self.fallback_id,
            "welcome_message": "Hello from the test policy.",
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
                context=_context("activate test policy"), version_id=version_id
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
            "welcome_message": "Hello from the test form.",
            "intent_key": ["technical_support"],
            "intent_display_name": ["Technical support"],
            "intent_description": [""],
            "intent_examples": [""],
            "intent_enabled": ["true"],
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


def _rules_json(*rules: dict[str, object]) -> str:
    """The rule editor's submission: its complete rule list as JSON."""

    return json.dumps(list(rules))


def _conversation_policy(version: AiIntakePolicyVersion) -> dict[str, object]:
    return dict(dict(version.metadata_ or {}).get("conversation_policy") or {})


# --- H1: legacy config API must not detach a live canonical policy ----------


def test_h1_legacy_config_api_cannot_detach_live_canonical_policy(db_session):
    scope = _Scope(db_session)
    activated = scope.activated(db_session)
    policy = db_session.get(AiIntakePolicy, activated.policy_id)
    config_id = policy.legacy_config_id
    assert config_id is not None
    command = ai_intake.UpsertAiIntakeConfigCommand(
        context=CommandContext.system(
            actor="user:legacy-api",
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
    with pytest.raises(ai_intake.AiIntakeConfigOwnedByPolicyError) as refused:
        ai_intake.upsert_config(db_session, command)

    assert refused.value.code == "ai.intake.config_owned_by_policy"
    assert refused.value.retryable is False
    db_session.expire_all()
    config = db_session.get(AiIntakeConfig, config_id)
    assert config.instructions != "Written through the legacy JSON API."
    assert (
        dict(config.metadata_ or {}).get("compatibility_source")
        == ai_intake.CANONICAL_POLICY_COMPATIBILITY_SOURCE
    )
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


def test_h2_admin_form_shows_the_drafts_fallback_team(db_session):
    scope = _Scope(db_session)
    scope.activated(db_session)
    scope.draft(db_session, fallback_team_id=scope.other_fallback_id)

    context = ai_conversation_intake.admin_policy_context(
        db_session, include_testing_data=False
    )

    # Re-saving the form must not silently restore the live team.
    assert context["ai_intake_fallback_team_id"] == scope.other_fallback_id


def test_h2_versions_drafted_before_versioning_inherit_the_policy_team():
    team_id = uuid4()
    policy = AiIntakePolicy(fallback_team_id=team_id)
    legacy = AiIntakePolicyVersion(metadata_={"conversation_policy": {}})
    cleared = AiIntakePolicyVersion(
        metadata_={ai_conversation_intake.VERSION_FALLBACK_TEAM_KEY: None}
    )
    malformed = AiIntakePolicyVersion(
        metadata_={ai_conversation_intake.VERSION_FALLBACK_TEAM_KEY: "not-a-uuid"}
    )

    assert ai_conversation_intake.version_fallback_team_id(policy, legacy) == team_id
    assert ai_conversation_intake.version_fallback_team_id(policy, None) == team_id
    assert ai_conversation_intake.version_fallback_team_id(policy, cleared) is None
    assert ai_conversation_intake.version_fallback_team_id(policy, malformed) is None


# --- H3: removals made in the admin form are applied ------------------------


def test_h3_admin_can_delete_the_last_troubleshooting_rule(db_session, monkeypatch):
    scope = _Scope(db_session)
    first = _save_form(
        db_session,
        monkeypatch,
        scope,
        troubleshooting_rules_json=_rules_json(
            {
                "condition": {
                    "type": "intent",
                    "operator": "equals",
                    "value": "technical_support",
                },
                "action": "provide_guidance",
                "response": "RULE-TO-DELETE",
                "enabled": True,
            }
        ),
    )
    assert "status=success" in first
    saved_rules = _conversation_policy(_draft_version(db_session, scope)).get(
        "troubleshooting_rules"
    )
    assert any(rule.get("response") == "RULE-TO-DELETE" for rule in saved_rules)

    # Removing the last rule: the editor submits its (dirty) JSON state.
    second = _save_form(db_session, monkeypatch, scope, troubleshooting_rules_json="[]")

    assert "status=success" in second
    remaining = (
        _conversation_policy(_draft_version(db_session, scope)).get(
            "troubleshooting_rules"
        )
        or []
    )
    assert not any(
        isinstance(rule, dict) and rule.get("response") == "RULE-TO-DELETE"
        for rule in remaining
    ), "The deleted troubleshooting rule is still in the saved draft"


def test_h3_unticking_every_identifier_is_refused(db_session, monkeypatch):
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

    assert "status=error" in location
    assert "identifier" in location
    # The refused save changed nothing.
    assert dict(_draft_version(db_session, scope).metadata_ or {}).get(
        "permitted_identifiers"
    ) == ["portal_id"]


def test_h3_admin_can_remove_a_channel_override(db_session, monkeypatch):
    scope = _Scope(db_session)
    _save_form(
        db_session,
        monkeypatch,
        scope,
        channel_overrides_json='{"whatsapp": {"business_tone": "OVERRIDE-TONE"}}',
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


# --- M1: settings that are saved take effect -------------------------------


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
    def candidates(enabled: bool):
        policy = {
            "intent_definitions": [
                {
                    "key": "technical_support",
                    "enabled": enabled,
                    "required_fields": ["los_state"],
                }
            ]
        }
        return ai_intake_conversation_engine._question_candidates(
            _engine_state(), policy
        )

    assert any(
        candidate.priority_source == "required_fields" for candidate in candidates(True)
    )
    assert not any(
        candidate.priority_source == "required_fields"
        for candidate in candidates(False)
    ), "A disabled intent definition still dictates which questions are asked"


def test_m1_disabled_intent_does_not_restrict_tools():
    policy = {
        "tools": {"subscriber_monitoring": {"enabled": True}},
        "intent_definitions": [
            {
                "key": "technical_support",
                "enabled": False,
                "allowed_tools": ["customer_lookup"],
            }
        ],
    }

    assert ai_intake_conversation_engine._tool_enabled_for_intent(
        policy, "subscriber_monitoring", "technical_support"
    )


def _handoff_rule_decision(db_session, *, rule: dict[str, object]):
    policy = {
        "troubleshooting_rules": [rule],
        "handoff": {
            "customer_message": "GLOBAL-HANDOFF",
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
    assert decision.state.destination_team_id == destination
    # No rule wording: the global handoff message is the default.
    assert decision.response_text == "GLOBAL-HANDOFF"


def test_m1_troubleshooting_handoff_uses_the_rule_response(db_session):
    decision = _handoff_rule_decision(
        db_session,
        rule={
            "condition": {"type": "intent", "intent": "technical_support"},
            "action": "handoff",
            "response": "RULE-SPECIFIC-HANDOFF",
            "enabled": True,
        },
    )

    assert decision is not None and decision.action == "handoff"
    assert decision.response_text == "RULE-SPECIFIC-HANDOFF"


@pytest.mark.parametrize(
    ("message", "kind"),
    [
        ("Are you a bot?", "direct_ai_question"),
        ("Am I chatting with an AI", "direct_ai_question"),
        ("Are you a bot or a real person?", "direct_ai_question"),
        ("Is this a real person?", "direct_human_question"),
        ("Am I talking to a human?", "direct_human_question"),
        # Asking to be transferred is a human request, not a question.
        ("Can I talk to a real person?", None),
        ("I want to speak with a human", None),
        ("My internet is down", None),
        (
            "Are you a bot? " + "My router shows a red light and nothing works. " * 5,
            None,
        ),
    ],
)
def test_m1_automation_questions_are_recognised(message, kind):
    assert ai_intake_conversation_engine.automation_question_kind(message) == kind


def _direct_question_turn(
    db_session, *, templates: dict[str, str], body: str, langgraph: bool = False
):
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
            "conversation_templates": templates,
            **({"conversation_engine_mode": "langgraph_v1"} if langgraph else {}),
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
    run_turn = (
        ai_intake_graph.run_ai_intake_graph
        if langgraph
        else ai_intake_conversation_engine.run_conversational_turn
    )
    return run_turn(
        db_session,
        conversation=conversation,
        session=session,
        version=version,
        latest_body=body,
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


@pytest.mark.parametrize("langgraph", [False, True], ids=["custom", "langgraph"])
def test_m1_direct_ai_question_template_is_sent(db_session, langgraph):
    decision = _direct_question_turn(
        db_session,
        templates={"direct_ai_question": "CONFIGURED-AUTOMATED-ASSISTANT-ANSWER"},
        body="Are you a bot or a real person?",
        langgraph=langgraph,
    )

    assert decision.action == "respond"
    # Admin-approved wording is sent exactly, not rephrased by the model.
    assert decision.metadata["verbatim_reply_purpose"] == (
        ai_intake_conversation_engine.AUTOMATION_QUESTION_REPLY_PURPOSE
    )
    assert decision.response_text == "CONFIGURED-AUTOMATED-ASSISTANT-ANSWER"
    assert decision.metadata["reason"] == "direct_ai_question"
    # Asking what you are talking to is not a request for staff.
    assert decision.state.human_requested is False


def test_m1_direct_human_question_template_is_sent(db_session):
    decision = _direct_question_turn(
        db_session,
        templates={"direct_human_question": "CONFIGURED-NOT-A-HUMAN-ANSWER"},
        body="Am I talking to a human?",
    )

    assert decision.action == "respond"
    assert decision.response_text == "CONFIGURED-NOT-A-HUMAN-ANSWER"


@pytest.mark.parametrize("langgraph", [False, True], ids=["custom", "langgraph"])
def test_m1_transfer_request_still_hands_off_when_templates_exist(
    db_session, langgraph
):
    decision = _direct_question_turn(
        db_session,
        templates={
            "direct_ai_question": "CONFIGURED-AUTOMATED-ASSISTANT-ANSWER",
            "direct_human_question": "CONFIGURED-NOT-A-HUMAN-ANSWER",
        },
        body="Can I talk to a real person please",
        langgraph=langgraph,
    )

    assert decision.action == "handoff"
    assert decision.metadata["reason"] == "human_requested"


# --- M2: the preview classifies like live traffic ---------------------------


def _preview(db_session, version_id: UUID, message: str):
    return ai_conversation_intake.preview_policy_version(
        db_session,
        ai_conversation_intake.AiPolicyPreviewCommand(
            context=_context("preview test"),
            version_id=version_id,
            customer_message=message,
        ),
    )


def test_m2_preview_classifies_with_the_live_classifier(db_session, monkeypatch):
    scope = _Scope(db_session)
    draft = scope.draft(db_session)
    gateway = _Gateway(
        intent="billing_issue",
        category="other_billing_issue",
        confidence=0.95,
    )
    monkeypatch.setattr(ai_intake, "_gateway", lambda: gateway)

    result = _preview(db_session, draft.version_id, "I was charged twice this month.")

    assert gateway.calls == 1
    assert result.interpreted_intent == "billing_issue"
    assert result.classification_source == "classifier"


def test_m2_preview_says_when_the_classifier_was_unavailable(db_session, monkeypatch):
    scope = _Scope(db_session)
    draft = scope.draft(db_session)
    monkeypatch.setattr(
        ai_intake, "_gateway", lambda: _Gateway(error=RuntimeError("offline"))
    )

    result = _preview(db_session, draft.version_id, "My internet is not working")

    assert result.classification_source == "offline_rules"
    assert result.interpreted_intent == "technical_support"


def test_m2_preview_applies_the_drafts_confidence_threshold(db_session, monkeypatch):
    scope = _Scope(db_session)
    draft = scope.draft(
        db_session,
        escalation_rules={
            "confidence_threshold": 0.9,
            "allow_followup_questions": True,
            "max_clarification_turns": 1,
            "escalate_after_minutes": 5,
        },
    )
    gateway = _Gateway(confidence=0.8)
    monkeypatch.setattr(ai_intake, "_gateway", lambda: gateway)

    outcome = ai_intake.classify_preview_message(
        db_session,
        ai_intake.AiIntakePreviewClassificationQuery(
            policy_id=draft.policy_id,
            scope_key=draft.scope_key,
            channel_type=InboxChannelType.whatsapp.value,
            provider=WHATSAPP_PROVIDER_META,
            account_scope=scope.account_scope,
            body="My internet is not working",
            instructions=None,
            confidence_threshold=0.9,
            allow_follow_up_questions=True,
            clarification_questions=ai_conversation_intake.DEFAULT_CLARIFICATION_QUESTIONS,
            allow_category_menu_clarification=False,
        ),
    )

    assert outcome.classification is not None
    assert outcome.classification.requires_follow_up is True


# --- M3: configured text is not silently dropped ----------------------------


def test_m3_prospect_guide_survives_long_approved_information():
    state = _engine_state(intent="new_connection")
    policy = {
        "approved_isp_information": "A" * 3990,
        "prospect_guide": "PROSPECT-GUIDE: ask about our business fibre plans.",
    }

    combined = ai_conversation_intake._approved_information(policy, state=state)

    assert combined is not None
    assert combined.startswith("A" * 3990)
    assert combined.endswith("PROSPECT-GUIDE: ask about our business fibre plans.")


def test_m3_full_length_texts_fit_the_composition_contract():
    state = _engine_state(intent="new_connection")
    policy = {
        "approved_isp_information": "A" * 5000,
        "prospect_guide": "B" * 5000,
    }

    combined = ai_conversation_intake._approved_information(policy, state=state)

    assert combined is not None
    assert combined.count("A") == 4000
    assert combined.count("B") == 4000
    assert len(combined) <= COMPOSITION_APPROVED_INFORMATION_MAX_CHARS


def test_m3_handoff_message_is_not_cut_below_the_form_limit():
    message = "H" * 1100
    response = ai_intake_conversation_engine._handoff_response(
        {"handoff": {"customer_message": message}}, default="default"
    )

    assert response == message


# --- M4: the owner, not only the web form, enforces policy bounds -----------


@pytest.mark.parametrize(
    "rules",
    [
        {"confidence_threshold": 5.0},
        {"max_clarification_turns": 99},
        {"escalate_after_minutes": 0},
        {"customer_response_timeout_minutes": 5000},
        {"max_clarification_turns": 1.5},
        {"confidence_threshold": "high"},
    ],
)
def test_m4_owner_refuses_out_of_range_escalation_rules(db_session, rules):
    scope = _Scope(db_session)

    with pytest.raises(ValueError):
        scope.draft(db_session, escalation_rules=rules)


def test_m4_owner_refuses_unknown_channel_override_settings(db_session):
    scope = _Scope(db_session)

    with pytest.raises(ValueError, match="buisness_tone"):
        scope.draft(
            db_session,
            channel_overrides={"whatsapp": {"buisness_tone": "misspelled key"}},
        )
    with pytest.raises(ValueError, match="not a supported AI intake channel"):
        scope.draft(
            db_session,
            channel_overrides={"telegram": {"business_tone": "Unsupported channel"}},
        )


def test_m4_activation_rejects_unknown_channel_override_keys(db_session):
    scope = _Scope(db_session)
    draft = scope.draft(db_session)
    version = db_session.get(AiIntakePolicyVersion, draft.version_id)
    # A draft written before the owner refused unknown keys.
    version.metadata_ = {
        **dict(version.metadata_ or {}),
        "channel_overrides": {"whatsapp": {"buisness_tone": "misspelled key"}},
    }
    db_session.commit()

    result = ai_conversation_intake.validate_policy_version(
        db_session,
        ai_conversation_intake.AiPolicyVersionActivateCommand(
            context=_context(), version_id=draft.version_id
        ),
    )

    assert not result.valid
    assert "buisness_tone" in result.errors[0]


def test_m4_activation_requires_active_rule_destination_teams(db_session):
    scope = _Scope(db_session)
    draft = scope.draft(
        db_session,
        conversation_policy={
            "troubleshooting_rules": [
                {
                    "condition": {"type": "intent", "intent": "technical_support"},
                    "action": "handoff",
                    "destination_team_id": str(uuid4()),
                    "enabled": True,
                }
            ]
        },
    )

    result = ai_conversation_intake.validate_policy_version(
        db_session,
        ai_conversation_intake.AiPolicyVersionActivateCommand(
            context=_context(), version_id=draft.version_id
        ),
    )

    assert not result.valid
    assert "destination team" in result.errors[0]


# --- M5: a stale draft edit cannot overwrite a newer save -------------------


def test_m5_stale_draft_edit_is_refused(db_session, monkeypatch):
    scope = _Scope(db_session)
    _save_form(db_session, monkeypatch, scope, business_tone="FIRST")
    draft = _draft_version(db_session, scope)
    loaded_id = str(draft.id)
    loaded_revision = str(ai_conversation_intake.draft_revision(draft))

    # Another admin saves after this editor loaded the page.
    newer = _save_form(
        db_session,
        monkeypatch,
        scope,
        business_tone="SECOND",
        expected_draft_version_id=loaded_id,
        expected_draft_revision=loaded_revision,
    )
    assert "status=success" in newer

    stale = _save_form(
        db_session,
        monkeypatch,
        scope,
        business_tone="STALE",
        expected_draft_version_id=loaded_id,
        expected_draft_revision=loaded_revision,
    )

    assert "status=error" in stale
    assert _draft_version(db_session, scope).business_tone == "SECOND"


def test_m5_admin_context_exposes_the_draft_revision(db_session):
    scope = _Scope(db_session)
    scope.draft(db_session)
    scope.draft(db_session, business_tone="Saved twice")

    context = ai_conversation_intake.admin_policy_context(
        db_session, include_testing_data=False
    )

    assert context["ai_intake_draft_revision"] == 2


# --- L1: the session turn budget follows the activated version --------------


def test_l1_session_turn_budget_follows_the_activated_version(db_session, monkeypatch):
    scope = _Scope(db_session)
    scope.activated(
        db_session,
        conversational_engine_enabled=True,
        permitted_identifiers=("portal_id",),
        tool_config={
            "customer_lookup": {"enabled": False},
            "subscriber_monitoring": {"enabled": False},
        },
        escalation_rules={
            "confidence_threshold": 0.75,
            "allow_followup_questions": True,
            "max_clarification_turns": 3,
            "escalate_after_minutes": 5,
        },
    )
    monkeypatch.setattr(ai_intake, "_gateway", lambda: _Gateway())
    db_session_adapter.release_read_transaction(db_session)

    received = team_inbox_channel_receive.receive_inbound_channel(
        db_session,
        team_inbox_channel_receive.InboundChannelPayload(
            channel_type=InboxChannelType.whatsapp.value,
            contact_address="2348012345678",
            body="My internet is not working",
            external_message_id=f"wamid-policy-{uuid4().hex}",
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
    # Three clarification turns, plus the first.
    assert session.max_turns == 4


# --- Rule editor: one rule shape, nothing lost on save ----------------------


def _saved_rules(db_session, scope: _Scope) -> list[dict[str, object]]:
    return list(
        _conversation_policy(_draft_version(db_session, scope)).get(
            "troubleshooting_rules"
        )
        or []
    )


def test_rule_field_condition_keeps_its_field_and_matches(db_session, monkeypatch):
    scope = _Scope(db_session)
    location = _save_form(
        db_session,
        monkeypatch,
        scope,
        troubleshooting_rules_json=_rules_json(
            {
                "condition": {
                    "type": "field_present",
                    "operator": "equals",
                    "field": "portal_id",
                },
                "action": "provide_guidance",
                "response": "Thanks, I have your portal ID.",
                "enabled": True,
            }
        ),
    )

    assert "status=success" in location
    (rule,) = _saved_rules(db_session, scope)
    assert rule["condition"]["field"] == "portal_id"
    state = _engine_state()
    state.portal_id = "12345"
    decision = ai_intake_conversation_engine._configured_troubleshooting_decision(
        db_session,
        state,
        {"troubleshooting_rules": [rule], "tools": {}},
        conversation=InboxConversation(
            id=uuid4(), channel_type=InboxChannelType.whatsapp.value
        ),
        tool_mode="simulation",
    )
    assert decision is not None
    assert decision.response_text == "Thanks, I have your portal ID."


@pytest.mark.parametrize(
    "rule",
    [
        {"condition": {"type": "sentiment", "value": "angry"}, "action": "handoff"},
        {"condition": {"type": "intent", "value": "billing_issue"}, "action": "route"},
        {"condition": {"type": "field_present", "field": ""}, "action": "handoff"},
        {
            "condition": {"type": "intent", "value": "billing_issue"},
            "action": "execute_tool",
            "tool": "",
        },
        {
            "condition": {"type": "intent", "value": "billing_issue"},
            "action": "provide_guidance",
            "response": "",
        },
    ],
    ids=[
        "unsupported-condition",
        "unsupported-action",
        "field-without-field",
        "tool-without-tool",
        "guidance-without-text",
    ],
)
def test_rule_the_engine_cannot_run_is_refused(db_session, monkeypatch, rule):
    scope = _Scope(db_session)

    location = _save_form(
        db_session, monkeypatch, scope, troubleshooting_rules_json=_rules_json(rule)
    )

    assert "status=error" in location


def test_legacy_rule_shapes_are_converted_not_lost():
    legacy_fact = ai_conversation_intake.normalize_troubleshooting_rule(
        {
            "condition": {"fact": "los_red", "equals": True},
            "action": "handoff",
            "reason": "red_los",
        },
        strict=True,
    )
    earlier_editor = ai_conversation_intake.normalize_troubleshooting_rule(
        {
            "condition": {"type": "intent", "intent": "technical_support"},
            "action": {"type": "handoff", "destination_team_id": "team-1"},
            "enabled": "on",
        },
        strict=False,
    )

    assert legacy_fact["condition"] == {
        "type": "field_value",
        "operator": "equals",
        "value": True,
        "field": "los_red",
    }
    assert legacy_fact["reason"] == "red_los"
    assert earlier_editor["action"] == "handoff"
    assert earlier_editor["destination_team_id"] == "team-1"
    assert earlier_editor["condition"]["value"] == "technical_support"
    assert earlier_editor["enabled"] is True


def test_converted_legacy_rule_still_matches():
    rule = ai_conversation_intake.normalize_troubleshooting_rule(
        {"condition": {"fact": "los_red", "equals": True}, "action": "handoff"},
        strict=True,
    )
    state = _engine_state()
    state.collected_facts["los_red"] = True
    as_text = {**rule["condition"], "value": "true"}

    assert ai_intake_conversation_engine._condition_matches(state, rule["condition"])
    assert ai_intake_conversation_engine._condition_matches(state, as_text)


def test_editor_shows_saved_rules_and_resaving_keeps_them(db_session, monkeypatch):
    scope = _Scope(db_session)
    rule = {
        "condition": {"type": "category", "operator": "equals", "value": "no_internet"},
        "action": "handoff",
        "response": "KEEP-ME",
        "enabled": True,
    }
    _save_form(
        db_session, monkeypatch, scope, troubleshooting_rules_json=_rules_json(rule)
    )

    context = ai_conversation_intake.admin_policy_context(
        db_session, include_testing_data=False
    )
    shown = context["ai_intake_troubleshooting_rules"]
    assert [item["response"] for item in shown] == ["KEEP-ME"]

    # An unrelated save submits the editor's unchanged rule list.
    _save_form(
        db_session,
        monkeypatch,
        scope,
        business_tone="Changed something else",
        troubleshooting_rules_json=json.dumps(shown),
    )

    assert [item["response"] for item in _saved_rules(db_session, scope)] == ["KEEP-ME"]


def test_editor_shows_the_built_in_rule_when_none_are_saved(db_session):
    scope = _Scope(db_session)
    scope.draft(db_session)

    context = ai_conversation_intake.admin_policy_context(
        db_session, include_testing_data=False
    )

    (rule,) = context["ai_intake_troubleshooting_rules"]
    assert rule["condition"]["field"] == "los_red"
    assert rule["action"] == "handoff"


# --- Intents: saved fields take effect ------------------------------------


def test_intent_marked_hand_off_skips_ai_troubleshooting():
    state = _engine_state(intent="billing_issue")
    state.confidence = 0.9
    policy = {
        "intent_definitions": [
            {"key": "billing_issue", "enabled": True, "handoff": {"enabled": True}},
            {"key": "technical_support", "handoff": {"enabled": False}},
        ]
    }

    assert ai_intake_conversation_engine._should_handoff_after_classification(
        state, policy
    )
    state.current_intent = "technical_support"
    assert not ai_intake_conversation_engine._should_handoff_after_classification(
        state, policy
    )


def test_classifier_prompt_carries_intent_descriptions_and_examples():
    guidance = ai_intake.intent_guidance_from_definitions(
        [
            {
                "key": "billing_issue",
                "description": "Charges, refunds and payment problems.",
                "examples": ["I was debited twice", "", "Refund my money"],
            },
            {
                "key": "technical_support",
                "enabled": False,
                "description": "DISABLED-INTENT-TEXT",
            },
            {"key": "not_an_intent", "description": "ignored"},
        ]
    )

    assert [item.intent.value for item in guidance] == ["billing_issue"]
    assert guidance[0].examples == ("I was debited twice", "Refund my money")
    prompt = ai_intake._intent_guidance_prompt(guidance)
    assert "Charges, refunds and payment problems." in prompt
    assert "I was debited twice" in prompt
    assert "DISABLED-INTENT-TEXT" not in prompt


class _SystemRecordingGateway(_Gateway):
    def __init__(self) -> None:
        super().__init__()
        self.systems: list[str] = []

    def generate_with_fallback(self, _db, **kwargs):
        self.systems.append(str(kwargs.get("system") or ""))
        return super().generate_with_fallback(_db, **kwargs)


def test_live_classifier_receives_activated_intent_guidance(db_session, monkeypatch):
    scope = _Scope(db_session)
    scope.activated(
        db_session,
        intent_definitions=(
            {
                "key": "technical_support",
                "description": "LIVE-GUIDANCE: outages and slow internet.",
                "examples": ["my wifi keeps dropping"],
            },
        ),
    )
    gateway = _SystemRecordingGateway()
    monkeypatch.setattr(ai_intake, "_gateway", lambda: gateway)

    db_session_adapter.release_read_transaction(db_session)
    team_inbox_channel_receive.receive_inbound_channel(
        db_session,
        team_inbox_channel_receive.InboundChannelPayload(
            channel_type=InboxChannelType.whatsapp.value,
            contact_address="2348012345678",
            body="My internet is not working",
            external_message_id=f"wamid-guidance-{uuid4().hex}",
            external_thread_id=f"thread-{uuid4()}",
            metadata={
                "provider": WHATSAPP_PROVIDER_META,
                "provider_account_scope": scope.account_scope,
            },
        ),
    )
    _process_ai(db_session)

    assert any("LIVE-GUIDANCE" in system for system in gateway.systems)


def test_activation_refuses_intent_text_the_classifier_would_cut(db_session):
    scope = _Scope(db_session)
    draft = scope.draft(
        db_session,
        intent_definitions=(
            {
                "key": "technical_support",
                "examples": [f"example {index}" for index in range(6)],
            },
        ),
    )

    result = ai_conversation_intake.validate_policy_version(
        db_session,
        ai_conversation_intake.AiPolicyVersionActivateCommand(
            context=_context(), version_id=draft.version_id
        ),
    )

    assert not result.valid
    assert "examples" in result.errors[0]


# --- Profile-completion team reaches the runtime ----------------------------


def test_profile_completion_team_is_projected_on_activation(db_session):
    scope = _Scope(db_session)
    activated = scope.activated(
        db_session,
        data_cleanup_policy={
            "production_collection_enabled": False,
            "support_team_id": str(scope.other_fallback_id),
        },
    )

    db_session.expire_all()
    policy = db_session.get(AiIntakePolicy, activated.policy_id)
    config = db_session.get(AiIntakeConfig, policy.legacy_config_id)
    assert str(dict(config.metadata_ or {}).get("data_cleaning_support_team_id")) == (
        str(scope.other_fallback_id)
    )


# --- M6 and former code defaults: editable, bounded, and live --------------


def _behaviour_form(**overrides) -> dict[str, object]:
    """The behaviour fields as the current editor submits them."""

    values: dict[str, object] = {
        "behaviour_settings_present": True,
        "allow_category_menu_clarification": True,
        "require_identity_before_tools": False,
        "tool_failure_handoff": ["subscriber_monitoring:unavailable"],
        "identity_lookup_limit": 3,
        "classifier_history_messages": 10,
        "additional_handoff_phrases": "Escalate this\nmanager please",
        "resolved_message": "All sorted. Message us again any time.",
        "data_cleanup_max_attempts": 1,
    }
    values.update(overrides)
    return values


def test_editor_saves_behaviour_settings_and_shows_them_again(db_session, monkeypatch):
    scope = _Scope(db_session)

    location = _save_form(db_session, monkeypatch, scope, **_behaviour_form())

    assert "status=success" in location
    version = _draft_version(db_session, scope)
    policy = _conversation_policy(version)
    assert policy["allow_category_menu_clarification"] is True
    assert policy["require_identity_before_tools"] is False
    assert policy["tool_failure_handoff_statuses"] == {
        "subscriber_monitoring": ["unavailable"]
    }
    assert policy["identity_lookup_limit"] == 3
    assert policy["classifier_history_messages"] == 10
    assert policy["additional_handoff_phrases"] == ["escalate this", "manager please"]
    templates = dict(version.metadata_ or {})["conversation_templates"]
    assert templates["resolved_message"] == "All sorted. Message us again any time."
    assert dict(version.data_cleanup_policy or {})["max_attempts"] == 1

    context = ai_conversation_intake.admin_policy_context(
        db_session, include_testing_data=False
    )
    assert context["ai_intake_identity_lookup_limit"] == 3
    assert context["ai_intake_classifier_history_messages"] == 10
    assert context["ai_intake_additional_handoff_phrases"] == [
        "escalate this",
        "manager please",
    ]
    assert context["ai_intake_tool_failure_handoffs"] == {
        "subscriber_monitoring": ["unavailable"]
    }


def test_a_form_without_the_behaviour_fields_leaves_them_alone(db_session, monkeypatch):
    scope = _Scope(db_session)
    _save_form(db_session, monkeypatch, scope, **_behaviour_form())

    # An older client that knows none of these fields.
    location = _save_form(db_session, monkeypatch, scope)

    assert "status=success" in location
    policy = _conversation_policy(_draft_version(db_session, scope))
    assert policy["require_identity_before_tools"] is False
    assert policy["identity_lookup_limit"] == 3
    assert policy["tool_failure_handoff_statuses"] == {
        "subscriber_monitoring": ["unavailable"]
    }


def test_every_behaviour_setting_has_an_editor_field():
    form = inbox_routes._AiBehaviourSettingsForm(
        present=True,
        allow_category_menu_clarification=True,
        require_identity_before_tools=True,
        tool_failure_handoff=("customer_lookup:unavailable",),
        identity_lookup_limit=2,
        classifier_history_messages=6,
        additional_handoff_phrases="escalate",
        fact_question_key=("los_state",),
        fact_question_text=("What colour is the LOS light?",),
        fact_question_purpose=("",),
        inquiry_plans_enabled=True,
        inquiry_plans_json="[]",
        playbooks_json="[]",
        portal_guide_enabled=True,
        portal_guide_intro="",
        portal_guide_key=("customer:login",),
        portal_guide_title=("",),
        portal_guide_steps=("",),
        portal_guide_entry_enabled=("customer:login",),
    )

    settings = inbox_routes._ai_behaviour_settings_from_form(form)

    missing = set(ai_conversation_intake.BEHAVIOUR_SETTING_KEYS) - set(settings)
    assert not missing, f"No editor field writes: {sorted(missing)}"


def test_identifiers_are_saved_in_the_order_chosen(db_session, monkeypatch):
    scope = _Scope(db_session)

    _save_form(
        db_session,
        monkeypatch,
        scope,
        identifier_order="registered_email,portal_id",
        request_portal_id=True,
        request_registered_email=True,
        request_registered_phone=True,
    )

    metadata = dict(_draft_version(db_session, scope).metadata_ or {})
    assert metadata["permitted_identifiers"] == [
        "registered_email",
        "portal_id",
        "registered_phone",
    ]
    context = ai_conversation_intake.admin_policy_context(
        db_session, include_testing_data=False
    )
    assert context["ai_intake_identifier_order"][0] == "registered_email"


@pytest.mark.parametrize(
    "fields",
    [
        {"identity_lookup_limit": 9},
        {"classifier_history_messages": 0},
        {"additional_handoff_phrases": "hi"},
        {"tool_failure_handoff": ["subscriber_monitoring:timeout"]},
    ],
    ids=["lookup-limit", "history", "short-phrase", "unknown-failure"],
)
def test_behaviour_values_out_of_range_are_refused(db_session, monkeypatch, fields):
    scope = _Scope(db_session)

    location = _save_form(db_session, monkeypatch, scope, **_behaviour_form(**fields))

    assert "status=error" in location


def test_question_wording_reaches_the_engine():
    policy = {
        "fact_questions": {
            "los_state": {
                "question": "Is the LOS light on your router red?",
                "purpose": "Find out whether the LOS light is red.",
            }
        }
    }

    candidates = ai_intake_conversation_engine._question_candidates(
        _engine_state(), policy
    )

    los = next(item for item in candidates if item.key == "los_state")
    assert los.fallback_prompt == "Is the LOS light on your router red?"
    assert los.purpose == "Find out whether the LOS light is red."
    assert (
        ai_intake_conversation_engine._field_question(policy, "los_state")
        == "Is the LOS light on your router red?"
    )


def test_question_wording_equal_to_the_default_is_not_stored(db_session, monkeypatch):
    scope = _Scope(db_session)
    default = ai_intake_conversation_engine.SAFE_FALLBACK_QUESTION_COPY["los_state"]

    _save_form(
        db_session,
        monkeypatch,
        scope,
        fact_question_key=["los_state", "payment_date"],
        fact_question_text=[default, "On what date did you pay?"],
        fact_question_purpose=["", ""],
    )

    assert _conversation_policy(_draft_version(db_session, scope))[
        "fact_questions"
    ] == {"payment_date": {"question": "On what date did you pay?", "purpose": ""}}


def _plan(**overrides) -> dict[str, object]:
    plan: dict[str, object] = {
        "key": "",
        "intent": "technical_support",
        "category": "no_internet",
        "allowed_tools": ["customer_lookup"],
        "tone_requirements": "",
        "facts": [
            {
                "key": "los_state",
                "priority": "90",
                "required": True,
                "purpose": "",
                "fallback_prompt": "",
            }
        ],
    }
    plan.update(overrides)
    return plan


def test_question_plans_are_saved_from_the_editor_and_can_be_switched_off(
    db_session, monkeypatch
):
    scope = _Scope(db_session)

    on = _save_form(
        db_session,
        monkeypatch,
        scope,
        inquiry_plans_enabled=True,
        inquiry_plans_json=json.dumps([_plan()]),
    )

    assert "status=success" in on
    (plan,) = _conversation_policy(_draft_version(db_session, scope))["inquiry_plans"]
    assert plan["facts"] == [{"key": "los_state", "priority": 90, "required": True}]
    assert plan["key"] == "technical_support_no_internet"

    off = _save_form(
        db_session,
        monkeypatch,
        scope,
        inquiry_plans_enabled=False,
        inquiry_plans_json=json.dumps([_plan()]),
    )

    assert "status=success" in off
    assert "inquiry_plans" not in _conversation_policy(
        _draft_version(db_session, scope)
    )


def test_switching_question_plans_on_with_no_plan_is_refused(db_session, monkeypatch):
    scope = _Scope(db_session)

    location = _save_form(
        db_session,
        monkeypatch,
        scope,
        inquiry_plans_enabled=True,
        inquiry_plans_json="[]",
    )

    assert "status=error" in location


def test_editor_offers_the_built_in_plans_when_none_are_saved(db_session):
    scope = _Scope(db_session)
    scope.draft(db_session)

    context = ai_conversation_intake.admin_policy_context(
        db_session, include_testing_data=False
    )

    assert context["ai_intake_inquiry_plans_enabled"] is False
    assert len(context["ai_intake_inquiry_plans"]) == len(
        ai_intake_conversation_engine.DEFAULT_INQUIRY_PLANS
    )


def _playbooks_json(*steps: dict[str, object]) -> str:
    return json.dumps(
        [
            {
                "key": "",
                "intent": "technical_support",
                "category": "",
                "acknowledgement": "",
                "steps": list(steps),
            }
        ]
    )


def test_playbooks_are_saved_from_the_editor(db_session, monkeypatch):
    scope = _Scope(db_session)
    scope.draft(
        db_session,
        conversation_policy={
            "first_line_playbooks": [
                {
                    "intent": "billing_issue",
                    "steps": [{"action": "respond", "response": "OLD"}],
                }
            ]
        },
    )

    location = _save_form(
        db_session,
        monkeypatch,
        scope,
        playbooks_json=_playbooks_json(
            {
                "condition": {"type": "", "operator": "equals", "value": ""},
                "action": "provide_guidance",
                "response": "Please restart the router and wait two minutes.",
                "enabled": True,
            }
        ),
    )

    assert "status=success" in location
    policy = _conversation_policy(_draft_version(db_session, scope))
    assert "first_line_playbooks" not in policy
    (playbook,) = policy["playbooks"]
    (step,) = playbook["steps"]
    assert "condition" not in step
    assert step["action"] == "provide_guidance"


def test_a_playbook_step_the_engine_cannot_run_is_refused(db_session, monkeypatch):
    scope = _Scope(db_session)

    location = _save_form(
        db_session,
        monkeypatch,
        scope,
        playbooks_json=_playbooks_json(
            {"condition": {"type": "sentiment"}, "action": "provide_guidance"}
        ),
    )

    assert "status=error" in location


def _playbook_decision(db_session, *steps: dict[str, object], **policy_values):
    policy: dict[str, object] = {
        "playbooks": [
            {"key": "tech", "intent": "technical_support", "steps": list(steps)}
        ],
        "handoff": {
            "customer_message": "GLOBAL",
            "summary_template": "",
            "announce_destination": False,
        },
        "tools": {},
        **policy_values,
    }
    state = _engine_state()
    decision = ai_intake_conversation_engine._configured_playbook_decision(
        db_session,
        state,
        policy,
        conversation=InboxConversation(
            id=uuid4(), channel_type=InboxChannelType.whatsapp.value
        ),
        tool_mode="simulation",
    )
    return state, decision


def test_playbook_handoff_step_routes_to_its_team(db_session):
    team_id = str(uuid4())

    state, decision = _playbook_decision(
        db_session,
        {
            "action": "handoff",
            "destination_team_id": team_id,
            "response": "STEP-HANDOFF",
        },
    )

    assert decision is not None
    assert decision.response_text == "STEP-HANDOFF"
    assert state.destination_team_id == team_id


def test_disabled_playbook_step_is_skipped(db_session):
    _state, decision = _playbook_decision(
        db_session,
        {"action": "provide_guidance", "response": "SKIPPED", "enabled": False},
        {"action": "provide_guidance", "response": "SENT"},
    )

    assert decision is not None
    assert decision.response_text == "SENT"


def test_resolved_message_comes_from_the_policy(db_session):
    _state, decision = _playbook_decision(
        db_session,
        {"action": "mark_resolved"},
        resolved_message="ALL-SORTED",
    )

    assert decision is not None
    assert decision.response_text == "ALL-SORTED"


def test_account_lookup_limit_comes_from_the_policy_within_its_cap():
    limit = ai_intake_conversation_engine._identity_lookup_limit

    assert limit({}) == ai_intake_conversation_engine.IDENTITY_LOOKUP_LIMIT
    assert limit({"identity_lookup_limit": 1}) == 1
    assert limit({"identity_lookup_limit": 50}) == (
        ai_intake_conversation_engine.IDENTITY_LOOKUP_LIMIT_MAX
    )


def test_operator_handoff_phrases_add_to_the_built_in_triggers():
    extract = ai_intake_conversation_engine.extract_facts
    phrases = ("escalate this",)

    assert extract("Please escalate this now", handoff_phrases=phrases).get(
        "human_requested"
    )
    assert not extract("Please escalate thistle", handoff_phrases=phrases).get(
        "human_requested"
    )
    assert not extract("Please escalate this now").get("human_requested")
    # A built-in trigger still works with operator phrases configured.
    assert extract("I want an agent", handoff_phrases=phrases).get("human_requested")


def test_portal_guide_wording_and_switches_apply():
    from app.services import ai_intake_portal_guide as guide

    customer = guide.PortalAudience.customer
    settings = guide.portal_guide_settings(
        {
            "entries": {
                "customer:invoices": {
                    "title": "Your invoices",
                    "steps": ["Open Billing."],
                },
                "customer:statement": {"enabled": False},
            }
        }
    )

    entries = guide.guide_entries(
        customer, intent="billing_issue", category="invoice_request", settings=settings
    )

    assert [entry.title for entry in entries] == ["Your invoices"]
    assert entries[0].steps == ("Open Billing.",)
    assert entries[0].path == "/portal/billing/invoices"
    assert not guide.guide_entries(
        customer,
        intent="billing_issue",
        category="invoice_request",
        settings=guide.portal_guide_settings({"enabled": False}),
    )


def test_portal_guidance_uses_the_policy_intro_and_can_be_switched_off():
    def guidance(policy):
        state = _engine_state(intent="billing_issue")
        state.category = "invoice_request"
        return ai_intake_conversation_engine.portal_guidance_step(
            None,
            state=state,
            conversation=InboxConversation(
                id=uuid4(), channel_type=InboxChannelType.whatsapp.value
            ),
            policy=policy,
        )

    decision = guidance({"portal_guide": {"intro": "Our portal has this."}})
    assert decision is not None
    assert decision.response_text.startswith("Our portal has this.")
    assert guidance({"portal_guide": {"enabled": False}}) is None


def test_portal_guide_entries_that_do_not_exist_are_refused():
    with pytest.raises(ValueError, match="does not exist"):
        ai_conversation_intake.normalize_portal_guide(
            {"entries": {"customer:made_up_page": {"title": "x"}}}, strict=True
        )


def test_classifier_reads_the_configured_number_of_earlier_messages():
    request = AiIntakeRequest(
        channel_type="whatsapp",
        provider="test",
        account_scope="scope",
        inbound_message_id="m1",
        body="latest",
        recent_messages=tuple(
            AiIntakeContextMessage(role=AiIntakeMessageRole.customer, body=f"MSG-{n}")
            for n in range(12)
        ),
    )

    prompt = ai_intake._prompt(request, history_messages=10)

    assert "MSG-2" in prompt and "MSG-11" in prompt
    assert 'MSG-1"' not in prompt


def test_classifier_history_is_projected_on_activation(db_session):
    scope = _Scope(db_session)
    activated = scope.activated(
        db_session, conversation_policy={"classifier_history_messages": 9}
    )

    db_session.expire_all()
    policy = db_session.get(AiIntakePolicy, activated.policy_id)
    config = db_session.get(AiIntakeConfig, policy.legacy_config_id)
    assert ai_intake._resolved_config(config).classifier_history_messages == 9


def test_activation_rechecks_behaviour_settings_saved_earlier(db_session):
    scope = _Scope(db_session)
    draft = scope.draft(
        db_session,
        conversational_engine_enabled=True,
        permitted_identifiers=("portal_id",),
    )
    version = db_session.get(AiIntakePolicyVersion, draft.version_id)
    metadata = dict(version.metadata_ or {})
    metadata["conversation_policy"] = {
        **dict(metadata.get("conversation_policy") or {}),
        "identity_lookup_limit": 9,
    }
    version.metadata_ = metadata
    db_session.commit()

    result = ai_conversation_intake.validate_policy_version(
        db_session,
        ai_conversation_intake.AiPolicyVersionActivateCommand(
            context=_context(), version_id=draft.version_id
        ),
    )

    assert not result.valid
    assert "Account lookups" in result.errors[0]
