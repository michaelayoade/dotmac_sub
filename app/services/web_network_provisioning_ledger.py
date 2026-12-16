"""Provisioning ledger page data — a projection over the provisioning owners.

Consolidates the in-flight provisioning inventory into one archetype-D ledger
with a facet per owner model and a bounded SQL read query:
  - orders: ServiceOrder (owner: service_orders)
  - runs: ProvisioningRun (owner: provisioning_runs)
  - tasks: ProvisioningTask (owner: provisioning_tasks)
  - appointments: InstallAppointment (owner: install_appointments)

Entity lifecycle status tone comes from the server-owned presentations. The
cross-vendor ControlPlanePhase convergence lens is a separate (phase-2) triage,
per NETWORK_PROVISIONING_BUILD_SPEC.md. Read-only projection; mutations stay on
the provisioning action owners.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.orm import Session

from app.models.provisioning import (
    AppointmentStatus,
    InstallAppointment,
    ProvisioningRun,
    ProvisioningRunStatus,
    ProvisioningTask,
    ServiceOrder,
    ServiceOrderStatus,
    TaskStatus,
)
from app.services.list_query import (
    ListDefinition,
    ListFieldDefinition,
    ListQuery,
    PageMeta,
)
from app.services.query_builders import literal_contains_pattern
from app.services.status_presentation import (
    appointment_status_presentation,
    provisioning_run_status_presentation,
    provisioning_task_status_presentation,
    service_order_status_presentation,
)

PROVISIONING_LEDGER_LIST = ListDefinition(
    key="network-provisioning-ledger",
    fields=(
        ListFieldDefinition("created_at", "Created", sortable=True),
        ListFieldDefinition("search", "Search", searchable=True),
        ListFieldDefinition("facet", "Facet", filterable=True),
        ListFieldDefinition("status", "Status", filterable=True),
    ),
    default_sort="created_at",
    default_sort_dir="desc",
)

# facet order + labels
FACETS: tuple[tuple[str, str], ...] = (
    ("orders", "Service orders"),
    ("runs", "Provisioning runs"),
    ("tasks", "Tasks"),
    ("appointments", "Appointments"),
)
_VALID = {key for key, _ in FACETS}
_STATUS_ENUM: dict[str, type[Enum]] = {
    "orders": ServiceOrderStatus,
    "runs": ProvisioningRunStatus,
    "tasks": TaskStatus,
    "appointments": AppointmentStatus,
}


def _dt(value: datetime | None) -> str:
    return value.strftime("%b %d, %H:%M") if value else "—"


def _page_records(
    db: Session, model: Any, query: ListQuery, search_condition: Any | None
) -> tuple[list[Any], PageMeta]:
    conditions = [search_condition] if search_condition is not None else []
    status = query.filter_value("status")
    if status:
        conditions.append(
            model.status
            == _STATUS_ENUM[query.filter_value("facet") or "orders"](status)
        )
    count = db.scalar(select(func.count(model.id)).where(*conditions)) or 0
    meta = PageMeta.from_query(query, count)
    page_query = query.with_page(meta.page)
    order = (
        model.created_at.asc() if query.sort_dir == "asc" else model.created_at.desc()
    )
    records = list(
        db.scalars(
            select(model)
            .where(*conditions)
            .order_by(order, model.id.asc())
            .offset(page_query.offset)
            .limit(page_query.per_page)
        ).all()
    )
    return records, meta


def _order_rows(db: Session, query: ListQuery) -> tuple[list, list, PageMeta]:
    columns = [
        ("Order", "order"),
        ("Type", "type"),
        ("Status", "__status"),
        ("Created", "created"),
    ]
    pattern = literal_contains_pattern(query.search[:120]) if query.search else None
    records, meta = _page_records(
        db,
        ServiceOrder,
        query,
        cast(ServiceOrder.id, String).ilike(pattern, escape="\\") if pattern else None,
    )
    rows = [
        {
            "id": str(o.id),
            "order": str(o.id)[:8],
            "type": getattr(o.order_type, "value", None) or "—",
            "status": service_order_status_presentation(o.status),
            "created": _dt(o.created_at),
        }
        for o in records
    ]
    return columns, rows, meta


def _run_rows(db: Session, query: ListQuery) -> tuple[list, list, PageMeta]:
    columns = [
        ("Run", "run"),
        ("Status", "__status"),
        ("Started", "started"),
        ("Error", "error"),
    ]
    pattern = literal_contains_pattern(query.search[:120]) if query.search else None
    records, meta = _page_records(
        db,
        ProvisioningRun,
        query,
        or_(
            cast(ProvisioningRun.id, String).ilike(pattern, escape="\\"),
            ProvisioningRun.error_message.ilike(pattern, escape="\\"),
        )
        if pattern
        else None,
    )
    rows = []
    for r in records:
        err = r.error_message or ""
        rows.append(
            {
                "id": str(r.id),
                "run": str(r.id)[:8],
                "status": provisioning_run_status_presentation(r.status),
                "started": _dt(r.started_at),
                "error": (err[:60] + "…") if len(err) > 60 else (err or "—"),
            }
        )
    return columns, rows, meta


def _task_rows(db: Session, query: ListQuery) -> tuple[list, list, PageMeta]:
    columns = [
        ("Task", "name"),
        ("Status", "__status"),
        ("Assigned", "assigned"),
        ("Created", "created"),
    ]
    pattern = literal_contains_pattern(query.search[:120]) if query.search else None
    records, meta = _page_records(
        db,
        ProvisioningTask,
        query,
        or_(
            ProvisioningTask.name.ilike(pattern, escape="\\"),
            ProvisioningTask.assigned_to.ilike(pattern, escape="\\"),
        )
        if pattern
        else None,
    )
    rows = [
        {
            "id": str(t.id),
            "name": t.name,
            "status": provisioning_task_status_presentation(t.status),
            "assigned": t.assigned_to or "—",
            "created": _dt(t.created_at),
        }
        for t in records
    ]
    return columns, rows, meta


def _appointment_rows(db: Session, query: ListQuery) -> tuple[list, list, PageMeta]:
    columns = [
        ("Appointment", "appt"),
        ("Status", "__status"),
        ("Technician", "tech"),
        ("Scheduled", "scheduled"),
    ]
    pattern = literal_contains_pattern(query.search[:120]) if query.search else None
    records, meta = _page_records(
        db,
        InstallAppointment,
        query,
        or_(
            cast(InstallAppointment.id, String).ilike(pattern, escape="\\"),
            InstallAppointment.technician.ilike(pattern, escape="\\"),
        )
        if pattern
        else None,
    )
    rows = []
    for a in records:
        tech = a.technician or ("Self-install" if a.is_self_install else "—")
        rows.append(
            {
                "id": str(a.id),
                "appt": str(a.id)[:8],
                "status": appointment_status_presentation(a.status),
                "tech": tech,
                "scheduled": _dt(a.scheduled_start),
            }
        )
    return columns, rows, meta


_DISPATCH = {
    "orders": _order_rows,
    "runs": _run_rows,
    "tasks": _task_rows,
    "appointments": _appointment_rows,
}


def provisioning_ledger_data(
    db: Session, facet: str = "orders", *, list_query: ListQuery | None = None
) -> dict:
    """Return the ledger page data for one provisioning facet (from its owner)."""
    facet = facet if facet in _VALID else "orders"
    query = list_query or PROVISIONING_LEDGER_LIST.build_query(
        search=None, filters={"facet": facet}
    )
    if query.definition != PROVISIONING_LEDGER_LIST:
        raise ValueError("Provisioning ledger list definition is required")
    facet = query.filter_value("facet") or "orders"
    if facet not in _VALID:
        raise ValueError("Unsupported provisioning facet")
    selected_status = query.filter_value("status")
    if selected_status:
        try:
            _STATUS_ENUM[facet](selected_status)
        except ValueError as exc:
            raise ValueError("Unsupported provisioning status") from exc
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
        "status_options": [
            {"value": status.value, "label": status.value.replace("_", " ").title()}
            for status in _STATUS_ENUM[facet]
        ],
        "detail_base": "",
    }
