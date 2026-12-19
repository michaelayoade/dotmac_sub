"""Journey previews compose independently of the source, channel and step count."""

from dataclasses import replace
from uuid import uuid4

import pytest
from dotmac_campaigns import DeliveryState
from sqlalchemy.orm import Session

from app.models.comms_campaign import Campaign, CampaignRecipient
from app.models.notification import Notification, NotificationChannel
from app.services import communication_eligibility
from app.services.campaign_journey import (
    BlockReason,
    JourneyDefinition,
    JourneyPreview,
    JourneyStep,
)
from app.services.campaign_journey_bindings import (
    PRESETS,
    preview_journey,
    validate_definition,
)
from app.services.campaign_journey_drafts import get_draft, save_draft
from tests.test_campaign_journey_drafts import _command
from tests.test_campaign_parity import _subscriber


def test_saved_multistep_subscriber_journey_uses_current_policy(
    db_session: Session,
) -> None:
    subscriber = _subscriber(db_session, email="private@example.org")
    subject_id = subscriber.id
    db_session.commit()
    command = _command()
    definition = JourneyDefinition(
        code="product-news",
        name="Product news",
        trigger="subscriber.marketing_consent_granted",
        channel="email",
        exits=(),
        steps=(
            JourneyStep(template_slug="intro", delay_seconds=0),
            JourneyStep(template_slug="news", delay_seconds=80, advance_on="accepted"),
            JourneyStep(template_slug="finish", delay_seconds=9000),
        ),
    )
    original = save_draft(db_session, command=replace(command, definition=definition))
    draft = get_draft(db_session, code=definition.code, revision=original.revision)
    assert draft == original

    def preview() -> JourneyPreview | BlockReason:
        return preview_journey(
            db_session,
            definition=draft.definition,
            campaign_id=draft.id,
            revision=draft.revision,
            subject_id=subject_id,
        )

    result = preview()
    assert isinstance(result, JourneyPreview)
    assert [s.template_slug for s in result.steps] == ["intro", "news", "finish"]
    assert result.steps[1].advance_on == frozenset({DeliveryState.ACCEPTED})
    assert result.steps[2].delay.total_seconds() == 9000
    assert result.exits == ()
    assert "private@" not in repr(result)
    subscriber.marketing_opt_in = False
    db_session.flush()
    assert preview() is BlockReason.no_consent
    subscriber.marketing_opt_in = True
    db_session.flush()
    communication_eligibility.suppress(
        db_session, channel=NotificationChannel.email, address=subscriber.email
    )
    assert preview() is BlockReason.suppressed
    for model in (Campaign, CampaignRecipient, Notification):
        assert db_session.query(model).count() == 0


def test_purpose_constraints_cannot_be_weakened_by_configuration() -> None:
    fiber = next(item for item in PRESETS if item.trigger == "fiber.website_inquiry")
    for change in (
        {"channel": "whatsapp"},
        {"trigger": "unknown"},
        {"exits": ("reply",)},
        {"steps": (*fiber.steps, fiber.steps[-1])},
        {
            "steps": (
                fiber.steps[0],
                JourneyStep(template_slug="x", delay_seconds=1, advance_on="accepted"),
            )
        },
    ):
        with pytest.raises(ValueError):
            validate_definition(fiber.model_copy(update=change))
    for definition in PRESETS:
        validate_definition(definition)
    with pytest.raises(ValueError):
        JourneyDefinition.model_validate({**fiber.model_dump(), "steps": []})
    with pytest.raises(ValueError):
        JourneyDefinition.model_validate(
            {**fiber.model_dump(), "consent_override": True}
        )
    with pytest.raises(ValueError):
        JourneyStep(template_slug="../test", delay_seconds=1)


def test_subscriber_channel_is_selected_from_the_saved_definition(
    db_session: Session,
) -> None:
    subscriber = _subscriber(db_session, email="subscriber@example.org")
    definition = next(item for item in PRESETS if item.trigger == "subscriber.created")
    settings = definition.model_copy(update={"channel": "whatsapp"})
    result = preview_journey(
        db_session,
        definition=settings,
        subject_id=subscriber.id,
        revision=1,
        campaign_id=uuid4(),
    )
    assert isinstance(result, JourneyPreview)
    assert result.steps[0].template_channel == "whatsapp"
    assert result.audience.candidates[0].channel == "whatsapp"
    assert result.audience.candidates[0].address != subscriber.email
