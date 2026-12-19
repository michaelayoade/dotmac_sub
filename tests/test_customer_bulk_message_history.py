"""Pure contract and rendering checks; database acceptance lives in integration."""

from datetime import UTC, date, datetime
from uuid import UUID, uuid4

import pytest
from jinja2 import (
    ChoiceLoader,
    DictLoader,
    Environment,
    FileSystemLoader,
    select_autoescape,
)

from app.services import customer_bulk_messages as owner
from app.services.customer_bulk_message_contracts import (
    BulkHistoryState,
    BulkRecipientOutcome,
)
from app.services.domain_errors import DomainError
from app.services.list_query import PageMeta

NOW = datetime(2026, 12, 16, 10, tzinfo=UTC)


def evidence() -> dict[str, object]:
    request = uuid4()
    return {
        "record_id": uuid4(),
        "request_id": str(request),
        "created_at": NOW,
        "receipt_evidence": {
            "request_id": str(request),
            "template_id": str(uuid4()),
            "channel": "email",
            "accepted_at": NOW,
            "state": "queued",
            "matched_count": 1,
            "suppressed_count": 0,
            "skipped_count": 0,
        },
        "template_name": "Maintenance",
        "sender_ref": str(uuid4()),
        "sender_name": "Ada Ops",
        "basic_valid": True,
        "missing": 0,
        "delivered": 0,
        "failed": 0,
        "accepted": 0,
        "canceled": 0,
        "first_sent_at": None,
        "last_delivered_at": None,
        "history_state": "queued",
    }


def test_missing_evidence_exposes_unknown_counts() -> None:
    record = evidence()
    record["missing"] = 1
    result = owner._history_summary(record)
    assert result.status == BulkHistoryState.incomplete_evidence
    assert (
        result.delivered is None and result.failed is None and result.accepted is None
    )
    assert result.recipients == 1
    assert result.sender_name == "Ada Ops"


def test_invalid_receipt_is_an_explicit_row_not_an_exception() -> None:
    record = evidence()
    record["receipt_evidence"] = {"accepted_at": "invalid"}
    result = owner._history_summary(record)
    assert result.evidence_error == "invalid_receipt"
    assert result.request_id == UUID(str(record["request_id"]))
    assert result.recipients is None


def test_inverted_dates_are_rejected() -> None:
    with pytest.raises(DomainError):
        owner.build_history_query(
            date_from=date(2026, 12, 17), date_to=date(2026, 12, 16)
        )


def environment() -> Environment:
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
    return env


@pytest.mark.parametrize("allowed", [True, False])
def test_bulk_link_visibility_matches_destination_permission(allowed: bool) -> None:
    env = environment()
    env.globals["can"] = lambda request, permission: (
        allowed if permission == "communications:customer:send" else False
    )
    html = env.get_template("admin/notifications/history.html").render(
        request=None, deliveries=(), statuses=(), total_pages=1
    )
    assert ('href="/admin/notifications/bulk-message-history"' in html) == allowed


@pytest.mark.parametrize("page_name", ["bulk_history.html", "bulk_history_detail.html"])
@pytest.mark.parametrize("incomplete", [True, False])
def test_history_templates_render_unknown_counts_and_escaped_recipients(
    page_name: str,
    incomplete: bool,
) -> None:
    record = evidence()
    record["missing"] = int(incomplete)
    row = owner._history_summary(record)
    query = owner.build_history_query()
    history = owner.BulkHistoryPage(
        rows=(row,),
        list_query=query,
        page_meta=PageMeta.from_query(query, 1),
        refreshed_at=NOW,
    )
    recipient_query = owner.build_recipient_query()
    detail = owner.BulkHistoryDetailPage(
        summary=row,
        recipients=(
            BulkRecipientOutcome(
                notification_id=uuid4(),
                recipient="<script>alert(1)</script>",
                status="queued",
            ),
        ),
        preparation_error=None,
        list_query=recipient_query,
        page_meta=PageMeta.from_query(recipient_query, 1),
    )
    html = (
        environment()
        .get_template("admin/notifications/" + page_name)
        .render(
            history=history,
            detail=detail,
            statuses=tuple(BulkHistoryState),
            recipient_statuses=owner.BULK_RECIPIENT_STATUSES,
        )
    )
    assert 'aria-label="Breadcrumb"' in html
    if incomplete:
        assert "Unknown" in html and "Incomplete evidence" in html
    elif page_name == "bulk_history_detail.html":
        assert "Incomplete evidence" not in html
    assert "Ada Ops" in html
    assert "Accepted" in html
    assert "<script>alert(1)</script>" not in html
    if page_name == "bulk_history_detail.html":
        assert "&lt;script&gt;" in html
        assert ('role="alert"' in html) == incomplete
        assert 'name="search"' in html and 'name="status"' in html
        assert 'aria-label="Recipient pages"' in html
        assert html.index("</table>") < html.index('id="recipient-per-page"')
    else:
        assert (
            f'href="/admin/notifications/bulk-message-history/{row.request_id}"' in html
        )
        assert ">Maintenance</a>" in html
        assert ">Action</th>" not in html
        assert 'class="overflow-x-auto xl:overflow-visible"' in html
        assert "xl:table-fixed" in html
        assert html.index("</table>") < html.index('id="bulk-per-page"')
        assert 'name="per_page" value="25"' in html
