"""Fast, non-authoritative OpenVPN owner contracts (SQLite is not migration evidence)."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

from app.db import Base
from app.models.domain_settings import DomainSetting
from app.models.openvpn import OpenVPNAllocationLock, OpenVPNClient
from app.models.system_user import SystemUser
from app.services import openvpn_clients as owner
from app.services.audit_adapter import AuditRecord
from app.services.domain_errors import DomainError
from app.services.openvpn_contracts import (
    OPENVPN_CLIENTS_LIST,
    CreateOpenVPNClient,
    OpenVPNClientsQuery,
)
from app.services.owner_commands import CommandContext


@pytest.fixture
def client_db() -> Iterator[Session]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(
        engine,
        tables=[
            OpenVPNClient.__table__,
            OpenVPNAllocationLock.__table__,
            SystemUser.__table__,
            DomainSetting.__table__,
        ],
    )
    with Session(engine) as db:
        yield db
    engine.dispose()


def seed(db: Session, count: int = 60) -> None:
    db.add_all(
        OpenVPNClient(
            id=UUID(int=i + 1),
            name=f"Client {i:03}",
            client_ip=f"10.8.0.{i + 10}",
            is_connected=i % 2 == 0,
            created_at="2026-12-16T12:00:00+00:00",
            rx_bytes=i,
            tx_bytes=i + 1,
            config_content="private configuration",
        )
        for i in range(count)
    )
    db.commit()


def test_page_filters_and_counts_before_limit_with_global_totals(
    client_db: Session,
) -> None:
    seed(client_db)
    query = OPENVPN_CLIENTS_LIST.build_query(
        search="client",
        filters={"status": "connected"},
        sort_by="name",
        sort_dir="asc",
        page=2,
        per_page=25,
    )
    result = owner.page(db=client_db, query=OpenVPNClientsQuery(list_query=query))
    assert result.page_meta.total_items == 30
    assert len(result.rows) == 5
    assert result.rows[0].name == "Client 050"
    assert (result.totals.total, result.totals.connected) == (60, 30)
    assert not hasattr(result.rows[0], "config_content")


def test_search_is_literal_and_page_is_clamped(client_db: Session) -> None:
    seed(client_db, 2)
    client_db.add(OpenVPNClient(name="Literal%_client", is_connected=False))
    client_db.commit()
    result = owner.page(
        db=client_db,
        query=OpenVPNClientsQuery(
            list_query=OPENVPN_CLIENTS_LIST.build_query(
                search="%_", filters={}, page=999
            )
        ),
    )
    assert result.page_meta.total_items == 1 and result.page_meta.page == 1
    assert result.rows[0].name == "Literal%_client"


def test_page_never_selects_configuration_or_legacy_payload(client_db: Session) -> None:
    seed(client_db)
    statements: list[str] = []

    def capture(
        connection: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        statements.append(statement.lower())

    event.listen(client_db.get_bind(), "before_cursor_execute", capture)
    try:
        result = owner.page(
            db=client_db,
            query=OpenVPNClientsQuery(
                list_query=OPENVPN_CLIENTS_LIST.build_query(search=None, filters={})
            ),
        )
    finally:
        event.remove(client_db.get_bind(), "before_cursor_execute", capture)
    assert len(result.rows) == 25
    assert all(
        "config_content" not in sql
        and "legacy_payload" not in sql
        and "domain_settings" not in sql
        for sql in statements
    )
    assert len(statements) == 3
    assert sum("limit" in sql and "offset" in sql for sql in statements) == 1


def test_unknown_status_fails_closed(client_db: Session) -> None:
    with pytest.raises(DomainError, match="Unsupported OpenVPN status"):
        owner.page(
            db=client_db,
            query=OpenVPNClientsQuery(
                list_query=OPENVPN_CLIENTS_LIST.build_query(
                    search=None, filters={"status": "unknown"}
                )
            ),
        )


def test_admission_replay_and_changed_inputs(
    client_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    actor = uuid4()
    client_db.add(
        SystemUser(
            id=actor,
            first_name="Test",
            last_name="Operator",
            email=f"{actor}@example.test",
        )
    )
    client_db.add(OpenVPNAllocationLock(id=1, migrated_at=datetime.now(UTC)))
    client_db.commit()
    calls: list[str] = []

    def audit(db: Session, record: AuditRecord) -> None:
        assert (
            record.actor.actor_id == str(actor)
            and record.actor.label == "Test Operator"
        )
        calls.append("audit")

    def output(
        db: Session, envelope, payload: dict[str, str], *, context: CommandContext
    ) -> UUID:
        assert set(payload) == {"client_id"}
        calls.append("event")
        return uuid4()

    monkeypatch.setattr(owner.audit_adapter, "stage", audit)
    monkeypatch.setattr(owner, "stage_owner_output", output)
    monkeypatch.setattr(
        owner,
        "_generate_openvpn_key_material",
        lambda name: ("test-key", "test-certificate"),
    )
    request = uuid4()
    command = CreateOpenVPNClient(
        context=CommandContext(
            command_id=request,
            correlation_id=request,
            actor=str(actor),
            scope="network:vpn:write",
            reason="Unit test admission",
            idempotency_key=str(request),
        ),
        principal_id=actor,
        name="Test client",
    )
    first = owner.create(db=client_db, command=command)
    second = owner.create(db=client_db, command=command)
    assert first == second and first.client_id == request
    assert calls == ["audit", "event"]
    with pytest.raises(DomainError, match="changed inputs"):
        owner.create(db=client_db, command=replace(command, name="Changed"))
    assert client_db.scalar(select(OpenVPNClient.name)) == "Test client"


def test_health_scan_uses_keyset_batches_without_private_fields(
    client_db: Session,
) -> None:
    seed(client_db, 450)
    result = tuple(owner.disconnected(db=client_db, before=datetime.now(UTC)))
    assert len(result) == 225
    assert all(not row.is_connected for row in result)
