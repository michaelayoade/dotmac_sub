"""Authoritative OpenVPN preservation/rehearsal tests against the real Alembic chain."""

import json
import os
import subprocess
import sys
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from uuid import uuid4

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from alembic import command
from app.models.audit import AuditEvent
from app.models.event_store import EventStore
from app.models.openvpn import OpenVPNClient
from app.models.system_user import SystemUser
from app.services import openvpn_clients as owner
from app.services.openvpn_contracts import (
    OPENVPN_CLIENTS_LIST,
    CreateOpenVPNClient,
    OpenVPNClientConfiguration,
    OpenVPNClientsQuery,
)
from app.services.owner_commands import CommandContext
from scripts.ci import template_database

PREDECESSOR = "720_tr069_cpe_server_link_serial_page_index"
HEAD = "721_openvpn_client_store"


@pytest.fixture(scope="module")
def historical_openvpn_template(template_base_url: URL) -> Iterator[URL]:
    """Immutable old source avoids the moving metadata in the fresh baseline."""
    repository = Path(__file__).resolve().parents[2]
    source = "e995ed4aaaa5dc56958d2c72e8be97d5416b56b3"
    environment = dict(os.environ)
    environment["TABLE_GAP_TEST_BASE"] = template_base_url.render_as_string(
        hide_password=False
    )
    with TemporaryDirectory(prefix="openvpn-predecessor-") as directory:
        root = Path(directory)
        archive = subprocess.run(
            ["git", "archive", "--format=tar", source],
            cwd=repository,
            check=True,
            capture_output=True,
            timeout=30,
        )
        subprocess.run(
            ["tar", "-xf", "-", "-C", str(root)],
            input=archive.stdout,
            check=True,
            timeout=30,
        )
        environment["PYTHONPATH"] = str(root)
        migration = subprocess.run(
            [
                sys.executable,
                "-c",
                "import os; from sqlalchemy.engine import make_url; "
                "from scripts.ci.template_database import create_template; "
                "target=create_template(make_url(os.environ['TABLE_GAP_TEST_BASE']), "
                "'720_tr069_cpe_server_link_serial_page_index'); "
                "print('OPENVPN_TEMPLATE=' + target.database)",
            ],
            cwd=root,
            env=environment,
            capture_output=True,
            text=True,
            timeout=300,
        )
        assert migration.returncode == 0, (
            "Immutable OpenVPN predecessor rehearsal failed"
        )
        name = next(
            line.removeprefix("OPENVPN_TEMPLATE=")
            for line in migration.stdout.splitlines()
            if line.startswith("OPENVPN_TEMPLATE=")
        )
    try:
        yield template_base_url.set(database=name)
    finally:
        template_database.drop_database(template_base_url, name)


@pytest.fixture
def openvpn_predecessor_database(
    template_base_url: URL,
    historical_openvpn_template: URL,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[URL]:
    from app import config as app_config

    target = template_database.clone_from_template(
        template_base_url, historical_openvpn_template
    )
    monkeypatch.setattr(
        app_config,
        "settings",
        replace(
            app_config.settings,
            database_url=target.render_as_string(hide_password=False),
            migration_database_url=target.render_as_string(hide_password=False),
        ),
    )
    try:
        yield target
    finally:
        assert target.database is not None
        template_database.drop_database(template_base_url, target.database)


def test_predecessor_backfill_preserves_clients_payloads_and_freezes_json(
    openvpn_predecessor_database: URL,
) -> None:
    target = openvpn_predecessor_database
    engine = create_engine(target)
    identifier = uuid4()
    client_id = uuid4()
    clients = [
        {
            "id": str(client_id),
            "name": "Existing client",
            "client_ip": "10.8.0.10",
            "is_connected": True,
            "rx_bytes": 42,
            "tx_bytes": 99,
            "created_at": "2026-01-02T10:00:00+00:00",
            "config_content": "test configuration",
            "additional_evidence": {"keep": True},
        },
        {"name": "Legacy client without ID", "client_ip": "10.8.0.11"},
    ]
    try:
        with engine.begin() as connection:
            connection.execute(
                text("""
                INSERT INTO domain_settings
                  (id,domain,key,value_type,value_json,is_secret,is_active,created_at,updated_at)
                VALUES (:id,'network','openvpn_clients','json',CAST(:payload AS json),false,true,now(),now())
            """),
                {"id": identifier, "payload": json.dumps(clients)},
            )
        command.upgrade(Config("alembic.ini"), HEAD)
        with engine.connect() as connection:
            rows = (
                connection.execute(
                    text("SELECT * FROM openvpn_clients ORDER BY legacy_ordinal")
                )
                .mappings()
                .all()
            )
            assert len(rows) == 2
            assert rows[0]["id"] == client_id
            assert rows[0]["legacy_payload"] == clients[0]
            assert rows[1]["legacy_payload"] == clients[1]
            assert rows[0]["rx_bytes"] == 42 and rows[0]["is_connected"] is True
            assert rows[0]["config_content"] == "test configuration"
            assert (
                connection.scalar(
                    text("SELECT value_json FROM domain_settings WHERE id=:id"),
                    {"id": identifier},
                )
                == clients
            )
        with pytest.raises(DBAPIError, match="legacy JSON is frozen"):
            with engine.begin() as connection:
                connection.execute(
                    text("UPDATE domain_settings SET value_json='[]' WHERE id=:id"),
                    {"id": identifier},
                )
        command.downgrade(Config("alembic.ini"), PREDECESSOR)
        with engine.connect() as connection:
            assert (
                connection.scalar(
                    text("SELECT value_json FROM domain_settings WHERE id=:id"),
                    {"id": identifier},
                )
                == clients
            )
    finally:
        engine.dispose()


def test_malformed_backfill_rolls_back_without_changing_source(
    openvpn_predecessor_database: URL,
) -> None:
    target = openvpn_predecessor_database
    engine = create_engine(target)
    identifier = uuid4()
    try:
        with engine.begin() as connection:
            connection.execute(
                text("""
                INSERT INTO domain_settings
                  (id,domain,key,value_type,value_text,is_secret,is_active,created_at,updated_at)
                VALUES (:id,'network','openvpn_clients','json','not valid JSON',false,true,now(),now())
            """),
                {"id": identifier},
            )
        with pytest.raises(DBAPIError):
            command.upgrade(Config("alembic.ini"), HEAD)
        with engine.connect() as connection:
            assert (
                connection.scalar(
                    text("SELECT value_text FROM domain_settings WHERE id=:id"),
                    {"id": identifier},
                )
                == "not valid JSON"
            )
            assert (
                connection.scalar(text("SELECT to_regclass('public.openvpn_clients')"))
                is None
            )
    finally:
        engine.dispose()


def test_downgrade_refuses_clients_admitted_after_cutover(
    cloned_database: Callable[[str], URL],
) -> None:
    target = cloned_database("heads")
    engine = create_engine(target)
    identifier = uuid4()
    try:
        with engine.begin() as connection:
            connection.execute(
                text("""
                INSERT INTO openvpn_clients (id,name,is_connected,rx_bytes,tx_bytes)
                VALUES (:id,'After cutover',false,0,0)
            """),
                {"id": identifier},
            )
        with pytest.raises(RuntimeError, match="changed after cutover"):
            command.downgrade(Config("alembic.ini"), PREDECESSOR)
        with engine.connect() as connection:
            assert (
                connection.scalar(
                    text("SELECT name FROM openvpn_clients WHERE id=:id"),
                    {"id": identifier},
                )
                == "After cutover"
            )
    finally:
        engine.dispose()


def test_concurrent_admissions_replay_and_atomic_output_failure(
    cloned_database: Callable[[str], URL],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = cloned_database("heads")
    engine = create_engine(target)
    principal = uuid4()
    try:
        with Session(engine) as db:
            db.add(
                SystemUser(
                    id=principal,
                    first_name="Concurrency",
                    last_name="Fixture",
                    email=f"{principal}@example.test",
                    is_active=True,
                )
            )
            db.commit()
        monkeypatch.setattr(
            owner,
            "_generate_openvpn_key_material",
            lambda name: ("test-key", "test-certificate"),
        )
        barrier = Barrier(2)

        def command(name: str) -> CreateOpenVPNClient:
            identifier = uuid4()
            return CreateOpenVPNClient(
                context=CommandContext(
                    command_id=identifier,
                    correlation_id=identifier,
                    actor=str(principal),
                    scope="network:vpn:write",
                    reason="PostgreSQL test admission",
                    idempotency_key=str(identifier),
                ),
                principal_id=principal,
                name=name,
            )

        commands = (command("Concurrent A"), command("Concurrent B"))

        def admit(request: CreateOpenVPNClient) -> OpenVPNClientConfiguration:
            with Session(engine) as db:
                barrier.wait(timeout=15)
                return owner.create(db=db, command=request)

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = tuple(pool.map(admit, commands))
        with Session(engine) as db:
            addresses = tuple(db.scalars(select(OpenVPNClient.client_ip)))
            assert set(addresses) == {"10.8.0.10", "10.8.0.11"}
            audit_count = int(
                db.scalar(select(func.count()).select_from(AuditEvent)) or 0
            )
            event_count = int(
                db.scalar(select(func.count()).select_from(EventStore)) or 0
            )
        with Session(engine) as db:
            assert owner.create(db=db, command=commands[0]) == outcomes[0]
        with Session(engine) as db:
            result = owner.page(
                db=db,
                query=OpenVPNClientsQuery(
                    list_query=OPENVPN_CLIENTS_LIST.build_query(
                        search="Concurrent",
                        filters={"status": "down"},
                        sort_by="name",
                        sort_dir="desc",
                        per_page=25,
                        page=999,
                    )
                ),
            )
            assert result.page_meta.total_items == 2 and result.page_meta.page == 1
            assert [row.name for row in result.rows] == ["Concurrent B", "Concurrent A"]
            assert (
                int(db.scalar(select(func.count()).select_from(AuditEvent)) or 0)
                == audit_count
            )
            assert (
                int(db.scalar(select(func.count()).select_from(EventStore)) or 0)
                == event_count
            )

        def fail_output(*args: object, **kwargs: object) -> None:
            raise RuntimeError("simulated required-output failure")

        monkeypatch.setattr(owner, "stage_owner_output", fail_output)
        with Session(engine) as db:
            with pytest.raises(RuntimeError, match="required-output failure"):
                owner.create(db=db, command=command("Must roll back"))
        with Session(engine) as db:
            assert (
                int(db.scalar(select(func.count()).select_from(OpenVPNClient)) or 0)
                == 2
            )
            assert (
                int(db.scalar(select(func.count()).select_from(AuditEvent)) or 0)
                == audit_count
            )
            assert (
                int(db.scalar(select(func.count()).select_from(EventStore)) or 0)
                == event_count
            )
    finally:
        engine.dispose()
