"""Live OLT scalar cohort, status/count queries, and bounded page selection."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import CTE

from app.models.network import OLTDevice, PonPort
from app.models.network_monitoring import DeviceInterface, NetworkDevice
from app.services.device_operational_status_sql import (
    OltStatusQuery,
    olt_status_expressions,
)
from app.services.domain_errors import DomainError
from app.services.list_query import (
    ListDefinition,
    ListFieldDefinition,
    ListQuery,
    PageMeta,
)

OLTS_LIST = ListDefinition(
    key="admin-network-olts",
    fields=(
        ListFieldDefinition("name", "OLT", searchable=True, sortable=True),
        ListFieldDefinition("hostname", "Hostname", searchable=True),
        ListFieldDefinition("vendor", "Vendor", searchable=True, sortable=True),
        ListFieldDefinition("model", "Model", searchable=True),
        ListFieldDefinition("mgmt_ip", "Management IP", searchable=True),
        ListFieldDefinition("pon_ports", "PON ports", sortable=True),
        ListFieldDefinition("status", "Status", filterable=True),
    ),
    default_sort="name",
    default_sort_dir="asc",
)


@dataclass(frozen=True, slots=True)
class OltFleetQuery:
    list_query: ListQuery
    observed_at: datetime
    warm_stale: bool


@dataclass(frozen=True, slots=True)
class OltFleetIdentity:
    olt_id: UUID
    monitoring_id: UUID | None
    pon_ports: int
    status: str
    reason: str
    attention: bool


@dataclass(frozen=True, slots=True)
class OltFleetTotals:
    fleet_total: int
    active: int
    attention: int
    working: int
    not_working: int
    total_pon_ports: int


@dataclass(frozen=True, slots=True)
class OltFleetPage:
    identities: tuple[OltFleetIdentity, ...]
    attention: tuple[OltFleetIdentity, ...]
    totals: OltFleetTotals
    list_query: ListQuery
    page_meta: PageMeta


def _promoted_matches() -> CTE:
    # Promotion identity retains IP -> hostname -> exact name precedence.
    target = func.coalesce(
        *(
            select(OLTDevice.id)
            .where(condition)
            .order_by(OLTDevice.id.desc())
            .correlate(NetworkDevice)
            .limit(1)
            .scalar_subquery()
            for condition in (
                and_(
                    OLTDevice.mgmt_ip == NetworkDevice.mgmt_ip,
                    NetworkDevice.mgmt_ip != "",
                ),
                and_(
                    OLTDevice.hostname == NetworkDevice.hostname,
                    NetworkDevice.hostname != "",
                ),
                OLTDevice.name == NetworkDevice.name,
            )
        )
    )
    return (
        select(NetworkDevice.id.label("monitoring_id"), target.label("olt_id"))
        .where(
            NetworkDevice.is_active.is_(True),
            func.lower(func.trim(NetworkDevice.name)).endswith("olt", autoescape=True),
        )
        .cte("promoted_olt_matches")
    )


def unmatched_promotions(*, db: Session, after: UUID | None = None) -> tuple[UUID, ...]:
    """Bounded compatibility-sync input; this read owner performs no promotion writes."""
    matches = _promoted_matches()
    statement = select(matches.c.monitoring_id).where(matches.c.olt_id.is_(None))
    if after is not None:
        statement = statement.where(matches.c.monitoring_id > after)
    return tuple(db.scalars(statement.order_by(matches.c.monitoring_id).limit(200)))


def _cohort(*, query: OltFleetQuery) -> CTE:
    linked = func.coalesce(
        *(
            select(NetworkDevice.id)
            .where(condition)
            .order_by(NetworkDevice.id.desc())
            .correlate(OLTDevice)
            .limit(1)
            .scalar_subquery()
            for condition in (
                and_(
                    NetworkDevice.mgmt_ip == OLTDevice.mgmt_ip, OLTDevice.mgmt_ip != ""
                ),
                and_(
                    NetworkDevice.hostname == OLTDevice.hostname,
                    OLTDevice.hostname != "",
                ),
                NetworkDevice.name == OLTDevice.name,
            )
        )
    )
    modeled_count = (
        select(func.count(PonPort.id))
        .where(
            PonPort.is_active.is_(True),
            PonPort.olt_id == OLTDevice.id,
        )
        .correlate(OLTDevice)
        .scalar_subquery()
    )
    discovered_count = (
        select(func.count(DeviceInterface.id))
        .where(
            DeviceInterface.device_id == NetworkDevice.id,
            or_(
                *(
                    func.lower(column).contains(token, autoescape=True)
                    for column in (DeviceInterface.name, DeviceInterface.description)
                    for token in ("pon", "gpon", "epon", "xgpon", "xgs")
                )
            ),
        )
        .correlate(NetworkDevice)
        .scalar_subquery()
    )
    count = case((modeled_count > 0, modeled_count), else_=discovered_count)
    status = olt_status_expressions(
        query=OltStatusQuery(now=query.observed_at, warm_stale=query.warm_stale)
    )
    promoted = _promoted_matches()
    return (
        select(
            OLTDevice.id.label("olt_id"),
            NetworkDevice.id.label("monitoring_id"),
            OLTDevice.name,
            OLTDevice.hostname,
            OLTDevice.mgmt_ip,
            OLTDevice.vendor,
            OLTDevice.model,
            OLTDevice.is_active,
            count.label("pon_ports"),
            status.status.label("status"),
            status.reason.label("reason"),
            status.attention.label("attention"),
        )
        .select_from(OLTDevice)
        .outerjoin(NetworkDevice, NetworkDevice.id == linked)
        .where(
            or_(
                OLTDevice.is_active.is_(True),
                OLTDevice.id.in_(select(promoted.c.olt_id)),
            ),
        )
        .cte("live_olt_fleet")
    )


def page(*, db: Session, query: OltFleetQuery) -> OltFleetPage:
    state = query.list_query
    status = (state.filter_value("status") or "").strip().lower()
    if state.definition != OLTS_LIST or status not in (
        "",
        "attention",
        "up",
        "online",
        "healthy",
        "working",
        "down",
        "offline",
        "not_working",
    ):
        raise DomainError(
            code="network.olt_fleet.invalid_query",
            message="Invalid OLT list contract.",
            retryable=False,
        )
    cohort = _cohort(query=query)
    numbers = db.execute(
        select(
            func.count(),
            func.count().filter(cohort.c.is_active.is_(True)),
            func.count().filter(cohort.c.attention),
            func.count().filter(cohort.c.status == "working"),
            func.count().filter(cohort.c.status == "not_working"),
            func.coalesce(func.sum(cohort.c.pon_ports), 0),
        ).select_from(cohort)
    ).one()
    totals = OltFleetTotals(*(int(value) for value in numbers))
    filters = []
    if state.search:
        filters.append(
            or_(
                *(
                    func.lower(func.coalesce(cohort.c[field], "")).contains(
                        state.search.lower(), autoescape=True
                    )
                    for field in ("name", "hostname", "vendor", "model", "mgmt_ip")
                )
            )
        )
    if status == "attention":
        filters.append(cohort.c.attention)
    elif status in ("up", "online", "healthy", "working"):
        filters.append(cohort.c.status == "working")
    elif status:
        filters.append(cohort.c.status == "not_working")
    filtered = select(cohort).where(*filters).cte("filtered_olt_fleet")
    total = int(db.scalar(select(func.count()).select_from(filtered)) or 0)
    active = int(
        db.scalar(
            select(func.count())
            .select_from(filtered)
            .where(filtered.c.is_active.is_(True))
        )
        or 0
    )
    # The legacy active tile is filtered; all other fleet summaries are global.
    totals = OltFleetTotals(
        totals.fleet_total,
        active,
        totals.attention,
        totals.working,
        totals.not_working,
        totals.total_pon_ports,
    )
    meta = PageMeta.from_query(state, total)
    state = state.with_page(meta.page)
    primary = (
        filtered.c.pon_ports
        if state.sort_by == "pon_ports"
        else func.lower(func.coalesce(filtered.c[state.sort_by], ""))
    )
    descending = state.sort_dir == "desc"
    statement = (
        select(filtered)
        .order_by(
            primary.desc() if descending else primary.asc(),
            filtered.c.olt_id.desc() if descending else filtered.c.olt_id.asc(),
        )
        .limit(state.per_page)
        .offset(state.offset)
    )

    def identity(
        row: tuple[UUID, UUID | None, int, str, str, bool],
    ) -> OltFleetIdentity:
        return OltFleetIdentity(*row)

    def columns(
        source: CTE,
    ) -> tuple[
        ColumnElement[UUID],
        ColumnElement[UUID | None],
        ColumnElement[int],
        ColumnElement[str],
        ColumnElement[str],
        ColumnElement[bool],
    ]:
        return (
            source.c.olt_id,
            source.c.monitoring_id,
            source.c.pon_ports,
            source.c.status,
            source.c.reason,
            source.c.attention,
        )

    rows = tuple(
        identity(tuple(row))
        for row in db.execute(statement.with_only_columns(*columns(filtered)))
    )
    attention = tuple(
        identity(tuple(row))
        for row in db.execute(
            select(*columns(cohort))
            .where(cohort.c.attention)
            .order_by(func.lower(cohort.c.name), cohort.c.olt_id)
            .limit(6)
        )
    )
    return OltFleetPage(
        identities=rows,
        attention=attention,
        totals=totals,
        list_query=state,
        page_meta=meta,
    )
