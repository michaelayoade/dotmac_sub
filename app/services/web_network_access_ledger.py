"""Access / RADIUS / FUP ledger page data — a projection over the access owners.

Consolidates the operational "who is online / who is throttled" views into one
archetype-D ledger with a facet per list owner:
  - sessions: a bounded read of the live active-session inventory
  - fup: a bounded read of subscriptions currently throttled/blocked by FUP

Access-state is derive-only (`radius_access_state` has no list read) and
reject/auth are config/log surfaces, so neither is a ledger facet here. Status
tone comes from the server-owned presentations. Read-only projection.
"""

from __future__ import annotations

from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.models.fup_state import FupActionStatus, FupState
from app.models.radius_active_session import RadiusActiveSession
from app.services.list_query import (
    ListDefinition,
    ListFieldDefinition,
    ListQuery,
    PageMeta,
)
from app.services.network import radius_sessions
from app.services.query_builders import literal_contains_pattern
from app.services.status_presentation import fup_action_status_presentation

# facet order + labels
FACETS: tuple[tuple[str, str], ...] = (
    ("sessions", "Online sessions"),
    ("fup", "FUP throttled"),
)
_VALID = {key for key, _ in FACETS}

ACCESS_LEDGER_LIST = ListDefinition(
    key="network-access-ledger",
    fields=(
        ListFieldDefinition(
            "name", "User or subscription", searchable=True, sortable=True
        ),
        ListFieldDefinition("facet", "Facet", filterable=True),
        ListFieldDefinition("status", "FUP status", filterable=True),
    ),
    default_sort="name",
    default_sort_dir="asc",
)


def _fmt_bytes(value: int | float | str | None) -> str:
    n = float(value or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def _fmt_duration(seconds: int | float | str | None) -> str:
    total = int(seconds or 0)
    hours, rem = divmod(total, 3600)
    minutes, _ = divmod(rem, 60)
    return f"{hours}h {minutes}m" if hours else f"{minutes}m"


def _session_rows(db: Session, query: ListQuery) -> tuple[list, list, PageMeta]:
    # RADIUS accounting is from the NAS's perspective: bytes_in is what the NAS
    # received from the subscriber (their upload), bytes_out is what it sent
    # (their download).
    columns = [
        ("User", "username"),
        ("Framed IP", "framed_ip"),
        ("NAS IP", "nas_ip"),
        ("Duration", "duration"),
        ("Down", "down"),
        ("Up", "up"),
    ]
    conditions = []
    if query.search:
        pattern = literal_contains_pattern(query.search[:120])
        conditions.append(
            or_(
                RadiusActiveSession.username.ilike(pattern, escape="\\"),
                RadiusActiveSession.framed_ip_address.ilike(pattern, escape="\\"),
                RadiusActiveSession.nas_ip_address.ilike(pattern, escape="\\"),
            )
        )
    count = (
        db.scalar(select(func.count(RadiusActiveSession.id)).where(*conditions)) or 0
    )
    meta = PageMeta.from_query(query, count)
    page_query = query.with_page(meta.page)
    order = (
        RadiusActiveSession.username.asc()
        if query.sort_dir == "asc"
        else RadiusActiveSession.username.desc()
    )
    sessions = db.scalars(
        select(RadiusActiveSession)
        .where(*conditions)
        .order_by(order, RadiusActiveSession.id.asc())
        .offset(page_query.offset)
        .limit(page_query.per_page)
    ).all()
    rows = [
        {
            "id": str(s.id),
            "username": s.username,
            "framed_ip": s.framed_ip_address or s.framed_ipv6_prefix or "—",
            "nas_ip": s.nas_ip_address or "—",
            "duration": _fmt_duration(s.session_time),
            "down": _fmt_bytes(s.bytes_out),
            "up": _fmt_bytes(s.bytes_in),
        }
        for s in sessions
    ]
    return columns, rows, meta


def _fup_rows(db: Session, query: ListQuery) -> tuple[list, list, PageMeta]:
    columns = [
        ("Subscription", "subscription"),
        ("Status", "__status"),
        ("Speed cut", "speed_cut"),
        ("Cap resets", "cap_resets"),
    ]
    conditions: list[ColumnElement[bool]] = [
        FupState.action_status.in_((FupActionStatus.throttled, FupActionStatus.blocked))
    ]
    status = query.filter_value("status")
    if status:
        conditions.append(FupState.action_status == FupActionStatus(status))
    if query.search:
        conditions.append(
            cast(FupState.subscription_id, String).ilike(
                literal_contains_pattern(query.search[:120]), escape="\\"
            )
        )
    count = db.scalar(select(func.count(FupState.id)).where(*conditions)) or 0
    meta = PageMeta.from_query(query, count)
    page_query = query.with_page(meta.page)
    subscription = cast(FupState.subscription_id, String)
    order = subscription.asc() if query.sort_dir == "asc" else subscription.desc()
    states = db.scalars(
        select(FupState)
        .where(*conditions)
        .order_by(order, FupState.id.asc())
        .offset(page_query.offset)
        .limit(page_query.per_page)
    ).all()
    rows = []
    for st in states:
        pct = st.speed_reduction_percent
        rows.append(
            {
                "id": str(st.id),
                "subscription": str(st.subscription_id),
                "status": fup_action_status_presentation(st.action_status),
                "speed_cut": f"{pct:.0f}%" if pct is not None else "—",
                "cap_resets": st.cap_resets_at.strftime("%b %d, %H:%M")
                if st.cap_resets_at
                else "—",
            }
        )
    return columns, rows, meta


_DISPATCH = {
    "sessions": _session_rows,
    "fup": _fup_rows,
}


def access_ledger_data(
    db: Session, facet: str = "sessions", *, list_query: ListQuery | None = None
) -> dict:
    """Return the ledger page data for one access facet (from its owner)."""
    facet = facet if facet in _VALID else "sessions"
    query = list_query or ACCESS_LEDGER_LIST.build_query(
        search=None, filters={"facet": facet}
    )
    if query.definition != ACCESS_LEDGER_LIST:
        raise ValueError("Access ledger list definition is required")
    facet = query.filter_value("facet") or "sessions"
    if facet not in _VALID:
        raise ValueError("Unsupported access facet")
    selected_status = query.filter_value("status")
    if selected_status and (
        facet != "fup" or selected_status not in {"throttled", "blocked"}
    ):
        raise ValueError("Unsupported access status")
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
                {"value": "throttled", "label": "Throttled"},
                {"value": "blocked", "label": "Blocked"},
            ]
            if facet == "fup"
            else []
        ),
        # live "who is online now" counts from the canonical read owner
        "summary": radius_sessions.online_summary(db),
        "detail_base": "",
    }
