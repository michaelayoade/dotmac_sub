"""Typed customer bulk-message requests, receipts, and delivery projections."""

from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

BulkMessageChannel = Literal["email", "sms", "push", "whatsapp"]


class CustomerMessageFilters(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    search: str = ""
    status: str = ""
    customer_type: str = ""
    billing_mode: str = ""
    nas_id: str = ""
    pop_site_id: str = ""
    infrastructure_type: str = ""
    infrastructure_id: str = ""
    region_id: str = ""


class CustomerMessageSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    mode: Literal["selected", "filtered"]
    ids: tuple[UUID, ...] = ()
    filters: CustomerMessageFilters = Field(default_factory=CustomerMessageFilters)
    expected_count: int | None = Field(default=None, ge=0)
    expected_scope_token: str | None = None


class TemplateVariableSource(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    source: str = ""
    custom_value: str = ""


class BulkMessageSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    channel: BulkMessageChannel
    template_id: UUID
    selection: CustomerMessageSelection | None = None
    customer_ids: tuple[UUID, ...] = ()
    template_variables: dict[str, str | TemplateVariableSource] = Field(
        default_factory=dict
    )
    expected_impact_token: str = ""
    confirmed: bool = False
    preview_only: bool = False


class BulkMessageCounts(BaseModel):
    model_config = ConfigDict(frozen=True)
    matched_count: int = 0
    created_count: int = 0
    queued_count: int = 0
    suppressed_count: int = 0
    skipped_count: int = 0
    notification_ids: tuple[UUID, ...] = ()


class BulkMessageSample(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: UUID
    name: str
    account_number: str | None = None
    recipient: str | None = None
    disposition: Literal["queued", "suppressed", "skipped"] | None = None
    reason_code: str | None = None
    reason: str | None = None


class BulkMessageEvaluation(BulkMessageCounts):
    success: bool = True
    preview: bool
    scope: Literal["selected", "filtered"]
    scope_token: str
    impact_token: str
    missing_ids: tuple[UUID, ...] = ()
    suppression_counts: dict[str, int] = Field(default_factory=dict)
    suppressed: tuple[BulkMessageSample, ...] = ()
    skipped: tuple[BulkMessageSample, ...] = ()
    recipient_summary: tuple[BulkMessageSample, ...] = ()
    recipient_summary_limit: int = 10
    render_sample_count: int = 0


class BulkSendState(StrEnum):
    accepted = "accepted"
    preparing = "preparing"
    queued = "queued"
    failed = "failed"


class BulkSendReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    request_id: UUID
    actor_id: UUID
    fingerprint: str
    spec: BulkMessageSpec
    state: BulkSendState = BulkSendState.accepted
    counts: BulkMessageCounts = Field(default_factory=BulkMessageCounts)
    attempts: int = 0
    accepted_at: datetime
    error: str | None = None


class BulkSendStatus(BaseModel):
    model_config = ConfigDict(frozen=True)
    request_id: UUID
    accepted: bool = True
    materialization_status: BulkSendState
    matched_count: int
    planned_queued_count: int
    planned_suppressed_count: int
    skipped_count: int
    delivered_count: int = 0
    submitted_count: int = 0
    pending_count: int = 0
    failed_count: int = 0
    canceled_count: int = 0
    error: str | None = None
    status_url: str


class BulkHistoryState(StrEnum):
    preparing = "preparing"
    queued = "queued"
    sending = "sending"
    awaiting_confirmation = "awaiting_confirmation"
    completed = "completed"
    completed_with_failures = "completed_with_failures"
    failed = "failed"
    no_deliveries = "no_deliveries"
    incomplete_evidence = "incomplete_evidence"


BulkRecipientStatus = Literal[
    "queued",
    "sending",
    "awaiting_confirmation",
    "delivered",
    "retrying",
    "failed",
    "canceled",
]


class BulkRecipientOutcome(BaseModel):
    model_config = ConfigDict(frozen=True)
    notification_id: UUID
    recipient: str
    status: BulkRecipientStatus
    delivered_at: datetime | None = None
    sent_at: datetime | None = None
    failure_reason: str | None = None


class BulkHistoryRow(BaseModel):
    model_config = ConfigDict(frozen=True)
    request_id: UUID
    sender_id: UUID | None
    sender_name: str | None
    template_id: UUID | None
    template_name: str
    channel: BulkMessageChannel | None
    requested_at: datetime
    status: BulkHistoryState
    recipients: int | None
    delivered: int | None
    failed: int | None
    accepted: int | None
    suppressed: int | None
    skipped: int | None
    canceled: int | None
    evidence_error: Literal["missing_notifications", "invalid_receipt"] | None = None
    first_sent_at: datetime | None = None
    last_delivered_at: datetime | None = None


class BulkHistoryReceiptEvidence(BaseModel):
    """Only scalar receipt facts needed by the read projection; no recipient bags."""

    model_config = ConfigDict(frozen=True)
    request_id: UUID
    template_id: UUID
    channel: BulkMessageChannel
    accepted_at: datetime
    state: BulkSendState
    matched_count: int = Field(ge=0)
    suppressed_count: int = Field(ge=0)
    skipped_count: int = Field(ge=0)
