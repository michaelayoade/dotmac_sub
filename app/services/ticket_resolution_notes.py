"""Resolution evidence participant of support.ticket_lifecycle; flush-only."""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain_settings import SettingDomain
from app.models.support import Ticket, TicketResolutionNote
from app.models.system_user import SystemUser, SystemUserType
from app.services.domain_errors import DomainError
from app.services.owner_commands import current_command_context, owner_command_active
from app.services.settings_spec import resolve_integer, resolve_string


@dataclass(frozen=True, slots=True)
class ResolutionNotesPolicy:
    max_length: int
    help_text: str
    min_length: int = 50


@dataclass(frozen=True, slots=True)
class ResolutionNoteInput:
    body: str
    author_principal_id: UUID


@dataclass(frozen=True, slots=True)
class ResolutionNoteView:
    id: UUID
    body: str
    author_name: str
    created_at: datetime
    cycle: int


def policy(db: Session) -> ResolutionNotesPolicy:
    return ResolutionNotesPolicy(
        max_length=resolve_integer(
            db, SettingDomain.workflow, "support_resolution_notes_max_length"
        ),
        help_text=resolve_string(
            db, SettingDomain.workflow, "support_resolution_notes_help_text"
        ),
    )


def _error(suffix: str, message: str) -> DomainError:
    from app.services.support import SupportTicketError

    return SupportTicketError(code=suffix, message=message)


def current_note(db: Session, *, ticket: Ticket) -> TicketResolutionNote | None:
    return db.scalar(
        select(TicketResolutionNote)
        .where(
            TicketResolutionNote.ticket_id == ticket.id,
            TicketResolutionNote.cycle == ticket.resolution_cycle,
        )
        .order_by(
            TicketResolutionNote.created_at.desc(), TicketResolutionNote.id.desc()
        )
        .limit(1)
    )


def require_current_note(db: Session, *, ticket: Ticket) -> TicketResolutionNote:
    note = current_note(db, ticket=ticket)
    if note is None:
        raise _error(
            "resolution_notes_required",
            "Add resolution notes before closing this ticket.",
        )
    return note


def stage_note(
    db: Session, *, ticket: Ticket, value: ResolutionNoteInput
) -> TicketResolutionNote:
    if not owner_command_active(db):
        raise _error(
            "resolution_note_owner_required",
            "Resolution notes require the ticket owner command.",
        )
    body = value.body.strip()
    limits = policy(db)
    if not body:
        raise _error(
            "resolution_notes_required",
            "Add resolution notes before closing this ticket.",
        )
    if len(body) < limits.min_length:
        raise _error(
            "resolution_notes_too_short",
            f"Resolution notes must be at least {limits.min_length} characters "
            "after trimming surrounding whitespace.",
        )
    if len(body) > limits.max_length:
        raise _error(
            "resolution_notes_too_long",
            f"Resolution notes must be at most {limits.max_length} characters.",
        )
    staff = db.get(SystemUser, value.author_principal_id, populate_existing=True)
    if (
        staff is None
        or not staff.is_active
        or staff.user_type != SystemUserType.system_user
    ):
        raise _error(
            "resolution_notes_actor_required",
            "An authenticated staff principal is required to record resolution notes.",
        )
    name = (staff.display_name or f"{staff.first_name} {staff.last_name}").strip()
    if not name:
        raise _error(
            "resolution_notes_actor_required",
            "The staff account must have a canonical display name.",
        )
    context = current_command_context(db)
    existing = db.scalar(
        select(TicketResolutionNote).where(
            TicketResolutionNote.ticket_id == ticket.id,
            TicketResolutionNote.command_id == context.command_id,
        )
    )
    if existing is not None:
        if (
            existing.body != body
            or existing.author_principal_id != staff.id
            or existing.cycle != ticket.resolution_cycle
        ):
            raise _error(
                "resolution_notes_conflict",
                "This resolution intent was already used with different notes.",
            )
        return existing
    note = TicketResolutionNote(
        ticket_id=ticket.id,
        cycle=ticket.resolution_cycle,
        body=body,
        author_principal_id=staff.id,
        author_name=name,
        command_id=context.command_id,
        created_at=datetime.now(UTC),
    )
    db.add(note)
    db.flush()
    from app.services.audit_adapter import AuditActor, stage_audit_event

    stage_audit_event(
        db,
        action="resolution_notes_recorded",
        entity_type="support_ticket",
        entity_id=str(ticket.id),
        actor=AuditActor.user(str(staff.id)),
        metadata={"resolution_note_id": str(note.id), "resolution_cycle": note.cycle},
    )
    return note


def history(db: Session, *, ticket_id: UUID) -> tuple[ResolutionNoteView, ...]:
    rows = db.scalars(
        select(TicketResolutionNote)
        .where(TicketResolutionNote.ticket_id == ticket_id)
        .order_by(
            TicketResolutionNote.created_at.desc(), TicketResolutionNote.id.desc()
        )
    ).all()
    return tuple(
        ResolutionNoteView(row.id, row.body, row.author_name, row.created_at, row.cycle)
        for row in rows
    )
