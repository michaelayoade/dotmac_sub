"""Run the shared campaign retry scenarios on the migrated PostgreSQL schema."""

from collections.abc import Callable
from time import perf_counter
from uuid import uuid4

import pytest
from sqlalchemy import event
from sqlalchemy.engine import Connection, ExecutionContext
from sqlalchemy.orm import Session

from app.models.subscriber import Subscriber, SubscriberStatus
from app.schemas.campaigns import CampaignCreate
from app.services import comms_campaigns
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
