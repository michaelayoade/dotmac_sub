from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.api.search import nas_router
from app.api.search import router as customer_search_router
from app.main import _CORE_ROUTER_SPECS
from app.models.catalog import NasDevice, NasDeviceStatus
from app.models.customer_region import CustomerRegion
from app.services import customer_regions, typeahead
from app.services.auth_dependencies import permission_requirement
from app.services.customer_regions import (
    UNASSIGNED_REGION_FILTER,
    CustomerRegionError,
    SaveCustomerRegionCommand,
    _validate_region_input,
    customer_region_assignment_cte,
    customer_region_filter_clause,
    resolve_regions,
    save_region,
)
from app.services.owner_commands import CommandContext


def _region(name: str, *nas_ids, active: bool = True):
    return SimpleNamespace(
        id=uuid4(),
        name=name,
        color="#0ea5e9",
        is_active=active,
        nas_devices=[SimpleNamespace(id=nas_id) for nas_id in nas_ids],
    )


def test_customer_can_belong_to_two_regions_through_two_nas_devices():
    north_nas, south_nas = uuid4(), uuid4()
    north = _region("North", north_nas)
    south = _region("South", south_nas)
    disabled = _region("Disabled", north_nas, active=False)

    assignments = resolve_regions(
        [south, disabled, north], nas_device_ids=frozenset({north_nas, south_nas})
    )

    assert [item.name for item in assignments] == ["North", "South"]
    assert resolve_regions([north, south], nas_device_ids=frozenset()) == ()


def test_one_region_can_contain_multiple_nas_devices():
    first, second = uuid4(), uuid4()
    region = _region("Central", first, second)

    assert [
        item.name
        for item in resolve_regions([region], nas_device_ids=frozenset({second}))
    ] == ["Central"]


def test_region_validation_requires_name_and_hex_color_only():
    assert _validate_region_input(name="  North  ", color="#ABCDEF") == (
        "North",
        "#abcdef",
    )
    with pytest.raises(CustomerRegionError):
        _validate_region_input(name="  ", color="#abcdef")


def test_assignment_query_keeps_both_regions_and_marks_only_unmapped_customer_unassigned():
    engine = create_engine("sqlite:///:memory:")
    customer, unmapped, north, south, first_nas, second_nas = [
        uuid4().hex for _ in range(6)
    ]
    with engine.begin() as connection:
        for definition in (
            "CREATE TABLE subscribers (id char(32))",
            "CREATE TABLE subscriptions (subscriber_id char(32), provisioning_nas_device_id char(32))",
            "CREATE TABLE customer_regions (id char(32), name varchar, color varchar, is_active boolean)",
            "CREATE TABLE customer_region_nas_devices (region_id char(32), nas_device_id char(32))",
        ):
            connection.execute(text(definition))
        for subscriber_id in (customer, unmapped):
            connection.execute(
                text("INSERT INTO subscribers VALUES (:id)"), {"id": subscriber_id}
            )
        for nas_id in (first_nas, second_nas):
            connection.execute(
                text("INSERT INTO subscriptions VALUES (:id, :nas)"),
                {"id": customer, "nas": nas_id},
            )
        for region_id, name, nas_id in (
            (north, "North", first_nas),
            (south, "South", second_nas),
        ):
            connection.execute(
                text("INSERT INTO customer_regions VALUES (:id, :name, '#abcdef', 1)"),
                {"id": region_id, "name": name},
            )
            connection.execute(
                text("INSERT INTO customer_region_nas_devices VALUES (:id, :nas)"),
                {"id": region_id, "nas": nas_id},
            )
    with Session(engine) as session:
        relation = customer_region_assignment_cte()
        rows = session.execute(
            select(
                relation.c.region_name, relation.c.region_count, relation.c.region_id
            )
        ).all()
    assert {(row.region_name, row.region_count) for row in rows if row.region_id} == {
        ("North", 2),
        ("South", 2),
    }
    assert [
        (row.region_name, row.region_count) for row in rows if row.region_id is None
    ] == [(None, 1)]


def test_region_assignment_sql_uses_subscription_nas_without_spatial_predicates():
    sql = str(customer_region_assignment_cte())
    assert "provisioning_nas_device_id" in sql
    assert "customer_region_nas_devices" in sql
    assert "ST_DWithin" not in sql
    assert "radius_meters" not in sql


def test_unassigned_customer_filter_uses_the_canonical_assignment_relation():
    assert customer_region_filter_clause(UNASSIGNED_REGION_FILTER) is not None


def test_region_save_adds_and_removes_nas_links(db_session, monkeypatch):
    first = NasDevice(
        name=f"First {uuid4().hex}", status=NasDeviceStatus.active, is_active=True
    )
    second = NasDevice(
        name=f"Second {uuid4().hex}", status=NasDeviceStatus.active, is_active=True
    )
    db_session.add_all([first, second])
    db_session.flush()
    monkeypatch.setattr(
        customer_regions,
        "execute_owner_command",
        lambda _db, *, operation, **_kwargs: operation(),
    )
    monkeypatch.setattr(customer_regions, "emit_event", lambda *_args, **_kwargs: None)

    def command(region_id, nas_ids):
        command_id = uuid4()
        return SaveCustomerRegionCommand(
            context=CommandContext(
                command_id=command_id,
                correlation_id=command_id,
                actor="staff:test",
                scope="gis:area:write",
                reason="Test NAS membership",
                idempotency_key=f"region-test:{command_id}",
            ),
            region_id=region_id,
            name=f"Test region {first.id}",
            color="#0ea5e9",
            nas_device_ids=nas_ids,
            notes=None,
            is_active=True,
        )

    outcome = save_region(db_session, command(None, (first.id, second.id)))
    region = db_session.get(CustomerRegion, outcome.region_id)
    assert {device.id for device in region.nas_devices} == {first.id, second.id}

    save_region(db_session, command(outcome.region_id, (second.id,)))
    db_session.expire_all()
    assert {device.id for device in region.nas_devices} == {second.id}

    save_region(db_session, command(outcome.region_id, ()))
    db_session.expire_all()
    assert region.nas_devices == []


def test_region_editor_adds_and_removes_nas_with_existing_typeahead():
    template = Path("templates/admin/customer_regions/index.html").read_text(
        encoding="utf-8"
    )
    assert '<form method="post" action="/admin/customer-regions"' in template
    assert (
        'data-typeahead-url="/api/v1/search/nas-devices?include_inactive=true"'
        in template
    )
    assert 'name="nas_device_ids"' in template
    assert "typeahead:selected" in template
    assert "data-remove-nas" in template
    assert 'name="radius_meters"' not in template
    assert 'name="latitude"' not in template


def test_region_picker_can_add_inactive_nas_devices(db_session):
    inactive = NasDevice(
        name=f"Inactive region NAS {uuid4().hex}",
        status=NasDeviceStatus.decommissioned,
        is_active=False,
    )
    db_session.add(inactive)
    db_session.flush()

    assert (
        typeahead.nas_devices(
            db_session, query=typeahead.NasDeviceSearchQuery(inactive.name, 20)
        )
        == ()
    )
    assert [
        item.id
        for item in typeahead.nas_devices(
            db_session,
            query=typeahead.NasDeviceSearchQuery(
                inactive.name, 20, include_inactive=True
            ),
        )
    ] == [inactive.id]


def test_nas_picker_permission_matches_region_and_pop_editors():
    assert ("app.api.search", "nas_router", "api", "user") in _CORE_ROUTER_SPECS
    assert all(
        route.path != "/search/nas-devices" for route in customer_search_router.routes
    )
    route = next(
        route for route in nas_router.routes if route.path == "/search/nas-devices"
    )
    requirement = permission_requirement(route.dependencies[0].dependency)
    assert requirement is not None
    assert {"customer:read", "gis:area:write", "network:pop:write"} <= set(
        requirement.read_any_of
    )
