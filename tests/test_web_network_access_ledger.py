"""Access / RADIUS / FUP ledger page-data projection tests."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.models.radius_active_session import RadiusActiveSession
from app.services import web_network_access_ledger as access_ledger


@pytest.mark.parametrize("facet", ["sessions", "fup"])
def test_access_ledger_data_shape_per_facet(db_session, facet):
    data = access_ledger.access_ledger_data(db_session, facet)
    assert data["facet"] == facet
    assert data["facet_label"]
    assert [f["key"] for f in data["facets"]] == ["sessions", "fup"]
    assert isinstance(data["columns"], list) and data["columns"]
    assert data["rows"] == []
    assert data["row_count"] == 0
    # live counts come from the canonical read owner
    assert data["summary"] == {"sessions": 0, "customers": 0}


def test_access_ledger_data_defaults_unknown_facet_to_sessions(db_session):
    data = access_ledger.access_ledger_data(db_session, "bogus")
    assert data["facet"] == "sessions"


def test_access_ledger_data_default_facet_is_sessions(db_session):
    assert access_ledger.access_ledger_data(db_session)["facet"] == "sessions"


def test_access_ledger_sessions_search_and_page_before_rendering(db_session):
    marker = uuid4().hex[:8]
    db_session.add_all(
        RadiusActiveSession(
            username=f"{marker}-user-{index:03}",
            acct_session_id=f"{marker}-session-{index:03}",
            session_start=datetime.now(UTC),
        )
        for index in range(27)
    )
    db_session.commit()

    query = access_ledger.ACCESS_LEDGER_LIST.build_query(
        search=marker,
        filters={"facet": "sessions"},
        page=2,
        per_page=25,
    )
    data = access_ledger.access_ledger_data(db_session, list_query=query)

    assert data["row_count"] == 27
    assert data["page_meta"].page == 2
    assert len(data["rows"]) == 2
    assert [row["username"] for row in data["rows"]] == [
        f"{marker}-user-025",
        f"{marker}-user-026",
    ]
