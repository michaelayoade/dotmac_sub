"""Catalogue speed schedule editor and read-only impact preview."""

import hmac
import json
from datetime import UTC, datetime, time
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import ValidationError
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from app.db import get_db
from app.services import catalog_speed_schedule as schedules
from app.services import speed_schedule_worker
from app.services.audit_adapter import AuditActor
from app.services.auth_dependencies import require_permission, require_user_auth
from app.services.auth_token_signing import jwt_secret
from app.services.db_session_adapter import db_session_adapter
from app.services.domain_errors import DomainError
from app.services.speed_schedule import SpeedSchedule
from app.services.staff_provisioning import (
    StaffDisplayIdentityQuery,
    resolve_staff_display_identities,
)
from app.web.request_parsing import parse_form_data

router = APIRouter(
    dependencies=[
        Depends(require_permission("catalog:write")),
        Depends(require_permission("catalog:billing_write")),
    ]
)
_PATH = "/speed-schedules"
_FIELDS = (
    "name",
    "method",
    "download",
    "upload",
    "start",
    "end",
    "timezone",
    "valid_until",
)


def _actor(
    auth: dict[str, object] = Depends(require_user_auth), db: Session = Depends(get_db)
) -> AuditActor:
    try:
        staff_id = UUID(str(auth.get("principal_id")))
    except ValueError as exc:
        raise HTTPException(403, "Staff account required") from exc
    if auth.get("principal_type") != "system_user":
        raise HTTPException(403, "Staff account required")
    identities = resolve_staff_display_identities(
        db=db, query=StaffDisplayIdentityQuery(user_ids=frozenset({staff_id}))
    ).identities
    if not identities or not identities[0].display_name:
        raise HTTPException(403, "Staff identity unavailable")
    return AuditActor.user(str(staff_id), label=identities[0].display_name)


def _values(form: FormData) -> dict[str, object]:
    return {
        **{key: str(form.get(key, "")) for key in _FIELDS},
        "enabled": form.get("enabled") == "yes",
        "days": [str(day) for day in form.getlist("days")],
        "valid_until": str(form.get("valid_until") or "") or None,
    }


def _confirmation(
    db: Session,
    *,
    command: schedules.SaveSchedules,
    offers: list[schedules.ScheduleOffer],
    expires: int,
) -> str:
    impact = sorted(
        (
            str(o.id),
            o.version,
            o.active_count,
            o.download_mbps,
            o.upload_mbps,
            o.can_enable,
            o.has_policy,
        )
        for o in offers
        if o.id in command.offer_versions
    )
    payload = json.dumps(
        (
            "catalog.speed-schedule.v1",
            command.actor.actor_id,
            impact,
            command.schedule.model_dump(mode="json"),
            expires,
        ),
        sort_keys=True,
    )
    signature = hmac.digest(
        jwt_secret(db=db).encode(), payload.encode(), "sha256"
    ).hex()
    return f"{expires}.{signature}"


def _render(
    request: Request,
    db: Session,
    offers: list[schedules.ScheduleOffer],
    selected: set[str],
    values: dict[str, object],
    *,
    preview: SpeedSchedule | None = None,
    confirmation: str = "",
    error: str = "",
    status: int = 200,
) -> Response:
    from app.web.admin.catalog import _base_context, templates

    chosen = [o for o in offers if str(o.id) in selected]
    rates: dict[UUID, tuple[float, float]] = {}
    down = up = Decimal(0)
    if preview:
        try:
            for offer in chosen:
                rates[offer.id] = schedules.preview_rate(offer=offer, schedule=preview)
                download, upload = rates[offer.id]
                down += (
                    Decimal(str(download)) - Decimal(str(offer.download_mbps))
                ) * offer.active_count
                up += (
                    Decimal(str(upload)) - Decimal(str(offer.upload_mbps))
                ) * offer.active_count
        except DomainError as exc:
            preview, confirmation, error, status = None, "", exc.message, 422
    now = datetime.now(UTC)
    context = _base_context(request, db, "catalog")
    context.update(
        execution=speed_schedule_worker.execution_summary(db=db, now=now),
        checked_at=now.strftime("%d %b %Y %H:%M UTC"),
        extra_down=format(down, ",.3f").rstrip("0").rstrip("."),
        extra_up=format(up, ",.3f").rstrip("0").rstrip("."),
        unavailable={o.id for o in offers if not o.download_mbps or not o.upload_mbps},
        offers=offers,
        selected=selected,
        values=values,
        preview=preview,
        overnight=preview is not None and preview.end < preview.start,
        confirmation=confirmation,
        chosen=chosen,
        rates=rates,
        active_count=sum(o.active_count for o in chosen),
        error=error,
        fields=_FIELDS,
    )
    return templates.TemplateResponse(
        "admin/catalog/speed_schedules.html", context, status_code=status
    )


def _default_schedule(*, enabled: bool) -> SpeedSchedule:
    return SpeedSchedule(
        name="Night Boost",
        enabled=enabled,
        method="multiply",
        download=2,
        upload=2,
        start=time(22),
        end=time(5),
        timezone="Africa/Lagos",
        days=tuple(range(7)),
        valid_until=None,
    )


@router.get(_PATH, response_class=HTMLResponse)
def schedule_editor(
    request: Request, offer_id: UUID | None = None, db: Session = Depends(get_db)
) -> Response:
    offers = schedules.list_schedule_offers(db=db)
    current = next((o for o in offers if o.id == offer_id), None)
    if offer_id and current is None:
        raise HTTPException(404, "Offer unavailable for speed schedules")
    schedule = (current.schedule if current else None) or _default_schedule(
        enabled=True
    )
    if current and not current.can_enable:
        schedule = schedule.model_copy(update={"enabled": False})
    return _render(
        request,
        db,
        offers,
        {str(offer_id)} if offer_id else set(),
        schedule.model_dump(mode="json"),
    )


@router.post(_PATH, response_class=HTMLResponse)
def schedule_submit(
    request: Request,
    form: FormData = Depends(parse_form_data),
    actor: AuditActor = Depends(_actor),
    db: Session = Depends(get_db),
) -> Response:
    offers = schedules.list_schedule_offers(db=db)
    submitted = [str(item).partition(":") for item in form.getlist("offer")]
    selected = {item[0] for item in submitted}
    values = _values(form)
    versions = {o.id: o.version for o in offers if str(o.id) in selected}
    if (
        not selected
        or len(versions) != len(selected)
        or any(
            (str(key), ":", version) not in submitted
            for key, version in versions.items()
        )
    ):
        return _render(
            request,
            db,
            offers,
            selected,
            values,
            error="Select available offers and review their current settings.",
            status=409 if selected else 422,
        )
    try:
        # Removing a policy must still work when the old rate or rule is invalid.
        schedule = (
            SpeedSchedule.model_validate(values)
            if values["enabled"]
            else _default_schedule(enabled=False)
        )
    except ValidationError as exc:
        errors = " ".join(
            f"{'.'.join(map(str, e['loc'])) or 'Schedule'} – {e['msg']}"
            for e in exc.errors()
        )
        return _render(request, db, offers, selected, values, error=errors, status=422)
    if form.get("action") == "edit":
        return _render(request, db, offers, selected, values)
    command = schedules.SaveSchedules(
        offer_versions=versions, schedule=schedule, actor=actor
    )
    now = int(datetime.now(UTC).timestamp())
    if form.get("action") != "save":
        token = _confirmation(db, command=command, offers=offers, expires=now + 900)
        return _render(
            request, db, offers, selected, values, preview=schedule, confirmation=token
        )
    token = str(form.get("confirmation", ""))
    stamp = token.partition(".")[0]
    expires = int(stamp) if len(stamp) <= 12 and stamp.isdecimal() else 0
    if not now < expires <= now + 900 or not hmac.compare_digest(
        token.encode(),
        _confirmation(db, command=command, offers=offers, expires=expires).encode(),
    ):
        return _render(
            request,
            db,
            offers,
            selected,
            values,
            error="This preview expired or changed. Review the speeds again.",
            status=409,
        )
    try:
        with db_session_adapter.owner_command_session() as writer:
            schedules.save_schedules(
                db=writer,
                command=command,
            )
    except DomainError as exc:
        return _render(
            request, db, offers, selected, values, error=exc.message, status=409
        )
    return RedirectResponse("/admin/catalog/speed-schedules?saved=1", status_code=303)
