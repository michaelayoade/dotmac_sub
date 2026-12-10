"""Fast unit evidence only; migrated PostgreSQL owns schema acceptance."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.models.support import (
    SupportResolutionRequest,
    Ticket,
    TicketAccessToken,
    TicketComment,
    TicketResolutionNote,
    TicketStatus,
)
from app.models.system_user import SystemUser
from app.services import audit_adapter, owner_commands, support
from app.services import ticket_resolution_notes as notes
from app.services.owner_commands import CommandContext
from app.services.support_ticket_contracts import (
    InternalOperationalTicketSource,
    InternalResolutionObservation,
)


@pytest.fixture
def resolution_rig(monkeypatch):
    engine = create_engine("sqlite://")
    for table in (
        SystemUser.__table__,
        Ticket.__table__,
        TicketResolutionNote.__table__,
        TicketAccessToken.__table__,
        SupportResolutionRequest.__table__,
        TicketComment.__table__,
    ):
        table.create(engine)
    context = CommandContext.system(
        actor="unit-staff", scope="support.ticket:update", reason="Unit test"
    )
    monkeypatch.setattr(notes, "owner_command_active", lambda _db: True)
    monkeypatch.setattr(notes, "current_command_context", lambda _db: context)
    monkeypatch.setattr(
        notes, "policy", lambda _db: notes.ResolutionNotesPolicy(80, "Explain the fix")
    )
    monkeypatch.setattr(
        audit_adapter, "stage_audit_event", lambda *_args, **_kwargs: None
    )
    # This fast participant unit lane has no owner root or kernel savepoint.
    monkeypatch.setattr(
        owner_commands, "_ensure_savepoint_participant_hooks", lambda: None
    )
    with Session(engine) as db:
        staff = SystemUser(
            first_name="Resolution", last_name="Agent", email="resolution@example.test"
        )
        ticket = Ticket(title="Connection fault", status=TicketStatus.open.value)
        db.add_all([staff, ticket])
        db.flush()
        yield db, ticket, staff
    engine.dispose()


def record(
    db: Session,
    ticket: Ticket,
    staff: SystemUser,
    body: str = "Replaced the failed router and verified connectivity.",
) -> TicketResolutionNote:
    return notes.stage_note(
        db, ticket=ticket, value=notes.ResolutionNoteInput(body, staff.id)
    )


@pytest.mark.parametrize("body", ["", "  \n\t", "x" * 81])
def test_blank_or_over_policy_limit_notes_are_rejected(resolution_rig, body):
    db, ticket, staff = resolution_rig
    with pytest.raises(support.SupportTicketError):
        record(db, ticket, staff, body)
    assert db.scalars(select(TicketResolutionNote)).all() == []
    assert ticket.status == TicketStatus.open.value


@pytest.mark.parametrize("body", ["x", "x" * 49, "  " + "x" * 49 + "\n\t"])
def test_resolution_notes_require_fifty_trimmed_characters(
    resolution_rig: tuple[Session, Ticket, SystemUser], body: str
) -> None:
    db, ticket, staff = resolution_rig
    with pytest.raises(support.SupportTicketError) as error:
        record(db, ticket, staff, body)
    assert error.value.code == "resolution_notes_too_short"
    assert "at least 50 characters" in error.value.message
    assert not notes.history(db, ticket_id=ticket.id)
    assert ticket.status == TicketStatus.open.value


@pytest.mark.parametrize("body", ["x" * 50, " \n" + "x" * 50 + "\t "])
def test_exactly_fifty_trimmed_characters_can_be_saved(
    resolution_rig: tuple[Session, Ticket, SystemUser], body: str
) -> None:
    db, ticket, staff = resolution_rig
    note = record(db, ticket, staff, body)
    assert note.body == "x" * 50
    assert len(notes.history(db, ticket_id=ticket.id)) == 1


def test_staff_identity_and_exact_text_are_recorded(resolution_rig):
    db, ticket, staff = resolution_rig
    body = "Replaced the damaged cable and verified stable service."
    note = record(db, ticket, staff, f"  {body}  ")
    assert note.body == body
    assert note.author_principal_id == staff.id
    assert note.author_name == "Resolution Agent"
    assert note.cycle == ticket.resolution_cycle
    assert notes.history(db, ticket_id=ticket.id)[0].id == note.id


def test_no_note_prevents_both_closed_and_legacy_resolved(resolution_rig):
    db, ticket, _staff = resolution_rig
    for status in (TicketStatus.closed, "resolved"):
        with pytest.raises(support.SupportTicketError) as error:
            support._write_ticket_status(ticket, status, source="test")
        assert error.value.code == "resolution_notes_required"
        assert ticket.status == TicketStatus.open.value


def test_reopening_requires_a_fresh_resolution_and_preserves_history(
    resolution_rig, monkeypatch
):
    db, ticket, staff = resolution_rig
    first = record(db, ticket, staff)
    assert support._write_ticket_status(ticket, TicketStatus.closed, source="test")
    assert support._write_ticket_status(
        ticket, TicketStatus.open, source="test", allow_reopen=True
    )
    assert ticket.resolution_cycle == first.cycle + 1
    with pytest.raises(support.SupportTicketError):
        support._write_ticket_status(ticket, TicketStatus.closed, source="test")
    monkeypatch.setattr(
        notes,
        "current_command_context",
        lambda _db: CommandContext.system(
            actor=str(staff.id),
            scope="support.ticket:update",
            reason="Second resolution",
        ),
    )
    record(db, ticket, staff, "Replaced another failed component and checked service.")
    assert support._write_ticket_status(ticket, TicketStatus.closed, source="test")
    assert len(notes.history(db, ticket_id=ticket.id)) == 2


def test_notes_are_not_general_editable_comments(resolution_rig):
    db, ticket, staff = resolution_rig
    note = record(db, ticket, staff)
    note.body = "Overwrite evidence"
    with pytest.raises(ValueError, match="immutable"):
        db.flush()


def test_unknown_staff_cannot_write_resolution_notes(resolution_rig):
    db, ticket, _staff = resolution_rig
    with pytest.raises(support.SupportTicketError) as error:
        notes.stage_note(
            db,
            ticket=ticket,
            value=notes.ResolutionNoteInput(
                "Replaced the failed router and verified connectivity.", uuid4()
            ),
        )
    assert error.value.code == "resolution_notes_actor_required"


def test_retry_keeps_one_note_and_changed_payload_conflicts(resolution_rig):
    db, ticket, staff = resolution_rig
    original = record(db, ticket, staff)
    assert record(db, ticket, staff).id == original.id
    with pytest.raises(support.SupportTicketError, match="different notes"):
        record(
            db,
            ticket,
            staff,
            "A different repair outcome was recorded and verified by staff.",
        )
    assert len(notes.history(db, ticket_id=ticket.id)) == 1


@pytest.mark.parametrize("pin", ["current", "missing", "different"])
def test_customer_and_grace_closure_require_the_exact_pinned_note(resolution_rig, pin):
    db, ticket, staff = resolution_rig
    note = record(db, ticket, staff)
    token = TicketAccessToken(ticket_id=ticket.id, token_hash="a" * 64)
    db.add(token)
    db.flush()
    db.add(
        SupportResolutionRequest(
            ticket_id=ticket.id,
            token_id=token.id,
            command_id=uuid4(),
            intent_key=str(uuid4()),
            fingerprint="b" * 64,
            requested_at=datetime.now(UTC),
            grace_hours=24,
            requested_by=str(staff.id),
            resolution_note_id=note.id
            if pin == "current"
            else uuid4()
            if pin == "different"
            else None,
        )
    )
    db.flush()
    if pin == "current":
        support._validate_pinned_resolution_notes(db, ticket=ticket, token=token)
    else:
        with pytest.raises(support.SupportTicketError) as error:
            support._validate_pinned_resolution_notes(db, ticket=ticket, token=token)
        assert error.value.code == "resolution_notes_required"
    assert ticket.status == TicketStatus.open.value


def test_customer_dispute_advances_cycle_without_deleting_notes(resolution_rig):
    db, ticket, staff = resolution_rig
    note = record(db, ticket, staff)
    support._write_ticket_status(
        ticket, TicketStatus.pending_confirmation, source="test"
    )
    support._write_ticket_status(
        ticket, TicketStatus.open, source="customer_dispute", allow_reopen=True
    )
    assert ticket.resolution_cycle == note.cycle + 1
    with pytest.raises(support.SupportTicketError):
        notes.require_current_note(db, ticket=ticket)
    assert notes.history(db, ticket_id=ticket.id)[0].body == note.body


def test_inactive_staff_cannot_supply_resolution_evidence(resolution_rig):
    db, ticket, staff = resolution_rig
    staff.is_active = False
    db.flush()
    with pytest.raises(support.SupportTicketError) as error:
        record(db, ticket, staff)
    assert error.value.code == "resolution_notes_actor_required"
    assert not notes.history(db, ticket_id=ticket.id)


def test_machine_resolution_observations_preserve_staff_closure_and_deduplicate(
    resolution_rig, monkeypatch
):
    db, ticket, _staff = resolution_rig
    source = InternalOperationalTicketSource.unmatched_radio_queue
    ticket.metadata_ = {"opened_by": source.value}
    monkeypatch.setattr(
        support,
        "_lock_resolution_ticket",
        lambda db, ticket_id: db.get(Ticket, ticket_id),
    )
    observation = InternalResolutionObservation(
        ticket_id=ticket.id,
        source=source,
        body="Radio matching confirmed.",
        observed_at=datetime.now(UTC),
    )
    first = support.Tickets.stage_internal_resolution_observation_participant(
        db, observation=observation
    )
    retry = support.Tickets.stage_internal_resolution_observation_participant(
        db, observation=observation
    )
    assert first.recorded and not retry.recorded
    assert len(db.scalars(select(TicketComment)).all()) == 1
    assert not notes.history(db, ticket_id=ticket.id)
    assert ticket.status == TicketStatus.open.value
    with pytest.raises(support.SupportTicketError, match="resolution notes"):
        support._write_ticket_status(ticket, TicketStatus.closed, source="test")
    support._write_ticket_status(
        ticket, TicketStatus.pending_confirmation, source="test"
    )
    support._write_ticket_status(
        ticket, TicketStatus.open, source="dispute", allow_reopen=True
    )
    assert support.Tickets.stage_internal_resolution_observation_participant(
        db, observation=observation
    ).recorded
    assert len(db.scalars(select(TicketComment)).all()) == 2
