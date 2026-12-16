"""Fast, explicitly non-authoritative SQLite projection checks."""

import re
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.sql.compiler import TypeCompiler

from app.db import Base
from app.models.network import OLTDevice, OntAssignment, PonPort
from app.models.network_monitoring import (
    DeviceInterface,
    InterfaceStatus,
    NetworkDevice,
)
from app.services.network.pon_snapshot import (
    PON_INTERFACES_LIST,
    PonSnapshotQuery,
    page,
)


@compiles(JSONB, "sqlite")
def _unit_json(element: JSONB, compiler: TypeCompiler, **kwargs: object) -> str:
    return "JSON"


def _key(value: str | None) -> str:
    text = str(value or "").strip()
    match = re.search(r"(\d+/\d+/\d+)", text)
    return match.group(1).lower() if match else re.sub(r"[^a-z0-9]+", "", text.lower())


def _notes(value: str | None) -> tuple[str | None, str | None]:
    alias = None
    lines: list[str] = []
    for line in str(value or "").strip().splitlines():
        text = line.strip()
        if text.startswith("[[alias:") and text.endswith("]]"):
            alias = text[8:-2].strip() or None
        else:
            lines.append(line)
    return alias, "\n".join(lines).strip() or None


@contextmanager
def snapshot_unit_session() -> Iterator[Session]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(
        engine,
        tables=[
            model.__table__
            for model in (
                OLTDevice,
                PonPort,
                OntAssignment,
                NetworkDevice,
                DeviceInterface,
            )
        ],
    )
    with Session(engine) as db:
        connection = db.connection().connection.driver_connection
        connection.create_function("pon_snapshot_key", 1, _key)
        connection.create_function(
            "pon_snapshot_alias", 1, lambda value: _notes(value)[0]
        )
        connection.create_function(
            "pon_snapshot_notes", 1, lambda value: _notes(value)[1]
        )
        yield db
    engine.dispose()


@pytest.fixture
def snapshot_db() -> Iterator[Session]:
    with snapshot_unit_session() as db:
        yield db


def test_modeled_discovered_dedup_and_ip_precedence(snapshot_db: Session) -> None:
    db = snapshot_db
    olt = OLTDevice(name="Fleet", mgmt_ip="192.0.2.80", is_active=True)
    exact = NetworkDevice(name="Exact", mgmt_ip="192.0.2.80", is_active=True)
    fallback = NetworkDevice(name="Fleet", mgmt_ip="192.0.2.81", is_active=True)
    db.add_all([olt, exact, fallback])
    db.flush()
    db.add(
        PonPort(
            olt_id=olt.id, name="0/1/0", is_active=True, notes="Body\n[[alias:Site]]"
        )
    )
    db.add_all(
        [
            DeviceInterface(
                device_id=exact.id, name="GPON 0/1/0", status=InterfaceStatus.up
            ),
            DeviceInterface(
                device_id=exact.id, name="GPON 0/1/1", status=InterfaceStatus.down
            ),
            DeviceInterface(
                device_id=fallback.id, name="GPON 0/1/9", status=InterfaceStatus.up
            ),
        ]
    )
    db.flush()
    result = page(
        db=db,
        query=PonSnapshotQuery(
            list_query=PON_INTERFACES_LIST.build_query(search=None, filters={}),
            olt_id=None,
        ),
    )
    assert [(row.kind, row.name, row.status) for row in result.rows] == [
        ("modeled", "0/1/0", "up"),
        ("discovered", "GPON 0/1/1", "down"),
    ]
    assert result.rows[0].alias == "Site" and result.rows[0].description == "Body"
    assert (
        result.totals.total == 2 and result.totals.up == 1 and result.totals.down == 1
    )


def test_large_cohort_counts_before_page_and_alias_filter(snapshot_db: Session) -> None:
    db = snapshot_db
    olt = OLTDevice(name="Fleet", is_active=True)
    db.add(olt)
    db.flush()
    db.add_all(
        PonPort(
            olt_id=olt.id,
            name=f"0/1/{i:03}",
            is_active=True,
            notes="[[alias:Site]]" if i < 30 else None,
        )
        for i in range(120)
    )
    db.flush()
    result = page(
        db=db,
        query=PonSnapshotQuery(
            list_query=PON_INTERFACES_LIST.build_query(
                search=None, filters={"aliased": "1"}, page=2
            ),
            olt_id=None,
        ),
    )
    assert len(result.rows) == 5 and result.page_meta.total_items == 30
    assert result.totals.total == 120 and result.totals.unknown == 120
    assert result.totals.aliased == 30


def assert_large_observed_fleet(*, db: Session) -> None:
    olt = OLTDevice(
        name="Observed fleet",
        is_active=True,
        config_pack={
            "internet_vlan_id": 203,
            "management_vlan_id": 201,
            "tr069_olt_profile_id": 2,
        },
    )
    monitor = NetworkDevice(name="Observed fleet", is_active=True)
    db.add_all([olt, monitor])
    db.flush()
    db.add_all(
        PonPort(olt_id=olt.id, name=f"0/1/{index:03}", is_active=True)
        for index in range(120)
    )
    db.add_all(
        DeviceInterface(
            device_id=monitor.id, name=f"GPON 0/1/{index:03}", status=InterfaceStatus.up
        )
        for index in range(180)
    )
    db.flush()
    result = page(
        db=db,
        query=PonSnapshotQuery(
            list_query=PON_INTERFACES_LIST.build_query(
                search=None, filters={"status": "up"}, page=6
            ),
            olt_id=olt.id,
        ),
    )
    assert len(result.rows) == 25 and result.page_meta.total_items == 180
    assert result.totals.total == 180 and result.totals.up == 180
    assert all(row.monitoring_seen for row in result.rows)
    assert all(row.kind == "discovered" for row in result.rows)


def test_large_observed_fleet_keeps_modeling_dedup_and_bounded_page(
    snapshot_db: Session,
) -> None:
    assert_large_observed_fleet(db=snapshot_db)


def assert_olt_scope_is_applied_before_matching(*, db: Session) -> None:
    target = OLTDevice(
        name="Scoped target",
        is_active=True,
        config_pack={
            "internet_vlan_id": 203,
            "management_vlan_id": 201,
            "tr069_olt_profile_id": 2,
        },
    )
    other = OLTDevice(
        name="Scoped other",
        is_active=True,
        config_pack={
            "internet_vlan_id": 203,
            "management_vlan_id": 201,
            "tr069_olt_profile_id": 2,
        },
    )
    inactive = OLTDevice(name="Inactive parent", is_active=False)
    db.add_all([target, other, inactive])
    db.flush()
    db.add_all(
        PonPort(olt_id=olt.id, name="0/1/0", is_active=True)
        for olt in (target, other, inactive)
    )
    db.flush()
    statements: list[str] = []

    def capture(
        connection: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        statements.append(statement)

    connection = db.connection()
    event.listen(connection, "before_cursor_execute", capture)
    try:
        result = page(
            db=db,
            query=PonSnapshotQuery(
                list_query=PON_INTERFACES_LIST.build_query(
                    search=None, filters={"olt_id": str(target.id)}
                ),
                olt_id=target.id,
            ),
        )
    finally:
        event.remove(connection, "before_cursor_execute", capture)
    assert result.totals.total == 1 and result.rows[0].olt_id == target.id
    assert "olt_devices.id =" in statements[0]
    assert "device_interfaces.device_id IN" in statements[0]
    orphan = page(
        db=db,
        query=PonSnapshotQuery(
            list_query=PON_INTERFACES_LIST.build_query(
                search=None, filters={"olt_id": str(inactive.id)}
            ),
            olt_id=inactive.id,
        ),
    )
    assert orphan.totals.total == 1 and orphan.rows[0].olt_name == "Unknown OLT"


def test_selected_olt_scope_precedes_matching_and_retains_orphan_ports(
    snapshot_db: Session,
) -> None:
    assert_olt_scope_is_applied_before_matching(db=snapshot_db)
