from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import require_staff_audit_actor
from app.db import get_db
from app.models.notification import (
    NotificationChannel,
    SuppressionReason,
    SuppressionScope,
)
from app.schemas.action_readiness import ActionReadinessRead
from app.schemas.campaigns import (
    CampaignAudienceBuildRead,
    CampaignCreate,
    CampaignDetailRead,
    CampaignImpactPreviewRead,
    CampaignRead,
    CampaignRecipientRead,
    CampaignSenderCreate,
    CampaignSenderRead,
    CampaignSenderUpdate,
    CampaignSendRead,
    CampaignStepCreate,
    CampaignStepRead,
    CampaignStepUpdate,
    CampaignUnsubscribeRead,
    CampaignUpdate,
    SuppressionCreate,
)
from app.schemas.common import ListResponse
from app.schemas.notification import CommunicationSuppressionRead
from app.services import comms_campaigns, communication_eligibility
from app.services.audit_adapter import AuditActor
from app.services.db_session_adapter import db_session_adapter
from app.services.domain_errors import DomainError
from app.services.response import list_response

router = APIRouter(prefix="/campaigns", tags=["campaigns"])
# Unsubscribe must work from an email client with no session. Mounted without
# auth in app.main (dependency mode "none").
public_router = APIRouter(prefix="/campaigns/public", tags=["campaigns"])


def campaign_error_status(error: DomainError) -> int:
    if error.code == "communications.campaigns.staff_identity_required":
        return status.HTTP_403_FORBIDDEN
    if isinstance(error, comms_campaigns.CampaignReferenceNotFound):
        return status.HTTP_404_NOT_FOUND
    if isinstance(error, comms_campaigns.CampaignValidationError):
        return status.HTTP_400_BAD_REQUEST
    if error.code == "campaign_create_requires_draft":
        return status.HTTP_422_UNPROCESSABLE_ENTITY
    return status.HTTP_409_CONFLICT


def _step_read(step) -> CampaignStepRead:
    return CampaignStepRead(
        id=step.id,
        campaign_id=step.campaign_id,
        step_index=step.step_index,
        name=step.name,
        subject=step.subject,
        body_html=step.body_html,
        body_text=step.body_text,
        delay_days=step.delay_days,
        delay_hours=step.delay_hours,
        is_active=step.is_active,
        created_at=step.created_at,
        updated_at=step.updated_at,
    )


def _sender_read(sender) -> CampaignSenderRead:
    return CampaignSenderRead(
        id=sender.id,
        name=sender.name,
        sender_key=sender.sender_key,
        is_active=sender.is_active,
        metadata=sender.metadata_,
        created_at=sender.created_at,
        updated_at=sender.updated_at,
    )


@router.post("", response_model=CampaignRead, status_code=status.HTTP_201_CREATED)
def create_campaign(
    payload: CampaignCreate,
    db: Session = Depends(get_db),
    actor: AuditActor = Depends(require_staff_audit_actor),
):
    try:
        campaign = comms_campaigns.create_campaign_committed(
            db=db,
            payload=payload,
            created_by_system_user_id=actor.actor_id,
            require_review=True,
            audit_actor=actor,
        )
    except DomainError as exc:
        raise HTTPException(
            status_code=campaign_error_status(exc), detail=exc.message
        ) from exc
    return comms_campaigns.campaign_read(campaign)


@router.get("", response_model=ListResponse[CampaignRead])
def list_campaigns(
    status: str | None = None,
    channel: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    items = [
        comms_campaigns.campaign_read(campaign)
        for campaign in comms_campaigns.list_campaigns(
            db,
            status=status,
            channel=channel,
            limit=limit,
            offset=offset,
        )
    ]
    return list_response(items, limit, offset)


@router.patch("/{campaign_id}", response_model=CampaignRead)
def update_campaign(
    campaign_id: UUID,
    payload: CampaignUpdate,
    db: Session = Depends(get_db),
    confirmation_token: str | None = Query(default=None, pattern=r"^[0-9a-f]{64,80}$"),
    idempotency_key: str | None = Header(default=None, min_length=1, max_length=120),
    actor: AuditActor = Depends(require_staff_audit_actor),
):
    try:
        if payload.status == "scheduled":
            with db_session_adapter.owner_command_session() as command_db:
                return comms_campaigns.schedule_campaign_committed(
                    db=command_db,
                    command=comms_campaigns.ScheduleCampaignCommand(
                        campaign_id=campaign_id,
                        payload=payload,
                        confirmation_token=confirmation_token,
                        audit_actor=actor,
                        idempotency_key=idempotency_key,
                    ),
                )
        campaign = comms_campaigns.update_campaign_committed(
            db=db,
            campaign_id=campaign_id,
            payload=payload,
            confirmation_token=confirmation_token,
            require_review=True,
            audit_actor=actor,
        )
    except DomainError as exc:
        raise HTTPException(
            status_code=campaign_error_status(exc), detail=exc.message
        ) from exc
    return comms_campaigns.campaign_read(campaign)


@router.post("/{campaign_id}/audience", response_model=CampaignAudienceBuildRead)
def build_campaign_audience(
    campaign_id: UUID,
    limit: int | None = Query(default=None, ge=1, le=10000),
    db: Session = Depends(get_db),
    actor: AuditActor = Depends(require_staff_audit_actor),
):
    try:
        result = comms_campaigns.build_recipient_list_committed(
            db=db,
            campaign_id=campaign_id,
            limit=limit,
            require_review=True,
            audit_actor=actor,
        )
    except DomainError as exc:
        raise HTTPException(
            status_code=campaign_error_status(exc), detail=exc.message
        ) from exc
    return CampaignAudienceBuildRead(**result.__dict__)


@router.post("/{campaign_id}/send", response_model=CampaignSendRead)
def send_campaign_batch(
    campaign_id: UUID,
    batch_size: int = Query(default=100, ge=1, le=1000),
    confirmation_token: str | None = Query(default=None, pattern=r"^[0-9a-f]{64,80}$"),
    idempotency_key: str | None = Header(default=None, min_length=1, max_length=120),
    actor: AuditActor = Depends(require_staff_audit_actor),
):
    try:
        with db_session_adapter.owner_command_session() as db:
            result = comms_campaigns.send_campaign_batch_committed(
                db=db,
                command=comms_campaigns.SendCampaignCommand(
                    campaign_id=campaign_id,
                    batch_size=batch_size,
                    confirmation_token=confirmation_token,
                    audit_actor=actor,
                    idempotency_key=idempotency_key,
                ),
            )
    except DomainError as exc:
        raise HTTPException(
            status_code=campaign_error_status(exc), detail=exc.message
        ) from exc
    return CampaignSendRead(**result.__dict__)


def _impact_read(
    preview: comms_campaigns.CampaignImpactPreview,
) -> CampaignImpactPreviewRead:
    return CampaignImpactPreviewRead(
        readiness=ActionReadinessRead.from_projection(
            preview.readiness, include_staff_detail=True
        ),
        selected=preview.selected,
        eligible=preview.eligible,
        skipped=preview.skipped,
        confirmation_token=preview.confirmation_token,
        additional_pending=preview.additional_pending,
    )


@router.get("/{campaign_id}/send/preview", response_model=CampaignImpactPreviewRead)
def preview_campaign_send(
    campaign_id: UUID,
    batch_size: int = Query(default=100, ge=1, le=1000),
    db: Session = Depends(get_db),
    actor: AuditActor = Depends(require_staff_audit_actor),
) -> CampaignImpactPreviewRead:
    try:
        return _impact_read(
            comms_campaigns.preview_campaign_send(
                db=db, campaign_id=campaign_id, batch_size=batch_size, actor=actor
            )
        )
    except comms_campaigns.CampaignReferenceNotFound as exc:
        raise HTTPException(
            status_code=campaign_error_status(exc), detail=exc.message
        ) from exc


@router.get("/{campaign_id}/schedule/preview", response_model=CampaignImpactPreviewRead)
def preview_campaign_schedule(
    campaign_id: UUID,
    scheduled_at: datetime,
    db: Session = Depends(get_db),
    actor: AuditActor = Depends(require_staff_audit_actor),
) -> CampaignImpactPreviewRead:
    try:
        return _impact_read(
            comms_campaigns.preview_campaign_schedule(
                db=db, campaign_id=campaign_id, scheduled_at=scheduled_at, actor=actor
            )
        )
    except comms_campaigns.CampaignReferenceNotFound as exc:
        raise HTTPException(
            status_code=campaign_error_status(exc), detail=exc.message
        ) from exc


@router.get(
    "/{campaign_id}/recipients", response_model=ListResponse[CampaignRecipientRead]
)
def list_campaign_recipients(
    campaign_id: UUID,
    status: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    rows = comms_campaigns.list_campaign_recipients(
        db,
        campaign_id,
        status=status,
        limit=limit,
        offset=offset,
    )
    items = [
        CampaignRecipientRead(
            id=row.id,
            campaign_id=row.campaign_id,
            subscriber_id=row.subscriber_id,
            step_id=row.step_id,
            address=row.address,
            email=row.email,
            status=row.status,
            conversation_id=row.conversation_id,
            message_id=row.message_id,
            sent_at=row.sent_at,
            delivered_at=row.delivered_at,
            suppressed_at=row.suppressed_at,
            attempt_count=row.attempt_count,
            last_attempt_at=row.last_attempt_at,
            failed_reason=row.failed_reason,
            metadata=row.metadata_,
            created_at=row.created_at,
        )
        for row in rows
    ]
    return list_response(items, limit, offset)


# --- Steps ------------------------------------------------------------------


@router.get("/{campaign_id}/steps", response_model=list[CampaignStepRead])
def list_campaign_steps(
    campaign_id: UUID,
    db: Session = Depends(get_db),
):
    return [
        _step_read(step)
        for step in comms_campaigns.list_campaign_steps(db, campaign_id)
    ]


@router.post(
    "/{campaign_id}/steps",
    response_model=CampaignStepRead,
    status_code=status.HTTP_201_CREATED,
)
def create_campaign_step(
    campaign_id: UUID,
    payload: CampaignStepCreate,
    db: Session = Depends(get_db),
    actor: AuditActor = Depends(require_staff_audit_actor),
):
    try:
        step = comms_campaigns.create_campaign_step_committed(
            db=db,
            campaign_id=campaign_id,
            payload=payload,
            require_review=True,
            audit_actor=actor,
        )
    except DomainError as exc:
        raise HTTPException(
            status_code=campaign_error_status(exc), detail=exc.message
        ) from exc
    return _step_read(step)


@router.patch("/{campaign_id}/steps/{step_id}", response_model=CampaignStepRead)
def update_campaign_step(
    campaign_id: UUID,
    step_id: UUID,
    payload: CampaignStepUpdate,
    db: Session = Depends(get_db),
    actor: AuditActor = Depends(require_staff_audit_actor),
):
    try:
        step = comms_campaigns.update_campaign_step_committed(
            db=db,
            campaign_id=campaign_id,
            step_id=step_id,
            payload=payload,
            require_review=True,
            audit_actor=actor,
        )
    except DomainError as exc:
        raise HTTPException(
            status_code=campaign_error_status(exc), detail=exc.message
        ) from exc
    return _step_read(step)


@router.delete("/{campaign_id}/steps/{step_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_campaign_step(
    campaign_id: UUID,
    step_id: UUID,
    db: Session = Depends(get_db),
    actor: AuditActor = Depends(require_staff_audit_actor),
):
    try:
        comms_campaigns.delete_campaign_step_committed(
            db=db,
            campaign_id=campaign_id,
            step_id=step_id,
            require_review=True,
            audit_actor=actor,
        )
    except DomainError as exc:
        raise HTTPException(
            status_code=campaign_error_status(exc), detail=exc.message
        ) from exc


# --- Sender profiles --------------------------------------------------------


@router.get("/senders", response_model=ListResponse[CampaignSenderRead])
def list_campaign_senders(
    is_active: bool | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    items = [
        _sender_read(sender)
        for sender in comms_campaigns.list_senders(
            db, is_active=is_active, limit=limit, offset=offset
        )
    ]
    return list_response(items, limit, offset)


@router.post(
    "/senders", response_model=CampaignSenderRead, status_code=status.HTTP_201_CREATED
)
def create_campaign_sender(
    payload: CampaignSenderCreate,
    db: Session = Depends(get_db),
    actor: AuditActor = Depends(require_staff_audit_actor),
):
    return _sender_read(
        comms_campaigns.create_sender_committed(
            db=db, payload=payload, audit_actor=actor
        )
    )


@router.patch("/senders/{sender_id}", response_model=CampaignSenderRead)
def update_campaign_sender(
    sender_id: UUID,
    payload: CampaignSenderUpdate,
    db: Session = Depends(get_db),
    actor: AuditActor = Depends(require_staff_audit_actor),
):
    try:
        return _sender_read(
            comms_campaigns.update_sender_committed(
                db=db, sender_id=sender_id, payload=payload, audit_actor=actor
            )
        )
    except comms_campaigns.CampaignReferenceNotFound as exc:
        raise HTTPException(
            status_code=campaign_error_status(exc), detail=exc.message
        ) from exc


# --- Suppression ------------------------------------------------------------


@router.get("/suppressions", response_model=ListResponse[CommunicationSuppressionRead])
def list_campaign_suppressions(
    channel: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    items = communication_eligibility.list_suppressions(
        db, channel=channel, limit=limit, offset=offset
    )
    return list_response(items, limit, offset)


@router.post(
    "/suppressions",
    response_model=CommunicationSuppressionRead,
    status_code=status.HTTP_201_CREATED,
)
def create_campaign_suppression(
    payload: SuppressionCreate,
    idempotency_key: str | None = Header(default=None, min_length=1, max_length=120),
    actor: AuditActor = Depends(require_staff_audit_actor),
) -> CommunicationSuppressionRead:
    # Scope is pinned to `marketing`. An operator suppressing someone from the
    # campaign screen is recording a marketing refusal -- it is not authority to
    # stop sending that customer their invoice. `all` is for hard bounces and
    # erasure requests, and this is not the endpoint that sets it.
    try:
        with db_session_adapter.owner_command_session() as db:
            return communication_eligibility.suppress_committed(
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
    except communication_eligibility.InvalidSuppressionAddress as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except DomainError as exc:
        raise HTTPException(
            status_code=campaign_error_status(exc), detail=exc.message
        ) from exc


@router.delete(
    "/suppressions", status_code=status.HTTP_204_NO_CONTENT, response_model=None
)
def delete_campaign_suppression(
    channel: NotificationChannel,
    suppression_id: UUID,
    review_version: int = Query(ge=0),
    address: str = Query(min_length=1, max_length=320),
    idempotency_key: str | None = Header(default=None, min_length=1, max_length=120),
    actor: AuditActor = Depends(require_staff_audit_actor),
) -> None:
    try:
        with db_session_adapter.owner_command_session() as db:
            communication_eligibility.remove_marketing_suppression_committed(
                db=db,
                channel=channel,
                address=address,
                review=communication_eligibility.MarketingSuppressionReview(
                    suppression_id=suppression_id, version=review_version
                ),
                audit_actor=actor,
                idempotency_key=idempotency_key,
            )
    except DomainError as exc:
        raise HTTPException(
            status_code=campaign_error_status(exc), detail=exc.message
        ) from exc


@router.get("/{campaign_id}", response_model=CampaignDetailRead)
def read_campaign_detail(
    campaign_id: UUID,
    db: Session = Depends(get_db),
) -> CampaignDetailRead:
    try:
        return comms_campaigns.read_campaign_detail(db=db, campaign_id=campaign_id)
    except comms_campaigns.CampaignDetailNotFound as exc:
        raise HTTPException(status_code=404, detail=exc.message) from exc


def _unsubscribe(token: str, db: Session) -> CampaignUnsubscribeRead:
    try:
        suppression = comms_campaigns.unsubscribe_by_token_committed(db, token)
        return CampaignUnsubscribeRead(
            unsubscribed=True,
            channel=suppression.channel.value,
            address=suppression.address,
        )
    except comms_campaigns.CampaignReferenceNotFound as exc:
        raise HTTPException(
            status_code=campaign_error_status(exc), detail=exc.message
        ) from exc


@public_router.get(
    "/unsubscribe/{token}",
    response_model=CampaignUnsubscribeRead,
    operation_id="campaign_unsubscribe_get",
)
def unsubscribe_get(
    token: str,
    db: Session = Depends(get_db),
) -> CampaignUnsubscribeRead:
    return _unsubscribe(token, db)


@public_router.post(
    "/unsubscribe/{token}",
    response_model=CampaignUnsubscribeRead,
    operation_id="campaign_unsubscribe_post",
)
def unsubscribe_post(
    token: str,
    db: Session = Depends(get_db),
) -> CampaignUnsubscribeRead:
    return _unsubscribe(token, db)
