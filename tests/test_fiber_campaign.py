"""Exercise the signed ingress and the actual Starter campaign contracts without sending."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from dotmac_campaigns import DeliveryState, RecipientStopReason, StopRecipient
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.models.comms_campaign import Campaign, CampaignRecipient
from app.models.notification import Notification, NotificationChannel
from app.models.sales import Lead
from app.schemas.fiber_inquiry import FiberInquiryRequest
from app.services import communication_eligibility
from app.services.campaign_journey import (
    BlockReason,
    Enrollment,
    JourneyPreview,
    StopEvent,
    Subject,
    review_stop,
)
from app.services.campaign_journey_bindings import PRESETS, TRIGGERS, preview_journey
from app.services.operator_tenant import OPERATOR_TENANT_ID
from app.services.sales.fiber_campaign_source import SubFiberAudience
from tests.test_fiber_inquiry_webhook import _binding, _payload, _post


def test_replay_cannot_upgrade_a_signed_enquiry_to_marketing_consent(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    binding = _binding(db_session, monkeypatch)
    payload = _payload()
    _post(db_session, binding.id, payload, "fiber-choice-replay")
    with pytest.raises(HTTPException) as exc:
        _post(
            db_session,
            binding.id,
            {**payload, "fiber_follow_up_opt_in": True},
            "fiber-choice-replay",
        )
    assert exc.value.status_code == 409
    fact = SubFiberAudience(db_session).resolve(
        subject_id=db_session.query(Lead).one().id, channel="email"
    )
    assert isinstance(fact, Subject) and not fact.consented


@pytest.mark.parametrize("choice", [True, False, None])
def test_signed_fiber_review(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, choice: bool | None
) -> None:
    binding = _binding(db_session, monkeypatch)
    payload = _payload()
    if choice is not None:
        payload["fiber_follow_up_opt_in"] = choice
    response = _post(db_session, binding.id, payload, "fiber-campaign-review")
    lead = db_session.query(Lead).one()
    definition = next(
        item for item in PRESETS if item.trigger == "fiber.website_inquiry"
    )
    trigger = next(item for item in TRIGGERS if item.key == definition.trigger)
    campaign_id = uuid4()

    def preview(revision: int = 1) -> JourneyPreview | BlockReason:
        return preview_journey(
            db_session,
            definition=definition,
            campaign_id=campaign_id,
            revision=revision,
            subject_id=lead.id,
        )

    result = preview()
    assert db_session.query(Campaign).count() == 0
    assert db_session.query(CampaignRecipient).count() == 0
    assert (
        db_session.query(Notification)
        .filter(Notification.event_type == "campaign.send")
        .count()
        == 0
    )
    if choice is not True:
        assert result is BlockReason.no_consent
        return
    assert isinstance(result, JourneyPreview)
    assert result.conversation_id == response.conversation_id
    assert result.steps[0].delay == timedelta(0)
    assert result.steps[1].delay == timedelta(days=3)
    assert result.steps[1].advance_on == frozenset({DeliveryState.DELIVERED})
    assert result.audience.candidates[0].source_subject_id == str(lead.id)
    assert "prospect@example.com" not in repr(result)
    assert preview() == result
    revised = preview(2)
    assert isinstance(revised, JourneyPreview)
    assert revised.enrollment_key == result.enrollment_key
    assert revised.audience.source_fingerprint != result.audience.source_fingerprint
    enrollment = Enrollment(
        OPERATOR_TENANT_ID,
        lead.id,
        result.enrollment_key,
        result.conversation_id,
        uuid4(),
        result.definition_fingerprint,
    )
    reply = StopEvent(
        OPERATOR_TENANT_ID,
        lead.id,
        uuid4(),
        datetime.now(UTC),
        RecipientStopReason.REPLY,
        "communications.team_inbox_processing",
        result.conversation_id,
    )
    for event in (
        reply,
        replace(
            reply,
            reason=RecipientStopReason.QUOTE_REQUEST,
            source_owner="sales.service",
            conversation_id=None,
        ),
    ):
        stop = review_stop(
            definition=definition, trigger=trigger, event=event, matches=(enrollment,)
        )
        assert isinstance(stop, StopRecipient)
        assert stop.recipient_id == enrollment.recipient_id
        assert stop.source_event_id == str(event.event_id)
        assert stop.reason == event.reason
    for mismatch in (
        replace(reply, conversation_id=None),
        replace(reply, tenant_id=uuid4()),
        replace(reply, subject_id=uuid4()),
        replace(reply, source_owner="sales.service"),
        replace(reply, conversation_id=uuid4()),
    ):
        assert (
            review_stop(
                definition=definition,
                trigger=trigger,
                event=mismatch,
                matches=(enrollment,),
            )
            is BlockReason.unresolved
        )
    assert (
        review_stop(
            definition=definition,
            trigger=trigger,
            event=reply,
            matches=(enrollment, enrollment),
        )
        is BlockReason.unresolved
    )
    communication_eligibility.suppress(
        db_session, channel=NotificationChannel.email, address="prospect@example.com"
    )
    assert preview() is BlockReason.suppressed


@pytest.mark.parametrize(
    "changes",
    [
        {"interest": "technical_support"},
        {"email": None},
        {"fiber_follow_up_opt_in": "true"},
    ],
)
def test_consent_requires_explicit_boolean_and_new_connection_email(
    changes: dict[str, object],
) -> None:
    data = {**_payload(), "fiber_follow_up_opt_in": True, **changes}
    with pytest.raises(ValidationError):
        FiberInquiryRequest.model_validate_json(json.dumps(data))
