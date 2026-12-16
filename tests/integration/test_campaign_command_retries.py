"""Run the shared campaign retry scenarios on the migrated PostgreSQL schema."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from time import perf_counter
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from sqlalchemy.engine import Connection, ExecutionContext
from sqlalchemy.orm import Session

from app.api import campaigns as campaign_api
from app.api.deps import require_staff_audit_actor
from app.db import finish_read_transaction
from app.models.audit import AuditEvent
from app.models.comms_campaign import (
    Campaign,
    CampaignCommandReceipt,
    CampaignRecipient,
    CampaignStatus,
)
from app.models.notification import Notification
from app.models.subscriber import Subscriber, SubscriberStatus
from app.schemas.campaigns import CampaignCreate
from app.services import comms_campaigns
from app.services.audit_adapter import AuditActor
from app.services.campaign_command_receipts import CampaignCommandReplay
from app.services.db_session_adapter import db_session_adapter
from app.services.subscriber import _default_reseller_id
from tests import test_campaign_parity as parity
from tests import test_communication_eligibility as eligibility


@pytest.mark.parametrize(
    "scenario",
    [
        parity.test_staff_send_replays_the_original_result,
        parity.test_staff_schedule_replays_the_original_result,
        eligibility.test_campaign_suppression_commands_audit_the_canonical_actor,
        parity.test_due_campaign_reconciles_changed_membership_and_destination,
        parity.test_staff_send_preview_is_invalidated_by_a_destination_change,
    ],
    ids=["send", "schedule", "remove", "due-reconciliation", "destination-preview"],
)
def test_campaign_command_replays_on_migrated_postgres(
    db_session: Session, scenario: Callable[[Session], None]
) -> None:
    assert db_session.get_bind().dialect.name == "postgresql"
    scenario(db_session)


@pytest.mark.parametrize("action", ["send", "schedule"])
def test_campaign_http_retry_is_atomic(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    actor = AuditActor.user(str(uuid4()), label="Campaign operator")
    key = str(uuid4())
    parity._subscriber(db_session, email=f"retry-{key}@example.com")
    parity._enable_periodic_campaign_admission(db_session)
    campaign = parity._campaign(db_session)
    campaign_id = campaign.id
    comms_campaigns.build_recipient_list(db_session, campaign_id=campaign_id)
    db_session.commit()
    scheduled_at = datetime.now(UTC) + timedelta(days=1)
    if action == "send":
        preview = comms_campaigns.preview_campaign_send(
            db=db_session, campaign_id=campaign_id, batch_size=1
        )
    else:
        preview = comms_campaigns.preview_campaign_schedule(
            db=db_session, campaign_id=campaign_id, scheduled_at=scheduled_at
        )
    assert preview.confirmation_token
    finish_read_transaction(db_session)

    @contextmanager
    def command_session() -> Iterator[Session]:
        yield db_session

    monkeypatch.setattr(db_session_adapter, "owner_command_session", command_session)
    app = FastAPI()
    app.include_router(campaign_api.router)
    app.dependency_overrides[require_staff_audit_actor] = lambda: actor
    headers = {"Idempotency-Key": key}
    target = f"/campaigns/{campaign_id}"
    audit_action = "queue" if action == "send" else "scheduled"

    with TestClient(app, raise_server_exceptions=False) as client:

        def submit(*, changed: bool = False):
            params = {"confirmation_token": preview.confirmation_token}
            if action == "send":
                return client.post(
                    f"{target}/send",
                    headers=headers,
                    params={**params, "batch_size": 2 if changed else 1},
                )
            when = scheduled_at + timedelta(hours=1) if changed else scheduled_at
            return client.patch(
                target,
                headers=headers,
                params=params,
                json={"status": "scheduled", "scheduled_at": when.isoformat()},
            )

        def fail_receipt(*args: object, **kwargs: object) -> None:
            db_session.flush()
            raise RuntimeError("Receipt storage failed after staging campaign changes")

        with monkeypatch.context() as failing:
            failing.setattr(CampaignCommandReplay, "receipt", fail_receipt)
            assert submit().status_code == 500

        audit_count = (
            select(func.count())
            .select_from(AuditEvent)
            .where(
                AuditEvent.entity_id == str(campaign_id),
                AuditEvent.action == audit_action,
            )
        )
        queue_count = (
            select(func.count())
            .select_from(CampaignRecipient)
            .join(Notification, CampaignRecipient.notification_id == Notification.id)
            .where(CampaignRecipient.campaign_id == campaign_id)
        )
        assert db_session.get(CampaignCommandReceipt, (actor.actor_id, key)) is None
        saved = db_session.get(Campaign, campaign_id)
        assert saved is not None
        assert saved.status == CampaignStatus.draft.value
        assert saved.scheduled_at is None
        assert db_session.scalar(audit_count) == 0
        assert db_session.scalar(queue_count) == 0
        finish_read_transaction(db_session)

        first = submit()
        assert first.status_code == 200, first.text
        replay = submit()
        assert replay.status_code == 200, replay.text
        assert replay.json() == first.json()
        conflict = submit(changed=True)
        assert conflict.status_code == 409, conflict.text
        assert "different campaign inputs" in conflict.text

    assert db_session.scalar(audit_count) == 1
    assert db_session.scalar(queue_count) == (1 if action == "send" else 0)


def test_large_preview_uses_bounded_policy_reads(
    db_session: Session, record_property: Callable[[str, float], None]
) -> None:
    assert db_session.get_bind().dialect.name == "postgresql"
    reseller_id = _default_reseller_id(db_session)
    assert reseller_id is not None
    suffix = uuid4().hex
    db_session.add_all(
        [
            Subscriber(
                first_name="Campaign",
                last_name="Preview",
                email=f"preview-{i}-{suffix}@example.com",
                status=SubscriberStatus.active,
                is_active=True,
                marketing_opt_in=True,
                reseller_id=reseller_id,
            )
            for i in range(2000)
        ]
    )
    campaign = comms_campaigns.create_campaign(
        db_session,
        CampaignCreate(name="Large preview", subject="Preview", body_text="Preview"),
    )
    assert comms_campaigns.build_recipient_list(db_session, campaign.id).created == 2000
    connection = db_session.connection()
    statements: list[str] = []

    def observe(
        _connection: Connection,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: ExecutionContext | None,
        _executemany: bool,
    ) -> None:
        statements.append(statement)

    event.listen(connection, "before_cursor_execute", observe)
    try:
        single = comms_campaigns.preview_campaign_send(
            db_session, campaign_id=campaign.id, batch_size=1
        )
        single_query_count = len(statements)
        statements.clear()

        started = perf_counter()
        preview = comms_campaigns.preview_campaign_send(
            db_session, campaign_id=campaign.id, batch_size=100
        )
        record_property("send_preview_seconds", perf_counter() - started)
        record_property("send_preview_queries", len(statements))
    finally:
        event.remove(connection, "before_cursor_execute", observe)

    assert (preview.selected, preview.eligible, preview.additional_pending) == (
        100,
        100,
        1900,
    )
    assert single.selected == 1
    # Sender configuration and campaign steps add fixed overhead.
    assert len(statements) == single_query_count
    assert len(statements) <= 20
    recipient_reads = [
        statement.lower()
        for statement in statements
        if "from campaign_recipients" in statement.lower()
    ]
    assert len(recipient_reads) == 2
    assert all(
        "limit" in statement or "count(" in statement for statement in recipient_reads
    )
