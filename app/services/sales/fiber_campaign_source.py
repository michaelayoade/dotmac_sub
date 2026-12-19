"""Bind the operator's existing Sales, Inbox and eligibility facts for preflight."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.notification import NotificationChannel
from app.models.sales import Lead, LeadOriginCapture, LeadStatus, Quote
from app.models.team_inbox import (
    InboxConversationLeadLink,
    InboxObservationStatus,
    InboxProviderObservation,
    InboxProviderObservationCollision,
)
from app.schemas.fiber_inquiry import FiberInquiryInterest
from app.services import communication_eligibility
from app.services.customer_identity_normalization import normalize_email_identifier
from app.services.operator_tenant import OPERATOR_TENANT_ID
from app.services.sales.fiber_campaign import FiberEnquiry, FiberJourney
from app.services.team_inbox_observations import InboxProvider

SUB_FIBER_JOURNEY = FiberJourney(tenant_id=OPERATOR_TENANT_ID)


@dataclass(frozen=True, slots=True)
class SubMarketingPolicy:
    db: Session

    def marketing_allowed(self, *, tenant_id: UUID, email: str) -> bool:
        if tenant_id != OPERATOR_TENANT_ID:
            return False
        return communication_eligibility.may_send(
            self.db,
            channel=NotificationChannel.email,
            address=email,
            category="marketing",
        )


@dataclass(frozen=True, slots=True)
class SubFiberAudience:
    db: Session

    def enquiry(self, *, lead_id: UUID) -> FiberEnquiry | None:
        obs = InboxProviderObservation
        link = InboxConversationLeadLink
        origin = LeadOriginCapture
        rows = self.db.execute(
            select(obs, origin.integration_inbox_id)
            .select_from(Lead)
            .join(origin, origin.lead_id == Lead.id)
            .join(link, (link.lead_id == Lead.id) & (link.party_id == Lead.party_id))
            .join(obs, obs.conversation_id == link.conversation_id)
            .where(
                Lead.id == lead_id,
                Lead.status == LeadStatus.new.value,
                Lead.closed_at.is_(None),
                Lead.subscriber_id.is_(None),
                link.is_active.is_(True),
                origin.capture_source == "fiber.website_inquiry",
                origin.integration_inbox_id.is_not(None),
                origin.source_interaction_id == obs.provider_event_id,
                obs.provider == InboxProvider.fiber_website.value,
                obs.processing_status == InboxObservationStatus.processed.value,
                ~select(InboxProviderObservationCollision.id)
                .where(InboxProviderObservationCollision.observation_id == obs.id)
                .exists(),
            )
            .limit(2)
        ).all()
        if len(rows) != 1:
            return None
        observation, receipt_id = rows[0]
        data = observation.normalized_payload
        address = data.get("email")
        if (
            observation.conversation_id is None
            or data.get("integration_inbox_id") != str(receipt_id)
            or data.get("interest") != FiberInquiryInterest.new_connection.value
            or not isinstance(address, str)
            or not (email := normalize_email_identifier(address))
        ):
            return None
        quoted = self.db.scalar(
            select(Quote.id).where(Quote.lead_id == lead_id).limit(1)
        )
        return FiberEnquiry(
            tenant_id=OPERATOR_TENANT_ID,
            lead_id=lead_id,
            observation_id=observation.id,
            conversation_id=observation.conversation_id,
            fingerprint=observation.payload_fingerprint,
            email=email,
            opted_in=data.get("fiber_follow_up_opt_in") is True,
            already_quoted=quoted is not None,
        )
