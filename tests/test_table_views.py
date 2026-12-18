"""Customer table column policy and rendered catalog boundaries."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.templating import Jinja2Templates

from app.services import table_views
from app.services.list_query import PageMeta
from app.services.network.radius_sessions import SubscriptionSessionState
from app.services.settings_hub_catalog import setting_section
from app.services.status_presentation import (
    account_status_presentation,
    customer_connectivity_status_presentation,
    ticket_status_presentation,
)
from app.services.web_customer_lists import build_customer_list_query
from app.services.web_system_settings_hub import (
    SETTINGS_CATEGORIES,
    HubSectionQuery,
    section_specs,
)
from app.web.admin import router as admin_router

ROOT = Path(__file__).resolve().parents[1]


def test_every_customer_column_has_an_explicit_cell_renderer() -> None:
    template = (ROOT / "templates/admin/customers/_table_columns.html").read_text(
        encoding="utf-8"
    )
    rendered = set(re.findall(r"column\.key == '([^']+)'", template))
    assert {column.key for column in table_views.CUSTOMERS.columns} <= rendered


def test_every_support_column_has_an_explicit_cell_and_csv_renderer() -> None:
    template = (ROOT / "templates/admin/support/tickets/_table.html").read_text(
        encoding="utf-8"
    )
    service = (ROOT / "app/services/web_support_tickets.py").read_text(encoding="utf-8")
    rendered = set(re.findall(r"column\.key == '([^']+)'", template))
    assert {column.key for column in table_views.SUPPORT_TICKETS.columns} <= rendered
    assert "def _ticket_csv_value(" in service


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
        link["name"] == "Table Columns" and link["url"] == "/admin/system/table-columns"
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


def test_support_policy_preserves_eight_defaults_and_uses_shared_editor() -> None:
    table = table_views.SUPPORT_TICKETS
    keys = [column.key for column in table.columns]
    assert table_views.module_definition("support") is table
    assert len(keys) == 26
    assert len(set(keys)) == len(keys)
    assert table.default_columns == (
        "number",
        "ticket_type",
        "priority",
        "status",
        "customer",
        "technician",
        "due_at",
        "created_at",
    )
    assert (
        setting_section(domain="support", key="ticket_table_columns").url
        == "/admin/system/table-columns"
    )
    policy = table_views.policy_from_form(
        table,
        column_order=",".join(keys[::-1]),
        enabled_columns=("number", "title", "status", "external_reference"),
        default_columns=("number", "status"),
    )
    assert policy.allowed_columns == (
        "external_reference",
        "status",
        "title",
        "number",
    )
    with pytest.raises(ValueError, match="Required columns"):
        table_views.policy_from_form(
            table,
            column_order=",".join(keys),
            enabled_columns=("number", "status"),
            default_columns=("status",),
        )
    with pytest.raises(ValueError, match="Unsupported"):
        table_views.policy_from_form(
            table,
            column_order=",".join(keys),
            enabled_columns=("number", "description"),
            default_columns=("number",),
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


def test_support_table_omits_admin_disabled_cells() -> None:
    policy = table_views.TablePolicy(
        allowed_columns=("number", "status", "title"),
        default_columns=("number", "status"),
    )
    templates = Jinja2Templates(directory=str(ROOT / "templates"))
    templates.env.filters["app_datetime"] = lambda value, _format, fallback: (
        str(value) if value else fallback
    )
    ticket = SimpleNamespace(
        id="ticket-example",
        number="TKT-123",
        title="Example issue",
        display_status="open",
        external_reference="PRIVATE-REFERENCE",
    )
    query = SimpleNamespace(
        sort_by="created_at",
        sort_dir="desc",
        per_page=25,
        definition=SimpleNamespace(per_page_options=(10, 25, 50, 100)),
        url=lambda path, **_values: path,
    )
    html = templates.env.get_template("admin/support/tickets/_table.html").render(
        tickets=[ticket],
        list_query=query,
        page_meta=SimpleNamespace(
            start_item=1,
            end_item=1,
            total_items=1,
            page=1,
            total_pages=1,
            has_previous=False,
            has_next=False,
            navigation=(1,),
        ),
        support_ticket_bulk_action_contract={"selection_enabled": True},
        table_key=table_views.SUPPORT_TICKET_TABLE_KEY,
        table_scope="system_user:test",
        table_policy=policy,
        table_required_columns=["number"],
        table_columns=table_views.ordered_columns(table_views.SUPPORT_TICKETS, policy),
        picker_columns=[
            {"key": column.key, "label": column.label}
            for column in table_views.ordered_columns(
                table_views.SUPPORT_TICKETS, policy
            )
        ],
        status_presentations={"open": ticket_status_presentation("open")},
        subscriber_lookup={},
        staff_lookup={},
        service_team_lookup={},
        sla_states={},
    )
    assert html.count('data-column-key="') == 2 * len(policy.allowed_columns)
    assert 'data-table-picker="admin-support-tickets"' in html
    assert 'data-table-export-cookie="ticket_columns"' in html
    assert 'data-column-key="external_reference"' not in html
    assert "PRIVATE-REFERENCE" not in html
    assert 'aria-label="Select all tickets on this page"' in html
