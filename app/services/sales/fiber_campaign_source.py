"""Bind the operator's existing Sales, Inbox and eligibility facts for preflight."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.sales import Lead, LeadOriginCapture, LeadStatus, Quote
from app.models.team_inbox import (
    InboxConversationLeadLink,
    InboxObservationStatus,
    InboxProviderObservation,
    InboxProviderObservationCollision,
)
from app.schemas.fiber_inquiry import FiberInquiryInterest
from app.services.campaign_journey import BlockReason, Subject
from app.services.customer_identity_normalization import normalize_email_identifier
from app.services.operator_tenant import OPERATOR_TENANT_ID
from app.services.team_inbox_observations import InboxProvider


@dataclass(frozen=True, slots=True)
class SubFiberAudience:
    db: Session

    def resolve(self, *, subject_id: UUID, channel: str) -> Subject | BlockReason:
        if channel != "email":
            return BlockReason.unresolved
        lead_id = subject_id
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
            return BlockReason.unresolved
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
            return BlockReason.unresolved
        quoted = self.db.scalar(
            select(Quote.id).where(Quote.lead_id == lead_id).limit(1)
        )
        if quoted is not None:
            return BlockReason.source_excluded
        return Subject(
            tenant_id=OPERATOR_TENANT_ID,
            subject_id=lead_id,
            channel=channel,
            evidence_id=observation.id,
            conversation_id=observation.conversation_id,
            evidence_fingerprint=observation.payload_fingerprint,
            address=email,
            consented=data.get("fiber_follow_up_opt_in") is True,
        )
