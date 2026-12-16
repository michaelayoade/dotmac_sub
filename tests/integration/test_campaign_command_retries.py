"""Run the shared campaign retry scenarios on the migrated PostgreSQL schema."""

from collections.abc import Callable

import pytest
from sqlalchemy.orm import Session

from tests import test_campaign_parity as parity
from tests import test_communication_eligibility as eligibility


@pytest.mark.parametrize(
    "scenario",
    [
        parity.test_staff_send_replays_the_original_result,
        parity.test_staff_schedule_replays_the_original_result,
        eligibility.test_campaign_suppression_commands_audit_the_canonical_actor,
    ],
    ids=["send", "schedule", "remove"],
)
def test_campaign_command_replays_on_migrated_postgres(
    db_session: Session, scenario: Callable[[Session], None]
) -> None:
    assert db_session.get_bind().dialect.name == "postgresql"
    scenario(db_session)
