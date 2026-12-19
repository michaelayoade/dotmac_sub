from __future__ import annotations

import hashlib
import hmac
import html
import json
import re
import secrets
import zoneinfo
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from itertools import batched
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Query, Session, joinedload, load_only

from app.models.comms_campaign import (
    Campaign,
    CampaignChannel,
    CampaignRecipient,
    CampaignRecipientStatus,
    CampaignSender,
    CampaignStatus,
    CampaignStep,
    CampaignType,
)
from app.models.domain_settings import SettingDomain
from app.models.notification import (
    CommunicationSuppression,
    Notification,
    NotificationChannel,
    NotificationStatus,
    SuppressionReason,
    SuppressionScope,
)
from app.models.subscriber import Reseller, Subscriber, SubscriberStatus
from app.models.team_inbox import (
    InboxConversation,
)
from app.schemas.campaigns import (
    CampaignCreate,
    CampaignDetailRead,
    CampaignRead,
    CampaignSenderCreate,
    CampaignSenderUpdate,
    CampaignSendRead,
    CampaignStepCreate,
    CampaignStepUpdate,
    CampaignUpdate,
)
from app.services import (
    communication_eligibility,
    team_inbox_campaigns,
    team_inbox_routing,
    team_outbound,
)
from app.services import email as email_service
from app.services.action_readiness import (
    ActionableBlocker,
    ActionReadiness,
    BlockerEvidence,
    ReadinessState,
)
from app.services.audit_adapter import (
    AuditActor,
    AuditActorType,
    AuditRecord,
    audit_adapter,
)
from app.services.auth_token_signing import jwt_secret
from app.services.bulk_actions import membership_scope_token
from app.services.campaign_command_receipts import find_campaign_command
from app.services.common import coerce_uuid
from app.services.communication_intents import (
    CommunicationClass,
    CommunicationIntent,
    submit,
)
from app.services.customer_identity_normalization import normalize_phone_identifier
from app.services.customer_notification_policy import (
    CustomerNotificationPolicyCandidate,
    CustomerNotificationPolicyCohortQuery,
    evaluate_bulk_customer_notification_policy,
)
from app.services.domain_errors import DomainError
from app.services.owner_commands import (
    CommandContext,
    OwnerCommandDefinition,
    execute_owner_command,
)
from app.services.settings_spec import resolve_boolean

NON_CONTACTABLE_STATUSES = {
    SubscriberStatus.disabled.value,
    SubscriberStatus.canceled.value,
}

DEFAULT_SEND_WINDOW_TIMEZONE = "Africa/Lagos"
UNSUBSCRIBE_PATH = "/api/v1/campaigns/public/unsubscribe"

# Recipient states that must never be handed to the transport again.
TERMINAL_RECIPIENT_STATUSES = {
    CampaignRecipientStatus.suppressed.value,
    CampaignRecipientStatus.skipped.value,
}

_VARIABLE_PATTERN = re.compile(r"\{\{\s*(\w+)\s*\}\}")


@dataclass(frozen=True)
class CampaignAudienceBuildResult:
    campaign_id: UUID
    created: int
    skipped: int
    existing: int
    total_recipients: int
    skipped_reasons: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class CampaignSendResult:
    campaign_id: UUID
    queued: int
    sent: int
    failed: int
    skipped: int
    completed: bool
    suppressed: int = 0


@dataclass(frozen=True, slots=True)
class CampaignImpactPreview:
    readiness: ActionReadiness
    selected: int
    eligible: int
    skipped: int
    confirmation_token: str | None
    additional_pending: int = 0


@dataclass(frozen=True, slots=True)
class _AudienceCandidate:
    subscriber: Subscriber
    address: str | None
    email: str | None
    blocked_reason: str | None


@dataclass(frozen=True, slots=True)
class _ImpactMember:
    reference: UUID
    address: str | None
    step_id: UUID | None
    eligible: bool

    def fingerprint_material(self) -> str:
        return json.dumps(
            (self.reference, self.address, self.step_id, self.eligible), default=str
        )


@dataclass(frozen=True)
class CampaignStepMaterializeResult:
    campaign_id: UUID
    step_id: UUID
    created: int
    suppressed: int


@dataclass(frozen=True)
class RenderedCampaignMessage:
    subject: str
    body_html: str | None
    body_text: str | None
    metadata: dict[str, object]
    from_address: str | None


def _now() -> datetime:
    return datetime.now(UTC)


def _assert_periodic_campaign_admission_enabled(db: Session) -> None:
    """Reject new scheduled intent while the rollout admission gate is closed."""

    if resolve_boolean(db, SettingDomain.comms, "campaign_processing_enabled"):
        return
    raise CampaignStateConflict(
        (
            "Scheduled campaign admission is disabled. Draft and manual-send "
            "workflows remain available."
        ),
    )


def _active_campaign(db: Session, campaign_id: str | UUID) -> Campaign | None:
    campaign = db.get(Campaign, coerce_uuid(campaign_id))
    return campaign if campaign is not None and campaign.is_active else None


def _campaign_or_404(db: Session, campaign_id: str | UUID) -> Campaign:
    campaign = _active_campaign(db, campaign_id)
    if campaign is None:
        raise CampaignDetailNotFound
    return campaign


class CampaignValidationError(DomainError):
    def __init__(self, message: str) -> None:
        super().__init__(
            code="communications.campaigns.invalid_input",
            message=message,
            retryable=False,
        )


class CampaignStateConflict(DomainError):
    def __init__(self, message: str) -> None:
        super().__init__(
            code="communications.campaigns.state_conflict",
            message=message,
            retryable=False,
        )


class CampaignReferenceNotFound(DomainError):
    def __init__(self, message: str) -> None:
        super().__init__(
            code="communications.campaigns.reference_not_found",
            message=message,
            retryable=False,
        )


class CampaignDetailNotFound(CampaignReferenceNotFound):
    def __init__(self) -> None:
        DomainError.__init__(
            self,
            code="communications.campaigns.detail_not_found",
            message="Campaign not found",
            retryable=False,
        )


def read_campaign_detail(db: Session, *, campaign_id: UUID) -> CampaignDetailRead:
    """Return saved editor values without changing the campaign or its audience."""
    campaign = _active_campaign(db, campaign_id)
    if campaign is None:
        raise CampaignDetailNotFound
    return CampaignDetailRead.model_validate(campaign, from_attributes=True)


def _campaign_for_update_or_404(db: Session, campaign_id: str | UUID) -> Campaign:
    campaign = (
        db.query(Campaign)
        .filter(Campaign.id == coerce_uuid(campaign_id))
        .filter(Campaign.is_active.is_(True))
        .with_for_update()
        .one_or_none()
    )
    if campaign is None:
        raise CampaignDetailNotFound
    return campaign


def _validate_campaign_values(campaign: Campaign) -> None:
    if campaign.channel not in {item.value for item in CampaignChannel}:
        raise CampaignValidationError("Invalid campaign channel")
    if campaign.campaign_type not in {item.value for item in CampaignType}:
        raise CampaignValidationError("Invalid campaign type")
    if campaign.channel == CampaignChannel.email.value and not (
        campaign.body_html or campaign.body_text
    ):
        raise CampaignValidationError("Email body is required")
    if campaign.channel == CampaignChannel.email.value and not campaign.subject:
        raise CampaignValidationError("Email subject is required")
    if campaign.channel == CampaignChannel.whatsapp.value and not (
        campaign.body_text or campaign.whatsapp_template_name
    ):
        raise CampaignValidationError(
            "WhatsApp campaign needs body_text or a template name",
        )
    has_window_start = campaign.send_window_start_hour is not None
    has_window_end = campaign.send_window_end_hour is not None
    if has_window_start != has_window_end:
        raise CampaignValidationError(
            "Send window start and end must be configured together",
        )
    if campaign.send_window_timezone:
        try:
            zoneinfo.ZoneInfo(campaign.send_window_timezone.strip())
        except (zoneinfo.ZoneInfoNotFoundError, ValueError) as exc:
            raise CampaignValidationError("Invalid send window timezone") from exc


#: Everything a campaign sends is marketing. This is what makes an unsubscribe
#: actually stop it -- a marketing-scoped suppression blocks this category and
#: leaves invoices alone.
MARKETING_CATEGORY = "marketing"


#: Financial segment values. Marketing that cannot see service state is the
#: reason a separate CRM was worth replacing — not upselling a subscriber who
#: is in arrears is the concrete case. The values name the *canonical*
#: financial meanings rather than inventing a generic "debt" notion:
#: ``customer.financial_position`` deliberately keeps due and overdue distinct.
FINANCIAL_SEGMENTS = {
    "no_due_debt",
    "has_due_debt",
    "has_overdue_debt",
}


def _financial_segment(campaign: Campaign) -> str | None:
    segment = (
        campaign.segment_filter if isinstance(campaign.segment_filter, dict) else {}
    )
    value = str(segment.get("financial_position") or "").strip().lower()
    return value if value in FINANCIAL_SEGMENTS else None


def _financial_excluded(db: Session, campaign: Campaign, subscribers: list) -> set:
    """Subscriber ids the financial segment excludes.

    Read in bulk for the same reason suppression is: a campaign audience is
    thousands of accounts, and the per-account financial reads issue several
    queries each. The predicate comes from ``invoice_collectibility``, the
    owner of what due and overdue mean, so a segment can never disagree with
    the customer's own invoice page.
    """
    wanted = _financial_segment(campaign)
    if wanted is None or not subscribers:
        return set()
    from app.services.invoice_collectibility import (
        accounts_with_due_debt,
        accounts_with_overdue_debt,
    )

    ids = [item.id for item in subscribers]
    if wanted == "has_overdue_debt":
        matching = accounts_with_overdue_debt(db, ids)
        return {item.id for item in subscribers if item.id not in matching}
    matching = accounts_with_due_debt(db, ids)
    if wanted == "has_due_debt":
        return {item.id for item in subscribers if item.id not in matching}
    # no_due_debt
    return {item.id for item in subscribers if item.id in matching}


def _blocked_addresses(
    db: Session, *, channel, addresses: list[str | None]
) -> set[str]:
    """Addresses the platform ledger says we may not send MARKETING to.

    One helper, used by every campaign path that needs the answer. Three inline
    copies of `filter_eligible` would be three chances to drift -- which is the
    bug this whole slice exists to remove.
    """
    clean = [a for a in addresses if a]
    if not clean:
        return set()
    eligible = set(
        communication_eligibility.filter_eligible(
            db,
            channel=channel,
            addresses=clean,
            category=MARKETING_CATEGORY,
        )
    )
    return {a for a in clean if a not in eligible}


def _campaign_population(db: Session) -> Query[Subscriber]:
    query = db.query(Subscriber).outerjoin(
        Reseller, Subscriber.reseller_id == Reseller.id
    )
    query = query.filter(Subscriber.is_active.is_(True))
    query = query.filter(Subscriber.status.notin_(NON_CONTACTABLE_STATUSES))
    return query.filter(
        or_(Subscriber.reseller_id.is_(None), Reseller.is_active.is_(True))
    )


def _segment_query(db: Session, campaign: Campaign):
    segment = (
        campaign.segment_filter if isinstance(campaign.segment_filter, dict) else {}
    )
    query = _campaign_population(db).filter(Subscriber.marketing_opt_in.is_(True))

    raw_status = segment.get("status")
    if raw_status:
        statuses = raw_status if isinstance(raw_status, list) else [raw_status]
        query = query.filter(Subscriber.status.in_([str(item) for item in statuses]))

    raw_reseller_id = segment.get("reseller_id")
    if raw_reseller_id:
        query = query.filter(Subscriber.reseller_id == coerce_uuid(raw_reseller_id))

    raw_category = segment.get("subscriber_category") or segment.get("category")
    if raw_category:
        categories = raw_category if isinstance(raw_category, list) else [raw_category]
        category_values = [str(item).strip().lower() for item in categories if item]
        if category_values:
            query = query.filter(
                Subscriber.metadata_["subscriber_category"].astext.in_(category_values)
            )

    raw_billing_mode = segment.get("billing_mode")
    if raw_billing_mode:
        modes = (
            raw_billing_mode
            if isinstance(raw_billing_mode, list)
            else [raw_billing_mode]
        )
        query = query.filter(Subscriber.billing_mode.in_([str(item) for item in modes]))

    query = query.order_by(Subscriber.id)
    limit = segment.get("limit")
    if isinstance(limit, int) and limit > 0:
        query = query.limit(limit)
    return query


def _recipient_address(
    campaign: Campaign, subscriber: Subscriber
) -> tuple[str | None, str | None]:
    return _channel_destination(campaign.channel, subscriber)


def _channel_destination(
    channel: str, subscriber: Subscriber
) -> tuple[str | None, str | None]:
    if channel == CampaignChannel.email.value:
        email = team_inbox_routing.normalize_email_address(subscriber.email)
        return email, email
    if channel == CampaignChannel.whatsapp.value:
        phone = normalize_phone_identifier(subscriber.phone)
        return phone, None
    return None, None


@dataclass(frozen=True, slots=True)
class CampaignContact:
    subscriber_id: UUID
    address: str = field(repr=False)
    consented: bool
    updated_at: datetime


def read_campaign_contact(
    db: Session, *, subscriber_id: UUID, channel: CampaignChannel
) -> CampaignContact | None:
    """Use the same account population and destination as the campaign workspace."""
    subscriber = (
        _campaign_population(db).filter(Subscriber.id == subscriber_id).one_or_none()
    )
    if subscriber is None:
        return None
    address, _ = _channel_destination(channel.value, subscriber)
    if not address:
        return None
    return CampaignContact(
        subscriber.id,
        address,
        subscriber.marketing_opt_in is True,
        subscriber.updated_at,
    )


@dataclass(frozen=True, slots=True)
class CampaignReach:
    channel: CampaignChannel
    evaluated_at: datetime
    population: int
    opted_in: int
    missing_destination: int
    blocked: int
    eligible: int


def read_campaign_reach(db: Session, *, channel: CampaignChannel) -> CampaignReach:
    """Count accounts, never destinations. This estimate cannot authorize a send."""
    observed = _now()
    population = opted_in = missing = blocked = eligible = 0
    destination = (
        Subscriber.email if channel is CampaignChannel.email else Subscriber.phone
    )
    subscribers = (
        _campaign_population(db)
        .options(load_only(Subscriber.id, Subscriber.marketing_opt_in, destination))
        .order_by(Subscriber.id)
        .yield_per(500)
    )
    for batch in batched(subscribers, 500):
        population += len(batch)
        candidates: list[CustomerNotificationPolicyCandidate] = []
        for subscriber in batch:
            if not subscriber.marketing_opt_in:
                continue
            opted_in += 1
            address, _ = _channel_destination(channel.value, subscriber)
            if not address:
                missing += 1
                continue
            candidates.append(
                CustomerNotificationPolicyCandidate(subscriber.id, address)
            )
        if not candidates:
            continue
        policy = evaluate_bulk_customer_notification_policy(
            db,
            CustomerNotificationPolicyCohortQuery(
                candidates=tuple(candidates),
                channel=NotificationChannel(channel.value),
                category=MARKETING_CATEGORY,
                event_type="campaign.send",
                evaluated_at=observed,
            ),
        )
        allowed = sum(decision.allowed for decision in policy.decisions)
        eligible += allowed
        blocked += len(candidates) - allowed
    return CampaignReach(
        channel=channel,
        evaluated_at=observed,
        population=population,
        opted_in=opted_in,
        missing_destination=missing,
        blocked=blocked,
        eligible=eligible,
    )


# ---------------------------------------------------------------------------
# Suppression / unsubscribe
#
# Suppression is the one control in this module that is correctness-critical:
# a suppressed address must never receive a campaign message. It is enforced
# twice on purpose — once when the audience is built (so the list is honest)
# and again immediately before each send (because an unsubscribe can land
# between the build and the send).
# ---------------------------------------------------------------------------


def unsubscribe_by_token(
    db: Session, token: str, *, source: str = "unsubscribe_link"
) -> CommunicationSuppression:
    """Honor a one-click unsubscribe link.

    The token is minted per recipient row, so it identifies both the address to
    suppress and the campaign that prompted it.

    This writes to the PLATFORM ledger, not a campaign-local table. That is the
    whole point: an unsubscribe must silence the customer everywhere, not just
    in the campaign module that happened to carry the link. It is scoped to
    ``marketing`` -- the customer refused promotions, not their invoice.
    """
    clean_token = (token or "").strip()
    if not clean_token:
        raise CampaignReferenceNotFound("Unknown unsubscribe token")
    recipient = (
        db.query(CampaignRecipient)
        .filter(CampaignRecipient.unsubscribe_token == clean_token)
        .first()
    )
    if recipient is None:
        raise CampaignReferenceNotFound("Unknown unsubscribe token")
    campaign = db.get(Campaign, recipient.campaign_id)
    if campaign is None:
        raise CampaignReferenceNotFound("Unknown unsubscribe token")

    suppression = communication_eligibility.suppress(
        db,
        channel=campaign.channel,
        address=recipient.address,
        scope=SuppressionScope.marketing,
        reason=SuppressionReason.unsubscribe,
        subscriber_id=recipient.subscriber_id,
        note=f"campaign={campaign.id} source={source}",
        created_by=source,
    )
    return suppression


# ---------------------------------------------------------------------------
# Sender profiles
# ---------------------------------------------------------------------------


def list_senders(
    db: Session, *, is_active: bool | None = None, limit: int = 50, offset: int = 0
) -> list[CampaignSender]:
    query = db.query(CampaignSender)
    if is_active is not None:
        query = query.filter(CampaignSender.is_active.is_(is_active))
    return query.order_by(CampaignSender.name.asc()).limit(limit).offset(offset).all()


def _sender_or_404(db: Session, sender_id: str | UUID) -> CampaignSender:
    sender = db.get(CampaignSender, coerce_uuid(sender_id))
    if sender is None:
        raise CampaignReferenceNotFound("Campaign sender not found")
    return sender


def create_sender(db: Session, payload: CampaignSenderCreate) -> CampaignSender:
    sender = CampaignSender(
        name=payload.name,
        sender_key=payload.sender_key.strip().lower(),
        is_active=payload.is_active,
        metadata_=payload.metadata or {},
    )
    db.add(sender)
    db.flush()
    return sender


def update_sender(
    db: Session, sender_id: str | UUID, payload: CampaignSenderUpdate
) -> CampaignSender:
    sender = _sender_or_404(db, sender_id)
    for field_name, value in payload.model_dump(exclude_unset=True).items():
        if field_name == "metadata":
            sender.metadata_ = value or {}
        elif field_name == "sender_key" and value is not None:
            sender.sender_key = value.strip().lower()
        else:
            setattr(sender, field_name, value)
    db.flush()
    return sender


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------


def list_campaign_steps(db: Session, campaign_id: str | UUID) -> list[CampaignStep]:
    return (
        db.query(CampaignStep)
        .filter(CampaignStep.campaign_id == coerce_uuid(campaign_id))
        .order_by(CampaignStep.step_index.asc())
        .all()
    )


def _step_or_404(
    db: Session, campaign_id: str | UUID, step_id: str | UUID
) -> CampaignStep:
    step = db.get(CampaignStep, coerce_uuid(step_id))
    if step is None or step.campaign_id != coerce_uuid(campaign_id):
        raise CampaignReferenceNotFound("Campaign step not found")
    return step


def _validate_step_content(campaign: Campaign, step: CampaignStep) -> None:
    if campaign.channel != CampaignChannel.email.value:
        return
    if not (
        step.body_html or step.body_text or campaign.body_html or campaign.body_text
    ):
        raise CampaignValidationError("Step body is required")
    if not (step.subject or campaign.subject):
        raise CampaignValidationError("Step subject is required")


def create_campaign_step(
    db: Session,
    campaign_id: str | UUID,
    payload: CampaignStepCreate,
    *,
    require_review: bool = False,
) -> CampaignStep:
    campaign = _campaign_for_update_or_404(db, campaign_id)
    if require_review:
        _require_unstarted_campaign(campaign)
    if campaign.campaign_type != CampaignType.nurture.value:
        raise CampaignStateConflict("Only nurture campaigns have steps")
    if campaign.status == CampaignStatus.sending.value:
        raise CampaignStateConflict("Sending campaigns cannot be edited")
    step_index = payload.step_index
    if step_index is None:
        highest = (
            db.query(CampaignStep.step_index)
            .filter(CampaignStep.campaign_id == campaign.id)
            .order_by(CampaignStep.step_index.desc())
            .first()
        )
        step_index = 0 if highest is None else int(highest[0]) + 1
    clash = (
        db.query(CampaignStep.id)
        .filter(CampaignStep.campaign_id == campaign.id)
        .filter(CampaignStep.step_index == step_index)
        .first()
    )
    if clash is not None:
        raise CampaignStateConflict("Step index already used")

    step = CampaignStep(
        campaign_id=campaign.id,
        step_index=step_index,
        name=payload.name,
        subject=payload.subject,
        body_html=payload.body_html,
        body_text=payload.body_text,
        delay_days=payload.delay_days,
        delay_hours=payload.delay_hours,
        is_active=payload.is_active,
    )
    _validate_step_content(campaign, step)
    db.add(step)
    db.flush()
    return step


def update_campaign_step(
    db: Session,
    campaign_id: str | UUID,
    step_id: str | UUID,
    payload: CampaignStepUpdate,
    *,
    require_review: bool = False,
) -> CampaignStep:
    campaign = _campaign_for_update_or_404(db, campaign_id)
    if require_review:
        _require_unstarted_campaign(campaign)
    step = _step_or_404(db, campaign.id, step_id)
    if campaign.status == CampaignStatus.sending.value:
        raise CampaignStateConflict("Sending campaigns cannot be edited")
    if (
        db.query(CampaignRecipient.id)
        .filter(CampaignRecipient.step_id == step.id)
        .first()
        is not None
    ):
        raise CampaignStateConflict(
            "Step already has recipients and cannot be edited",
        )
    for field_name, value in payload.model_dump(exclude_unset=True).items():
        setattr(step, field_name, value)
    _validate_step_content(campaign, step)
    db.flush()
    return step


def delete_campaign_step(
    db: Session,
    campaign_id: str | UUID,
    step_id: str | UUID,
    *,
    require_review: bool = False,
) -> None:
    campaign = _campaign_for_update_or_404(db, campaign_id)
    if require_review:
        _require_unstarted_campaign(campaign)
    step = _step_or_404(db, campaign.id, step_id)
    sent = (
        db.query(CampaignRecipient.id)
        .filter(CampaignRecipient.step_id == step.id)
        .first()
    )
    if sent is not None:
        raise CampaignStateConflict("Step already has recipients and cannot be deleted")
    db.delete(step)
    db.flush()


# ---------------------------------------------------------------------------
# Send windows
# ---------------------------------------------------------------------------


def _send_window_timezone(campaign: Campaign) -> zoneinfo.ZoneInfo:
    name = (campaign.send_window_timezone or DEFAULT_SEND_WINDOW_TIMEZONE).strip()
    return zoneinfo.ZoneInfo(name)


def within_send_window(campaign: Campaign, now: datetime) -> bool:
    """True when `now` falls inside the campaign's local send window.

    A campaign without a window is always sendable. Windows that wrap midnight
    (start > end, e.g. 20:00 -> 06:00) are supported.
    """
    start = campaign.send_window_start_hour
    end = campaign.send_window_end_hour
    if start is None or end is None:
        return True
    if start == end:
        return True
    local_hour = now.astimezone(_send_window_timezone(campaign)).hour
    if start < end:
        return start <= local_hour < end
    return local_hour >= start or local_hour < end


def create_campaign(
    db: Session,
    payload: CampaignCreate,
    *,
    created_by_system_user_id: str | UUID | None = None,
    require_review: bool = False,
) -> Campaign:
    if payload.scheduled_at is not None:
        if require_review:
            raise DomainError(
                code="campaign_create_requires_draft",
                message="Create a draft first, then review its schedule.",
                retryable=False,
            )
        _assert_periodic_campaign_admission_enabled(db)
    metadata = dict(payload.metadata or {})
    for key in (_AUDIENCE_REBUILD_REQUIRED, _STAFF_BATCH_ONLY, _FROZEN_SCHEDULE):
        metadata.pop(key, None)
    metadata.pop("last_audience_build", None)
    campaign = Campaign(
        name=payload.name,
        campaign_type=payload.campaign_type,
        channel=payload.channel,
        status=CampaignStatus.scheduled.value
        if payload.scheduled_at
        else CampaignStatus.draft.value,
        subject=payload.subject,
        body_html=payload.body_html,
        body_text=payload.body_text,
        whatsapp_template_name=payload.whatsapp_template_name,
        whatsapp_template_language=payload.whatsapp_template_language,
        whatsapp_template_components=payload.whatsapp_template_components,
        segment_filter=payload.segment_filter or {},
        scheduled_at=payload.scheduled_at,
        send_window_start_hour=payload.send_window_start_hour,
        send_window_end_hour=payload.send_window_end_hour,
        send_window_timezone=payload.send_window_timezone,
        created_by_system_user_id=coerce_uuid(created_by_system_user_id),
        campaign_sender_id=payload.campaign_sender_id,
        service_team_id=payload.service_team_id,
        connector_config_id=payload.connector_config_id,
        metadata_=metadata,
    )
    if payload.campaign_sender_id is not None:
        _sender_or_404(db, payload.campaign_sender_id)
    _validate_campaign_values(campaign)
    db.add(campaign)
    db.flush()
    return campaign


_STAFF_BATCH_ONLY = "campaign_staff_batch_only"
_FROZEN_SCHEDULE = "campaign_frozen_schedule"
_PREVIEW_TTL = timedelta(minutes=15)
_AUDIENCE_REBUILD_REQUIRED = "campaign_audience_rebuild_required"
_AUDIENCE_REBUILD_MESSAGE = "Targeting changed. Rebuild the audience and review again."


def _audience_rebuild_required(campaign: Campaign) -> bool:
    return bool((campaign.metadata_ or {}).get(_AUDIENCE_REBUILD_REQUIRED))


def update_campaign(
    db: Session,
    campaign_id: str | UUID,
    payload: CampaignUpdate,
    *,
    confirmation_token: str | None = None,
    require_review: bool = False,
    review_actor: AuditActor | None = None,
) -> Campaign:
    campaign = _campaign_for_update_or_404(db, campaign_id)
    changes = payload.model_dump(exclude_unset=True)
    if campaign.status == CampaignStatus.sending.value and (
        payload.status != CampaignStatus.canceled.value or changes.keys() != {"status"}
    ):
        raise CampaignStateConflict("Sending campaigns can only be canceled")
    if require_review:
        if payload.status == CampaignStatus.scheduled.value:
            if confirmation_token is None:
                raise _preview_conflict()
        elif changes.keys() == {"status"} and payload.status in {
            CampaignStatus.paused.value,
            CampaignStatus.canceled.value,
        }:
            _require_pause_or_cancel(campaign, proposed_status=payload.status)
        elif {"status", "scheduled_at"} & changes.keys():
            raise _preview_conflict()
        else:
            _require_unstarted_campaign(campaign)
    if confirmation_token is not None:
        if (
            changes.keys() != {"status", "scheduled_at"}
            or payload.status != CampaignStatus.scheduled.value
            or payload.scheduled_at is None
        ):
            raise _preview_conflict()
        members = (
            tuple(_schedule_impact_members(db, campaign=campaign))
            if review_actor is not None
            else None
        )
        _verify_confirmation(
            db,
            _schedule_preview(
                db,
                campaign=campaign,
                scheduled_at=payload.scheduled_at,
                members=members,
            ),
            confirmation_token,
            actor=review_actor,
        )
        if members is not None:
            build_recipient_list(
                db,
                campaign.id,
                reconcile_current=True,
                reviewed_destinations={
                    member.reference: member.address
                    for member in members
                    if member.eligible and member.address is not None
                },
            )
            campaign.metadata_ = {**(campaign.metadata_ or {}), _FROZEN_SCHEDULE: True}
    if (
        changes.get("status") == CampaignStatus.scheduled.value
        and campaign.status != CampaignStatus.scheduled.value
    ):
        _assert_periodic_campaign_admission_enabled(db)
    targeting_changed = "segment_filter" in changes and (
        changes["segment_filter"] or {}
    ) != (campaign.segment_filter or {})
    rebuild_required = _audience_rebuild_required(campaign) or targeting_changed
    for field_name, value in changes.items():
        if field_name == "metadata":
            last_build = (campaign.metadata_ or {}).get("last_audience_build")
            campaign.metadata_ = dict(value or {})
            for key in (
                _AUDIENCE_REBUILD_REQUIRED,
                _STAFF_BATCH_ONLY,
                _FROZEN_SCHEDULE,
            ):
                campaign.metadata_.pop(key, None)
            campaign.metadata_.pop("last_audience_build", None)
            if last_build is not None:
                campaign.metadata_["last_audience_build"] = last_build
        elif field_name == "campaign_sender_id" and value is not None:
            campaign.campaign_sender_id = _sender_or_404(db, value).id
        else:
            setattr(campaign, field_name, value)
    if rebuild_required:
        campaign.metadata_ = {
            **(campaign.metadata_ or {}),
            _AUDIENCE_REBUILD_REQUIRED: True,
        }
    _validate_campaign_values(campaign)
    db.flush()
    return campaign


def list_campaigns(
    db: Session,
    *,
    status: str | None = None,
    channel: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Campaign]:
    query = db.query(Campaign).filter(Campaign.is_active.is_(True))
    if status:
        query = query.filter(Campaign.status == status)
    if channel:
        query = query.filter(Campaign.channel == channel)
    return (
        query.order_by(Campaign.created_at.desc(), Campaign.id.desc())
        .limit(limit)
        .offset(offset)
        .all()
    )


def list_campaign_recipients(
    db: Session,
    campaign_id: str | UUID,
    *,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[CampaignRecipient]:
    query = db.query(CampaignRecipient).filter(
        CampaignRecipient.campaign_id == coerce_uuid(campaign_id)
    )
    if status:
        query = query.filter(CampaignRecipient.status == status)
    return (
        query.order_by(CampaignRecipient.created_at.desc())
        .limit(limit)
        .offset(offset)
        .all()
    )


def _audience_candidates(
    db: Session, *, campaign: Campaign, limit: int | None = None
) -> tuple[_AudienceCandidate, ...]:
    query = _segment_query(db, campaign)
    if limit is not None and limit > 0:
        query = query.limit(limit)

    subscribers = query.options(joinedload(Subscriber.reseller)).all()
    return _project_audience_candidates(db, campaign=campaign, subscribers=subscribers)


def _project_audience_candidates(
    db: Session, *, campaign: Campaign, subscribers: list[Subscriber]
) -> tuple[_AudienceCandidate, ...]:
    # Suppression is checked in bulk here so a large audience build stays one
    # extra query rather than one per candidate.
    blocked = _blocked_addresses(
        db,
        channel=campaign.channel,
        addresses=[_recipient_address(campaign, item)[0] for item in subscribers],
    )
    financially_excluded = _financial_excluded(db, campaign, subscribers)

    def candidate(subscriber: Subscriber) -> _AudienceCandidate:
        address, email = _recipient_address(campaign, subscriber)
        reason = (
            "missing_address"
            if not address
            else _campaign_recipient_blocker(subscriber, address, blocked)
        )
        if reason is None and subscriber.id in financially_excluded:
            reason = "financial_position"
        return _AudienceCandidate(subscriber, address, email, reason)

    return tuple(candidate(subscriber) for subscriber in subscribers)


def _campaign_recipient_blocker(
    subscriber: Subscriber, address: str, blocked: set[str]
) -> str | None:
    if not subscriber.is_active or subscriber.status.value in NON_CONTACTABLE_STATUSES:
        return "inactive_subscriber"
    if subscriber.reseller is not None and not subscriber.reseller.is_active:
        return "inactive_reseller"
    if address in blocked:
        return "suppressed"
    return None


def _base_recipient_subscribers(db: Session, *, campaign_id: UUID) -> set[UUID]:
    return {
        subscriber_id
        for (subscriber_id,) in db.query(CampaignRecipient.subscriber_id)
        .filter(CampaignRecipient.campaign_id == campaign_id)
        .filter(CampaignRecipient.step_id.is_(None))
        .all()
    }


def build_recipient_list(
    db: Session,
    campaign_id: str | UUID,
    *,
    limit: int | None = None,
    require_review: bool = False,
    reconcile_current: bool = False,
    reviewed_destinations: dict[UUID, str] | None = None,
) -> CampaignAudienceBuildResult:
    campaign = _campaign_for_update_or_404(db, campaign_id)
    _validate_campaign_values(campaign)
    if require_review:
        _require_unstarted_campaign(campaign)
    created = 0
    existing = 0
    skipped: Counter[str] = Counter()
    reconcile = reconcile_current or _audience_rebuild_required(campaign)
    candidates = _audience_candidates(
        db, campaign=campaign, limit=None if reconcile else limit
    )
    if reviewed_destinations is not None:
        candidates = tuple(
            candidate
            for candidate in candidates
            if candidate.address is not None
            and reviewed_destinations.get(candidate.subscriber.id) == candidate.address
        )
    if reconcile:
        eligible = {
            candidate.subscriber.id: candidate
            for candidate in candidates
            if candidate.blocked_reason is None
        }
        for recipient in _pending_campaign_recipients(db, campaign_id=campaign.id):
            if recipient.step_id is not None or not _untouched_recipient(recipient):
                continue
            candidate = eligible.get(recipient.subscriber_id)
            if candidate is None:
                db.delete(recipient)
            else:
                assert candidate.address is not None
                recipient.address = candidate.address
                recipient.email = candidate.email
        db.flush()
    recorded_subscribers = _base_recipient_subscribers(db, campaign_id=campaign.id)
    if reconcile and limit is not None and limit > 0:
        candidates = candidates[:limit]
    for candidate in candidates:
        if candidate.blocked_reason:
            skipped[candidate.blocked_reason] += 1
            continue
        if candidate.subscriber.id in recorded_subscribers:
            existing += 1
            continue
        assert candidate.address is not None
        recipient = CampaignRecipient(
            campaign_id=campaign.id,
            subscriber_id=candidate.subscriber.id,
            address=candidate.address,
            email=candidate.email,
            status=CampaignRecipientStatus.pending.value,
            unsubscribe_token=_new_unsubscribe_token(),
            metadata_={"source": "native_campaign_audience"},
        )
        db.add(recipient)
        db.flush()
        created += 1

    campaign.total_recipients = _countable_recipients(db, campaign)
    metadata = dict(campaign.metadata_ or {})
    metadata.pop(_AUDIENCE_REBUILD_REQUIRED, None)
    metadata["last_audience_build"] = {
        "created": created,
        "existing": existing,
        "skipped": sum(skipped.values()),
        "skipped_reasons": dict(skipped),
        "built_at": _now().isoformat(),
    }
    campaign.metadata_ = metadata
    db.flush()
    return CampaignAudienceBuildResult(
        campaign_id=campaign.id,
        created=created,
        skipped=sum(skipped.values()),
        existing=existing,
        total_recipients=campaign.total_recipients,
        skipped_reasons=dict(skipped),
    )


def _conversation_for_recipient(
    db: Session,
    *,
    campaign: Campaign,
    recipient: CampaignRecipient,
    now: datetime,
) -> InboxConversation:
    """Request the campaign conversation from the inbox owner family —
    campaigns decide audience/content; the inbox owns its rows
    (test_team_inbox_boundaries)."""
    return team_inbox_campaigns.ensure_campaign_conversation(
        db,
        subscriber_id=recipient.subscriber_id,
        channel_type=campaign.channel,
        campaign_id=campaign.id,
        campaign_recipient_id=recipient.id,
        subject=campaign.subject or campaign.name,
        contact_address=recipient.address,
        service_team_id=campaign.service_team_id,
        now=now,
    )


def _new_unsubscribe_token() -> str:
    return secrets.token_urlsafe(32)[:64]


def _countable_recipients(db: Session, campaign: Campaign) -> int:
    """Recipients that count towards the campaign audience.

    Skipped and suppressed rows are excluded: neither was, nor will be, mailed.
    """
    return (
        db.query(CampaignRecipient)
        .filter(CampaignRecipient.campaign_id == campaign.id)
        .filter(CampaignRecipient.status.notin_(sorted(TERMINAL_RECIPIENT_STATUSES)))
        .count()
    )


def unsubscribe_url(db: Session, recipient: CampaignRecipient) -> str | None:
    if not recipient.unsubscribe_token:
        return None
    from app.services.email import _get_app_url

    base = (_get_app_url(db) or "").rstrip("/")
    return f"{base}{UNSUBSCRIBE_PATH}/{recipient.unsubscribe_token}"


def _render_template(template: str | None, variables: dict[str, str]) -> str | None:
    if not template:
        return template

    def _replace(match: re.Match[str]) -> str:
        return variables.get(match.group(1), match.group(0))

    return _VARIABLE_PATTERN.sub(_replace, template)


def _step_content(
    campaign: Campaign, step: CampaignStep | None
) -> tuple[str | None, str | None, str | None]:
    """Subject/html/text for this send, with step content overriding the campaign."""
    if step is None:
        return campaign.subject, campaign.body_html, campaign.body_text
    subject = step.subject or campaign.subject
    body_html = step.body_html or (None if step.body_text else campaign.body_html)
    body_text = step.body_text or (None if step.body_html else campaign.body_text)
    return subject, body_html, body_text


def _append_unsubscribe_footer(
    body_html: str | None, body_text: str | None, url: str
) -> tuple[str | None, str | None]:
    escaped = html.escape(url, quote=True)
    footer_html = (
        f'<p style="font-size:12px;color:#888">'
        f'<a href="{escaped}">Unsubscribe from these emails</a></p>'
    )
    return (
        f"{body_html}{footer_html}" if body_html else body_html,
        f"{body_text}\n\nUnsubscribe: {url}" if body_text else body_text,
    )


def _sender_delivery_metadata(
    db: Session, campaign: Campaign
) -> tuple[dict[str, object], str | None]:
    if campaign.channel != CampaignChannel.email.value:
        return (
            {
                "service_team_id": (
                    str(campaign.service_team_id) if campaign.service_team_id else None
                )
            },
            None,
        )
    default_sender = team_outbound.resolve_team_email_sender(
        db,
        service_team_id=campaign.service_team_id,
        activity="notification_queue",
    )
    activity = default_sender.activity or "notification_queue"
    if campaign.sender is not None:
        if not campaign.sender.is_active:
            raise CampaignStateConflict("Campaign sender is inactive")
        requested_key = campaign.sender.sender_key
        config = email_service.get_smtp_config(
            db,
            sender_key=requested_key,
            activity=activity,
        )
    else:
        requested_key = default_sender.sender_key
        config = default_sender.config
    resolved_key = str(config.get("sender_key") or "") or None
    if requested_key and resolved_key != requested_key:
        raise CampaignStateConflict(
            f"Campaign sender is not configured: {requested_key}",
        )
    return (
        {
            "sender_key": resolved_key,
            "activity": activity,
            "service_team_id": (
                str(campaign.service_team_id) if campaign.service_team_id else None
            ),
        },
        str(config.get("from_email") or config.get("from_addr") or "") or None,
    )


def _render_message_for_recipient(
    db: Session,
    campaign: Campaign,
    recipient: CampaignRecipient,
    *,
    delivery_metadata: dict[str, object],
    from_address: str | None,
    step: CampaignStep | None = None,
) -> RenderedCampaignMessage:
    metadata: dict[str, object] = {
        "source_route": "native_campaign",
        "campaign_id": str(campaign.id),
        "campaign_recipient_id": str(recipient.id),
        **delivery_metadata,
    }
    if step is not None:
        metadata["campaign_step_id"] = str(step.id)
        metadata["campaign_step_index"] = step.step_index
    if (
        campaign.channel == CampaignChannel.whatsapp.value
        and campaign.whatsapp_template_name
    ):
        metadata["whatsapp_template"] = {
            "name": campaign.whatsapp_template_name,
            "language": campaign.whatsapp_template_language or "en",
            "variables": campaign.whatsapp_template_components or {},
        }

    subject, body_html, body_text = _step_content(campaign, step)
    subscriber = recipient.subscriber
    link = unsubscribe_url(db, recipient) or ""
    variables = {
        "first_name": getattr(subscriber, "first_name", None) or "",
        "last_name": getattr(subscriber, "last_name", None) or "",
        "email": recipient.email or "",
        "unsubscribe_url": link,
        "campaign_name": campaign.name,
    }
    subject = _render_template(subject, variables)
    body_html = _render_template(body_html, variables)
    body_text = _render_template(body_text, variables)

    # Every marketing email carries an unsubscribe path. If the template did not
    # place the link itself, append a footer rather than ship a mail with no way out.
    if (
        campaign.channel == CampaignChannel.email.value
        and link
        and link not in (body_html or "")
        and link not in (body_text or "")
    ):
        body_html, body_text = _append_unsubscribe_footer(body_html, body_text, link)

    metadata["body_html"] = body_html
    metadata["body_text"] = body_text
    return RenderedCampaignMessage(
        subject=subject or campaign.name,
        body_html=body_html,
        body_text=body_text,
        metadata=metadata,
        from_address=from_address,
    )


def _untouched_recipient(recipient: CampaignRecipient) -> bool:
    return recipient.last_attempt_at is None and recipient.attempt_count == 0


def _pending_campaign_recipients(
    db: Session,
    *,
    campaign_id: UUID,
    batch_size: int | None = None,
    nurture: bool | None = None,
) -> list[CampaignRecipient]:
    query = (
        db.query(CampaignRecipient)
        .options(
            joinedload(CampaignRecipient.subscriber).joinedload(Subscriber.reseller)
        )
        .filter(CampaignRecipient.campaign_id == campaign_id)
        .filter(CampaignRecipient.status == CampaignRecipientStatus.pending.value)
        .order_by(CampaignRecipient.created_at.asc(), CampaignRecipient.id.asc())
    )
    if nurture is not None:
        query = query.filter(
            CampaignRecipient.step_id.is_not(None)
            if nurture
            else CampaignRecipient.step_id.is_(None)
        )
    if batch_size is not None:
        query = query.limit(batch_size)
    return query.all()


def _additional_pending(db: Session, campaign_id: UUID, selected: int) -> int:
    pending = (
        db.query(CampaignRecipient.id)
        .filter(CampaignRecipient.campaign_id == campaign_id)
        .filter(CampaignRecipient.status == CampaignRecipientStatus.pending.value)
        .filter(CampaignRecipient.step_id.is_(None))
        .count()
    )
    return max(0, pending - selected)


def _current_destination(
    campaign: Campaign, recipient: CampaignRecipient
) -> tuple[str | None, str | None]:
    address, email = _recipient_address(campaign, recipient.subscriber)
    if address != recipient.address and (
        not _untouched_recipient(recipient)
        or (campaign.metadata_ or {}).get(_FROZEN_SCHEDULE)
    ):
        return None, None
    return address, email


def _impact_preview(
    db: Session,
    *,
    campaign: Campaign,
    action: str,
    requested_scope: str,
    members: Iterable[_ImpactMember],
    blocker: str | None = None,
    verified_sender: tuple[dict[str, object], str | None] | None = None,
    verified_steps: list[CampaignStep] | None = None,
    additional_pending: int = 0,
) -> CampaignImpactPreview:
    now = _now()
    selected = eligible = 0
    membership = hashlib.sha256()
    for member in members:
        selected += 1
        eligible += member.eligible
        membership.update(member.fingerprint_material().encode() + b"\0")
    sender = verified_sender
    try:
        _validate_campaign_values(campaign)
        if eligible and sender is None:
            sender = _sender_delivery_metadata(db, campaign)
    except (CampaignValidationError, CampaignStateConflict) as exc:
        blocker = blocker or exc.message
    if not eligible and blocker is None and (action != "send" or not selected):
        blocker = "No eligible recipients were found. Build or review the audience."

    owner = "communications.campaigns"
    blockers = (
        (
            ActionableBlocker(
                code="campaign_" + action + "_blocked",
                owner=owner,
                staff_detail=blocker,
                customer_message="The campaign action is not available.",
                evidence=BlockerEvidence(summary=blocker, observed_at=now),
            ),
        )
        if blocker
        else ()
    )
    readiness = ActionReadiness(
        action_key="campaign_" + action,
        subject_type="campaign",
        subject_id=str(campaign.id),
        owner=owner,
        evaluated_at=now,
        state=ReadinessState.blocked if blockers else ReadinessState.ready,
        blockers=blockers,
    )
    token = None
    if readiness.is_ready:
        detail = CampaignDetailRead.model_validate(campaign, from_attributes=True)
        steps = (
            verified_steps
            if verified_steps is not None
            else list_campaign_steps(db, campaign.id)
        )
        scope = json.dumps(
            (
                action,
                requested_scope,
                additional_pending,
                detail.model_dump(mode="json"),
                (campaign.metadata_ or {}).get("last_audience_build"),
                sender,
                [
                    (
                        step.id,
                        step.step_index,
                        step.is_active,
                        step.delay_days,
                        step.delay_hours,
                        step.subject,
                        step.body_text,
                        step.body_html,
                    )
                    for step in steps
                ],
            ),
            default=str,
            sort_keys=True,
        )
        token = membership_scope_token(
            scope,
            [membership.hexdigest()],
        )
    return CampaignImpactPreview(
        readiness,
        selected,
        eligible,
        selected - eligible,
        token,
        additional_pending,
    )


def _pending_impact(
    db: Session, *, campaign: Campaign, recipients: list[CampaignRecipient]
) -> list[_ImpactMember]:
    destinations = [
        (recipient, _current_destination(campaign, recipient)[0])
        for recipient in recipients
    ]
    candidates = tuple(
        CustomerNotificationPolicyCandidate(recipient.subscriber_id, address)
        for recipient, address in destinations
        if address is not None
        and _campaign_recipient_blocker(recipient.subscriber, address, set()) is None
        and recipient.subscriber.marketing_opt_in
    )
    policy = evaluate_bulk_customer_notification_policy(
        db,
        CustomerNotificationPolicyCohortQuery(
            candidates=candidates,
            channel=NotificationChannel(campaign.channel),
            category=MARKETING_CATEGORY,
            event_type="campaign.send",
            evaluated_at=_now(),
        ),
    )
    eligible = {
        decision.candidate.key for decision in policy.decisions if decision.allowed
    }
    return [
        _ImpactMember(
            recipient.id,
            address,
            recipient.step_id,
            (recipient.subscriber_id, address) in eligible,
        )
        for recipient, address in destinations
    ]


def _send_preview(
    db: Session,
    *,
    campaign: Campaign,
    batch_size: int,
    members: list[_ImpactMember],
    additional_pending: int,
    verified_sender: tuple[dict[str, object], str | None] | None = None,
    verified_steps: list[CampaignStep] | None = None,
) -> CampaignImpactPreview:
    return _impact_preview(
        db,
        campaign=campaign,
        action="send",
        requested_scope=str(batch_size),
        members=members,
        additional_pending=additional_pending,
        verified_sender=verified_sender,
        verified_steps=verified_steps,
        blocker=(
            _AUDIENCE_REBUILD_MESSAGE
            if _audience_rebuild_required(campaign)
            else _staff_send_blocker(campaign, now=_now())
        ),
    )


def preview_campaign_send(
    db: Session, *, campaign_id: UUID, batch_size: int, actor: AuditActor | None = None
) -> CampaignImpactPreview:
    campaign = _campaign_or_404(db, campaign_id)
    recipients = _pending_campaign_recipients(
        db, campaign_id=campaign.id, batch_size=batch_size, nurture=False
    )
    return _issue_confirmation(
        db,
        _send_preview(
            db,
            campaign=campaign,
            batch_size=batch_size,
            members=_pending_impact(db, campaign=campaign, recipients=recipients),
            additional_pending=_additional_pending(db, campaign.id, len(recipients)),
        ),
        actor=actor,
    )


def _schedule_impact_members(
    db: Session, *, campaign: Campaign
) -> Iterator[_ImpactMember]:
    batch_size = 500
    subscribers = (
        _segment_query(db, campaign)
        .options(joinedload(Subscriber.reseller))
        .yield_per(batch_size)
    )
    for batch in batched(subscribers, batch_size):
        candidates = _project_audience_candidates(
            db, campaign=campaign, subscribers=list(batch)
        )
        historical = {
            subscriber_id
            for (subscriber_id,) in db.query(CampaignRecipient.subscriber_id)
            .filter(CampaignRecipient.campaign_id == campaign.id)
            .filter(CampaignRecipient.step_id.is_(None))
            .filter(
                CampaignRecipient.subscriber_id.in_(
                    item.subscriber.id for item in candidates
                )
            )
            .filter(
                or_(
                    CampaignRecipient.status != CampaignRecipientStatus.pending.value,
                    CampaignRecipient.attempt_count != 0,
                    CampaignRecipient.last_attempt_at.is_not(None),
                )
            )
        }
        for candidate in candidates:
            if candidate.subscriber.id not in historical:
                yield _ImpactMember(
                    candidate.subscriber.id,
                    candidate.address,
                    None,
                    candidate.blocked_reason is None,
                )


def _schedule_preview(
    db: Session,
    *,
    campaign: Campaign,
    scheduled_at: datetime,
    members: Iterable[_ImpactMember] | None = None,
) -> CampaignImpactPreview:
    blocker = None
    if _audience_rebuild_required(campaign):
        blocker = _AUDIENCE_REBUILD_MESSAGE
    elif scheduled_at.utcoffset() is None or scheduled_at <= _now():
        blocker = "Choose a future scheduled time with a timezone."
    elif campaign.sending_started_at is not None or campaign.status in {
        CampaignStatus.sending.value,
        CampaignStatus.completed.value,
        CampaignStatus.canceled.value,
    }:
        blocker = "This campaign cannot be scheduled in its current status."
    elif not resolve_boolean(db, SettingDomain.comms, "campaign_processing_enabled"):
        blocker = "Scheduled campaign admission is disabled."

    return _impact_preview(
        db,
        campaign=campaign,
        action="schedule",
        requested_scope=(
            scheduled_at.astimezone(UTC).isoformat()
            if scheduled_at.utcoffset() is not None
            else scheduled_at.isoformat()
        ),
        members=(
            members
            if members is not None
            else _schedule_impact_members(db, campaign=campaign)
        )
        if blocker is None
        else (),
        blocker=blocker,
    )


def preview_campaign_schedule(
    db: Session,
    *,
    campaign_id: UUID,
    scheduled_at: datetime,
    actor: AuditActor | None = None,
) -> CampaignImpactPreview:
    return _issue_confirmation(
        db,
        _schedule_preview(
            db, campaign=_campaign_or_404(db, campaign_id), scheduled_at=scheduled_at
        ),
        actor=actor,
    )


def _preview_conflict() -> DomainError:
    return DomainError(
        code="campaign_preview_changed",
        message="The campaign or its impact changed. Review a fresh preview before confirming.",
        retryable=False,
    )


def _require_unstarted_campaign(campaign: Campaign | CampaignDetailRead) -> None:
    if campaign.sending_started_at is not None or campaign.status not in {
        CampaignStatus.draft.value,
        CampaignStatus.paused.value,
    }:
        raise DomainError(
            code="campaign_edit_unavailable",
            message="Only unstarted drafts and paused campaigns can be edited. Pause a scheduled campaign first.",
            retryable=False,
        )


def _require_pause_or_cancel(
    campaign: Campaign | CampaignDetailRead, *, proposed_status: str
) -> None:
    allowed_sources = {CampaignStatus.scheduled.value}
    if proposed_status == CampaignStatus.canceled.value:
        if campaign.campaign_type == CampaignType.nurture.value:
            allowed_sources.add(CampaignStatus.completed.value)
        allowed_sources.update(
            {
                CampaignStatus.draft.value,
                CampaignStatus.sending.value,
                CampaignStatus.paused.value,
                CampaignStatus.failed.value,
            }
        )
    if campaign.status not in allowed_sources or (
        proposed_status == CampaignStatus.paused.value
        and campaign.sending_started_at is not None
    ):
        raise DomainError(
            code="campaign_transition_unavailable",
            message="This action is unavailable from the campaign's current status.",
            retryable=False,
        )


def _campaign_sendable(campaign: Campaign | CampaignDetailRead) -> bool:
    return campaign.status not in {
        CampaignStatus.canceled.value,
        CampaignStatus.completed.value,
    }


def _staff_send_blocker(campaign: Campaign, *, now: datetime) -> str | None:
    if not _staff_send_state_allowed(campaign):
        return "This campaign cannot be sent manually in its current status."
    if not within_send_window(campaign, now):
        return "This campaign is outside its send window."
    return None


def _staff_send_state_allowed(campaign: Campaign | CampaignDetailRead) -> bool:
    return campaign.scheduled_at is None and campaign.status in {
        CampaignStatus.draft.value,
        CampaignStatus.sending.value,
    }


@dataclass(frozen=True, slots=True)
class CampaignStaffActions:
    edit: bool
    edit_steps: bool
    send: bool
    pause: bool
    cancel: bool


def staff_campaign_actions(campaign: CampaignDetailRead) -> CampaignStaffActions:
    """Evaluate the same transition preconditions the write owner enforces."""
    try:
        _require_unstarted_campaign(campaign)
        edit = True
    except DomainError:
        edit = False

    def transition_allowed(status: CampaignStatus) -> bool:
        try:
            _require_pause_or_cancel(campaign, proposed_status=status)
        except DomainError:
            return False
        return True

    return CampaignStaffActions(
        edit=edit,
        edit_steps=edit and campaign.campaign_type == CampaignType.nurture.value,
        send=_staff_send_state_allowed(campaign),
        pause=transition_allowed(CampaignStatus.paused),
        cancel=transition_allowed(CampaignStatus.canceled),
    )


def _confirmation_mac(
    db: Session, *, actor: AuditActor, fingerprint: str, expiry: str
) -> str:
    material = json.dumps(("campaign-review-v1", actor.actor_id, fingerprint, expiry))
    return hmac.new(
        jwt_secret(db).encode(), material.encode(), hashlib.sha256
    ).hexdigest()


def _issue_confirmation(
    db: Session, preview: CampaignImpactPreview, *, actor: AuditActor | None
) -> CampaignImpactPreview:
    if actor is None or preview.confirmation_token is None:
        return preview
    expiry = f"{int((_now() + _PREVIEW_TTL).timestamp()):016x}"
    signature = _confirmation_mac(
        db, actor=actor, fingerprint=preview.confirmation_token, expiry=expiry
    )
    return replace(preview, confirmation_token=expiry + signature)


def _verify_confirmation(
    db: Session, preview: CampaignImpactPreview, token: str, *, actor: AuditActor | None
) -> None:
    fingerprint = preview.confirmation_token
    if fingerprint is None:
        raise _preview_conflict()
    if actor is None:
        if not secrets.compare_digest(fingerprint.encode(), token.encode()):
            raise _preview_conflict()
        return
    if re.fullmatch(r"[0-9a-f]{80}", token) is None:
        raise _preview_conflict()
    expiry, signature = token[:16], token[16:]
    now = int(_now().timestamp())
    if not now < int(expiry, 16) <= now + int(_PREVIEW_TTL.total_seconds()):
        raise _preview_conflict()
    if not secrets.compare_digest(
        _confirmation_mac(db, actor=actor, fingerprint=fingerprint, expiry=expiry),
        signature,
    ):
        raise _preview_conflict()


def campaign_delivery_allowed(db: Session, *, notification: Notification) -> bool:
    """Lock the campaign and subscriber until transport admission is recorded."""
    if notification.event_type != "campaign.send":
        return True
    record = db.execute(
        select(Campaign, CampaignRecipient)
        .join(CampaignRecipient, CampaignRecipient.campaign_id == Campaign.id)
        .where(CampaignRecipient.notification_id == notification.id)
        .with_for_update(of=Campaign)
        .execution_options(populate_existing=True)
    ).one_or_none()
    if record is None:
        return False
    campaign, recipient = record
    if not campaign.is_active or campaign.status in {
        CampaignStatus.canceled.value,
        CampaignStatus.paused.value,
    }:
        return False
    subscriber = db.scalar(
        select(Subscriber)
        .where(Subscriber.id == recipient.subscriber_id)
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    )
    if subscriber is None or not subscriber.marketing_opt_in:
        return False
    address, _ = _recipient_address(campaign, subscriber)
    return (
        subscriber.id == notification.subscriber_id
        and address == notification.recipient
        and _campaign_recipient_blocker(subscriber, notification.recipient, set())
        is None
        and communication_eligibility.admit_campaign_address(
            db,
            channel=notification.channel,
            address=notification.recipient,
            category=notification.category,
        )
    )


def send_campaign_batch(
    db: Session,
    campaign_id: str | UUID,
    *,
    batch_size: int = 100,
    now: datetime | None = None,
    confirmation_token: str | None = None,
    require_review: bool = False,
    review_actor: AuditActor | None = None,
    nurture: bool | None = None,
) -> CampaignSendResult:
    campaign = _campaign_for_update_or_404(db, campaign_id)
    _validate_campaign_values(campaign)
    current_time = now or _now()
    if not _campaign_sendable(campaign):
        raise CampaignStateConflict("Campaign is not sendable")
    if require_review or confirmation_token is not None:
        if confirmation_token is None or _staff_send_blocker(
            campaign, now=current_time
        ):
            raise _preview_conflict()
    if _audience_rebuild_required(campaign):
        raise _preview_conflict()
    recipients = _pending_campaign_recipients(
        db,
        campaign_id=campaign.id,
        batch_size=batch_size,
        nurture=False if require_review or confirmation_token is not None else nurture,
    )
    campaign_steps = list_campaign_steps(db, campaign.id)
    sender: tuple[dict[str, object], str | None] | None = None
    approved: set[UUID] | None = None
    if confirmation_token is not None:
        members = _pending_impact(db, campaign=campaign, recipients=recipients)
        if any(member.eligible for member in members):
            sender = _sender_delivery_metadata(db, campaign)
        _verify_confirmation(
            db,
            _send_preview(
                db,
                campaign=campaign,
                batch_size=batch_size,
                members=members,
                additional_pending=_additional_pending(
                    db, campaign.id, len(recipients)
                ),
                verified_sender=sender,
                verified_steps=campaign_steps,
            ),
            confirmation_token,
            actor=review_actor,
        )
        approved = {member.reference for member in members if member.eligible}
    elif recipients:
        sender = _sender_delivery_metadata(db, campaign)
    if review_actor is not None:
        campaign.metadata_ = {**(campaign.metadata_ or {}), _STAFF_BATCH_ONLY: True}
    if campaign.sending_started_at is None:
        campaign.sending_started_at = current_time
    campaign.status = CampaignStatus.sending.value

    # Re-check suppression at send time, not just at audience-build time: an
    # unsubscribe can land in between, and a suppressed address must never be
    # handed to the transport.
    destinations = [
        (recipient, *_current_destination(campaign, recipient))
        for recipient in recipients
    ]
    blocked = _blocked_addresses(
        db,
        channel=campaign.channel,
        addresses=[address for _, address, _ in destinations],
    )
    steps = {step.id: step for step in campaign_steps}
    delivery_metadata, from_address = sender or ({}, None)

    queued = sent = failed = skipped = suppressed = 0
    for recipient, address, email in destinations:
        blocker = (
            _campaign_recipient_blocker(recipient.subscriber, address, blocked)
            if address is not None
            else "destination_changed_or_missing"
        )
        if blocker == "suppressed":
            recipient.status = CampaignRecipientStatus.suppressed.value
            recipient.suppressed_at = current_time
            recipient.failed_reason = "Address is on the campaign suppression list"
            suppressed += 1
            continue
        if blocker:
            recipient.status = CampaignRecipientStatus.skipped.value
            recipient.failed_reason = blocker
            skipped += 1
            continue
        if approved is not None and recipient.id not in approved:
            recipient.status = CampaignRecipientStatus.suppressed.value
            recipient.suppressed_at = current_time
            recipient.failed_reason = "Not eligible in the confirmed send preview"
            suppressed += 1
            continue

        assert address is not None
        recipient.address = address
        recipient.email = email
        recipient.attempt_count += 1
        recipient.last_attempt_at = current_time
        rendered = _render_message_for_recipient(
            db,
            campaign,
            recipient,
            delivery_metadata=delivery_metadata,
            from_address=from_address,
            step=steps.get(recipient.step_id) if recipient.step_id else None,
        )
        channel = NotificationChannel(campaign.channel)
        result = submit(
            db,
            CommunicationIntent(
                subscriber_id=recipient.subscriber_id,
                event_type="campaign.send",
                category=MARKETING_CATEGORY,
                communication_class=CommunicationClass.marketing,
                subject=rendered.subject,
                body=rendered.body_text or rendered.body_html,
                channels=(channel,),
                include_reseller=False,
                persist_policy_suppressions=False,
                recipients={channel: recipient.address},
                metadata=rendered.metadata,
                dedupe_key=f"campaign:recipient:{recipient.id}",
            ),
        )
        notification = next(
            (
                item
                for item in result.queued
                if item.audience_type == "subscriber"
                and item.status == NotificationStatus.queued
            ),
            None,
        )
        if notification is None:
            recipient.failed_reason = ",".join(result.suppressed) or "policy_suppressed"
            if result.suppressed:
                recipient.status = CampaignRecipientStatus.suppressed.value
                recipient.suppressed_at = current_time
                suppressed += 1
            else:
                recipient.status = CampaignRecipientStatus.skipped.value
                skipped += 1
        else:
            conversation = _conversation_for_recipient(
                db, campaign=campaign, recipient=recipient, now=current_time
            )
            recipient.conversation_id = conversation.id
            message = team_inbox_campaigns.record_campaign_message(
                db,
                conversation=conversation,
                channel_type=campaign.channel,
                notification_id=notification.id,
                subject=rendered.subject,
                body=rendered.body_html or rendered.body_text,
                from_address=rendered.from_address,
                to_address=recipient.address,
                metadata=rendered.metadata,
            )
            recipient.notification_id = notification.id
            recipient.message_id = message.id
            recipient.status = CampaignRecipientStatus.queued.value
            queued += 1

    # Sessions run with autoflush=False, so the per-recipient status changes
    # above are still pending in the identity map. Flush before the aggregate
    # queries below, otherwise the counters and the completion check both read
    # the pre-send state and the campaign never leaves `sending`.
    db.flush()

    _refresh_counts(db, campaign)
    outstanding = (
        db.query(CampaignRecipient)
        .filter(CampaignRecipient.campaign_id == campaign.id)
        .filter(
            CampaignRecipient.status.in_(
                [
                    CampaignRecipientStatus.pending.value,
                    CampaignRecipientStatus.queued.value,
                ]
            )
        )
        .count()
    )
    completed = outstanding == 0
    if completed:
        campaign.status = CampaignStatus.completed.value
        campaign.completed_at = current_time
    db.flush()
    return CampaignSendResult(
        campaign_id=campaign.id,
        queued=queued,
        sent=sent,
        failed=failed,
        skipped=skipped,
        completed=completed,
        suppressed=suppressed,
    )


def _refresh_counts(db: Session, campaign: Campaign) -> None:
    counts = Counter(
        status
        for (status,) in db.query(CampaignRecipient.status)
        .filter(CampaignRecipient.campaign_id == campaign.id)
        .all()
    )
    campaign.total_recipients = sum(counts.values()) - sum(
        counts.get(status, 0) for status in TERMINAL_RECIPIENT_STATUSES
    )
    campaign.sent_count = counts.get(CampaignRecipientStatus.sent.value, 0)
    campaign.delivered_count = counts.get(CampaignRecipientStatus.delivered.value, 0)
    campaign.failed_count = counts.get(CampaignRecipientStatus.failed.value, 0)
    campaign.opened_count = counts.get(CampaignRecipientStatus.opened.value, 0)
    campaign.clicked_count = counts.get(CampaignRecipientStatus.clicked.value, 0)


def refresh_campaign_delivery_state(db: Session, campaign_id: UUID) -> None:
    """Refresh campaign counters and completion after an outbox delivery."""
    db.flush()
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        return
    _refresh_counts(db, campaign)
    outstanding = (
        db.query(CampaignRecipient.id)
        .filter(CampaignRecipient.campaign_id == campaign.id)
        .filter(
            CampaignRecipient.status.in_(
                [
                    CampaignRecipientStatus.pending.value,
                    CampaignRecipientStatus.queued.value,
                ]
            )
        )
        .first()
    )
    if outstanding is None and campaign.status == CampaignStatus.sending.value:
        campaign.status = CampaignStatus.completed.value
        campaign.completed_at = _now()
    db.flush()


def process_due_campaigns(
    db: Session, *, now: datetime | None = None, limit: int = 20
) -> dict[str, int]:
    current_time = now or _now()
    campaigns = (
        db.query(Campaign)
        .filter(Campaign.is_active.is_(True))
        .filter(
            or_(
                and_(
                    Campaign.status == CampaignStatus.scheduled.value,
                    Campaign.scheduled_at.is_not(None),
                    Campaign.scheduled_at <= current_time,
                ),
                and_(
                    Campaign.status == CampaignStatus.sending.value,
                    or_(
                        Campaign.metadata_[_STAFF_BATCH_ONLY].as_boolean().is_not(True),
                        select(CampaignRecipient.id)
                        .where(
                            CampaignRecipient.campaign_id == Campaign.id,
                            CampaignRecipient.step_id.is_not(None),
                            CampaignRecipient.status
                            == CampaignRecipientStatus.pending.value,
                        )
                        .exists(),
                    ),
                ),
            )
        )
        .order_by(Campaign.scheduled_at.asc())
        .limit(limit)
        .with_for_update(skip_locked=True)
        .all()
    )
    built = queued = sent = failed = deferred = 0
    for campaign in campaigns:
        # Outside its send window the campaign simply stays `scheduled` and is
        # picked up by a later beat.
        if not within_send_window(campaign, current_time):
            deferred += 1
            continue
        was_scheduled = campaign.status == CampaignStatus.scheduled.value
        try:
            with db.begin_nested():
                if was_scheduled:
                    reviewed_destinations = None
                    if (campaign.metadata_ or {}).get(_FROZEN_SCHEDULE):
                        reviewed_destinations = {
                            recipient.subscriber_id: recipient.address
                            for recipient in _pending_campaign_recipients(
                                db, campaign_id=campaign.id
                            )
                            if recipient.step_id is None
                            and recipient.address is not None
                        }
                    build_recipient_list(
                        db,
                        campaign.id,
                        reconcile_current=True,
                        reviewed_destinations=reviewed_destinations,
                    )
                only_steps = bool((campaign.metadata_ or {}).get(_STAFF_BATCH_ONLY))
                result = send_campaign_batch(
                    db,
                    campaign.id,
                    now=current_time,
                    nurture=True if only_steps else None,
                )
                queued += result.queued
                sent += result.sent
                failed += result.failed
            if was_scheduled:
                built += 1
        except Exception:
            campaign.status = CampaignStatus.failed.value
            metadata = dict(campaign.metadata_ or {})
            metadata["last_processing_error_at"] = current_time.isoformat()
            campaign.metadata_ = metadata
            failed += 1
    return {
        "campaigns": len(campaigns),
        "built": built,
        "queued": queued,
        "sent": sent,
        "failed": failed,
        "deferred": deferred,
    }


# ---------------------------------------------------------------------------
# Step sequencing
# ---------------------------------------------------------------------------


def _step_due_at(campaign: Campaign, steps: list[CampaignStep], index: int) -> datetime:
    """Absolute due time of `steps[index]`.

    `delay_days`/`delay_hours` are relative to the *previous stage*, so the
    offset from `sending_started_at` is the running sum up to and including
    this step. That keeps a sequence editable without re-basing every later step.
    """
    assert campaign.sending_started_at is not None
    offset = timedelta()
    for step in steps[: index + 1]:
        offset += timedelta(days=step.delay_days, hours=step.delay_hours)
    started = campaign.sending_started_at
    if started.tzinfo is None:
        started = started.replace(tzinfo=UTC)
    return started + offset


def materialize_step_recipients(
    db: Session,
    campaign: Campaign,
    step: CampaignStep,
    *,
    now: datetime | None = None,
) -> CampaignStepMaterializeResult:
    """Create the recipient rows for one step of a sequence.

    A step targets exactly the people the initial send actually reached — rows
    that failed, were skipped, or were suppressed do not roll forward.
    """
    current_time = now or _now()
    seeds = (
        db.query(CampaignRecipient)
        .filter(CampaignRecipient.campaign_id == campaign.id)
        .filter(CampaignRecipient.step_id.is_(None))
        .filter(
            CampaignRecipient.status.in_(
                [
                    CampaignRecipientStatus.sent.value,
                    CampaignRecipientStatus.delivered.value,
                    CampaignRecipientStatus.opened.value,
                    CampaignRecipientStatus.clicked.value,
                ]
            )
        )
        .all()
    )
    existing = {
        subscriber_id
        for (subscriber_id,) in db.query(CampaignRecipient.subscriber_id)
        .filter(CampaignRecipient.campaign_id == campaign.id)
        .filter(CampaignRecipient.step_id == step.id)
        .all()
    }
    # Consent is asked of the platform ledger, not a campaign-local table.
    blocked = _blocked_addresses(
        db,
        channel=campaign.channel,
        addresses=[seed.address for seed in seeds],
    )

    created = suppressed = 0
    for seed in seeds:
        if seed.subscriber_id in existing:
            continue
        if seed.address in blocked:
            suppressed += 1
            continue
        db.add(
            CampaignRecipient(
                campaign_id=campaign.id,
                subscriber_id=seed.subscriber_id,
                step_id=step.id,
                address=seed.address,
                email=seed.email,
                status=CampaignRecipientStatus.pending.value,
                unsubscribe_token=_new_unsubscribe_token(),
                metadata_={
                    "source": "native_campaign_step",
                    "campaign_step_index": step.step_index,
                },
            )
        )
        created += 1
    db.flush()

    metadata = dict(campaign.metadata_ or {})
    materialized = dict(metadata.get("materialized_steps") or {})
    materialized[str(step.id)] = current_time.isoformat()
    metadata["materialized_steps"] = materialized
    campaign.metadata_ = metadata
    db.flush()

    return CampaignStepMaterializeResult(
        campaign_id=campaign.id,
        step_id=step.id,
        created=created,
        suppressed=suppressed,
    )


def _step_is_materialized(db: Session, campaign: Campaign, step: CampaignStep) -> bool:
    materialized = dict((campaign.metadata_ or {}).get("materialized_steps") or {})
    return str(step.id) in materialized or (
        db.query(CampaignRecipient.id)
        .filter(CampaignRecipient.campaign_id == campaign.id)
        .filter(CampaignRecipient.step_id == step.id)
        .first()
        is not None
    )


def process_due_campaign_steps(
    db: Session, *, now: datetime | None = None, limit: int = 20
) -> dict[str, int]:
    """Advance nurture sequences: materialize and send any step that is due.

    Steps are strictly ordered — step N is never materialized before step N-1
    has been, even if its own due time has passed (e.g. after a backlog).
    """
    current_time = now or _now()
    campaigns = (
        db.query(Campaign)
        .filter(Campaign.is_active.is_(True))
        .filter(Campaign.campaign_type == CampaignType.nurture.value)
        # A sequence advances only after the notification outbox has projected
        # the previous stage to a terminal campaign state. Processing `sending`
        # campaigns would materialize a zero-recipient step while the prior
        # stage was merely queued, permanently skipping it.
        .filter(Campaign.status == CampaignStatus.completed.value)
        .filter(Campaign.sending_started_at.is_not(None))
        .order_by(Campaign.sending_started_at.asc())
        .limit(limit)
        .with_for_update(skip_locked=True)
        .all()
    )

    advanced = created = queued = sent = deferred = 0
    for campaign in campaigns:
        if not within_send_window(campaign, current_time):
            deferred += 1
            continue
        steps = [
            step for step in list_campaign_steps(db, campaign.id) if step.is_active
        ]
        for index, step in enumerate(steps):
            if _step_is_materialized(db, campaign, step):
                continue
            if current_time < _step_due_at(campaign, steps, index):
                break
            result = materialize_step_recipients(db, campaign, step, now=current_time)
            if result.created == 0:
                # Nothing to send for this step; still let the sequence advance.
                continue
            created += result.created
            advanced += 1
            campaign.status = CampaignStatus.sending.value
            campaign.completed_at = None
            send_result = send_campaign_batch(
                db, campaign.id, now=current_time, nurture=True
            )
            queued += send_result.queued
            sent += send_result.sent
            # One step per beat keeps a long backlog from firing a whole
            # sequence into a subscriber's inbox at once.
            break

    return {
        "campaigns": len(campaigns),
        "advanced": advanced,
        "created": created,
        "queued": queued,
        "sent": sent,
        "deferred": deferred,
    }


# Commit-owning entry points. The API layer must not own transaction boundaries
# (see the SOT service-ownership contract); these wrap the flush-only builders
# above so the campaign service decides when its work is durable.
def _stage_campaign_audit(
    db: Session,
    *,
    actor: AuditActor | None,
    action: str,
    entity: str,
    entity_id: UUID | str,
) -> None:
    if actor is not None:
        audit_adapter.stage(
            db=db,
            record=AuditRecord(
                action=action, entity_type=entity, entity_id=str(entity_id), actor=actor
            ),
        )


def create_campaign_committed(
    db: Session,
    payload: CampaignCreate,
    *,
    created_by_system_user_id: str | UUID | None = None,
    require_review: bool = False,
    audit_actor: AuditActor | None = None,
) -> Campaign:
    campaign = create_campaign(
        db,
        payload,
        created_by_system_user_id=created_by_system_user_id,
        require_review=require_review,
    )
    _stage_campaign_audit(
        db, actor=audit_actor, action="create", entity="campaign", entity_id=campaign.id
    )
    db.commit()
    db.refresh(campaign)
    return campaign


def update_campaign_committed(
    db: Session,
    campaign_id: str | UUID,
    payload: CampaignUpdate,
    *,
    confirmation_token: str | None = None,
    require_review: bool = False,
    audit_actor: AuditActor | None = None,
) -> Campaign:
    campaign = update_campaign(
        db,
        campaign_id,
        payload,
        confirmation_token=confirmation_token,
        require_review=require_review,
    )
    _stage_campaign_audit(
        db,
        actor=audit_actor,
        action=payload.status or "update",
        entity="campaign",
        entity_id=campaign.id,
    )
    db.commit()
    db.refresh(campaign)
    return campaign


def campaign_read(campaign: Campaign) -> CampaignRead:
    return CampaignRead(
        id=campaign.id,
        crm_campaign_id=campaign.crm_campaign_id,
        name=campaign.name,
        campaign_type=campaign.campaign_type,
        channel=campaign.channel,
        status=campaign.status,
        subject=campaign.subject,
        scheduled_at=campaign.scheduled_at,
        send_window_start_hour=campaign.send_window_start_hour,
        send_window_end_hour=campaign.send_window_end_hour,
        send_window_timezone=campaign.send_window_timezone,
        sending_started_at=campaign.sending_started_at,
        completed_at=campaign.completed_at,
        total_recipients=campaign.total_recipients,
        sent_count=campaign.sent_count,
        delivered_count=campaign.delivered_count,
        failed_count=campaign.failed_count,
        opened_count=campaign.opened_count,
        clicked_count=campaign.clicked_count,
        campaign_sender_id=campaign.campaign_sender_id,
        service_team_id=campaign.service_team_id,
        metadata=campaign.metadata_,
        created_at=campaign.created_at,
        updated_at=campaign.updated_at,
    )


_SCHEDULE_COMMAND = OwnerCommandDefinition(
    owner="communications.campaigns",
    concern="periodic campaign admission decision",
    name="schedule_campaign",
)
_SEND_COMMAND = OwnerCommandDefinition(
    owner="communications.campaigns",
    concern="campaign audience and recipient delivery state",
    name="send_campaign_batch",
)


@dataclass(frozen=True, slots=True)
class ScheduleCampaignCommand:
    campaign_id: UUID
    payload: CampaignUpdate
    confirmation_token: str | None
    audit_actor: AuditActor
    idempotency_key: str | None = None


@dataclass(frozen=True, slots=True)
class SendCampaignCommand:
    campaign_id: UUID
    batch_size: int
    confirmation_token: str | None
    audit_actor: AuditActor
    idempotency_key: str | None = None


def _staff_command_actor(actor: AuditActor) -> str:
    if (
        actor.actor_type is not AuditActorType.user
        or not actor.actor_id
        or not actor.label
    ):
        raise DomainError(
            code="communications.campaigns.staff_identity_required",
            message="Staff identity required",
            retryable=False,
        )
    return actor.actor_id


def schedule_campaign_committed(
    db: Session, *, command: ScheduleCampaignCommand
) -> CampaignRead:
    def operation() -> CampaignRead:
        replay = find_campaign_command(
            db,
            actor_id=command.audit_actor.actor_id,
            request_key=command.idempotency_key,
            inputs=(
                "schedule",
                str(command.campaign_id),
                command.payload.model_dump(mode="json", exclude_unset=True),
                command.confirmation_token,
            ),
        )
        if replay is not None and replay.original is not None:
            return CampaignRead.model_validate(replay.original)
        if command.payload.status != CampaignStatus.scheduled.value or (
            command.confirmation_token is None
        ):
            raise _preview_conflict()
        campaign = update_campaign(
            db,
            command.campaign_id,
            command.payload,
            confirmation_token=command.confirmation_token,
            require_review=True,
            review_actor=command.audit_actor,
        )
        _stage_campaign_audit(
            db,
            actor=command.audit_actor,
            action="scheduled",
            entity="campaign",
            entity_id=campaign.id,
        )
        result = campaign_read(campaign)
        if replay is not None:
            db.add(replay.receipt(result=result))
        return result

    return execute_owner_command(
        db,
        definition=_SCHEDULE_COMMAND,
        context=CommandContext.system(
            actor=_staff_command_actor(command.audit_actor),
            scope=_SCHEDULE_COMMAND.concern,
            reason="Confirm campaign schedule",
            idempotency_key=command.idempotency_key,
        ),
        operation=operation,
    )


def build_recipient_list_committed(
    db: Session,
    campaign_id: str | UUID,
    *,
    limit: int | None = None,
    require_review: bool = False,
    audit_actor: AuditActor | None = None,
) -> CampaignAudienceBuildResult:
    result = build_recipient_list(
        db, campaign_id, limit=limit, require_review=require_review
    )
    _stage_campaign_audit(
        db,
        actor=audit_actor,
        action="build_audience",
        entity="campaign",
        entity_id=campaign_id,
    )
    db.commit()
    return result


def send_campaign_batch_committed(
    db: Session, *, command: SendCampaignCommand
) -> CampaignSendResult:
    def operation() -> CampaignSendResult:
        replay = find_campaign_command(
            db,
            actor_id=command.audit_actor.actor_id,
            request_key=command.idempotency_key,
            inputs=(
                "send",
                str(command.campaign_id),
                command.batch_size,
                command.confirmation_token,
            ),
        )
        if replay is not None and replay.original is not None:
            original = CampaignSendRead.model_validate(replay.original)
            return CampaignSendResult(**original.model_dump())
        result = send_campaign_batch(
            db,
            command.campaign_id,
            batch_size=command.batch_size,
            confirmation_token=command.confirmation_token,
            require_review=True,
            review_actor=command.audit_actor,
        )
        _stage_campaign_audit(
            db,
            actor=command.audit_actor,
            action="queue",
            entity="campaign",
            entity_id=command.campaign_id,
        )
        if replay is not None:
            receipt_result = CampaignSendRead.model_validate(
                result, from_attributes=True
            )
            db.add(replay.receipt(result=receipt_result))
        return result

    return execute_owner_command(
        db,
        definition=_SEND_COMMAND,
        context=CommandContext.system(
            actor=_staff_command_actor(command.audit_actor),
            scope=_SEND_COMMAND.concern,
            reason="Confirm campaign send",
            idempotency_key=command.idempotency_key,
        ),
        operation=operation,
    )


def create_campaign_step_committed(
    db: Session,
    campaign_id: str | UUID,
    payload: CampaignStepCreate,
    *,
    require_review: bool = False,
    audit_actor: AuditActor | None = None,
) -> CampaignStep:
    step = create_campaign_step(db, campaign_id, payload, require_review=require_review)
    _stage_campaign_audit(
        db,
        actor=audit_actor,
        action="create",
        entity="campaign_step",
        entity_id=step.id,
    )
    db.commit()
    db.refresh(step)
    return step


def update_campaign_step_committed(
    db: Session,
    campaign_id: str | UUID,
    step_id: str | UUID,
    payload: CampaignStepUpdate,
    *,
    require_review: bool = False,
    audit_actor: AuditActor | None = None,
) -> CampaignStep:
    step = update_campaign_step(
        db, campaign_id, step_id, payload, require_review=require_review
    )
    _stage_campaign_audit(
        db,
        actor=audit_actor,
        action="update",
        entity="campaign_step",
        entity_id=step.id,
    )
    db.commit()
    db.refresh(step)
    return step


def delete_campaign_step_committed(
    db: Session,
    campaign_id: str | UUID,
    step_id: str | UUID,
    *,
    require_review: bool = False,
    audit_actor: AuditActor | None = None,
) -> None:
    delete_campaign_step(db, campaign_id, step_id, require_review=require_review)
    _stage_campaign_audit(
        db,
        actor=audit_actor,
        action="delete",
        entity="campaign_step",
        entity_id=step_id,
    )
    db.commit()


def create_sender_committed(
    db: Session, payload: CampaignSenderCreate, *, audit_actor: AuditActor | None = None
) -> CampaignSender:
    sender = create_sender(db, payload)
    _stage_campaign_audit(
        db,
        actor=audit_actor,
        action="create",
        entity="campaign_sender",
        entity_id=sender.id,
    )
    db.commit()
    db.refresh(sender)
    return sender


def update_sender_committed(
    db: Session,
    sender_id: str | UUID,
    payload: CampaignSenderUpdate,
    *,
    audit_actor: AuditActor | None = None,
) -> CampaignSender:
    sender = update_sender(db, sender_id, payload)
    _stage_campaign_audit(
        db,
        actor=audit_actor,
        action="update",
        entity="campaign_sender",
        entity_id=sender.id,
    )
    db.commit()
    db.refresh(sender)
    return sender


def unsubscribe_by_token_committed(
    db: Session, token: str, *, source: str = "unsubscribe_link"
) -> CommunicationSuppression:
    suppression = unsubscribe_by_token(db, token, source=source)
    db.commit()
    db.refresh(suppression)
    return suppression


def process_due_campaign_steps_committed(
    db: Session, *, now: datetime | None = None, limit: int = 20
) -> dict[str, int]:
    result = process_due_campaign_steps(db, now=now, limit=limit)
    db.commit()
    return result
