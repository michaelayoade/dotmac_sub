"""Fast unit evidence only; SQLite fixtures are not deployed-schema acceptance."""

from datetime import UTC, date, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.notification import (
    DeliveryStatus,
    Notification,
    NotificationChannel,
    NotificationDelivery,
    NotificationStatus,
    NotificationTemplate,
)
from app.models.system_job import SystemJob
from app.services import customer_bulk_messages as owner
from app.services.customer_bulk_message_contracts import (
    BulkHistoryState,
    BulkMessageCounts,
    BulkMessageSpec,
    BulkSendReceipt,
    BulkSendState,
)
from app.services.domain_errors import DomainError

NOW = datetime(2026, 12, 16, 10, tzinfo=UTC)


def seed(
    db: Session, actor: UUID, states: tuple[NotificationStatus, ...]
) -> BulkSendReceipt:
    template = NotificationTemplate(
        id=uuid4(),
        name="Maintenance",
        code=str(uuid4()),
        channel=NotificationChannel.email,
        body="Test",
    )
    db.add(template)
    db.flush()
    notifications = tuple(
        Notification(
            id=uuid4(),
            template_id=template.id,
            channel=NotificationChannel.email,
            recipient=f"person{index}@example.test",
            status=state,
            send_at=NOW if state == NotificationStatus.failed else None,
            sent_at=NOW if state == NotificationStatus.delivered else None,
        )
        for index, state in enumerate(states)
    )
    db.add_all(notifications)
    db.flush()
    receipt = BulkSendReceipt(
        request_id=uuid4(),
        actor_id=actor,
        fingerprint="test",
        spec=BulkMessageSpec(channel="email", template_id=template.id),
        state=BulkSendState.queued,
        accepted_at=NOW,
        counts=BulkMessageCounts(
            matched_count=len(states),
            queued_count=len(states),
            notification_ids=tuple(item.id for item in notifications),
        ),
    )
    db.add(
        SystemJob(
            job_type=owner.JOB_TYPE,
            job_id=str(receipt.request_id),
            owner_actor_id=str(actor),
            status="queued",
            payload_json=receipt.model_dump(mode="json"),
        )
    )
    db.flush()
    return receipt


def test_mixed_outcomes_keep_retryable_failures_pending(db_session: Session) -> None:
    actor = uuid4()
    receipt = seed(
        db_session,
        actor,
        (
            NotificationStatus.delivered,
            NotificationStatus.failed,
            NotificationStatus.bounced,
            NotificationStatus.submitted,
            NotificationStatus.queued,
        ),
    )
    result = owner.history_detail(
        db=db_session,
        query=owner.BulkHistoryDetailQuery(
            request_id=receipt.request_id, actor_id=actor
        ),
    )
    assert (
        result.summary.delivered,
        result.summary.failed,
        result.summary.pending,
    ) == (1, 1, 3)
    assert result.summary.status == BulkHistoryState.sending
    assert result.summary.last_delivered_at is None
    assert result.recipients[1].status == "retrying"


def test_delivery_timestamp_requires_confirmed_observation(db_session: Session) -> None:
    actor = uuid4()
    receipt = seed(db_session, actor, (NotificationStatus.delivered,))
    identifier = receipt.counts.notification_ids[0]
    db_session.add(
        NotificationDelivery(
            notification_id=identifier,
            status=DeliveryStatus.delivered,
            occurred_at=NOW,
            is_active=True,
        )
    )
    db_session.flush()
    result = owner.history_detail(
        db=db_session,
        query=owner.BulkHistoryDetailQuery(
            request_id=receipt.request_id, actor_id=actor
        ),
    )
    assert result.summary.last_delivered_at.replace(tzinfo=UTC) == NOW
    assert result.summary.status == BulkHistoryState.completed


def test_retry_attempts_do_not_duplicate_recipients(db_session: Session) -> None:
    actor = uuid4()
    receipt = seed(
        db_session, actor, (NotificationStatus.delivered, NotificationStatus.bounced)
    )
    first, second = (
        db_session.get(Notification, identifier)
        for identifier in receipt.counts.notification_ids
    )
    assert first is not None and second is not None
    second.recipient = first.recipient.upper()
    db_session.flush()
    result = owner.history_detail(
        db=db_session,
        query=owner.BulkHistoryDetailQuery(
            request_id=receipt.request_id, actor_id=actor
        ),
    )
    assert (
        result.summary.delivered,
        result.summary.failed,
        len(result.recipients),
    ) == (1, 0, 1)


def test_history_is_actor_scoped_and_cross_actor_detail_is_hidden(
    db_session: Session,
) -> None:
    receipt = seed(db_session, uuid4(), (NotificationStatus.queued,))
    actor = uuid4()
    result = owner.history(
        db=db_session,
        query=owner.BulkHistoryQuery(
            actor_id=actor, list_query=owner.build_history_query()
        ),
    )
    assert not result.rows
    with pytest.raises(DomainError, match="not found"):
        owner.history_detail(
            db=db_session,
            query=owner.BulkHistoryDetailQuery(
                request_id=receipt.request_id, actor_id=actor
            ),
        )


def test_filtering_precedes_pagination_and_clamps_page(db_session: Session) -> None:
    actor = uuid4()
    seed(db_session, actor, (NotificationStatus.submitted,))
    receipt = seed(db_session, actor, (NotificationStatus.delivered,))
    result = owner.history(
        db=db_session,
        query=owner.BulkHistoryQuery(
            actor_id=actor,
            list_query=owner.build_history_query(
                search="Maintenance",
                status=BulkHistoryState.completed,
                date_from=date(2026, 12, 16),
                date_to=date(2026, 12, 16),
                page=99,
            ),
        ),
    )
    assert result.page_meta.total_items == 1
    assert result.page_meta.page == 1
    assert result.rows[0].request_id == receipt.request_id
    assert "status=completed" in result.list_query.url("/history", page=1)


def test_missing_linked_delivery_fails_closed(db_session: Session) -> None:
    actor = uuid4()
    receipt = seed(db_session, actor, ())
    job = db_session.query(SystemJob).filter_by(job_id=str(receipt.request_id)).one()
    changed = receipt.model_copy(
        update={"counts": BulkMessageCounts(notification_ids=(uuid4(),))}
    )
    job.payload_json = changed.model_dump(mode="json")
    db_session.flush()
    with pytest.raises(DomainError, match="missing"):
        owner.history_detail(
            db=db_session,
            query=owner.BulkHistoryDetailQuery(
                request_id=receipt.request_id, actor_id=actor
            ),
        )


def test_inverted_dates_are_rejected() -> None:
    with pytest.raises(DomainError):
        owner.build_history_query(
            date_from=date(2026, 12, 17), date_to=date(2026, 12, 16)
        )


@pytest.mark.parametrize("page_name", ["bulk_history.html", "bulk_history_detail.html"])
def test_history_templates_render_escaped_recipient_data(
    db_session: Session, page_name: str
) -> None:
    from jinja2 import (
        ChoiceLoader,
        DictLoader,
        Environment,
        FileSystemLoader,
        select_autoescape,
    )

    actor = uuid4()
    receipt = seed(db_session, actor, (NotificationStatus.queued,))
    notification = db_session.get(Notification, receipt.counts.notification_ids[0])
    assert notification is not None
    notification.recipient = "<script>alert(1)</script>"
    db_session.flush()
    detail = owner.history_detail(
        db=db_session,
        query=owner.BulkHistoryDetailQuery(
            request_id=receipt.request_id, actor_id=actor
        ),
    )
    history = owner.history(
        db=db_session,
        query=owner.BulkHistoryQuery(
            actor_id=actor, list_query=owner.build_history_query()
        ),
    )
    env = Environment(
        loader=ChoiceLoader(
            [
                DictLoader({"layouts/admin.html": "{% block content %}{% endblock %}"}),
                FileSystemLoader("templates"),
            ]
        ),
        autoescape=select_autoescape(),
    )
    env.filters["app_datetime"] = lambda value, fmt, fallback="": (
        value.strftime(fmt) if value else fallback
    )
    html = env.get_template("admin/notifications/" + page_name).render(
        history=history,
        detail=detail,
        statuses=tuple(BulkHistoryState),
        recipient_statuses=owner.BULK_RECIPIENT_STATUSES,
    )
    assert 'aria-label="Breadcrumb"' in html
    assert "<script>alert(1)</script>" not in html
    if page_name == "bulk_history_detail.html":
        assert "&lt;script&gt;" in html
        assert 'name="search"' in html and 'name="status"' in html
        assert 'aria-label="Recipient pagination"' in html
        assert html.index("</table>") < html.index('id="recipient-per-page"')
    else:
        assert "Not confirmed" in html
        assert html.index("</table>") < html.index('id="bulk-history-per-page"')
        assert 'name="per_page" value="25"' in html


def test_recipient_filters_paginate_without_changing_send_totals(
    db_session: Session,
) -> None:
    actor = uuid4()
    receipt = seed(
        db_session,
        actor,
        (NotificationStatus.queued,) * 17 + (NotificationStatus.delivered,) * 10,
    )
    first = owner.history_detail(
        db=db_session,
        query=owner.BulkHistoryDetailQuery(
            request_id=receipt.request_id,
            actor_id=actor,
            list_query=owner.build_recipient_query(
                search="PERSON", status="queued", per_page=10
            ),
        ),
    )
    second = owner.history_detail(
        db=db_session,
        query=owner.BulkHistoryDetailQuery(
            request_id=receipt.request_id,
            actor_id=actor,
            list_query=owner.build_recipient_query(
                search="PERSON", status="queued", per_page=10, page=2
            ),
        ),
    )
    assert first.summary == second.summary
    assert (
        first.summary.recipients,
        first.summary.delivered,
        first.summary.pending,
    ) == (27, 10, 17)
    assert first.page_meta.total_items == second.page_meta.total_items == 17
    assert len(first.recipients) == 10
    assert len(second.recipients) == 7
    assert not (
        {row.notification_id for row in first.recipients}
        & {row.notification_id for row in second.recipients}
    )
    assert all(row.status == "queued" for row in first.recipients + second.recipients)
    assert first.page_meta.has_next and second.page_meta.has_previous
    url = first.list_query.url("/details", page=2)
    assert "search=PERSON" in url and "status=queued" in url and "per_page=10" in url
    assert first.list_query.with_filters({"status": "delivered"}).page == 1
    assert second.list_query.with_per_page(25).page == 1
    descending = owner.history_detail(
        db=db_session,
        query=owner.BulkHistoryDetailQuery(
            request_id=receipt.request_id,
            actor_id=actor,
            list_query=first.list_query.with_sort("recipient", "desc"),
        ),
    )
    addresses = [item.recipient.casefold() for item in descending.recipients]
    assert addresses == sorted(addresses, reverse=True)
    assert descending.summary == first.summary


def test_recipient_filtered_empty_results_and_out_of_range_page(
    db_session: Session,
) -> None:
    actor = uuid4()
    receipt = seed(db_session, actor, (NotificationStatus.queued,) * 12)
    last = owner.history_detail(
        db=db_session,
        query=owner.BulkHistoryDetailQuery(
            request_id=receipt.request_id,
            actor_id=actor,
            list_query=owner.build_recipient_query(page=999, per_page=10),
        ),
    )
    assert last.page_meta.page == 2 and len(last.recipients) == 2
    empty = owner.history_detail(
        db=db_session,
        query=owner.BulkHistoryDetailQuery(
            request_id=receipt.request_id,
            actor_id=actor,
            list_query=owner.build_recipient_query(
                search="missing", status="failed", page=999
            ),
        ),
    )
    assert empty.page_meta.page == 1 and empty.page_meta.total_items == 0
    assert not empty.recipients
    assert empty.summary.recipients == 12


def test_recipient_query_rejects_wrong_list_contract(db_session: Session) -> None:
    actor = uuid4()
    receipt = seed(db_session, actor, ())
    with pytest.raises(DomainError, match="Invalid bulk recipient"):
        owner.history_detail(
            db=db_session,
            query=owner.BulkHistoryDetailQuery(
                request_id=receipt.request_id,
                actor_id=actor,
                list_query=owner.build_history_query(),
            ),
        )
