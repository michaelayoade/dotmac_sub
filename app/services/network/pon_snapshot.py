"""Bounded, read-only modeled/discovered PON snapshot projection."""

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy import (
    String,
    Uuid,
    and_,
    case,
    cast,
    func,
    literal,
    or_,
    select,
    union_all,
)
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import CTE

from app.models.network import OLTDevice, OntAssignment, PonPort
from app.models.network_monitoring import DeviceInterface, NetworkDevice
from app.services.domain_errors import DomainError
from app.services.list_query import (
    ListDefinition,
    ListFieldDefinition,
    ListQuery,
    PageMeta,
)
from app.services.network.pon_snapshot_sql import (
    SnapshotAlias,
    SnapshotKey,
    SnapshotNotes,
)

PON_INTERFACES_LIST = ListDefinition(
    key="pon-interfaces",
    fields=(
        ListFieldDefinition("search", "Search", searchable=True),
        ListFieldDefinition("status", "Status", filterable=True, sortable=True),
        ListFieldDefinition("olt_id", "OLT", filterable=True),
        ListFieldDefinition("aliased", "Aliased", filterable=True),
        ListFieldDefinition("olt_name", "OLT", sortable=True),
        ListFieldDefinition("name", "Interface", sortable=True),
        ListFieldDefinition("subscriber_count", "Subscribers", sortable=True),
    ),
    default_sort="olt_name",
    default_sort_dir="asc",
)


@dataclass(frozen=True, slots=True)
class PonSnapshotQuery:
    list_query: ListQuery
    olt_id: UUID | None


@dataclass(frozen=True, slots=True)
class PonSnapshotRow:
    kind: Literal["modeled", "discovered"]
    pon_port_id: UUID | None
    olt_id: UUID
    olt_name: str
    olt_ip: str | None
    name: str
    alias: str | None
    description: str | None
    status: str
    subscriber_count: int
    monitoring_seen: bool


@dataclass(frozen=True, slots=True)
class PonSnapshotTotals:
    total: int
    up: int
    down: int
    unknown: int
    aliased: int


@dataclass(frozen=True, slots=True)
class PonSnapshotPage:
    rows: tuple[PonSnapshotRow, ...]
    totals: PonSnapshotTotals
    list_query: ListQuery
    page_meta: PageMeta


def _identities(*, olt_id: UUID | None) -> CTE:
    olt_scope: list[ColumnElement[bool]] = [OLTDevice.is_active.is_(True)]
    port_scope: list[ColumnElement[bool]] = [PonPort.is_active.is_(True)]
    if olt_id is not None:
        olt_scope.append(OLTDevice.id == olt_id)
        port_scope.append(PonPort.olt_id == olt_id)
    # IP, hostname, name precedence is unchanged. UUID breaks previously
    # unspecified ties so duplicate observations cannot destabilize paging.
    ip = and_(
        NetworkDevice.mgmt_ip == func.trim(OLTDevice.mgmt_ip),
        func.trim(func.coalesce(OLTDevice.mgmt_ip, "")) != "",
    )
    hostname = and_(
        func.lower(NetworkDevice.hostname) == func.lower(func.trim(OLTDevice.hostname)),
        func.trim(func.coalesce(OLTDevice.hostname, "")) != "",
    )
    name = and_(
        func.lower(NetworkDevice.name) == func.lower(func.trim(OLTDevice.name)),
        func.trim(func.coalesce(OLTDevice.name, "")) != "",
    )
    device = func.coalesce(
        *(
            select(NetworkDevice.id)
            .where(NetworkDevice.is_active.is_(True), criterion)
            .order_by(NetworkDevice.id.desc())
            .correlate(OLTDevice)
            .limit(1)
            .scalar_subquery()
            for criterion in (ip, hostname, name)
        )
    )
    olts = (
        select(
            OLTDevice.id, OLTDevice.name, OLTDevice.mgmt_ip, device.label("device_id")
        )
        .where(*olt_scope)
        .cte("pon_snapshot_olts")
    )
    pon_like = or_(
        *(
            func.lower(column).contains(token, autoescape=True)
            for column in (DeviceInterface.name, DeviceInterface.description)
            for token in ("pon", "gpon", "epon", "xgpon", "xgs")
        )
    )
    interfaces = (
        select(
            DeviceInterface.id,
            DeviceInterface.device_id,
            DeviceInterface.name,
            DeviceInterface.description,
            func.coalesce(cast(DeviceInterface.status, String), "unknown").label(
                "status"
            ),
            SnapshotKey(DeviceInterface.name).label("match_key"),
        )
        .where(pon_like, DeviceInterface.device_id.in_(select(olts.c.device_id)))
        .cte("pon_snapshot_interfaces")
    )
    observations = interfaces
    interfaces = select(
        observations,
        func.row_number()
        .over(
            partition_by=(observations.c.device_id, observations.c.match_key),
            order_by=(observations.c.name, observations.c.id),
        )
        .label("match_rank"),
    ).cte("ranked_pon_observations")
    key = SnapshotKey(PonPort.name)
    modeled_keys = (
        select(PonPort.olt_id, key.label("match_key"))
        .where(
            *port_scope,
            key != "",
        )
        .distinct()
        .cte("modeled_pon_match_keys")
    )
    assignments = (
        select(
            OntAssignment.pon_port_id,
            func.count().label("subscriber_count"),
        )
        .select_from(OntAssignment)
        .join(PonPort, PonPort.id == OntAssignment.pon_port_id)
        .where(OntAssignment.active.is_(True), *port_scope)
        .group_by(OntAssignment.pon_port_id)
        .cte("pon_snapshot_assignments")
    )
    modeled = (
        select(
            literal("modeled").label("kind"),
            PonPort.id.label("identity"),
            PonPort.id.label("pon_port_id"),
            PonPort.olt_id,
            func.coalesce(olts.c.name, "Unknown OLT").label("olt_name"),
            olts.c.mgmt_ip.label("olt_ip"),
            PonPort.name,
            SnapshotAlias(PonPort.notes).label("alias"),
            func.coalesce(
                func.nullif(interfaces.c.description, ""), SnapshotNotes(PonPort.notes)
            ).label("description"),
            func.coalesce(interfaces.c.status, "unknown").label("status"),
            func.coalesce(assignments.c.subscriber_count, 0).label("subscriber_count"),
            interfaces.c.id.is_not(None).label("monitoring_seen"),
        )
        .select_from(PonPort)
        .outerjoin(olts, olts.c.id == PonPort.olt_id)
        .outerjoin(
            interfaces,
            and_(
                interfaces.c.device_id == olts.c.device_id,
                interfaces.c.match_key == key,
                key != "",
                interfaces.c.match_rank == 1,
            ),
        )
        .outerjoin(assignments, assignments.c.pon_port_id == PonPort.id)
        .where(*port_scope)
    )
    discovered = (
        select(
            literal("discovered").label("kind"),
            interfaces.c.id.label("identity"),
            literal(None, Uuid()).label("pon_port_id"),
            olts.c.id.label("olt_id"),
            olts.c.name.label("olt_name"),
            olts.c.mgmt_ip.label("olt_ip"),
            interfaces.c.name,
            literal(None, String).label("alias"),
            interfaces.c.description,
            interfaces.c.status,
            literal(0).label("subscriber_count"),
            literal(True).label("monitoring_seen"),
        )
        .select_from(olts)
        .join(interfaces, interfaces.c.device_id == olts.c.device_id)
        .outerjoin(
            modeled_keys,
            and_(
                modeled_keys.c.olt_id == olts.c.id,
                modeled_keys.c.match_key == interfaces.c.match_key,
            ),
        )
        .where(modeled_keys.c.olt_id.is_(None))
    )
    return union_all(modeled, discovered).cte("pon_snapshot_rows")


def page(*, db: Session, query: PonSnapshotQuery) -> PonSnapshotPage:
    state = query.list_query
    if state.definition != PON_INTERFACES_LIST:
        raise DomainError(
            code="network.pon_snapshot.invalid_filter",
            message="Invalid PON list contract.",
            retryable=False,
        )
    status = state.filter_value("status")
    aliased = state.filter_value("aliased")
    if status not in (None, "", "up", "down", "unknown") or aliased not in (
        None,
        "",
        "1",
    ):
        raise DomainError(
            code="network.pon_snapshot.invalid_filter",
            message="Invalid PON filter.",
            retryable=False,
        )
    rows = _identities(olt_id=query.olt_id)
    scope = select(rows)
    if query.olt_id is not None:
        scope = scope.where(rows.c.olt_id == query.olt_id)
    if state.search:
        haystack = (
            func.coalesce(rows.c.olt_name, "")
            + " "
            + func.coalesce(rows.c.olt_ip, "")
            + " "
            + func.coalesce(rows.c.name, "")
            + " "
            + func.coalesce(rows.c.alias, "")
            + " "
            + func.coalesce(rows.c.description, "")
            + " "
            + rows.c.status
        )
        scope = scope.where(
            func.lower(haystack).contains(state.search.lower(), autoescape=True)
        )
    cohort = scope.cte("pon_snapshot_search_scope")
    counts = db.execute(
        select(
            func.count(),
            func.count().filter(cohort.c.status == "up"),
            func.count().filter(cohort.c.status == "down"),
            func.count().filter(cohort.c.status == "unknown"),
            func.count().filter(cohort.c.alias.is_not(None)),
        ).select_from(cohort)
    ).one()
    totals = PonSnapshotTotals(*(int(value) for value in counts))
    filtered = select(cohort)
    if status:
        filtered = filtered.where(cohort.c.status == status)
    if aliased:
        filtered = filtered.where(cohort.c.alias.is_not(None))
    table = filtered.cte("pon_snapshot_filtered")
    count = int(db.scalar(select(func.count()).select_from(table)) or 0)
    meta = PageMeta.from_query(state, count)
    state = state.with_page(meta.page)
    tie = (
        func.lower(table.c.olt_name),
        case((table.c.kind == "modeled", 0), else_=1),
        case((table.c.alias.is_not(None), 0), else_=1),
        func.lower(func.coalesce(table.c.alias, "")),
        func.lower(table.c.name),
        table.c.identity,
    )
    order = list(tie)
    if state.sort_by != "olt_name" or state.sort_dir != "asc":
        column = table.c[state.sort_by]
        primary = (
            column
            if state.sort_by == "subscriber_count"
            else func.lower(func.coalesce(column, ""))
        )
        order = [primary.desc() if state.sort_dir == "desc" else primary.asc(), *tie]
    statement = (
        select(table).order_by(*order).limit(state.per_page).offset(state.offset)
    )
    result = tuple(
        PonSnapshotRow(
            kind="modeled" if row.kind == "modeled" else "discovered",
            pon_port_id=row.pon_port_id,
            olt_id=row.olt_id,
            olt_name=row.olt_name,
            olt_ip=row.olt_ip,
            name=row.name,
            alias=row.alias,
            description=row.description,
            status=row.status,
            subscriber_count=int(row.subscriber_count),
            monitoring_seen=bool(row.monitoring_seen),
        )
        for row in db.execute(statement)
    )
    return PonSnapshotPage(rows=result, totals=totals, list_query=state, page_meta=meta)
