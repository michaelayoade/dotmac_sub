from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from app.models.bandwidth import BandwidthSample
from app.models.subscriber import SubscriberStatus, UserType
from app.models.usage import (
    AccountingStatus,
    RadiusAccountingSession,
    SubscriberDailyUsage,
)
from app.services import usage_summary, web_reports


def _subscriber(email: str, status: SubscriberStatus, created_at: datetime):
    return SimpleNamespace(
        email=email,
        status=status,
        is_active=status == SubscriberStatus.active,
        metadata_=None,
        splynx_customer_id=None,
        account_start_date=None,
        created_at=created_at,
    )


def test_customer_report_is_visible_from_reports_hub():
    route_source = Path("app/web/admin/reports.py").read_text(encoding="utf-8")
    page_template = Path("templates/admin/reports/subscribers.html").read_text(
        encoding="utf-8"
    )

    assert '"name": "Customer Report"' in route_source
    assert '"url": "/admin/reports/customers"' in route_source
    assert '"/customers"' in route_source
    # The export is gated with the same permission as the page (customer:read).
    assert (
        '"/customers/export", '
        'dependencies=[Depends(require_permission("customer:read"))]' in route_source
    )
    assert "Customer Report - Admin" in page_template
    assert 'action="/admin/reports/customers"' in page_template
    assert 'action="/admin/reports/customers/export"' in page_template


def test_customer_report_breakdowns_scroll_only_beyond_fifteen_records():
    page_template = Path("templates/admin/reports/_subscribers_details.html").read_text(
        encoding="utf-8"
    )

    assert "grid grid-cols-1 items-start gap-6 lg:grid-cols-2" in page_template
    assert "plan_distribution|length > 15" in page_template
    assert "regional_breakdown|length > 15" in page_template
    assert (
        page_template.count(
            'style="max-height: 29.25rem; overflow-x: hidden; overflow-y: auto;"'
        )
        == 2
    )


def test_customer_growth_chart_has_readable_height_and_two_scales():
    page_template = Path("templates/admin/reports/_subscribers_details.html").read_text(
        encoding="utf-8"
    )

    assert '"subscriber-growth-chart"' in page_template
    assert "min_height=260" in page_template
    assert "secondary_axis=true" in page_template


def test_customer_report_loads_summary_before_optional_drilldowns():
    page = Path("templates/admin/reports/subscribers.html").read_text(encoding="utf-8")
    details = Path("templates/admin/reports/_subscribers_details.html").read_text(
        encoding="utf-8"
    )
    assert 'hx-trigger="load"' in page
    assert 'hx-get="/admin/reports/customers/content?' in page
    assert "Customers by Plan" not in page
    assert details.index("By Status") < details.index("Matching Customers")
    assert details.index("Recent Sign-ups") < details.index("Matching Customers")
    assert (
        details.index("Customer growth trend")
        < details.index("Customers by Plan")
        < details.index("Regional Breakdown")
    )
    assert 'hx-get="/admin/reports/customers/usage?' in details
    assert 'hx-get="{{ matching_customers_data_url }}"' in details
    assert (
        "hx-push-url=\"{{ 'false' if show_customers else matching_customers_url }}\""
        in details
    )


def test_customer_report_content_links_to_canonical_matching_customer_page(
    monkeypatch,
):
    from starlette.requests import Request

    from app.web.admin import reports as report_routes

    details = web_reports.CustomerReportDetails(
        total_subscribers=0,
        status_breakdown={},
        recent_subscribers=(),
        date_from="2026-01-01",
        date_to="",
        status_filter="active",
        growth_data={"labels": [], "total": [], "new": []},
        growth_chart=web_reports.ChartProjection.empty("No customer history"),
        plan_distribution={},
        regional_breakdown=(),
    )
    monkeypatch.setattr(
        report_routes.web_reports_service,
        "get_customer_report_details",
        lambda _db, *, query: details,
    )
    monkeypatch.setattr(
        report_routes, "recent_customer_report_activity", lambda _db: []
    )
    monkeypatch.setattr(
        report_routes.templates,
        "TemplateResponse",
        lambda _name, context: context,
    )
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/admin/reports/customers/content",
            "headers": [],
            "query_string": b"",
        }
    )
    context = report_routes.reports_subscribers_content(
        request,
        date_from=date(2026, 1, 1),
        status=SubscriberStatus.active,
        page=2,
        per_page=10,
        search="Ada & Sons",
        sort="created_at",
        dir="asc",
        show_customers=False,
        db=object(),
    )
    assert context["show_customers"] is False
    assert context["growth_chart"] is details.growth_chart
    page_url = urlparse(context["matching_customers_url"])
    data_url = urlparse(context["matching_customers_data_url"])
    assert page_url.path == "/admin/reports/customers"
    assert page_url.fragment == "matching-customers"
    assert data_url.path == "/admin/reports/customers/table"
    assert parse_qs(page_url.query) == parse_qs(data_url.query)
    assert parse_qs(page_url.query)["search"] == ["Ada & Sons"]
    assert parse_qs(page_url.query)["page"] == ["2"]
    assert parse_qs(page_url.query)["dir"] == ["asc"]
    assert parse_qs(page_url.query)["show_customers"] == ["true"]


def test_matching_customers_has_server_search_and_accessible_table():
    page_template = Path("templates/admin/reports/_subscribers_table.html").read_text(
        encoding="utf-8"
    )

    assert 'id="matching-customers-search"' in page_template
    assert 'name="search"' in page_template
    assert "Search all customers" in page_template
    assert 'scope="col"' in page_template
    assert 'scope="row"' in page_template
    assert 'aria-sort="{{' in page_template
    assert 'tabindex="0" role="region"' in page_template
    assert "data-matching-customer-row" not in page_template


def test_status_and_recent_signup_cards_do_not_clip_content():
    page_template = Path("templates/admin/reports/_subscribers_details.html").read_text(
        encoding="utf-8"
    )

    assert 'style="height: 13.02rem; overflow: hidden;"' not in page_template
    assert "height: 63px; min-height: 63px; max-height: 63px;" in page_template


def test_customer_report_includes_usage_for_filtered_period(
    db_session, subscriber, subscription
):
    subscriber.first_name = "Usage"
    subscriber.last_name = "Customer"
    subscriber.status = SubscriberStatus.active
    subscriber.user_type = UserType.customer
    subscriber.created_at = datetime(2026, 1, 10, tzinfo=UTC)
    db_session.add(
        BandwidthSample(
            subscription_id=subscription.id,
            rx_bps=4_000_000,
            tx_bps=1_000_000,
            sample_at=datetime(2026, 1, 20, 12, tzinfo=UTC),
        )
    )
    db_session.commit()

    cohort = web_reports.CustomerReportOverviewQuery(
        date_from=date(2026, 1, 1),
        date_to=date(2026, 1, 31),
        status=SubscriberStatus.active,
    )
    page = web_reports.get_customer_report_page(
        db_session,
        query=web_reports.CustomerReportPageQuery(cohort=cohort),
    )
    usage = web_reports.get_customer_report_period_usage(db_session, query=cohort)

    customer = page.customers[0]
    assert customer.email == subscriber.email
    assert customer.detail_url == f"/admin/customers/person/{subscriber.id}"
    assert (page.usage_date_from, page.usage_date_to) == (
        "2026-01-01",
        "2026-01-31",
    )
    assert customer.period_avg_mbps == 5
    assert customer.period_usage_gb > 0
    assert usage.total_usage_gb == customer.period_usage_gb
    assert usage.usage_date_from == "2026-01-01"
    assert usage.usage_date_to == "2026-01-31"

    csv_content = web_reports.build_subscribers_export_csv(
        db_session,
        date_from="2026-01-01",
        date_to="2026-01-31",
        status="active",
    )
    assert "period_usage_gb,period_avg_mbps,period_active_services" in csv_content
    assert "Usage Customer" in csv_content
    assert ",5.0,1" in csv_content


def test_customer_report_prefers_recorded_bytes_over_samples_and_fills_history(
    db_session, subscriber, subscription
):
    subscriber.status = SubscriberStatus.active
    subscriber.user_type = UserType.customer
    subscriber.created_at = datetime(2026, 1, 10, tzinfo=UTC)
    db_session.add_all(
        (
            SubscriberDailyUsage(
                subscription_id=subscription.id,
                splynx_service_id=81201,
                usage_date=date(2026, 1, 20),
                upload_bytes=1024**3,
                download_bytes=0,
            ),
            SubscriberDailyUsage(
                subscription_id=subscription.id,
                splynx_service_id=81201,
                usage_date=date(2026, 1, 21),
                upload_bytes=2 * 1024**3,
                download_bytes=0,
            ),
            RadiusAccountingSession(
                subscription_id=subscription.id,
                session_id="report-recorded-jan20",
                status_type=AccountingStatus.stop,
                session_start=datetime(2026, 1, 20, 12, tzinfo=UTC),
                input_octets=3 * 1024**3,
                output_octets=0,
            ),
            BandwidthSample(
                subscription_id=subscription.id,
                rx_bps=4_000_000,
                tx_bps=1_000_000,
                sample_at=datetime(2026, 1, 20, 12, tzinfo=UTC),
            ),
        )
    )
    db_session.commit()

    rows = usage_summary.period_usage_by_subscriber(
        db_session,
        query=usage_summary.PeriodUsageQuery(
            subscriber_ids=(subscriber.id,),
            start=datetime(2026, 1, 20, tzinfo=UTC),
            end=datetime(2026, 1, 22, tzinfo=UTC),
        ),
    )
    assert rows[0].usage_bytes == 5 * 1024**3
    assert rows[0].source == usage_summary.PeriodUsageSource.recorded

    usage = web_reports.get_customer_report_period_usage(
        db_session,
        query=web_reports.CustomerReportOverviewQuery(
            date_from=date(2026, 1, 1), date_to=date(2026, 1, 31)
        ),
    )
    assert usage.total_usage_gb == 5
    assert usage.usage_has_data
    assert not usage.usage_includes_estimate

    db_session.add(
        BandwidthSample(
            subscription_id=subscription.id,
            rx_bps=1_000_000,
            tx_bps=0,
            sample_at=datetime(2026, 1, 22, 12, tzinfo=UTC),
        )
    )
    db_session.commit()
    mixed = usage_summary.period_usage_by_subscriber(
        db_session,
        query=usage_summary.PeriodUsageQuery(
            subscriber_ids=(subscriber.id,),
            start=datetime(2026, 1, 20, tzinfo=UTC),
            end=datetime(2026, 1, 23, tzinfo=UTC),
        ),
    )
    assert mixed[0].source == usage_summary.PeriodUsageSource.mixed
    assert mixed[0].usage_bytes > 5 * 1024**3


def test_customer_report_marks_missing_usage_as_unavailable(db_session, subscriber):
    subscriber.status = SubscriberStatus.active
    subscriber.user_type = UserType.customer
    subscriber.created_at = datetime(2026, 1, 10, tzinfo=UTC)
    db_session.commit()

    cohort = web_reports.CustomerReportOverviewQuery(
        date_from=date(2026, 1, 1), date_to=date(2026, 1, 31)
    )
    usage = web_reports.get_customer_report_period_usage(db_session, query=cohort)
    page = web_reports.get_customer_report_page(
        db_session, query=web_reports.CustomerReportPageQuery(cohort=cohort)
    )

    assert usage.total_usage_gb == 0
    assert not usage.usage_has_data
    assert page.customers[0].period_usage_source == (
        usage_summary.PeriodUsageSource.unavailable
    )


def test_customer_report_end_only_filter_uses_a_window_ending_on_that_day():
    _start, _end, shown_start, shown_end = web_reports._customer_report_usage_window(
        date_to="2026-01-31"
    )
    assert shown_start == "2026-01-02"
    assert shown_end == "2026-01-31"


def test_recent_signups_use_a_view_model_without_mutating_subscriber(
    db_session, subscriber
):
    subscriber.status = SubscriberStatus.active
    subscriber.is_active = True
    subscriber.user_type = UserType.customer
    subscriber.created_at = datetime(2026, 1, 10, tzinfo=UTC)
    db_session.commit()

    details = web_reports.get_customer_report_details(
        db_session, query=web_reports.CustomerReportOverviewQuery()
    )

    recent = next(
        row for row in details.recent_subscribers if row.name == subscriber.name
    )
    assert recent.derived_status == SubscriberStatus.active
    assert subscriber.status == SubscriberStatus.active
    assert not hasattr(subscriber, "derived_status")
