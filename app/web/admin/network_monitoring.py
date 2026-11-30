"""Admin network monitoring and alarms web routes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Protocol, TypedDict
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.db import get_db
from app.services import web_network_alarm_rules as web_network_alarm_rules_service
from app.services import web_network_core_runtime as web_network_core_runtime_service
from app.services import web_network_monitoring as web_network_monitoring_service
from app.services import web_network_noc as web_network_noc_service
from app.services import web_network_noc_inspector as web_network_noc_inspector_service
from app.services.auth_dependencies import (
    can,
    require_any_permission,
    require_permission,
)
from app.services.topology.outage_console import (
    ConnectivityDurationPage,
    ConnectivityFilter,
    ConnectivityPage,
    ConnectivityScope,
    ConnectivityView,
    ScopeChoice,
)
from app.services.topology.reachability import (
    ReachabilityPageQuery,
    get_reachability_page,
)
from app.web.request_parsing import parse_form_data_sync


class DurationPageUrl(Protocol):
    def __call__(
        self,
        *,
        page: int | None = None,
        per_page: int | None = None,
        fragment: bool = False,
    ) -> str: ...


class DetectedOutagesConnectivityContext(TypedDict):
    request: Request
    scope: ConnectivityScope
    q: str
    choices: tuple[ScopeChoice, ...]
    scope_id: uuid.UUID | None
    status_filter: ConnectivityFilter
    detail: ConnectivityPage | None
    duration: ConnectivityDurationPage | None
    duration_url: DurationPageUrl | None
    connectivity_view: ConnectivityView
    can_view_tickets: bool
    per_page: int
    connectivity_full: bool


templates = Jinja2Templates(directory="templates")
router = APIRouter(prefix="/network", tags=["web-admin-network"])

OUTAGE_NOTIFY_SEND_PERMISSION = "monitoring:outage_notify:send"
DETECTED_OUTAGES_PAGE_SIZE = 50

_format_duration = web_network_core_runtime_service.format_duration
_format_bps = web_network_core_runtime_service.format_bps


def _base_context(
    request: Request, db: Session, active_page: str, active_menu: str = "network"
) -> dict:
    from app.web.admin import get_current_user, get_sidebar_stats

    return {
        "request": request,
        "active_page": active_page,
        "active_menu": active_menu,
        "current_user": get_current_user(request),
        "sidebar_stats": get_sidebar_stats(db),
    }


@router.get(
    "/topology-gaps",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def topology_gaps_page(
    request: Request,
    node_page: int = Query(1, ge=1),
    node_per_page: int = Query(50, ge=10, le=200),
    gap_page: int = Query(1, ge=1),
    gap_per_page: int = Query(50, ge=10, le=200),
    db: Session = Depends(get_db),
):
    from app.services.topology.gaps import topology_gaps

    context = _base_context(request, db, active_page="monitoring")
    context["gaps"] = topology_gaps(
        db,
        node_page=node_page,
        node_per_page=node_per_page,
        gap_page=gap_page,
        gap_per_page=gap_per_page,
    )
    return templates.TemplateResponse("admin/network/topology_gaps.html", context)


@router.get(
    "/device-status-worklist",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def device_status_worklist_page(
    request: Request,
    reason: str | None = None,
    search: str | None = None,
    page: int = Query(1, ge=1),
    per_page: int = Query(25, ge=10, le=100),
    db: Session = Depends(get_db),
):
    """Inventory-hygiene queue: devices whose admin status conflicts with what
    monitoring observes, grouped by reason and routed to an owning team.
    See docs/designs/DEVICE_OPERATIONAL_STATUS.md."""
    from app.services.device_operational_status import mismatch_worklist

    context = _base_context(request, db, active_page="monitoring")
    context["worklist"] = mismatch_worklist(
        db,
        reason=reason,
        search=search,
        page=page,
        per_page=per_page,
    )
    return templates.TemplateResponse(
        "admin/network/device_status_worklist.html", context
    )


@router.get(
    "/performance",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def performance_page(
    request: Request,
    tab: str = "wallboard",
    tier: str = "bts",
    window: str = "7d",
    db: Session = Depends(get_db),
):
    """Infrastructure performance & SLA dashboard (BTS / OLT / PON / AP).

    Three tabs: live wallboard, worst-performer ranking, SLA compliance. See
    docs/designs/INFRASTRUCTURE_SLA_PERFORMANCE.md.
    """
    from app.config import settings
    from app.services import web_network_performance as perf

    context = _base_context(request, db, active_page="monitoring")
    active_tab = tab if tab in {"wallboard", "ranking", "sla"} else "wallboard"
    context["active_tab"] = active_tab
    context["tiers"] = perf.TIERS
    context["windows"] = perf.WINDOWS
    context["sel_tier"] = tier if tier in perf.TIERS else "bts"
    context["sel_window"] = window if window in perf.WINDOWS else "7d"
    context["wallboard"] = perf.wallboard(db)
    context["sla_logging_enabled"] = bool(settings.sla_availability_log_enabled)
    if active_tab in {"ranking", "sla"}:
        context["ranking"] = perf.ranking(
            db, context["sel_tier"], context["sel_window"]
        )
    return templates.TemplateResponse("admin/network/performance/index.html", context)


@router.get(
    "/performance/trend",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def performance_trend_page(
    request: Request,
    element_type: str,
    element_id: str,
    name: str = "",
    db: Session = Depends(get_db),
):
    """Availability trend (Chart.js) for one element, from daily snapshots."""
    import uuid as _uuid

    from app.services import infrastructure_availability_snapshot as snap

    context = _base_context(request, db, active_page="monitoring")
    points: list = []
    if element_type in {"device", "pop_site", "pon_port"}:
        try:
            points = snap.trend(db, element_type, _uuid.UUID(element_id), days=365)
        except (ValueError, TypeError):
            points = []
    context["element_name"] = name or element_id
    context["element_type"] = element_type
    context["points"] = points
    return templates.TemplateResponse("admin/network/performance/trend.html", context)


@router.get(
    "/performance/export",
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def performance_export(
    tier: str = "bts",
    window: str = "7d",
    db: Session = Depends(get_db),
):
    from fastapi.responses import Response

    from app.services import web_network_performance as perf

    content = perf.build_ranking_csv(db, tier, window)
    safe_tier = tier if tier in perf.TIERS else "bts"
    safe_window = window if window in perf.WINDOWS else "7d"
    return Response(
        content=content,
        media_type="text/csv",
        headers={
            "Content-Disposition": (
                f"attachment; filename=infra_sla_{safe_tier}_{safe_window}.csv"
            )
        },
    )


@router.get(
    "/outage-impact",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def outage_impact_page(
    request: Request,
    basestation_id: str | None = None,
    node_id: str | None = None,
    fdh_id: str | None = None,
    db: Session = Depends(get_db),
):
    """Read-only outage impact preview: pick infrastructure -> affected
    active subscriptions. No incident is created (that's the outage console)."""
    import uuid as _uuid

    from app.models.network import FdhCabinet
    from app.models.network_monitoring import NetworkDevice, PopSite
    from app.services.topology.affected import (
        affected_customers,
        fdh_impact_branches,
        fdh_impact_rows,
        impact_breakdown,
        list_basestations,
        list_fdh_cabinets,
        list_network_nodes,
    )

    context = _base_context(request, db, active_page="monitoring")
    context["basestations"] = list_basestations(db)
    context["fdh_cabinets"] = list_fdh_cabinets(db)
    context["network_nodes"] = list_network_nodes(db)
    context["selected_basestation_id"] = basestation_id
    context["selected_node_id"] = node_id
    context["selected_fdh_id"] = fdh_id
    target = None
    result = None
    detailed_rows = None
    try:
        if basestation_id:
            pop = db.get(PopSite, _uuid.UUID(basestation_id))
            if pop is not None:
                target = f"Basestation: {pop.name}"
                result = affected_customers(db, basestation=pop)
        elif node_id:
            node = db.get(NetworkDevice, _uuid.UUID(node_id))
            if node is not None:
                target = f"Node: {node.name}"
                result = affected_customers(db, node=node)
        elif fdh_id:
            fdh = db.get(FdhCabinet, _uuid.UUID(fdh_id))
            if fdh is not None:
                label = fdh.code or fdh.name
                target = f"FDH Cabinet: {label}"
                result = affected_customers(db, fdh=fdh)
                detailed_rows = fdh_impact_rows(db, fdh)
    except (ValueError, TypeError):
        target = None
    context["target"] = target
    if result is not None:
        context["impact_count"] = result["count"]
        if detailed_rows is not None:
            context["impact_rows"] = detailed_rows
            context["impact_detail_mode"] = "fdh"
            context["impact_branches"] = fdh_impact_branches(detailed_rows)
        else:
            context["impact_rows"] = [
                {
                    "subscription_id": s.id,
                    "subscriber_name": (
                        f"{s.subscriber.first_name} {s.subscriber.last_name}"
                        if s.subscriber
                        else "—"
                    ),
                    "email": s.subscriber.email if s.subscriber else "",
                }
                for s in result["subscriptions"]
            ]
            context["impact_detail_mode"] = "basic"
            context["impact_branches"] = impact_breakdown(db, result)
    return templates.TemplateResponse("admin/network/outage_impact.html", context)


def _actor(request: Request) -> str | None:
    from app.web.admin import get_current_user

    user = get_current_user(request)
    if isinstance(user, dict):
        return user.get("email") or user.get("username")
    return getattr(user, "email", None) or getattr(user, "username", None)


def _cabinet_notice_context(request: Request, db: Session, fdh_id: str) -> dict | None:
    """Shared page context for the cabinet-notice console; None = unknown FDH."""
    import uuid as _uuid

    from app.models.network import FdhCabinet
    from app.services.network.outage_impact import resolve_fdh_audience

    context = _base_context(request, db, active_page="monitoring")
    try:
        fdh = db.get(FdhCabinet, _uuid.UUID(fdh_id))
    except (ValueError, TypeError):
        fdh = None
    if fdh is None:
        return None
    context["fdh"] = fdh
    context["fdh_id"] = str(fdh.id)
    context["audience"] = resolve_fdh_audience(db, fdh)
    return context


@router.get(
    "/cabinet-notice",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def cabinet_notice_page(
    request: Request,
    fdh_id: str,
    db: Session = Depends(get_db),
):
    """Draft a service notice to every active customer behind one FDH.

    Read-only entry point: shows the audience summary and the draft form.
    Nothing sends without the preview -> confirm POST flow below."""
    context = _cabinet_notice_context(request, db, fdh_id)
    if context is None:
        base = _base_context(request, db, active_page="monitoring")
        base["fdh"] = None
        return templates.TemplateResponse(
            "admin/network/cabinet_notice.html", base, status_code=404
        )
    return templates.TemplateResponse("admin/network/cabinet_notice.html", context)


@router.post(
    "/cabinet-notice",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:write"))],
)
def cabinet_notice_submit(
    request: Request,
    fdh_id: str = Form(...),
    subject: str = Form(default=""),
    body: str = Form(default=""),
    mode: str = Form(default="preview"),
    expected_count: int | None = Form(default=None),
    expected_scope_token: str | None = Form(default=None),
    expected_impact_token: str | None = Form(default=None),
    db: Session = Depends(get_db),
):
    """Preview or send a cabinet service notice.

    ``mode=preview`` classifies every distinct customer (eligible /
    missing-email / suppressed / unresolved) and binds the result into scope +
    impact tokens carried as hidden fields. ``mode=send`` recomputes the
    preview and dispatches only when both tokens and the eligible count still
    match — membership or content drift re-renders the fresh preview with a
    409 instead of sending on a stale audience. The command owner commits its
    own transaction; this adapter never commits (transaction-ownership
    contract)."""
    import uuid as _uuid

    from app.services.network.cabinet_notice import (
        CabinetNoticeConfirmation,
        CabinetNoticeDraft,
        CabinetNoticeDriftError,
        CabinetNoticeValidationError,
        preview_cabinet_notice,
        send_cabinet_notice,
    )

    context = _cabinet_notice_context(request, db, fdh_id)
    if context is None:
        return RedirectResponse("/admin/network/outage-impact", status_code=303)
    context["subject"] = subject
    context["body"] = body

    draft = CabinetNoticeDraft(fdh_id=_uuid.UUID(fdh_id), subject=subject, body=body)
    status_code = 200
    try:
        if mode == "send":
            result = send_cabinet_notice(
                db,
                draft,
                CabinetNoticeConfirmation(
                    confirmed=True,
                    expected_count=expected_count,
                    expected_scope_token=expected_scope_token,
                    expected_impact_token=expected_impact_token,
                ),
                actor=_actor(request),
            )
            context["result"] = result
        else:
            context["preview"] = preview_cabinet_notice(db, draft)
    except CabinetNoticeValidationError as exc:
        context["error"] = str(exc)
        status_code = 400
    except CabinetNoticeDriftError as exc:
        # Show the CURRENT preview next to the conflict so the operator
        # re-confirms against reality, never the stale audience.
        context["conflict"] = str(exc)
        try:
            context["preview"] = preview_cabinet_notice(db, draft)
        except CabinetNoticeValidationError as preview_exc:
            context["error"] = str(preview_exc)
        status_code = 409
    return templates.TemplateResponse(
        "admin/network/cabinet_notice.html", context, status_code=status_code
    )


@router.get(
    "/outages",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def outages_console(
    request: Request,
    error: str | None = None,
    reachability_page: int = Query(1, ge=1),
    db: Session = Depends(get_db),
):
    """Manual outage console: declare against infrastructure, list/resolve open
    incidents. No auto-detection, no notification sending."""
    from app.models.network import FdhCabinet
    from app.models.network_monitoring import NetworkDevice, PopSite
    from app.services.network.service_impact import summarize_incident_impact
    from app.services.operational_escalation_delivery import delivery_audit_for_entity
    from app.services.status_presentation import outage_status_presentation
    from app.services.topology.affected import (
        list_basestations,
        list_fdh_cabinets,
        list_network_nodes,
    )
    from app.services.topology.outage import (
        is_stale_open,
        latest_scope_revision,
        list_operator_open_incidents,
    )
    from app.services.topology.outage_tickets import infrastructure_link_for
    from app.services.topology.outage_work_order_handoff import (
        issue_action,
        list_for_incident,
        ticket_issue_action,
    )

    context = _base_context(request, db, active_page="monitoring")
    context["error"] = error
    context["ticket_notice"] = request.query_params.get("ticket")
    # Root-cause view of everything currently down: devices behind a down
    # parent are unreachable, not independent outages (one failure, not N).
    context["reachability_page_data"] = get_reachability_page(
        db, query=ReachabilityPageQuery(page=reachability_page)
    )
    context["basestations"] = list_basestations(db)
    context["fdh_cabinets"] = list_fdh_cabinets(db)
    context["network_nodes"] = list_network_nodes(db)
    rows = []
    for inc in list_operator_open_incidents(db):
        if inc.basestation_id is not None:
            pop = db.get(PopSite, inc.basestation_id)
            target = f"BTS: {pop.name}" if pop else "BTS"
        elif getattr(inc, "fdh_cabinet_id", None) is not None:
            fdh = db.get(FdhCabinet, inc.fdh_cabinet_id)
            target = f"FDH: {fdh.code or fdh.name}" if fdh else "FDH"
        elif inc.root_node_id is not None:
            node = db.get(NetworkDevice, inc.root_node_id)
            target = f"Node: {node.name}" if node else "Node"
        else:
            target = "—"
        rows.append(
            {
                "incident": inc,
                "target": target,
                "stale": is_stale_open(inc),
                "status_presentation": outage_status_presentation(inc.status),
                # Exposure vs confirmed split from network.service_impact —
                # audience membership is exposure, never automatic downtime.
                "impact": summarize_incident_impact(db, inc),
                # The one canonical infrastructure ticket, when bound.
                "infrastructure_link": infrastructure_link_for(db, inc.id),
                "ticket_issue_action": ticket_issue_action(db, inc),
                "latest_scope_revision": latest_scope_revision(db, inc.id),
                "infrastructure_work_orders": list_for_incident(db, inc.id),
                "issue_work_order_action": issue_action(
                    db, inc, actor_id=_actor_id(request)
                ),
                "issue_work_order_key": str(uuid.uuid4()),
                "delivery_audit": delivery_audit_for_entity(
                    db,
                    entity_type="outage",
                    entity_id=inc.id,
                ),
            }
        )
    context["incidents"] = rows
    return templates.TemplateResponse("admin/network/outages.html", context)


@router.get(
    "/outages/reachability",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def outage_reachability_page(
    request: Request,
    reachability_page: int = Query(1, ge=1),
    db: Session = Depends(get_db),
) -> Response:
    """Load only the root-cause table for outage console pagination."""
    page = get_reachability_page(
        db, query=ReachabilityPageQuery(page=reachability_page)
    )
    return templates.TemplateResponse(
        "admin/network/_outage_reachability.html",
        {"request": request, "reachability_page_data": page},
    )


@router.post(
    "/outages/{incident_id}/infrastructure-ticket",
    dependencies=[
        Depends(require_permission("monitoring:write")),
        Depends(require_permission("support:ticket:create")),
    ],
)
def outages_create_infrastructure_ticket(
    incident_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    """Create and bind one canonical infrastructure ticket for an outage."""
    from app.services.domain_errors import DomainError
    from app.services.owner_commands import CommandContext
    from app.services.topology.outage_work_order_handoff import (
        TICKET_CREATE_SCOPE,
        OutageInfrastructureTicketIssueCommand,
        create_infrastructure_ticket,
    )

    actor_id = _actor_id(request)
    try:
        incident_uuid = uuid.UUID(incident_id)
        if actor_id is None:
            raise ValueError("An authenticated operator is required")
        result = create_infrastructure_ticket(
            db,
            OutageInfrastructureTicketIssueCommand(
                incident_id=incident_uuid,
                actor_id=actor_id,
                permissions=frozenset({"monitoring:write", "support:ticket:create"}),
                context=CommandContext.system(
                    actor=str(actor_id),
                    scope=TICKET_CREATE_SCOPE,
                    reason="Create canonical infrastructure ticket from outage console",
                    idempotency_key=f"outage-infrastructure-ticket:{incident_uuid}",
                ),
                request_id=str(getattr(request.state, "request_id", "")),
            ),
        )
    except (ValueError, TypeError, DomainError, HTTPException) as exc:
        message = quote(str(getattr(exc, "message", exc)), safe="")
        return RedirectResponse(
            f"/admin/network/outages?error={message}", status_code=303
        )
    return RedirectResponse(
        f"/admin/network/outages?ticket={quote(str(result.ticket.number or result.ticket.id), safe='')}",
        status_code=303,
    )


@router.post(
    "/outages/{incident_id}/work-orders",
    dependencies=[
        Depends(require_permission("monitoring:write")),
        Depends(require_permission("operations:dispatch:write")),
    ],
)
def outages_issue_work_order(
    incident_id: str,
    request: Request,
    title: str = Form(...),
    reason: str = Form(...),
    description: str | None = Form(default=None),
    priority: str = Form(default="high"),
    work_type: str = Form(default="repair"),
    address: str | None = Form(default=None),
    scheduled_start: str | None = Form(default=None),
    scheduled_end: str | None = Form(default=None),
    estimated_duration_minutes: int | None = Form(default=None),
    access_notes: str | None = Form(default=None),
    expected_scope_revision_sequence: int | None = Form(default=None),
    idempotency_key: str | None = Form(default=None),
    db: Session = Depends(get_db),
):
    """Issue shared-outage field work through its owning coordinator."""
    from app.schemas.network import InfrastructureWorkOrderIssueRequest
    from app.services.domain_errors import DomainError
    from app.services.owner_commands import CommandContext
    from app.services.topology.outage_work_order_handoff import (
        HandoffActorType,
        OutageWorkOrderIssueCommand,
        issue_work_order,
    )

    actor_id = _actor_id(request)
    key = str(idempotency_key or uuid.uuid4()).strip()

    def _datetime(value: str | None) -> datetime | None:
        text = (value or "").strip()
        return datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None

    try:
        incident_uuid = uuid.UUID(incident_id)
        if actor_id is None:
            raise ValueError("An authenticated operator is required")
        payload = InfrastructureWorkOrderIssueRequest(
            title=title,
            reason=reason,
            description=description,
            priority=priority,
            work_type=work_type,
            address=address,
            scheduled_start=_datetime(scheduled_start),
            scheduled_end=_datetime(scheduled_end),
            estimated_duration_minutes=estimated_duration_minutes,
            access_notes=access_notes,
            expected_scope_revision_sequence=expected_scope_revision_sequence,
        )
        context = CommandContext.system(
            actor=str(actor_id),
            scope="network.outage_work_order:issue",
            reason=reason,
            idempotency_key=key,
        )
        issue_work_order(
            db,
            OutageWorkOrderIssueCommand(
                incident_id=incident_uuid,
                request=payload,
                actor_id=actor_id,
                actor_type=HandoffActorType.SYSTEM_USER,
                permissions=frozenset(
                    {"monitoring:write", "operations:dispatch:write"}
                ),
                context=context,
                request_id=str(context.command_id),
            ),
        )
    except (ValueError, TypeError, DomainError, HTTPException) as exc:
        message = quote(str(getattr(exc, "message", exc)), safe="")
        return RedirectResponse(
            f"/admin/network/outages?error={message}", status_code=303
        )
    return RedirectResponse("/admin/network/outages", status_code=303)


@router.post(
    "/outages/declare",
    dependencies=[Depends(require_permission("monitoring:write"))],
)
def outages_declare(
    request: Request,
    basestation_id: str | None = Form(default=None),
    node_id: str | None = Form(default=None),
    fdh_id: str | None = Form(default=None),
    note: str | None = Form(None),
    db: Session = Depends(get_db),
):
    import uuid as _uuid

    from app.models.network import FdhCabinet
    from app.models.network_monitoring import NetworkDevice, PopSite
    from app.services.topology.outage import declare_outage

    declared = False
    try:
        pop = db.get(PopSite, _uuid.UUID(basestation_id)) if basestation_id else None
    except (ValueError, TypeError):
        pop = None
    if pop is not None:
        declare_outage(db, basestation=pop, declared_by=_actor(request), note=note)
        declared = True
    if not declared:
        try:
            node = db.get(NetworkDevice, _uuid.UUID(node_id)) if node_id else None
        except (ValueError, TypeError):
            node = None
        if node is not None:
            declare_outage(db, node=node, declared_by=_actor(request), note=note)
            declared = True
    if not declared:
        try:
            fdh = db.get(FdhCabinet, _uuid.UUID(fdh_id)) if fdh_id else None
        except (ValueError, TypeError):
            fdh = None
        if fdh is not None:
            declare_outage(db, fdh=fdh, declared_by=_actor(request), note=note)
            declared = True
    if declared:
        db.commit()
    return RedirectResponse("/admin/network/outages", status_code=303)


@router.post(
    "/outages/{incident_id}/resolve",
    dependencies=[Depends(require_permission("monitoring:write"))],
)
def outages_resolve(incident_id: str, request: Request, db: Session = Depends(get_db)):
    import uuid as _uuid

    from app.services.topology.outage import resolve_outage

    try:
        resolve_outage(db, _uuid.UUID(incident_id))
        db.commit()
    except (ValueError, TypeError):
        pass
    return RedirectResponse("/admin/network/outages", status_code=303)


@router.get(
    "/detected-outages",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def detected_outages_console(
    request: Request,
    node_id: uuid.UUID | None = None,
    live: bool = False,
    incident_page: int = Query(1, ge=1, le=1000),
    scope: str = "basestation",
    q: str = Query("", max_length=80),
    scope_id: uuid.UUID | None = None,
    status_filter: str = "all",
    customer_page: int = Query(1, ge=1, le=1000),
    page: int = Query(1, ge=1, le=1000),
    per_page: int = 20,
    connectivity_view: str = "equipment",
    connectivity_full: bool = False,
    db: Session = Depends(get_db),
):
    """Classifier-driven outage console (design §P4a).

    PRIMARY source is the PERSISTED, debounced classifier incidents from the
    §7.6 reconcile loop (suspected/confirmed/clearing) — the debounced truth,
    not the raw live-computed verdict. The live P1/P2/P3 verdict is kept as a
    clearly-separate SECONDARY "candidates" view (raw, un-debounced),
    loaded after the primary view. Optional ``node_id`` drills into one
    failure domain (per-customer P2 verdicts + P3 branch alerts)."""
    from app.services.status_presentation import outage_status_presentation
    from app.services.topology.outage import (
        list_classifier_incidents,
        mttr_so_far_seconds,
    )
    from app.services.topology.outage_console import classifier_incident_locations

    context = _base_context(request, db, active_page="monitoring")

    # Primary: persisted debounced classifier incidents (newest first).
    page_size = DETECTED_OUTAGES_PAGE_SIZE
    incidents = list_classifier_incidents(
        db, limit=page_size + 1, offset=(incident_page - 1) * page_size
    )
    context["incident_has_next"] = len(incidents) > page_size
    context["incident_page"] = incident_page
    incidents = incidents[:page_size]
    locations = classifier_incident_locations(db, tuple(incidents))
    incident_rows = []
    for inc in incidents:
        location = locations[inc.id]
        incident_rows.append(
            {
                "incident": inc,
                "state": inc.status,
                "status_presentation": outage_status_presentation(inc.status),
                "detection_source": inc.detection_source,
                "affected_count": inc.affected_count,
                "confidence": inc.confidence,
                "classification": inc.classification,
                "node_name": location["node_name"],
                "basestation_name": location["basestation_name"],
                "suspected_at": inc.suspected_at,
                "confirmed_at": inc.confirmed_at,
                "mttr_so_far_seconds": mttr_so_far_seconds(inc),
            }
        )
    context["classifier_incidents"] = incident_rows

    # The persisted incident list renders first; HTMX loads the live sweep later.
    context["show_live"] = live
    if live:
        context.update(_detected_outages_live_context(db))
    context["selected_node_id"] = node_id
    try:
        context["connectivity_view"] = ConnectivityView(connectivity_view)
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail="Invalid connectivity view"
        ) from exc
    if per_page not in (10, 20, 50, 100):
        raise HTTPException(status_code=422, detail="Invalid customer page size")
    context["show_connectivity"] = connectivity_full
    if connectivity_full:
        context.update(
            _detected_outages_connectivity_context(
                request=request,
                db=db,
                scope=scope,
                q=q,
                scope_id=scope_id,
                status_filter=status_filter,
                customer_page=customer_page,
                page=page,
                per_page=per_page,
                connectivity_view=connectivity_view,
            )
        )
    context["connectivity_url"] = (
        "/admin/network/detected-outages/connectivity?" + request.url.query
    )
    context["connectivity_fallback_url"] = (
        "/admin/network/detected-outages?"
        + request.url.query
        + ("&" if request.url.query else "")
        + "connectivity_full=1#detected-outages-connectivity"
    )
    return templates.TemplateResponse("admin/network/detected_outages.html", context)


def _detected_outages_live_context(db: Session) -> dict:
    from app.services.topology.outage_console import (
        active_outages,
        network_health_summary,
    )

    summary = network_health_summary(db)
    return {"summary": summary, "active": active_outages(db, summary=summary)}


@router.get(
    "/detected-outages/live",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def detected_outages_live(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(
        "admin/network/_detected_outages_live.html",
        {"request": request, **_detected_outages_live_context(db)},
    )


def _detected_outages_connectivity_context(
    *,
    request: Request,
    db: Session,
    scope: str,
    q: str,
    scope_id: uuid.UUID | None,
    status_filter: str,
    customer_page: int,
    page: int = 1,
    per_page: int = 20,
    connectivity_view: str = "equipment",
) -> DetectedOutagesConnectivityContext:
    """Build the existing page's read-only customer view."""
    from app.services.topology.outage_console import (
        ConnectivityFilter,
        ConnectivityScope,
        ConnectivityView,
        customer_connectivity,
        customer_connectivity_24h,
        search_scopes,
    )

    try:
        selected_scope = ConnectivityScope(scope)
        selected_filter = ConnectivityFilter(status_filter)
        selected_view = ConnectivityView(connectivity_view)
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail="Invalid connectivity filter"
        ) from exc
    if per_page not in (10, 20, 50, 100):
        raise HTTPException(status_code=422, detail="Invalid customer page size")
    can_view_tickets = can(request, "support:ticket:read")
    if not can_view_tickets and selected_filter == ConnectivityFilter.no_ticket:
        selected_filter = ConnectivityFilter.all
    choices = (
        search_scopes(db, scope=selected_scope, query=q, limit=None)
        if selected_view == ConnectivityView.equipment
        else ()
    )
    detail = (
        customer_connectivity(
            db,
            scope=selected_scope,
            scope_id=scope_id,
            status_filter=selected_filter,
            page=customer_page,
            include_tickets=can_view_tickets,
        )
        if scope_id is not None and selected_view == ConnectivityView.equipment
        else None
    )
    duration = (
        customer_connectivity_24h(
            db,
            page=page if page != 1 else customer_page,
            page_size=per_page,
            include_tickets=can_view_tickets,
        )
        if selected_view == ConnectivityView.over_24h
        else None
    )

    def duration_url(
        *, page: int | None = None, per_page: int | None = None, fragment: bool = False
    ) -> str:
        from urllib.parse import urlencode

        assert duration is not None
        base_url = (
            "/admin/network/detected-outages/connectivity"
            if fragment
            else "/admin/network/detected-outages"
        )
        url = duration.query.url(base_url, page=page, per_page=per_page)
        state = {
            "connectivity_view": selected_view.value,
            "scope": selected_scope.value,
        }
        if scope_id is not None:
            state["scope_id"] = str(scope_id)
        if q:
            state["q"] = q
        if request.query_params.get("connectivity_full") == "1":
            state["connectivity_full"] = "1"
        anchor = "" if fragment else "#detected-outages-connectivity"
        return f"{url}&{urlencode(state)}{anchor}"

    return {
        "request": request,
        "scope": selected_scope,
        "q": q,
        "choices": choices,
        "scope_id": scope_id,
        "status_filter": selected_filter,
        "detail": detail,
        "duration": duration,
        "duration_url": duration_url if duration is not None else None,
        "connectivity_view": selected_view,
        "can_view_tickets": can_view_tickets,
        "per_page": per_page,
        "connectivity_full": request.query_params.get("connectivity_full") == "1",
    }


@router.get(
    "/detected-outages/connectivity",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def detected_outages_connectivity(
    request: Request,
    scope: str = "basestation",
    q: str = Query("", max_length=80),
    scope_id: uuid.UUID | None = None,
    status_filter: str = "all",
    customer_page: int = Query(1, ge=1, le=1000),
    page: int = Query(1, ge=1, le=1000),
    per_page: int = 20,
    connectivity_view: str = "equipment",
    db: Session = Depends(get_db),
):
    context = _detected_outages_connectivity_context(
        request=request,
        db=db,
        scope=scope,
        q=q,
        scope_id=scope_id,
        status_filter=status_filter,
        customer_page=customer_page,
        page=page,
        per_page=per_page,
        connectivity_view=connectivity_view,
    )
    response = templates.TemplateResponse(
        "admin/network/_detected_outages_connectivity.html", dict(context)
    )
    trigger = request.headers.get("HX-Trigger")
    if trigger in {
        "detected-outages-equipment-type",
        "detected-outages-equipment-filters",
    }:
        from urllib.parse import urlencode

        state = {"scope": context["scope"].value}
        if trigger == "detected-outages-equipment-filters" and context["q"]:
            state["q"] = context["q"]
        response.headers["HX-Push-Url"] = (
            "/admin/network/detected-outages?"
            + urlencode(state)
            + "#detected-outages-connectivity"
        )
    return response


@router.get(
    "/detected-outages/detail",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def detected_outages_detail(
    request: Request,
    node_id: uuid.UUID,
    customer_page: int = Query(1, ge=1, le=1000),
    db: Session = Depends(get_db),
):
    from app.services.topology.outage_console import outage_detail

    return templates.TemplateResponse(
        "admin/network/_detected_outages_detail.html",
        {
            "request": request,
            "detail": outage_detail(
                db,
                node_id,
                customer_offset=(customer_page - 1) * 50,
                customer_limit=50,
                include_predictive=False,
            ),
            "customer_page": customer_page,
        },
    )


@router.get(
    "/detected-outages/branches",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def detected_outages_branches(
    request: Request,
    node_id: uuid.UUID,
    pon_page: int = Query(1, ge=1, le=1000),
    db: Session = Depends(get_db),
):
    from app.services.topology.outage_console import predictive_branches_page

    return templates.TemplateResponse(
        "admin/network/_detected_outages_branches.html",
        {
            "request": request,
            "node_id": node_id,
            "branches": predictive_branches_page(db, node_id, page=pon_page),
        },
    )


def _actor_id(request: Request):
    """Current operator's user id (uuid) for outage-notify audit, or None."""
    import uuid as _uuid

    from app.web.admin import get_current_user

    user = get_current_user(request)
    raw = user.get("id") if isinstance(user, dict) else getattr(user, "id", None)
    try:
        return _uuid.UUID(str(raw)) if raw else None
    except (ValueError, TypeError):
        return None


def _incident_boundary_and_subscription_ids(db: Session, incident_id: str | None):
    """Resolve a notifiable classifier incident + affected subscription ids.

    Thin pass-through: the resolution lives in
    ``app.services.topology.outage_targets`` so the automated dispatcher
    (ADR 0004) and this preview cannot drift into notifying different people
    from the same incident.
    """
    from app.services.topology.outage_targets import (
        incident_boundary_and_subscription_ids,
    )

    return incident_boundary_and_subscription_ids(db, incident_id)


@router.get(
    "/detected-outages/notify",
    response_class=HTMLResponse,
    dependencies=[
        Depends(
            require_any_permission("monitoring:read", OUTAGE_NOTIFY_SEND_PERMISSION)
        )
    ],
)
def detected_outage_notify_preview(
    request: Request,
    incident_id: str,
    db: Session = Depends(get_db),
):
    """Preview the outage notification plan for one boundary (design §P4).

    Read-only: shows who *would* be emailed (area vs per-customer, opt-out
    suppressed, qualifies/debounced) and the current OUTAGE_NOTIFY_ENABLED
    state. Never sends — the confirm POST is the only dispatch path."""
    from app.services.status_presentation import outage_status_presentation
    from app.services.topology.outage_notifications import (
        plan_outage_notifications,
        recent_dispatches,
    )

    context = _base_context(request, db, active_page="monitoring")
    incident, boundary, sub_ids = _incident_boundary_and_subscription_ids(
        db, incident_id
    )
    context["incident"] = incident
    if incident is not None:
        context["incident_status_presentation"] = outage_status_presentation(
            incident.status
        )
    context["boundary"] = boundary
    context["incident_id"] = str(incident.id) if incident is not None else incident_id
    if incident is None or boundary is None:
        return templates.TemplateResponse(
            "admin/network/detected_outages_notify.html", context, status_code=404
        )
    context["plan"] = plan_outage_notifications(db, sub_ids, incident_id=incident.id)
    context["recent"] = recent_dispatches(db, incident.id)
    return templates.TemplateResponse(
        "admin/network/detected_outages_notify.html", context
    )


@router.post(
    "/detected-outages/notify",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission(OUTAGE_NOTIFY_SEND_PERMISSION))],
)
def detected_outage_notify_send(
    request: Request,
    incident_id: str = Form(...),
    confirm: str | None = Form(default=None),
    db: Session = Depends(get_db),
):
    """Confirm + dispatch outage notifications for one boundary (design §P4).

    The ONLY path that dispatches. Requires an explicit ``confirm=send`` (a
    stray navigation never sends) and passes the operator's ``actor_id`` to the
    hard-gated dispatcher, which itself no-ops unless OUTAGE_NOTIFY_ENABLED is
    on. COMMITS the session so audit rows + the persisted debounce survive."""
    from app.services.status_presentation import outage_status_presentation
    from app.services.topology.outage_notifications import (
        dispatch_outage_notifications,
        plan_outage_notifications,
        recent_dispatches,
    )

    incident, boundary, sub_ids = _incident_boundary_and_subscription_ids(
        db, incident_id
    )
    if incident is None or boundary is None:
        return RedirectResponse("/admin/network/detected-outages", status_code=303)

    context = _base_context(request, db, active_page="monitoring")
    context["incident"] = incident
    context["incident_status_presentation"] = outage_status_presentation(
        incident.status
    )
    context["boundary"] = boundary
    context["incident_id"] = str(incident.id)
    if confirm != "send":
        # No explicit confirmation — re-show the preview, dispatch nothing.
        context["plan"] = plan_outage_notifications(
            db, sub_ids, incident_id=incident.id
        )
        context["recent"] = recent_dispatches(db, incident.id)
        context["needs_confirm"] = True
        return templates.TemplateResponse(
            "admin/network/detected_outages_notify.html", context
        )

    result = dispatch_outage_notifications(
        db, sub_ids, actor_id=_actor_id(request), incident_id=incident.id
    )
    db.commit()
    context["result"] = result
    context["plan"] = plan_outage_notifications(db, sub_ids, incident_id=incident.id)
    context["recent"] = recent_dispatches(db, incident.id)
    return templates.TemplateResponse(
        "admin/network/detected_outages_notify.html", context
    )


def _notice_context(request: Request, db: Session, incident_id: str):
    """Shared preview context for the customer-communications console."""
    import uuid as _uuid

    from app.models.network_monitoring import OutageIncident
    from app.services.status_presentation import outage_status_presentation
    from app.services.topology import outage_communications

    context = _base_context(request, db, active_page="monitoring")
    context["incident_id"] = incident_id
    try:
        incident = db.get(OutageIncident, _uuid.UUID(str(incident_id)))
    except (ValueError, TypeError):
        incident = None
    context["incident"] = incident
    if incident is None:
        return context, None
    context["incident_status_presentation"] = outage_status_presentation(
        incident.status
    )
    context["armed"] = outage_communications.is_armed(db)
    context["plan"] = outage_communications.plan_incident_notices(db, incident)
    context["history"] = outage_communications.notices_for_incident(db, incident.id)
    return context, incident


@router.get(
    "/outage-communications",
    response_class=HTMLResponse,
    dependencies=[
        Depends(
            require_any_permission("monitoring:read", OUTAGE_NOTIFY_SEND_PERMISSION)
        )
    ],
)
def outage_communications_preview(
    request: Request,
    incident_id: str,
    db: Session = Depends(get_db),
):
    """Preview the customer messages this incident currently owes.

    Read-only. Unlike the legacy notify console this covers operator and
    classifier incidents alike, and shows the closing messages as well as the
    opening ones.
    """
    context, incident = _notice_context(request, db, incident_id)
    status_code = 200 if incident is not None else 404
    return templates.TemplateResponse(
        "admin/network/outage_communications.html", context, status_code=status_code
    )


@router.post(
    "/outage-communications",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission(OUTAGE_NOTIFY_SEND_PERMISSION))],
)
def outage_communications_send(
    request: Request,
    incident_id: str = Form(...),
    impact_token: str = Form(...),
    confirm: str | None = Form(default=None),
    db: Session = Depends(get_db),
):
    """Confirm and send. The owner command owns the transaction — this
    adapter never commits."""
    from app.services.topology import outage_communications

    context, incident = _notice_context(request, db, incident_id)
    if incident is None:
        return RedirectResponse("/admin/network/detected-outages", status_code=303)
    if confirm != "send":
        context["needs_confirm"] = True
        return templates.TemplateResponse(
            "admin/network/outage_communications.html", context
        )
    try:
        result = outage_communications.confirm_incident_notices(
            db,
            incident,
            actor=str(_actor_id(request) or "operator"),
            expected_impact_token=impact_token,
        )
    except outage_communications.OutageCommunicationsDriftError as exc:
        context, _incident = _notice_context(request, db, incident_id)
        context["drift_error"] = str(exc)
        return templates.TemplateResponse(
            "admin/network/outage_communications.html", context, status_code=409
        )
    except outage_communications.OutageCommunicationsError as exc:
        context["error"] = str(exc)
        return templates.TemplateResponse(
            "admin/network/outage_communications.html", context, status_code=400
        )
    # Re-read after the commit so the page shows the post-send plan and
    # history, then re-attach the result the refresh does not know about.
    context, _incident = _notice_context(request, db, incident_id)
    context["result"] = result
    return templates.TemplateResponse(
        "admin/network/outage_communications.html", context
    )


@router.get(
    "/monitoring",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def monitoring_page(request: Request, db: Session = Depends(get_db)):
    if any(key in request.query_params for key in ("q", "page", "per_page")):
        query = str(request.url.query)
        return RedirectResponse(
            f"/admin/network/monitoring/devices?{query}", status_code=307
        )
    context = _base_context(request, db, active_page="monitoring")
    context["glance"] = web_network_monitoring_service.monitoring_glance(db)
    return templates.TemplateResponse("admin/network/monitoring/index.html", context)


@router.get(
    "/monitoring/kpi",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def monitoring_kpi_partial(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(
        "admin/network/monitoring/_kpi_partial.html",
        {
            "request": request,
            "glance": web_network_monitoring_service.monitoring_glance(db),
        },
    )


@router.get(
    "/monitoring/attention",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def monitoring_attention_partial(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(
        "admin/network/monitoring/_attention_partial.html",
        {
            "request": request,
            "attention": web_network_monitoring_service.monitoring_attention(db),
        },
    )


@router.get(
    "/monitoring/pon-outages",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def monitoring_pon_outages_partial(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(
        "admin/network/monitoring/_pon_outages_partial.html",
        {
            "request": request,
            "outages": web_network_monitoring_service.monitoring_pon_outages(db),
        },
    )


@router.get(
    "/monitoring/infrastructure",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def monitoring_infrastructure_partial(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(
        "admin/network/monitoring/_infrastructure_partial.html",
        {
            "request": request,
            "infrastructure": web_network_monitoring_service.monitoring_infrastructure(
                db
            ),
        },
    )


@router.get(
    "/monitoring/devices",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def monitoring_devices_page(
    request: Request,
    q: str | None = None,
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=10, le=100),
    db: Session = Depends(get_db),
):
    device_page = web_network_monitoring_service.monitoring_devices_page(
        db,
        query=web_network_monitoring_service.MonitoringDevicesQuery(
            search=q, page=page, per_page=per_page
        ),
    )
    context = _base_context(request, db, active_page="monitoring")
    context.update(
        query=(q or "").strip(),
        device_health=device_page.rows,
        device_health_pagination=device_page.pagination,
        device_health_total=device_page.pagination.total,
    )
    return templates.TemplateResponse("admin/network/monitoring/devices.html", context)


@router.get(
    "/monitoring/bandwidth",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def monitoring_bandwidth_partial(request: Request, db: Session = Depends(get_db)):
    """HTMX partial: auto-refreshing live network bandwidth + per-NAS throughput."""
    context = {
        "request": request,
        **web_network_monitoring_service.monitoring_bandwidth_context(db),
    }
    return templates.TemplateResponse(
        "admin/network/monitoring/_bandwidth_partial.html", context
    )


@router.get(
    "/alarms",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def alarms_page(
    request: Request,
    severity: str | None = None,
    status: str | None = None,
    page: int = Query(1, ge=1),
    per_page: int = Query(25, ge=10, le=100),
    db: Session = Depends(get_db),
):
    page_data = web_network_monitoring_service.alarms_page_data(
        db,
        severity=severity,
        status=status,
        page=page,
        per_page=per_page,
    )
    context = _base_context(request, db, active_page="monitoring")
    context.update(page_data)
    return templates.TemplateResponse("admin/network/monitoring/alarms.html", context)


@router.get(
    "/alarms/rules/new",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def alarms_rules_new(request: Request, db: Session = Depends(get_db)):
    options = web_network_alarm_rules_service.form_options(db)
    context = _base_context(request, db, active_page="monitoring")
    context.update(
        {
            "rule": None,
            "action_url": "/admin/network/alarms/rules/new",
            **options,
        }
    )
    return templates.TemplateResponse(
        "admin/network/monitoring/rule_form.html", context
    )


@router.post(
    "/alarms/rules/new",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:write"))],
)
def alarms_rules_create(request: Request, db: Session = Depends(get_db)):
    form = parse_form_data_sync(request)
    values = web_network_alarm_rules_service.parse_form_values(form)
    normalized, error = web_network_alarm_rules_service.validate_form_values(values)
    if not error and normalized is not None:
        error = web_network_alarm_rules_service.create_rule(db, normalized)
        if not error:
            return RedirectResponse(url="/admin/network/alarms", status_code=303)
    elif not error:
        error = "Please correct the highlighted fields."

    options = web_network_alarm_rules_service.form_options(db)
    rule = web_network_alarm_rules_service.rule_form_data(values)
    context = _base_context(request, db, active_page="monitoring")
    context.update(
        {
            "rule": rule,
            "action_url": "/admin/network/alarms/rules/new",
            **options,
            "error": error or "Please correct the highlighted fields.",
        }
    )
    return templates.TemplateResponse(
        "admin/network/monitoring/rule_form.html", context
    )


@router.post(
    "/monitoring/bulk-action",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:write"))],
)
def monitoring_device_bulk_action(
    request: Request,
    action: str = Form(""),
    device_ids: list[str] = Form(default=[]),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """Execute a bulk action on selected monitoring devices."""
    stats = web_network_monitoring_service.execute_device_bulk_action(
        db, device_ids, action
    )
    return HTMLResponse(
        web_network_monitoring_service.render_bulk_result(stats, action)
    )


@router.get(
    "/noc",
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def noc_queue_page(
    request: Request,
    db: Session = Depends(get_db),
):
    """Unified NOC triage queue, projected from the monitoring owners."""
    context = _base_context(request, db, active_page="noc")
    context.update(web_network_noc_service.noc_queue_data(db))
    return templates.TemplateResponse("admin/network/noc/index.html", context)


@router.get(
    "/noc/inspect/{node_id}",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("monitoring:read"))],
)
def noc_inspect(request: Request, node_id: uuid.UUID, db: Session = Depends(get_db)):
    context = {"request": request}
    data = web_network_noc_inspector_service.noc_inspector_data(db, node_id)
    context.update(data)
    return templates.TemplateResponse("admin/network/noc/_inspector.html", context)
