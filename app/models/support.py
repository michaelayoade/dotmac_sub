import enum
import uuid
from datetime import UTC, datetime
from typing import ClassVar

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    FetchedValue,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.mutable import MutableDict, MutableList
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.transaction_provenance import OuterTransactionId


class TicketStatus(enum.Enum):
    new = "new"
    open = "open"
    pending = "pending"
    waiting_on_customer = "waiting_on_customer"
    lastmile_rerun = "lastmile_rerun"
    site_under_construction = "site_under_construction"
    on_hold = "on_hold"
    pending_confirmation = "pending_confirmation"
    closed = "closed"
    canceled = "canceled"


MERGED_TICKET_PRESENTATION_STATUS = "merged"


def ticket_status_display_value(
    status: TicketStatus | str,
    merged_into_ticket_id: object | None,
) -> str:
    """Project merge disposition without inventing a persisted lifecycle state."""

    if merged_into_ticket_id is not None:
        return MERGED_TICKET_PRESENTATION_STATUS
    return status.value if isinstance(status, TicketStatus) else str(status)


LEGACY_TICKET_STATUS_ALIASES: dict[str, str] = {
    "resolved": TicketStatus.closed.value,
}


def canonical_ticket_status_value(value: TicketStatus | str) -> str:
    """Return the canonical stored value for a ticket-status input.

    ``resolved`` was historically persisted as a separate status. It is now an
    admission-only compatibility alias for ``closed`` and must never be
    returned to a caller or written to a Ticket row.
    """

    raw = value.value if isinstance(value, TicketStatus) else str(value).strip().lower()
    return LEGACY_TICKET_STATUS_ALIASES.get(raw, raw)


def parse_ticket_status(value: TicketStatus | str) -> TicketStatus:
    """Parse a canonical or legacy ticket-status input into the closed enum."""

    return TicketStatus(canonical_ticket_status_value(value))


class TicketPriority(enum.Enum):
    lower = "lower"
    low = "low"
    medium = "medium"
    normal = "normal"
    high = "high"
    urgent = "urgent"


class TicketChannel(enum.Enum):
    web = "web"
    email = "email"
    phone = "phone"
    chat = "chat"
    api = "api"


class TicketCommentAuthorType(enum.Enum):
    customer = "customer"
    staff = "staff"
    system = "system"


class Ticket(Base):
    __tablename__ = "support_tickets"
    __table_args__ = (
        Index("ix_support_tickets_number", "number"),
        Index("ix_support_tickets_status", "status"),
        Index("ix_support_tickets_priority", "priority"),
        Index("ix_support_tickets_subscriber", "subscriber_id"),
        Index("ix_support_tickets_active", "is_active"),
        Index(
            "ix_support_tickets_external_system_reference",
            "external_system",
            "external_reference",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )

    # Optional relations
    subscriber_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subscribers.id")
    )
    customer_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subscribers.id")
    )
    lead_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("leads.id", ondelete="RESTRICT")
    )
    # Native provenance for a ticket opened from an inbox conversation. Written
    # only by ``communications.conversation_ticket_handoff``; one conversation
    # may issue many tickets. Mirrors ``work_order.origin_ticket_id``.
    origin_conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("inbox_conversations.id", ondelete="RESTRICT"),
    )
    customer_person_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subscribers.id")
    )
    # Creator and assignment fields can reference internal system users or CRM
    # staff. Legacy rows may still contain subscriber IDs, so keep them as plain
    # UUIDs instead of subscriber FKs.
    created_by_person_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    assigned_to_person_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    technician_person_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    ticket_manager_person_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True)
    )
    site_coordinator_person_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True)
    )
    service_team_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    number: Mapped[str | None] = mapped_column(String(50), unique=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    description_is_internal: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False
    )
    region: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(
        String(80),
        default=TicketStatus.open.value,
        nullable=False,
    )
    priority: Mapped[str] = mapped_column(
        String(40),
        default=TicketPriority.normal.value,
        nullable=False,
    )
    ticket_type: Mapped[str | None] = mapped_column(String(120))
    # NCC quarterly complaints return (①): the classification is derived from
    # the ticket's text on save and STORED here, so the filing projects a
    # captured decision instead of re-guessing at report time. ``*_source`` is
    # "derived" or "agent"; an agent value is never re-derived.
    # See app/services/ncc_categorisation.py.
    ncc_category: Mapped[str | None] = mapped_column(String(80))
    ncc_category_source: Mapped[str | None] = mapped_column(String(16))
    ncc_subcategory: Mapped[str | None] = mapped_column(String(120))
    ncc_subcategory_source: Mapped[str | None] = mapped_column(String(16))
    external_system: Mapped[str | None] = mapped_column(String(40))
    external_reference: Mapped[str | None] = mapped_column(String(100))
    channel: Mapped[TicketChannel] = mapped_column(
        Enum(TicketChannel, values_callable=lambda x: [e.value for e in x]),
        default=TicketChannel.web,
        nullable=False,
    )
    tags: Mapped[list[str] | None] = mapped_column(
        MutableList.as_mutable(JSON()), default=list
    )
    metadata_: Mapped[dict | None] = mapped_column(
        "metadata", MutableDict.as_mutable(JSON())
    )
    attachments: Mapped[list[dict] | None] = mapped_column(
        MutableList.as_mutable(JSON()), default=list
    )

    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution_cycle: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )

    merged_into_ticket_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("support_tickets.id")
    )

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    @property
    def csat_rating(self) -> int | None:
        """Support-satisfaction score (1-5) if the customer rated this ticket.
        Backed by ``metadata.csat.rating`` (see support.Tickets.set_satisfaction)
        and surfaced as a first-class field on TicketRead."""
        meta = self.metadata_ if isinstance(self.metadata_, dict) else None
        csat = meta.get("csat") if meta else None
        if isinstance(csat, dict) and isinstance(csat.get("rating"), int | float):
            return int(csat["rating"])
        return None

    @property
    def display_status(self) -> str:
        """User-facing status key; merge is a relation-backed label."""

        return ticket_status_display_value(self.status, self.merged_into_ticket_id)

    comments = relationship(
        "TicketComment", back_populates="ticket", cascade="all, delete-orphan"
    )
    assignees = relationship(
        "TicketAssignee", back_populates="ticket", cascade="all, delete-orphan"
    )
    sla_events = relationship(
        "TicketSlaEvent", back_populates="ticket", cascade="all, delete-orphan"
    )
    lead = relationship("Lead", foreign_keys=[lead_id])


class TicketAssignee(Base):
    __tablename__ = "support_ticket_assignees"
    __table_args__ = (
        UniqueConstraint("ticket_id", "person_id", name="uq_support_ticket_assignee"),
    )

    ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("support_tickets.id"), primary_key=True
    )
    person_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )

    ticket = relationship("Ticket", back_populates="assignees")


class TicketComment(Base):
    __tablename__ = "support_ticket_comments"
    __table_args__ = (
        Index("ix_support_ticket_comments_ticket", "ticket_id"),
        UniqueConstraint(
            "ticket_id",
            "idempotency_key",
            name="uq_support_ticket_comments_ticket_idempotency_key",
        ),
        CheckConstraint(
            "(idempotency_key IS NULL) = (idempotency_fingerprint IS NULL)",
            name="ck_support_ticket_comments_idempotency_evidence",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("support_tickets.id"), nullable=False
    )
    idempotency_key: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    idempotency_fingerprint: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )
    author_person_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subscribers.id")
    )
    author_type: Mapped[str] = mapped_column(
        String(40),
        default=TicketCommentAuthorType.system.value,
        nullable=False,
    )
    author_system_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("system_users.id")
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    is_internal: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    attachments: Mapped[list[dict] | None] = mapped_column(
        MutableList.as_mutable(JSON()), default=list
    )
    metadata_: Mapped[dict | None] = mapped_column(
        "metadata", MutableDict.as_mutable(JSON())
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )

    ticket = relationship("Ticket", back_populates="comments")
    mention_links = relationship(
        "TicketCommentMention",
        back_populates="comment",
        cascade="all, delete-orphan",
        order_by="TicketCommentMention.created_at, TicketCommentMention.id",
    )


class TicketCommentMention(Base):
    """Durable explicit staff-user or Service-Team target on a comment."""

    __tablename__ = "support_ticket_comment_mentions"
    __table_args__ = (
        CheckConstraint(
            "(system_user_id IS NOT NULL) <> (service_team_id IS NOT NULL)",
            name="ck_ticket_comment_mention_exact_target",
        ),
        UniqueConstraint(
            "comment_id",
            "system_user_id",
            name="uq_ticket_comment_mention_user",
        ),
        UniqueConstraint(
            "comment_id",
            "service_team_id",
            name="uq_ticket_comment_mention_team",
        ),
        Index("ix_ticket_comment_mentions_comment", "comment_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    comment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "support_ticket_comments.id",
            name="fk_ticket_comment_mentions_comment",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    system_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "system_users.id",
            name="fk_ticket_comment_mentions_system_user",
            ondelete="RESTRICT",
        ),
    )
    service_team_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "service_teams.id",
            name="fk_ticket_comment_mentions_service_team",
            ondelete="RESTRICT",
        ),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )

    comment = relationship("TicketComment", back_populates="mention_links")

    @property
    def kind(self) -> str:
        """Return the public typed target discriminator."""

        return "person" if self.system_user_id is not None else "group"

    @property
    def target_id(self) -> uuid.UUID:
        """Return the one target guaranteed by the database check."""

        target_id = self.system_user_id or self.service_team_id
        if target_id is None:
            raise ValueError("Ticket comment mention has no target")
        return target_id


class TicketSlaEvent(Base):
    __tablename__ = "support_ticket_sla_events"
    __table_args__ = (Index("ix_support_ticket_sla_events_ticket", "ticket_id"),)

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("support_tickets.id"), nullable=False
    )
    event_type: Mapped[str] = mapped_column(String(80), nullable=False)
    expected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    actual_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    metadata_: Mapped[dict | None] = mapped_column(
        "metadata", MutableDict.as_mutable(JSON())
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )

    ticket = relationship("Ticket", back_populates="sla_events")


class TicketMerge(Base):
    __tablename__ = "support_ticket_merges"
    __table_args__ = (
        UniqueConstraint(
            "source_ticket_id", "target_ticket_id", name="uq_support_ticket_merge_pair"
        ),
    )

    source_ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("support_tickets.id"), primary_key=True
    )
    target_ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("support_tickets.id"), primary_key=True
    )
    reason: Mapped[str | None] = mapped_column(Text)
    merged_by_person_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


class TicketLink(Base):
    __tablename__ = "support_ticket_links"
    __table_args__ = (
        UniqueConstraint(
            "from_ticket_id", "to_ticket_id", "link_type", name="uq_support_ticket_link"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    from_ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("support_tickets.id"), nullable=False
    )
    to_ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("support_tickets.id"), nullable=False
    )
    link_type: Mapped[str] = mapped_column(String(80), nullable=False)
    created_by_person_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


class TicketAccessToken(Base):
    """Magic-link token letting a customer confirm (or dispute) a ticket's
    resolution without logging in. Only a SHA-256 digest of the capability is
    persisted; the raw token exists in memory only while its link is created."""

    __tablename__ = "ticket_access_tokens"
    __table_args__ = (
        Index("ix_ticket_access_tokens_token_hash", "token_hash", unique=True),
        Index("ix_ticket_access_tokens_ticket_id", "ticket_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("support_tickets.id"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_token: ClassVar[str | None] = None
    purpose: Mapped[str] = mapped_column(
        String(40), default="resolution_confirm", nullable=False
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accessed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    ticket = relationship("Ticket")


class AutomationTrigger(enum.Enum):
    ticket_created = "ticket_created"
    status_changed = "status_changed"
    priority_changed = "priority_changed"


class AutomationActionType(enum.Enum):
    assign_team = "assign_team"
    assign_technician = "assign_technician"
    set_priority = "set_priority"
    set_status = "set_status"
    set_due_in_hours = "set_due_in_hours"
    add_tag = "add_tag"


class TicketAutomationRule(Base):
    """RETIRED: the legacy ticket rule engine was removed (cleanup M2).

    The model and table are kept only until a later migration drops them; no
    application code reads or writes these rows. Use the Automation Center.

    Declarative rule that ran against tickets on a trigger event.

    conditions: equality dict matched against the ticket
    (e.g. {"priority": "urgent", "ticket_type": "outage"}).
    action_value semantics depend on action_type:
      assign_team        -> {"service_team_id": "<uuid>"}
      assign_technician  -> {"technician_person_id": "<uuid>"}
      set_priority       -> {"priority": "high"}
      set_status         -> {"status": "open"}
      set_due_in_hours   -> {"hours": 24}
      add_tag            -> {"tag": "vip"}
    """

    __tablename__ = "support_ticket_automation_rules"
    __table_args__ = (
        Index("ix_support_automation_trigger_active", "trigger", "is_active"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    trigger: Mapped[AutomationTrigger] = mapped_column(
        Enum(AutomationTrigger, name="ticket_automation_trigger"), nullable=False
    )
    conditions: Mapped[dict] = mapped_column(
        MutableDict.as_mutable(JSON()), default=dict, nullable=False
    )
    action_type: Mapped[AutomationActionType] = mapped_column(
        Enum(AutomationActionType, name="ticket_automation_action_type"),
        nullable=False,
    )
    action_value: Mapped[dict] = mapped_column(
        MutableDict.as_mutable(JSON()), default=dict, nullable=False
    )
    sort_order: Mapped[int] = mapped_column(default=100, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    # Observability: last successful application and last failure (if any).
    last_fired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class TicketResolutionNote(Base):
    """Support-owned immutable staff account of one resolution attempt."""

    __tablename__ = "ticket_resolution_notes"
    __table_args__ = (
        CheckConstraint(
            "length(trim(body)) > 0", name="ck_ticket_resolution_note_body"
        ),
        CheckConstraint("cycle >= 0", name="ck_ticket_resolution_note_cycle"),
        UniqueConstraint(
            "ticket_id", "command_id", name="uq_ticket_resolution_note_command"
        ),
        Index("ix_ticket_resolution_note_ticket_cycle", "ticket_id", "cycle"),
    )
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("support_tickets.id", ondelete="RESTRICT"),
        nullable=False,
    )
    cycle: Mapped[int] = mapped_column(Integer, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    author_principal_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("system_users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    author_name: Mapped[str] = mapped_column(String(255), nullable=False)
    command_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class SupportResolutionRequest(Base):
    """Immutable customer confirmation request with exact completion basis."""

    __tablename__ = "support_resolution_requests"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("support_tickets.id", ondelete="RESTRICT"),
        nullable=False,
    )
    token_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ticket_access_tokens.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
    )
    command_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    intent_key: Mapped[str] = mapped_column(String(255), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    grace_hours: Mapped[int] = mapped_column(Integer, nullable=False)
    requested_by: Mapped[str] = mapped_column(String(255), nullable=False)
    resolution_note_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ticket_resolution_notes.id", ondelete="RESTRICT"),
    )
    __table_args__ = (
        CheckConstraint("grace_hours >= 0"),
        CheckConstraint("length(fingerprint) = 64"),
        UniqueConstraint("ticket_id", "intent_key"),
    )
    creation_outer_xid: Mapped[str | None] = mapped_column(
        OuterTransactionId(), nullable=True, server_default=FetchedValue()
    )


class SupportResolutionBasis(Base):
    __tablename__ = "support_resolution_bases"
    request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("support_resolution_requests.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    work_order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("work_order.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    enrollment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("completion_enrollments.id", ondelete="RESTRICT"),
        nullable=False,
    )
    criteria_revision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("completion_criteria_revisions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    policy_revision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("completion_review_policies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    assignment_generation: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    completed_event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("field_job_events.id", ondelete="RESTRICT"),
        nullable=False,
    )
    submission_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("completion_submissions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    accepted_decision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("completion_review_decisions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    review_generation: Mapped[int] = mapped_column(Integer, nullable=False)
    __table_args__ = (CheckConstraint("review_generation > 0"),)


class SupportResolutionAttempt(Base):
    """Durable confirmation or grace refusal; never rewrites a request."""

    __tablename__ = "support_resolution_attempts"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    request_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("support_resolution_requests.id", ondelete="RESTRICT"),
    )
    ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("support_tickets.id", ondelete="RESTRICT"),
        nullable=False,
    )
    command_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    outcome: Mapped[str] = mapped_column(String(40), nullable=False)
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    reason: Mapped[str] = mapped_column(String(255), nullable=False)
    attempted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )
    __table_args__ = (
        CheckConstraint("outcome IN ('confirmed', 'blocked_completion_basis')"),
        CheckConstraint("source IN ('customer', 'grace')"),
    )


def _immutable_resolution_record(
    _mapper: object, _connection: object, _target: object
) -> None:
    raise ValueError(
        "Support resolution request, basis and attempt history is immutable"
    )


for _resolution_model in (
    TicketResolutionNote,
    SupportResolutionRequest,
    SupportResolutionBasis,
    SupportResolutionAttempt,
):
    event.listen(_resolution_model, "before_update", _immutable_resolution_record)
    event.listen(_resolution_model, "before_delete", _immutable_resolution_record)


class SupportResolutionEffectiveBasis(Base):
    """Endpoint of a reviewed replacement chain; original basis scope is retained."""

    __tablename__ = "support_resolution_effective_bases"
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    work_order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True
    )
    effective_work_order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("work_order.id", ondelete="RESTRICT"),
        nullable=False,
    )
    effective_enrollment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("completion_enrollments.id", ondelete="RESTRICT"),
        nullable=False,
    )
    __table_args__ = (
        ForeignKeyConstraint(
            ["request_id", "work_order_id"],
            [
                "support_resolution_bases.request_id",
                "support_resolution_bases.work_order_id",
            ],
            ondelete="RESTRICT",
        ),
    )


class SupportResolutionReplacementLineage(Base):
    __tablename__ = "support_resolution_replacement_lineage"
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    work_order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True
    )
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    decision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("completion_replacement_decisions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    __table_args__ = (
        ForeignKeyConstraint(
            ["request_id", "work_order_id"],
            [
                "support_resolution_effective_bases.request_id",
                "support_resolution_effective_bases.work_order_id",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint("position >= 0"),
        UniqueConstraint("request_id", "work_order_id", "decision_id"),
    )


for _replacement_basis_model in (
    SupportResolutionEffectiveBasis,
    SupportResolutionReplacementLineage,
):
    event.listen(
        _replacement_basis_model, "before_update", _immutable_resolution_record
    )
    event.listen(
        _replacement_basis_model, "before_delete", _immutable_resolution_record
    )
