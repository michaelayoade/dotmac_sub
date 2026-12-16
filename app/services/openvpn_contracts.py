"""Typed OpenVPN command and read models shared by adapters and tests."""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

from app.services.list_query import (
    ListDefinition,
    ListFieldDefinition,
    ListQuery,
    PageMeta,
)
from app.services.owner_commands import CommandContext

OPENVPN_CLIENTS_LIST = ListDefinition(
    key="admin-network-vpn-openvpn",
    fields=(
        ListFieldDefinition("name", "Client", searchable=True, sortable=True),
        ListFieldDefinition("client_ip", "IP", searchable=True),
        ListFieldDefinition("status", "Status", filterable=True),
        ListFieldDefinition("last_seen_at", "Last seen", sortable=True),
        ListFieldDefinition("created_at", "Created", sortable=True),
        ListFieldDefinition("server_id", "Server", filterable=True),
        ListFieldDefinition("protocol", "Protocol", filterable=True),
    ),
    default_sort="created_at",
    default_sort_dir="desc",
)


@dataclass(frozen=True, slots=True)
class OpenVPNClientsQuery:
    list_query: ListQuery


@dataclass(frozen=True, slots=True)
class OpenVPNClientRow:
    id: UUID
    name: str | None
    client_ip: str | None
    is_connected: bool
    last_seen_at: str | None
    rx_bytes: int
    tx_bytes: int


@dataclass(frozen=True, slots=True)
class OpenVPNTotals:
    total: int
    connected: int


@dataclass(frozen=True, slots=True)
class OpenVPNClientsPage:
    rows: tuple[OpenVPNClientRow, ...]
    list_query: ListQuery
    page_meta: PageMeta
    totals: OpenVPNTotals


@dataclass(frozen=True, slots=True)
class CreateOpenVPNClient:
    context: CommandContext
    principal_id: UUID
    name: str
    remote_host: str | None = None
    remote_port: int | None = None


@dataclass(frozen=True, slots=True)
class OpenVPNClientConfiguration:
    client_id: UUID
    name: str
    filename: str
    config_content: str = field(repr=False)
