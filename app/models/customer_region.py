"""Customer regions and NAS membership."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    String,
    Table,
    Text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

customer_region_nas_devices = Table(
    "customer_region_nas_devices",
    Base.metadata,
    Column(
        "region_id",
        UUID(as_uuid=True),
        ForeignKey("customer_regions.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "nas_device_id",
        UUID(as_uuid=True),
        ForeignKey("nas_devices.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)


class CustomerRegion(Base):
    """A customer region configured by its NAS devices."""

    __tablename__ = "customer_regions"
    __table_args__ = (
        CheckConstraint("length(color) = 7", name="ck_customer_region_color"),
    )
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
    color: Mapped[str] = mapped_column(String(7), nullable=False, default="#0ea5e9")
    notes: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    nas_devices = relationship("NasDevice", secondary=customer_region_nas_devices)
