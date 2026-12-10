"""Resolution-note acceptance against PostgreSQL created by Alembic."""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from alembic import command
from app import config as app_config
from app.models.support import Ticket, TicketResolutionNote, TicketStatus
from app.schemas.support import TicketUpdate
from app.services import support, ticket_resolution_notes
from tests.support_resolution_helpers import resolution_staff_id


@pytest.mark.parametrize("predecessor", ["001_squashed", "714_ncc_filing_profiles"])
def test_real_chain_defers_notes_until715_and_preserves_historical_tickets(
    cloned_database: Callable[[str], URL],
    monkeypatch: pytest.MonkeyPatch,
    predecessor: str,
) -> None:
    url = cloned_database(predecessor)
    engine = create_engine(url)
    ticket_ids = (uuid4(), uuid4())
    try:
        with engine.begin() as db:
            assert not inspect(db).has_table("ticket_resolution_notes")
            assert "resolution_note_id" not in {
                c["name"]
                for c in inspect(db).get_columns("support_resolution_requests")
            }
            assert "resolution_cycle" not in {
                c["name"] for c in inspect(db).get_columns("support_tickets")
            }
            if predecessor == "714_ncc_filing_profiles":
                for ticket_id, status in zip(
                    ticket_ids,
                    (TicketStatus.closed, TicketStatus.pending_confirmation),
                    strict=True,
                ):
                    db.execute(
                        text("""INSERT INTO support_tickets
                        (id,title,status,priority,channel,description_is_internal,is_active,created_at,updated_at)
                        VALUES (:id,'Historical resolution',:status,'normal','web',true,true,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)
                    """),
                        {"id": ticket_id, "status": status.value},
                    )
        monkeypatch.setattr(
            app_config,
            "settings",
            replace(
                app_config.settings,
                database_url=url.render_as_string(hide_password=False),
                migration_database_url=url.render_as_string(hide_password=False),
            ),
        )
        root = Path(__file__).resolve().parents[2]
        config = Config(str(root / "alembic.ini"))
        config.set_main_option("script_location", str(root / "alembic"))
        command.upgrade(config, "heads")
        with engine.connect() as db:
            assert inspect(db).has_table("ticket_resolution_notes")
            assert db.scalar(text("SELECT count(*) FROM ticket_resolution_notes")) == 0
            assert "resolution_note_id" in {
                c["name"]
                for c in inspect(db).get_columns("support_resolution_requests")
            }
            if predecessor == "714_ncc_filing_profiles":
                for ticket_id, status in zip(
                    ticket_ids,
                    (TicketStatus.closed, TicketStatus.pending_confirmation),
                    strict=True,
                ):
                    row = db.execute(
                        text(
                            "SELECT status,resolution_cycle FROM support_tickets WHERE id=:id"
                        ),
                        {"id": ticket_id},
                    ).one()
                    assert tuple(row) == (status.value, 0)
    finally:
        engine.dispose()


@pytest.mark.parametrize("body", ["x" * 49, " \n" + "x" * 49 + "\t "])
def test_resolution_notes_length_boundary_is_atomic(
    db_session: Session, body: str
) -> None:
    assert db_session.get_bind().dialect.name == "postgresql"
    actor_id = resolution_staff_id(db_session)
    ticket = Ticket(title="Minimum resolution notes", status=TicketStatus.open.value)
    db_session.add(ticket)
    db_session.commit()
    ticket_id = ticket.id
    with pytest.raises(support.SupportTicketError) as error:
        support.Tickets.update(
            db_session,
            ticket_id=str(ticket_id),
            payload=TicketUpdate(status=TicketStatus.closed, resolution_notes=body),
            actor_id=str(actor_id),
        )
    assert error.value.code == "resolution_notes_too_short"
    db_session.refresh(ticket)
    assert ticket.status == TicketStatus.open.value
    assert not ticket_resolution_notes.history(db_session, ticket_id=ticket_id)
    support.Tickets.update(
        db_session,
        ticket_id=str(ticket_id),
        payload=TicketUpdate(status=TicketStatus.closed, resolution_notes="x" * 50),
        actor_id=str(actor_id),
    )
    assert ticket.status == TicketStatus.closed.value
    assert ticket_resolution_notes.history(db_session, ticket_id=ticket_id)[0].body == (
        "x" * 50
    )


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
            resolution_notes="Replaced the damaged cable and verified stable service with the customer.",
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
            resolution_notes="Restored service and confirmed stable connectivity with the customer.",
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
