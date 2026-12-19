"""Admin editor for the approved fields of a main record table."""

from __future__ import annotations

from uuid import uuid4

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.db import get_db
from app.models.audit import AuditActorType
from app.models.subscription_engine import SettingValueType
from app.schemas.settings import DomainSettingUpdate
from app.services import domain_settings, table_views
from app.services.audit_helpers import resolve_actor_label_from_db
from app.services.auth_dependencies import (
    require_permission,
    require_permission_admission,
)
from app.services.db_session_adapter import db_session_adapter
from app.services.domain_errors import DomainError
from app.services.owner_commands import CommandContext
from app.services.permission_admission import PermissionAdmission

router = APIRouter(prefix="/system/table-columns", tags=["web-admin-table-columns"])
templates = Jinja2Templates(directory="templates")


def _table_for_module(module_key: str) -> table_views.TableDefinition:
    try:
        return table_views.module_definition(module_key)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Unknown table module") from exc


def _context(
    request: Request,
    db: Session,
    table: table_views.TableDefinition,
    *,
    error: str | None = None,
) -> dict[str, object]:
    from app.web.admin import get_current_user, get_sidebar_stats

    policy = table_views.resolve_policy(db, table_key=table.key)
    return {
        "request": request,
        "active_page": "settings-hub",
        "current_user": get_current_user(request),
        "sidebar_stats": get_sidebar_stats(db),
        "table_modules": tuple(table_views.TABLE_MODULES.values()),
        "table_definition": table,
        "table_policy": policy,
        "editor_columns": table_views.editor_columns(table, policy),
        "policy_fingerprint": domain_settings.admin_setting_value_fingerprint(
            db,
            domain=table.setting_domain,
            key=table.setting_key,
        ),
        "save_url": f"/admin/system/table-columns/{table.module_key}",
        "saved": request.query_params.get("saved") == "1",
        "error": error,
    }


@router.get(
    "",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("system:settings:read"))],
)
def table_columns_settings(
    request: Request, module: str = "customers", db: Session = Depends(get_db)
) -> Response:
    table = _table_for_module(module)
    return templates.TemplateResponse(
        "admin/system/table_columns.html", _context(request, db, table)
    )


@router.get(
    "/{module_key}",
    include_in_schema=False,
    dependencies=[Depends(require_permission("system:settings:read"))],
)
def table_columns_module_redirect(module_key: str) -> RedirectResponse:
    _table_for_module(module_key)
    return RedirectResponse(
        url=f"/admin/system/table-columns?module={module_key}", status_code=303
    )


@router.post("/{module_key}", response_class=HTMLResponse)
def save_table_columns_settings(
    module_key: str,
    request: Request,
    enabled_columns: list[str] = Form([]),
    default_columns: list[str] = Form([]),
    column_order: str = Form(...),
    policy_fingerprint: str = Form(...),
    db: Session = Depends(get_db),
    admission: PermissionAdmission = Depends(
        require_permission_admission("system:settings:write")
    ),
) -> Response:
    table = _table_for_module(module_key)
    try:
        policy = table_views.policy_from_form(
            table,
            column_order=column_order,
            enabled_columns=enabled_columns,
            default_columns=default_columns,
        )
        principal_id = str(admission.principal_id)
        if not resolve_actor_label_from_db(db, principal_id, AuditActorType.user):
            raise ValueError("Staff identity could not be verified.")
        command_id = uuid4()
        db_session_adapter.release_read_transaction(db)
        domain_settings.apply_admin_settings_form_updates(
            db,
            domain_settings.ApplyAdminSettingsFormCommand(
                context=CommandContext(
                    command_id=command_id,
                    correlation_id=command_id,
                    actor=f"user:{principal_id}",
                    scope=domain_settings.ADMIN_SETTINGS_FORM_WRITE_SCOPE,
                    reason=f"Administrator updated {table.module_label} table columns",
                    idempotency_key=f"{module_key}-table-columns:{command_id}",
                ),
                updates=(
                    domain_settings.AdminSettingWrite(
                        domain=table.setting_domain,
                        key=table.setting_key,
                        payload=DomainSettingUpdate(
                            value_type=SettingValueType.json,
                            value_json=policy.as_setting(),
                            is_active=True,
                        ),
                        expected_value_fingerprint=policy_fingerprint,
                    ),
                ),
            ),
        )
    except (DomainError, ValueError) as exc:
        db_session_adapter.discard_failed_transaction(db)
        error = exc.message if isinstance(exc, DomainError) else str(exc)
        return templates.TemplateResponse(
            "admin/system/table_columns.html",
            _context(request, db, table, error=error),
            status_code=422,
        )
    return RedirectResponse(
        url=f"/admin/system/table-columns?module={module_key}&saved=1",
        status_code=303,
    )
