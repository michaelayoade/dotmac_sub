"""Append-only configuration revisions for preview journeys."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import JSON, CheckConstraint, DateTime, Integer, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class CampaignJourneyDraftRevision(Base):
    __tablename__ = "campaign_journey_draft_revisions"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "code", "revision", name="uq_journey_draft_revision"
        ),
        UniqueConstraint("tenant_id", "command_id", name="uq_journey_draft_command"),
        CheckConstraint("revision > 0", name="ck_journey_draft_revision_positive"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    definition: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
    command_id: Mapped[UUID] = mapped_column(nullable=False)
    actor: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
