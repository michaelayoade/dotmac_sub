"""Versioned preview configuration owner; never activates or sends journeys."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.audit import AuditActorType
from app.models.campaign_journey import CampaignJourneyDraftRevision
from app.services.audit_adapter import AuditActor, stage_audit_event
from app.services.campaign_journey import JourneyDefinition
from app.services.campaign_journey_bindings import validate_definition
from app.services.domain_errors import DomainError
from app.services.operator_tenant import OPERATOR_TENANT_ID
from app.services.owner_commands import (
    CommandContext,
    OwnerCommandDefinition,
    execute_owner_command,
)

_OWNER = "communications.campaign_journey_drafts"
_COMMAND = OwnerCommandDefinition(
    owner=_OWNER, concern="immutable preview journey draft revisions", name="save_draft"
)


@dataclass(frozen=True, slots=True)
class JourneyDraft:
    definition: JourneyDefinition
    revision: int
    id: UUID


@dataclass(frozen=True, slots=True)
class SaveJourneyDraft:
    definition: JourneyDefinition
    expected_revision: int
    actor: AuditActor
    command_id: UUID


def _error(suffix: str, message: str, *, retryable: bool = False) -> DomainError:
    return DomainError(code=f"{_OWNER}.{suffix}", message=message, retryable=retryable)


def _draft(row: CampaignJourneyDraftRevision) -> JourneyDraft:
    return JourneyDraft(
        definition=JourneyDefinition.model_validate(row.definition),
        revision=row.revision,
        id=row.id,
    )


def get_draft(
    db: Session, *, code: str, revision: int | None = None
) -> JourneyDraft | None:
    query = select(CampaignJourneyDraftRevision).where(
        CampaignJourneyDraftRevision.tenant_id == OPERATOR_TENANT_ID,
        CampaignJourneyDraftRevision.code == code,
    )
    if revision is not None:
        query = query.where(CampaignJourneyDraftRevision.revision == revision)
    row = db.scalar(
        query.order_by(CampaignJourneyDraftRevision.revision.desc()).limit(1)
    )
    return _draft(row) if row is not None else None


def list_drafts(db: Session) -> tuple[JourneyDraft, ...]:
    latest = (
        select(
            CampaignJourneyDraftRevision.code,
            func.max(CampaignJourneyDraftRevision.revision).label("revision"),
        )
        .where(CampaignJourneyDraftRevision.tenant_id == OPERATOR_TENANT_ID)
        .group_by(CampaignJourneyDraftRevision.code)
        .subquery()
    )
    rows = db.scalars(
        select(CampaignJourneyDraftRevision)
        .join(
            latest,
            (CampaignJourneyDraftRevision.code == latest.c.code)
            & (CampaignJourneyDraftRevision.revision == latest.c.revision),
        )
        .where(CampaignJourneyDraftRevision.tenant_id == OPERATOR_TENANT_ID)
        .order_by(CampaignJourneyDraftRevision.code)
    )
    return tuple(_draft(row) for row in rows)


def save_draft(db: Session, *, command: SaveJourneyDraft) -> JourneyDraft:
    """Append using optimistic revision checks; retry collisions with the same ID.

    A successful command ID always replays its original result, including after
    newer revisions exist. Reusing an ID with changed content or actor fails.
    The revision and audit event commit together through the owner boundary.
    """
    if (
        type(command.expected_revision) is not int
        or command.expected_revision < 0
        or not isinstance(command.command_id, UUID)
    ):
        raise _error(
            "invalid_command",
            "A nonnegative expected revision and command UUID are required.",
        )
    if (
        command.actor.actor_type is not AuditActorType.user
        or not command.actor.actor_id
        or not command.actor.label
    ):
        raise _error(
            "unauthenticated_actor",
            "An authenticated staff principal and canonical label are required.",
        )
    try:
        validate_definition(command.definition)
    except ValueError as exc:
        raise _error("invalid_definition", str(exc)) from exc
    payload = command.definition.model_dump(mode="json")
    actor: dict[str, object] = {
        "actor_type": command.actor.actor_type.value,
        "actor_id": command.actor.actor_id,
        "label": command.actor.label,
        "party_id": str(command.actor.party_id) if command.actor.party_id else None,
    }

    def operation() -> JourneyDraft:
        receipt = db.scalar(
            select(CampaignJourneyDraftRevision).where(
                CampaignJourneyDraftRevision.tenant_id == OPERATOR_TENANT_ID,
                CampaignJourneyDraftRevision.command_id == command.command_id,
            )
        )
        if receipt is not None:
            if (
                receipt.definition != payload
                or receipt.actor != actor
                or receipt.revision != command.expected_revision + 1
            ):
                raise _error(
                    "command_reused",
                    "This command ID was already used with different inputs.",
                )
            return _draft(receipt)
        latest = get_draft(db, code=command.definition.code)
        if (latest.revision if latest else 0) != command.expected_revision:
            raise _error(
                "stale_revision",
                "The draft changed. Reload its latest revision before saving.",
            )
        row = CampaignJourneyDraftRevision(
            id=uuid4(),
            tenant_id=OPERATOR_TENANT_ID,
            code=command.definition.code,
            revision=command.expected_revision + 1,
            definition=payload,
            command_id=command.command_id,
            actor=actor,
        )
        db.add(row)
        db.flush()
        stage_audit_event(
            db,
            action="campaign_journey_draft_saved",
            entity_type="campaign_journey_draft",
            entity_id=str(row.id),
            actor=command.actor,
            metadata={
                "tenant_id": str(OPERATOR_TENANT_ID),
                "code": row.code,
                "revision": row.revision,
                "command_id": str(command.command_id),
            },
        )
        return _draft(row)

    try:
        return execute_owner_command(
            db,
            definition=_COMMAND,
            context=CommandContext(
                command_id=command.command_id,
                correlation_id=command.command_id,
                actor=command.actor.actor_id,
                scope=str(OPERATOR_TENANT_ID),
                reason="Save preview journey draft",
                idempotency_key=str(command.command_id),
            ),
            operation=operation,
        )
    except IntegrityError as exc:
        # Only the two optimistic-write constraints are retryable. Other
        # schema/audit failures retain their original fail-closed diagnosis.
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if constraint in {"uq_journey_draft_revision", "uq_journey_draft_command"}:
            raise _error(
                "concurrent_write",
                "A concurrent draft save completed. Retry this command ID.",
                retryable=True,
            ) from exc
        raise
