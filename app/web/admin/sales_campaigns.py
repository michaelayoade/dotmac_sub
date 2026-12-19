"""Campaign administration under Sales. Calls the existing write owners."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated, Literal, TypeVar
from urllib.parse import urlencode
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import AwareDatetime, BaseModel, BeforeValidator, Field, ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.datastructures import FormData
from starlette.responses import Response

from app.api.campaigns import campaign_error_status
from app.api.deps import require_staff_audit_actor
from app.db import get_db
from app.models.comms_campaign import (
    CampaignChannel,
    CampaignRecipientStatus,
    CampaignSender,
    CampaignStatus,
    CampaignStep,
)
from app.models.notification import (
    NotificationChannel,
    SuppressionReason,
    SuppressionScope,
)
from app.schemas.campaigns import (
    CampaignCreate,
    CampaignDetailRead,
    CampaignSenderCreate,
    CampaignSenderUpdate,
    CampaignStepCreate,
    CampaignStepUpdate,
    CampaignUpdate,
    SuppressionCreate,
)
from app.services import comms_campaigns as campaigns
from app.services import communication_eligibility
from app.services.action_forms import (
    ActionConfirmation,
    ActionField,
    ActionFieldKind,
    ActionForm,
    ActionFormSubmission,
    ActionHiddenValue,
    ActionOption,
)
from app.services.audit_adapter import AuditActor
from app.services.auth_dependencies import require_role
from app.services.db_session_adapter import db_session_adapter
from app.services.domain_errors import DomainError
from app.services.web_action_readiness import readiness_panel

# Load the optional campaign package only on journey requests. Its a2 service
# imports the kernel consent models, which must stay out of Sub's startup graph.
if TYPE_CHECKING:
    from app.services.campaign_journey import JourneyDefinition

BASE = "/admin/sales/campaigns"
PAGE_SIZE = 25

router = APIRouter(
    prefix="/campaigns",
    tags=["web-admin-sales-campaigns"],
    dependencies=[Depends(require_role("admin"))],
)
templates = Jinja2Templates(directory="templates")
ModelT = TypeVar("ModelT", bound=BaseModel)
PageNumber = Annotated[int, Query(ge=1)]
CampaignSection = Literal["overview", "recipients", "steps"]


def _blank_to_none(value: object) -> object:
    return None if value == "" else value


CampaignStatusFilter = Annotated[CampaignStatus | None, BeforeValidator(_blank_to_none)]
CampaignChannelFilter = Annotated[
    CampaignChannel | None, BeforeValidator(_blank_to_none)
]
NotificationChannelFilter = Annotated[
    NotificationChannel | None, BeforeValidator(_blank_to_none)
]
RecipientStatusFilter = Annotated[
    CampaignRecipientStatus | None, BeforeValidator(_blank_to_none)
]
SenderActiveFilter = Annotated[bool | None, BeforeValidator(_blank_to_none)]


def _render(
    request: Request, db: Session, *, response_status: int = 200, **context: object
) -> Response:
    from app.web.admin.sales import _ctx

    return templates.TemplateResponse(
        request,
        "admin/sales/campaigns.html",
        {
            **_ctx(request, db, "sales-campaigns"),
            "base": BASE,
            "channels": tuple(CampaignChannel),
            "statuses": tuple(CampaignStatus),
            "recipient_statuses": tuple(CampaignRecipientStatus),
            "suppression_channels": tuple(NotificationChannel),
            **context,
        },
        status_code=response_status,
    )


def _pager(path: str, page: int, count: int, **filters: str) -> dict[str, str | None]:
    params = {key: value for key, value in filters.items() if value}
    return {
        "previous": f"{path}?{urlencode(params | {'page': page - 1})}"
        if page > 1
        else None,
        "next": f"{path}?{urlencode(params | {'page': page + 1})}"
        if count > PAGE_SIZE
        else None,
    }


async def _submitted(request: Request) -> FormData:
    return await request.form()


def _payload(model: type[ModelT], form: FormData) -> ModelT:
    values: dict[str, object] = {}
    for field in model.model_fields.keys() & form.keys():
        raw = form[field]
        if not isinstance(raw, str):
            raise HTTPException(422, detail="Please enter a text value.")
        values[field] = raw if raw.strip() else None
        if (
            field in {"metadata", "segment_filter", "whatsapp_template_components"}
            and raw.strip()
        ):
            try:
                values[field] = json.loads(raw)
            except ValueError as exc:
                raise HTTPException(
                    422,
                    detail=f"{field.replace('_', ' ').capitalize()} must contain a JSON object.",
                ) from exc
    return model.model_validate(values)


def _field(
    key: str,
    label: str,
    value: object = None,
    *,
    kind: ActionFieldKind = ActionFieldKind.text,
    required: bool = False,
    help_text: str | None = None,
    options: tuple[ActionOption, ...] = (),
) -> ActionField:
    if isinstance(value, dict):
        value = json.dumps(value, indent=2)
    return ActionField(
        key,
        label,
        kind,
        "" if value is None else str(value),
        required=required,
        help_text=help_text,
        options=options,
    )


def _form(
    key: str,
    title: str,
    description: str,
    action_url: str,
    submit: str,
    fields: tuple[ActionField, ...] = (),
    *,
    hidden: tuple[ActionHiddenValue, ...] = (),
    confirmation: str | None = None,
) -> ActionForm:
    return ActionForm(
        key=key,
        title=title,
        description=description,
        action_url=action_url,
        submit_label=submit,
        fields=fields,
        hidden_values=hidden,
        confirmation=ActionConfirmation(title, confirmation) if confirmation else None,
    )


def _campaign_form(
    campaign: CampaignDetailRead | None,
    *,
    senders: tuple[ActionOption, ...] = (),
) -> ActionForm:
    sender_id = (
        str(campaign.campaign_sender_id)
        if campaign and campaign.campaign_sender_id
        else ""
    )
    sender_options = (ActionOption("default", "Use default sender"), *senders)
    if sender_id and all(item.value != sender_id for item in sender_options):
        sender_options += (ActionOption(sender_id, "Current sender"),)
    fields = [
        _field(
            "name", "Campaign name", campaign.name if campaign else None, required=True
        ),
    ]
    if campaign is None:
        fields += [
            _field(
                "campaign_type",
                "Campaign type",
                "one_time",
                kind=ActionFieldKind.select,
                options=(
                    ActionOption("one_time", "One-time"),
                    ActionOption("nurture", "Nurture"),
                ),
            ),
            _field(
                "channel",
                "Channel",
                "email",
                kind=ActionFieldKind.select,
                options=(
                    ActionOption("email", "Email"),
                    ActionOption("whatsapp", "WhatsApp"),
                ),
            ),
        ]
    fields += [
        _field("subject", "Subject", campaign.subject if campaign else None),
        _field(
            "body_text",
            "Message",
            campaign.body_text if campaign else None,
            kind=ActionFieldKind.textarea,
        ),
        _field(
            "body_html",
            "HTML message",
            campaign.body_html if campaign else None,
            kind=ActionFieldKind.textarea,
        ),
        _field(
            "campaign_sender_id",
            "Sender",
            sender_id or "default",
            kind=ActionFieldKind.select,
            options=sender_options,
        ),
        _field(
            "segment_filter",
            "Subscriber filters",
            campaign.segment_filter if campaign else None,
            kind=ActionFieldKind.textarea,
            help_text="Optional JSON filters. Campaigns include eligible subscribers who opted in to marketing.",
        ),
        _field(
            "send_window_start_hour",
            "Send window start hour",
            campaign.send_window_start_hour if campaign else None,
            kind=ActionFieldKind.decimal,
            help_text="Whole hour from 0 to 23.",
        ),
        _field(
            "send_window_end_hour",
            "Send window end hour",
            campaign.send_window_end_hour if campaign else None,
            kind=ActionFieldKind.decimal,
            help_text="Whole hour from 0 to 23.",
        ),
        _field(
            "send_window_timezone",
            "Send window time zone",
            campaign.send_window_timezone if campaign else None,
            help_text="For example, Africa/Lagos.",
        ),
        _field(
            "service_team_id",
            "Service team ID",
            campaign.service_team_id if campaign else None,
        ),
        _field(
            "connector_config_id",
            "Connector ID",
            campaign.connector_config_id if campaign else None,
        ),
    ]
    if campaign is None or campaign.channel == "whatsapp":
        fields += [
            _field(
                "whatsapp_template_name",
                "WhatsApp template name",
                campaign.whatsapp_template_name if campaign else None,
            ),
            _field(
                "whatsapp_template_language",
                "WhatsApp template language",
                campaign.whatsapp_template_language if campaign else "en",
            ),
            _field(
                "whatsapp_template_components",
                "WhatsApp template fields",
                campaign.whatsapp_template_components if campaign else None,
                kind=ActionFieldKind.textarea,
                help_text="Optional JSON object.",
            ),
        ]
    return _form(
        "campaign-edit",
        "Campaign settings" if campaign else "New campaign",
        "Save the message and audience settings before reviewing a send.",
        f"{BASE}/{campaign.id}/edit" if campaign else f"{BASE}/new",
        "Save changes" if campaign else "Create draft",
        tuple(fields),
    )


def _sender_options(db: Session) -> tuple[ActionOption, ...]:
    return tuple(
        ActionOption(str(row.id), row.name)
        for row in campaigns.list_senders(db=db, is_active=True, limit=200, offset=0)
    )


@router.get("", response_class=HTMLResponse)
def index(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    status: CampaignStatusFilter = None,
    channel: CampaignChannelFilter = None,
    page: PageNumber = 1,
) -> Response:
    rows = campaigns.list_campaigns(
        db=db,
        status=status,
        channel=channel,
        limit=PAGE_SIZE + 1,
        offset=(page - 1) * PAGE_SIZE,
    )
    return _render(
        request,
        db,
        view="campaigns",
        rows=rows[:PAGE_SIZE],
        selected_status=status,
        selected_channel=channel,
        pager=_pager(BASE, page, len(rows), status=status or "", channel=channel or ""),
    )


@router.get("/reach", response_class=HTMLResponse)
def reach(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    channel: CampaignChannel = CampaignChannel.email,
) -> Response:
    return _render(
        request,
        db,
        view="reach",
        reach=campaigns.read_campaign_reach(db=db, channel=channel),
    )


@router.get("/new", response_class=HTMLResponse)
def new_campaign(request: Request, db: Annotated[Session, Depends(get_db)]) -> Response:
    return _render(
        request,
        db,
        view="new",
        editor=_campaign_form(None, senders=_sender_options(db)),
    )


def _sender_form(
    *, sender_id: UUID | None, row: CampaignSender | None = None
) -> ActionForm:
    return _form(
        "sender-edit",
        "Edit sender" if sender_id else "Add sender",
        "Select a sender key registered for outbound delivery.",
        f"{BASE}/senders/{sender_id}" if sender_id else f"{BASE}/senders",
        "Save sender",
        (
            _field("name", "Name", row.name if row else None, required=True),
            _field(
                "sender_key",
                "Sender key",
                row.sender_key if row else None,
                required=True,
            ),
            _field(
                "is_active",
                "Availability",
                "true" if row is None or row.is_active else "false",
                kind=ActionFieldKind.select,
                options=(
                    ActionOption("true", "Active"),
                    ActionOption("false", "Inactive"),
                ),
            ),
        ),
    )


@router.get("/senders", response_class=HTMLResponse)
def senders(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    page: PageNumber = 1,
    is_active: SenderActiveFilter = None,
    edit: UUID | None = None,
) -> Response:
    rows = campaigns.list_senders(
        db=db, is_active=is_active, limit=PAGE_SIZE + 1, offset=(page - 1) * PAGE_SIZE
    )
    row = next((item for item in rows if item.id == edit), None)
    form = _sender_form(sender_id=row.id if row else None, row=row)
    value = "" if is_active is None else str(is_active).lower()
    return _render(
        request,
        db,
        view="senders",
        rows=rows[:PAGE_SIZE],
        editor=form,
        page=page,
        selected_active=value,
        pager=_pager(f"{BASE}/senders", page, len(rows), is_active=value),
    )


def _suppression_form(
    *, channel: NotificationChannel | None = None, request_key: str | None = None
) -> ActionForm:
    return _form(
        "suppress-address",
        "Add marketing suppression",
        "Prevent marketing messages to this address on the selected channel.",
        f"{BASE}/suppressions",
        "Suppress marketing",
        (
            _field(
                "channel",
                "Channel",
                channel or NotificationChannel.email,
                kind=ActionFieldKind.select,
                options=tuple(
                    ActionOption(c.value, c.value.title()) for c in NotificationChannel
                ),
            ),
            _field("address", "Address", required=True),
            _field("subscriber_id", "Subscriber ID"),
            _field("note", "Reason or source", kind=ActionFieldKind.textarea),
        ),
        hidden=(ActionHiddenValue("idempotency_key", request_key or str(uuid4())),),
        confirmation="Confirm this marketing suppression for the specified address and channel.",
    )


@router.get("/suppressions", response_class=HTMLResponse)
def suppressions(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    channel: NotificationChannelFilter = None,
    page: PageNumber = 1,
) -> Response:
    rows = communication_eligibility.list_suppressions(
        db=db,
        channel=channel,
        offset=(page - 1) * PAGE_SIZE,
        limit=PAGE_SIZE + 1,
    )
    editor = _suppression_form(channel=channel)
    return _render(
        request,
        db,
        view="suppressions",
        rows=rows[:PAGE_SIZE],
        removal_keys={row.id: str(uuid4()) for row in rows[:PAGE_SIZE]},
        editor=editor,
        selected_channel=channel,
        pager=_pager(
            f"{BASE}/suppressions",
            page,
            len(rows),
            channel=channel.value if channel else "",
        ),
    )


def _step_form(
    path: str, *, step_id: UUID | None, step: CampaignStep | None = None
) -> ActionForm:
    return _form(
        "campaign-step",
        "Edit step" if step_id else "Add step",
        "Step delays follow the preceding step.",
        f"{path}/steps/{step_id}" if step_id else f"{path}/steps",
        "Save step",
        (
            _field("name", "Name", step.name if step else None),
            _field(
                "step_index",
                "Position (starts at zero)",
                step.step_index if step else None,
                kind=ActionFieldKind.decimal,
            ),
            _field("subject", "Subject", step.subject if step else None),
            _field(
                "body_text",
                "Message",
                step.body_text if step else None,
                kind=ActionFieldKind.textarea,
            ),
            _field(
                "body_html",
                "HTML message",
                step.body_html if step else None,
                kind=ActionFieldKind.textarea,
            ),
            _field(
                "delay_days",
                "Delay in days",
                step.delay_days if step else 0,
                kind=ActionFieldKind.decimal,
                required=True,
            ),
            _field(
                "delay_hours",
                "Additional hours",
                step.delay_hours if step else 0,
                kind=ActionFieldKind.decimal,
                required=True,
            ),
            _field(
                "is_active",
                "Availability",
                "true" if step is None or step.is_active else "false",
                kind=ActionFieldKind.select,
                options=(
                    ActionOption("true", "Active"),
                    ActionOption("false", "Inactive"),
                ),
            ),
        ),
    )


class _JourneySubmission(BaseModel):
    code: str
    name: str
    trigger: str
    channel: str
    expected_revision: int = Field(ge=0)
    command_id: UUID
    step_count: int = Field(ge=1, le=10)


class _JourneyPreviewSubmission(BaseModel):
    code: str
    revision: int = Field(ge=1)
    subject_id: UUID


def _journey_values(definition: JourneyDefinition | None = None) -> dict[str, str]:
    from app.services import campaign_journey_bindings as journey_bindings

    values = {
        "code": "",
        "name": "",
        "trigger": journey_bindings.TRIGGERS[0].key,
        "channel": journey_bindings.TRIGGERS[0].channels[0],
        "expected_revision": "0",
        "command_id": str(uuid4()),
        "step_count": "1",
        "exits": "",
    }
    if definition is not None:
        values.update(
            code=definition.code,
            name=definition.name,
            trigger=definition.trigger,
            channel=definition.channel,
            exits=",".join(definition.exits),
            step_count=str(len(definition.steps)),
        )
    for index in range(10):
        step = (
            definition.steps[index]
            if definition and index < len(definition.steps)
            else None
        )
        values[f"step_{index}_template_slug"] = step.template_slug if step else ""
        values[f"step_{index}_delay_seconds"] = str(step.delay_seconds) if step else "0"
        values[f"step_{index}_advance_on"] = step.advance_on if step else "delivered"
    return values


def _journey_page(
    request: Request,
    db: Session,
    *,
    values: dict[str, str],
    error: str | None = None,
    status: int = 200,
    preview_status: str | None = None,
) -> Response:
    from app.services import campaign_journey_bindings as journey_bindings
    from app.services import campaign_journey_drafts as journey_drafts
    from app.web.admin.sales import _ctx

    return templates.TemplateResponse(
        request,
        "admin/sales/campaign_journeys.html",
        {
            **_ctx(request, db, "sales-campaigns"),
            "base": BASE,
            "values": values,
            "drafts": journey_drafts.list_drafts(db=db),
            "presets": journey_bindings.PRESETS,
            "triggers": journey_bindings.TRIGGERS,
            "error": error,
            "journey_channels": sorted(
                {
                    channel
                    for trigger in journey_bindings.TRIGGERS
                    for channel in trigger.channels
                }
            ),
            "journey_exits": sorted(
                {
                    exit_key
                    for trigger in journey_bindings.TRIGGERS
                    for exit_key in trigger.exits
                }
            ),
            "journey_outcomes": sorted(
                {
                    outcome
                    for trigger in journey_bindings.TRIGGERS
                    for outcome in trigger.outcomes
                }
            ),
            "trigger_choices": {
                trigger.key: {
                    "channels": trigger.channels,
                    "exits": trigger.exits,
                    "required_exits": trigger.required_exits,
                    "max_steps": trigger.max_steps,
                    "outcomes": trigger.outcomes,
                }
                for trigger in journey_bindings.TRIGGERS
            },
            "preview_status": preview_status,
        },
        status_code=status,
    )


@router.get("/journeys", response_class=HTMLResponse)
def journeys(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    code: str | None = None,
    preset: str | None = None,
) -> Response:
    from app.services import campaign_journey_bindings as journey_bindings
    from app.services import campaign_journey_drafts as journey_drafts

    values = _journey_values()
    if code:
        draft = journey_drafts.get_draft(db=db, code=code)
        if draft is None:
            raise HTTPException(404, "Journey draft not found.")
        values = _journey_values(draft.definition)
        values["expected_revision"] = str(draft.revision)
    elif preset:
        definition = next(
            (item for item in journey_bindings.PRESETS if item.code == preset), None
        )
        if definition is None:
            raise HTTPException(404, "Journey preset not found.")
        values = _journey_values(definition)
        values["code"] = ""
    return _journey_page(request, db, values=values)


@router.post("/journeys")
def save_journey(
    request: Request,
    form: Annotated[FormData, Depends(_submitted)],
    actor: Annotated[AuditActor, Depends(require_staff_audit_actor)],
) -> Response:
    from app.services import campaign_journey_drafts as journey_drafts
    from app.services.campaign_journey import JourneyDefinition, JourneyStep

    values = _journey_values()
    values.update(
        {
            key: value
            for key, value in form.items()
            if key in values and isinstance(value, str)
        }
    )
    values["exits"] = ",".join(
        value for value in form.getlist("exits") if isinstance(value, str)
    )
    try:
        submitted = _payload(_JourneySubmission, form)
        definition = JourneyDefinition(
            code=submitted.code,
            name=submitted.name,
            trigger=submitted.trigger,
            channel=submitted.channel,
            exits=tuple(filter(None, values.get("exits", "").split(","))),
            steps=tuple(
                JourneyStep.model_validate(
                    {
                        "template_slug": values.get(f"step_{index}_template_slug", ""),
                        "delay_seconds": int(
                            values.get(f"step_{index}_delay_seconds", "0")
                        ),
                        "advance_on": values.get(
                            f"step_{index}_advance_on", "delivered"
                        ),
                    }
                )
                for index in range(submitted.step_count)
            ),
        )
        with db_session_adapter.owner_command_session() as db:
            result = journey_drafts.save_draft(
                db=db,
                command=journey_drafts.SaveJourneyDraft(
                    definition=definition,
                    expected_revision=submitted.expected_revision,
                    actor=actor,
                    command_id=submitted.command_id,
                ),
            )
    except (ValueError, DomainError) as exc:
        error = "Check the journey configuration, step values, and registered trigger restrictions."
        if isinstance(exc, DomainError):
            error = exc.message
        elif isinstance(exc, ValidationError):
            first = exc.errors(include_input=False)[0]
            field = " ".join(str(item).replace("_", " ") for item in first["loc"])
            error = f"{field.capitalize()} {first['msg']}".strip()
        with db_session_adapter.read_session() as db:
            return _journey_page(request, db, values=values, error=error, status=422)
    return RedirectResponse(
        f"{BASE}/journeys?{urlencode({'code': result.definition.code, 'notice': 'Journey revision saved.'})}",
        status_code=303,
    )


@router.post("/journeys/preview")
def preview_journey(
    request: Request,
    form: Annotated[FormData, Depends(_submitted)],
    actor: Annotated[AuditActor, Depends(require_staff_audit_actor)],
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    from app.services import campaign_journey_bindings as journey_bindings
    from app.services import campaign_journey_drafts as journey_drafts
    from app.services.campaign_journey import BlockReason

    try:
        submitted = _payload(_JourneyPreviewSubmission, form)
    except ValidationError:
        return _journey_page(
            request,
            db,
            values=_journey_values(),
            error="Choose a saved revision and enter a valid subject UUID.",
            status=422,
        )
    draft = journey_drafts.get_draft(
        db=db, code=submitted.code, revision=submitted.revision
    )
    if draft is None:
        raise HTTPException(404, "Journey revision not found.")
    result = journey_bindings.preview_journey(
        db=db,
        definition=draft.definition,
        campaign_id=draft.id,
        revision=draft.revision,
        subject_id=submitted.subject_id,
    )
    values = _journey_values(draft.definition)
    values["expected_revision"] = str(draft.revision)
    return _journey_page(
        request,
        db,
        values=values,
        preview_status=(
            f"Blocked — {result.value.replace('_', ' ')}"
            if isinstance(result, BlockReason)
            else "Eligible for this preview. The event is simulated and templates are unverified. No messages sent."
        ),
    )


@router.get("/{campaign_id}", response_class=HTMLResponse)
def detail(
    request: Request,
    campaign_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    actor: Annotated[AuditActor, Depends(require_staff_audit_actor)],
    section: CampaignSection = "overview",
    page: PageNumber = 1,
    recipient_status: RecipientStatusFilter = None,
    edit: UUID | None = None,
    review: Literal["send", "schedule"] | None = None,
    batch_size: Annotated[int, Query(ge=1, le=1000)] = 100,
    scheduled_at: AwareDatetime | None = None,
) -> Response:
    try:
        campaign = campaigns.read_campaign_detail(db=db, campaign_id=campaign_id)
    except campaigns.CampaignDetailNotFound as exc:
        raise HTTPException(404, detail=exc.message) from exc
    path = f"{BASE}/{campaign_id}"
    access = campaigns.staff_campaign_actions(campaign)
    rows: list[object] = []
    editor: ActionForm | None = None
    panel = None
    preview = None
    pager = {}
    if section == "recipients":
        rows = list(
            campaigns.list_campaign_recipients(
                db=db,
                campaign_id=campaign_id,
                status=recipient_status,
                limit=PAGE_SIZE + 1,
                offset=(page - 1) * PAGE_SIZE,
            )
        )
        pager = _pager(
            path,
            page,
            len(rows),
            section=section,
            recipient_status=recipient_status or "",
        )
    elif section == "steps":
        steps = campaigns.list_campaign_steps(db=db, campaign_id=campaign_id)
        rows = list(steps)
        step = next((item for item in steps if item.id == edit), None)
        if access.edit_steps:
            editor = _step_form(path, step_id=step.id if step else None, step=step)
    elif review:
        if review == "schedule" and scheduled_at is None:
            raise HTTPException(
                422, detail="Choose a schedule time with its UTC offset."
            )
        if review == "send":
            preview = campaigns.preview_campaign_send(
                db=db, campaign_id=campaign_id, batch_size=batch_size, actor=actor
            )
            parameter = ActionHiddenValue("batch_size", str(batch_size))
        else:
            assert scheduled_at is not None
            preview = campaigns.preview_campaign_schedule(
                db=db, campaign_id=campaign_id, scheduled_at=scheduled_at, actor=actor
            )
            parameter = ActionHiddenValue("scheduled_at", scheduled_at.isoformat())
        panel = readiness_panel(preview.readiness)
        if preview.confirmation_token:
            skip_batch = review == "send" and preview.eligible == 0
            editor = _form(
                preview.readiness.action_key,
                "Confirm send" if review == "send" else "Confirm schedule",
                "Review the recipient impact above before confirming.",
                f"{path}/{review}",
                ("Skip excluded batch" if skip_batch else "Queue send")
                if review == "send"
                else "Schedule campaign",
                hidden=(
                    parameter,
                    ActionHiddenValue("confirmation_token", preview.confirmation_token),
                ),
            ).gated_by(preview.readiness)
    elif access.edit:
        editor = _campaign_form(campaign, senders=_sender_options(db))
    return _render(
        request,
        db,
        view="detail",
        campaign=campaign,
        path=path,
        access=access,
        section=section,
        rows=rows[:PAGE_SIZE] if section == "recipients" else rows,
        editor=editor,
        panel=panel,
        preview=preview,
        review=review,
        pager=pager,
        recipient_status=recipient_status,
        scheduled_at=scheduled_at,
    )


class _BatchSend(BaseModel):
    batch_size: int = Field(100, ge=1, le=1000)
    confirmation_token: str | None = Field(default=None, pattern=r"^[0-9a-f]{64,80}$")


class _Schedule(BaseModel):
    scheduled_at: AwareDatetime
    confirmation_token: str | None = Field(default=None, pattern=r"^[0-9a-f]{64,80}$")


class _Audience(BaseModel):
    limit: int | None = Field(None, ge=1, le=10_000)


class _SuppressionKey(BaseModel):
    channel: NotificationChannel
    suppression_id: UUID
    review_version: int = Field(ge=0)
    address: str = Field(min_length=1, max_length=320)


def _apply(
    request: Request,
    target: str,
    action: Callable[[Session], tuple[str, str]],
    *,
    review_again: str | None = None,
    submitted: FormData | None = None,
    error_form: Callable[[Session], ActionForm] | None = None,
) -> Response:
    try:
        with db_session_adapter.owner_command_session() as db:
            destination, message = action(db)
    except (DomainError, ValidationError, HTTPException, IntegrityError) as exc:
        if isinstance(exc, ValidationError):
            error = "Check the form values and try again."
            code = 422
        elif isinstance(exc, HTTPException):
            error = str(exc.detail)
            code = exc.status_code
        elif isinstance(exc, IntegrityError):
            error = "The values conflict with an existing record. Review the current list and try again."
            code = 409
        else:
            error = exc.message
            code = campaign_error_status(exc)
        with db_session_adapter.read_session() as db:
            editor = None
            if (
                code in {400, 409, 422}
                and submitted is not None
                and error_form is not None
            ):
                candidate = error_form(db)
                field_errors = (
                    {
                        str(item["loc"][0]): item["msg"]
                        for item in exc.errors(include_input=False)
                        if item["loc"]
                    }
                    if isinstance(exc, ValidationError)
                    else {}
                )
                submission = ActionFormSubmission.from_mapping(
                    candidate.key,
                    {
                        key: value
                        for key, value in submitted.items()
                        if isinstance(value, str)
                    },
                    field_errors=field_errors,
                )
                editor = candidate.bind(
                    submission.restrict({field.key for field in candidate.fields})
                )
            return _render(
                request,
                db,
                view="error",
                editor=editor,
                target=target,
                error=error,
                response_status=code,
                review_again=(
                    review_again
                    if isinstance(exc, DomainError)
                    and exc.code == "campaign_preview_changed"
                    else None
                ),
            )
    separator = "&" if "?" in destination else "?"
    return RedirectResponse(
        f"{destination}{separator}{urlencode({'notice': message})}", status_code=303
    )


def _settings_payload(model: type[ModelT], submitted: FormData) -> ModelT:
    values = dict(submitted)
    if values.get("campaign_sender_id") == "default":
        values["campaign_sender_id"] = ""
    return _payload(model, FormData(values))


@router.post("/new")
def create_campaign(
    request: Request,
    form: Annotated[FormData, Depends(_submitted)],
    actor: Annotated[AuditActor, Depends(require_staff_audit_actor)],
) -> Response:
    def create(db: Session) -> tuple[str, str]:
        payload = _settings_payload(CampaignCreate, form)
        result = campaigns.create_campaign_committed(
            db=db,
            payload=payload,
            created_by_system_user_id=actor.actor_id,
            require_review=True,
            audit_actor=actor,
        )
        return f"{BASE}/{result.id}", "Campaign draft created."

    return _apply(
        request,
        f"{BASE}/new",
        create,
        submitted=form,
        error_form=lambda db: _campaign_form(None, senders=_sender_options(db)),
    )


@router.post("/senders")
@router.post("/senders/{sender_id}")
def save_sender(
    request: Request,
    actor: Annotated[AuditActor, Depends(require_staff_audit_actor)],
    form: Annotated[FormData, Depends(_submitted)],
    sender_id: UUID | None = None,
) -> Response:
    def save(db: Session) -> tuple[str, str]:
        if sender_id is None:
            campaigns.create_sender_committed(
                db=db, payload=_payload(CampaignSenderCreate, form), audit_actor=actor
            )
        else:
            campaigns.update_sender_committed(
                db=db,
                sender_id=sender_id,
                payload=_payload(CampaignSenderUpdate, form),
                audit_actor=actor,
            )
        return f"{BASE}/senders", "Sender saved."

    return _apply(
        request,
        f"{BASE}/senders",
        save,
        submitted=form,
        error_form=lambda _db: _sender_form(sender_id=sender_id),
    )


@router.post("/suppressions")
@router.post("/suppressions/remove")
def save_suppression(
    request: Request,
    form: Annotated[FormData, Depends(_submitted)],
    actor: Annotated[AuditActor, Depends(require_staff_audit_actor)],
) -> Response:
    request_key = form.get("idempotency_key")
    idempotency_key = request_key if isinstance(request_key, str) else None

    def save(db: Session) -> tuple[str, str]:
        if request.url.path.endswith("/remove"):
            key = _payload(_SuppressionKey, form)
            outcome = communication_eligibility.remove_marketing_suppression_committed(
                db=db,
                channel=key.channel,
                address=key.address,
                review=communication_eligibility.MarketingSuppressionReview(
                    suppression_id=key.suppression_id, version=key.review_version
                ),
                audit_actor=actor,
                idempotency_key=idempotency_key,
            )
            removal = communication_eligibility.MarketingSuppressionRemoval
            messages = {
                removal.REMOVED: "Marketing suppression removed.",
                removal.ABSENT: "Marketing suppression was already absent.",
                removal.PROTECTED: "A broader suppression still protects this address.",
            }
            return f"{BASE}/suppressions", messages[outcome]
        if form.get("confirmed") != "yes":
            raise HTTPException(422, detail="Confirm the suppression first.")
        payload = _payload(SuppressionCreate, form)
        communication_eligibility.suppress_committed(
            db=db,
            channel=payload.channel,
            address=payload.address,
            scope=SuppressionScope.marketing,
            reason=SuppressionReason.manual,
            subscriber_id=payload.subscriber_id,
            note=payload.note,
            audit_actor=actor,
            idempotency_key=idempotency_key,
        )
        return f"{BASE}/suppressions", "Marketing suppression recorded."

    return _apply(
        request,
        f"{BASE}/suppressions",
        save,
        submitted=form,
        error_form=(
            None
            if request.url.path.endswith("/remove")
            else lambda _db: _suppression_form(request_key=idempotency_key)
        ),
    )


@router.post("/{campaign_id}/steps")
@router.post("/{campaign_id}/steps/{step_id}")
@router.post("/{campaign_id}/steps/{step_id}/delete")
def save_step(
    request: Request,
    actor: Annotated[AuditActor, Depends(require_staff_audit_actor)],
    campaign_id: UUID,
    form: Annotated[FormData, Depends(_submitted)],
    step_id: UUID | None = None,
) -> Response:
    target = f"{BASE}/{campaign_id}?section=steps"

    def save(db: Session) -> tuple[str, str]:
        if step_id is None:
            campaigns.create_campaign_step_committed(
                db=db,
                campaign_id=campaign_id,
                payload=_payload(CampaignStepCreate, form),
                require_review=True,
                audit_actor=actor,
            )
        elif request.url.path.endswith("/delete"):
            campaigns.delete_campaign_step_committed(
                db=db,
                campaign_id=campaign_id,
                step_id=step_id,
                require_review=True,
                audit_actor=actor,
            )
            return target, "Step deleted."
        else:
            campaigns.update_campaign_step_committed(
                db=db,
                campaign_id=campaign_id,
                step_id=step_id,
                payload=_payload(CampaignStepUpdate, form),
                require_review=True,
                audit_actor=actor,
            )
        return target, "Step saved."

    return _apply(
        request,
        target,
        save,
        submitted=form,
        error_form=(
            None
            if request.url.path.endswith("/delete")
            else lambda _db: _step_form(f"{BASE}/{campaign_id}", step_id=step_id)
        ),
    )


@router.post("/{campaign_id}/{action}")
def campaign_action(
    request: Request,
    actor: Annotated[AuditActor, Depends(require_staff_audit_actor)],
    campaign_id: UUID,
    form: Annotated[FormData, Depends(_submitted)],
    action: Literal["edit", "audience", "send", "schedule", "pause", "cancel"],
) -> Response:
    target = f"{BASE}/{campaign_id}"

    def execute(db: Session) -> tuple[str, str]:
        if action == "audience":
            result = campaigns.build_recipient_list_committed(
                db=db,
                campaign_id=campaign_id,
                limit=_payload(_Audience, form).limit,
                require_review=True,
                audit_actor=actor,
            )
            return (
                f"{target}?section=recipients",
                f"Audience updated. {result.created} recipient records added.",
            )
        if action == "send":
            send = _payload(_BatchSend, form)
            send_result = campaigns.send_campaign_batch_committed(
                db=db,
                command=campaigns.SendCampaignCommand(
                    campaign_id=campaign_id,
                    batch_size=send.batch_size,
                    confirmation_token=send.confirmation_token,
                    audit_actor=actor,
                    idempotency_key=send.confirmation_token,
                ),
            )
            excluded = send_result.skipped + send_result.suppressed
            if send_result.queued == 0 and excluded:
                return (
                    target,
                    f"{excluded} excluded recipients processed. No messages queued.",
                )
            return target, f"{send_result.queued} messages queued."
        if action == "schedule":
            schedule = _payload(_Schedule, form)
            payload = CampaignUpdate(
                status="scheduled", scheduled_at=schedule.scheduled_at
            )
            campaigns.schedule_campaign_committed(
                db=db,
                command=campaigns.ScheduleCampaignCommand(
                    campaign_id=campaign_id,
                    payload=payload,
                    confirmation_token=schedule.confirmation_token,
                    audit_actor=actor,
                    idempotency_key=schedule.confirmation_token,
                ),
            )
            return target, "Campaign scheduled."
        if action == "edit":
            payload = _settings_payload(CampaignUpdate, form)
        else:
            payload = CampaignUpdate(
                status="paused" if action == "pause" else "canceled"
            )
        campaigns.update_campaign_committed(
            db=db,
            campaign_id=campaign_id,
            payload=payload,
            require_review=True,
            audit_actor=actor,
        )
        return target, {
            "edit": "Campaign saved.",
            "schedule": "Campaign scheduled.",
            "pause": "Campaign paused.",
            "cancel": "Campaign canceled.",
        }[action]

    review_again = None
    if action in {"send", "schedule"}:
        field = "batch_size" if action == "send" else "scheduled_at"
        value = form.get(field)
        if isinstance(value, str):
            review_again = f"{target}?{urlencode({'review': action, field: value})}"
    return _apply(
        request,
        target,
        execute,
        review_again=review_again,
        submitted=form,
        error_form=(
            lambda db: _campaign_form(
                campaigns.read_campaign_detail(db=db, campaign_id=campaign_id),
                senders=_sender_options(db),
            )
        )
        if action == "edit"
        else None,
    )
