"""PON snapshot parity against the migration-owned PostgreSQL schema."""

import re
from collections.abc import Callable

import pytest
from sqlalchemy import literal, select
from sqlalchemy.orm import Session

from app.services.network.pon_snapshot_sql import (
    SnapshotAlias,
    SnapshotKey,
    SnapshotNotes,
)
from app.services.web_network_pon_interfaces import parse_pon_port_notes
from tests import test_web_network_pon_interfaces as scenarios


@pytest.mark.parametrize(
    "scenario",
    [
        scenarios.test_pon_table_pages_rows_without_shrinking_kpis,
        scenarios.test_build_page_data_merges_modeled_and_discovered_interfaces,
        scenarios.test_build_page_data_filters_by_status_and_search,
        scenarios.test_large_pon_fleet_counts_and_kpis_precede_bounded_hydration,
    ],
)
def test_migrated_pon_page(
    scenario: Callable[[Session], None], db_session: Session
) -> None:
    assert db_session.get_bind().dialect.name == "postgresql"
    scenario(db_session)


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "GPON 0/1/8",
        "pon-0/1/8",
        "pon1",
        "not a PON",
        " Body \n [[alias:First]] \n[[alias:Second]]\nEnd",
        "[[alias:Old]]\n[[alias:]]",
    ],
)
def test_native_sql_normalizers_match_existing_display_rules(
    db_session: Session, value: str | None
) -> None:
    assert db_session.get_bind().dialect.name == "postgresql"
    text = str(value or "").strip()
    match = re.search(r"(\d+/\d+/\d+)", text)
    expected_key = (
        match.group(1).lower() if match else re.sub(r"[^a-z0-9]+", "", text.lower())
    )
    result = db_session.execute(
        select(
            SnapshotKey(literal(value)),
            SnapshotAlias(literal(value)),
            SnapshotNotes(literal(value)),
        )
    ).one()
    alias, notes = parse_pon_port_notes(value)
    assert tuple(result) == (expected_key, alias, notes)


def test_large_observed_fleet_on_migrated_schema(db_session: Session) -> None:
    from tests.test_pon_snapshot_fast import assert_large_observed_fleet

    assert db_session.get_bind().dialect.name == "postgresql"
    assert_large_observed_fleet(db=db_session)


def test_early_olt_scope_on_migrated_schema(db_session: Session) -> None:
    from tests.test_pon_snapshot_fast import assert_olt_scope_is_applied_before_matching

    assert db_session.get_bind().dialect.name == "postgresql"
    assert_olt_scope_is_applied_before_matching(db=db_session)
