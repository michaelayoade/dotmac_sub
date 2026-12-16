"""OpenVPN relational client owner; no runtime reads of the retired JSON list."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.domain_settings import DomainSetting, SettingDomain
from app.models.openvpn import OpenVPNAllocationLock, OpenVPNClient
from app.models.system_user import SystemUser
from app.services.audit_adapter import AuditActor, AuditRecord, audit_adapter
from app.services.credential_crypto import decrypt_credential, encrypt_credential
from app.services.domain_errors import DomainError
from app.services.events.owner_outputs import OwnerOutputEnvelope, stage_owner_output
from app.services.events.types import EventType
from app.services.list_query import PageMeta
from app.services.openvpn_contracts import (
    OPENVPN_CLIENTS_LIST,
    CreateOpenVPNClient,
    OpenVPNClientConfiguration,
    OpenVPNClientRow,
    OpenVPNClientsPage,
    OpenVPNClientsQuery,
    OpenVPNTotals,
)
from app.services.openvpn_key_material import (
    _build_openvpn_client_config,
    _generate_openvpn_key_material,
)
from app.services.owner_commands import OwnerCommandDefinition, execute_owner_command

OWNER = "vpn.openvpn_clients"
_CREATE = OwnerCommandDefinition(
    owner=OWNER, concern="OpenVPN client admission", name="create_openvpn_client"
)


def _error(suffix: str, message: str) -> DomainError:
    return DomainError(code=f"{OWNER}.{suffix}", message=message, retryable=False)


def totals(*, db: Session) -> OpenVPNTotals:
    total, connected = db.execute(
        select(
            func.count(OpenVPNClient.id),
            func.count(OpenVPNClient.id).filter(OpenVPNClient.is_connected.is_(True)),
        )
    ).one()
    return OpenVPNTotals(total=int(total), connected=int(connected))


def page(*, db: Session, query: OpenVPNClientsQuery) -> OpenVPNClientsPage:
    state = query.list_query
    if state.definition != OPENVPN_CLIENTS_LIST:
        raise _error("invalid_query", "Invalid OpenVPN list contract.")
    status = state.filter_value("status")
    if status and status not in {"connected", "down"}:
        raise _error("invalid_query", "Unsupported OpenVPN status.")
    statement = select(
        OpenVPNClient.id,
        OpenVPNClient.name,
        OpenVPNClient.client_ip,
        OpenVPNClient.is_connected,
        OpenVPNClient.last_seen_at,
        OpenVPNClient.rx_bytes,
        OpenVPNClient.tx_bytes,
    )
    if state.search:
        # contains(autoescape=True) treats %, _ and the escape character literally.
        term = state.search.lower()
        statement = statement.where(
            or_(
                func.lower(OpenVPNClient.name).contains(term, autoescape=True),
                func.lower(OpenVPNClient.client_ip).contains(term, autoescape=True),
            )
        )
    if status:
        statement = statement.where(
            OpenVPNClient.is_connected.is_(status == "connected")
        )
    count = int(db.scalar(select(func.count()).select_from(statement.subquery())) or 0)
    meta = PageMeta.from_query(state, count)
    state = state.with_page(meta.page)
    column = {
        "name": OpenVPNClient.name,
        "last_seen_at": OpenVPNClient.last_seen_at,
        "created_at": OpenVPNClient.created_at,
    }[state.sort_by]
    # Legacy ordering compared casefolded strings with empty values first in ASC.
    order = func.lower(func.coalesce(column, ""))
    descending = state.sort_dir == "desc"
    statement = statement.order_by(
        order.desc() if descending else order.asc(),
        OpenVPNClient.id.desc() if descending else OpenVPNClient.id.asc(),
    )
    rows = db.execute(statement.limit(state.per_page).offset(state.offset)).all()
    return OpenVPNClientsPage(
        rows=tuple(
            OpenVPNClientRow(
                id=r.id,
                name=r.name,
                client_ip=r.client_ip,
                is_connected=r.is_connected,
                last_seen_at=r.last_seen_at,
                rx_bytes=r.rx_bytes,
                tx_bytes=r.tx_bytes,
            )
            for r in rows
        ),
        list_query=state,
        page_meta=meta,
        totals=totals(db=db),
    )


def disconnected(*, db: Session, before: datetime) -> Iterator[OpenVPNClientRow]:
    """Visit health evidence in bounded keyset batches without reading configurations."""
    cursor: UUID | None = None
    while True:
        statement = select(
            OpenVPNClient.id,
            OpenVPNClient.name,
            OpenVPNClient.client_ip,
            OpenVPNClient.last_seen_at,
            OpenVPNClient.rx_bytes,
            OpenVPNClient.tx_bytes,
        ).where(OpenVPNClient.is_connected.is_(False))
        if cursor is not None:
            statement = statement.where(OpenVPNClient.id > cursor)
        rows = db.execute(statement.order_by(OpenVPNClient.id).limit(200)).all()
        if not rows:
            return
        for row in rows:
            try:
                seen = (
                    datetime.fromisoformat(row.last_seen_at)
                    if row.last_seen_at
                    else None
                )
                if seen is not None and seen.tzinfo is None:
                    seen = seen.replace(tzinfo=UTC)
            except ValueError:
                seen = None
            if seen is None or seen < before:
                yield OpenVPNClientRow(
                    id=row.id,
                    name=row.name,
                    client_ip=row.client_ip,
                    is_connected=False,
                    last_seen_at=row.last_seen_at,
                    rx_bytes=row.rx_bytes,
                    tx_bytes=row.tx_bytes,
                )
        cursor = rows[-1].id


@dataclass(frozen=True, slots=True)
class _Endpoint:
    host: str
    port: int
    protocol: str


def _endpoint(db: Session, command: CreateOpenVPNClient) -> _Endpoint:
    settings = db.scalars(
        select(DomainSetting)
        .where(
            DomainSetting.domain == SettingDomain.network,
            DomainSetting.key == "openvpn_server_config",
        )
        .limit(2)
    ).all()
    if len(settings) > 1:
        raise _error(
            "ambiguous_endpoint", "OpenVPN endpoint settings require reconciliation."
        )
    value: object = {}
    if settings:
        value = settings[0].value_json
        if not isinstance(value, dict) and settings[0].value_text:
            try:
                value = json.loads(settings[0].value_text)
            except ValueError as exc:
                raise _error(
                    "invalid_endpoint", "Invalid OpenVPN server configuration."
                ) from exc
    if not isinstance(value, dict):
        value = {}
    host = command.remote_host or value.get("remote_host") or "vpn.example.com"
    port = command.remote_port or value.get("remote_port") or 1194
    protocol = value.get("proto") or "udp"
    if (
        not isinstance(host, str)
        or not host.strip()
        or any(ch.isspace() for ch in host)
        or not isinstance(port, int)
        or isinstance(port, bool)
        or not 1 <= port <= 65535
        or protocol not in {"udp", "tcp"}
    ):
        raise _error("invalid_endpoint", "Invalid OpenVPN server endpoint.")
    return _Endpoint(host=host, port=port, protocol=str(protocol))


def _configuration(row: OpenVPNClient) -> OpenVPNClientConfiguration:
    name = row.name or ""
    safe = "".join(
        ch if ch.isalnum() or ch in {"-", "_"} else "-" for ch in name.strip()
    )
    return OpenVPNClientConfiguration(
        client_id=row.id,
        name=name,
        filename=f"{safe or 'openvpn-client'}.ovpn",
        config_content=decrypt_credential(row.config_content) or "",
    )


def create(*, db: Session, command: CreateOpenVPNClient) -> OpenVPNClientConfiguration:
    """Admit one client, audit and event atomically; retries replay the same UUID."""

    def operation() -> OpenVPNClientConfiguration:
        if (
            command.context.actor != str(command.principal_id)
            or command.context.scope != "network:vpn:write"
        ):
            raise _error(
                "invalid_actor", "An authenticated staff principal is required."
            )
        staff = db.get(SystemUser, command.principal_id)
        if staff is None or not staff.is_active:
            raise _error("invalid_actor", "An active staff principal is required.")
        label = (staff.display_name or f"{staff.first_name} {staff.last_name}").strip()
        if not label:
            raise _error(
                "invalid_actor", "Canonical staff display identity is required."
            )
        name = command.name.strip()
        if not name or "\n" in name or "\r" in name:
            raise _error("invalid_client", "A valid OpenVPN client name is required.")
        fingerprint = hashlib.sha256(
            json.dumps(
                (name, command.remote_host, command.remote_port), separators=(",", ":")
            ).encode()
        ).hexdigest()
        # The singleton exists even on an empty installation; every admission takes it.
        lock = db.scalar(
            select(OpenVPNAllocationLock)
            .where(OpenVPNAllocationLock.id == 1)
            .with_for_update()
        )
        if lock is None:
            raise _error(
                "migration_required", "OpenVPN relational migration is required."
            )
        existing = db.get(OpenVPNClient, command.context.command_id)
        if existing is not None:
            if (
                existing.request_fingerprint != fingerprint
                or existing.creator_principal_id != command.principal_id
            ):
                raise _error(
                    "idempotency_conflict",
                    "OpenVPN request identity has changed inputs.",
                )
            return _configuration(existing)
        endpoint = _endpoint(db, command)
        candidates = tuple(f"10.8.0.{host}" for host in range(10, 251))
        used = set(
            db.scalars(
                select(OpenVPNClient.client_ip)
                .distinct()
                .where(OpenVPNClient.client_ip.in_(candidates))
            )
        )
        address = next((value for value in candidates if value not in used), None)
        if address is None:
            raise _error(
                "address_exhausted", "OpenVPN client address pool is exhausted."
            )
        key, certificate = _generate_openvpn_key_material(name)
        config = _build_openvpn_client_config(
            client_name=name,
            client_key=key,
            client_cert=certificate,
            remote_host=endpoint.host,
            remote_port=endpoint.port,
            proto=endpoint.protocol,
        )
        row = OpenVPNClient(
            id=command.context.command_id,
            name=name,
            client_ip=address,
            is_connected=False,
            created_at=datetime.now(UTC).isoformat(),
            rx_bytes=0,
            tx_bytes=0,
            config_content=encrypt_credential(config),
            creator_principal_id=command.principal_id,
            request_fingerprint=fingerprint,
        )
        db.add(row)
        db.flush()
        audit_adapter.stage(
            db=db,
            record=AuditRecord(
                action="create",
                entity_type="vpn_client",
                entity_id=str(row.id),
                actor=AuditActor.user(str(command.principal_id), label=label),
                metadata={"protocol": "openvpn"},
            ),
        )
        stage_owner_output(
            db,
            OwnerOutputEnvelope(
                event_type=EventType.openvpn_client_created,
                producer_owner=OWNER,
                source_kind="openvpn_client",
                source_id=row.id,
            ),
            {"client_id": str(row.id)},
            context=command.context,
        )
        return _configuration(row)

    return execute_owner_command(
        db, definition=_CREATE, context=command.context, operation=operation
    )
