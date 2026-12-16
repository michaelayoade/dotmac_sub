"""OLT fleet and canonical status parity on the real migrated PostgreSQL schema."""

import pytest
from sqlalchemy.orm import Session

from tests.test_olt_fleet_page import assert_fleet_page, assert_status_parity


@pytest.mark.parametrize("warm_stale", [False, True])
def test_migrated_status_parity(db_session: Session, warm_stale: bool) -> None:
    assert db_session.get_bind().dialect.name == "postgresql"
    assert_status_parity(db=db_session, warm_stale=warm_stale)


def test_migrated_fleet_page(db_session: Session) -> None:
    assert db_session.get_bind().dialect.name == "postgresql"
    assert_fleet_page(db=db_session)
