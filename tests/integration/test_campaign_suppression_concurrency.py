"""Exercise the suppression owner against the migrated PostgreSQL schema."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.models.audit import AuditEvent
from app.models.notification import (
    CommunicationSuppression,
    NotificationChannel,
    SuppressionReason,
)
from app.services.audit_adapter import AuditActor
from app.services.communication_eligibility import suppress_committed


def test_concurrent_first_suppressions_share_one_record_and_audit(
    engine: Engine,
) -> None:
    assert engine.dialect.name == "postgresql"
    address = f"campaign-suppression-{uuid4().hex}@example.com"
    actor = AuditActor.user(str(uuid4()), label="Campaign staff")
    simultaneous = Barrier(2)

    def suppress_once(raw_address: str) -> UUID:
        with Session(engine) as db:
            simultaneous.wait(timeout=10)
            return suppress_committed(
                db=db,
                channel=NotificationChannel.email,
                address=raw_address,
                reason=SuppressionReason.manual,
                audit_actor=actor,
                idempotency_key=str(uuid4()),
            ).id

    with ThreadPoolExecutor(max_workers=2) as pool:
        original = pool.submit(suppress_once, address)
        duplicate = pool.submit(suppress_once, address.upper())
        suppression_id = original.result(timeout=20)
        assert duplicate.result(timeout=20) == suppression_id

    with Session(engine) as db:
        assert (
            db.scalar(
                select(func.count())
                .select_from(CommunicationSuppression)
                .where(CommunicationSuppression.address == address)
            )
            == 1
        )
        assert (
            db.scalar(
                select(func.count())
                .select_from(AuditEvent)
                .where(
                    AuditEvent.entity_type == "communication_suppression",
                    AuditEvent.entity_id == str(suppression_id),
                    AuditEvent.action == "suppress",
                )
            )
            == 1
        )
