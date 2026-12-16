"""Relational OpenVPN client authority; legacy JSON is retained only as evidence."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class OpenVPNClient(Base):
    __tablename__ = "openvpn_clients"
    __table_args__ = (
        UniqueConstraint(
            "legacy_source_id", "legacy_ordinal", name="uq_openvpn_legacy_position"
        ),
        Index("ix_openvpn_clients_created_id", "created_at", "id"),
        Index(
            "ix_openvpn_clients_status_created_id", "is_connected", "created_at", "id"
        ),
        Index("ix_openvpn_clients_ip", "client_ip"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str | None] = mapped_column(Text)
    client_ip: Mapped[str | None] = mapped_column(Text)
    is_connected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    connected_since: Mapped[str | None] = mapped_column(Text)
    last_seen_at: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str | None] = mapped_column(Text)
    rx_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    tx_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    latency_ms: Mapped[float | None] = mapped_column(Float)
    config_content: Mapped[str | None] = mapped_column(Text)
    creator_principal_id: Mapped[UUID | None] = mapped_column()
    request_fingerprint: Mapped[str | None] = mapped_column(String(64))
    legacy_source_id: Mapped[UUID | None] = mapped_column()
    legacy_ordinal: Mapped[int | None] = mapped_column(Integer)
    legacy_payload: Mapped[dict[str, object] | None] = mapped_column(JSON)
    backfill_fingerprint: Mapped[str | None] = mapped_column(String(32))


class OpenVPNAllocationLock(Base):
    """One migration-created row serializes address allocation by the sole writer."""

    __tablename__ = "openvpn_allocation_lock"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    migrated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
