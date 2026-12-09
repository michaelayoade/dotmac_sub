"""Permission catalog filters and pagination operate on the complete catalog."""

from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models.rbac import Permission
from app.services import web_system_roles


@pytest.fixture
def db_session() -> Iterator[Session]:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Permission.__table__.create(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def test_permission_search_filters_before_paging_and_counts_inactive(
    db_session: Session,
) -> None:
    for index in range(17):
        db_session.add(
            Permission(
                key=f"pagingtest:item{index:02}",
                description="Find this catalog entry",
                is_active=index != 16,
            )
        )
    db_session.add(Permission(key="other:unrelated", description="Other catalog"))
    db_session.commit()

    definition = web_system_roles.PERMISSIONS_LIST
    first_query = definition.build_query(
        search="Find this catalog entry", filters={"domain": "pagingtest"}, page=1
    )
    first = web_system_roles.get_permissions_page_data(db_session, query=first_query)
    assert len(first.permissions) == 15
    assert first.page_meta.total_items == 17
    assert first.page_meta.total_pages == 2
    assert first.permissions[0].key == "pagingtest:item00"
    assert first.permissions[-1].key == "pagingtest:item14"
    assert "pagingtest" in first.domains

    second = web_system_roles.get_permissions_page_data(
        db_session, query=first_query.with_page(2)
    )
    assert [permission.key for permission in second.permissions] == [
        "pagingtest:item15",
        "pagingtest:item16",
    ]
    assert second.list_query.search == first.list_query.search
    assert second.list_query.filter_value("domain") == "pagingtest"
    assert second.list_query.url("/admin/system/permissions").startswith(
        "/admin/system/permissions?search=Find+this+catalog+entry&domain=pagingtest"
    )
    stale = web_system_roles.get_permissions_page_data(
        db_session, query=first_query.with_page(99)
    )
    assert stale.page_meta.page == 2
    assert stale.list_query.page == 2


def test_permission_search_treats_wildcards_as_literal(db_session: Session) -> None:
    db_session.add(
        Permission(key="pagingtest:100-percent", description="100% complete")
    )
    db_session.add(Permission(key="pagingtest:other", description="1000 complete"))
    db_session.commit()

    query = web_system_roles.PERMISSIONS_LIST.build_query(
        search="100%", filters={"domain": "pagingtest"}
    )
    page = web_system_roles.get_permissions_page_data(db_session, query=query)
    assert [permission.key for permission in page.permissions] == [
        "pagingtest:100-percent"
    ]
