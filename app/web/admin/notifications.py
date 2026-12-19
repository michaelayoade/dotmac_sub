"""Admin notifications management routes."""

import json
from collections.abc import Mapping
from dataclasses import asdict
from datetime import date
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db import get_db
from app.models.notification import NotificationTemplatePurpose
from app.services import (
    customer_bulk_messages,
    payment_email_cutover,
    payment_template_adoption,
    payment_template_authoring,
    staff_notification_read_state,
)
from app.services import web_admin_notifications as web_admin_notifications_service
from app.services import (
    web_notification_channels as web_notification_channels_service,
)
from app.services import web_notifications as web_notifications_service
from app.services import (
    web_notifications_alert_policies as web_alert_policies_service,
)
from app.services import (
    web_notifications_sla_policies as web_sla_policies_service,
)
from app.services.auth_dependencies import require_permission, require_user_auth
from app.services.customer_bulk_message_contracts import (
    BulkHistoryState,
    BulkRecipientStatus,
)
from app.services.db_session_adapter import db_session_adapter
from app.services.domain_errors import DomainError
from app.services.operator_tenant import operator_tenant_id
from app.services.owner_commands import CommandContext
from app.timezone import APP_TIMEZONE_NAME

templates = Jinja2Templates(directory="templates")
router = APIRouter(prefix="/notifications", tags=["web-admin-notifications"])


class PaymentEmailCutoverRequest(BaseModel):
    confirm: Literal["ACTIVATE_PAYMENT_EMAIL_CUTOVER"]
    payment_received_legacy_id: UUID
    invoice_paid_legacy_id: UUID


class PaymentEmailPublishRequest(BaseModel):
    expected_published_version: int
    subject: str
    body: str
    is_active: bool | None = None


class PaymentEmailPauseRequest(BaseModel):
    confirm: Literal["PAUSE_PAYMENT_EMAIL_COMPOSITION"]


class PaymentTemplateAdoptionRequest(BaseModel):
    confirm: Literal["ADOPT_PAYMENT_EMAIL_TEMPLATES"]
    payment_received_legacy_id: UUID
    invoice_paid_legacy_id: UUID


def _payment_template_json(payload: object, *, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        content=jsonable_encoder(payload),
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
    )


@router.get(
    "/payment-email-adoption/parity",
    dependencies=[Depends(require_permission("notification:read"))],
)
def payment_email_adoption_parity(db: Session = Depends(get_db)) -> JSONResponse:
    """Read current payment email render parity without changing either owner."""
    report = payment_template_adoption.payment_email_parity_report(db)
    return _payment_template_json(asdict(report))


@router.post(
    "/payment-email-adoption",
    dependencies=[Depends(require_permission("notification:write"))],
)
def payment_email_adoption_run(
    request: Request,
    command: PaymentTemplateAdoptionRequest,
    db: Session = Depends(get_db),
) -> JSONResponse:
    """Explicitly adopt the two reviewed legacy identities once."""
    auth = getattr(request.state, "auth", None) or {}
    principal_id = auth.get("principal_id")
    if auth.get("principal_type") != "system_user" or not principal_id:
        return _payment_template_json(
            {"error": "An authenticated staff operator is required."},
            status_code=403,
        )
    db_session_adapter.release_read_transaction(db)
    context = CommandContext.system(
        actor=f"system_user:{principal_id}",
        scope=str(operator_tenant_id()),
        reason="Explicit payment email template adoption",
        idempotency_key=(
            f"payment-email-template-adoption:"
            f"{command.payment_received_legacy_id}:{command.invoice_paid_legacy_id}"
        ),
    )
    try:
        result = payment_template_adoption.adopt_payment_email_templates(
            db,
            context=context,
            reviewed=payment_template_adoption.ReviewedPaymentEmailTemplates(
                payment_received_legacy_id=command.payment_received_legacy_id,
                invoice_paid_legacy_id=command.invoice_paid_legacy_id,
            ),
        )
    except DomainError as exc:
        return _payment_template_json(
            {"error": exc.message, "code": exc.code}, status_code=409
        )
    after = payment_template_adoption.payment_email_parity_report(db)
    return _payment_template_json({"adoption": asdict(result), "parity": asdict(after)})


@router.get(
    "/payment-email-templates/{code}",
    dependencies=[Depends(require_permission("notification:read"))],
)
def payment_email_template_detail(
    code: Literal["payment_received", "invoice_paid"],
    db: Session = Depends(get_db),
) -> JSONResponse:
    """Return the Studio publication pointer for an explicit operator edit."""
    try:
        draft = payment_template_authoring.payment_email_draft(db, code)
    except DomainError as exc:
        return _payment_template_json(
            {"error": exc.message, "code": exc.code}, status_code=409
        )
    return _payment_template_json(asdict(draft))


@router.post(
    "/payment-email-templates/{code}/publish",
    dependencies=[Depends(require_permission("notification:write"))],
)
def payment_email_template_publish(
    request: Request,
    code: Literal["payment_received", "invoice_paid"],
    command: PaymentEmailPublishRequest,
    db: Session = Depends(get_db),
) -> JSONResponse:
    """Publish a reviewed payment email revision through Sub's owner boundary."""
    auth = getattr(request.state, "auth", None) or {}
    principal_id = auth.get("principal_id")
    if auth.get("principal_type") != "system_user" or not principal_id:
        return _payment_template_json(
            {"error": "An authenticated staff operator is required."},
            status_code=403,
        )
    db_session_adapter.release_read_transaction(db)
    context = CommandContext.system(
        actor=f"system_user:{principal_id}",
        scope=str(operator_tenant_id()),
        reason="Explicit payment email Template Studio publication",
    )
    try:
        result = payment_template_authoring.publish_payment_email_template(
            db,
            context=context,
            code=code,
            expected_published_version=command.expected_published_version,
            subject=command.subject,
            body=command.body,
            is_active=command.is_active,
        )
    except DomainError as exc:
        return _payment_template_json(
            {"error": exc.message, "code": exc.code}, status_code=409
        )
    return _payment_template_json(asdict(result))


@router.post(
    "/payment-email-cutover",
    dependencies=[Depends(require_permission("notification:write"))],
)
def payment_email_cutover_run(
    request: Request,
    command: PaymentEmailCutoverRequest,
    db: Session = Depends(get_db),
) -> JSONResponse:
    """Atomically activate the producer, published content and composition."""
    auth = getattr(request.state, "auth", None) or {}
    principal_id = auth.get("principal_id")
    if auth.get("principal_type") != "system_user" or not principal_id:
        return _payment_template_json(
            {"error": "An authenticated staff operator is required."}, status_code=403
        )
    db_session_adapter.release_read_transaction(db)
    context = CommandContext.system(
        actor=f"system_user:{principal_id}",
        scope=str(operator_tenant_id()),
        reason="Reviewed payment email authority cutover",
    )
    try:
        tenant_id = payment_email_cutover.activate_payment_email_cutover(
            db,
            context=context,
            reviewed=payment_template_adoption.ReviewedPaymentEmailTemplates(
                command.payment_received_legacy_id, command.invoice_paid_legacy_id
            ),
        )
    except DomainError as exc:
        return _payment_template_json(
            {"error": exc.message, "code": exc.code}, status_code=409
        )
    return _payment_template_json({"tenant_id": str(tenant_id), "active": True})


@router.post(
    "/payment-email-cutover/pause",
    dependencies=[Depends(require_permission("notification:write"))],
)
def payment_email_composition_pause(
    request: Request, command: PaymentEmailPauseRequest, db: Session = Depends(get_db)
) -> JSONResponse:
    auth = getattr(request.state, "auth", None) or {}
    principal_id = auth.get("principal_id")
    if auth.get("principal_type") != "system_user" or not principal_id:
        return _payment_template_json(
            {"error": "An authenticated staff operator is required."}, status_code=403
        )
    db_session_adapter.release_read_transaction(db)
    try:
        payment_email_cutover.pause_payment_email_composition(
            db,
            context=CommandContext.system(
                actor=f"system_user:{principal_id}",
                scope=str(operator_tenant_id()),
                reason="Reviewed payment email composition pause",
            ),
        )
    except DomainError as exc:
        return _payment_template_json(
            {"error": exc.message, "code": exc.code}, status_code=409
        )
    return _payment_template_json(
        {"composition_enabled": False, "content_owner": "template_studio"}
    )


def _sla_policy_command_context(
    request: Request,
    *,
    scope: str,
    reason: str,
) -> CommandContext:
    auth = getattr(request.state, "auth", None) or {}
    actor_id = auth.get("principal_id") or auth.get("person_id")
    principal_type = str(auth.get("principal_type") or "system_user")
    command_id = uuid4()
    return CommandContext(
        command_id=command_id,
        correlation_id=command_id,
        actor=f"{principal_type}:{actor_id}" if actor_id else "",
        scope=scope,
        reason=reason,
    )


def _htmx_error_response(
    message: str,
    status_code: int = 409,
    title: str = "Error",
    reswap: str | None = None,
) -> Response:
    trigger = {
        "showToast": {
            "type": "error",
            "title": title,
            "message": message,
        }
    }
    headers = {"HX-Trigger": json.dumps(trigger)}
    if reswap:
        headers["HX-Reswap"] = reswap
    return Response(status_code=status_code, headers=headers)


@router.get("", response_class=HTMLResponse)
def notifications_menu(request: Request, db: Session = Depends(get_db)):
    """Notifications dropdown menu."""
    return web_admin_notifications_service.notifications_menu(request, db)


@router.get("/inbox/{notification_id}/open")
def notification_inbox_open(
    notification_id: UUID,
    db: Session = Depends(get_db),
    auth: dict = Depends(require_user_auth),
):
    """Mark one assigned staff inbox item read and follow its target."""
    if auth.get("principal_type") != "system_user":
        return RedirectResponse(url="/admin", status_code=303)
    try:
        system_user_id = UUID(str(auth.get("principal_id")))
    except (TypeError, ValueError):
        return RedirectResponse(url="/admin", status_code=303)
    db_session_adapter.release_read_transaction(db)
    outcome = staff_notification_read_state.open_staff_notification(
        db,
        staff_notification_read_state.OpenStaffNotification(
            notification_id=notification_id,
            system_user_id=system_user_id,
            context=CommandContext.system(
                actor=f"system_user:{system_user_id}",
                scope="communications:staff_notifications",
                reason="Open personal staff notification",
                idempotency_key=(
                    f"staff-notification-open:{system_user_id}:{notification_id}"
                ),
            ),
        ),
    )
    if not outcome.opened or outcome.target_url is None:
        return RedirectResponse(url="/admin", status_code=303)
    return RedirectResponse(url=outcome.target_url, status_code=303)


@router.get(
    "/setup",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:read"))],
)
def notification_bulk_setup(
    request: Request,
    db: Session = Depends(get_db),
):
    """Show channel readiness and template setup for bulk notifications."""
    from app.web.admin import get_current_user, get_sidebar_stats

    return templates.TemplateResponse(
        "admin/notifications/setup.html",
        {
            "request": request,
            **web_notifications_service.bulk_notification_setup_context(db),
            "active_page": "notification-setup",
            "active_menu": "system",
            "current_user": get_current_user(request),
            "sidebar_stats": get_sidebar_stats(db),
        },
    )


@router.get(
    "/channels",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:read"))],
)
def notification_channel_policy_page(
    request: Request,
    db: Session = Depends(get_db),
):
    """Show which channels each notification event goes out on."""
    from app.web.admin import get_current_user, get_sidebar_stats

    return templates.TemplateResponse(
        "admin/notifications/channels.html",
        {
            "request": request,
            **web_notification_channels_service.channel_policy_context(db),
            "active_page": "notification-channels",
            "active_menu": "system",
            "current_user": get_current_user(request),
            "sidebar_stats": get_sidebar_stats(db),
        },
    )


@router.post(
    "/channels",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:write"))],
)
async def notification_channel_policy_save(
    request: Request,
    db: Session = Depends(get_db),
):
    """Persist the channel matrix through the policy owner."""
    form = await request.form()
    try:
        web_notification_channels_service.save_channel_policy(db, form)
    except DomainError as exc:
        return _htmx_error_response(str(exc), title="Channel policy not saved")
    if request.headers.get("HX-Request"):
        return Response(status_code=204, headers={"HX-Refresh": "true"})
    return RedirectResponse(url="/admin/notifications/channels", status_code=303)


@router.get(
    "/templates",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:read"))],
)
def notification_templates_list(
    request: Request,
    channel: str | None = None,
    status: str | None = None,
    search: str | None = None,
    page: int = Query(1, ge=1),
    per_page: int = Query(25, ge=10, le=100),
    db: Session = Depends(get_db),
):
    """List notification templates."""
    from app.web.admin import get_current_user, get_sidebar_stats

    try:
        list_query = web_notifications_service.build_templates_list_query(
            channel=channel, status=status, search=search, page=page, per_page=per_page
        )
    except ValueError:
        list_query = web_notifications_service.build_templates_list_query(page=page)

    return templates.TemplateResponse(
        "admin/notifications/templates_list.html",
        {
            "request": request,
            **web_notifications_service.templates_list_context(db, list_query),
            "active_page": "notification-templates",
            "active_menu": "system",
            "current_user": get_current_user(request),
            "sidebar_stats": get_sidebar_stats(db),
        },
    )


@router.post(
    "/templates/{template_id}/toggle",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:write"))],
)
def notification_template_toggle(
    request: Request,
    template_id: UUID,
    db: Session = Depends(get_db),
):
    """Toggle a notification template active/inactive from the list."""
    template = web_notifications_service.toggle_template(db, template_id=template_id)
    if request.headers.get("HX-Request"):
        return Response(status_code=204, headers={"HX-Refresh": "true"})
    return RedirectResponse(
        url=f"/admin/notifications/templates?status={'active' if template.is_active else 'inactive'}",
        status_code=303,
    )


@router.get(
    "/templates/new",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:write"))],
)
def notification_template_new(request: Request, db: Session = Depends(get_db)):
    """Create new notification template form."""
    from app.web.admin import get_current_user, get_sidebar_stats

    state = web_notifications_service.template_form_context(db)
    return templates.TemplateResponse(
        "admin/notifications/template_form.html",
        {
            "request": request,
            **(state or {}),
            "active_page": "notification-templates",
            "active_menu": "system",
            "current_user": get_current_user(request),
            "sidebar_stats": get_sidebar_stats(db),
        },
    )


@router.post(
    "/templates",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:write"))],
)
def notification_template_create(
    request: Request,
    name: str = Form(...),
    code: str = Form(...),
    channel: str = Form(...),
    subject: str | None = Form(None),
    body: str = Form(...),
    purpose: NotificationTemplatePurpose | None = Form(None),
    conditions_json: str | None = Form(None),
    db: Session = Depends(get_db),
):
    """Create a notification template."""
    try:
        template = web_notifications_service.create_template(
            db,
            name=name,
            code=code,
            channel=channel,
            subject=subject,
            body=body,
            purpose=purpose,
            conditions_json=conditions_json,
        )
        return RedirectResponse(
            url=f"/admin/notifications/templates/{template.id}", status_code=303
        )
    except Exception as exc:
        db.rollback()
        from app.web.admin import get_current_user, get_sidebar_stats

        return templates.TemplateResponse(
            "admin/notifications/template_form.html",
            {
                "request": request,
                **(
                    web_notifications_service.template_form_context(db, error=str(exc))
                    or {}
                ),
                "active_page": "notification-templates",
                "active_menu": "system",
                "current_user": get_current_user(request),
                "sidebar_stats": get_sidebar_stats(db),
            },
            status_code=400,
        )


@router.get(
    "/templates/{template_id}",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:read"))],
)
def notification_template_detail(
    request: Request,
    template_id: UUID,
    db: Session = Depends(get_db),
):
    """View and edit notification template."""
    state = web_notifications_service.template_form_context(db, template_id=template_id)
    if not state:
        return templates.TemplateResponse(
            "admin/errors/404.html",
            {"request": request, "message": "Template not found"},
            status_code=404,
        )

    from app.web.admin import get_current_user, get_sidebar_stats

    return templates.TemplateResponse(
        "admin/notifications/template_form.html",
        {
            "request": request,
            **state,
            "active_page": "notification-templates",
            "active_menu": "system",
            "current_user": get_current_user(request),
            "sidebar_stats": get_sidebar_stats(db),
        },
    )


@router.post(
    "/templates/{template_id}",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:write"))],
)
def notification_template_update(
    request: Request,
    template_id: UUID,
    name: str = Form(...),
    code: str = Form(...),
    channel: str = Form(...),
    subject: str | None = Form(None),
    body: str = Form(...),
    purpose: NotificationTemplatePurpose | None = Form(None),
    conditions_json: str | None = Form(None),
    is_active: str | None = Form(None),
    db: Session = Depends(get_db),
):
    """Update a notification template."""
    try:
        web_notifications_service.update_template(
            db,
            template_id=template_id,
            name=name,
            code=code,
            channel=channel,
            subject=subject,
            body=body,
            purpose=purpose,
            is_active=is_active is not None,
            conditions_json=conditions_json,
        )
        return RedirectResponse(
            url=f"/admin/notifications/templates/{template_id}", status_code=303
        )
    except Exception as exc:
        db.rollback()
        from app.web.admin import get_current_user, get_sidebar_stats

        return templates.TemplateResponse(
            "admin/notifications/template_form.html",
            {
                "request": request,
                **(
                    web_notifications_service.template_form_context(
                        db, template_id=template_id, error=str(exc)
                    )
                    or {}
                ),
                "active_page": "notification-templates",
                "active_menu": "system",
                "current_user": get_current_user(request),
                "sidebar_stats": get_sidebar_stats(db),
            },
            status_code=400,
        )


@router.post(
    "/templates/{template_id}/test",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:write"))],
)
def notification_template_test(
    request: Request,
    template_id: UUID,
    test_recipient: str = Form(...),
    test_variables_json: str | None = Form(None),
    db: Session = Depends(get_db),
):
    """Send a test notification using this template."""
    try:
        message = web_notifications_service.send_template_test(
            db,
            template_id=template_id,
            test_recipient=test_recipient,
            test_variables_json=test_variables_json,
        )
        if request.headers.get("HX-Request"):
            trigger = {
                "showToast": {
                    "type": "success",
                    "title": "Test Sent",
                    "message": message,
                }
            }
            return Response(
                status_code=200, headers={"HX-Trigger": json.dumps(trigger)}
            )
        return RedirectResponse(
            url=f"/admin/notifications/templates/{template_id}", status_code=303
        )
    except Exception as exc:
        if request.headers.get("HX-Request"):
            return _htmx_error_response(str(exc), status_code=200, reswap="none")
        return RedirectResponse(
            url=f"/admin/notifications/templates/{template_id}", status_code=303
        )


@router.post(
    "/templates/preview",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:write"))],
)
def notification_template_unsaved_preview(
    request: Request,
    channel: str = Form(...),
    subject: str | None = Form(None),
    body: str = Form(...),
    test_variables_json: str | None = Form(None),
):
    """Render template preview before the first save."""
    return templates.TemplateResponse(
        request,
        "admin/notifications/_template_preview.html",
        {
            "request": request,
            **web_notifications_service.render_template_preview_from_fields(
                channel=channel,
                subject=subject,
                body=body,
                test_variables_json=test_variables_json,
            ),
        },
    )


@router.post(
    "/templates/{template_id}/preview",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:write"))],
)
def notification_template_preview(
    request: Request,
    template_id: UUID,
    test_variables_json: str | None = Form(None),
    db: Session = Depends(get_db),
):
    """Render template preview with variable substitution."""
    return templates.TemplateResponse(
        request,
        "admin/notifications/_template_preview.html",
        {
            "request": request,
            **web_notifications_service.render_template_preview(
                db,
                template_id=template_id,
                test_variables_json=test_variables_json,
            ),
        },
    )


@router.delete(
    "/templates/{template_id}",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:write"))],
)
@router.post(
    "/templates/{template_id}/delete",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:write"))],
)
def notification_template_delete(
    request: Request,
    template_id: UUID,
    db: Session = Depends(get_db),
):
    """Delete (deactivate) a notification template."""
    try:
        web_notifications_service.delete_template(db, template_id=template_id)
        if request.headers.get("HX-Request"):
            return Response(
                status_code=200,
                headers={"HX-Redirect": "/admin/notifications/templates"},
            )
        return RedirectResponse(url="/admin/notifications/templates", status_code=303)
    except Exception as exc:
        if request.headers.get("HX-Request"):
            return _htmx_error_response(str(exc), status_code=200, reswap="none")
        return RedirectResponse(
            url=f"/admin/notifications/templates/{template_id}", status_code=303
        )


@router.get(
    "/queue",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:read"))],
)
def notification_queue(
    request: Request,
    status: str | None = None,
    channel: str | None = None,
    page: int = Query(1, ge=1),
    per_page: int = Query(25, ge=10, le=100),
    db: Session = Depends(get_db),
):
    """View pending and queued notifications."""
    from app.web.admin import get_current_user, get_sidebar_stats

    try:
        list_query = web_notifications_service.build_queue_list_query(
            status=status, channel=channel, page=page, per_page=per_page
        )
    except ValueError:
        list_query = web_notifications_service.build_queue_list_query(page=page)

    return templates.TemplateResponse(
        "admin/notifications/queue.html",
        {
            "request": request,
            **web_notifications_service.queue_context(db, list_query),
            "active_page": "notification-queue",
            "active_menu": "system",
            "current_user": get_current_user(request),
            "sidebar_stats": get_sidebar_stats(db),
        },
    )


@router.get(
    "/history",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:read"))],
)
def notification_history(
    request: Request,
    status: str | None = None,
    page: int = Query(1, ge=1),
    per_page: int = Query(25, ge=10, le=100),
    db: Session = Depends(get_db),
):
    """View notification delivery history."""
    from app.web.admin import get_current_user, get_sidebar_stats

    try:
        list_query = web_notifications_service.build_history_list_query(
            status=status, page=page, per_page=per_page
        )
    except ValueError:
        list_query = web_notifications_service.build_history_list_query(page=page)

    return templates.TemplateResponse(
        "admin/notifications/history.html",
        {
            "request": request,
            **web_notifications_service.history_context(db, list_query),
            "active_page": "notification-history",
            "active_menu": "system",
            "current_user": get_current_user(request),
            "sidebar_stats": get_sidebar_stats(db),
        },
    )


# ---------------------------------------------------------------------------
# Alert Notification Policies
# ---------------------------------------------------------------------------


@router.get(
    "/alert-policies",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:read"))],
)
def alert_policies_list(
    request: Request,
    channel: str | None = None,
    status: str | None = None,
    severity_min: str | None = None,
    active: str | None = None,
    page: int = Query(1, ge=1),
    per_page: int = Query(25, ge=10, le=100),
    db: Session = Depends(get_db),
):
    """List alert notification policies."""
    state = web_alert_policies_service.alert_policies_list_data(
        db,
        page=page,
        per_page=per_page,
        channel=channel,
        status=status,
        severity_min=severity_min,
        active=active,
    )
    from app.web.admin import get_current_user, get_sidebar_stats

    return templates.TemplateResponse(
        "admin/notifications/alert_policies.html",
        {
            "request": request,
            **state,
            "active_page": "alert-policies",
            "active_menu": "system",
            "current_user": get_current_user(request),
            "sidebar_stats": get_sidebar_stats(db),
        },
    )


@router.get(
    "/alert-policies/new",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:write"))],
)
def alert_policy_new(request: Request, db: Session = Depends(get_db)):
    """Create new alert policy form."""
    state = web_alert_policies_service.alert_policy_form_data(db)
    from app.web.admin import get_current_user, get_sidebar_stats

    return templates.TemplateResponse(
        "admin/notifications/alert_policy_form.html",
        {
            "request": request,
            **state,
            "action_url": "/admin/notifications/alert-policies",
            "form_title": "New Alert Policy",
            "submit_label": "Create Policy",
            "active_page": "alert-policies",
            "active_menu": "system",
            "current_user": get_current_user(request),
            "sidebar_stats": get_sidebar_stats(db),
        },
    )


@router.post(
    "/alert-policies",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:write"))],
)
def alert_policy_create(
    request: Request,
    name: str = Form(...),
    channel: str = Form(...),
    recipient: str = Form(...),
    severity_min: str = Form("warning"),
    template_id: str | None = Form(None),
    notes: str | None = Form(None),
    is_active: str | None = Form(None),
    db: Session = Depends(get_db),
):
    """Create an alert notification policy."""
    try:
        policy = web_alert_policies_service.create_alert_policy(
            db,
            name=name,
            channel=channel,
            recipient=recipient,
            severity_min=severity_min,
            template_id=template_id,
            notes=notes,
            is_active=is_active,
        )
        return RedirectResponse(
            url=f"/admin/notifications/alert-policies/{policy.id}",
            status_code=303,
        )
    except Exception as exc:
        db.rollback()
        state = web_alert_policies_service.alert_policy_form_data(db)
        from app.web.admin import get_current_user, get_sidebar_stats

        return templates.TemplateResponse(
            "admin/notifications/alert_policy_form.html",
            {
                "request": request,
                **state,
                "action_url": "/admin/notifications/alert-policies",
                "form_title": "New Alert Policy",
                "submit_label": "Create Policy",
                "error": str(exc),
                "active_page": "alert-policies",
                "active_menu": "system",
                "current_user": get_current_user(request),
                "sidebar_stats": get_sidebar_stats(db),
            },
            status_code=400,
        )


@router.get(
    "/alert-policies/{policy_id}",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:read"))],
)
def alert_policy_detail(
    request: Request,
    policy_id: UUID,
    db: Session = Depends(get_db),
):
    """View and edit alert policy with escalation steps."""
    state = web_alert_policies_service.alert_policy_detail_data(
        db, policy_id=str(policy_id)
    )
    if not state:
        return templates.TemplateResponse(
            "admin/errors/404.html",
            {"request": request, "message": "Alert policy not found"},
            status_code=404,
        )
    from app.web.admin import get_current_user, get_sidebar_stats

    return templates.TemplateResponse(
        "admin/notifications/alert_policy_form.html",
        {
            "request": request,
            **state,
            "action_url": f"/admin/notifications/alert-policies/{policy_id}",
            "form_title": "Edit Alert Policy",
            "submit_label": "Update Policy",
            "active_page": "alert-policies",
            "active_menu": "system",
            "current_user": get_current_user(request),
            "sidebar_stats": get_sidebar_stats(db),
        },
    )


@router.post(
    "/alert-policies/{policy_id}",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:write"))],
)
def alert_policy_update(
    request: Request,
    policy_id: UUID,
    name: str = Form(...),
    channel: str = Form(...),
    recipient: str = Form(...),
    severity_min: str = Form("warning"),
    template_id: str | None = Form(None),
    notes: str | None = Form(None),
    is_active: str | None = Form(None),
    db: Session = Depends(get_db),
):
    """Update an alert notification policy."""
    try:
        web_alert_policies_service.update_alert_policy(
            db,
            policy_id=policy_id,
            name=name,
            channel=channel,
            recipient=recipient,
            severity_min=severity_min,
            template_id=template_id,
            notes=notes,
            is_active=is_active,
        )
        return RedirectResponse(
            url=f"/admin/notifications/alert-policies/{policy_id}",
            status_code=303,
        )
    except Exception as exc:
        db.rollback()
        state = web_alert_policies_service.alert_policy_detail_data(
            db, policy_id=str(policy_id)
        )
        from app.web.admin import get_current_user, get_sidebar_stats

        return templates.TemplateResponse(
            "admin/notifications/alert_policy_form.html",
            {
                "request": request,
                **(state or {}),
                "action_url": f"/admin/notifications/alert-policies/{policy_id}",
                "form_title": "Edit Alert Policy",
                "submit_label": "Update Policy",
                "error": str(exc),
                "active_page": "alert-policies",
                "active_menu": "system",
                "current_user": get_current_user(request),
                "sidebar_stats": get_sidebar_stats(db),
            },
            status_code=400,
        )


@router.post(
    "/alert-policies/{policy_id}/delete",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:write"))],
)
def alert_policy_delete(policy_id: UUID, db: Session = Depends(get_db)):
    """Delete an alert notification policy."""
    web_alert_policies_service.delete_alert_policy(db, policy_id=policy_id)
    return RedirectResponse(url="/admin/notifications/alert-policies", status_code=303)


@router.post(
    "/alert-policies/{policy_id}/steps",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:write"))],
)
def alert_policy_step_create(
    request: Request,
    policy_id: UUID,
    step_index: int = Form(0),
    delay_minutes: int = Form(0),
    step_channel: str = Form("email"),
    step_recipient: str | None = Form(None),
    step_rotation_id: str | None = Form(None),
    db: Session = Depends(get_db),
):
    """Add an escalation step to an alert policy."""
    web_alert_policies_service.create_alert_policy_step(
        db,
        policy_id=policy_id,
        step_index=step_index,
        delay_minutes=delay_minutes,
        step_channel=step_channel,
        step_recipient=step_recipient,
        step_rotation_id=step_rotation_id,
    )
    return RedirectResponse(
        url=f"/admin/notifications/alert-policies/{policy_id}",
        status_code=303,
    )


@router.post(
    "/alert-policies/{policy_id}/steps/{step_id}/delete",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:write"))],
)
def alert_policy_step_delete(
    policy_id: UUID,
    step_id: UUID,
    db: Session = Depends(get_db),
):
    """Delete an escalation step."""
    web_alert_policies_service.delete_alert_policy_step(db, step_id=step_id)
    return RedirectResponse(
        url=f"/admin/notifications/alert-policies/{policy_id}",
        status_code=303,
    )


# ---------------------------------------------------------------------------
# Operational SLA Policies
# ---------------------------------------------------------------------------


def _sla_policy_page_context(
    request: Request,
    db: Session,
    state: dict[str, object],
    **extra,
) -> dict[str, object]:
    from app.web.admin import get_current_user, get_sidebar_stats

    return {
        "request": request,
        **state,
        **extra,
        "active_page": "sla-policies",
        "active_menu": "system",
        "current_user": get_current_user(request),
        "sidebar_stats": get_sidebar_stats(db),
    }


@router.get(
    "/sla-policies",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:read"))],
)
def sla_policies_list(
    request: Request,
    trigger: str | None = None,
    active: str | None = None,
    page: int = Query(1, ge=1),
    per_page: int = Query(25, ge=10, le=100),
    db: Session = Depends(get_db),
):
    """List UI-owned SLA event escalation policies."""
    state = web_sla_policies_service.list_data(
        db,
        trigger=trigger,
        active=active,
        page=page,
        per_page=per_page,
    )
    return templates.TemplateResponse(
        "admin/notifications/sla_policies.html",
        _sla_policy_page_context(request, db, state),
    )


@router.get(
    "/sla-policies/new",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:write"))],
)
def sla_policy_new(request: Request, db: Session = Depends(get_db)):
    state = web_sla_policies_service.form_data(db)
    assert state is not None
    return templates.TemplateResponse(
        "admin/notifications/sla_policy_form.html",
        _sla_policy_page_context(
            request,
            db,
            state,
            action_url="/admin/notifications/sla-policies",
            form_title="New SLA Policy",
            submit_label="Create Policy",
        ),
    )


@router.post(
    "/sla-policies",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:write"))],
)
def sla_policy_create(
    request: Request,
    name: str = Form(...),
    entity_type: str = Form(...),
    trigger: str = Form(...),
    level: int = Form(...),
    delay_minutes: int = Form(...),
    channels: list[str] = Form(default=[]),
    min_severity: str | None = Form(None),
    min_affected_customers: int | None = Form(None),
    near_breach_minutes: int | None = Form(None),
    notes: str | None = Form(None),
    is_active: str | None = Form(None),
    db: Session = Depends(get_db),
):
    context = _sla_policy_command_context(
        request,
        scope=f"{entity_type}:{trigger}:{level}",
        reason="admin_operational_sla_policy_creation",
    )
    db_session_adapter.release_read_transaction(db)
    try:
        policy = web_sla_policies_service.create_policy(
            db,
            context=context,
            name=name,
            entity_type=entity_type,
            trigger=trigger,
            level=level,
            delay_minutes=delay_minutes,
            channels=channels,
            min_severity=min_severity,
            min_affected_customers=min_affected_customers,
            near_breach_minutes=near_breach_minutes,
            notes=notes,
            is_active=is_active is not None,
        )
        return RedirectResponse(
            url=f"/admin/notifications/sla-policies/{policy.id}",
            status_code=303,
        )
    except DomainError as exc:
        state = web_sla_policies_service.form_data(db)
        assert state is not None
        return templates.TemplateResponse(
            "admin/notifications/sla_policy_form.html",
            _sla_policy_page_context(
                request,
                db,
                state,
                action_url="/admin/notifications/sla-policies",
                form_title="New SLA Policy",
                submit_label="Create Policy",
                error=exc.message,
            ),
            status_code=400,
        )


@router.get(
    "/sla-policies/{policy_id}",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:read"))],
)
def sla_policy_detail(
    request: Request,
    policy_id: UUID,
    db: Session = Depends(get_db),
):
    state = web_sla_policies_service.form_data(db, policy_id=policy_id)
    if state is None:
        return templates.TemplateResponse(
            "admin/errors/404.html",
            {"request": request, "message": "SLA policy not found"},
            status_code=404,
        )
    return templates.TemplateResponse(
        "admin/notifications/sla_policy_form.html",
        _sla_policy_page_context(
            request,
            db,
            state,
            action_url=f"/admin/notifications/sla-policies/{policy_id}",
            form_title="Edit SLA Policy",
            submit_label="Update Policy",
        ),
    )


@router.post(
    "/sla-policies/{policy_id}",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:write"))],
)
def sla_policy_update(
    request: Request,
    policy_id: UUID,
    name: str = Form(...),
    entity_type: str = Form(...),
    trigger: str = Form(...),
    level: int = Form(...),
    delay_minutes: int = Form(...),
    channels: list[str] = Form(default=[]),
    min_severity: str | None = Form(None),
    min_affected_customers: int | None = Form(None),
    near_breach_minutes: int | None = Form(None),
    notes: str | None = Form(None),
    is_active: str | None = Form(None),
    db: Session = Depends(get_db),
):
    context = _sla_policy_command_context(
        request,
        scope=str(policy_id),
        reason="admin_operational_sla_policy_update",
    )
    db_session_adapter.release_read_transaction(db)
    try:
        web_sla_policies_service.update_policy(
            db,
            context=context,
            policy_id=policy_id,
            name=name,
            entity_type=entity_type,
            trigger=trigger,
            level=level,
            delay_minutes=delay_minutes,
            channels=channels,
            min_severity=min_severity,
            min_affected_customers=min_affected_customers,
            near_breach_minutes=near_breach_minutes,
            notes=notes,
            is_active=is_active is not None,
        )
        return RedirectResponse(
            url=f"/admin/notifications/sla-policies/{policy_id}",
            status_code=303,
        )
    except DomainError as exc:
        state = web_sla_policies_service.form_data(db, policy_id=policy_id)
        if state is None:
            return templates.TemplateResponse(
                "admin/errors/404.html",
                {"request": request, "message": "SLA policy not found"},
                status_code=404,
            )
        return templates.TemplateResponse(
            "admin/notifications/sla_policy_form.html",
            _sla_policy_page_context(
                request,
                db,
                state,
                action_url=f"/admin/notifications/sla-policies/{policy_id}",
                form_title="Edit SLA Policy",
                submit_label="Update Policy",
                error=exc.message,
            ),
            status_code=400,
        )


@router.post(
    "/sla-policies/{policy_id}/delete",
    dependencies=[Depends(require_permission("notification:write"))],
)
def sla_policy_delete(
    policy_id: UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    context = _sla_policy_command_context(
        request,
        scope=str(policy_id),
        reason="admin_operational_sla_policy_deactivation",
    )
    db_session_adapter.release_read_transaction(db)
    web_sla_policies_service.deactivate_policy(
        db,
        context=context,
        policy_id=policy_id,
    )
    return RedirectResponse(url="/admin/notifications/sla-policies", status_code=303)


# ---------------------------------------------------------------------------
# On-Call Rotations
# ---------------------------------------------------------------------------


@router.get(
    "/oncall-rotations",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:read"))],
)
def oncall_rotations_list(
    request: Request,
    page: int = Query(1, ge=1),
    per_page: int = Query(25, ge=10, le=100),
    db: Session = Depends(get_db),
):
    """List on-call rotations."""
    state = web_alert_policies_service.oncall_rotations_list_data(
        db, page=page, per_page=per_page
    )
    from app.web.admin import get_current_user, get_sidebar_stats

    return templates.TemplateResponse(
        "admin/notifications/oncall_rotations.html",
        {
            "request": request,
            **state,
            "active_page": "oncall-rotations",
            "active_menu": "system",
            "current_user": get_current_user(request),
            "sidebar_stats": get_sidebar_stats(db),
        },
    )


@router.post(
    "/oncall-rotations",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:write"))],
)
def oncall_rotation_create(
    request: Request,
    name: str = Form(...),
    timezone: str = Form(APP_TIMEZONE_NAME),
    notes: str | None = Form(None),
    db: Session = Depends(get_db),
):
    """Create an on-call rotation."""
    try:
        rotation = web_alert_policies_service.create_oncall_rotation(
            db,
            name=name,
            timezone=timezone,
            notes=notes,
        )
        return RedirectResponse(
            url=f"/admin/notifications/oncall-rotations/{rotation.id}",
            status_code=303,
        )
    except Exception as exc:
        db.rollback()
        state = web_alert_policies_service.oncall_rotations_list_data(
            db, page=1, per_page=25
        )
        from app.web.admin import get_current_user, get_sidebar_stats

        return templates.TemplateResponse(
            "admin/notifications/oncall_rotations.html",
            {
                "request": request,
                **state,
                "error": str(exc),
                "active_page": "oncall-rotations",
                "active_menu": "system",
                "current_user": get_current_user(request),
                "sidebar_stats": get_sidebar_stats(db),
            },
            status_code=400,
        )


@router.get(
    "/oncall-rotations/{rotation_id}",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:read"))],
)
def oncall_rotation_detail(
    request: Request,
    rotation_id: UUID,
    db: Session = Depends(get_db),
):
    """View on-call rotation with members."""
    state = web_alert_policies_service.oncall_rotation_detail_data(
        db, rotation_id=str(rotation_id)
    )
    if not state:
        return templates.TemplateResponse(
            "admin/errors/404.html",
            {"request": request, "message": "On-call rotation not found"},
            status_code=404,
        )
    from app.web.admin import get_current_user, get_sidebar_stats

    return templates.TemplateResponse(
        "admin/notifications/oncall_form.html",
        {
            "request": request,
            **state,
            "active_page": "oncall-rotations",
            "active_menu": "system",
            "current_user": get_current_user(request),
            "sidebar_stats": get_sidebar_stats(db),
        },
    )


@router.post(
    "/oncall-rotations/{rotation_id}",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:write"))],
)
def oncall_rotation_update(
    request: Request,
    rotation_id: UUID,
    name: str = Form(...),
    timezone: str = Form(APP_TIMEZONE_NAME),
    notes: str | None = Form(None),
    is_active: str | None = Form(None),
    db: Session = Depends(get_db),
):
    """Update an on-call rotation."""
    try:
        web_alert_policies_service.update_oncall_rotation(
            db,
            rotation_id=rotation_id,
            name=name,
            timezone=timezone,
            notes=notes,
            is_active=is_active,
        )
        return RedirectResponse(
            url=f"/admin/notifications/oncall-rotations/{rotation_id}",
            status_code=303,
        )
    except Exception as exc:
        db.rollback()
        state = web_alert_policies_service.oncall_rotation_detail_data(
            db, rotation_id=str(rotation_id)
        )
        from app.web.admin import get_current_user, get_sidebar_stats

        return templates.TemplateResponse(
            "admin/notifications/oncall_form.html",
            {
                "request": request,
                **(state or {}),
                "error": str(exc),
                "active_page": "oncall-rotations",
                "active_menu": "system",
                "current_user": get_current_user(request),
                "sidebar_stats": get_sidebar_stats(db),
            },
            status_code=400,
        )


@router.post(
    "/oncall-rotations/{rotation_id}/delete",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:write"))],
)
def oncall_rotation_delete(rotation_id: UUID, db: Session = Depends(get_db)):
    """Delete an on-call rotation."""
    web_alert_policies_service.delete_oncall_rotation(db, rotation_id=rotation_id)
    return RedirectResponse(
        url="/admin/notifications/oncall-rotations", status_code=303
    )


@router.post(
    "/oncall-rotations/{rotation_id}/members",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:write"))],
)
def oncall_rotation_member_create(
    request: Request,
    rotation_id: UUID,
    member_name: str = Form(...),
    member_contact: str = Form(...),
    member_priority: int = Form(0),
    db: Session = Depends(get_db),
):
    """Add a member to an on-call rotation."""
    web_alert_policies_service.create_oncall_rotation_member(
        db,
        rotation_id=rotation_id,
        member_name=member_name,
        member_contact=member_contact,
        member_priority=member_priority,
    )
    return RedirectResponse(
        url=f"/admin/notifications/oncall-rotations/{rotation_id}",
        status_code=303,
    )


@router.post(
    "/oncall-rotations/{rotation_id}/members/{member_id}/delete",
    response_class=HTMLResponse,
    dependencies=[Depends(require_permission("notification:write"))],
)
def oncall_rotation_member_delete(
    rotation_id: UUID,
    member_id: UUID,
    db: Session = Depends(get_db),
):
    """Remove a member from an on-call rotation."""
    web_alert_policies_service.delete_oncall_rotation_member(db, member_id=member_id)
    return RedirectResponse(
        url=f"/admin/notifications/oncall-rotations/{rotation_id}",
        status_code=303,
    )


def _require_bulk_history_staff(request: Request) -> None:
    auth = getattr(request.state, "auth", {})
    if not isinstance(auth, Mapping) or auth.get("principal_type") != "system_user":
        raise HTTPException(
            status_code=401, detail="Sign in as staff to view bulk sends."
        )
    principal_id = auth.get("principal_id")
    try:
        UUID(str(principal_id))
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=401, detail="Sign in as staff to view bulk sends."
        ) from exc


@router.get(
    "/bulk-message-history",
    response_class=HTMLResponse,
    dependencies=[
        Depends(require_permission("notification:read")),
        Depends(require_permission("communications:customer:send")),
    ],
)
def notification_bulk_history(
    request: Request,
    search: str | None = None,
    channel: Literal["email", "sms", "push", "whatsapp", ""] = "",
    status: BulkHistoryState | Literal[""] = "",
    date_from: date | Literal[""] = "",
    date_to: date | Literal[""] = "",
    page: int = Query(1, ge=1),
    per_page: int = Query(25, ge=1),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    from app.web.admin import get_current_user, get_sidebar_stats

    _require_bulk_history_staff(request)
    if per_page not in customer_bulk_messages.BULK_HISTORY_LIST.per_page_options:
        raise HTTPException(status_code=400, detail="Unsupported page size.")
    try:
        list_query = customer_bulk_messages.build_history_query(
            search=search,
            channel=channel,
            status=status if isinstance(status, BulkHistoryState) else None,
            date_from=date_from or None,
            date_to=date_to or None,
            page=page,
            per_page=per_page,
        )
        result = customer_bulk_messages.history(
            db=db,
            query=customer_bulk_messages.BulkHistoryQuery(
                list_query=list_query,
            ),
        )
    except DomainError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc
    return templates.TemplateResponse(
        request=request,
        name="admin/notifications/bulk_history.html",
        context={
            "request": request,
            "history": result,
            "statuses": tuple(BulkHistoryState),
            "active_page": "notification-history",
            "active_menu": "system",
            "current_user": get_current_user(request),
            "sidebar_stats": get_sidebar_stats(db),
        },
        headers={"Cache-Control": "no-store"},
    )


@router.get(
    "/bulk-message-history/{request_id}",
    response_class=HTMLResponse,
    dependencies=[
        Depends(require_permission("notification:read")),
        Depends(require_permission("communications:customer:send")),
    ],
)
def notification_bulk_history_detail(
    request: Request,
    request_id: UUID,
    search: str | None = None,
    status: BulkRecipientStatus | Literal[""] = "",
    page: int = Query(1, ge=1),
    per_page: int = Query(25, ge=1),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    from app.web.admin import get_current_user, get_sidebar_stats

    _require_bulk_history_staff(request)
    if per_page not in customer_bulk_messages.BULK_RECIPIENT_LIST.per_page_options:
        raise HTTPException(status_code=400, detail="Unsupported page size.")
    try:
        detail = customer_bulk_messages.history_detail(
            db=db,
            query=customer_bulk_messages.BulkHistoryDetailQuery(
                request_id=request_id,
                list_query=customer_bulk_messages.build_recipient_query(
                    search=search,
                    status=status or None,
                    page=page,
                    per_page=per_page,
                ),
            ),
        )
    except DomainError as exc:
        raise HTTPException(
            status_code=404 if exc.code.endswith("not_found") else 400,
            detail=exc.message,
        ) from exc
    return templates.TemplateResponse(
        request=request,
        name="admin/notifications/bulk_history_detail.html",
        context={
            "request": request,
            "detail": detail,
            "recipient_statuses": customer_bulk_messages.BULK_RECIPIENT_STATUSES,
            "active_page": "notification-history",
            "active_menu": "system",
            "current_user": get_current_user(request),
            "sidebar_stats": get_sidebar_stats(db),
        },
        headers={"Cache-Control": "no-store"},
    )
