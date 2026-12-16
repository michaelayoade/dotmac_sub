"""Pure rendering proof for shared users controls and source-qualified actions."""

from datetime import UTC, datetime
from html import unescape
from uuid import uuid4

from app.models.subscriber import UserType
from app.services.list_query import PageMeta
from app.services.system_user_directory import (
    UserDirectoryPage,
    UserDirectoryRow,
    build_query,
)
from app.services.web_system_users import _directory_views
from tests.test_list_macros import _environment


def test_user_panel_uses_shared_pager_without_exposing_reseller_bulk_actions() -> None:
    now = datetime(2026, 12, 16, tzinfo=UTC)
    staff_id, seller_id, reseller_id, role_id = uuid4(), uuid4(), uuid4(), uuid4()
    state = build_query(
        search="Mixed",
        role=str(role_id),
        status="active",
        filter_payload=None,
        sort="last_name",
        direction="asc",
        offset=25,
        limit=25,
    ).list_query
    rows = tuple(
        UserDirectoryRow(
            id=identifier,
            source=source,
            name="Mixed User",
            first_name="Mixed",
            last_name="User",
            display_name=None,
            email=f"{identifier}@example.test",
            user_type=UserType.system_user
            if source == "system_user"
            else UserType.reseller,
            is_active=True,
            is_pending=False,
            mfa_enabled=False,
            last_login=None,
            created_at=now,
            updated_at=now,
            roles=(),
            reseller_id=reseller_id if source == "reseller" else None,
        )
        for identifier, source in ((staff_id, "system_user"), (seller_id, "reseller"))
    )
    meta = PageMeta.from_query(state, 55)
    page = UserDirectoryPage(rows=rows, list_query=state, page_meta=meta, offset=25)
    environment = _environment()

    def format_login(value: datetime | None, pattern: str, default: str) -> str:
        return value.strftime(pattern) if value is not None else default

    environment.filters["app_datetime"] = format_login
    html = unescape(
        environment.get_template("admin/system/users/_table_content.html").render(
            users=_directory_views(page),
            list_query=state,
            page_meta=meta,
            total=55,
            offset=25,
            limit=25,
        )
    )
    assert 'data-dmui-table="sub-admin-system-users-table-content-1"' in html
    assert 'hx-swap="outerHTML"' in html and 'hx-push-url="true"' in html
    assert "Page 2 of 3" in html and "Showing 26 to 50 of 55 users" in html
    assert f'data-bulk-id="{staff_id}"' in html
    assert f'data-bulk-id="{seller_id}"' not in html
    assert f"/admin/resellers/{reseller_id}" in html
    assert (
        f"search=Mixed&role={role_id}&status=active&sort=last_name&dir=asc&page=3&per_page=25"
        in html
    )
