from sqlite3 import Connection
from typing import cast

import pytest
from fastapi import HTTPException
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.models.network import OLTDevice, PonPort
from app.models.network_monitoring import (
    DeviceInterface,
    InterfaceStatus,
    NetworkDevice,
)
from app.services.web_network_pon_interfaces import (
    PON_INTERFACES_LIST,
    build_page_data,
    parse_pon_port_notes,
    save_alias,
)
from app.web.admin import router as admin_router
from app.web.admin.network_pon_interfaces import pon_interfaces_list


@pytest.fixture(autouse=True)
def _snapshot_sqlite_functions(db_session: Session) -> None:
    """SQLite is a fast unit oracle only; PostgreSQL uses native SQL renderers."""
    if db_session.get_bind().dialect.name != "sqlite":
        return
    import re

    connection = cast(Connection, db_session.connection().connection.driver_connection)

    def key(value: str | None) -> str:
        text = str(value or "").strip()
        match = re.search(r"(\d+/\d+/\d+)", text)
        return (
            match.group(1).lower() if match else re.sub(r"[^a-z0-9]+", "", text.lower())
        )

    connection.create_function("pon_snapshot_key", 1, key)
    connection.create_function(
        "pon_snapshot_alias", 1, lambda value: parse_pon_port_notes(value)[0]
    )
    connection.create_function(
        "pon_snapshot_notes", 1, lambda value: parse_pon_port_notes(value)[1]
    )


def test_admin_pon_list_uses_the_canonical_mounted_route():
    matches = [
        route
        for route in admin_router.routes
        if route.path == "/admin/network/pon-interfaces"
        and "GET" in (route.methods or set())
    ]
    assert len(matches) == 1
    assert matches[0].endpoint is pon_interfaces_list


def test_pon_table_pages_rows_without_shrinking_kpis(db_session):
    olt = OLTDevice(
        config_pack={
            "internet_vlan_id": 203,
            "management_vlan_id": 201,
            "tr069_olt_profile_id": 2,
        },
        name="OLT-Page",
        mgmt_ip="198.51.100.13",
        is_active=True,
    )
    db_session.add(olt)
    db_session.flush()
    db_session.add_all(
        PonPort(olt_id=olt.id, name=f"0/9/{index:02}", is_active=True)
        for index in range(27)
    )
    db_session.flush()
    query = PON_INTERFACES_LIST.build_query(
        search="0/9/",
        filters={"olt_id": str(olt.id)},
        page=2,
    )
    page = build_page_data(db_session, list_query=query)
    assert page["page_meta"].total_items == 27
    assert page["pon_kpis"]["total"].value.value == 27
    assert [row["name"] for row in page["rows"]] == ["0/9/25", "0/9/26"]


def test_build_page_data_merges_modeled_and_discovered_interfaces(db_session):
    olt = OLTDevice(
        config_pack={
            "internet_vlan_id": 203,
            "management_vlan_id": 201,
            "tr069_olt_profile_id": 2,
        },
        name="OLT-A",
        mgmt_ip="198.51.100.10",
        is_active=True,
    )
    db_session.add(olt)
    db_session.flush()

    modeled = PonPort(
        olt_id=olt.id,
        name="0/1/0",
        notes="Primary splitter\n[[alias:Main Street]]",
        is_active=True,
    )
    db_session.add(modeled)

    monitor = NetworkDevice(name="OLT-A", mgmt_ip="198.51.100.10", is_active=True)
    db_session.add(monitor)
    db_session.flush()

    db_session.add_all(
        [
            DeviceInterface(
                device_id=monitor.id,
                name="gpon 0/1/0",
                status=InterfaceStatus.up,
                description="Frame A",
            ),
            DeviceInterface(
                device_id=monitor.id,
                name="gpon 0/1/1",
                status=InterfaceStatus.down,
                description="Frame B",
            ),
        ]
    )
    db_session.commit()

    page = build_page_data(db_session)

    assert page["stats"]["total"] == 2
    assert page["stats"]["up"] == 1
    assert page["stats"]["down"] == 1
    assert page["stats"]["aliased"] == 1

    rows = page["rows"]
    assert rows[0]["alias"] == "Main Street"
    assert rows[0]["kind"] == "modeled"
    assert rows[1]["kind"] == "discovered"
    assert rows[1]["name"] == "gpon 0/1/1"


def test_build_page_data_filters_by_status_and_search(db_session):
    olt = OLTDevice(
        config_pack={
            "internet_vlan_id": 203,
            "management_vlan_id": 201,
            "tr069_olt_profile_id": 2,
        },
        name="OLT-B",
        mgmt_ip="198.51.100.11",
        is_active=True,
    )
    db_session.add(olt)
    db_session.flush()

    db_session.add_all(
        [
            PonPort(
                olt_id=olt.id, name="0/2/0", notes="[[alias:Alpha]]", is_active=True
            ),
            PonPort(
                olt_id=olt.id, name="0/2/1", notes="[[alias:Beta]]", is_active=True
            ),
        ]
    )
    monitor = NetworkDevice(name="OLT-B", mgmt_ip="198.51.100.11", is_active=True)
    db_session.add(monitor)
    db_session.flush()
    db_session.add_all(
        [
            DeviceInterface(
                device_id=monitor.id, name="gpon 0/2/0", status=InterfaceStatus.up
            ),
            DeviceInterface(
                device_id=monitor.id, name="gpon 0/2/1", status=InterfaceStatus.down
            ),
        ]
    )
    db_session.commit()

    filtered = build_page_data(db_session, status="down", search="beta")

    assert filtered["stats"]["total"] == 1
    assert filtered["rows"][0]["alias"] == "Beta"
    assert filtered["rows"][0]["status"] == "down"


def test_save_alias_updates_existing_pon_port(db_session):
    olt = OLTDevice(
        config_pack={
            "internet_vlan_id": 203,
            "management_vlan_id": 201,
            "tr069_olt_profile_id": 2,
        },
        name="OLT-C",
        mgmt_ip="198.51.100.12",
        is_active=True,
    )
    db_session.add(olt)
    db_session.flush()
    port = PonPort(olt_id=olt.id, name="0/3/0", is_active=True)
    db_session.add(port)
    db_session.commit()

    saved = save_alias(
        db_session,
        olt_id=str(olt.id),
        interface_name="0/3/0",
        alias="Campus Block",
        pon_port_id=str(port.id),
    )

    assert saved.id == port.id
    alias, cleaned = parse_pon_port_notes(saved.notes)
    assert alias == "Campus Block"
    assert cleaned is None


def test_save_alias_rejects_unmodeled_discovered_interface(db_session):
    olt = OLTDevice(
        config_pack={
            "internet_vlan_id": 203,
            "management_vlan_id": 201,
            "tr069_olt_profile_id": 2,
        },
        name="OLT-D",
        mgmt_ip="198.51.100.13",
        is_active=True,
    )
    db_session.add(olt)
    db_session.commit()

    with pytest.raises(HTTPException) as exc_info:
        save_alias(
            db_session,
            olt_id=str(olt.id),
            interface_name="gpon 0/4/0",
            alias="Warehouse",
            pon_port_id=None,
        )

    assert exc_info.value.status_code == 409
    assert "not modeled as an active port" in exc_info.value.detail
    assert db_session.query(PonPort).count() == 0


def test_save_alias_rejects_pon_port_from_other_olt(db_session):
    olt_a = OLTDevice(
        config_pack={
            "internet_vlan_id": 203,
            "management_vlan_id": 201,
            "tr069_olt_profile_id": 2,
        },
        name="OLT-E",
        mgmt_ip="198.51.100.14",
        is_active=True,
    )
    olt_b = OLTDevice(
        config_pack={
            "internet_vlan_id": 203,
            "management_vlan_id": 201,
            "tr069_olt_profile_id": 2,
        },
        name="OLT-F",
        mgmt_ip="198.51.100.15",
        is_active=True,
    )
    db_session.add_all([olt_a, olt_b])
    db_session.flush()
    foreign_port = PonPort(olt_id=olt_b.id, name="0/5/0", is_active=True)
    db_session.add(foreign_port)
    db_session.commit()

    with pytest.raises(HTTPException) as exc_info:
        save_alias(
            db_session,
            olt_id=str(olt_a.id),
            interface_name="0/5/0",
            alias="Wrong OLT",
            pon_port_id=str(foreign_port.id),
        )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "PON port does not belong to the selected OLT"


def test_save_alias_does_not_reactivate_inactive_matching_port(db_session):
    olt = OLTDevice(
        config_pack={
            "internet_vlan_id": 203,
            "management_vlan_id": 201,
            "tr069_olt_profile_id": 2,
        },
        name="OLT-G",
        mgmt_ip="198.51.100.16",
        is_active=True,
    )
    db_session.add(olt)
    db_session.flush()
    inactive = PonPort(olt_id=olt.id, name="0/6/0", is_active=False)
    db_session.add(inactive)
    db_session.commit()

    with pytest.raises(HTTPException) as exc_info:
        save_alias(
            db_session,
            olt_id=str(olt.id),
            interface_name="0/6/0",
            alias="Fresh Alias",
            pon_port_id=None,
        )

    db_session.refresh(inactive)
    assert exc_info.value.status_code == 409
    assert inactive.is_active is False
    assert inactive.notes is None


def test_save_alias_rejects_explicit_inactive_pon_port(db_session):
    olt = OLTDevice(
        config_pack={
            "internet_vlan_id": 203,
            "management_vlan_id": 201,
            "tr069_olt_profile_id": 2,
        },
        name="OLT-H",
        mgmt_ip="198.51.100.17",
        is_active=True,
    )
    db_session.add(olt)
    db_session.flush()
    inactive = PonPort(olt_id=olt.id, name="0/7/0", is_active=False)
    db_session.add(inactive)
    db_session.commit()

    with pytest.raises(HTTPException) as exc_info:
        save_alias(
            db_session,
            olt_id=str(olt.id),
            interface_name="0/7/0",
            alias="Inactive Alias",
            pon_port_id=str(inactive.id),
        )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "PON port is inactive"


def test_save_alias_rejects_mismatched_explicit_pon_port(db_session):
    olt = OLTDevice(
        config_pack={
            "internet_vlan_id": 203,
            "management_vlan_id": 201,
            "tr069_olt_profile_id": 2,
        },
        name="OLT-I",
        mgmt_ip="198.51.100.18",
        is_active=True,
    )
    db_session.add(olt)
    db_session.flush()
    port = PonPort(olt_id=olt.id, name="0/8/0", is_active=True)
    db_session.add(port)
    db_session.commit()

    with pytest.raises(HTTPException) as exc_info:
        save_alias(
            db_session,
            olt_id=str(olt.id),
            interface_name="0/8/1",
            alias="Wrong Interface",
            pon_port_id=str(port.id),
        )

    assert exc_info.value.status_code == 400
    assert (
        exc_info.value.detail == "PON port does not match the submitted interface name"
    )


def test_large_pon_fleet_counts_and_kpis_precede_bounded_hydration(
    db_session: Session,
) -> None:
    olt = OLTDevice(
        config_pack={
            "internet_vlan_id": 203,
            "management_vlan_id": 201,
            "tr069_olt_profile_id": 2,
        },
        name="Large PON fleet",
        mgmt_ip="192.0.2.80",
        is_active=True,
    )
    db_session.add(olt)
    db_session.flush()
    db_session.add_all(
        PonPort(
            olt_id=olt.id,
            name=f"0/1/{index:03}",
            is_active=True,
            notes="[[alias:Tagged]]" if index < 30 else None,
        )
        for index in range(120)
    )
    db_session.flush()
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

    connection = db_session.connection()
    event.listen(connection, "before_cursor_execute", capture)
    try:
        result = build_page_data(
            db_session,
            list_query=PON_INTERFACES_LIST.build_query(
                search=None, filters={"olt_id": str(olt.id), "aliased": "1"}, page=2
            ),
        )
    finally:
        event.remove(connection, "before_cursor_execute", capture)
    assert len(result["rows"]) == 5
    assert result["page_meta"].total_items == 30
    assert result["stats"] == {
        "total": 120,
        "up": 0,
        "down": 0,
        "unknown": 120,
        "aliased": 30,
    }
    assert len(statements) == 4
    assert "LIMIT" in statements[2] and "OFFSET" in statements[2]
