"""Web helpers for admin router management routes."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session
from starlette.datastructures import FormData
from starlette.requests import Request

from app.schemas.router_management import (
    RouterConfigTemplateCreate,
    RouterConfigTemplateUpdate,
    RouterCreate,
    RouterUpdate,
)
from app.services.credential_crypto import decrypt_credential
from app.services.list_query import (
    ListDefinition,
    ListFieldDefinition,
    ListQuery,
    PageMeta,
)
from app.services.router_health import read_models as router_health_read_models
from app.services.router_management.config import (
    RouterConfigService,
    RouterTemplateService,
)
from app.services.router_management.inventory import JumpHostInventory, RouterInventory
from app.services.router_management.monitoring import RouterMonitoringService

ROUTERS_LIST = ListDefinition(
    key="admin-network-routers",
    fields=(
        ListFieldDefinition("name", "Router", searchable=True, sortable=True),
        ListFieldDefinition("hostname", "Hostname", searchable=True, sortable=True),
        ListFieldDefinition(
            "management_ip", "Management IP", searchable=True, sortable=True
        ),
        ListFieldDefinition("status", "Status", filterable=True, sortable=True),
        ListFieldDefinition("health", "Health", filterable=True),
        ListFieldDefinition("created_at", "Created", sortable=True),
    ),
    default_sort="name",
    default_sort_dir="asc",
)


def _base_context(
    request: Request,
    db: Session,
    *,
    active_page: str = "routers",
) -> dict[str, object]:
    from app.web.admin import get_current_user, get_sidebar_stats

    return {
        "request": request,
        "active_page": active_page,
        "active_menu": "network",
        "current_user": get_current_user(request),
        "sidebar_stats": get_sidebar_stats(db),
    }


def list_context(
    request: Request,
    db: Session,
    *,
    status: str | None = None,
    search: str | None = None,
    health: str | None = None,
    limit: int = 50,
    offset: int = 0,
    list_query: ListQuery | None = None,
) -> dict[str, object]:
    effective_query = list_query or ROUTERS_LIST.build_query(
        search=search,
        filters={"status": status, "health": health},
        page=(offset // limit) + 1,
        per_page=limit,
    )
    if effective_query.definition != ROUTERS_LIST:
        raise ValueError("Router list definition is required")
    status = effective_query.filter_value("status")
    health_filter = effective_query.filter_value("health")
    if health_filter and health_filter not in router_health_read_models.HEALTH_FILTERS:
        raise ValueError("Unsupported router health")
    search = effective_query.search
    health_clause = (
        router_health_read_models.health_filter_clause(health_filter)
        if health_filter
        else None
    )
    total = RouterInventory.count(
        db, status=status, search=search, extra_filter=health_clause
    )
    page_meta = PageMeta.from_query(effective_query, total)
    effective_query = effective_query.with_page(page_meta.page)
    routers = RouterInventory.list(
        db,
        status=status,
        search=search,
        limit=effective_query.per_page,
        offset=effective_query.offset,
        order_by=effective_query.sort_by,
        order_dir=effective_query.sort_dir,
        extra_filter=health_clause,
    )
    badges = router_health_read_models.router_health_badges(db, [r.id for r in routers])
    page = effective_query.page
    limit = effective_query.per_page
    offset = effective_query.offset
    total_pages = page_meta.total_pages
    context = _base_context(request, db)
    context.update(
        {
            "routers": routers,
            "health_badges": badges,
            "health_filter": health_filter,
            "health_filters": [
                {"value": value, "label": router_health_read_models.level_label(value)}
                for value in router_health_read_models.HEALTH_FILTERS
            ],
            "health_mode": router_health_read_models.current_alert_mode(db),
            "status_filter": status,
            "search": search or "",
            "limit": limit,
            "list_query": effective_query,
            "page_meta": page_meta,
            "pagination": {
                "page": page,
                "limit": limit,
                "total": total,
                "total_pages": total_pages,
                "has_prev": page > 1,
                "has_next": page < total_pages,
                "start": offset + 1 if total else 0,
                "end": min(offset + limit, total),
            },
            "summary": RouterMonitoringService.get_dashboard_summary(db),
        }
    )
    return context


def dashboard_context(request: Request, db: Session) -> dict[str, object]:
    context = _base_context(request, db)
    context.update(
        {
            "summary": RouterMonitoringService.get_dashboard_summary(db),
            "recent_pushes": RouterConfigService.list_pushes(db, limit=10),
        }
    )
    return context


def create_form_context(request: Request, db: Session) -> dict[str, object]:
    context = _base_context(request, db)
    context.update({"jump_hosts": JumpHostInventory.list(db), "router": None})
    return context


def template_list_context(
    request: Request,
    db: Session,
    *,
    category: str | None = None,
) -> dict[str, object]:
    context = _base_context(request, db)
    context.update(
        {
            "templates": RouterTemplateService.list(db, category=category),
            "category_filter": category,
        }
    )
    return context


def template_form_context(
    request: Request,
    db: Session,
    *,
    template_id: uuid.UUID | None = None,
) -> dict[str, object]:
    context = _base_context(request, db)
    context["template"] = (
        RouterTemplateService.get(db, template_id) if template_id else None
    )
    return context


def push_wizard_context(request: Request, db: Session) -> dict[str, object]:
    from app.services.router_management.sot_policy import managed_resource_options

    context = _base_context(request, db)
    context.update(
        {
            "routers": RouterInventory.list(db, limit=200),
            "managed_resource_options": managed_resource_options(),
        }
    )
    return context


def push_detail_context(
    request: Request,
    db: Session,
    *,
    push_id: uuid.UUID,
) -> dict[str, object]:
    context = _base_context(request, db)
    push = RouterConfigService.get_push(db, push_id)
    from app.services.control_plane_identity_view import router_identity_view

    context.update(
        {
            "push": push,
            "results": push.results,
            "identity_views": {
                str(result.id): router_identity_view(result.router, result=result)
                for result in push.results
            },
        }
    )
    return context


def jump_host_list_context(request: Request, db: Session) -> dict[str, object]:
    context = _base_context(request, db)
    context["jump_hosts"] = JumpHostInventory.list(db)
    return context


def detail_context(
    request: Request,
    db: Session,
    *,
    router_id: uuid.UUID,
    tab: str = "overview",
) -> dict[str, object]:
    context = _base_context(request, db)
    router = RouterInventory.get(db, router_id)
    from app.services.control_plane_identity_view import router_identity_view

    context.update(
        {
            "router": router,
            "tab": tab,
            "identity_view": router_identity_view(router),
        }
    )
    if tab == "overview":
        context["health"] = router_health_read_models.router_health_detail(
            db, router_id
        )

    if tab == "interfaces":
        context["interfaces"] = RouterInventory.list_interfaces(db, router_id)
    elif tab == "config":
        context["snapshots"] = RouterConfigService.list_snapshots(
            db, router_id, limit=20
        )
    elif tab == "pushes":
        context["push_results"] = RouterConfigService.list_push_results(
            db, router_id, limit=20
        )

    return context


def edit_form_context(
    request: Request,
    db: Session,
    *,
    router_id: uuid.UUID,
) -> dict[str, object]:
    context = _base_context(request, db)
    router = RouterInventory.get(db, router_id)
    context.update(
        {
            "router": router,
            "rest_api_username_value": _display_rest_api_username(router),
            "jump_hosts": JumpHostInventory.list(db),
        }
    )
    return context


# An HTML checkbox is simply absent from the POST body when unticked, so an
# omitted field must be read as an explicit False — otherwise these flags can
# only ever be turned on, never cleared, from the edit form.
_ROUTER_CHECKBOX_FIELDS = ("use_ssl", "verify_tls")


def _display_rest_api_username(router) -> str:
    return decrypt_credential(router.rest_api_username) or router.rest_api_username


def _form_strings(form: FormData) -> dict[str, Any]:
    return {key: value for key, value in form.items() if isinstance(value, str)}


def _form_payload(form: FormData) -> dict[str, Any]:
    data = _form_strings(form)
    for field in _ROUTER_CHECKBOX_FIELDS:
        raw = form.get(field)
        data[field] = isinstance(raw, str) and raw.strip().lower() in {
            "1",
            "true",
            "on",
            "yes",
        }
    return data


def _template_form_payload(form: FormData) -> dict[str, Any]:
    data = _form_strings(form)
    raw_active = form.get("is_active")
    data["is_active"] = isinstance(raw_active, str) and raw_active.strip().lower() in {
        "1",
        "true",
        "on",
        "yes",
    }
    return data


def create_template(db: Session, form: FormData):
    payload = RouterConfigTemplateCreate(**_template_form_payload(form))
    return RouterTemplateService.create(db, payload)


def update_template(db: Session, template_id: uuid.UUID, form: FormData) -> None:
    payload = RouterConfigTemplateUpdate(**_template_form_payload(form))
    RouterTemplateService.update(db, template_id, payload)


def create_router(db: Session, form: FormData):
    payload = RouterCreate(**_form_payload(form))
    return RouterInventory.create(db, payload)


def update_router(db: Session, router_id: uuid.UUID, form: FormData) -> None:
    payload = RouterUpdate(**_form_payload(form))
    RouterInventory.update(db, router_id, payload)
