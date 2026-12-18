"""Read-only customer notification history and staff attribution projection."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from sqlalchemy import String, Text, and_, func, literal, or_, select, union_all
from sqlalchemy import cast as sql_cast
from sqlalchemy.orm import Session

from app.models.communication_log import CommunicationLog
from app.models.notification import Notification, NotificationChannel
from app.models.subscriber import Subscriber
from app.models.team_inbox import InboxMessage, InboxMessageDirection
from app.services import customer_bulk_messages, staff_provisioning


class CustomerNotificationSource(StrEnum):
    notification = "notification"
    historical = "historical"


@dataclass(frozen=True)
class CustomerNotificationHistoryQuery:
    customer_id: UUID
    page: int = 1
    page_size: int = 10

    def __post_init__(self) -> None:
        if self.page < 1 or not 1 <= self.page_size <= 50:
            raise ValueError("Invalid customer notification history page")


@dataclass(frozen=True)
class CustomerNotificationHistoryRow:
    id: UUID
    source: CustomerNotificationSource
    channel: str
    direction: str
    status: str
    recipient: str | None
    subject: str | None
    body: str | None
    occurred_at: datetime
    staff_name: str | None


@dataclass(frozen=True)
class CustomerNotificationHistoryPage:
    total: int
    page: int
    rows: tuple[CustomerNotificationHistoryRow, ...]


def _notification_staff_names(
    db: Session, notification_ids: tuple[UUID, ...]
) -> dict[UUID, str]:
    if not notification_ids:
        return {}
    evidence: dict[UUID, set[UUID]] = {}
    bulk_actors = customer_bulk_messages.actor_ids_for_notifications(
        db,
        query=customer_bulk_messages.BulkNotificationActorsQuery(
            notification_ids=notification_ids
        ),
    )
    for notification_id, actor_id in bulk_actors.items():
        evidence.setdefault(notification_id, set()).add(actor_id)
    messages = (
        db.query(InboxMessage)
        .filter(
            InboxMessage.notification_id.in_(notification_ids),
            InboxMessage.direction == InboxMessageDirection.outbound.value,
        )
        .all()
    )
    for message in messages:
        raw_actor_id = (message.metadata_ or {}).get("sent_by_person_id")
        try:
            parsed_actor_id = UUID(str(raw_actor_id)) if raw_actor_id else None
        except (TypeError, ValueError):
            parsed_actor_id = None
        if parsed_actor_id is not None and message.notification_id is not None:
            evidence.setdefault(message.notification_id, set()).add(parsed_actor_id)
    unambiguous = {
        notification_id: next(iter(actor_ids))
        for notification_id, actor_ids in evidence.items()
        if len(actor_ids) == 1
    }
    identities = {
        identity.user_id: identity.display_name
        for identity in staff_provisioning.resolve_staff_display_identities(
            db,
            query=staff_provisioning.StaffDisplayIdentityQuery(
                user_ids=frozenset(unambiguous.values())
            ),
        ).identities
    }
    return {
        notification_id: name
        for notification_id, actor_id in unambiguous.items()
        if (name := identities.get(actor_id)) is not None
    }


def _unique_customer_email(db: Session, customer_id: UUID) -> str | None:
    """Permit address fallback only when the canonical address is unambiguous."""
    customer = db.get(Subscriber, customer_id)
    email = (customer.email if customer is not None else "").strip().lower()
    if not email:
        return None
    owners = (
        db.query(Subscriber.id)
        .filter(func.lower(func.trim(Subscriber.email)) == email)
        .limit(2)
        .all()
    )
    return email if len(owners) == 1 and owners[0][0] == customer_id else None


def list_customer_notification_history(
    db: Session, *, query: CustomerNotificationHistoryQuery
) -> CustomerNotificationHistoryPage:
    customer_id, page, page_size = query.customer_id, query.page, query.page_size
    notification_scope = Notification.subscriber_id == customer_id
    email = _unique_customer_email(db, customer_id)
    if email is not None:
        notification_scope = or_(
            notification_scope,
            and_(
                Notification.subscriber_id.is_(None),
                Notification.audience_type.is_(None),
                Notification.channel == NotificationChannel.email,
                func.lower(func.trim(Notification.recipient)) == email,
            ),
        )
    current = select(
        Notification.id.label("id"),
        literal("notification").label("source"),
        sql_cast(Notification.channel, String(40)).label("channel"),
        literal("outbound").label("direction"),
        sql_cast(Notification.status, String(40)).label("status"),
        Notification.recipient.label("recipient"),
        Notification.subject.label("subject"),
        sql_cast(literal(None), Text).label("body"),
        func.coalesce(Notification.sent_at, Notification.created_at).label(
            "occurred_at"
        ),
    ).where(Notification.is_active.is_(True), notification_scope)
    historical = select(
        CommunicationLog.id.label("id"),
        literal("historical").label("source"),
        sql_cast(CommunicationLog.channel, String(40)).label("channel"),
        sql_cast(CommunicationLog.direction, String(40)).label("direction"),
        sql_cast(CommunicationLog.status, String(40)).label("status"),
        CommunicationLog.recipient.label("recipient"),
        CommunicationLog.subject.label("subject"),
        CommunicationLog.body.label("body"),
        func.coalesce(CommunicationLog.sent_at, CommunicationLog.created_at).label(
            "occurred_at"
        ),
    ).where(CommunicationLog.subscriber_id == customer_id)
    history = union_all(current, historical).subquery()
    total = db.scalar(select(func.count()).select_from(history)) or 0
    visible_page = min(page, max(1, (total + page_size - 1) // page_size))
    rows = db.execute(
        select(history)
        .order_by(history.c.occurred_at.desc(), history.c.id.desc())
        .limit(page_size)
        .offset((visible_page - 1) * page_size)
    ).all()
    notification_ids = tuple(
        row.id
        for row in rows
        if row.source == CustomerNotificationSource.notification
        and row.channel in {"email", "whatsapp"}
    )
    staff_names = _notification_staff_names(db, notification_ids)
    return CustomerNotificationHistoryPage(
        total=total,
        page=visible_page,
        rows=tuple(
            CustomerNotificationHistoryRow(
                id=row.id,
                source=CustomerNotificationSource(row.source),
                channel=row.channel,
                direction=row.direction,
                status=row.status,
                recipient=row.recipient,
                subject=row.subject,
                body=row.body,
                occurred_at=row.occurred_at,
                staff_name=staff_names.get(row.id),
            )
            for row in rows
        ),
    )
