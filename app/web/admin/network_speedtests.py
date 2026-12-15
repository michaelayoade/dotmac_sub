"""Admin network speed test web routes."""

from __future__ import annotations

from urllib.parse import quote_plus

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.db import get_db
from app.services import web_network_speedtests as web_network_speedtests_service
from app.services.auth_dependencies import require_method_permission
from app.web.request_parsing import parse_form_data_sync

templates = Jinja2Templates(directory="templates")
router = APIRouter(
    prefix="/network",
    tags=["web-admin-network"],
    dependencies=[
        Depends(
            require_method_permission(
                "network:speedtest:read", "network:speedtest:write"
            )
        )
    ],
)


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


@router.get("/speedtests", response_class=HTMLResponse)
def speedtests_list(
    request: Request,
    message: str | None = None,
    error_message: str | None = None,
    search: str | None = None,
    subscriber_id: str | None = None,
    network_device_id: str | None = None,
    pop_site_id: str | None = None,
    source: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    db: Session = Depends(get_db),
) -> HTMLResponse:
    data, load_error = web_network_speedtests_service.list_page_data_safe(
        db,
        search=search,
        subscriber_id=subscriber_id,
        network_device_id=network_device_id,
        pop_site_id=pop_site_id,
        source=source,
        date_from=date_from,
        date_to=date_to,
    )
    if load_error:
        error_message = (
            f"{error_message} | {load_error}" if error_message else load_error
        )
    context = _base_context(request, db, active_page="speedtests")
    context.update(data)
    context["message"] = message
    filter_error = data.get("invalid_filter_error")
    if filter_error:
        error_message = (
            f"{error_message} | {filter_error}" if error_message else str(filter_error)
        )
    context["error_message"] = error_message
    return templates.TemplateResponse("admin/network/speedtests/index.html", context)


@router.get("/speedtests/analytics", response_class=HTMLResponse)
def speedtests_analytics(
    request: Request,
    days: int = 30,
    plan_page: int = Query(default=1, ge=1),
    location_page: int = Query(default=1, ge=1),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    data = web_network_speedtests_service.analytics_page_data(
        db=db,
        query=web_network_speedtests_service.SpeedtestAnalyticsQuery(
            days=days, plan_page=plan_page, location_page=location_page
        ),
    )
    context = _base_context(request, db, active_page="speedtests")
    context.update(data)
    return templates.TemplateResponse(
        "admin/network/speedtests/analytics.html", context
    )


@router.get("/speedtests/new", response_class=HTMLResponse)
def speedtests_new(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    context = _base_context(request, db, active_page="speedtests")
    context.update(
        {
            "speedtest": web_network_speedtests_service.speedtest_form_snapshot(
                {"source": "manual", "tested_at": None}
            ),
            "action_url": "/admin/network/speedtests",
            "error": None,
            **web_network_speedtests_service.speedtest_form_reference_data(db),
        }
    )
    return templates.TemplateResponse("admin/network/speedtests/form.html", context)


@router.post("/speedtests", response_class=HTMLResponse)
def speedtests_create(request: Request, db: Session = Depends(get_db)):
    values = web_network_speedtests_service.parse_speedtest_form(
        parse_form_data_sync(request)
    )
    result = web_network_speedtests_service.create_speedtest_from_values(
        db, values, request=request
    )
    if result.error:
        context = _base_context(request, db, active_page="speedtests")
        context.update(
            {
                "speedtest": result.form_model,
                "action_url": "/admin/network/speedtests",
                "error": result.error,
                **web_network_speedtests_service.speedtest_form_reference_data(
                    db, subscriber_id=values.get("subscriber_id")
                ),
            }
        )
        return templates.TemplateResponse("admin/network/speedtests/form.html", context)

    return RedirectResponse("/admin/network/speedtests", status_code=303)


@router.post("/speedtests/clear-history")
def speedtests_clear_history(request: Request, db: Session = Depends(get_db)):
    form = parse_form_data_sync(request)
    confirm_text = str(form.get("confirm_text") or "")
    deleted, error, _parsed_days = (
        web_network_speedtests_service.clear_history_from_form(
            db,
            confirm_text=confirm_text,
            older_than_days_raw=form.get("older_than_days"),
            request=request,
        )
    )
    if error:
        return RedirectResponse(
            f"/admin/network/speedtests?error_message={quote_plus(error)}",
            status_code=303,
        )

    return RedirectResponse(
        f"/admin/network/speedtests?message=Deleted+{deleted}+speed+test+records",
        status_code=303,
    )
