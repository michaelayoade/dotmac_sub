"""Durable admission and materialization owner for customer bulk sends.

The scoped SystemJob row is also the dispatch outbox. Broker availability is
not an admission decision: the permanent drain retries accepted work.
"""

import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from typing import Literal, get_args
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.notification import (
    DeliveryStatus,
    Notification,
    NotificationDelivery,
    NotificationStatus,
    NotificationTemplate,
)
from app.models.system_job import SystemJob
from app.services.customer_bulk_message_contracts import (
    BulkHistoryDetail,
    BulkHistoryRow,
    BulkHistoryState,
    BulkMessageChannel,
    BulkMessageEvaluation,
    BulkMessageSpec,
    BulkRecipientOutcome,
    BulkRecipientStatus,
    BulkSendReceipt,
    BulkSendState,
    BulkSendStatus,
)
from app.services.domain_errors import DomainError
from app.services.events import emit_event
from app.services.events.types import EventType
from app.services.list_query import (
    ListDefinition,
    ListFieldDefinition,
    ListQuery,
    PageMeta,
)
from app.services.owner_commands import (
    CommandContext,
    OwnerCommandDefinition,
    execute_owner_command,
)

JOB_TYPE = "customer_bulk_message"
OWNER = "communications.customer_bulk_messages"
CONCERN = "durable customer bulk message admission and materialization"
LEASE = timedelta(minutes=15)
MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class AcceptBulkMessageCommand:
    context: CommandContext
    request_id: UUID
    actor_id: UUID
    spec: BulkMessageSpec


@dataclass(frozen=True)
class ProcessBulkMessageCommand:
    context: CommandContext
    request_id: UUID
    attempt: int | None = None


@dataclass(frozen=True)
class RecordBulkMessageFailureCommand:
    context: CommandContext
    request_id: UUID
    attempt: int
    retryable: bool
    message: str


@dataclass(frozen=True)
class BulkMessageStatusQuery:
    request_id: UUID
    actor_id: UUID


@dataclass(frozen=True)
class DueBulkMessagesQuery:
    now: datetime
    limit: int = 20


def _definition(name: str) -> OwnerCommandDefinition:
    return OwnerCommandDefinition(owner=OWNER, concern=CONCERN, name=name)


def _error(suffix: str, message: str) -> DomainError:
    return DomainError(code=f"{OWNER}.{suffix}", message=message, retryable=False)


def _receipt(row: SystemJob) -> BulkSendReceipt:
    return BulkSendReceipt.model_validate(row.payload_json)


def _store(db: Session, row: SystemJob, receipt: BulkSendReceipt) -> None:
    row.payload_json = receipt.model_dump(mode="json")
    row.status = receipt.state.value
    row.error = receipt.error
    row.updated_at = datetime.now(UTC)
    db.flush()
    emit_event(
        db,
        EventType.customer_bulk_message_changed,
        {
            "request_id": str(receipt.request_id),
            "state": receipt.state.value,
            "attempt": receipt.attempts,
            "schema_version": 1,
        },
        actor=str(receipt.actor_id),
        record_only=True,
    )


def _locked(db: Session, request_id: UUID) -> SystemJob | None:
    return db.scalar(
        select(SystemJob)
        .where(SystemJob.job_type == JOB_TYPE, SystemJob.job_id == str(request_id))
        .with_for_update(skip_locked=True)
    )


def _spec_fingerprint(spec: BulkMessageSpec) -> str:
    payload = spec.model_dump(mode="json")
    selection = payload.get("selection")
    if isinstance(selection, dict):
        filters = selection.get("filters")
        if isinstance(filters, dict) and filters.get("region_id") == "":
            # Keep receipts accepted before region_id joined the typed contract
            # replayable when the customer list has no region filter.
            filters.pop("region_id")
    return sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def accept(db: Session, *, command: AcceptBulkMessageCommand) -> BulkSendReceipt:
    def operation() -> BulkSendReceipt:
        if not command.spec.confirmed or command.spec.preview_only:
            raise _error(
                "invalid_command", "Preview and confirm the message before sending."
            )
        # Replay is checked before re-evaluating current audience or template facts.
        fingerprint = _spec_fingerprint(command.spec)
        now = datetime.now(UTC)
        candidate = BulkSendReceipt(
            request_id=command.request_id,
            actor_id=command.actor_id,
            fingerprint=fingerprint,
            spec=command.spec,
            accepted_at=now,
        )
        # Existing migrated uniqueness arbitrates simultaneous HTTP retries.
        db.execute(
            insert(SystemJob)
            .values(
                job_type=JOB_TYPE,
                job_id=str(command.request_id),
                status="accepted",
                owner_actor_id=str(command.actor_id),
                queued_at=now,
                payload_json=candidate.model_dump(mode="json"),
            )
            .on_conflict_do_nothing(index_elements=["job_type", "job_id"])
        )
        row = db.scalar(
            select(SystemJob)
            .where(
                SystemJob.job_type == JOB_TYPE,
                SystemJob.job_id == str(command.request_id),
            )
            .with_for_update()
        )
        if row is None:
            raise _error("not_found", "Bulk send request not found.")
        receipt = _receipt(row)
        if receipt.actor_id != command.actor_id:
            raise _error("not_found", "Bulk send request not found.")
        if receipt.fingerprint != fingerprint:
            raise _error(
                "idempotency_conflict",
                "This send reference was used for a different message.",
            )
        if receipt.counts.matched_count:
            return receipt
        from app.services.customer_bulk_message_evaluation import preview_bulk_message

        counts = preview_bulk_message(db=db, spec=command.spec)
        receipt = receipt.model_copy(update={"counts": counts})
        _store(db, row, receipt)
        return receipt

    return execute_owner_command(
        db,
        definition=_definition("accept"),
        context=command.context,
        operation=operation,
    )


def claim(db: Session, *, command: ProcessBulkMessageCommand) -> BulkSendReceipt | None:
    def operation() -> BulkSendReceipt | None:
        row = _locked(db, command.request_id)
        if row is None:
            return None
        receipt = _receipt(row)
        now = datetime.now(UTC)
        if receipt.state in {BulkSendState.queued, BulkSendState.failed}:
            return None
        started = row.started_at
        if started is not None and started.tzinfo is None:
            started = started.replace(tzinfo=UTC)
        due = row.queued_at
        if due is not None and due.tzinfo is None:
            due = due.replace(tzinfo=UTC)
        if (
            receipt.state == BulkSendState.preparing
            and started
            and started > now - LEASE
        ):
            return None
        if receipt.state == BulkSendState.accepted and due and due > now:
            return None
        if receipt.attempts >= MAX_ATTEMPTS:
            receipt = receipt.model_copy(
                update={
                    "state": BulkSendState.failed,
                    "error": "Recipient preparation stopped after repeated worker failures.",
                }
            )
            row.completed_at = now
            _store(db, row, receipt)
            return None
        receipt = receipt.model_copy(
            update={"state": BulkSendState.preparing, "attempts": receipt.attempts + 1}
        )
        row.started_at = now
        _store(db, row, receipt)
        return receipt

    return execute_owner_command(
        db,
        definition=_definition("claim"),
        context=command.context,
        operation=operation,
    )


def materialize(
    db: Session, *, command: ProcessBulkMessageCommand
) -> BulkSendReceipt | None:
    def operation() -> BulkSendReceipt | None:
        row = _locked(db, command.request_id)
        if row is None:
            return None
        receipt = _receipt(row)
        if (
            receipt.state != BulkSendState.preparing
            or receipt.attempts != command.attempt
        ):
            return None
        from app.services.customer_bulk_message_evaluation import (
            materialize_bulk_message,
        )

        counts = materialize_bulk_message(db=db, spec=receipt.spec)
        receipt = receipt.model_copy(
            update={"state": BulkSendState.queued, "counts": counts, "error": None}
        )
        row.completed_at = datetime.now(UTC)
        _store(db, row, receipt)
        return receipt

    return execute_owner_command(
        db,
        definition=_definition("materialize"),
        context=command.context,
        operation=operation,
    )


def record_failure(db: Session, *, command: RecordBulkMessageFailureCommand) -> None:
    def operation() -> None:
        row = _locked(db, command.request_id)
        if row is None:
            return
        receipt = _receipt(row)
        if (
            receipt.state != BulkSendState.preparing
            or receipt.attempts != command.attempt
        ):
            return
        retry = command.retryable and receipt.attempts < MAX_ATTEMPTS
        receipt = receipt.model_copy(
            update={
                "state": BulkSendState.accepted if retry else BulkSendState.failed,
                "error": command.message,
            }
        )
        row.queued_at = datetime.now(UTC) + timedelta(minutes=receipt.attempts)
        if not retry:
            row.completed_at = datetime.now(UTC)
        _store(db, row, receipt)

    execute_owner_command(
        db,
        definition=_definition("record_failure"),
        context=command.context,
        operation=operation,
    )


@dataclass(frozen=True)
class ImmediateBulkMessageCommand:
    """Compatibility command for existing internal callers; HTTP uses receipts."""

    context: CommandContext
    spec: BulkMessageSpec


def materialize_immediate(
    db: Session, *, command: ImmediateBulkMessageCommand
) -> BulkMessageEvaluation:
    from app.services.customer_bulk_message_evaluation import evaluate_bulk_message

    def operation() -> BulkMessageEvaluation:
        return evaluate_bulk_message(db=db, spec=command.spec)

    return execute_owner_command(
        db,
        definition=_definition("materialize_immediate"),
        context=command.context,
        operation=operation,
    )


def due_requests(db: Session, *, query: DueBulkMessagesQuery) -> tuple[UUID, ...]:
    rows = db.scalars(
        select(SystemJob.job_id)
        .where(
            SystemJob.job_type == JOB_TYPE,
            or_(
                (SystemJob.status == "accepted") & (SystemJob.queued_at <= query.now),
                (SystemJob.status == "preparing")
                & (SystemJob.started_at <= query.now - LEASE),
            ),
        )
        .order_by(SystemJob.queued_at)
        .limit(min(max(query.limit, 1), 100))
    ).all()
    return tuple(UUID(value) for value in rows)


def status(db: Session, *, query: BulkMessageStatusQuery) -> BulkSendStatus:
    row = db.scalar(
        select(SystemJob).where(
            SystemJob.job_type == JOB_TYPE,
            SystemJob.job_id == str(query.request_id),
            SystemJob.owner_actor_id == str(query.actor_id),
        )
    )
    if row is None:
        raise _error("not_found", "Bulk send request not found.")
    receipt = _receipt(row)
    counts = receipt.counts
    delivered = submitted = pending = failed = canceled = 0
    if counts.notification_ids:
        groups = db.execute(
            select(Notification.status, func.count())
            .where(
                Notification.id.in_(counts.notification_ids),
            )
            .group_by(Notification.status)
        ).all()
        for delivery_state, count in groups:
            if delivery_state == NotificationStatus.delivered:
                delivered += count
            elif delivery_state == NotificationStatus.submitted:
                submitted += count
            elif delivery_state in {
                NotificationStatus.queued,
                NotificationStatus.sending,
            }:
                pending += count
            elif delivery_state == NotificationStatus.failed:
                # Failed attempts with send_at still set remain retryable.
                retrying = (
                    db.scalar(
                        select(func.count())
                        .select_from(Notification)
                        .where(
                            Notification.id.in_(counts.notification_ids),
                            Notification.status == NotificationStatus.failed,
                            Notification.send_at.is_not(None),
                        )
                    )
                    or 0
                )
                pending += retrying
                failed += count - retrying
            elif delivery_state == NotificationStatus.bounced:
                failed += count
            else:
                canceled += count
    return BulkSendStatus(
        request_id=query.request_id,
        materialization_status=receipt.state,
        matched_count=counts.matched_count,
        planned_queued_count=counts.queued_count,
        planned_suppressed_count=counts.suppressed_count,
        skipped_count=counts.skipped_count,
        delivered_count=delivered,
        submitted_count=submitted,
        pending_count=pending,
        failed_count=failed,
        canceled_count=canceled,
        error=receipt.error,
        status_url=f"/admin/customers/bulk/send-message/{query.request_id}",
    )


BULK_HISTORY_LIST = ListDefinition(
    key="customer_bulk_message_history",
    fields=(
        ListFieldDefinition("search", "Template or reference", searchable=True),
        ListFieldDefinition("requested_at", "Requested at", sortable=True),
        *(
            ListFieldDefinition(key, label, filterable=True)
            for key, label in (
                ("channel", "Channel"),
                ("status", "Status"),
                ("date_from", "From"),
                ("date_to", "To"),
            )
        ),
    ),
    default_sort="requested_at",
)


@dataclass(frozen=True)
class BulkHistoryQuery:
    actor_id: UUID
    list_query: ListQuery


@dataclass(frozen=True)
class BulkHistoryPage:
    rows: tuple[BulkHistoryRow, ...]
    list_query: ListQuery
    page_meta: PageMeta
    refreshed_at: datetime


def build_history_query(
    *,
    search: str | None = None,
    channel: BulkMessageChannel | Literal[""] | None = None,
    status: BulkHistoryState | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = 1,
    per_page: int = 25,
) -> ListQuery:
    if date_from and date_to and date_from > date_to:
        raise _error("invalid_command", "Start date must not follow end date.")
    return BULK_HISTORY_LIST.build_query(
        search=search,
        filters={
            "channel": channel,
            "status": status,
            "date_from": date_from,
            "date_to": date_to,
        },
        page=page,
        per_page=per_page,
    )


def _recipient_outcome(
    notification: Notification,
    delivered_at: datetime | None,
) -> BulkRecipientOutcome:
    state = notification.status
    delivery_status: BulkRecipientStatus
    if state == NotificationStatus.failed and notification.send_at is not None:
        delivery_status = "retrying"
    elif state in {NotificationStatus.failed, NotificationStatus.bounced}:
        delivery_status = "failed"
    elif state == NotificationStatus.submitted:
        delivery_status = "awaiting_confirmation"
    elif state == NotificationStatus.delivered:
        delivery_status = "delivered"
    elif state == NotificationStatus.sending:
        delivery_status = "sending"
    elif state == NotificationStatus.queued:
        delivery_status = "queued"
    else:
        delivery_status = "canceled"
    return BulkRecipientOutcome(
        notification_id=notification.id,
        recipient=notification.recipient,
        status=delivery_status,
        delivered_at=delivered_at,
        sent_at=notification.sent_at,
        failure_reason=notification.last_error if delivery_status == "failed" else None,
    )


def _history_state(
    receipt: BulkSendReceipt,
    outcomes: tuple[BulkRecipientOutcome, ...],
) -> BulkHistoryState:
    if receipt.state == BulkSendState.failed:
        return BulkHistoryState.failed
    if receipt.state in {BulkSendState.accepted, BulkSendState.preparing}:
        return BulkHistoryState.preparing
    states = {item.status for item in outcomes}
    if states & {"sending", "retrying"}:
        return BulkHistoryState.sending
    if "queued" in states:
        return BulkHistoryState.queued
    if "awaiting_confirmation" in states:
        return BulkHistoryState.awaiting_confirmation
    if "failed" in states:
        return (
            BulkHistoryState.completed_with_failures
            if "delivered" in states
            else BulkHistoryState.failed
        )
    if "canceled" in states:
        return BulkHistoryState.completed_with_failures
    return BulkHistoryState.completed if outcomes else BulkHistoryState.no_deliveries


def _history_details(
    db: Session,
    *,
    receipts: tuple[BulkSendReceipt, ...],
) -> tuple[BulkHistoryDetail, ...]:
    ids = {
        identifier
        for receipt in receipts
        for identifier in receipt.counts.notification_ids
    }
    notifications = (
        {
            item.id: item
            for item in db.scalars(
                select(Notification).where(Notification.id.in_(ids))
            ).all()
        }
        if ids
        else {}
    )
    delivered_times: dict[UUID, datetime] = (
        {
            identifier: occurred_at
            for identifier, occurred_at in db.execute(
                select(
                    NotificationDelivery.notification_id,
                    func.min(NotificationDelivery.occurred_at),
                )
                .where(
                    NotificationDelivery.notification_id.in_(ids),
                    NotificationDelivery.status == DeliveryStatus.delivered,
                    NotificationDelivery.is_active.is_(True),
                )
                .group_by(NotificationDelivery.notification_id)
            ).all()
        }
        if ids
        else {}
    )
    template_ids = {receipt.spec.template_id for receipt in receipts}
    names: dict[UUID, str] = (
        {
            identifier: name
            for identifier, name in db.execute(
                select(NotificationTemplate.id, NotificationTemplate.name).where(
                    NotificationTemplate.id.in_(template_ids)
                )
            ).all()
        }
        if template_ids
        else {}
    )
    result = []
    rank = {
        "delivered": 0,
        "sending": 1,
        "retrying": 2,
        "queued": 3,
        "awaiting_confirmation": 4,
        "failed": 5,
        "canceled": 6,
    }
    for receipt in receipts:
        people: dict[str, BulkRecipientOutcome] = {}
        for identifier in receipt.counts.notification_ids:
            notification = notifications.get(identifier)
            if notification is None:
                raise _error(
                    "invalid_observation", "Linked delivery evidence is missing."
                )
            identity = str(
                notification.audience_id
                or notification.subscriber_id
                or notification.recipient.strip().casefold()
            )
            outcome = _recipient_outcome(notification, delivered_times.get(identifier))
            previous = people.get(identity)
            if previous is None or rank[outcome.status] < rank[previous.status]:
                people[identity] = outcome
        outcomes = tuple(
            sorted(
                people.values(),
                key=lambda item: (item.recipient, str(item.notification_id)),
            )
        )
        sent = [item.sent_at for item in outcomes if item.sent_at is not None]
        delivered = [
            item.delivered_at
            for item in outcomes
            if item.status == "delivered" and item.delivered_at is not None
        ]
        result.append(
            BulkHistoryDetail(
                summary=BulkHistoryRow(
                    request_id=receipt.request_id,
                    template_id=receipt.spec.template_id,
                    template_name=names.get(
                        receipt.spec.template_id, "Unavailable template"
                    ),
                    channel=receipt.spec.channel,
                    requested_at=receipt.accepted_at,
                    status=_history_state(receipt, outcomes),
                    recipients=receipt.counts.matched_count,
                    delivered=sum(item.status == "delivered" for item in outcomes),
                    failed=sum(item.status == "failed" for item in outcomes),
                    pending=sum(
                        item.status
                        in {"queued", "sending", "retrying", "awaiting_confirmation"}
                        for item in outcomes
                    ),
                    canceled=sum(item.status == "canceled" for item in outcomes),
                    suppressed=receipt.counts.suppressed_count,
                    skipped=receipt.counts.skipped_count,
                    first_sent_at=min(sent) if sent else None,
                    last_delivered_at=max(delivered) if delivered else None,
                ),
                recipients=outcomes,
                preparation_error=receipt.error,
            )
        )
    return tuple(result)


def history(db: Session, *, query: BulkHistoryQuery) -> BulkHistoryPage:
    """Fresh actor-scoped projection; exact derived filtering precedes pagination.

    Receipt batches bound delivery reads. No cached counters, transport calls,
    or writes are involved; refresh deterministically rebuilds this projection.
    """
    list_query = query.list_query
    if list_query.definition != BULK_HISTORY_LIST:
        raise _error("invalid_command", "Invalid bulk history list definition.")
    statement = (
        select(SystemJob)
        .where(
            SystemJob.job_type == JOB_TYPE,
            SystemJob.owner_actor_id == str(query.actor_id),
        )
        .order_by(SystemJob.created_at.desc(), SystemJob.id.desc())
    )
    rows: list[BulkHistoryRow] = []
    offset = 0
    while True:
        jobs = db.scalars(statement.offset(offset).limit(100)).all()
        if not jobs:
            break
        for detail in _history_details(
            db=db, receipts=tuple(_receipt(job) for job in jobs)
        ):
            row = detail.summary
            if (
                list_query.search
                and list_query.search.casefold()
                not in (
                    row.template_name
                    + " "
                    + str(row.template_id)
                    + " "
                    + str(row.request_id)
                ).casefold()
            ):
                continue
            if list_query.filter_value(
                "channel"
            ) and row.channel != list_query.filter_value("channel"):
                continue
            if list_query.filter_value(
                "status"
            ) and row.status.value != list_query.filter_value("status"):
                continue
            day = row.requested_at.astimezone(UTC).date().isoformat()
            if (start := list_query.filter_value("date_from")) and day < start:
                continue
            if (end := list_query.filter_value("date_to")) and day > end:
                continue
            rows.append(row)
        offset += len(jobs)
    rows.sort(key=lambda row: (row.requested_at, str(row.request_id)), reverse=True)
    meta = PageMeta.from_query(list_query, len(rows))
    normalized = list_query.with_page(meta.page)
    return BulkHistoryPage(
        rows=tuple(rows[normalized.offset : normalized.offset + normalized.per_page]),
        list_query=normalized,
        page_meta=meta,
        refreshed_at=datetime.now(UTC),
    )


BULK_RECIPIENT_STATUSES: tuple[BulkRecipientStatus, ...] = get_args(BulkRecipientStatus)
BULK_RECIPIENT_LIST = ListDefinition(
    key="customer_bulk_message_recipients",
    fields=(
        ListFieldDefinition("search", "Recipient", searchable=True),
        ListFieldDefinition("recipient", "Recipient", sortable=True),
        ListFieldDefinition("status", "Delivery status", filterable=True),
    ),
    default_sort="recipient",
    default_sort_dir="asc",
)


def build_recipient_query(
    *,
    search: str | None = None,
    status: BulkRecipientStatus | None = None,
    page: int = 1,
    per_page: int = 25,
) -> ListQuery:
    return BULK_RECIPIENT_LIST.build_query(
        search=search,
        filters={"status": status},
        page=page,
        per_page=per_page,
    )


@dataclass(frozen=True)
class BulkHistoryDetailQuery:
    request_id: UUID
    actor_id: UUID
    list_query: ListQuery = field(default_factory=build_recipient_query)


@dataclass(frozen=True)
class BulkHistoryDetailPage:
    summary: BulkHistoryRow
    recipients: tuple[BulkRecipientOutcome, ...]
    preparation_error: str | None
    list_query: ListQuery
    page_meta: PageMeta


def history_detail(
    db: Session, *, query: BulkHistoryDetailQuery
) -> BulkHistoryDetailPage:
    row = db.scalar(
        select(SystemJob).where(
            SystemJob.job_type == JOB_TYPE,
            SystemJob.job_id == str(query.request_id),
            SystemJob.owner_actor_id == str(query.actor_id),
        )
    )
    if row is None:
        raise _error("not_found", "Bulk send request not found.")
    list_query = query.list_query
    if list_query.definition != BULK_RECIPIENT_LIST:
        raise _error("invalid_command", "Invalid bulk recipient list definition.")
    detail = _history_details(db=db, receipts=(_receipt(row),))[0]
    recipients = sorted(
        (
            item
            for item in detail.recipients
            if (
                not list_query.search
                or list_query.search.casefold() in item.recipient.casefold()
            )
            and (
                not list_query.filter_value("status")
                or item.status == list_query.filter_value("status")
            )
        ),
        key=lambda item: (item.recipient.casefold(), str(item.notification_id)),
        reverse=list_query.sort_dir == "desc",
    )
    meta = PageMeta.from_query(list_query, len(recipients))
    normalized = list_query.with_page(meta.page)
    return BulkHistoryDetailPage(
        summary=detail.summary,
        recipients=tuple(
            recipients[normalized.offset : normalized.offset + normalized.per_page]
        ),
        preparation_error=detail.preparation_error,
        list_query=normalized,
        page_meta=meta,
    )
