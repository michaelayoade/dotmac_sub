"""Fast unit proofs for the bounded, mixed-source user directory."""

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.db import Base
from app.models.auth import MFAMethod, UserCredential
from app.models.rbac import Role, SystemUserRole
from app.models.subscriber import Subscriber, UserType
from app.models.system_user import SystemUser
from app.services import system_user_directory as owner
from app.services.domain_errors import DomainError

pytest_plugins = ("tests.test_pon_snapshot_fast",)


@pytest.fixture
def directory_db() -> Iterator[Session]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(
        engine,
        tables=[
            model.__table__
            for model in (
                SystemUser,
                Subscriber,
                UserCredential,
                MFAMethod,
                Role,
                SystemUserRole,
            )
        ],
    )
    with Session(engine) as db:
        yield db
    engine.dispose()


def assert_directory_page_contract(
    *, db: Session, reseller_id: UUID | None = None
) -> None:
    now = datetime(2026, 12, 16, tzinfo=UTC)
    staff = [
        SystemUser(
            first_name="Mixed",
            last_name=f"Person-{i:03}",
            email=f"mixed-{i}@example.test",
            is_active=True,
            created_at=now,
            updated_at=now,
        )
        for i in range(60)
    ]
    sellers = [
        Subscriber(
            first_name="Mixed",
            last_name=f"Person-{i + 60:03}",
            email=f"reseller-{i}@example.test",
            is_active=True,
            user_type=UserType.reseller,
            reseller_id=reseller_id,
            created_at=now,
            updated_at=now,
        )
        for i in range(30)
    ]
    db.add_all([*staff, *sellers])
    db.flush()
    for i, row in enumerate(staff):
        db.add(
            UserCredential(
                system_user_id=row.id,
                username=f"staff-{row.id}",
                password_hash="unit-hash",
                is_active=True,
                must_change_password=i % 2 == 0,
                last_login_at=now + timedelta(seconds=i),
            )
        )
    for row in sellers:
        db.add(
            UserCredential(
                subscriber_id=row.id,
                username=f"seller-{row.id}",
                password_hash="unit-hash",
                is_active=True,
                must_change_password=False,
                last_login_at=now,
            )
        )
    db.add(
        MFAMethod(
            system_user_id=staff[30].id,
            method_type="totp",
            enabled=True,
            is_active=True,
        )
    )
    role = Role(name="Directory-test-role", is_active=True)
    db.add(role)
    db.flush()
    db.add(SystemUserRole(system_user_id=staff[30].id, role_id=role.id))
    db.flush()
    expected_ids = [row.id for row in [*staff, *sellers]]
    db.expunge_all()
    loaded: list[object] = []
    statements: list[str] = []

    def capture_object(session: Session, instance: object) -> None:
        loaded.append(instance)

    def capture_sql(
        connection: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        statements.append(statement)

    connection = db.connection()
    event.listen(db, "loaded_as_persistent", capture_object)
    event.listen(connection, "before_cursor_execute", capture_sql)
    try:
        result = owner.page(
            db=db,
            query=owner.build_query(
                search="Mixed",
                role=None,
                status=None,
                filter_payload=None,
                sort="last_name",
                direction="asc",
                offset=25,
                limit=25,
            ),
        )
    finally:
        event.remove(db, "loaded_as_persistent", capture_object)
        event.remove(connection, "before_cursor_execute", capture_sql)
    assert [row.id for row in result.rows] == expected_ids[25:50]
    assert result.page_meta.total_items == 90 and len(result.rows) == 25
    assert (
        len([row for row in loaded if isinstance(row, (SystemUser, Subscriber))]) == 25
    )
    assert not any(isinstance(row, (UserCredential, MFAMethod)) for row in loaded)
    assert len(statements) == 6
    assert "LIMIT" in statements[1] and "OFFSET" in statements[1]
    # Authentication facts are projected only after identities have been paged;
    # secrets never enter the selected credential scalar columns.
    assert "password_hash" not in statements[3]
    assert (
        result.rows[5].mfa_enabled
        and result.rows[5].roles[0].name == "Directory-test-role"
    )
    filtered = owner.page(
        db=db,
        query=owner.build_query(
            search="Mixed",
            role=None,
            status="active",
            filter_payload=json.dumps([["User", "user_type", "=", "reseller"]]),
            sort="email",
            direction="desc",
            offset=0,
            limit=25,
        ),
    )
    assert filtered.page_meta.total_items == 30 and all(
        row.source == "reseller" for row in filtered.rows
    )
    assert all(not row.roles for row in filtered.rows)
    negative_role = owner.page(
        db=db,
        query=owner.build_query(
            search="Mixed",
            role=None,
            status=None,
            filter_payload=json.dumps([["User", "role_id", "!=", str(role.id)]]),
            sort="last_name",
            direction="asc",
            offset=0,
            limit=500,
        ),
    )
    assert negative_role.page_meta.total_items == 89
    assert len(negative_role.rows) == 89
    # Active staff may also be pending; reseller status gives pending precedence.
    pending = owner.page(
        db=db,
        query=owner.build_query(
            search="Mixed",
            role=None,
            status="pending",
            filter_payload=None,
            sort="last_name",
            direction="asc",
            offset=0,
            limit=25,
        ),
    )
    assert pending.page_meta.total_items == 30


def test_mixed_directory_filters_page_before_authentication_enrichment(
    directory_db: Session,
) -> None:
    assert_directory_page_contract(db=directory_db)


def test_reseller_nullable_and_literal_filter_parity(directory_db: Session) -> None:
    db = directory_db
    db.add_all(
        [
            Subscriber(
                first_name="Literal",
                last_name="Percent",
                email="literal-1@example.test",
                user_type=UserType.reseller,
                display_name="100%_value",
            ),
            Subscriber(
                first_name="Other",
                last_name="Person",
                email="literal-2@example.test",
                user_type=UserType.reseller,
                display_name=None,
            ),
        ]
    )
    db.flush()
    result = owner.page(
        db=db,
        query=owner.build_query(
            search=None,
            role=None,
            status=None,
            filter_payload=json.dumps([["User", "display_name", "like", "%_"]]),
            sort=None,
            direction=None,
            offset=0,
            limit=25,
        ),
    )
    assert result.page_meta.total_items == 1 and result.rows[0].first_name == "Literal"
    result = owner.page(
        db=db,
        query=owner.build_query(
            search=None,
            role=None,
            status=None,
            filter_payload=json.dumps([["User", "display_name", "!=", "100%_value"]]),
            sort=None,
            direction=None,
            offset=0,
            limit=25,
        ),
    )
    assert result.page_meta.total_items == 1 and result.rows[0].display_name is None


def test_invalid_advanced_payload_fails_closed_without_reading(
    directory_db: Session,
) -> None:
    with pytest.raises(DomainError):
        owner.build_query(
            search=None,
            role=None,
            status=None,
            filter_payload=json.dumps([["User", "email", "=", {"bad": "shape"}]]),
            sort=None,
            direction=None,
            offset=0,
            limit=25,
        )


def test_canonical_pages_clamp_while_legacy_offset_windows_remain_exact(
    directory_db: Session,
) -> None:
    db = directory_db
    db.add_all(
        SystemUser(
            first_name="Window",
            last_name=f"User-{index:03}",
            email=f"window-{index}@example.test",
        )
        for index in range(31)
    )
    db.flush()
    query = owner.build_query(
        search="Window",
        role=None,
        status=None,
        filter_payload=None,
        sort=None,
        direction=None,
        offset=5000,
        limit=25,
        canonical_paging=True,
    )
    canonical = owner.page(db=db, query=query)
    assert canonical.page_meta.page == 2 and canonical.list_query.page == 2
    assert canonical.offset == 25 and len(canonical.rows) == 6
    legacy = owner.page(
        db=db,
        query=owner.build_query(
            search="Window",
            role=None,
            status=None,
            filter_payload=None,
            sort=None,
            direction=None,
            offset=1,
            limit=7,
        ),
    )
    assert len(legacy.rows) == 7 and legacy.rows[0].last_name == "User-001"
    assert legacy.offset == 1 and legacy.page_meta.start_item == 2
