"""Sub's registered event sources, purpose restrictions and read-only journey adapters."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from uuid import UUID

from dotmac_campaigns import RecipientStopReason
from sqlalchemy.orm import Session

from app.models.comms_campaign import CampaignChannel
from app.models.notification import NotificationChannel
from app.services import communication_eligibility
from app.services.automation_capabilities import trigger_capability
from app.services.campaign_journey import (
    AudienceSource,
    BlockReason,
    EligibilityPolicy,
    ExitRule,
    JourneyDefinition,
    JourneyPreview,
    JourneyStep,
    PreviewQuery,
    Subject,
    TriggerOption,
    compose_preview,
)
from app.services.comms_campaigns import read_campaign_contact
from app.services.customer_notification_policy import (
    CustomerNotificationPolicyCandidate,
    CustomerNotificationPolicyCohortQuery,
    evaluate_bulk_customer_notification_policy,
)
from app.services.operator_tenant import OPERATOR_TENANT_ID
from app.services.sales.fiber_campaign_source import SubFiberAudience


@dataclass(frozen=True, slots=True)
class SubscriberAudience:
    db: Session

    def resolve(self, *, subject_id: UUID, channel: str) -> Subject | BlockReason:
        contact = read_campaign_contact(
            self.db, subscriber_id=subject_id, channel=CampaignChannel(channel)
        )
        if contact is None:
            return BlockReason.unresolved
        return Subject(
            tenant_id=OPERATOR_TENANT_ID,
            subject_id=contact.subscriber_id,
            channel=channel,
            address=contact.address,
            evidence_id=contact.subscriber_id,
            evidence_fingerprint=contact.updated_at.isoformat(),
            consented=contact.consented,
        )


@dataclass(frozen=True, slots=True)
class SubscriberPolicy:
    db: Session

    def allows(self, subject: Subject) -> bool:
        decisions = evaluate_bulk_customer_notification_policy(
            self.db,
            query=CustomerNotificationPolicyCohortQuery(
                candidates=(
                    CustomerNotificationPolicyCandidate(
                        subject.subject_id, subject.address
                    ),
                ),
                channel=NotificationChannel(subject.channel),
                category="marketing",
                event_type="campaign.send",
                evaluated_at=datetime.now(UTC),
            ),
        )
        return decisions.decision_for(
            subscriber_id=subject.subject_id, recipient=subject.address
        ).allowed


@dataclass(frozen=True, slots=True)
class ProspectPolicy:
    db: Session

    def allows(self, subject: Subject) -> bool:
        return communication_eligibility.may_send(
            self.db,
            channel=NotificationChannel(subject.channel),
            address=subject.address,
            category="marketing",
        )


@dataclass(frozen=True, slots=True)
class Binding:
    trigger: TriggerOption
    source: Callable[[Session], AudienceSource]
    policy: Callable[[Session], EligibilityPolicy]


_REPLY = ExitRule(
    RecipientStopReason.REPLY, "communications.team_inbox_processing", True
)
_QUOTE = ExitRule(RecipientStopReason.QUOTE_REQUEST, "sales.service", False)
_SUBSCRIBER = TriggerOption(
    key="subscriber.marketing_consent_granted",
    label="Subscriber opts in to marketing",
    capability="customer.account.updated",
    source_owner="communications.campaigns",
    purpose="Subscriber marketing with current opt-in",
    consent_reason="subscriber_marketing_permission",
    channels=tuple(channel.value for channel in CampaignChannel),
    exit_rules=(_REPLY,),
)
_FIBER = TriggerOption(
    key="fiber.website_inquiry",
    label="New fibre connection enquiry",
    capability="sales.lead.created",
    source_owner="sales.fiber_campaign_source",
    purpose="Signed permission for one enquiry email and up to one reminder",
    consent_reason="signed_fiber_follow_up_opt_in",
    channels=("email",),
    exit_rules=(_REPLY, _QUOTE),
    required_exits=("reply", "quote_request"),
    max_steps=2,
    outcomes=("delivered",),
)
_BINDINGS = (
    Binding(_SUBSCRIBER, SubscriberAudience, SubscriberPolicy),
    Binding(
        replace(
            _SUBSCRIBER,
            key="subscriber.created",
            capability="customer.account.created",
            label="Subscriber account created",
        ),
        SubscriberAudience,
        SubscriberPolicy,
    ),
    Binding(_FIBER, SubFiberAudience, ProspectPolicy),
)
TRIGGERS = tuple(binding.trigger for binding in _BINDINGS)
PRESETS = (
    JourneyDefinition(
        code="fiber-enquiry-email-v1",
        name="Fibre enquiry follow-up",
        trigger=_FIBER.key,
        channel="email",
        exits=_FIBER.required_exits,
        steps=(
            JourneyStep(template_slug="fiber-enquiry-v1", delay_seconds=0),
            JourneyStep(template_slug="fiber-reminder-v1", delay_seconds=259200),
        ),
    ),
    JourneyDefinition(
        code="subscriber-welcome-v1",
        name="Subscriber welcome",
        trigger="subscriber.created",
        channel="email",
        exits=("reply",),
        steps=(JourneyStep(template_slug="subscriber-welcome-v1", delay_seconds=0),),
    ),
)


def _binding(definition: JourneyDefinition) -> Binding:
    matches = tuple(
        item for item in _BINDINGS if item.trigger.key == definition.trigger
    )
    if len(matches) != 1:
        raise ValueError("Choose a registered journey trigger.")
    binding = matches[0]
    if not trigger_capability(binding.trigger.capability).runtime_enabled:
        raise ValueError("This event is unavailable.")
    binding.trigger.validate(definition)
    return binding


def validate_definition(definition: JourneyDefinition) -> None:
    _binding(definition)


def preview_journey(
    db: Session,
    *,
    definition: JourneyDefinition,
    campaign_id: UUID,
    revision: int,
    subject_id: UUID,
) -> JourneyPreview | BlockReason:
    """Resolve the registered pair again so retired capabilities cannot be replayed."""
    try:
        binding = _binding(definition)
    except ValueError:
        return BlockReason.invalid_definition
    return compose_preview(
        definition=definition,
        trigger=binding.trigger,
        query=PreviewQuery(OPERATOR_TENANT_ID, subject_id, campaign_id, revision),
        source=binding.source(db),
        policy=binding.policy(db),
    )
