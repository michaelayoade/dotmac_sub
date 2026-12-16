import json
import uuid
from html import unescape

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.models.auth import UserCredential
from app.models.rbac import Role, SystemUserRole
from app.models.subscriber import Subscriber, UserType
from app.models.system_user import SystemUser
from app.services.dynamic_filters import (
    FilterValidationError,
    build_filter_expression,
    parse_filter_payload,
)
from app.services.list_query import PageMeta
from app.services.system_user_directory import build_query as directory_query
from app.services.web_system_users import USER_DOCTYPE, USER_FILTER_SPECS, list_users
from app.web.admin.system import templates


def _system_user(
    first_name: str, last_name: str, email: str, *, is_active: bool = True
) -> SystemUser:
    return SystemUser(
        first_name=first_name,
        last_name=last_name,
        email=email,
        is_active=is_active,
        user_type=UserType.system_user,
    )


def test_dynamic_filter_parser_supports_and_or_groups():
    payload = {
        "and": [["User", "email", "like", "@example.com"]],
        "or": [["User", "status", "=", "active"], ["User", "status", "=", "pending"]],
    }

    query = parse_filter_payload(payload, default_doctype="User")

    assert len(query.and_filters) == 1
    assert len(query.or_filters) == 2


def test_dynamic_filter_builder_rejects_unknown_field():
    query = parse_filter_payload(
        [["User", "definitely_not_a_field", "=", "x"]],
        default_doctype="User",
    )

    with pytest.raises(FilterValidationError):
        build_filter_expression(query, doctype="User", field_specs=USER_FILTER_SPECS)


def test_users_list_applies_dynamic_status_and_role_filters(db_session):
    admin_role = Role(name=f"Admin-{uuid.uuid4().hex}", is_active=True)
    db_session.add(admin_role)

    pending_user = _system_user(
        "Pending", "User", f"pending-{uuid.uuid4().hex}@example.com"
    )
    active_user = _system_user(
        "Active", "User", f"active-{uuid.uuid4().hex}@example.com"
    )
    db_session.add_all([pending_user, active_user])
    db_session.flush()

    db_session.add(
        UserCredential(
            system_user_id=active_user.id,
            username=f"active-{uuid.uuid4().hex}",
            password_hash="hash",
            is_active=True,
            must_change_password=False,
        )
    )
    db_session.add(
        SystemUserRole(system_user_id=pending_user.id, role_id=admin_role.id)
    )
    db_session.commit()

    payload = json.dumps(
        {
            "and": [[USER_DOCTYPE, "status", "=", "pending"]],
            "or": [[USER_DOCTYPE, "role_id", "=", str(admin_role.id)]],
        }
    )

    users, total = list_users(
        db_session,
        search=None,
        role_id=None,
        status=None,
        filters=payload,
        order_by="last_name",
        order_dir="asc",
        offset=0,
        limit=25,
    )

    assert total == 1
    assert len(users) == 1
    assert users[0]["email"] == pending_user.email


def test_users_list_rejects_invalid_dynamic_field(db_session):
    with pytest.raises(HTTPException) as exc:
        list_users(
            db_session,
            search=None,
            role_id=None,
            status=None,
            filters=json.dumps([[USER_DOCTYPE, "bad_field", "=", "x"]]),
            order_by="last_name",
            order_dir="asc",
            offset=0,
            limit=25,
        )

    assert exc.value.status_code == 400


def test_users_list_includes_reseller_users(db_session):
    reseller_user = Subscriber(
        first_name="Mimi",
        last_name="David",
        email=f"reseller-{uuid.uuid4().hex}@example.com",
        user_type=UserType.reseller,
        is_active=True,
    )
    db_session.add(reseller_user)
    db_session.flush()
    db_session.add(
        UserCredential(
            subscriber_id=reseller_user.id,
            username=f"reseller-{uuid.uuid4().hex}",
            password_hash="hash",
            is_active=True,
            must_change_password=False,
        )
    )
    db_session.commit()

    users, total = list_users(
        db_session,
        search="Mimi",
        role_id=None,
        status=None,
        filters=None,
        order_by="last_name",
        order_dir="asc",
        offset=0,
        limit=25,
    )

    assert total == 1
    assert len(users) == 1
    assert users[0]["source_type"] == "reseller"
    assert users[0]["user_type"] == UserType.reseller.value
    assert users[0]["is_bulk_actionable"] is False


def test_users_list_pages_do_not_repeat_users_with_the_same_name(db_session):
    marker = uuid.uuid4().hex
    users = [
        _system_user("Same", "Name", f"page-{marker}-{index:02d}@example.com")
        for index in range(27)
    ]
    db_session.add_all(users)
    db_session.commit()

    page_one, first_total = list_users(
        db_session,
        search=marker,
        role_id=None,
        status=None,
        filters=None,
        order_by="last_name",
        order_dir="asc",
        offset=0,
        limit=25,
    )
    page_two, second_total = list_users(
        db_session,
        search=marker,
        role_id=None,
        status=None,
        filters=None,
        order_by="last_name",
        order_dir="asc",
        offset=25,
        limit=25,
    )

    assert first_total == second_total == 27
    assert len(page_one) == 25
    assert len(page_two) == 2
    assert {row["id"] for row in page_one}.isdisjoint({row["id"] for row in page_two})


def test_users_table_page_links_preserve_filters_and_page_size():
    request = Request(
        {
            "type": "http",
            "scheme": "https",
            "server": ("selfcare.example.test", 443),
            "headers": [],
            "path": "/admin/system/users",
            "query_string": b"search=Alex&status=active&offset=25&limit=25",
        }
    )
    query = directory_query(
        search="Alex",
        role=None,
        status="active",
        filter_payload=None,
        sort="last_name",
        direction="asc",
        offset=25,
        limit=25,
    ).list_query
    markup = unescape(
        templates.get_template("admin/system/users/_table_content.html").render(
            request=request,
            users=[],
            list_query=query,
            page_meta=PageMeta.from_query(query, 55),
            total=55,
            offset=25,
            limit=25,
            search="Alex",
            role=None,
            status="active",
            filters=None,
            order_by="last_name",
            order_dir="asc",
        )
    )

    assert "Showing 26 to 50 of 55 users" in markup
    assert "Page 2 of 3" in markup
    assert (
        "search=Alex&status=active&sort=last_name&dir=asc&page=1&per_page=25" in markup
    )
    assert (
        "search=Alex&status=active&sort=last_name&dir=asc&page=3&per_page=25" in markup
    )
    assert 'hx-push-url="true"' in markup
