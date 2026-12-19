"""Draft audit and append-only constraints on the real migrated schema."""

from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.db import finish_read_transaction
from app.models.audit import AuditEvent
from app.services import campaign_journey_drafts as drafts
from tests.test_campaign_journey_drafts import _command


def test_saved_revision_has_one_atomic_audit_and_retry(db_session: Session) -> None:
    assert db_session.get_bind().dialect.name == "postgresql"
    command = _command()
    command = replace(
        command,
        definition=command.definition.model_copy(
            update={"code": f"news-{uuid4().hex}"}
        ),
    )
    original = drafts.save_draft(db_session, command=command)
    assert drafts.save_draft(db_session, command=command) == original
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(AuditEvent)
            .where(
                AuditEvent.entity_type == "campaign_journey_draft",
                AuditEvent.entity_id == str(original.id),
            )
        )
        == 1
    )


@pytest.mark.parametrize("mutation", ["UPDATE", "DELETE"])
def test_database_rejects_mutating_history(db_session: Session, mutation: str) -> None:
    assert db_session.get_bind().dialect.name == "postgresql"
    command = _command()
    command = replace(
        command,
        definition=command.definition.model_copy(
            update={"code": f"news-{uuid4().hex}"}
        ),
    )
    original = drafts.save_draft(db_session, command=command)
    finish_read_transaction(db_session)
    statement = (
        "UPDATE campaign_journey_draft_revisions SET revision = revision + 1 WHERE id = :id"
        if mutation == "UPDATE"
        else "DELETE FROM campaign_journey_draft_revisions WHERE id = :id"
    )
    with pytest.raises(DBAPIError, match="immutable"):
        db_session.execute(text(statement), {"id": original.id})
    db_session.rollback()
