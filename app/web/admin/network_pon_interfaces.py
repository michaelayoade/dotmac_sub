"""Admin web routes for PON interface inventory and description management."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.db import get_db
from app.services import web_admin as web_admin_service
from app.services import (
    web_network_pon_interfaces as web_network_pon_interfaces_service,
)
from app.services.auth_dependencies import require_permission

templates = Jinja2Templates(directory="templates")
router = APIRouter(prefix="/network", tags=["web-admin-network-pon-interfaces"])


def _base_context(request: Request, db: Session, active_page: str) -> dict:
    return {
        "request": request,
        "active_page": active_page,
        "active_menu": "network",
        "current_user": web_admin_service.get_current_user(request),
        "sidebar_stats": web_admin_service.get_sidebar_stats(db),
    }


@router.get(
    "/pon-interfaces",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("network:olt:read"))],
)
def pon_interfaces_list(
    request: Request,
    search: str | None = None,
    status: str | None = None,
    olt_id: str | None = None,
    aliased: str | None = None,
    sort: str = "olt_name",
    dir: str = "asc",
    page: int = 1,
    per_page: int = 25,
    db: Session = Depends(get_db),
) -> Response:
    try:
        list_query = web_network_pon_interfaces_service.PON_INTERFACES_LIST.build_query(
            search=search,
            filters={"status": status, "olt_id": olt_id, "aliased": aliased},
            sort_by=sort,
            sort_dir=dir,
            page=page,
            per_page=per_page,
        )
        page_data = web_network_pon_interfaces_service.build_page_data(
            db, list_query=list_query
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if page_data["page_meta"].page != page:
        return RedirectResponse(
            url=page_data["list_query"].url("/admin/network/pon-interfaces"),
            status_code=303,
        )
    context = _base_context(request, db, active_page="pon-interfaces")
    context.update(page_data)
    return templates.TemplateResponse(
        "admin/network/pon_interfaces/index.html", context
    )


@router.post(
    "/pon-interfaces/description",
    dependencies=[Depends(require_permission("network:olt:write"))],
)
def pon_interface_save_description(
    request: Request,
    olt_id: str = Form(""),
    interface_name: str = Form(""),
    description: str = Form(""),
    pon_port_id: str = Form(""),
    return_to: str = Form("/admin/network/pon-interfaces"),
    db: Session = Depends(get_db),
) -> Response:
    port = web_network_pon_interfaces_service.save_description(
        db,
        olt_id=olt_id,
        interface_name=interface_name,
        description=description,
        pon_port_id=pon_port_id or None,
    )
    # HTMX request — return 200 with toast trigger
    if request.headers.get("HX-Request"):
        saved_desc = port.description or ""
        return Response(
            content=saved_desc,
            headers={"HX-Trigger": '{"showToast": "Description saved"}'},
        )
    target = return_to or "/admin/network/pon-interfaces"
    return RedirectResponse(url=target, status_code=303)
