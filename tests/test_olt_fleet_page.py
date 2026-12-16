"""Bounded fleet selection and parity with the canonical OLT status resolver."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from itertools import product

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.network import OLTDevice, PollStatus, PonPort
from app.models.network_monitoring import NetworkDevice
from app.services.device_operational_status import derive_olt_operational_status
from app.services.device_operational_status_sql import (
    OltStatusQuery,
    olt_status_expressions,
)
from app.services.network.olt_fleet_page import (
    OLTS_LIST,
    OltFleetQuery,
    page,
    unmatched_promotions,
)
from tests.test_pon_snapshot_fast import snapshot_unit_session


@pytest.fixture
def fleet_db() -> Iterator[Session]:
    with snapshot_unit_session() as db:
        yield db


@pytest.mark.parametrize("warm_stale", [False, True])
def test_sql_status_matches_canonical_freshness_and_attention(
    fleet_db: Session, warm_stale: bool
) -> None:
    assert_status_parity(db=fleet_db, warm_stale=warm_stale)


def assert_status_parity(*, db: Session, warm_stale: bool) -> None:
    now = datetime(2026, 12, 16, 12, tzinfo=UTC)
    pairs: list[tuple[OLTDevice, NetworkDevice]] = []
    for index, (ping, age, poll, live, active) in enumerate(
        product(
            (None, False, True),
            (None, 10, 4000),
            (None, PollStatus.success, PollStatus.failed),
            ("up", "down", "problem", "unknown"),
            (False, True),
        )
    ):
        name = f"Status-{index:04}"
        olt = OLTDevice(
            config_pack={
                "internet_vlan_id": 203,
                "management_vlan_id": 201,
                "tr069_olt_profile_id": 2,
            },
            name=name,
            is_active=True,
            last_ping_ok=ping,
            last_ping_at=now - timedelta(seconds=age) if age is not None else None,
            last_poll_at=now - timedelta(seconds=age) if age is not None else None,
            last_poll_status=poll,
        )
        node = NetworkDevice(
            name=name,
            is_active=active,
            live_status=live,
            last_ping_at=now - timedelta(seconds=age) if age is not None else None,
        )
        db.add_all([olt, node])
        pairs.append((olt, node))
    db.flush()
    expressions = olt_status_expressions(
        query=OltStatusQuery(now=now, warm_stale=warm_stale)
    )
    actual = {
        row.id: (row.status, row.reason, row.attention)
        for row in db.execute(
            select(
                OLTDevice.id,
                expressions.status.label("status"),
                expressions.reason.label("reason"),
                expressions.attention.label("attention"),
            ).join(NetworkDevice, NetworkDevice.name == OLTDevice.name)
        )
    }
    for olt, node in pairs:
        expected = derive_olt_operational_status(
            olt, linked_device=node, warm_stale=warm_stale, now=now
        )
        assert actual[olt.id] == (
            expected.status,
            expected.reason,
            expected.alarming or expected.impaired,
        )


def assert_fleet_page(*, db: Session) -> None:
    now = datetime(2026, 12, 16, 12, tzinfo=UTC)
    olts = [
        OLTDevice(
            config_pack={
                "internet_vlan_id": 203,
                "management_vlan_id": 201,
                "tr069_olt_profile_id": 2,
            },
            name=f"Fleet-{index:03}",
            is_active=True,
            last_ping_ok=index % 2 == 0,
            last_ping_at=now,
        )
        for index in range(60)
    ]
    db.add_all(olts)
    db.flush()
    db.add_all(PonPort(olt_id=olt.id, name="0/1/0", is_active=True) for olt in olts)
    inactive = OLTDevice(
        config_pack={
            "internet_vlan_id": 203,
            "management_vlan_id": 201,
            "tr069_olt_profile_id": 2,
        },
        name="Promoted OLT",
        is_active=False,
    )
    matched = NetworkDevice(name="Promoted OLT", is_active=True)
    pending = NetworkDevice(name="Unmapped OLT", is_active=True)
    db.add_all([inactive, matched, pending])
    db.flush()
    result = page(
        db=db,
        query=OltFleetQuery(
            list_query=OLTS_LIST.build_query(
                search="Fleet", filters={"status": "working"}, page=2
            ),
            observed_at=now,
            warm_stale=False,
        ),
    )
    assert len(result.identities) == 5 and result.page_meta.total_items == 30
    assert result.totals.fleet_total == 61 and result.totals.working == 30
    assert result.totals.attention == 30 and result.totals.total_pon_ports == 60
    assert result.totals.active == 30
    assert len(result.attention) == 6
    assert unmatched_promotions(db=db) == (pending.id,)


def test_fleet_filter_page_totals_and_promoted_identities(fleet_db: Session) -> None:
    assert_fleet_page(db=fleet_db)
