"""IPAM ledger page data — a projection over the IP-management models.

Consolidates the pool / block / delegated-prefix inventory into one archetype-D
ledger with a facet per record type:
  - pools: IP pools with live utilisation (used/total from the snapshot owner)
  - blocks: IP blocks, with their owning pool
  - ipv6_prefixes: IPv6 delegated prefixes, state via the server-owned tone

IPAM has no CRUD-manager list owner — the address models are the source and the
admin report reads them directly (via ip_pool_utilization_snapshot), so this is
a read-only projection of those same rows, not a parallel authority. Live pool
utilisation comes from the snapshot owner's live_pool_counts.
"""

from __future__ import annotations

from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.models.network import (
    IpBlock,
    IpPool,
    Ipv6DelegatedPrefix,
    Ipv6PrefixState,
)
from app.services.ip_pool_utilization_snapshot import live_pool_counts
from app.services.list_query import (
    ListDefinition,
    ListFieldDefinition,
    ListQuery,
    PageMeta,
)
from app.services.query_builders import literal_contains_pattern
from app.services.status_presentation import ipv6_prefix_state_presentation

IPAM_LEDGER_LIST = ListDefinition(
    key="network-ipam-ledger",
    fields=(
        ListFieldDefinition("name", "Name or address", searchable=True, sortable=True),
        ListFieldDefinition("facet", "Facet", filterable=True),
        ListFieldDefinition("status", "Status", filterable=True),
    ),
    default_sort="name",
    default_sort_dir="asc",
)

# facet order + labels
FACETS: tuple[tuple[str, str], ...] = (
    ("pools", "IP pools"),
    ("blocks", "IP blocks"),
    ("ipv6_prefixes", "IPv6 delegated prefixes"),
)
_VALID = {key for key, _ in FACETS}


def _pool_rows(db: Session, query: ListQuery) -> tuple[list, list, PageMeta]:
    columns = [
        ("Name", "name"),
        ("CIDR", "cidr"),
        ("Version", "version"),
        ("Gateway", "gateway"),
        ("Utilization", "utilization"),
    ]
    rows = []
    conditions: list[ColumnElement[bool]] = []
    status = query.filter_value("status")
    if status:
        conditions.append(IpPool.is_active.is_(status == "active"))
    if query.search:
        pattern = literal_contains_pattern(query.search[:120])
        conditions.append(
            or_(
                IpPool.name.ilike(pattern, escape="\\"),
                IpPool.cidr.ilike(pattern, escape="\\"),
                IpPool.gateway.ilike(pattern, escape="\\"),
            )
        )
    count = db.scalar(select(func.count(IpPool.id)).where(*conditions)) or 0
    meta = PageMeta.from_query(query, count)
    page_query = query.with_page(meta.page)
    order = IpPool.name.asc() if query.sort_dir == "asc" else IpPool.name.desc()
    pools = db.scalars(
        select(IpPool)
        .where(*conditions)
        .order_by(IpPool.is_active.desc(), order, IpPool.id.asc())
        .offset(page_query.offset)
        .limit(page_query.per_page)
    ).all()
    for p in pools:
        used, total = live_pool_counts(db, p)
        pct = f"{(used / total * 100):.0f}%" if total else "—"
        rows.append(
            {
                "id": str(p.id),
                "name": p.name,
                "cidr": p.cidr,
                "version": getattr(p.ip_version, "value", str(p.ip_version)),
                "gateway": p.gateway or "—",
                "utilization": f"{used} / {total} ({pct})" if total else f"{used} / 0",
            }
        )
    return columns, rows, meta


def _block_rows(db: Session, query: ListQuery) -> tuple[list, list, PageMeta]:
    columns = [("CIDR", "cidr"), ("Pool", "pool"), ("Active", "active")]
    conditions: list[ColumnElement[bool]] = []
    status = query.filter_value("status")
    if status:
        conditions.append(IpBlock.is_active.is_(status == "active"))
    if query.search:
        pattern = literal_contains_pattern(query.search[:120])
        conditions.append(
            or_(
                IpBlock.cidr.ilike(pattern, escape="\\"),
                IpPool.name.ilike(pattern, escape="\\"),
            )
        )
    count = (
        db.scalar(
            select(func.count(IpBlock.id))
            .join(IpPool, IpBlock.pool_id == IpPool.id)
            .where(*conditions)
        )
        or 0
    )
    meta = PageMeta.from_query(query, count)
    page_query = query.with_page(meta.page)
    order = IpBlock.cidr.asc() if query.sort_dir == "asc" else IpBlock.cidr.desc()
    rows = [
        {
            "id": str(block.id),
            "cidr": block.cidr,
            "pool": pool_name,
            "active": "Yes" if block.is_active else "No",
        }
        for block, pool_name in db.execute(
            select(IpBlock, IpPool.name)
            .join(IpPool, IpBlock.pool_id == IpPool.id)
            .where(*conditions)
            .order_by(order, IpBlock.id.asc())
            .offset(page_query.offset)
            .limit(page_query.per_page)
        )
    ]
    return columns, rows, meta


def _prefix_rows(db: Session, query: ListQuery) -> tuple[list, list, PageMeta]:
    columns = [
        ("Prefix", "prefix"),
        ("Status", "__status"),
        ("Subscriber", "subscriber"),
    ]
    conditions: list[ColumnElement[bool]] = []
    status = query.filter_value("status")
    if status:
        conditions.append(Ipv6DelegatedPrefix.state == Ipv6PrefixState(status))
    if query.search:
        pattern = literal_contains_pattern(query.search[:120])
        conditions.append(
            or_(
                cast(Ipv6DelegatedPrefix.prefix, String).ilike(pattern, escape="\\"),
                cast(Ipv6DelegatedPrefix.subscriber_id, String).ilike(
                    pattern, escape="\\"
                ),
            )
        )
    count = (
        db.scalar(select(func.count(Ipv6DelegatedPrefix.id)).where(*conditions)) or 0
    )
    meta = PageMeta.from_query(query, count)
    page_query = query.with_page(meta.page)
    order = (
        Ipv6DelegatedPrefix.prefix.asc()
        if query.sort_dir == "asc"
        else Ipv6DelegatedPrefix.prefix.desc()
    )
    rows = [
        {
            "id": str(pfx.id),
            "prefix": f"{pfx.prefix}/{pfx.prefix_length}",
            "status": ipv6_prefix_state_presentation(pfx.state),
            "subscriber": str(pfx.subscriber_id) if pfx.subscriber_id else "—",
        }
        for pfx in db.scalars(
            select(Ipv6DelegatedPrefix)
            .where(*conditions)
            .order_by(order, Ipv6DelegatedPrefix.id.asc())
            .offset(page_query.offset)
            .limit(page_query.per_page)
        ).all()
    ]
    return columns, rows, meta


_DISPATCH = {
    "pools": _pool_rows,
    "blocks": _block_rows,
    "ipv6_prefixes": _prefix_rows,
}


def ipam_ledger_data(
    db: Session, facet: str = "pools", *, list_query: ListQuery | None = None
) -> dict:
    """Return the ledger page data for one IPAM facet."""
    facet = facet if facet in _VALID else "pools"
    query = list_query or IPAM_LEDGER_LIST.build_query(
        search=None, filters={"facet": facet}
    )
    if query.definition != IPAM_LEDGER_LIST:
        raise ValueError("IPAM ledger list definition is required")
    facet = query.filter_value("facet") or "pools"
    if facet not in _VALID:
        raise ValueError("Unsupported IPAM facet")
    selected_status = query.filter_value("status")
    if selected_status:
        if facet in {"pools", "blocks"} and selected_status not in {
            "active",
            "inactive",
        }:
            raise ValueError("Unsupported IPAM status")
        if facet == "ipv6_prefixes":
            try:
                Ipv6PrefixState(selected_status)
            except ValueError as exc:
                raise ValueError("Unsupported IPAM status") from exc
    columns, rows, page_meta = _DISPATCH[facet](db, query)
    query = query.with_page(page_meta.page)
    return {
        "facet": facet,
        "facet_label": dict(FACETS)[facet],
        "facets": [{"key": k, "label": lbl} for k, lbl in FACETS],
        "columns": columns,
        "rows": rows,
        "row_count": page_meta.total_items,
        "list_query": query,
        "page_meta": page_meta,
        "status_options": (
            [
                {"value": value, "label": value.title()}
                for value in ("active", "inactive")
            ]
            if facet in {"pools", "blocks"}
            else [
                {"value": state.value, "label": state.value.replace("_", " ").title()}
                for state in Ipv6PrefixState
            ]
        ),
        "detail_base": "",
    }
