"""Provisioning ledger page-data projection tests."""

from uuid import uuid4

import pytest

from app.models.provisioning import ProvisioningTask, ServiceOrder, TaskStatus
from app.services import web_network_provisioning_ledger as prov_ledger

_FACETS = ["orders", "runs", "tasks", "appointments"]


@pytest.mark.parametrize("facet", _FACETS)
def test_provisioning_ledger_data_shape_per_facet(db_session, facet):
    data = prov_ledger.provisioning_ledger_data(db_session, facet)
    assert data["facet"] == facet
    assert data["facet_label"]
    assert [f["key"] for f in data["facets"]] == _FACETS
    assert isinstance(data["columns"], list) and data["columns"]
    assert data["rows"] == []
    assert data["row_count"] == 0


def test_provisioning_ledger_data_defaults_unknown_facet_to_orders(db_session):
    assert (
        prov_ledger.provisioning_ledger_data(db_session, "bogus")["facet"] == "orders"
    )


def test_provisioning_ledger_data_default_facet_is_orders(db_session):
    assert prov_ledger.provisioning_ledger_data(db_session)["facet"] == "orders"


def test_provisioning_tasks_search_and_page_before_projection(db_session, subscriber):
    marker = uuid4().hex[:8]
    order = ServiceOrder(subscriber_id=subscriber.id)
    db_session.add(order)
    db_session.flush()
    db_session.add_all(
        ProvisioningTask(service_order_id=order.id, name=f"{marker}-task-{index:03}")
        for index in range(27)
    )
    db_session.add(
        ProvisioningTask(
            service_order_id=order.id,
            name=f"{marker}-completed",
            status=TaskStatus.completed,
        )
    )
    db_session.commit()

    query = prov_ledger.PROVISIONING_LEDGER_LIST.build_query(
        search=marker,
        filters={"facet": "tasks", "status": "pending"},
        page=2,
        per_page=25,
    )
    data = prov_ledger.provisioning_ledger_data(db_session, list_query=query)

    assert data["row_count"] == 27
    assert data["page_meta"].page == 2
    assert len(data["rows"]) == 2
    assert all(marker in row["name"] for row in data["rows"])
