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
from app.services.operator_tenant import OPERATOR_TENANT_ID
from app.services.sales.fiber_campaign import (
    FiberEnrollment,
    FiberFollowUp,
    FiberReviewQuery,
    FiberReviewReason,
    FiberStopEvent,
    review_fiber_follow_up,
    review_fiber_stop,
)
from app.services.sales.fiber_campaign_source import (
    SUB_FIBER_JOURNEY,
    SubFiberAudience,
    SubMarketingPolicy,
)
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
    fact = SubFiberAudience(db_session).enquiry(lead_id=db_session.query(Lead).one().id)
    assert fact is not None and not fact.opted_in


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
    source = SubFiberAudience(db_session)
    policy = SubMarketingPolicy(db_session)
    query = FiberReviewQuery(lead_id=lead.id, campaign_id=uuid4(), revision_number=1)
    result = review_fiber_follow_up(
        source=source, policy=policy, journey=SUB_FIBER_JOURNEY, query=query
    )
    assert db_session.query(Campaign).count() == 0
    assert db_session.query(CampaignRecipient).count() == 0
    assert (
        db_session.query(Notification)
        .filter(Notification.event_type == "campaign.send")
        .count()
        == 0
    )
    if choice is not True:
        assert result is FiberReviewReason.no_consent
        return
    assert isinstance(result, FiberFollowUp)
    assert result.conversation_id == response.conversation_id
    assert result.steps[0].delay == timedelta(0)
    assert result.steps[1].delay == timedelta(days=3)
    assert result.steps[1].advance_on == frozenset({DeliveryState.DELIVERED})
    assert result.audience.candidates[0].source_subject_id == str(lead.id)
    assert "prospect@example.com" not in repr(result)
    assert (
        review_fiber_follow_up(
            source=source, policy=policy, journey=SUB_FIBER_JOURNEY, query=query
        )
        == result
    )
    revised = review_fiber_follow_up(
        source=source,
        policy=policy,
        journey=SUB_FIBER_JOURNEY,
        query=replace(query, revision_number=2),
    )
    assert isinstance(revised, FiberFollowUp)
    assert revised.enrollment_key == result.enrollment_key
    assert revised.audience.source_fingerprint != result.audience.source_fingerprint
    enrollment = FiberEnrollment(
        OPERATOR_TENANT_ID,
        lead.id,
        result.enrollment_key,
        result.conversation_id,
        uuid4(),
    )
    reply = FiberStopEvent(
        OPERATOR_TENANT_ID,
        lead.id,
        uuid4(),
        datetime.now(UTC),
        RecipientStopReason.REPLY,
        result.conversation_id,
    )
    for event in (
        reply,
        replace(reply, reason=RecipientStopReason.QUOTE_REQUEST, conversation_id=None),
    ):
        stop = review_fiber_stop(
            journey=SUB_FIBER_JOURNEY, event=event, matches=(enrollment,)
        )
        assert isinstance(stop, StopRecipient)
        assert stop.recipient_id == enrollment.recipient_id
        assert stop.source_event_id == str(event.event_id)
        assert stop.reason == event.reason
    for mismatch in (
        replace(reply, conversation_id=None),
        replace(reply, tenant_id=uuid4()),
        replace(reply, lead_id=uuid4()),
        replace(reply, conversation_id=uuid4()),
    ):
        assert (
            review_fiber_stop(
                journey=SUB_FIBER_JOURNEY, event=mismatch, matches=(enrollment,)
            )
            is FiberReviewReason.unresolved
        )
    assert (
        review_fiber_stop(
            journey=SUB_FIBER_JOURNEY, event=reply, matches=(enrollment, enrollment)
        )
        is FiberReviewReason.unresolved
    )
    communication_eligibility.suppress(
        db_session, channel=NotificationChannel.email, address="prospect@example.com"
    )
    assert (
        review_fiber_follow_up(
            source=source, policy=policy, journey=SUB_FIBER_JOURNEY, query=query
        )
        is FiberReviewReason.suppressed
    )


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
