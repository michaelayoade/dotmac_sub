"""Durable admission and materialization owner for customer bulk sends.

The scoped SystemJob row is also the dispatch outbox. Broker availability is
not an admission decision: the permanent drain retries accepted work.
"""

import json
import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from typing import Literal, cast, get_args
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import bindparam, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.orm import Session

from app.models.notification import (
    Notification,
    NotificationStatus,
)
from app.models.system_job import SystemJob
from app.services.customer_bulk_message_contracts import (
    BulkHistoryReceiptEvidence,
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

_LOGGER = logging.getLogger(__name__)

JOB_TYPE = "customer_bulk_message"
OWNER = "communications.customer_bulk_messages"
CONCERN = "durable customer bulk message admission and materialization"
LEASE = timedelta(minutes=15)
MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class BulkNotificationActorsQuery:
    notification_ids: tuple[UUID, ...]


def actor_ids_for_notifications(
    db: Session, *, query: BulkNotificationActorsQuery
) -> dict[UUID, UUID]:
    """Resolve exact notification membership from durable bulk-send receipts."""
    if not query.notification_ids:
        return {}
    wanted = set(query.notification_ids)
    evidence: dict[UUID, set[UUID]] = {}
    candidates: Iterable[tuple[object, object, object]]
    if db.get_bind().dialect.name == "postgresql":
        statement = text(
            """
            SELECT member.value AS notification_id, j.owner_actor_id AS actor_id,
                   j.payload_json->>'actor_id' AS receipt_actor_id
            FROM system_jobs j
            CROSS JOIN LATERAL json_array_elements_text(
                CASE WHEN json_typeof(j.payload_json->'counts'->'notification_ids') = 'array'
                     THEN j.payload_json->'counts'->'notification_ids'
                     ELSE CAST('[]' AS json) END
            ) member(value)
            WHERE j.job_type = :job_type AND member.value IN :notification_ids
            """
        ).bindparams(bindparam("notification_ids", expanding=True))
        rows = db.execute(
            statement,
            {
                "job_type": JOB_TYPE,
                "notification_ids": [str(item) for item in wanted],
            },
        ).mappings()
        candidates = (
            (
                row["notification_id"],
                row["actor_id"],
                row["receipt_actor_id"],
            )
            for row in rows
        )
    else:
        # SQLite is the non-authoritative fast unit lane.
        jobs = db.query(SystemJob).filter(SystemJob.job_type == JOB_TYPE).all()
        parsed: list[tuple[str, str | None, object]] = []
        for job in jobs:
            payload = job.payload_json
            if not isinstance(payload, dict):
                continue
            counts = payload.get("counts")
            if not isinstance(counts, dict):
                continue
            notification_ids = counts.get("notification_ids")
            if not isinstance(notification_ids, list):
                continue
            parsed.extend(
                (notification_id, job.owner_actor_id, payload.get("actor_id"))
                for notification_id in notification_ids
                if isinstance(notification_id, str)
            )
        candidates = iter(parsed)
    for raw_notification_id, raw_actor_id, receipt_actor_id in candidates:
        if not raw_actor_id or raw_actor_id != receipt_actor_id:
            continue
        try:
            notification_id = UUID(str(raw_notification_id))
            actor_id = UUID(str(raw_actor_id))
        except (TypeError, ValueError):
            continue
        if notification_id in wanted:
            evidence.setdefault(notification_id, set()).add(actor_id)
    return {
        notification_id: next(iter(actor_ids))
        for notification_id, actor_ids in evidence.items()
        if len(actor_ids) == 1
    }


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
    list_query: ListQuery = field(default_factory=build_recipient_query)


@dataclass(frozen=True)
class BulkHistoryDetailPage:
    summary: BulkHistoryRow
    recipients: tuple[BulkRecipientOutcome, ...]
    preparation_error: str | None
    list_query: ListQuery
    page_meta: PageMeta


# Only fixed SQL fragments are composed below. All request values are bound.
# The unfiltered-status path pages receipts BEFORE expanding recipient evidence.
_HISTORY_SCOPE_SQL = """
WITH scoped AS (
    SELECT j.id AS record_id, j.job_id AS request_id, j.payload_json AS payload,
           j.created_at, t.name AS template_name, j.owner_actor_id AS sender_ref,
           COALESCE(NULLIF(btrim(u.display_name), ''),
                    NULLIF(btrim(concat_ws(' ', u.first_name, u.last_name)), '')) AS sender_name,
           substring(COALESCE(j.payload_json->>'accepted_at',''),1,19) || '.' ||
           rpad(COALESCE(substring(j.payload_json->>'accepted_at' FROM '[.]([0-9]+)'),''),6,'0') AS initiated_key,
           COALESCE(
             json_typeof(j.payload_json->'counts'->'notification_ids') = 'array'
             AND j.payload_json->>'state' IN ('accepted','preparing','queued','failed')
             AND j.payload_json->'spec'->>'template_id' ~ :uuid_pattern
             AND j.payload_json->'spec'->>'channel' IN ('email','sms','push','whatsapp')
             AND j.payload_json->>'request_id' = j.job_id
             AND j.payload_json->>'actor_id' = j.owner_actor_id, false
           ) AS basic_valid
    FROM system_jobs j
    LEFT JOIN notification_templates t ON t.id = CASE
      WHEN j.payload_json->'spec'->>'template_id' ~ :uuid_pattern
      THEN CAST(j.payload_json->'spec'->>'template_id' AS uuid) END
    LEFT JOIN system_users u ON u.id = CASE
      WHEN j.owner_actor_id ~ :uuid_pattern THEN CAST(j.owner_actor_id AS uuid) END
    WHERE j.job_type = :job_type
      AND (:request_id = '' OR j.job_id = :request_id OR j.id = CAST(NULLIF(:request_id,'') AS uuid))
      AND (:channel = '' OR j.payload_json->'spec'->>'channel' = :channel)
      AND (:date_from = '' OR substring(j.payload_json->>'accepted_at',1,10) >= :date_from)
      AND (:date_to = '' OR substring(j.payload_json->>'accepted_at',1,10) <= :date_to)
      AND (:search = '' OR strpos(lower(COALESCE(t.name, '') || ' ' || j.job_id || ' ' ||
           COALESCE(j.payload_json->'spec'->>'template_id','')), lower(:search)) > 0)
)
"""
_RECEIPT_PAGE_SQL = """, selected AS MATERIALIZED (
    SELECT * FROM scoped ORDER BY initiated_key DESC, request_id DESC LIMIT :limit OFFSET :offset
)
"""
_ALL_SCOPED_SQL = ", selected AS MATERIALIZED (SELECT * FROM scoped) "
_RECIPIENT_EVIDENCE_SQL = """
, membership AS (
    SELECT DISTINCT s.request_id, link.value AS notification_ref
    FROM selected s CROSS JOIN LATERAL json_array_elements_text(
      CASE WHEN json_typeof(s.payload->'counts'->'notification_ids') = 'array'
           THEN s.payload->'counts'->'notification_ids' ELSE CAST('[]' AS json) END
    ) link(value)
), observed AS (
    SELECT m.request_id, m.notification_ref, n.id AS notification_id, n.recipient,
           n.sent_at,
           COALESCE(CAST(n.audience_id AS text), CAST(n.subscriber_id AS text),
                    lower(btrim(n.recipient)), 'missing:' || m.notification_ref) AS identity,
           CASE WHEN n.status = 'failed' AND n.send_at IS NOT NULL THEN 'retrying'
                WHEN n.status IN ('failed','bounced') THEN 'failed'
                WHEN n.status = 'submitted' THEN 'awaiting_confirmation'
                WHEN n.status = 'delivered' THEN 'delivered'
                WHEN n.status = 'sending' THEN 'sending'
                WHEN n.status = 'queued' THEN 'queued' ELSE 'canceled' END AS outcome,
           CASE WHEN n.status = 'delivered' THEN 0
                WHEN n.status = 'sending' THEN 1
                WHEN n.status = 'failed' AND n.send_at IS NOT NULL THEN 2
                WHEN n.status = 'queued' THEN 3
                WHEN n.status = 'submitted' THEN 4
                WHEN n.status IN ('failed','bounced') THEN 5 ELSE 6 END AS priority
    FROM membership m LEFT JOIN notifications n ON n.id = CASE
      WHEN m.notification_ref ~ :uuid_pattern THEN CAST(m.notification_ref AS uuid) END
), ranked AS (
    SELECT observed.*, row_number() OVER (
      PARTITION BY request_id, identity ORDER BY priority, notification_id
    ) AS recipient_rank FROM observed
), winners AS MATERIALIZED (
    SELECT * FROM ranked WHERE recipient_rank = 1
), stats AS (
    SELECT request_id,
           count(*) FILTER (WHERE notification_id IS NULL) AS missing,
           count(*) FILTER (WHERE notification_id IS NOT NULL AND outcome='delivered') AS delivered,
           count(*) FILTER (WHERE notification_id IS NOT NULL AND outcome='failed') AS failed,
           count(*) FILTER (WHERE notification_id IS NOT NULL AND outcome IN
             ('queued','sending','retrying','awaiting_confirmation')) AS pending,
           count(*) FILTER (WHERE notification_id IS NOT NULL AND outcome='canceled') AS canceled,
           count(*) FILTER (WHERE notification_id IS NOT NULL AND outcome IN ('sending','retrying')) AS active,
           count(*) FILTER (WHERE notification_id IS NOT NULL AND outcome='queued') AS queued,
           count(*) FILTER (WHERE notification_id IS NOT NULL AND outcome='awaiting_confirmation') AS submitted,
           count(notification_id) AS recipient_count, min(sent_at) AS first_sent_at
    FROM winners GROUP BY request_id
), summaries AS (
    SELECT s.*, COALESCE(a.missing,0) AS missing,
           COALESCE(a.delivered,0) AS delivered, COALESCE(a.failed,0) AS failed,
           COALESCE(a.pending,0) AS pending, COALESCE(a.canceled,0) AS canceled,
           a.first_sent_at,
           CASE WHEN NOT s.basic_valid OR COALESCE(a.missing,0)>0 THEN 'incomplete_evidence'
                WHEN s.payload->>'state'='failed' THEN 'failed'
                WHEN s.payload->>'state' IN ('accepted','preparing') THEN 'preparing'
                WHEN a.active>0 THEN 'sending' WHEN a.queued>0 THEN 'queued'
                WHEN a.submitted>0 THEN 'awaiting_confirmation'
                WHEN a.failed>0 AND a.delivered>0 THEN 'completed_with_failures'
                WHEN a.failed>0 THEN 'failed' WHEN a.canceled>0 THEN 'completed_with_failures'
                WHEN a.recipient_count>0 THEN 'completed' ELSE 'no_deliveries' END AS history_state
    FROM selected s LEFT JOIN stats a USING (request_id)
)
"""
_SUMMARY_COLUMNS_SQL = """
SELECT p.record_id, p.request_id, p.created_at, p.template_name,
       p.sender_ref, p.sender_name, p.basic_valid,
       p.missing, p.delivered, p.failed, p.pending, p.canceled, p.first_sent_at,
       p.initiated_key,
       json_build_object(
          'request_id',p.payload->>'request_id',
          'template_id',p.payload->'spec'->>'template_id',
          'channel',p.payload->'spec'->>'channel',
          'accepted_at',p.payload->>'accepted_at',
          'state',p.payload->>'state',
          'matched_count',p.payload->'counts'->'matched_count',
          'suppressed_count',p.payload->'counts'->'suppressed_count',
          'skipped_count',p.payload->'counts'->'skipped_count'
       ) AS receipt_evidence,
       p.history_state, p.payload->>'error' AS preparation_error,
       times.last_delivered_at
"""
_SUMMARY_FROM_SQL = """
FROM paged p LEFT JOIN LATERAL (
  SELECT max(confirmation.occurred_at) AS last_delivered_at FROM winners w
  CROSS JOIN LATERAL (
    SELECT min(d.occurred_at) AS occurred_at FROM notification_deliveries d
    WHERE d.notification_id=w.notification_id AND d.status='delivered' AND d.is_active
  ) confirmation
  WHERE w.request_id=p.request_id AND w.outcome='delivered'
) times ON true ORDER BY p.initiated_key DESC, p.request_id DESC
"""
_SUMMARY_TIME_SQL = "".join((_SUMMARY_COLUMNS_SQL, _SUMMARY_FROM_SQL))
_UUID_PATTERN = (
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def _history_params(
    *, query: ListQuery, request_id: UUID | None = None
) -> dict[str, str | int]:
    return {
        "job_type": JOB_TYPE,
        "request_id": str(request_id) if request_id else "",
        "uuid_pattern": _UUID_PATTERN,
        "search": query.search or "",
        "channel": query.filter_value("channel") or "",
        "date_from": query.filter_value("date_from") or "",
        "date_to": query.filter_value("date_to") or "",
        "status": query.filter_value("status") or "",
        "offset": query.offset,
        "limit": query.per_page,
    }


def _history_record(record: RowMapping) -> dict[str, object]:
    """Normalize DB result keys at the persistence boundary before validation."""
    return {str(key): value for key, value in record.items()}


def _history_summary(record: Mapping[str, object]) -> BulkHistoryRow:
    """Validate persistence evidence for one row; never poison another receipt."""
    try:
        reference = UUID(str(record["request_id"]))
    except ValueError:
        reference = UUID(str(record["record_id"]))
    sender_ref = record.get("sender_ref")
    try:
        sender_id = UUID(str(sender_ref)) if sender_ref else None
    except ValueError:
        sender_id = None
    sender_name = record.get("sender_name")
    canonical_sender_name = (
        sender_name.strip()
        if isinstance(sender_name, str) and sender_name.strip()
        else None
    )
    try:
        receipt = BulkHistoryReceiptEvidence.model_validate(record["receipt_evidence"])
    except ValidationError:
        _LOGGER.warning(
            "bulk_history_incomplete_evidence",
            extra={"request_id": str(reference), "evidence_error": "invalid_receipt"},
        )
        return BulkHistoryRow(
            request_id=reference,
            sender_id=sender_id,
            sender_name=canonical_sender_name,
            template_id=None,
            template_name="Invalid bulk-send receipt",
            channel=None,
            requested_at=cast(datetime, record["created_at"]),
            status=BulkHistoryState.incomplete_evidence,
            recipients=None,
            delivered=None,
            failed=None,
            pending=None,
            suppressed=None,
            skipped=None,
            canceled=None,
            evidence_error="invalid_receipt",
        )
    incomplete = int(cast(int, record["missing"])) > 0 or not record["basic_valid"]
    evidence_error: Literal["missing_notifications", "invalid_receipt"] | None = (
        "missing_notifications"
        if int(cast(int, record["missing"])) > 0
        else "invalid_receipt"
        if incomplete
        else None
    )
    if incomplete:
        _LOGGER.warning(
            "bulk_history_incomplete_evidence",
            extra={
                "request_id": str(reference),
                "evidence_error": evidence_error,
            },
        )
    return BulkHistoryRow(
        request_id=reference,
        sender_id=sender_id,
        sender_name=canonical_sender_name,
        template_id=receipt.template_id,
        template_name=str(record["template_name"] or "Unavailable template"),
        channel=receipt.channel,
        requested_at=receipt.accepted_at,
        status=BulkHistoryState.incomplete_evidence
        if incomplete
        else BulkHistoryState(str(record["history_state"])),
        recipients=receipt.matched_count,
        delivered=None if incomplete else int(cast(int, record["delivered"])),
        failed=None if incomplete else int(cast(int, record["failed"])),
        pending=None if incomplete else int(cast(int, record["pending"])),
        canceled=None if incomplete else int(cast(int, record["canceled"])),
        suppressed=receipt.suppressed_count,
        skipped=receipt.skipped_count,
        evidence_error=evidence_error,
        first_sent_at=None
        if incomplete
        else cast(datetime | None, record["first_sent_at"]),
        last_delivered_at=None
        if incomplete
        else cast(datetime | None, record["last_delivered_at"]),
    )


def _sql_join(*parts: str) -> str:
    """Compose only module-owned SQL fragments; request data uses bind parameters."""
    return "".join(parts)


def history(db: Session, *, query: BulkHistoryQuery) -> BulkHistoryPage:
    list_query = query.list_query
    if list_query.definition != BULK_HISTORY_LIST:
        raise _error("invalid_command", "Invalid bulk history list definition.")
    params = _history_params(query=list_query)
    status_filter = bool(list_query.filter_value("status"))
    count_sql = _sql_join(
        _HISTORY_SCOPE_SQL,
        _sql_join(
            _ALL_SCOPED_SQL,
            _RECIPIENT_EVIDENCE_SQL,
            " SELECT count(*) FROM summaries WHERE history_state=:status",
        )
        if status_filter
        else " SELECT count(*) FROM scoped",
    )
    total = db.scalar(text(count_sql), params) or 0
    meta = PageMeta.from_query(list_query, total)
    normalized = list_query.with_page(meta.page)
    params["offset"] = normalized.offset
    if status_filter:
        sql = _sql_join(
            _HISTORY_SCOPE_SQL,
            _ALL_SCOPED_SQL,
            _RECIPIENT_EVIDENCE_SQL,
            """
        , paged AS MATERIALIZED (SELECT * FROM summaries WHERE history_state=:status
            ORDER BY initiated_key DESC, request_id DESC LIMIT :limit OFFSET :offset)
        """,
            _SUMMARY_TIME_SQL,
        )
    else:
        sql = _sql_join(
            _HISTORY_SCOPE_SQL,
            _RECEIPT_PAGE_SQL,
            _RECIPIENT_EVIDENCE_SQL,
            ", paged AS (SELECT * FROM summaries) ",
            _SUMMARY_TIME_SQL,
        )
    records = db.execute(text(sql), params).mappings().all()
    return BulkHistoryPage(
        rows=tuple(_history_summary(_history_record(record)) for record in records),
        list_query=normalized,
        page_meta=meta,
        refreshed_at=datetime.now(UTC),
    )


_DETAIL_FILTER_SQL = """ notification_id IS NOT NULL
AND (:recipient_search='' OR strpos(lower(recipient),lower(:recipient_search))>0)
AND (:recipient_status='' OR outcome=:recipient_status) """


def history_detail(
    db: Session, *, query: BulkHistoryDetailQuery
) -> BulkHistoryDetailPage:
    list_query = query.list_query
    if list_query.definition != BULK_RECIPIENT_LIST:
        raise _error("invalid_command", "Invalid bulk recipient list definition.")
    params = _history_params(
        query=build_history_query(),
        request_id=query.request_id,
    )
    params.update(
        {
            "recipient_search": list_query.search or "",
            "recipient_status": list_query.filter_value("status") or "",
        }
    )
    ctes = _sql_join(_HISTORY_SCOPE_SQL, _ALL_SCOPED_SQL, _RECIPIENT_EVIDENCE_SQL)
    summary_sql = _sql_join(
        ctes,
        ", paged AS (SELECT * FROM summaries) ",
        _SUMMARY_COLUMNS_SQL,
        ", (SELECT count(*) FROM winners WHERE ",
        _DETAIL_FILTER_SQL,
        ") AS filtered_total ",
        _SUMMARY_FROM_SQL,
    )
    record = db.execute(text(summary_sql), params).mappings().one_or_none()
    if record is None:
        raise _error("not_found", "Bulk send request not found.")
    summary = _history_summary(_history_record(record))
    meta = PageMeta.from_query(list_query, int(record["filtered_total"]))
    normalized = list_query.with_page(meta.page)
    params.update({"offset": normalized.offset, "limit": normalized.per_page})
    order = "DESC" if list_query.sort_dir == "desc" else "ASC"
    recipient_sql = _sql_join(
        ctes,
        ", recipient_page AS MATERIALIZED (SELECT * FROM winners WHERE ",
        _DETAIL_FILTER_SQL,
        " ORDER BY lower(recipient) ",
        order,
        ", notification_id ",
        order,
        " LIMIT :limit OFFSET :offset) ",
        """
    SELECT p.notification_id, p.recipient, p.outcome AS status, p.sent_at,
           CASE WHEN p.outcome='failed' THEN n.last_error END AS failure_reason,
           confirmed.delivered_at
    FROM recipient_page p JOIN notifications n ON n.id=p.notification_id
    LEFT JOIN LATERAL (
        SELECT min(d.occurred_at) AS delivered_at FROM notification_deliveries d
        WHERE d.notification_id=p.notification_id AND d.status='delivered' AND d.is_active
    ) confirmed ON true ORDER BY lower(p.recipient) """,
        order,
        ", p.notification_id ",
        order,
    )
    rows = db.execute(text(recipient_sql), params).mappings().all()
    preparation_error = record["preparation_error"]
    return BulkHistoryDetailPage(
        summary=summary,
        recipients=tuple(BulkRecipientOutcome.model_validate(row) for row in rows),
        preparation_error=preparation_error
        if isinstance(preparation_error, str)
        else None,
        list_query=normalized,
        page_meta=meta,
    )
