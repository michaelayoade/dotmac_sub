"""Admin GIS web routes."""

from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.db import get_db
from app.models.gis import CustomerLocationChangeRequestStatus
from app.services import customer_location_requests as location_requests_service
from app.services import web_gis as web_gis_service
from app.services.auth_dependencies import require_permission

templates = Jinja2Templates(directory="templates")
router = APIRouter(prefix="/gis", tags=["web-admin-gis"])


_DEFAULT_REQUEST_REDIRECT = "/admin/gis?tab=customer-requests"


def _safe_return_url(next_value: str | None) -> str:
    """Return a safe same-site redirect target.

    Honors an optional ``next`` form field so an action triggered from a
    customer detail page can return there, but only accepts internal
    ``/admin/...`` paths to avoid open redirects. Falls back to the GIS
    customer-requests tab.
    """
    candidate = (next_value or "").strip()
    if candidate.startswith("/admin/") and not candidate.startswith("//"):
        return candidate
    return _DEFAULT_REQUEST_REDIRECT


def _gis_context(request: Request, db: Session, **extra) -> dict:
    from app.web.admin import get_current_user, get_sidebar_stats

    return {
        "request": request,
        "active_page": "gis",
        "current_user": get_current_user(request),
        "sidebar_stats": get_sidebar_stats(db),
        **extra,
    }


@router.get(
    "",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("gis:map:view"))],
)
def gis_index(
    request: Request,
    tab: str = "locations",
):
    selected = (
        tab
        if tab in {"locations", "areas", "layers", "map", "customer-requests"}
        else "locations"
    )
    params = [
        (key, value)
        for key, value in request.query_params.multi_items()
        if key != "tab"
    ]
    if selected == "customer-requests" and not any(
        key == "status" for key, _ in params
    ):
        params.append(("status", "pending"))
    suffix = f"?{urlencode(params)}" if params else ""
    return RedirectResponse(url=f"/admin/gis/{selected}{suffix}", status_code=303)


@router.get(
    "/{tab}",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("gis:map:view"))],
)
def gis_tab(
    request: Request,
    tab: str,
    search: str = "",
    type: str = "",
    state: str = "",
    sort: str = "created_at",
    dir: str = "desc",
    page: int = 1,
    per_page: int = 25,
    status: str = "",
    db: Session = Depends(get_db),
):
    if tab not in {"locations", "areas", "layers", "map", "customer-requests"}:
        raise HTTPException(status_code=404, detail="GIS tab not found")
    list_query = None
    if tab in web_gis_service.GIS_LISTS:
        try:
            list_query = web_gis_service.GIS_LISTS[tab].build_query(
                search=search,
                filters={"type": type, "state": state},
                sort_by=sort,
                sort_dir=dir,
                page=page,
                per_page=per_page,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        index_data = web_gis_service.build_index_data(
            db, tab=tab, list_query=list_query
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if list_query and index_data["page_meta"].page != page:
        return RedirectResponse(
            url=list_query.url(f"/admin/gis/{tab}", page=index_data["page_meta"].page),
            status_code=303,
        )
    context = _gis_context(
        request,
        db,
        **index_data,
    )
    if tab == "customer-requests":
        try:
            status_filter = (
                CustomerLocationChangeRequestStatus(status) if status else None
            )
            request_query = location_requests_service.ADMIN_REQUESTS_LIST.build_query(
                search=search,
                filters={"status": status},
                sort_by=sort,
                sort_dir=dir,
                page=page,
                per_page=per_page,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        context.update(
            location_requests_service.get_admin_review_context(
                db, status=status_filter, list_query=request_query
            )
        )
        if context["page_meta"].page != page:
            return RedirectResponse(
                url=request_query.url(
                    "/admin/gis/customer-requests", page=context["page_meta"].page
                ),
                status_code=303,
            )
    return templates.TemplateResponse("admin/gis/index.html", context)


@router.post(
    "/location-requests/{request_id}/approve",
    dependencies=[Depends(require_permission("gis:location_request:review"))],
)
def gis_location_request_approve(
    request: Request,
    request_id: str,
    review_note: str = Form(""),
    next: str = Form(None),
    db: Session = Depends(get_db),
):
    from app.web.admin import get_current_user

    current_user = get_current_user(request)
    location_requests_service.approve_request(
        db,
        request_id=request_id,
        actor_id=str(current_user.get("id") or "") or None,
        actor_name=str(current_user.get("name") or "") or None,
        review_note=review_note,
    )
    return RedirectResponse(url=_safe_return_url(next), status_code=303)


@router.post(
    "/location-requests/{request_id}/reject",
    dependencies=[Depends(require_permission("gis:location_request:review"))],
)
def gis_location_request_reject(
    request: Request,
    request_id: str,
    review_note: str = Form(""),
    next: str = Form(None),
    db: Session = Depends(get_db),
):
    from app.web.admin import get_current_user

    current_user = get_current_user(request)
    location_requests_service.reject_request(
        db,
        request_id=request_id,
        actor_id=str(current_user.get("id") or "") or None,
        actor_name=str(current_user.get("name") or "") or None,
        review_note=review_note,
    )
    return RedirectResponse(url=_safe_return_url(next), status_code=303)


@router.get(
    "/locations/new",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("gis:location:write"))],
)
def gis_location_new(request: Request, db: Session = Depends(get_db)):
    context = _gis_context(
        request,
        db,
        **web_gis_service.location_form_data(
            location=None,
            action_url="/admin/gis/locations/new",
        ),
    )
    return templates.TemplateResponse("admin/gis/location_form.html", context)


@router.post(
    "/locations/new",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("gis:location:write"))],
)
def gis_location_create(
    request: Request,
    name: str = Form(...),
    location_type: str = Form(...),
    latitude: float = Form(...),
    longitude: float = Form(...),
    notes: str = Form(None),
    is_active: str = Form(None),
    db: Session = Depends(get_db),
):
    try:
        web_gis_service.create_location_from_form(
            db,
            name=name,
            location_type=location_type,
            latitude=latitude,
            longitude=longitude,
            notes=notes,
            is_active=is_active,
        )
        return RedirectResponse(url="/admin/gis?tab=locations", status_code=303)
    except Exception as e:
        context = _gis_context(
            request,
            db,
            **web_gis_service.location_form_data(
                location=None,
                action_url="/admin/gis/locations/new",
                error=str(e),
            ),
        )
        return templates.TemplateResponse("admin/gis/location_form.html", context)


@router.get(
    "/locations/{location_id}/edit",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("gis:location:write"))],
)
def gis_location_edit(
    request: Request, location_id: str, db: Session = Depends(get_db)
):
    location = web_gis_service.get_location(db, location_id=location_id)
    context = _gis_context(
        request,
        db,
        **web_gis_service.location_form_data(
            location=location,
            action_url=f"/admin/gis/locations/{location_id}/edit",
        ),
    )
    return templates.TemplateResponse("admin/gis/location_form.html", context)


@router.post(
    "/locations/{location_id}/edit",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("gis:location:write"))],
)
def gis_location_update(
    request: Request,
    location_id: str,
    name: str = Form(...),
    location_type: str = Form(...),
    latitude: float = Form(...),
    longitude: float = Form(...),
    notes: str = Form(None),
    is_active: str = Form(None),
    db: Session = Depends(get_db),
):
    try:
        web_gis_service.update_location_from_form(
            db,
            location_id=location_id,
            name=name,
            location_type=location_type,
            latitude=latitude,
            longitude=longitude,
            notes=notes,
            is_active=is_active,
        )
        return RedirectResponse(url="/admin/gis?tab=locations", status_code=303)
    except Exception as e:
        location = web_gis_service.get_location(db, location_id=location_id)
        context = _gis_context(
            request,
            db,
            **web_gis_service.location_form_data(
                location=location,
                action_url=f"/admin/gis/locations/{location_id}/edit",
                error=str(e),
            ),
        )
        return templates.TemplateResponse("admin/gis/location_form.html", context)


@router.post(
    "/locations/{location_id}/delete",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("gis:location:write"))],
)
def gis_location_delete(location_id: str, db: Session = Depends(get_db)):
    web_gis_service.delete_location(db, location_id=location_id)
    return RedirectResponse(url="/admin/gis?tab=locations", status_code=303)


# ── Area CRUD ────────────────────────────────────────────────────────


@router.get(
    "/areas/new",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("gis:area:write"))],
)
def gis_area_new(request: Request, db: Session = Depends(get_db)):
    ctx = _gis_context(
        request,
        db,
        **web_gis_service.area_form_data(
            area=None,
            action_url="/admin/gis/areas/new",
        ),
    )
    return templates.TemplateResponse("admin/gis/area_form.html", ctx)


@router.post(
    "/areas/new",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("gis:area:write"))],
)
def gis_area_create(
    request: Request,
    name: str = Form(...),
    area_type: str = Form(...),
    geometry_geojson: str = Form(""),
    notes: str = Form(None),
    is_active: str = Form(None),
    db: Session = Depends(get_db),
):
    try:
        web_gis_service.create_area_from_form(
            db,
            name=name,
            area_type=area_type,
            geometry_geojson=geometry_geojson,
            notes=notes,
            is_active=is_active,
        )
        return RedirectResponse(url="/admin/gis?tab=areas", status_code=303)
    except Exception as e:
        ctx = _gis_context(
            request,
            db,
            **web_gis_service.area_form_data(
                area=None,
                action_url="/admin/gis/areas/new",
                error=str(e),
            ),
        )
        return templates.TemplateResponse("admin/gis/area_form.html", ctx)


@router.get(
    "/areas/{area_id}/edit",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("gis:area:write"))],
)
def gis_area_edit(request: Request, area_id: str, db: Session = Depends(get_db)):
    area = web_gis_service.get_area(db, area_id=area_id)
    ctx = _gis_context(
        request,
        db,
        **web_gis_service.area_form_data(
            area=area,
            action_url=f"/admin/gis/areas/{area_id}/edit",
        ),
    )
    return templates.TemplateResponse("admin/gis/area_form.html", ctx)


@router.post(
    "/areas/{area_id}/edit",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("gis:area:write"))],
)
def gis_area_update(
    request: Request,
    area_id: str,
    name: str = Form(...),
    area_type: str = Form(...),
    geometry_geojson: str = Form(""),
    notes: str = Form(None),
    is_active: str = Form(None),
    db: Session = Depends(get_db),
):
    try:
        web_gis_service.update_area_from_form(
            db,
            area_id=area_id,
            name=name,
            area_type=area_type,
            geometry_geojson=geometry_geojson,
            notes=notes,
            is_active=is_active,
        )
        return RedirectResponse(url="/admin/gis?tab=areas", status_code=303)
    except Exception as e:
        area = web_gis_service.get_area(db, area_id=area_id)
        ctx = _gis_context(
            request,
            db,
            **web_gis_service.area_form_data(
                area=area,
                action_url=f"/admin/gis/areas/{area_id}/edit",
                error=str(e),
            ),
        )
        return templates.TemplateResponse("admin/gis/area_form.html", ctx)


@router.post(
    "/areas/{area_id}/delete",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("gis:area:write"))],
)
def gis_area_delete(area_id: str, db: Session = Depends(get_db)):
    web_gis_service.delete_area(db, area_id=area_id)
    return RedirectResponse(url="/admin/gis?tab=areas", status_code=303)


# ── Layer CRUD ───────────────────────────────────────────────────────


@router.get(
    "/layers/new",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("gis:layer:write"))],
)
def gis_layer_new(request: Request, db: Session = Depends(get_db)):
    ctx = _gis_context(
        request,
        db,
        **web_gis_service.layer_form_data(
            layer=None,
            action_url="/admin/gis/layers/new",
        ),
    )
    return templates.TemplateResponse("admin/gis/layer_form.html", ctx)


@router.post(
    "/layers/new",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("gis:layer:write"))],
)
def gis_layer_create(
    request: Request,
    name: str = Form(...),
    layer_key: str = Form(...),
    layer_type: str = Form(...),
    source_type: str = Form(...),
    style: str = Form("{}"),
    filters: str = Form("{}"),
    is_active: str = Form(None),
    db: Session = Depends(get_db),
):
    try:
        web_gis_service.create_layer_from_form(
            db,
            name=name,
            layer_key=layer_key,
            layer_type=layer_type,
            source_type=source_type,
            style=style,
            filters=filters,
            is_active=is_active,
        )
        return RedirectResponse(url="/admin/gis?tab=layers", status_code=303)
    except Exception as e:
        ctx = _gis_context(
            request,
            db,
            **web_gis_service.layer_form_data(
                layer=None,
                action_url="/admin/gis/layers/new",
                error=str(e),
            ),
        )
        return templates.TemplateResponse("admin/gis/layer_form.html", ctx)


@router.get(
    "/layers/{layer_id}/edit",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("gis:layer:write"))],
)
def gis_layer_edit(request: Request, layer_id: str, db: Session = Depends(get_db)):
    layer = web_gis_service.get_layer(db, layer_id=layer_id)
    ctx = _gis_context(
        request,
        db,
        **web_gis_service.layer_form_data(
            layer=layer,
            action_url=f"/admin/gis/layers/{layer_id}/edit",
        ),
    )
    return templates.TemplateResponse("admin/gis/layer_form.html", ctx)


@router.post(
    "/layers/{layer_id}/edit",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("gis:layer:write"))],
)
def gis_layer_update(
    request: Request,
    layer_id: str,
    name: str = Form(...),
    layer_key: str = Form(...),
    layer_type: str = Form(...),
    source_type: str = Form(...),
    style: str = Form("{}"),
    filters: str = Form("{}"),
    is_active: str = Form(None),
    db: Session = Depends(get_db),
):
    try:
        web_gis_service.update_layer_from_form(
            db,
            layer_id=layer_id,
            name=name,
            layer_key=layer_key,
            layer_type=layer_type,
            source_type=source_type,
            style=style,
            filters=filters,
            is_active=is_active,
        )
        return RedirectResponse(url="/admin/gis?tab=layers", status_code=303)
    except Exception as e:
        layer = web_gis_service.get_layer(db, layer_id=layer_id)
        ctx = _gis_context(
            request,
            db,
            **web_gis_service.layer_form_data(
                layer=layer,
                action_url=f"/admin/gis/layers/{layer_id}/edit",
                error=str(e),
            ),
        )
        return templates.TemplateResponse("admin/gis/layer_form.html", ctx)


@router.post(
    "/layers/{layer_id}/delete",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("gis:layer:write"))],
)
def gis_layer_delete(layer_id: str, db: Session = Depends(get_db)):
    web_gis_service.delete_layer(db, layer_id=layer_id)
    return RedirectResponse(url="/admin/gis?tab=layers", status_code=303)
