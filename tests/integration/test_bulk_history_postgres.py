"""Bulk history acceptance on PostgreSQL created by the real Alembic chain."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from time import perf_counter
from typing import cast
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import URL, Connection
from sqlalchemy.orm import Session
from sqlalchemy.sql import Executable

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


def test_missing_linked_delivery_isolated_to_its_receipt(db_session: Session) -> None:
    actor = uuid4()
    good = seed(db_session, actor, (NotificationStatus.queued,))
    damaged = seed(db_session, actor, ())
    job = db_session.query(SystemJob).filter_by(job_id=str(damaged.request_id)).one()
    changed = damaged.model_copy(
        update={
            "counts": BulkMessageCounts(matched_count=1, notification_ids=(uuid4(),))
        }
    )
    job.payload_json = changed.model_dump(mode="json")
    db_session.flush()
    page = owner.history(
        db=db_session,
        query=owner.BulkHistoryQuery(
            actor_id=actor, list_query=owner.build_history_query()
        ),
    )
    assert {row.request_id for row in page.rows} == {
        good.request_id,
        damaged.request_id,
    }
    bad = next(row for row in page.rows if row.request_id == damaged.request_id)
    assert bad.status == BulkHistoryState.incomplete_evidence
    assert bad.delivered is None and bad.failed is None and bad.pending is None
    detail = owner.history_detail(
        db=db_session,
        query=owner.BulkHistoryDetailQuery(
            request_id=damaged.request_id, actor_id=actor
        ),
    )
    assert detail.summary.evidence_error == "missing_notifications"
    assert not detail.recipients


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


@dataclass(frozen=True)
class _LoadSpec:
    actor: UUID
    sends: int
    recipients_per_send: int


def _seed_load(db: Session, spec: _LoadSpec) -> None:
    template = seed(db, uuid4(), ()).spec.template_id
    params = {
        "prefix": str(uuid4()),
        "template": str(template),
        "actor": str(spec.actor),
        "sends": spec.sends,
        "per_send": spec.recipients_per_send,
        "total": spec.sends * spec.recipients_per_send,
    }
    db.execute(text("SET LOCAL statement_timeout = '30s'"))
    db.execute(
        text("""
        INSERT INTO notifications (id,template_id,channel,recipient,status,retry_count,is_active,metadata,created_at,updated_at,sent_at)
        SELECT CAST(md5(:prefix || ':n:' || n) AS uuid), CAST(:template AS uuid),
               CAST('email' AS notificationchannel), 'load' || n || '@example.test',
               CAST('delivered' AS notificationstatus), 0,true,CAST('{}' AS json),now(),now(),now()
        FROM generate_series(1,:total) n
    """),
        params,
    )
    db.execute(
        text("""
        INSERT INTO notification_deliveries (id,notification_id,status,occurred_at,is_active)
        SELECT CAST(md5(:prefix || ':d:' || n || ':' || attempt) AS uuid),
               CAST(md5(:prefix || ':n:' || n) AS uuid),
               CAST(CASE WHEN attempt=3 THEN 'delivered' ELSE 'accepted' END AS deliverystatus),
               now() + attempt * interval '1 second',true
        FROM generate_series(1,:total) n CROSS JOIN generate_series(1,3) attempt
    """),
        params,
    )
    db.execute(
        text("""
        INSERT INTO system_jobs (id,job_type,job_id,status,owner_actor_id,payload_json,created_at,updated_at)
        SELECT CAST(md5(:prefix || ':j:' || j) AS uuid),'customer_bulk_message',
               CAST(CAST(md5(:prefix || ':j:' || j) AS uuid) AS text),'queued',:actor,
               json_build_object('request_id',CAST(CAST(md5(:prefix || ':j:' || j) AS uuid) AS text),
                  'actor_id',:actor,'fingerprint','load','state','queued',
                  'accepted_at',to_char(now() AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
                  'spec',json_build_object('template_id',:template,'channel','email'),
                  'counts',json_build_object('matched_count',:per_send,'created_count',:per_send,
                     'queued_count',:per_send,'suppressed_count',0,'skipped_count',0,
                     'notification_ids',(SELECT json_agg(CAST(CAST(md5(:prefix || ':n:' || n) AS uuid) AS text))
                        FROM generate_series((j-1)*:per_send+1,j*:per_send) n))),now(),now()
        FROM generate_series(1,:sends) j
    """),
        params,
    )
    for table in ("system_jobs", "notifications", "notification_deliveries"):
        db.execute(text(" ".join(("ANALYZE", table))))


@dataclass(frozen=True)
class _ReadStatement:
    sql: str
    params: Mapping[str, object]


def _plan_nodes(node: Mapping[str, object]) -> list[Mapping[str, object]]:
    result = [node]
    for child in cast(list[Mapping[str, object]], node.get("Plans", [])):
        result.extend(_plan_nodes(child))
    return result


def test_history_load_pages_evidence_before_expansion(
    db_session: Session, record_property
) -> None:
    spec = _LoadSpec(actor=uuid4(), sends=1000, recipients_per_send=100)
    _seed_load(db_session, spec)
    statements: list[_ReadStatement] = []

    def capture(
        conn: Connection,
        clause: Executable,
        multiparams: Sequence[Mapping[str, object]],
        params: Mapping[str, object],
        options: Mapping[str, object],
    ) -> None:
        if str(clause).lstrip().startswith("WITH scoped"):
            statements.append(_ReadStatement(str(clause), dict(params)))

    connection = db_session.connection()
    event.listen(connection, "before_execute", capture)
    try:
        started = perf_counter()
        page = owner.history(
            db=db_session,
            query=owner.BulkHistoryQuery(
                actor_id=spec.actor, list_query=owner.build_history_query(per_page=10)
            ),
        )
        elapsed = perf_counter() - started
    finally:
        event.remove(connection, "before_execute", capture)
    assert page.page_meta.total_items == 1000 and len(page.rows) == 10
    assert all(row.delivered == 100 for row in page.rows)
    assert len(statements) == 2
    assert "notification_deliveries" not in statements[0].sql
    plan = db_session.execute(
        text("".join(("EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) ", statements[1].sql))),
        dict(statements[1].params),
    ).scalar_one()
    nodes = _plan_nodes(plan[0]["Plan"])
    winner_plans = [node for node in nodes if node.get("Subplan Name") == "CTE winners"]
    assert winner_plans and winner_plans[0]["Actual Rows"] == 1000
    assert any(
        node.get("Index Name") == "ix_notification_deliveries_history_lookup"
        for node in nodes
    )
    filtered = owner.history(
        db=db_session,
        query=owner.BulkHistoryQuery(
            actor_id=spec.actor,
            list_query=owner.build_history_query(
                status=BulkHistoryState.completed, per_page=10
            ),
        ),
    )
    assert filtered.page_meta.total_items == 1000 and len(filtered.rows) == 10
    record_property("bulk_history_load_receipts", 1000)
    record_property("bulk_history_load_notifications", 100000)
    record_property("bulk_history_load_delivery_observations", 300000)
    record_property("bulk_history_first_page_seconds", round(elapsed, 3))
    record_property("bulk_history_first_page_plan", plan)


def test_large_send_details_return_only_the_requested_page(
    db_session: Session, record_property
) -> None:
    spec = _LoadSpec(actor=uuid4(), sends=1, recipients_per_send=10000)
    _seed_load(db_session, spec)
    page = owner.history(
        db=db_session,
        query=owner.BulkHistoryQuery(
            actor_id=spec.actor, list_query=owner.build_history_query()
        ),
    )
    started = perf_counter()
    detail = owner.history_detail(
        db=db_session,
        query=owner.BulkHistoryDetailQuery(
            request_id=page.rows[0].request_id,
            actor_id=spec.actor,
            list_query=owner.build_recipient_query(page=2, per_page=10),
        ),
    )
    assert len(detail.recipients) == 10 and detail.page_meta.total_items == 10000
    assert detail.summary.delivered == 10000
    assert not any(
        isinstance(item, Notification) for item in db_session.identity_map.values()
    )
    record_property(
        "bulk_history_large_send_detail_seconds", round(perf_counter() - started, 3)
    )


def test_malformed_receipt_does_not_hide_healthy_sends(db_session: Session) -> None:
    actor = uuid4()
    healthy = seed(db_session, actor, (NotificationStatus.queued,))
    bad = seed(db_session, actor, ())
    job = db_session.query(SystemJob).filter_by(job_id=str(bad.request_id)).one()
    job.payload_json = {
        "state": "queued",
        "counts": {"notification_ids": "broken"},
        "spec": {"template_id": "bad"},
    }
    db_session.flush()
    page = owner.history(
        db=db_session,
        query=owner.BulkHistoryQuery(
            actor_id=actor, list_query=owner.build_history_query()
        ),
    )
    assert any(row.request_id == healthy.request_id for row in page.rows)
    damaged = next(row for row in page.rows if row.evidence_error == "invalid_receipt")
    detail = owner.history_detail(
        db=db_session,
        query=owner.BulkHistoryDetailQuery(
            request_id=damaged.request_id, actor_id=actor
        ),
    )
    assert detail.summary.status == BulkHistoryState.incomplete_evidence
    assert detail.summary.delivered is None


_HISTORY_INDEX_SHAPES = {
    "ix_system_jobs_bulk_history_scope": ("job_type", "owner_actor_id"),
    "ix_notification_deliveries_history_lookup": (
        "notification_id",
        "status",
        "is_active",
        "occurred_at",
    ),
}


def test_fresh_migrated_head_has_valid_history_indexes(db_session: Session) -> None:
    for name, columns in _HISTORY_INDEX_SHAPES.items():
        state = db_session.execute(
            text("""
            SELECT i.indisvalid,i.indisready,i.indisunique,
                ARRAY(SELECT pg_get_indexdef(i.indexrelid,n,true)
                      FROM generate_series(1,i.indnkeyatts) n) AS columns
            FROM pg_index i WHERE i.indexrelid=to_regclass(:name)
        """),
            {"name": "public." + name},
        ).one()
        assert state[0] and state[1] and not state[2]
        assert tuple(state[3]) == columns


def test_predecessor_upgrade_preserves_receipts(
    cloned_database: Callable[[str], URL],
) -> None:
    import psycopg
    from alembic.config import Config

    from alembic import command

    target = cloned_database("714_ncc_filing_profiles")
    dsn = target.set(drivername="postgresql").render_as_string(hide_password=False)
    # The historical baseline builds CURRENT metadata. Remove only these two
    # new indexes from this disposable clone to recover the true predecessor shape.
    with psycopg.connect(dsn, autocommit=True) as catalog:
        from psycopg import sql

        for name in _HISTORY_INDEX_SHAPES:
            catalog.execute(
                sql.SQL("DROP INDEX CONCURRENTLY IF EXISTS {}").format(
                    sql.Identifier(name)
                )
            )
    reference = uuid4()
    with psycopg.connect(dsn) as connection:
        connection.execute(
            "INSERT INTO system_jobs (id,job_type,job_id,status,created_at,updated_at,payload_json) VALUES (%s,'customer_bulk_message',%s,'queued',now(),now(),%s)",
            (reference, str(reference), '{"preserve":"evidence"}'),
        )
        before = connection.execute(
            "SELECT row_to_json(j) FROM system_jobs j WHERE id=%s", (reference,)
        ).fetchone()
    root = Path(__file__).resolve().parents[2]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    command.upgrade(config, "heads")
    with psycopg.connect(dsn) as connection:
        after = connection.execute(
            "SELECT row_to_json(j) FROM system_jobs j WHERE id=%s", (reference,)
        ).fetchone()
        assert before == after
        for name in _HISTORY_INDEX_SHAPES:
            state = connection.execute(
                "SELECT indisvalid AND indisready FROM pg_index WHERE indexrelid=to_regclass(%s)",
                ("public." + name,),
            ).fetchone()
            assert state == (True,)


def test_upgrade_installs_previously_absent_ledger(
    cloned_database: Callable[[str], URL],
) -> None:
    import psycopg
    from alembic.config import Config

    from alembic import command

    target = cloned_database("714_ncc_filing_profiles")
    dsn = target.set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(dsn, autocommit=True) as connection:
        # Reconstruct the deployed shape before SystemJob was model-registered.
        assert connection.execute("SELECT count(*) FROM system_jobs").fetchone() == (0,)
        connection.execute("DROP TABLE system_jobs")
    root = Path(__file__).resolve().parents[2]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    command.upgrade(config, "heads")
    with psycopg.connect(dsn) as connection:
        assert connection.execute("SELECT count(*) FROM system_jobs").fetchone() == (0,)
        assert connection.execute(
            "SELECT count(*) FROM pg_constraint WHERE conrelid='system_jobs'::regclass AND conname='uq_system_jobs_type_job_id'"
        ).fetchone() == (1,)


def test_initiated_order_handles_zero_and_fractional_seconds(
    db_session: Session,
) -> None:
    actor = uuid4()
    older = seed(db_session, actor, (NotificationStatus.queued,))
    newer = seed(db_session, actor, (NotificationStatus.queued,))
    row = db_session.query(SystemJob).filter_by(job_id=str(newer.request_id)).one()
    row.payload_json = newer.model_copy(
        update={"accepted_at": NOW.replace(microsecond=100000)}
    ).model_dump(mode="json")
    db_session.flush()
    page = owner.history(
        db=db_session,
        query=owner.BulkHistoryQuery(
            actor_id=actor, list_query=owner.build_history_query()
        ),
    )
    assert tuple(item.request_id for item in page.rows) == (
        newer.request_id,
        older.request_id,
    )
