"""Customer table column policy and rendered catalog boundaries."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.templating import Jinja2Templates

from app.services import table_views
from app.web.admin import router as admin_router
from app.services.list_query import PageMeta
from app.services.network.radius_sessions import SubscriptionSessionState
from app.services.settings_hub_catalog import setting_section
from app.services.status_presentation import (
    account_status_presentation,
    customer_connectivity_status_presentation,
)
from app.services.web_customer_lists import build_customer_list_query
from app.services.web_system_settings_hub import (
    SETTINGS_CATEGORIES,
    HubSectionQuery,
    section_specs,
)

ROOT = Path(__file__).resolve().parents[1]


def test_every_customer_column_has_an_explicit_cell_renderer() -> None:
    template = (ROOT / "templates/admin/customers/_table_columns.html").read_text(
        encoding="utf-8"
    )
    rendered = set(re.findall(r"column\.key == '([^']+)'", template))
    assert {column.key for column in table_views.CUSTOMERS.columns} <= rendered


def test_shared_settings_routes_are_registered() -> None:
    routes = {
        (route.path, method)
        for route in admin_router.routes
        for method in (route.methods or ())
    }
    assert ("/admin/system/table-columns", "GET") in routes
    assert ("/admin/system/table-columns/{module_key}", "GET") in routes
    assert ("/admin/system/table-columns/{module_key}", "POST") in routes
    system_links = next(
        category["links"]
        for category in SETTINGS_CATEGORIES
        if category["id"] == "system"
    )
    assert any(
        link["name"] == "Table Columns"
        and link["url"] == "/admin/system/table-columns"
        for link in system_links
    )


def test_admin_policy_only_accepts_supported_fields_and_ordered_defaults() -> None:
    table = table_views.CUSTOMERS
    assert table_views.module_definition("customers") is table
    with pytest.raises(ValueError, match="Unknown table module"):
        table_views.module_definition("arbitrary")

    keys = [column.key for column in table.columns]
    assert len(keys) >= 20
    assert len(keys) == len(set(keys))
    assert table.default_columns == (
        "customer",
        "account",
        "billing_classification",
        "nas_location",
        "region",
        "billing_status",
    )

    generic_subscriber_specs = section_specs(
        query=HubSectionQuery(section_id="subscriber")
    )
    assert all(spec.key != table.setting_key for spec in generic_subscriber_specs)
    assert not section_specs(query=HubSectionQuery(section_id="table-columns"))
    assert (
        setting_section(domain="subscriber", key=table.setting_key).url
        == "/admin/system/table-columns"
    )

    policy = table_views.policy_from_form(
        table,
        column_order=",".join(keys[::-1]),
        enabled_columns=("customer", "email", "phone"),
        default_columns=("customer", "phone"),
    )
    assert policy.allowed_columns == ("phone", "email", "customer")
    assert policy.default_columns == ("phone", "customer")

    with pytest.raises(ValueError, match="Unsupported"):
        table_views.policy_from_form(
            table,
            column_order=",".join(keys),
            enabled_columns=("customer", "password_hash"),
            default_columns=("customer",),
        )
    with pytest.raises(ValueError, match="supported fields"):
        table_views.policy_from_form(
            table,
            column_order=",".join(keys),
            enabled_columns=("customer",),
            default_columns=("customer", "phone"),
        )


def test_customer_table_renders_only_admin_approved_fields() -> None:
    policy = table_views.TablePolicy(
        allowed_columns=("customer", "billing_status", "account", "region"),
        default_columns=("customer", "billing_status", "account"),
    )
    query = build_customer_list_query(
        search=None, status=None, customer_type=None, nas_id=None, pop_site_id=None
    )
    templates = Jinja2Templates(directory=str(ROOT / "templates"))
    templates.env.filters["local_datetime"] = lambda value: str(value)
    customer = {
        "id": "customer-example",
        "type": "person",
        "name": "Example Customer",
        "name_presentation": SimpleNamespace(
            display_text="Example Customer",
            full_text="Example Customer",
            is_truncated=False,
        ),
        "is_business": False,
        "account_label": "ACCOUNT-1",
        "email": "private@example.test",
        "phone": "private-phone",
        "status_presentation": account_status_presentation("active"),
        "connectivity": SimpleNamespace(
            presentation=customer_connectivity_status_presentation(
                SubscriptionSessionState.connected
            )
        ),
        "chargeability_label": "Billable",
        "chargeability_detail": "Billable",
        "chargeability_badge_classes": "",
        "regions": [],
        "created_at": datetime.now(UTC),
    }
    html = templates.env.get_template("admin/customers/_table.html").render(
        customers=[customer],
        list_query=query,
        page_meta=PageMeta.from_query(query, total_items=1),
        search=None,
        table_key=table_views.CUSTOMER_TABLE_KEY,
        table_scope="system_user:test",
        table_policy=policy,
        table_required_columns=["customer"],
        table_columns=table_views.ordered_columns(table_views.CUSTOMERS, policy),
        picker_columns=[
            {"key": column.key, "label": column.label}
            for column in table_views.ordered_columns(table_views.CUSTOMERS, policy)
        ],
    )

    assert html.count('data-column-key="') == 2 * len(policy.allowed_columns)
    assert 'data-column-key="billing_status"' in html
    assert 'data-column-key="phone"' not in html
    assert 'data-table-mobile-echo="billing_status"' in html
    assert 'data-table-mobile-echo="nas_location"' not in html
    assert "private-phone" not in html
    assert "private@example.test" not in html
