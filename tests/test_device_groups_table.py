"""Device group paging keeps whole-inventory counts and per-row member totals."""

from uuid import uuid4

from app.models.network import DeviceGroup, DeviceGroupMember
from app.services.network.device_groups import (
    DEVICE_GROUPS_LIST,
    read_device_groups_page,
)


def test_device_group_page_and_literal_search(db_session):
    groups = [DeviceGroup(name=f"Group {index:02d}") for index in range(26)]
    groups.append(DeviceGroup(name="Literal % group"))
    groups.append(DeviceGroup(name="Archived group", is_active=False))
    db_session.add_all(groups)
    db_session.flush()
    db_session.add(
        DeviceGroupMember(
            group_id=groups[25].id,
            device_type="ont",
            device_id=uuid4(),
        )
    )
    db_session.flush()

    second = read_device_groups_page(
        db_session,
        list_query=DEVICE_GROUPS_LIST.build_query(search=None, filters={}, page=2),
    )
    assert second.total_groups == 27
    assert second.total_members == 1
    assert second.page_meta.total_items == 27
    assert [row["group"].name for row in second.rows] == [
        "Group 25",
        "Literal % group",
    ]
    assert second.rows[0]["ont_count"] == 1

    literal = read_device_groups_page(
        db_session,
        list_query=DEVICE_GROUPS_LIST.build_query(search="%", filters={}),
    )
    assert [row["group"].name for row in literal.rows] == ["Literal % group"]
