"""Admin web helpers for the PON interfaces snapshot page."""

from __future__ import annotations

import re
from typing import TypedDict
from urllib.parse import urlencode

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.network import OLTDevice, PonPort
from app.models.network_monitoring import (
    InterfaceStatus,
)
from app.schemas.status_presentation import StatusTone
from app.services.common import coerce_uuid
from app.services.list_query import (
    ListQuery,
    PageMeta,
)
from app.services.network.pon_snapshot import PON_INTERFACES_LIST, PonSnapshotQuery
from app.services.network.pon_snapshot import page as snapshot_page
from app.services.ui_contracts import Kpi, StateValue

_ALIAS_PREFIX = "[[alias:"
_ALIAS_SUFFIX = "]]"


class PonInterfacesPageData(TypedDict):
    filters: dict[str, str]
    stats: dict[str, int]
    pon_kpis: dict[str, Kpi]
    rows: list[dict[str, object]]
    olts: list[dict[str, str]]
    list_query: ListQuery
    page_meta: PageMeta


def _extract_pon_hint(value: str | None) -> str | None:
    if not value:
        return None
    match = re.search(r"(\d+/\d+/\d+)", str(value).strip())
    if match:
        return match.group(1)
    return None


def _status_label(status: str) -> str:
    return {
        "up": "Up",
        "down": "Down",
        "unknown": "Unknown",
    }.get(status, "Unknown")


def _status_state(status_value: str, *, monitoring_seen: bool) -> StateValue:
    """Project a row's PON status as self-describing state.

    A modeled port monitoring has never observed carries no truth to render, so
    it becomes ``unknown`` (placeholder) instead of a made-up "Unknown" reading;
    an actually observed up/down/unknown value is present.
    """
    if status_value == InterfaceStatus.unknown.value and not monitoring_seen:
        return StateValue.unknown()
    return StateValue.present(_status_label(status_value))


def _pon_cohort_url(
    *,
    search: str | None,
    olt_id: str | None,
    status: str | None = None,
    aliased: bool = False,
) -> str:
    """Drill-down to the PON list filtered to exactly the cohort a KPI counts.

    The owner supplies this so a summary tile and the rows it summarises can
    never diverge (KPI-parity rule): the active search/OLT filters travel with
    the link and only ``status``/``aliased`` narrow it to the tile's slice.
    """
    params = {
        "search": search or None,
        "olt_id": olt_id or None,
        "status": status,
        "aliased": "1" if aliased else None,
    }
    query = urlencode({key: value for key, value in params.items() if value})
    return "/admin/network/pon-interfaces" + (f"?{query}" if query else "")


def parse_pon_port_notes(notes: str | None) -> tuple[str | None, str | None]:
    """Extract alias metadata from notes while preserving user-facing notes text."""
    text = str(notes or "").strip()
    if not text:
        return None, None

    alias: str | None = None
    cleaned_lines: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(_ALIAS_PREFIX) and stripped.endswith(_ALIAS_SUFFIX):
            alias_value = stripped[len(_ALIAS_PREFIX) : -len(_ALIAS_SUFFIX)].strip()
            alias = alias_value or None
            continue
        cleaned_lines.append(line)

    cleaned = "\n".join(cleaned_lines).strip() or None
    return alias, cleaned


def merge_pon_port_notes(notes: str | None, alias: str | None) -> str | None:
    """Persist alias metadata in notes without losing the existing freeform notes body."""
    _existing_alias, cleaned_notes = parse_pon_port_notes(notes)
    parts: list[str] = []
    if cleaned_notes:
        parts.append(cleaned_notes)
    alias_text = (alias or "").strip()
    if alias_text:
        parts.append(f"{_ALIAS_PREFIX}{alias_text}{_ALIAS_SUFFIX}")
    merged = "\n".join(parts).strip()
    return merged or None


def build_page_data(
    db: Session,
    *,
    search: str | None = None,
    status: str | None = None,
    olt_id: str | None = None,
    aliased: str | None = None,
    list_query: ListQuery | None = None,
) -> PonInterfacesPageData:
    effective_query = list_query or PON_INTERFACES_LIST.build_query(
        search=search,
        filters={"status": status, "olt_id": olt_id, "aliased": aliased},
    )
    if effective_query.definition != PON_INTERFACES_LIST:
        raise ValueError("PON interfaces list definition is required")
    filters = {
        "search": effective_query.search or "",
        "status": effective_query.filter_value("status") or "",
        "olt_id": effective_query.filter_value("olt_id") or "",
        "aliased": effective_query.filter_value("aliased") or "",
    }
    if filters["status"] and filters["status"] not in {"up", "down", "unknown"}:
        raise ValueError("Unsupported PON status")
    if filters["aliased"] and filters["aliased"] != "1":
        raise ValueError("Unsupported PON alias filter")

    result = snapshot_page(
        db=db,
        query=PonSnapshotQuery(
            list_query=effective_query,
            olt_id=coerce_uuid(filters["olt_id"]) if filters["olt_id"] else None,
        ),
    )
    effective_query, page_meta = result.list_query, result.page_meta
    rows: list[dict[str, object]] = []
    for item in result.rows:
        olt_key = str(item.olt_id)
        rows.append(
            {
                "kind": item.kind,
                "pon_port_id": str(item.pon_port_id) if item.pon_port_id else None,
                "olt_id": olt_key,
                "olt_name": item.olt_name,
                "olt_ip": item.olt_ip,
                "name": item.name,
                "alias": item.alias,
                "description": item.description,
                "status": item.status,
                "status_label": _status_label(item.status),
                "status_state": _status_state(
                    item.status, monitoring_seen=item.monitoring_seen
                ),
                "subscriber_count": item.subscriber_count,
                "monitoring_seen": item.monitoring_seen,
                "onts_url": (
                    f"/admin/network/onts?olt_id={olt_key}&pon_port_id={item.pon_port_id}"
                    if item.pon_port_id
                    else f"/admin/network/onts?olt_id={olt_key}&pon_hint={_extract_pon_hint(item.name) or item.name}"
                ),
            }
        )
    stats = {
        "total": result.totals.total,
        "up": result.totals.up,
        "down": result.totals.down,
        "unknown": result.totals.unknown,
        "aliased": result.totals.aliased,
    }

    filter_search = filters["search"] or None
    filter_olt = filters["olt_id"] or None
    pon_kpis = {
        "total": Kpi(
            label="Total",
            value=StateValue.present(stats["total"]),
            cohort_url=_pon_cohort_url(search=filter_search, olt_id=filter_olt),
        ),
        "up": Kpi(
            label="Up",
            value=StateValue.present(stats["up"]),
            cohort_url=_pon_cohort_url(
                search=filter_search, olt_id=filter_olt, status="up"
            ),
            tone=StatusTone.positive,
        ),
        "down": Kpi(
            label="Down",
            value=StateValue.present(stats["down"]),
            cohort_url=_pon_cohort_url(
                search=filter_search, olt_id=filter_olt, status="down"
            ),
            tone=StatusTone.negative,
        ),
        "unknown": Kpi(
            label="Unknown",
            value=StateValue.present(stats["unknown"]),
            cohort_url=_pon_cohort_url(
                search=filter_search, olt_id=filter_olt, status="unknown"
            ),
        ),
        "aliased": Kpi(
            label="Aliased",
            value=StateValue.present(stats["aliased"]),
            cohort_url=_pon_cohort_url(
                search=filter_search, olt_id=filter_olt, aliased=True
            ),
            tone=StatusTone.info,
        ),
    }

    # Explicit legacy filter options; scalar labels only, no device enrichment.
    options = select(OLTDevice.id, OLTDevice.name).where(OLTDevice.is_active.is_(True))
    if filters["olt_id"]:
        options = options.where(OLTDevice.id == coerce_uuid(filters["olt_id"]))
    olt_options = [
        {"id": str(row.id), "name": row.name}
        for row in db.execute(
            options.order_by(func.lower(OLTDevice.name), OLTDevice.id)
        )
    ]

    return {
        "filters": filters,
        "stats": stats,
        "pon_kpis": pon_kpis,
        "rows": rows,
        "olts": olt_options,
        "list_query": effective_query,
        "page_meta": page_meta,
    }


def save_alias(
    db: Session,
    *,
    olt_id: str,
    interface_name: str,
    alias: str | None,
    pon_port_id: str | None = None,
) -> PonPort:
    alias_text = (alias or "").strip() or None
    interface_name = (interface_name or "").strip()
    if not interface_name:
        raise HTTPException(status_code=400, detail="Interface name is required")

    port: PonPort | None = None
    if pon_port_id:
        port = db.get(PonPort, coerce_uuid(pon_port_id))
        if port is not None and str(port.olt_id) != str(coerce_uuid(olt_id)):
            raise HTTPException(
                status_code=400,
                detail="PON port does not belong to the selected OLT",
            )
        if port is not None and not bool(getattr(port, "is_active", True)):
            raise HTTPException(
                status_code=400,
                detail="PON port is inactive",
            )
        if port is not None and str(getattr(port, "name", "") or "") != interface_name:
            raise HTTPException(
                status_code=400,
                detail="PON port does not match the submitted interface name",
            )
    if port is None:
        port = db.scalars(
            select(PonPort).where(
                PonPort.olt_id == coerce_uuid(olt_id),
                PonPort.name == interface_name,
                PonPort.is_active.is_(True),
            )
        ).first()
    if port is None:
        raise HTTPException(
            status_code=409,
            detail=(
                "PON interface is not modeled as an active port; review the PON "
                "inventory before editing metadata"
            ),
        )

    port.notes = merge_pon_port_notes(getattr(port, "notes", None), alias_text)

    db.commit()
    db.refresh(port)
    return port


def save_description(
    db: Session,
    *,
    olt_id: str,
    interface_name: str,
    description: str | None,
    pon_port_id: str | None = None,
) -> PonPort:
    """Save description to an already-modeled active PON port."""
    description_text = (description or "").strip() or None
    interface_name = (interface_name or "").strip()
    if not interface_name:
        raise HTTPException(status_code=400, detail="Interface name is required")

    port: PonPort | None = None
    if pon_port_id:
        port = db.get(PonPort, coerce_uuid(pon_port_id))
        if port is not None and str(port.olt_id) != str(coerce_uuid(olt_id)):
            raise HTTPException(
                status_code=400,
                detail="PON port does not belong to the selected OLT",
            )
        if port is not None and not bool(getattr(port, "is_active", True)):
            raise HTTPException(
                status_code=400,
                detail="PON port is inactive",
            )
        if port is not None and str(getattr(port, "name", "") or "") != interface_name:
            raise HTTPException(
                status_code=400,
                detail="PON port does not match the submitted interface name",
            )
    if port is None:
        port = db.scalars(
            select(PonPort).where(
                PonPort.olt_id == coerce_uuid(olt_id),
                PonPort.name == interface_name,
                PonPort.is_active.is_(True),
            )
        ).first()
    if port is None:
        raise HTTPException(
            status_code=409,
            detail=(
                "PON interface is not modeled as an active port; review the PON "
                "inventory before editing metadata"
            ),
        )

    port.description = description_text
    db.commit()
    db.refresh(port)
    return port
