"""Resolution-note acceptance against PostgreSQL created by Alembic."""

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.models.support import Ticket, TicketResolutionNote, TicketStatus
from app.schemas.support import TicketUpdate
from app.services import support, ticket_resolution_notes
from tests.support_resolution_helpers import resolution_staff_id


def test_resolution_and_closure_are_atomic_and_reopening_requires_new_evidence(
    db_session: Session,
) -> None:
    assert db_session.get_bind().dialect.name == "postgresql"
    actor_id = resolution_staff_id(db_session)
    ticket = Ticket(title="Resolution acceptance", status=TicketStatus.open.value)
    db_session.add(ticket)
    db_session.commit()
    ticket_id = ticket.id
    with pytest.raises(support.SupportTicketError):
        support.Tickets.update(
            db_session,
            ticket_id=str(ticket_id),
            payload=TicketUpdate(status=TicketStatus.closed),
            actor_id=str(actor_id),
        )
    db_session.refresh(ticket)
    assert ticket.status == TicketStatus.open.value
    assert not ticket_resolution_notes.history(db_session, ticket_id=ticket_id)
    support.Tickets.update(
        db_session,
        ticket_id=str(ticket_id),
        payload=TicketUpdate(
            status=TicketStatus.closed,
            resolution_notes="Replaced damaged cable and verified service.",
        ),
        actor_id=str(actor_id),
    )
    assert ticket.status == TicketStatus.closed.value
    original = ticket_resolution_notes.history(db_session, ticket_id=ticket_id)
    assert len(original) == 1
    assert original[0].author_name == "Resolution Agent"
    support.Tickets.update(
        db_session,
        ticket_id=str(ticket_id),
        payload=TicketUpdate(status=TicketStatus.open),
        actor_id=str(actor_id),
    )
    with pytest.raises(support.SupportTicketError):
        support.Tickets.update(
            db_session,
            ticket_id=str(ticket_id),
            payload=TicketUpdate(status=TicketStatus.closed),
            actor_id=str(actor_id),
        )
    support.Tickets.update(
        db_session,
        ticket_id=str(ticket_id),
        payload=TicketUpdate(
            status=TicketStatus.closed,
            resolution_notes="Replaced the newly failed component; retested service.",
        ),
        actor_id=str(actor_id),
    )
    history = ticket_resolution_notes.history(db_session, ticket_id=ticket_id)
    assert len(history) == 2
    assert history[1].body == original[0].body
    assert history[0].cycle == history[1].cycle + 1


def test_resolution_evidence_cannot_be_overwritten_through_sql(
    db_session: Session,
) -> None:
    assert db_session.get_bind().dialect.name == "postgresql"
    actor_id = resolution_staff_id(db_session)
    ticket = Ticket(
        title="Immutable resolution acceptance", status=TicketStatus.open.value
    )
    db_session.add(ticket)
    db_session.commit()
    support.Tickets.update(
        db_session,
        ticket_id=str(ticket.id),
        payload=TicketUpdate(
            status=TicketStatus.closed,
            resolution_notes="Restored service and confirmed connectivity.",
        ),
        actor_id=str(actor_id),
    )
    note_id = db_session.scalar(
        select(TicketResolutionNote.id).where(
            TicketResolutionNote.ticket_id == ticket.id
        )
    )
    with pytest.raises(DBAPIError, match="immutable"):
        db_session.execute(
            text("UPDATE ticket_resolution_notes SET body = :body WHERE id = :id"),
            {"body": "Overwrite", "id": note_id},
        )
    db_session.rollback()
