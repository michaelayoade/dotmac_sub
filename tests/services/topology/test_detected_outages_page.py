"""Detected-outages console route + template wiring (P4 surface)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi.templating import Jinja2Templates
from starlette.requests import Request

from app.models.network_monitoring import NetworkDevice, PopSite
from app.services.topology.outage import (
    confirm_incident,
    discard_incident,
    open_classifier_incident,
    resolve_classifier_incident,
    start_clearing,
)


def _request(
    path: str = "/admin/network/detected-outages",
    *,
    headers: list[tuple[bytes, bytes]] | None = None,
) -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": path,
            "headers": headers or [],
            "query_string": b"",
            "server": ("testserver", 80),
            "scheme": "http",
        }
    )


def _node_with_bts(db):
    pop = PopSite(name=f"BTS-{uuid.uuid4().hex[:5]}", zabbix_group_id="1")
    db.add(pop)
    db.flush()
    node = NetworkDevice(
        name=f"node-{uuid.uuid4().hex[:5]}",
        matched_device_type="switch",
        pop_site_id=pop.id,
        is_active=True,
    )
    db.add(node)
    db.flush()
    return node, pop


def _render_context(db, monkeypatch, *, live=False, node_id=None, incident_page=1):
    from app.web.admin import network_monitoring

    monkeypatch.setattr(
        network_monitoring, "_base_context", lambda *a, **k: {"request": _request()}
    )
    monkeypatch.setattr(
        network_monitoring.templates,
        "TemplateResponse",
        lambda template, context: {"template": template, "context": context},
    )
    resp = network_monitoring.detected_outages_console(
        _request(),
        node_id=node_id,
        live=live,
        incident_page=incident_page,
        scope="basestation",
        q="",
        scope_id=None,
        status_filter="all",
        customer_page=1,
        db=db,
    )
    return resp["context"]


def test_console_defers_live_sweep(db_session, monkeypatch):
    from app.web.admin import network_monitoring

    def unexpected_sweep(db):
        raise AssertionError("initial page must not run the live sweep")

    monkeypatch.setattr(
        network_monitoring, "_detected_outages_live_context", unexpected_sweep
    )
    context = _render_context(db_session, monkeypatch)
    assert context["show_live"] is False
    assert "summary" not in context
    assert "active" not in context


def test_console_defers_selected_domain_diagnosis(db_session, monkeypatch):
    from app.services.topology import outage_console

    def unexpected_detail(*args, **kwargs):
        raise AssertionError("initial page must not diagnose customers")

    monkeypatch.setattr(outage_console, "outage_detail", unexpected_detail)
    selected_id = uuid.uuid4()
    context = _render_context(db_session, monkeypatch, node_id=selected_id)
    assert context["selected_node_id"] == selected_id
    assert "detail" not in context


def test_console_defers_24_hour_connectivity_query(db_session, monkeypatch):
    from app.services.topology import outage_console
    from app.web.admin import network_monitoring

    def unexpected_duration(*args, **kwargs):
        raise AssertionError("initial page must not query the 24-hour cohort")

    monkeypatch.setattr(
        outage_console, "customer_connectivity_24h", unexpected_duration
    )
    monkeypatch.setattr(
        network_monitoring, "_base_context", lambda *a, **k: {"request": _request()}
    )
    monkeypatch.setattr(
        network_monitoring.templates,
        "TemplateResponse",
        lambda template, context: {"template": template, "context": context},
    )
    response = network_monitoring.detected_outages_console(
        _request(),
        incident_page=1,
        customer_page=1,
        page=1,
        connectivity_view="over_24h",
        db=db_session,
    )
    assert response["context"]["show_connectivity"] is False
    assert "duration" not in response["context"]


def test_console_paginates_incident_list(db_session, monkeypatch):
    from app.web.admin import network_monitoring

    calls = []

    def incidents(db, *, limit, offset):
        calls.append((limit, offset))
        return []

    monkeypatch.setattr(
        "app.services.topology.outage.list_classifier_incidents", incidents
    )
    context = _render_context(db_session, monkeypatch, incident_page=3)
    assert calls == [(network_monitoring.DETECTED_OUTAGES_PAGE_SIZE + 1, 100)]
    assert context["incident_page"] == 3
    assert context["incident_has_next"] is False


def test_console_full_page_live_fallback(db_session, monkeypatch):
    from app.web.admin import network_monitoring

    live_context = {"summary": {"counts": {}}, "active": {"outages": []}}
    monkeypatch.setattr(
        network_monitoring, "_detected_outages_live_context", lambda db: live_context
    )
    context = _render_context(db_session, monkeypatch, live=True)
    assert context["show_live"] is True
    assert context["summary"] is live_context["summary"]


def test_live_fragment_reuses_one_summary(db_session, monkeypatch):
    from app.services.topology import outage_console
    from app.web.admin import network_monitoring

    summary = {"counts": {}, "total_nodes": 0, "not_healthy": []}
    calls = []
    monkeypatch.setattr(outage_console, "network_health_summary", lambda db: summary)

    def active(db, *, summary):
        calls.append(summary)
        return {"outages": [], "monitoring_faults": []}

    monkeypatch.setattr(outage_console, "active_outages", active)
    monkeypatch.setattr(
        network_monitoring.templates,
        "TemplateResponse",
        lambda template, context: {"template": template, "context": context},
    )
    response = network_monitoring.detected_outages_live(_request(), db=db_session)
    assert response["template"] == "admin/network/_detected_outages_live.html"
    assert response["context"]["summary"] is summary
    assert calls == [summary]


def test_detail_fragment_only_loads_selected_domain(db_session, monkeypatch):
    from app.services.topology import outage_console
    from app.web.admin import network_monitoring

    selected_id = uuid.uuid4()
    calls = []

    def detail(db, node_id, **kwargs):
        calls.append((node_id, kwargs))
        return {"node": {"name": "Selected"}}

    monkeypatch.setattr(outage_console, "outage_detail", detail)
    monkeypatch.setattr(
        network_monitoring.templates,
        "TemplateResponse",
        lambda template, context: {"template": template, "context": context},
    )
    response = network_monitoring.detected_outages_detail(
        _request("/admin/network/detected-outages/detail"),
        node_id=selected_id,
        customer_page=2,
        db=db_session,
    )
    assert response["template"] == "admin/network/_detected_outages_detail.html"
    assert response["context"]["detail"]["node"]["name"] == "Selected"
    assert calls == [
        (
            selected_id,
            {
                "customer_offset": 50,
                "customer_limit": 50,
                "include_predictive": False,
            },
        )
    ]


def test_connectivity_context_does_not_read_tickets_without_permission(
    db_session, monkeypatch
):
    from app.services.topology import outage_console as projection
    from app.web.admin import network_monitoring

    selected_id = uuid.uuid4()
    calls = []
    monkeypatch.setattr(network_monitoring, "can", lambda *args: False)
    monkeypatch.setattr(projection, "search_scopes", lambda *args, **kwargs: ())

    def detail(db, **kwargs):
        calls.append(kwargs)
        return None

    monkeypatch.setattr(projection, "customer_connectivity", detail)
    context = network_monitoring._detected_outages_connectivity_context(
        request=_request(),
        db=db_session,
        scope="node",
        q="",
        scope_id=selected_id,
        status_filter="no_ticket",
        customer_page=1,
    )
    assert context["can_view_tickets"] is False
    assert calls[0]["include_tickets"] is False
    assert calls[0]["status_filter"] == projection.ConnectivityFilter.all


def test_24_hour_context_does_not_load_equipment_or_restricted_tickets(
    db_session, monkeypatch
):
    from app.services.topology import outage_console as projection
    from app.web.admin import network_monitoring

    monkeypatch.setattr(network_monitoring, "can", lambda *args: False)

    def unexpected_choices(*args, **kwargs):
        raise AssertionError("global view must skip the equipment selector query")

    monkeypatch.setattr(projection, "search_scopes", unexpected_choices)
    calls = []

    def duration(db, **kwargs):
        calls.append(kwargs)
        query = projection.CONNECTIVITY_DURATION_LIST.build_query(
            search=None, filters={}, page=1
        )
        from app.services.list_query import PageMeta

        return projection.ConnectivityDurationPage(
            rows=(), query=query, page_meta=PageMeta.from_query(query, 0)
        )

    monkeypatch.setattr(projection, "customer_connectivity_24h", duration)
    context = network_monitoring._detected_outages_connectivity_context(
        request=_request(),
        db=db_session,
        scope="node",
        q="",
        scope_id=None,
        status_filter="all",
        customer_page=1,
        connectivity_view="over_24h",
    )
    assert context["choices"] == ()
    assert context["duration"].rows == ()
    assert calls[0]["include_tickets"] is False
    assert calls[0]["page_size"] == 20


def test_connectivity_fragment_uses_duration_page_size(db_session, monkeypatch):
    from app.services.topology import outage_console as projection
    from app.web.admin import network_monitoring

    monkeypatch.setattr(network_monitoring, "can", lambda *args: False)
    calls = []

    def duration(db, **kwargs):
        calls.append(kwargs)
        query = projection.CONNECTIVITY_DURATION_LIST.build_query(
            search=None, filters={}, page=3, per_page=10
        )
        from app.services.list_query import PageMeta

        return projection.ConnectivityDurationPage(
            rows=(), query=query, page_meta=PageMeta.from_query(query, 25)
        )

    monkeypatch.setattr(projection, "customer_connectivity_24h", duration)
    monkeypatch.setattr(
        network_monitoring.templates,
        "TemplateResponse",
        lambda template, context: {"template": template, "context": context},
    )
    response = network_monitoring.detected_outages_connectivity(
        _request("/admin/network/detected-outages/connectivity"),
        scope="basestation",
        q="",
        scope_id=None,
        status_filter="all",
        customer_page=1,
        page=3,
        per_page=10,
        connectivity_view="over_24h",
        db=db_session,
    )
    assert response["template"] == "admin/network/_detected_outages_connectivity.html"
    assert calls == [{"page": 3, "page_size": 10, "include_tickets": False}]
    assert response["context"]["duration"].page_meta.total_pages == 3
    assert "page=2&per_page=10" in response["context"]["duration_url"](page=2)
    assert "/detected-outages/connectivity?" in response["context"]["duration_url"](
        page=2, fragment=True
    )


def test_equipment_type_change_replaces_choices_and_full_page_url(
    db_session, monkeypatch
):
    from fastapi.responses import HTMLResponse

    from app.services.topology import outage_console as projection
    from app.web.admin import network_monitoring

    calls = []

    def choices(db, *, scope, query, limit):
        calls.append((scope, query, limit))
        return ()

    monkeypatch.setattr(projection, "search_scopes", choices)
    monkeypatch.setattr(network_monitoring, "can", lambda *args: False)
    monkeypatch.setattr(
        network_monitoring.templates,
        "TemplateResponse",
        lambda template, context: HTMLResponse("fragment"),
    )
    response = network_monitoring.detected_outages_connectivity(
        _request(
            "/admin/network/detected-outages/connectivity",
            headers=[(b"hx-trigger", b"detected-outages-equipment-type")],
        ),
        scope="cabinet",
        q="",
        scope_id=None,
        status_filter="all",
        customer_page=1,
        page=1,
        per_page=20,
        connectivity_view="equipment",
        db=db_session,
    )
    assert calls == [(projection.ConnectivityScope.cabinet, "", None)]
    assert response.headers["HX-Push-Url"] == (
        "/admin/network/detected-outages?scope=cabinet#detected-outages-connectivity"
    )


def test_24_hour_fragment_renders_days_and_numbered_pages():
    from jinja2 import Environment, FileSystemLoader

    from app.services.list_query import PageMeta
    from app.services.topology.outage_console import (
        CONNECTIVITY_DURATION_LIST,
        ConnectivityDurationPage,
        ConnectivityFilter,
        ConnectivityRow,
        ConnectivityScope,
        ConnectivityView,
    )

    query = CONNECTIVITY_DURATION_LIST.build_query(
        search=None, filters={}, page=3, per_page=10
    )
    duration = ConnectivityDurationPage(
        rows=(
            ConnectivityRow(
                subscription_id=uuid.uuid4(),
                customer_name="Ada Uche",
                has_live_session=False,
                verdict=None,
                medium=None,
                signal_dbm=None,
                downtime_started_at=datetime(2026, 11, 27, tzinfo=UTC),
                downtime_seconds=2 * 86400 + 3 * 3600 + 4 * 60,
                downtime_quality="exact",
                ticket_id=None,
                ticket_number=None,
                ticket_status=None,
            ),
        ),
        query=query,
        page_meta=PageMeta.from_query(query, 25),
    )
    env = Environment(loader=FileSystemLoader("templates"), autoescape=True)
    env.filters["app_datetime"] = lambda value, *_: str(value)
    html = env.get_template("admin/network/_detected_outages_connectivity.html").render(
        request=_request(),
        can=lambda *_: False,
        scope=ConnectivityScope.basestation,
        q="",
        scope_id=None,
        choices=(),
        status_filter=ConnectivityFilter.all,
        detail=None,
        duration=duration,
        duration_url=lambda **kwargs: (
            f"/admin/network/detected-outages?page={kwargs['page']}"
        ),
        connectivity_view=ConnectivityView.over_24h,
        can_view_tickets=False,
        connectivity_full=False,
    )
    assert "2d 3h 4m" in html
    assert "Showing 21–25 of 25" in html
    assert 'aria-current="page"' in html
    assert "/admin/network/detected-outages?page=2" in html


def test_equipment_fragment_auto_refreshes_type_without_update_button():
    from jinja2 import Environment, FileSystemLoader

    from app.services.topology.outage_console import (
        ConnectivityFilter,
        ConnectivityScope,
        ConnectivityView,
        ScopeChoice,
    )

    env = Environment(loader=FileSystemLoader("templates"), autoescape=True)
    env.filters["app_datetime"] = lambda value, *_: str(value)
    html = env.get_template("admin/network/_detected_outages_connectivity.html").render(
        request=_request(),
        can=lambda *_: False,
        scope=ConnectivityScope.basestation,
        q="",
        scope_id=None,
        choices=(ScopeChoice(id=uuid.uuid4(), name="Test BTS"),),
        status_filter=ConnectivityFilter.all,
        detail=None,
        duration=None,
        duration_url=None,
        connectivity_view=ConnectivityView.equipment,
        can_view_tickets=False,
        connectivity_full=False,
    )
    assert 'id="detected-outages-equipment-type"' in html
    assert 'hx-trigger="change"' in html
    assert 'hx-params="scope"' in html
    assert ">Search</button>" in html
    assert "Update list" not in html


def test_node_health_chart_has_visible_state_breakdown():
    from jinja2 import Environment, FileSystemLoader

    env = Environment(loader=FileSystemLoader("templates"), autoescape=True)
    html = env.get_template("admin/network/_detected_outages_live.html").render(
        summary={
            "total_nodes": 5,
            "counts": {
                "healthy": 2,
                "node_outage": 1,
                "service_fault": 1,
                "monitoring_fault": 1,
                "unknown": 0,
            },
        },
        active={"outages": [], "monitoring_faults": []},
    )
    assert "h-72 w-72" in html
    assert "Classifier states · count and share" in html
    for label in (
        "Healthy",
        "Node outage",
        "Service fault",
        "Monitoring fault",
        "Unknown",
    ):
        assert label in html
    assert "40.0%" in html
    assert "20.0%" in html
    assert "0.0%" in html
    empty = env.get_template("admin/network/_detected_outages_live.html").render(
        summary={"total_nodes": 0, "counts": {}},
        active={"outages": [], "monitoring_faults": []},
    )
    assert 'id="node-health-chart"' not in empty
    assert "nodes checked" in empty


def test_branch_fragment_loads_one_pon_page(db_session, monkeypatch):
    from app.services.topology import outage_console
    from app.web.admin import network_monitoring

    selected_id = uuid.uuid4()
    calls = []

    def branches(db, node_id, *, page):
        calls.append((node_id, page))
        return {"co_failure": [], "rx_droop": [], "total_ports": 2}

    monkeypatch.setattr(outage_console, "predictive_branches_page", branches)
    monkeypatch.setattr(
        network_monitoring.templates,
        "TemplateResponse",
        lambda template, context: {"template": template, "context": context},
    )
    response = network_monitoring.detected_outages_branches(
        _request("/admin/network/detected-outages/branches"),
        node_id=selected_id,
        pon_page=2,
        db=db_session,
    )
    assert response["template"] == "admin/network/_detected_outages_branches.html"
    assert calls == [(selected_id, 2)]


def test_console_reads_persisted_confirmed_classifier_incident(db_session, monkeypatch):
    """The P4a console primary list is the PERSISTED debounced classifier
    incidents — a confirmed one renders with its state, source, node/basestation
    names and MTTR-so-far."""
    node, pop = _node_with_bts(db_session)
    confirmed_at = datetime.now(UTC) - timedelta(minutes=15)
    inc = open_classifier_incident(
        db_session,
        root_node=node,
        affected_count=7,
        confidence=0.88,
        classification="node_outage",
        now=confirmed_at,
    )
    confirm_incident(db_session, inc, now=confirmed_at)
    db_session.flush()

    context = _render_context(db_session, monkeypatch)
    rows = context["classifier_incidents"]
    row = next(r for r in rows if str(r["incident"].id) == str(inc.id))
    assert row["state"] == "confirmed"
    assert row["status_presentation"].model_dump(mode="json") == {
        "value": "confirmed",
        "label": "Confirmed",
        "tone": "negative",
        "icon": "alert",
    }
    assert row["detection_source"] == "classifier"
    assert row["affected_count"] == 7
    assert row["confidence"] == 0.88
    assert row["classification"] == "node_outage"
    assert row["node_name"] == node.name
    assert row["basestation_name"] == pop.name
    assert row["confirmed_at"] is not None
    assert row["mttr_so_far_seconds"] is not None
    assert row["mttr_so_far_seconds"] >= 15 * 60 - 5


def test_console_excludes_discarded_and_resolved_from_active_view(
    db_session, monkeypatch
):
    """Terminal classifier incidents (discarded false positives, resolved) are
    NOT in the console's active list — only live suspected/confirmed/clearing."""
    node, _ = _node_with_bts(db_session)
    now = datetime.now(UTC)

    live = open_classifier_incident(db_session, root_node=node, now=now)
    confirm_incident(db_session, live, now=now)

    discarded = open_classifier_incident(db_session, root_node=node, now=now)
    discard_incident(db_session, discarded)

    resolved = open_classifier_incident(db_session, root_node=node, now=now)
    confirm_incident(db_session, resolved, now=now)
    start_clearing(db_session, resolved, now=now)
    resolve_classifier_incident(db_session, resolved, now=now)
    db_session.flush()

    context = _render_context(db_session, monkeypatch)
    ids = {str(r["incident"].id) for r in context["classifier_incidents"]}
    assert str(live.id) in ids
    assert str(discarded.id) not in ids
    assert str(resolved.id) not in ids


def test_detected_outages_route_registered():
    from app.web.admin.network_monitoring import router

    paths = {r.path for r in router.routes if hasattr(r, "methods")}
    assert "/network/detected-outages" in paths


def test_detected_outages_route_requires_monitoring_read():
    from app.web.admin.network_monitoring import router

    route = next(
        r
        for r in router.routes
        if getattr(r, "path", None) == "/network/detected-outages"
    )
    # The auth dependency is declared on the route (same pattern as siblings).
    assert route.dependencies, "route must carry a require_permission dependency"
    connectivity_route = next(
        r
        for r in router.routes
        if getattr(r, "path", None) == "/network/detected-outages/connectivity"
    )
    assert connectivity_route.dependencies
    live_route = next(
        r
        for r in router.routes
        if getattr(r, "path", None) == "/network/detected-outages/live"
    )
    assert live_route.dependencies
    detail_route = next(
        r
        for r in router.routes
        if getattr(r, "path", None) == "/network/detected-outages/detail"
    )
    assert detail_route.dependencies
    branches_route = next(
        r
        for r in router.routes
        if getattr(r, "path", None) == "/network/detected-outages/branches"
    )
    assert branches_route.dependencies


def test_detected_outages_template_compiles():
    Jinja2Templates(directory="templates").env.get_template(
        "admin/network/detected_outages.html"
    )
    Jinja2Templates(directory="templates").env.get_template(
        "admin/network/_detected_outages_connectivity.html"
    )
    Jinja2Templates(directory="templates").env.get_template(
        "admin/network/_detected_outages_live.html"
    )
    Jinja2Templates(directory="templates").env.get_template(
        "admin/network/_detected_outages_detail.html"
    )
    Jinja2Templates(directory="templates").env.get_template(
        "admin/network/_detected_outages_branches.html"
    )
