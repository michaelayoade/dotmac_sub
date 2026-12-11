"""UI projection contract coverage for the subscriber-analytics report slice.

Owners (``web_reports``) project the customer and churn headline tiles as
``Kpi`` objects whose values carry state and whose ``cohort_url`` drills into
the exact filtered customer-report cohort that produced each number
(KPI-parity). The templates render those contract fields.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

from app.models.catalog import Subscription, SubscriptionStatus
from app.models.lifecycle import LifecycleEventType, SubscriptionLifecycleEvent
from app.models.subscriber import AccountStatus, Subscriber, UserType
from app.schemas.status_presentation import StatusTone
from app.services import subscriber_growth, web_reports
from app.services.ui_contracts import Action, Kpi, StateValue

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _make_subscriber(
    db_session,
    status: AccountStatus | None,
    *,
    is_active: bool = True,
    updated_at: datetime | None = None,
    created_at: datetime | None = None,
) -> Subscriber:
    from app.services.subscriber import _default_reseller_id

    # ``user_type=customer`` so the row satisfies ``visible_subscriber_clause``
    # (which excludes ``system_user``) and is actually counted by the report
    # queries — otherwise every cohort count would be a vacuous 0.
    label = status.value if status is not None else "null"
    sub = Subscriber(
        first_name="Report",
        last_name=label,
        email=f"{label}-{uuid4()}@example.test",
        status=status,
        is_active=is_active,
        updated_at=updated_at,
        created_at=created_at,
        user_type=UserType.customer,
        reseller_id=_default_reseller_id(db_session),
    )
    db_session.add(sub)
    db_session.commit()
    db_session.refresh(sub)
    return sub


def _cohort_status(url: str) -> str | None:
    values = parse_qs(urlparse(url).query).get("status")
    return values[0] if values else None


def _count_at_cohort(db_session, url: str) -> int:
    """Rows the customer-report drill-down at ``url`` would actually list.

    Parity check: a KPI tile value must equal the size of the cohort its
    ``cohort_url`` links to — the same strict ``_load_report_subscribers``
    filter the destination page applies.
    """
    query = parse_qs(urlparse(url).query)
    return len(
        web_reports._load_report_subscribers(
            db_session,
            status=query.get("status", [None])[0],
            date_from=query.get("date_from", [None])[0],
            date_to=query.get("date_to", [None])[0],
        )
    )


# --------------------------------------------------------------------------
# Cohort URL helper
# --------------------------------------------------------------------------


def test_cohort_url_is_app_relative_and_encodes_filters():
    url = web_reports._customers_report_cohort_url(
        status="active", date_from="2026-01-01", date_to="2026-03-31"
    )
    assert url.startswith("/admin/reports/customers")
    query = parse_qs(urlparse(url).query)
    assert query["status"] == ["active"]
    assert query["date_from"] == ["2026-01-01"]
    assert query["date_to"] == ["2026-03-31"]


def test_cohort_url_omits_empty_filters():
    assert web_reports._customers_report_cohort_url() == "/admin/reports/customers"


# --------------------------------------------------------------------------
# Subscribers report KPIs
# --------------------------------------------------------------------------


def test_subscribers_report_returns_kpi_contracts(db_session):
    _make_subscriber(db_session, AccountStatus.active)
    _make_subscriber(db_session, AccountStatus.active)
    _make_subscriber(db_session, AccountStatus.suspended)

    overview = web_reports.get_customer_report_overview(
        db_session, query=web_reports.CustomerReportOverviewQuery()
    )
    kpis = overview.subscriber_kpis

    assert set(kpis) == {"total", "new_this_month", "active", "suspended"}
    for kpi in kpis.values():
        assert isinstance(kpi, Kpi)
        assert isinstance(kpi.value, StateValue)
        # An owner-supplied count is present, never an unknown standing in as 0.
        assert kpi.value.is_present
        assert kpi.cohort_url.startswith("/")

    # KPI-parity: each status tile drills into exactly that status cohort.
    assert _cohort_status(kpis["active"].cohort_url) == AccountStatus.active.value
    assert _cohort_status(kpis["suspended"].cohort_url) == AccountStatus.suspended.value
    # The total tile spans all statuses (no status narrowing).
    assert _cohort_status(kpis["total"].cohort_url) is None
    assert kpis["active"].tone == StatusTone.info
    assert kpis["suspended"].tone == StatusTone.warning

    # KPI-parity: every tile value equals the size of the cohort it links to,
    # counted with the same strict filter the drill-down page applies. This
    # includes "new_this_month", which counts raw created_at within its month
    # window (not the effective/source signup date), matching its drill-down.
    for key in ("total", "new_this_month", "active", "suspended"):
        assert kpis[key].value.value == _count_at_cohort(
            db_session, kpis[key].cohort_url
        )
    assert kpis["total"].value.value == 3
    assert kpis["active"].value.value == 2
    assert kpis["suspended"].value.value == 1


def test_subscribers_kpi_value_unchanged_by_page_status_filter(db_session):
    _make_subscriber(db_session, AccountStatus.active)
    _make_subscriber(db_session, AccountStatus.active)
    _make_subscriber(db_session, AccountStatus.suspended)

    unfiltered = web_reports.get_customer_report_overview(
        db_session, query=web_reports.CustomerReportOverviewQuery()
    ).subscriber_kpis
    # Operator narrows the table to active-only; the overview tiles must not move.
    filtered = web_reports.get_customer_report_overview(
        db_session,
        query=web_reports.CustomerReportOverviewQuery(status=AccountStatus.active),
    ).subscriber_kpis

    for key in ("total", "active", "suspended"):
        assert filtered[key].value.value == unfiltered[key].value.value
        # And each still equals its own cohort — the drill-down the tile links to.
        assert filtered[key].value.value == _count_at_cohort(
            db_session, filtered[key].cohort_url
        )
    # Concretely: Total stays 3 (not the active-only 2), Suspended stays 1
    # (not 0) even though the page filter would hide those rows from the table.
    assert filtered["total"].value.value == 3
    assert filtered["suspended"].value.value == 1


def test_subscribers_kpi_preserves_active_date_filter(db_session):
    _make_subscriber(db_session, AccountStatus.active)

    overview = web_reports.get_customer_report_overview(
        db_session,
        query=web_reports.CustomerReportOverviewQuery(
            date_from=date(2026, 1, 1), date_to=date(2026, 6, 30)
        ),
    )
    active_url = overview.subscriber_kpis["active"].cohort_url
    query = parse_qs(urlparse(active_url).query)
    assert query["date_from"] == ["2026-01-01"]
    assert query["date_to"] == ["2026-06-30"]
    assert query["status"] == [AccountStatus.active.value]


def test_customer_growth_series_uses_selected_dates_and_status(db_session):
    _make_subscriber(
        db_session, AccountStatus.active, created_at=datetime(2025, 12, 31, tzinfo=UTC)
    )
    _make_subscriber(
        db_session, AccountStatus.active, created_at=datetime(2026, 1, 2, tzinfo=UTC)
    )
    _make_subscriber(
        db_session, AccountStatus.disabled, created_at=datetime(2026, 1, 3, tzinfo=UTC)
    )
    _make_subscriber(
        db_session, AccountStatus.active, created_at=datetime(2026, 1, 4, tzinfo=UTC)
    )

    series = subscriber_growth.customer_report_growth_series(
        db_session,
        query=subscriber_growth.CustomerGrowthQuery(
            start_at=datetime(2026, 1, 1, tzinfo=UTC),
            end_at=datetime(2026, 1, 6, tzinfo=UTC),
            status=AccountStatus.active,
        ),
    )

    assert series.new == (0, 1, 0, 1, 0)
    assert series.total == (1, 2, 2, 3, 3)
    assert series.labels[0] == "01 Jan 2026"


def test_customer_report_overview_does_not_load_detail_rows(db_session, monkeypatch):
    _make_subscriber(db_session, AccountStatus.active)
    monkeypatch.setattr(
        web_reports,
        "_load_report_subscribers",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("the first response must not load all customers")
        ),
    )

    overview = web_reports.get_customer_report_overview(
        db_session,
        query=web_reports.CustomerReportOverviewQuery(status=AccountStatus.active),
    )

    assert overview.subscriber_kpis["total"].value.value == 1
    assert overview.status_filter == AccountStatus.active.value

    monkeypatch.setattr(
        web_reports.usage_summary_service,
        "period_usage_by_subscriber",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("the summary must not aggregate usage")
        ),
    )
    details = web_reports.get_customer_report_details(
        db_session,
        query=web_reports.CustomerReportOverviewQuery(status=AccountStatus.active),
    )
    assert details.total_subscribers == 1


def test_customer_report_page_bounds_usage_work_and_searches_whole_cohort(
    db_session, monkeypatch
):
    for index in range(12):
        row = _make_subscriber(db_session, AccountStatus.active)
        row.first_name = f"Report{index:02d}"
        row.created_at = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days=index)
    db_session.commit()
    usage_batch_sizes: list[int] = []

    def record_usage(_db, *, query):
        usage_batch_sizes.append(len(query.subscriber_ids))
        return ()

    monkeypatch.setattr(
        web_reports.usage_summary_service,
        "period_usage_by_subscriber",
        record_usage,
    )
    cohort = web_reports.CustomerReportOverviewQuery(status=AccountStatus.active)
    page = web_reports.get_customer_report_page(
        db_session,
        query=web_reports.CustomerReportPageQuery(
            cohort=cohort, page=2, per_page=10, search="Report"
        ),
    )
    assert page.total == 12
    assert len(page.customers) == 2
    assert tuple(row.name for row in page.customers) == (
        "Report01 active",
        "Report00 active",
    )
    assert page.has_previous
    assert not page.has_next
    assert usage_batch_sizes == [2]
    assert page.meta.start_item == 11
    assert page.meta.end_item == 12
    assert "show_customers=true" in page.list_query.url("/admin/reports/customers")

    last = web_reports.get_customer_report_page(
        db_session,
        query=web_reports.CustomerReportPageQuery(
            cohort=cohort, page=99, per_page=10, search="Report"
        ),
    )
    assert last.page == 2
    assert len(last.customers) == 2

    ascending = web_reports.get_customer_report_page(
        db_session,
        query=web_reports.CustomerReportPageQuery(
            cohort=cohort, per_page=10, search="Report", sort_dir="asc"
        ),
    )
    assert ascending.customers[0].name == "Report00 active"
    assert ascending.list_query.sort_dir == "asc"

    full_name = web_reports.get_customer_report_page(
        db_session,
        query=web_reports.CustomerReportPageQuery(
            cohort=cohort, search="Report00 active"
        ),
    )
    assert full_name.total == 1
    assert full_name.customers[0].name == "Report00 active"

    missing = web_reports.get_customer_report_page(
        db_session,
        query=web_reports.CustomerReportPageQuery(
            cohort=cohort, search="not-a-customer"
        ),
    )
    assert missing.total == 0
    assert missing.customers == ()


# --------------------------------------------------------------------------
# Churn report KPIs
# --------------------------------------------------------------------------


def test_churn_report_returns_kpi_contracts(db_session):
    _make_subscriber(db_session, AccountStatus.active)
    _make_subscriber(db_session, AccountStatus.canceled)
    _make_subscriber(db_session, AccountStatus.suspended)

    data = web_reports.get_churn_report_data(db_session)
    kpis = data.churn_kpis

    assert set(kpis) == {"churn_rate", "cancelled", "suspended", "retention_rate"}
    for kpi in kpis.values():
        assert isinstance(kpi, Kpi)
        assert isinstance(kpi.value, StateValue)
        assert kpi.value.is_present
        assert kpi.cohort_url.startswith("/")

    assert kpis["churn_rate"].cohort_url == "/admin/reports/churn#churn-summary"
    assert kpis["retention_rate"].cohort_url == "/admin/reports/churn#churn-summary"
    assert _cohort_status(kpis["cancelled"].cohort_url) == AccountStatus.canceled.value
    assert _cohort_status(kpis["suspended"].cohort_url) == AccountStatus.suspended.value
    # KPI-parity: the count tiles equal the size of the cohort they link to.
    assert kpis["cancelled"].value.value == _count_at_cohort(
        db_session, kpis["cancelled"].cohort_url
    )
    assert kpis["cancelled"].value.value == 1
    assert kpis["suspended"].value.value == _count_at_cohort(
        db_session, kpis["suspended"].cohort_url
    )
    assert kpis["suspended"].value.value == 1
    # Retention is active / total (1 / 3), not 100 - cancelled / total (2 / 3).
    assert kpis["retention_rate"].value.value == "33.3%"
    # Rate tiles render an owner-formatted string, not a raw number the template
    # would have to reinterpret.
    assert kpis["churn_rate"].value.value.endswith("%")
    assert kpis["retention_rate"].tone == StatusTone.positive


def test_churn_cancelled_tile_counts_strictly_like_its_drilldown(db_session):
    """The Cancellations tile must count with the SAME strict rule its
    ``status=canceled`` drill-down applies, not the wider derived-cancelled
    rule. A NULL-status inactive row derives to ``canceled`` but is excluded by
    the strict list filter, so the tile must not count it — otherwise the
    headline would exceed the list it links to.
    """
    _make_subscriber(db_session, AccountStatus.canceled)
    # Derived-cancelled (NULL status + inactive) but NOT a strict ``canceled``.
    _make_subscriber(db_session, None, is_active=False)

    kpis = web_reports.get_churn_report_data(db_session).churn_kpis
    cancelled = kpis["cancelled"]

    # Only the strict ``canceled`` row is counted, matching the drill-down.
    assert cancelled.value.value == 1
    assert cancelled.value.value == _count_at_cohort(db_session, cancelled.cohort_url)


def test_churn_report_filters_event_type_and_calendar_window(db_session):
    cancelled_in_range = _make_subscriber(
        db_session,
        AccountStatus.canceled,
        is_active=False,
        updated_at=datetime(2026, 6, 30, 12, tzinfo=UTC),
        created_at=datetime(2026, 6, 1, 12, tzinfo=UTC),
    )
    suspended_in_range = _make_subscriber(
        db_session,
        AccountStatus.suspended,
        updated_at=datetime(2026, 7, 15, 12, tzinfo=UTC),
        created_at=datetime(2026, 6, 1, 12, tzinfo=UTC),
    )
    _make_subscriber(
        db_session,
        AccountStatus.canceled,
        is_active=False,
        updated_at=datetime(2026, 9, 1, 12, tzinfo=UTC),
        created_at=datetime(2026, 6, 1, 12, tzinfo=UTC),
    )

    filtered = web_reports.get_churn_report_data(
        db_session, date_from="2026-06-28", date_to="2026-08-28"
    )

    assert filtered.cancelled_count == 1
    assert filtered.suspended_count == 1
    assert {item.id for item in filtered.recent_events} == {
        cancelled_in_range.id,
        suspended_in_range.id,
    }
    assert sum(filtered.churn_chart.series[1].values) == 2
    assert filtered.churn_chart.series[1].label == "Churn events"

    suspended_only = web_reports.get_churn_report_data(
        db_session,
        status=AccountStatus.suspended.value,
        date_from="2026-06-28",
        date_to="2026-08-28",
    )

    assert suspended_only.cancelled_count == 0
    assert suspended_only.suspended_count == 1
    assert suspended_only.churn_chart.series[1].label == "Suspensions"
    assert [item.id for item in suspended_only.recent_events] == [suspended_in_range.id]


def test_churn_report_kpi_drilldowns_preserve_selected_period(db_session):
    report = web_reports.get_churn_report_data(
        db_session,
        period="3m",
        date_from="2026-06-01",
        date_to="2026-08-31",
        status=AccountStatus.canceled.value,
    )

    for key in ("cancelled", "churn_rate", "retention_rate"):
        url = report.churn_kpis[key].cohort_url
        assert urlparse(url).path == "/admin/reports/churn"
        query = parse_qs(urlparse(url).query)
        assert query["period"] == ["3m"]
        assert query["date_from"] == ["2026-06-01"]
        assert query["date_to"] == ["2026-08-31"]
        assert query["status"] == ["canceled"]


def test_churn_report_uses_lifecycle_event_after_subscriber_resumes(
    db_session, catalog_offer
):
    subscriber = _make_subscriber(
        db_session,
        AccountStatus.active,
        updated_at=datetime(2026, 9, 1, 12, tzinfo=UTC),
    )
    subscriber.created_at = datetime(2026, 1, 1, tzinfo=UTC)
    subscription = Subscription(
        subscriber_id=subscriber.id,
        offer_id=catalog_offer.id,
        status=SubscriptionStatus.active,
    )
    db_session.add(subscription)
    db_session.flush()
    db_session.add(
        SubscriptionLifecycleEvent(
            subscription_id=subscription.id,
            event_type=LifecycleEventType.suspend,
            from_status=SubscriptionStatus.active,
            to_status=SubscriptionStatus.suspended,
            reason="Payment hold",
            evidence_grade="transition_evidence",
            evidence_source="lifecycle_command",
            source_id="test-suspend-event",
            evidence_fingerprint="sha256:test-suspend-event",
            effective_at=datetime(2026, 7, 15, 12, tzinfo=UTC),
            recorded_at=datetime(2026, 7, 15, 12, tzinfo=UTC),
        )
    )
    db_session.commit()

    report = web_reports.get_churn_report_data(
        db_session,
        status=AccountStatus.suspended.value,
        date_from="2026-07-01",
        date_to="2026-07-31",
    )

    assert report.suspended_count == 1
    assert report.churn_reasons == {"Payment hold": 1}
    assert report.recent_events[0].status == "suspended"
    assert report.recent_events[0].occurred_at.date().isoformat() == "2026-07-15"


def test_churn_report_legacy_suspension_reason_is_explicitly_unavailable(
    db_session, catalog_offer
):
    subscriber = _make_subscriber(
        db_session,
        AccountStatus.suspended,
        updated_at=datetime(2026, 7, 15, 12, tzinfo=UTC),
        created_at=datetime(2026, 1, 1, 12, tzinfo=UTC),
    )
    db_session.add(
        Subscription(
            subscriber_id=subscriber.id,
            offer_id=catalog_offer.id,
            status=SubscriptionStatus.suspended,
        )
    )
    db_session.commit()

    report = web_reports.get_churn_report_data(
        db_session,
        status=AccountStatus.suspended.value,
        date_from="2026-07-01",
        date_to="2026-07-31",
    )

    assert report.churn_reasons == {"Reason not captured": 1}


def test_churn_report_excludes_legacy_suspension_reasons_for_hidden_subscribers(
    db_session, catalog_offer
):
    subscriber = _make_subscriber(db_session, AccountStatus.suspended)
    subscriber.user_type = UserType.system_user
    db_session.add(
        Subscription(
            subscriber_id=subscriber.id,
            offer_id=catalog_offer.id,
            status=SubscriptionStatus.suspended,
        )
    )
    db_session.commit()

    report = web_reports.get_churn_report_data(
        db_session, status=AccountStatus.suspended.value
    )

    assert report.churn_reasons == {}


# --------------------------------------------------------------------------
# Contract invariants and state semantics
# --------------------------------------------------------------------------


def test_state_value_unknown_never_renders_as_zero():
    unknown = StateValue.unknown()
    assert not unknown.is_present
    assert unknown.value is None
    assert unknown.placeholder == "Unknown"


def test_action_eligibility_invariants():
    allowed = Action(key="export", label="Export", allowed=True)
    assert allowed.allowed and allowed.reason is None

    blocked = Action(
        key="export",
        label="Export",
        allowed=False,
        reason="Insufficient permission",
    )
    assert not blocked.allowed and blocked.reason


# --------------------------------------------------------------------------
# Templates render the contract fields
# --------------------------------------------------------------------------


def test_subscribers_template_renders_kpi_contract_fields():
    template = (PROJECT_ROOT / "templates/admin/reports/subscribers.html").read_text(
        encoding="utf-8"
    )
    assert "subscriber_kpis.total.value.value" in template
    assert "href=subscriber_kpis.active.cohort_url" in template
    assert "tone=subscriber_kpis.suspended.tone" in template


def test_churn_template_renders_kpi_contract_fields():
    template = (PROJECT_ROOT / "templates/admin/reports/churn.html").read_text(
        encoding="utf-8"
    )
    assert "churn_kpis.churn_rate.value.value" in template
    assert "href=churn_kpis.cancelled.cohort_url" in template
    assert "href=churn_kpis.suspended.cohort_url" in template
    assert "tone=churn_kpis.retention_rate.tone" in template
    assert 'name="status"' in template
    assert 'name="date_from"' in template
    assert 'name="date_to"' in template
