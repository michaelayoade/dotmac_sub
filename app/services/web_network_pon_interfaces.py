"""Admin web helpers for the PON interfaces snapshot page."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import TypedDict
from urllib.parse import urlencode

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.network import OLTDevice, OntAssignment, PonPort
from app.models.network_monitoring import (
    DeviceInterface,
    InterfaceStatus,
    NetworkDevice,
)
from app.schemas.status_presentation import StatusTone
from app.services.common import coerce_uuid
from app.services.list_query import (
    ListDefinition,
    ListFieldDefinition,
    ListQuery,
    PageMeta,
)
from app.services.ui_contracts import Kpi, StateValue

_PON_TOKENS = ("pon", "gpon", "epon", "xgpon", "xgs")
_ALIAS_PREFIX = "[[alias:"
_ALIAS_SUFFIX = "]]"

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


class PonInterfacesPageData(TypedDict):
    filters: dict[str, str]
    stats: dict[str, int]
    pon_kpis: dict[str, Kpi]
    rows: list[dict[str, object]]
    olts: list[dict[str, str]]
    list_query: ListQuery
    page_meta: PageMeta


def _is_pon_like(text: str | None) -> bool:
    lowered = str(text or "").lower()
    return any(token in lowered for token in _PON_TOKENS)


def _extract_pon_hint(value: str | None) -> str | None:
    if not value:
        return None
    match = re.search(r"(\d+/\d+/\d+)", str(value).strip())
    if match:
        return match.group(1)
    return None


def _normalize_pon_key(value: str | None) -> str:
    text = str(value or "").strip()
    hint = _extract_pon_hint(text)
    if hint:
        return hint.lower()
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def _resolve_monitoring_devices(
    db: Session, olts: list[OLTDevice]
) -> dict[str, NetworkDevice]:
    ips = {str(olt.mgmt_ip).strip() for olt in olts if olt.mgmt_ip}
    hostnames = {str(olt.hostname).strip().lower() for olt in olts if olt.hostname}
    names = {str(olt.name).strip().lower() for olt in olts if olt.name}
    if not (ips or hostnames or names):
        return {}
    devices = list(
        db.scalars(
            select(NetworkDevice).where(
                NetworkDevice.is_active.is_(True),
                or_(
                    NetworkDevice.mgmt_ip.in_(ips),
                    func.lower(NetworkDevice.hostname).in_(hostnames),
                    func.lower(NetworkDevice.name).in_(names),
                ),
            )
        ).all()
    )
    by_ip = {
        str(device.mgmt_ip).strip(): device
        for device in devices
        if getattr(device, "mgmt_ip", None)
    }
    by_hostname = {
        str(device.hostname).strip().lower(): device
        for device in devices
        if getattr(device, "hostname", None)
    }
    by_name = {
        str(device.name).strip().lower(): device
        for device in devices
        if getattr(device, "name", None)
    }

    resolved: dict[str, NetworkDevice] = {}
    for olt in olts:
        device = None
        mgmt_ip = str(getattr(olt, "mgmt_ip", "") or "").strip()
        hostname = str(getattr(olt, "hostname", "") or "").strip().lower()
        name = str(getattr(olt, "name", "") or "").strip().lower()
        if mgmt_ip:
            device = by_ip.get(mgmt_ip)
        if device is None and hostname:
            device = by_hostname.get(hostname)
        if device is None and name:
            device = by_name.get(name)
        if device is not None:
            resolved[str(olt.id)] = device
    return resolved


def _load_monitoring_interfaces(
    db: Session,
    monitoring_devices: dict[str, NetworkDevice],
) -> dict[str, list[DeviceInterface]]:
    device_ids = [device.id for device in monitoring_devices.values()]
    if not device_ids:
        return {}
    interfaces = list(
        db.scalars(
            select(DeviceInterface)
            .where(
                DeviceInterface.device_id.in_(device_ids),
                or_(
                    *(
                        column.ilike(f"%{token}%")
                        for column in (
                            DeviceInterface.name,
                            DeviceInterface.description,
                        )
                        for token in _PON_TOKENS
                    )
                ),
            )
            .order_by(DeviceInterface.name.asc())
        ).all()
    )
    grouped: dict[str, list[DeviceInterface]] = defaultdict(list)
    for iface in interfaces:
        if _is_pon_like(f"{iface.name or ''} {iface.description or ''}"):
            grouped[str(iface.device_id)].append(iface)
    return grouped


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


def _row_matches_search(row: dict[str, object], search: str) -> bool:
    haystack = " ".join(
        str(row.get(key) or "")
        for key in ("olt_name", "olt_ip", "name", "alias", "description", "status")
    ).lower()
    return search.lower() in haystack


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

    olt_stmt = (
        select(OLTDevice)
        .where(OLTDevice.is_active.is_(True))
        .order_by(OLTDevice.name.asc())
    )
    if filters["olt_id"]:
        olt_stmt = olt_stmt.where(OLTDevice.id == coerce_uuid(filters["olt_id"]))
    olts = list(db.scalars(olt_stmt).all())
    olts_by_id = {str(olt.id): olt for olt in olts}

    port_stmt = (
        select(PonPort)
        .where(PonPort.is_active.is_(True))
        .order_by(PonPort.olt_id.asc(), PonPort.name.asc())
    )
    if filters["olt_id"]:
        port_stmt = port_stmt.where(PonPort.olt_id == coerce_uuid(filters["olt_id"]))
    pon_ports = list(db.scalars(port_stmt).all())

    missing_olt_ids = {
        port.olt_id for port in pon_ports if str(port.olt_id) not in olts_by_id
    }
    if missing_olt_ids:
        for missing_olt in db.scalars(
            select(OLTDevice).where(
                OLTDevice.id.in_(missing_olt_ids), OLTDevice.is_active.is_(True)
            )
        ).all():
            olts.append(missing_olt)
            olts_by_id[str(missing_olt.id)] = missing_olt

    monitoring_devices = _resolve_monitoring_devices(db, olts)
    monitoring_interfaces = _load_monitoring_interfaces(db, monitoring_devices)

    assignment_stmt = (
        select(OntAssignment.pon_port_id, func.count(OntAssignment.id))
        .join(PonPort, PonPort.id == OntAssignment.pon_port_id)
        .where(OntAssignment.active.is_(True), PonPort.is_active.is_(True))
        .group_by(OntAssignment.pon_port_id)
    )
    if filters["olt_id"]:
        assignment_stmt = assignment_stmt.where(
            PonPort.olt_id == coerce_uuid(filters["olt_id"])
        )
    assignment_counts = {
        str(port_id): int(count) for port_id, count in db.execute(assignment_stmt)
    }

    rows: list[dict[str, object]] = []
    matched_monitoring_keys: set[tuple[str, str]] = set()

    interfaces_by_olt: dict[str, list[DeviceInterface]] = defaultdict(list)
    interface_by_pon_key: dict[str, dict[str, DeviceInterface]] = defaultdict(dict)
    for olt_key, device in monitoring_devices.items():
        interfaces_by_olt[olt_key] = monitoring_interfaces.get(str(device.id), [])
        for iface in interfaces_by_olt[olt_key]:
            key = _normalize_pon_key(iface.name)
            if key:
                interface_by_pon_key[olt_key].setdefault(key, iface)

    for port in pon_ports:
        olt = olts_by_id.get(str(port.olt_id))
        port_key = _normalize_pon_key(port.name)
        iface_match = interface_by_pon_key.get(str(port.olt_id), {}).get(port_key)
        if iface_match and port_key:
            matched_monitoring_keys.add((str(port.olt_id), port_key))

        status_value = (
            iface_match.status.value
            if iface_match and iface_match.status
            else InterfaceStatus.unknown.value
        )
        row = {
            "kind": "modeled",
            "pon_port_id": str(port.id),
            "olt_id": str(port.olt_id),
            "olt_name": getattr(olt, "name", "Unknown OLT"),
            "olt_ip": getattr(olt, "mgmt_ip", None),
            "name": port.name,
            "alias": parse_pon_port_notes(getattr(port, "notes", None))[0],
            "description": (iface_match.description if iface_match else None)
            or parse_pon_port_notes(getattr(port, "notes", None))[1],
            "status": status_value,
            "status_label": _status_label(status_value),
            "status_state": _status_state(
                status_value, monitoring_seen=iface_match is not None
            ),
            "subscriber_count": assignment_counts.get(str(port.id), 0),
            "monitoring_seen": iface_match is not None,
            "onts_url": f"/admin/network/onts?olt_id={port.olt_id}&pon_port_id={port.id}",
        }
        rows.append(row)

    for olt_key, interfaces in interfaces_by_olt.items():
        olt = olts_by_id.get(olt_key)
        for iface in interfaces:
            iface_key = _normalize_pon_key(iface.name)
            if iface_key and (olt_key, iface_key) in matched_monitoring_keys:
                continue
            rows.append(
                {
                    "kind": "discovered",
                    "pon_port_id": None,
                    "olt_id": olt_key,
                    "olt_name": getattr(olt, "name", "Unknown OLT"),
                    "olt_ip": getattr(olt, "mgmt_ip", None),
                    "name": iface.name,
                    "alias": None,
                    "description": iface.description,
                    "status": iface.status.value
                    if iface.status
                    else InterfaceStatus.unknown.value,
                    "status_label": _status_label(
                        iface.status.value
                        if iface.status
                        else InterfaceStatus.unknown.value
                    ),
                    "status_state": _status_state(
                        iface.status.value
                        if iface.status
                        else InterfaceStatus.unknown.value,
                        monitoring_seen=True,
                    ),
                    "subscriber_count": 0,
                    "monitoring_seen": True,
                    "onts_url": f"/admin/network/onts?olt_id={olt_key}&pon_hint={_extract_pon_hint(iface.name) or iface.name}",
                }
            )

    # The summary tiles count the search + OLT cohort, BEFORE the status/aliased
    # narrowing, so each KPI figure matches exactly the rows its cohort_url
    # drills into (KPI-parity). The table itself still applies every filter.
    if filters["search"]:
        rows = [row for row in rows if _row_matches_search(row, filters["search"])]
    if filters["olt_id"]:
        rows = [row for row in rows if row.get("olt_id") == filters["olt_id"]]
    scope_rows = rows

    table_rows = scope_rows
    if filters["status"] in {"up", "down", "unknown"}:
        table_rows = [
            row for row in table_rows if row.get("status") == filters["status"]
        ]
    if filters["aliased"]:
        table_rows = [row for row in table_rows if row.get("alias")]
    rows = list(table_rows)

    rows.sort(
        key=lambda row: (
            str(row.get("olt_name") or "").lower(),
            0 if row.get("kind") == "modeled" else 1,
            0 if row.get("alias") else 1,
            str(row.get("alias") or "").lower(),
            str(row.get("name") or "").lower(),
        )
    )
    if effective_query.sort_by != "olt_name" or effective_query.sort_dir != "asc":
        sort_key = effective_query.sort_by
        rows.sort(
            key=lambda row: (
                int(str(row.get(sort_key) or 0))
                if sort_key == "subscriber_count"
                else str(row.get(sort_key) or "").lower()
            ),
            reverse=effective_query.sort_dir == "desc",
        )
    page_meta = PageMeta.from_query(effective_query, len(rows))
    effective_query = effective_query.with_page(page_meta.page)
    rows = rows[
        effective_query.offset : effective_query.offset + effective_query.per_page
    ]

    stats = {
        "total": len(scope_rows),
        "up": sum(1 for row in scope_rows if row.get("status") == "up"),
        "down": sum(1 for row in scope_rows if row.get("status") == "down"),
        "unknown": sum(1 for row in scope_rows if row.get("status") == "unknown"),
        "aliased": sum(1 for row in scope_rows if row.get("alias")),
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

    olt_options = [
        {"id": str(olt.id), "name": olt.name}
        for olt in sorted(olts_by_id.values(), key=lambda item: item.name.lower())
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
