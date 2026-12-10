"""Typed cross-owner contracts for authoritative support-ticket facts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.models.support import TicketPriority
from app.services.owner_commands import CommandContext


class InternalOperationalTicketSource(str, Enum):
    """Approved internal sources allowed to request silent Ticket creation."""

    unmatched_radio_queue = "unmatched_radio_queue"


@dataclass(frozen=True, slots=True, kw_only=True)
class InternalResolutionObservation:
    ticket_id: UUID
    source: InternalOperationalTicketSource
    body: str
    observed_at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class InternalResolutionObservationOutcome:
    ticket_id: UUID
    recorded: bool


@dataclass(frozen=True, slots=True)
class AssignTicketServiceTeamFromAutomationCommand:
    """One replay-safe Automation Center request to assign a Ticket's team."""

    ticket_id: UUID
    service_team_id: UUID
    event_id: UUID
    rule_id: UUID
    rule_version_id: UUID
    step_index: int
    context: CommandContext


@dataclass(frozen=True, slots=True)
class SetTicketPriorityFromAutomationCommand:
    """One replay-safe Automation Center request to set Ticket priority."""

    ticket_id: UUID
    priority: TicketPriority
    event_id: UUID
    rule_id: UUID
    rule_version_id: UUID
    step_index: int
    context: CommandContext


class SupportTicketCommentRealtimeChange(str, Enum):
    """Customer-visible comment changes that require an authoritative refetch."""

    comment_created = "comment_created"
    comment_updated = "comment_updated"
    comment_deleted = "comment_deleted"
    comment_visibility_changed = "comment_visibility_changed"


class SupportTicketCommentRealtimeHint(BaseModel):
    """Identifier-only hint carried by the best-effort realtime projection."""

    model_config = ConfigDict(frozen=True)

    ticket_id: UUID
    change: SupportTicketCommentRealtimeChange
    comment_id: UUID | None = None
