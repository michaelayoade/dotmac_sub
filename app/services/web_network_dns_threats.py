"""Service helpers for admin DNS threat monitoring routes."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, inspect, or_
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.models.network_monitoring import (
    DnsThreatAction,
    DnsThreatEvent,
    DnsThreatSeverity,
    NetworkDevice,
    PopSite,
)
from app.models.subscriber import Subscriber
from app.services.audit_helpers import log_audit_event
from app.services.common import coerce_uuid, validate_enum
from app.services.list_query import (
    ListDefinition,
    ListFieldDefinition,
    ListQuery,
    PageMeta,
)

logger = logging.getLogger(__name__)

DNS_THREATS_LIST = ListDefinition(
    key="dns-threats",
    fields=(
        ListFieldDefinition("occurred_at", "Time", sortable=True),
        ListFieldDefinition("queried_domain", "Domain", searchable=True, sortable=True),
        ListFieldDefinition("severity", "Severity", filterable=True, sortable=True),
        ListFieldDefinition("action", "Action", filterable=True, sortable=True),
        ListFieldDefinition("subscriber_id", "Subscriber", filterable=True),
        ListFieldDefinition("network_device_id", "Device", filterable=True),
    ),
    default_sort="occurred_at",
)


@dataclass(frozen=True, slots=True)
class DnsThreatStats:
    total: int
    blocked: int
    critical: int
    high: int


@dataclass(frozen=True, slots=True)
class DnsThreatPage:
    events: tuple[DnsThreatEvent, ...]
    stats: DnsThreatStats
    list_query: ListQuery
    page_meta: PageMeta
    schema_missing: bool = False

    def to_context(self, db: Session) -> dict[str, object]:
        return {
            "events": self.events,
            "stats": self.stats,
            "list_query": self.list_query,
            "page_meta": self.page_meta,
            "filters": {
                "search": self.list_query.search or "",
                **{
                    key: self.list_query.filter_value(key) or ""
                    for key in self.list_query.definition.filterable_keys
                },
            },
            "schema_missing": self.schema_missing,
            **event_form_reference_data(db),
        }


@dataclass
class DnsThreatFormResult:
    event: DnsThreatEvent | None = None
    form_model: dict[str, object] | None = None
    error: str | None = None


def _actor_id_from_request(request: Request | None) -> str | None:
    if request is None:
        return None
    from app.services import web_admin as web_admin_service

    return web_admin_service.get_actor_id(request)


def _log_dns_threat_audit(
    db: Session,
    *,
    request: Request | None,
    action: str,
    entity_id: object,
    metadata: dict[str, object] | None = None,
) -> None:
    if request is None:
        return
    log_audit_event(
        db=db,
        request=request,
        action=action,
        entity_type="dns_threat",
        entity_id=str(entity_id),
        actor_id=_actor_id_from_request(request),
        metadata=metadata,
    )


def _dns_threat_table_exists(db: Session) -> bool:
    return inspect(db.bind).has_table("dns_threat_events")


def _parse_float(raw: str | None) -> float | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def parse_event_form(form) -> dict[str, object]:
    occurred_raw = str(form.get("occurred_at") or "").strip()
    occurred_at = datetime.now(UTC)
    if occurred_raw:
        try:
            parsed = datetime.fromisoformat(occurred_raw)
            occurred_at = parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
        except ValueError:
            occurred_at = datetime.now(UTC)

    return {
        "subscriber_id": str(form.get("subscriber_id") or "").strip() or None,
        "network_device_id": str(form.get("network_device_id") or "").strip() or None,
        "pop_site_id": str(form.get("pop_site_id") or "").strip() or None,
        "queried_domain": str(form.get("queried_domain") or "").strip(),
        "query_type": str(form.get("query_type") or "").strip() or None,
        "source_ip": str(form.get("source_ip") or "").strip() or None,
        "destination_ip": str(form.get("destination_ip") or "").strip() or None,
        "threat_category": str(form.get("threat_category") or "").strip() or None,
        "threat_feed": str(form.get("threat_feed") or "").strip() or None,
        "severity": str(form.get("severity") or DnsThreatSeverity.medium.value).strip(),
        "action": str(form.get("action") or DnsThreatAction.blocked.value).strip(),
        "confidence_score": _parse_float(form.get("confidence_score")),
        "occurred_at": occurred_at,
        "notes": str(form.get("notes") or "").strip() or None,
    }


def validate_event_values(values: dict[str, object]) -> str | None:
    domain = str(values.get("queried_domain") or "").strip()
    if not domain:
        return "Queried domain is required."
    score = values.get("confidence_score")
    if score is not None and (score < 0 or score > 100):
        return "Confidence score must be between 0 and 100."
    return None


def event_form_reference_data(db: Session) -> dict[str, object]:
    subscribers = (
        db.query(Subscriber)
        .order_by(Subscriber.first_name.asc(), Subscriber.last_name.asc())
        .limit(500)
        .all()
    )
    devices = (
        db.query(NetworkDevice).order_by(NetworkDevice.name.asc()).limit(500).all()
    )
    pop_sites = db.query(PopSite).order_by(PopSite.name.asc()).limit(500).all()
    return {
        "subscribers": subscribers,
        "devices": devices,
        "pop_sites": pop_sites,
        "severities": [item.value for item in DnsThreatSeverity],
        "actions": [item.value for item in DnsThreatAction],
    }


def create_event(db: Session, values: dict[str, object]) -> DnsThreatEvent:
    if not _dns_threat_table_exists(db):
        raise RuntimeError(
            "DNS threat event storage is not available yet. Apply the database migration first."
        )

    payload = dict(values)
    for field in ("subscriber_id", "network_device_id", "pop_site_id"):
        if payload.get(field):
            payload[field] = coerce_uuid(str(payload[field]))
    payload["severity"] = validate_enum(
        str(payload.get("severity") or "medium"), DnsThreatSeverity, "severity"
    )
    payload["action"] = validate_enum(
        str(payload.get("action") or "blocked"), DnsThreatAction, "action"
    )
    event = DnsThreatEvent(**payload)
    db.add(event)
    db.commit()
    db.refresh(event)
    return event


def create_event_from_values(
    db: Session, values: dict[str, object], *, request: Request | None = None
) -> DnsThreatFormResult:
    error = validate_event_values(values)
    if error:
        return DnsThreatFormResult(form_model=dict(values), error=error)
    try:
        event = create_event(db, values)
    except Exception as exc:
        return DnsThreatFormResult(form_model=dict(values), error=str(exc))

    _log_dns_threat_audit(
        db,
        request=request,
        action="create",
        entity_id=event.id,
        metadata={
            "queried_domain": event.queried_domain,
            "severity": event.severity.value,
            "action": event.action.value,
        },
    )
    return DnsThreatFormResult(event=event)


def list_page_data(db: Session, *, list_query: ListQuery) -> DnsThreatPage:
    """Apply search and filters before exact counts and one bounded row page."""
    if list_query.definition != DNS_THREATS_LIST:
        raise ValueError("DNS threats list definition is required")
    empty = DnsThreatStats(total=0, blocked=0, critical=0, high=0)
    if not _dns_threat_table_exists(db):
        return DnsThreatPage(
            events=(),
            stats=empty,
            list_query=list_query.with_page(1),
            page_meta=PageMeta.from_query(list_query, 0),
            schema_missing=True,
        )

    query = db.query(DnsThreatEvent)
    if severity := list_query.filter_value("severity"):
        query = query.filter(DnsThreatEvent.severity == DnsThreatSeverity(severity))
    if action := list_query.filter_value("action"):
        query = query.filter(DnsThreatEvent.action == DnsThreatAction(action))
    if subscriber_id := list_query.filter_value("subscriber_id"):
        query = query.filter(DnsThreatEvent.subscriber_id == coerce_uuid(subscriber_id))
    if device_id := list_query.filter_value("network_device_id"):
        query = query.filter(DnsThreatEvent.network_device_id == coerce_uuid(device_id))
    if list_query.search:
        escaped = (
            list_query.search.replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        pattern = f"%{escaped}%"
        query = query.filter(
            or_(
                DnsThreatEvent.queried_domain.ilike(pattern, escape="\\"),
                DnsThreatEvent.threat_category.ilike(pattern, escape="\\"),
                DnsThreatEvent.threat_feed.ilike(pattern, escape="\\"),
                DnsThreatEvent.source_ip.ilike(pattern, escape="\\"),
                DnsThreatEvent.destination_ip.ilike(pattern, escape="\\"),
                DnsThreatEvent.subscriber.has(
                    (Subscriber.first_name + " " + Subscriber.last_name).ilike(
                        pattern, escape="\\"
                    )
                ),
            )
        )

    try:
        total, blocked, critical, high = query.with_entities(
            func.count(DnsThreatEvent.id),
            func.count(DnsThreatEvent.id).filter(
                DnsThreatEvent.action == DnsThreatAction.blocked
            ),
            func.count(DnsThreatEvent.id).filter(
                DnsThreatEvent.severity == DnsThreatSeverity.critical
            ),
            func.count(DnsThreatEvent.id).filter(
                DnsThreatEvent.severity == DnsThreatSeverity.high
            ),
        ).one()
        stats = DnsThreatStats(
            total=int(total or 0),
            blocked=int(blocked or 0),
            critical=int(critical or 0),
            high=int(high or 0),
        )
        page_meta = PageMeta.from_query(list_query, stats.total)
        effective_query = list_query.with_page(page_meta.page)
        sort_columns = {
            "occurred_at": DnsThreatEvent.occurred_at,
            "queried_domain": DnsThreatEvent.queried_domain,
            "severity": DnsThreatEvent.severity,
            "action": DnsThreatEvent.action,
        }
        sort_column = sort_columns[effective_query.sort_by]
        direction = (
            sort_column.asc()
            if effective_query.sort_dir == "asc"
            else sort_column.desc()
        )
        events = tuple(
            query.order_by(direction, DnsThreatEvent.id.desc())
            .limit(effective_query.per_page)
            .offset(effective_query.offset)
            .all()
        )
    except ProgrammingError:
        logger.exception("dns_threat_events query failed")
        db.rollback()
        return DnsThreatPage(
            events=(),
            stats=empty,
            list_query=list_query.with_page(1),
            page_meta=PageMeta.from_query(list_query, 0),
            schema_missing=True,
        )

    return DnsThreatPage(
        events=events,
        stats=stats,
        list_query=effective_query,
        page_meta=page_meta,
    )
