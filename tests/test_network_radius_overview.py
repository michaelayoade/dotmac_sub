from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from app.models.catalog import RadiusProfile
from app.models.radius import RadiusClient, RadiusServer
from app.models.radius_active_session import RadiusActiveSession
from app.models.radius_error import RadiusAuthError, RadiusAuthErrorType
from app.services import web_network_radius


def test_active_sessions_search_and_page_filtered_rows(db_session):
    marker = uuid4().hex[:8]
    db_session.add_all(
        RadiusActiveSession(
            username=f"{marker}-user-{index:03}",
            acct_session_id=f"{marker}-session-{index:03}",
            session_start=datetime.now(UTC),
        )
        for index in range(27)
    )
    db_session.flush()
    query = web_network_radius.ACTIVE_SESSIONS_LIST.build_query(
        search=marker, filters={}, page=2
    )
    result = web_network_radius.active_sessions_page_data(db_session, list_query=query)
    assert result["page_meta"].total_items == 27
    assert result["total_online"] == 27
    assert len(result["sessions"]) == 2


def test_auth_errors_count_matches_selected_type_before_paging(db_session):
    marker = uuid4().hex[:8]
    db_session.add_all(
        RadiusAuthError(
            username=f"{marker}-user-{index:03}",
            error_type=RadiusAuthErrorType.reject,
        )
        for index in range(27)
    )
    db_session.add(
        RadiusAuthError(
            username=f"{marker}-other", error_type=RadiusAuthErrorType.timeout
        )
    )
    db_session.flush()
    query = web_network_radius.AUTH_ERRORS_LIST.build_query(
        search=marker, filters={"error_type": "reject"}, page=2
    )
    result = web_network_radius.radius_auth_errors_page_data(
        db_session, list_query=query
    )
    assert result["page_meta"].total_items == 27
    assert result["total"] == 27
    assert len(result["errors"]) == 2


def test_radius_overview_paginates_clients_and_profiles_independently(db_session):
    server = RadiusServer(
        name="Primary",
        host="192.0.2.10",
        auth_port=1812,
        acct_port=1813,
        is_active=True,
    )
    db_session.add(server)
    db_session.flush()

    db_session.add_all(
        RadiusClient(
            server_id=server.id,
            client_ip=f"192.0.2.{index:03d}",
            shared_secret_hash=f"hash-{index}",
            is_active=True,
        )
        for index in range(12)
    )
    db_session.add_all(
        RadiusProfile(name=f"Profile {index:03d}", is_active=True)
        for index in range(12)
    )
    db_session.commit()

    query = web_network_radius.RadiusOverviewQuery.from_pages(
        clients_page=2,
        profiles_page=1,
    )
    page = web_network_radius.radius_page_data(db=db_session, query=query)

    assert page.clients.page_meta.page == 2
    assert page.clients.page_meta.total_items == 12
    assert page.clients.page_meta.total_pages == 2
    assert len(page.clients.items) == 2
    assert page.profiles.page_meta.page == 1
    assert page.profiles.page_meta.total_items == 12
    assert page.profiles.page_meta.total_pages == 2
    assert len(page.profiles.items) == 10


def test_radius_overview_template_preserves_independent_pages_and_activity_order():
    template = Path("templates/admin/network/radius/index.html").read_text(
        encoding="utf-8"
    )

    assert 'id="nas-clients"' in template
    assert 'id="authentication-profiles"' in template
    assert "clients_page_meta" in template
    assert "profiles_page_meta" in template
    assert "'clients_page', 'profiles_page'" in template
    assert "'profiles_page', 'clients_page'" in template
    assert template.index("Recent Activity") > template.index(
        "Recent Authentication Sessions"
    )
    assert template.index("Recent Activity") > template.index(
        "Recent Authentication Errors"
    )
