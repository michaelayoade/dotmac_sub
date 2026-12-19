"""Fast logic coverage; migration/constraint acceptance requires PostgreSQL."""

from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.models.audit import AuditEvent
from app.models.campaign_journey import CampaignJourneyDraftRevision
from app.services import campaign_journey_drafts as drafts
from app.services.audit_adapter import AuditActor
from app.services.campaign_journey import JourneyDefinition, JourneyStep
from app.services.domain_errors import DomainError


def _command(*, revision: int = 0, name: str = "News", command_id=None):
    return drafts.SaveJourneyDraft(
        definition=JourneyDefinition(
            code="subscriber-news",
            name=name,
            trigger="subscriber.marketing_consent_granted",
            channel="email",
            exits=(),
            steps=(JourneyStep(template_slug="subscriber-news-v1", delay_seconds=0),),
        ),
        expected_revision=revision,
        actor=AuditActor.user(str(uuid4()), label="Test Operator"),
        command_id=command_id or uuid4(),
    )


def test_revisions_preserve_history_and_replay_original_result(db_session):
    first = _command()
    original = drafts.save_draft(db_session, command=first)
    updated = drafts.save_draft(
        db_session, command=_command(revision=1, name="New news")
    )
    assert updated.revision == 2
    assert drafts.save_draft(db_session, command=first) == original
    assert drafts.get_draft(db_session, code="subscriber-news", revision=1) == original
    assert drafts.list_drafts(db_session) == (updated,)
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(AuditEvent)
            .where(AuditEvent.entity_type == "campaign_journey_draft")
        )
        == 2
    )


def test_stale_revision_and_reused_id_fail_closed(db_session):
    first = _command()
    drafts.save_draft(db_session, command=first)
    with pytest.raises(DomainError, match="Reload") as stale:
        drafts.save_draft(db_session, command=_command())
    assert stale.value.code.endswith(".stale_revision")
    with pytest.raises(DomainError) as reused:
        drafts.save_draft(db_session, command=_command(command_id=first.command_id))
    assert reused.value.code.endswith(".command_reused")


def test_audit_failure_rolls_back_revision(db_session, monkeypatch):
    def fail_audit(*args, **kwargs):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr(drafts, "stage_audit_event", fail_audit)
    with pytest.raises(RuntimeError, match="audit unavailable"):
        drafts.save_draft(db_session, command=_command())
    assert (
        db_session.scalar(
            select(func.count()).select_from(CampaignJourneyDraftRevision)
        )
        == 0
    )


def test_queries_ignore_other_tenants(db_session):
    command = _command()
    db_session.add(
        CampaignJourneyDraftRevision(
            tenant_id=uuid4(),
            code=command.definition.code,
            revision=9,
            definition=command.definition.model_dump(mode="json"),
            command_id=uuid4(),
            actor={},
        )
    )
    db_session.commit()
    assert drafts.list_drafts(db_session) == ()
    assert drafts.get_draft(db_session, code=command.definition.code) is None


def test_background_actor_cannot_author_draft(db_session):
    from dataclasses import replace

    with pytest.raises(DomainError) as error:
        drafts.save_draft(
            db_session, command=replace(_command(), actor=AuditActor.system())
        )
    assert error.value.code.endswith(".unauthenticated_actor")
