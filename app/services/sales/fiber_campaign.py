"""Read-only Sub composition for the first Starter journey. No dispatch or scheduling."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Protocol
from uuid import UUID, uuid5

from dotmac_campaigns import (
    AudienceBatch,
    AudienceCandidate,
    DeliveryState,
    RecipientStopReason,
    SequenceStep,
    StopRecipient,
)


@dataclass(frozen=True, slots=True)
class FiberJourney:
    tenant_id: UUID
    code: str = "fiber-enquiry-email-v1"
    initial_template: str = "fiber-enquiry-v1"
    reminder_template: str = "fiber-reminder-v1"
    reminder_delay: timedelta = timedelta(days=3)

    def enrollment_key(self, lead_id: UUID) -> UUID:
        return uuid5(self.tenant_id, f"{self.code}:{lead_id}")


@dataclass(frozen=True, slots=True)
class FiberEnquiry:
    tenant_id: UUID
    lead_id: UUID
    observation_id: UUID
    conversation_id: UUID
    fingerprint: str
    email: str = field(repr=False)
    opted_in: bool
    already_quoted: bool


class FiberAudienceSource(Protocol):
    def enquiry(self, *, lead_id: UUID) -> FiberEnquiry | None: ...


class FiberMarketingPolicy(Protocol):
    def marketing_allowed(self, *, tenant_id: UUID, email: str) -> bool: ...


class FiberReviewReason(StrEnum):
    unresolved = "unresolved_enquiry"
    no_consent = "no_explicit_consent"
    suppressed = "suppressed"
    already_quoted = "already_quoted"


@dataclass(frozen=True, slots=True)
class FiberReviewQuery:
    lead_id: UUID
    campaign_id: UUID
    revision_number: int


@dataclass(frozen=True, slots=True)
class FiberFollowUp:
    enrollment_key: UUID
    conversation_id: UUID
    audience: AudienceBatch = field(repr=False)
    steps: tuple[SequenceStep, SequenceStep]


def review_fiber_follow_up(
    *,
    source: FiberAudienceSource,
    policy: FiberMarketingPolicy,
    journey: FiberJourney,
    query: FiberReviewQuery,
) -> FiberFollowUp | FiberReviewReason:
    """Prepare immutable Starter inputs without admitting work."""
    enquiry = source.enquiry(lead_id=query.lead_id)
    if (
        enquiry is None
        or enquiry.tenant_id != journey.tenant_id
        or enquiry.lead_id != query.lead_id
        or not enquiry.email.strip()
        or query.revision_number < 1
    ):
        return FiberReviewReason.unresolved
    if enquiry.opted_in is not True:
        return FiberReviewReason.no_consent
    if enquiry.already_quoted:
        return FiberReviewReason.already_quoted
    if not policy.marketing_allowed(tenant_id=journey.tenant_id, email=enquiry.email):
        return FiberReviewReason.suppressed
    key = journey.enrollment_key(query.lead_id)
    reason = "signed_fiber_follow_up_opt_in"
    candidate = AudienceCandidate(
        source_subject_id=str(query.lead_id),
        channel="email",
        address=enquiry.email,
        context={
            "campaign_id": str(query.campaign_id),
            "revision_number": query.revision_number,
            "enrollment_key": str(key),
            "observation_id": str(enquiry.observation_id),
            "conversation_id": str(enquiry.conversation_id),
        },
        eligibility_reason=reason,
    )
    evidence = f"{key}:{query.campaign_id}:{query.revision_number}:{enquiry.observation_id}:{enquiry.fingerprint}"
    return FiberFollowUp(
        enrollment_key=key,
        conversation_id=enquiry.conversation_id,
        audience=AudienceBatch(
            source_owner="sales.fiber_campaign",
            source_version=journey.code,
            source_fingerprint=hashlib.sha256(evidence.encode()).hexdigest(),
            eligibility_reason=reason,
            candidates=(candidate,),
        ),
        steps=(
            SequenceStep(0, timedelta(0), journey.initial_template, "email"),
            SequenceStep(
                1,
                journey.reminder_delay,
                journey.reminder_template,
                "email",
                advance_on=frozenset({DeliveryState.DELIVERED}),
            ),
        ),
    )


@dataclass(frozen=True, slots=True)
class FiberEnrollment:
    tenant_id: UUID
    lead_id: UUID
    enrollment_key: UUID
    conversation_id: UUID
    recipient_id: UUID


@dataclass(frozen=True, slots=True)
class FiberStopEvent:
    tenant_id: UUID
    lead_id: UUID
    event_id: UUID
    occurred_at: datetime
    reason: RecipientStopReason
    conversation_id: UUID | None = None


def review_fiber_stop(
    *,
    journey: FiberJourney,
    event: FiberStopEvent,
    matches: tuple[FiberEnrollment, ...],
) -> StopRecipient | FiberReviewReason:
    """Translate correlated source evidence only. Ambiguity requires operator review."""
    if len(matches) != 1:
        return FiberReviewReason.unresolved
    enrollment = matches[0]
    if (
        event.tenant_id != journey.tenant_id
        or enrollment.tenant_id != event.tenant_id
        or enrollment.lead_id != event.lead_id
        or enrollment.enrollment_key != journey.enrollment_key(event.lead_id)
        or event.occurred_at.utcoffset() is None
        or (
            event.conversation_id is not None
            and event.conversation_id != enrollment.conversation_id
        )
    ):
        return FiberReviewReason.unresolved
    if event.reason is RecipientStopReason.REPLY and event.conversation_id is not None:
        owner = "communications.team_inbox_processing"
    elif event.reason is RecipientStopReason.QUOTE_REQUEST:
        owner = "sales.service"
    else:
        return FiberReviewReason.unresolved
    return StopRecipient(
        recipient_id=enrollment.recipient_id,
        reason=event.reason,
        source_owner=owner,
        source_event_id=str(event.event_id),
        recorded_at=event.occurred_at,
    )
