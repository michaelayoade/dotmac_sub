from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest
from jinja2 import Environment, FileSystemLoader


class TestCustomerPortalUsagePage:
    def test_admin_stats_render_complete_filtered_totals_and_unavailable_state(
        self,
    ) -> None:
        from app.services.customer_portal_flow_services import (
            UsagePageResult,
            UsageSummaryProjection,
        )
        from app.services.customer_service_level import (
            CustomerStatisticsAvailability,
            SubscriptionStatisticsAvailability,
        )
        from app.services.usage_summary import (
            FilteredUsageTotals,
            UsageDateRange,
            UsagePeriod,
        )

        environment = Environment(
            loader=FileSystemLoader(Path(__file__).resolve().parents[1] / "templates"),
            autoescape=True,
        )

        def format_datetime(value: object, *_args: object) -> str:
            return str(value)

        environment.filters["portal_datetime"] = format_datetime
        template = environment.get_template("admin/customers/_stats_panel.html")
        result = UsagePageResult(
            usage_records=(),
            chart_records=(),
            period=UsagePeriod.custom,
            page=2,
            per_page=2,
            total=3,
            total_pages=2,
            usage_summary=UsageSummaryProjection(
                average_daily_usage_gb=0,
                average_speed_mbps=0,
                average_download_mbps=0,
                average_upload_mbps=0,
            ),
            fup_status=None,
            usage_source="postgres",
            has_subscription=True,
            period_total_gb=7.5,
            filtered_totals=FilteredUsageTotals(
                total_gb=7.5,
                download_gb=4.5,
                upload_gb=3.0,
                daily_average_gb=2.5,
                days=3,
            ),
            date_range=UsageDateRange(date(2026, 5, 1), date(2026, 5, 3)),
        )
        context = {
            "customer_id": "test-customer",
            "usage_subscription_id": None,
            "bandwidth_chart_initial_stats": None,
            "usage_view": "table",
            "availability_stats": CustomerStatisticsAvailability(
                period_start=datetime(
                    2026, 5, 1, tzinfo=ZoneInfo("Africa/Lagos")
                ).astimezone(UTC),
                period_end=datetime(
                    2026, 5, 4, tzinfo=ZoneInfo("Africa/Lagos")
                ).astimezone(UTC),
                services=(
                    SubscriptionStatisticsAvailability(
                        subscription_id=UUID("00000000-0000-0000-0000-000000000001"),
                        label="Test service",
                        expected_seconds=3 * 86400,
                        connected_seconds=int(2.5 * 86400),
                        confirmed_downtime_seconds=int(0.5 * 86400),
                        unknown_seconds=0,
                        uptime_lower_seconds=int(2.5 * 86400),
                        uptime_upper_seconds=int(2.5 * 86400),
                        provisional=False,
                        reason=None,
                    ),
                ),
            ),
        }
        html = template.render(usage_portal=result.to_template_context(), **context)
        for expected in (
            "Total Usage",
            "7.50",
            "Download",
            "4.50",
            "Upload",
            "3.00",
            "Daily average",
            "2.50",
            "Uptime",
            "Downtime",
            "How uptime was calculated",
            "How downtime was calculated",
            "2.50",
            "12.0 hours",
            "01 May 2026 to 03 May 2026",
            "Availability period:",
        ):
            assert expected in html

        portal_html = environment.get_template("customer/usage/_content.html").render(
            **result.to_template_context(),
            **context,
            usage_filter_enabled=True,
            usage_date_query="&start_date=2026-05-01&end_date=2026-05-03",
            usage_anchor="#usage-records-panel",
            usage_enable_records_chart=True,
            usage_records_default_view="table",
        )
        for expected in (
            "Usage Records",
            "Apply date range",
            "Total Usage",
            "7.50",
            "Download",
            "4.50",
            "Upload",
            "3.00",
            "Daily average",
            "2.50",
            "Uptime",
            "Downtime",
            "01 May 2026 to 03 May 2026",
            "start_date=2026-05-01&amp;end_date=2026-05-03",
        ):
            assert expected in portal_html
        assert portal_html.count(">Total Usage</p>") == 1
        assert 'action="/portal/usage#usage-records-panel"' in portal_html
        utc_html = template.render(
            usage_portal=result.to_template_context(),
            **{
                **context,
                "availability_stats": replace(
                    context["availability_stats"], calendar_timezone="UTC"
                ),
            },
        )
        assert "(UTC)" in utc_html
        assert "(Africa/Lagos)" not in utc_html
        assert "Test service" not in portal_html
        assert "How uptime was calculated" not in portal_html
        assert "How downtime was calculated" not in portal_html

        unavailable = replace(result, usage_source="unavailable", filtered_totals=None)
        unavailable_html = template.render(
            usage_portal=unavailable.to_template_context(), **context
        )
        assert "Usage summary is unavailable" in unavailable_html
        assert "Total Usage" not in unavailable_html

        partial_html = template.render(
            usage_portal=result.to_template_context(),
            **{
                **context,
                "availability_stats": CustomerStatisticsAvailability(
                    period_start=datetime(2026, 5, 1, tzinfo=UTC),
                    period_end=datetime(2026, 5, 4, tzinfo=UTC),
                    services=(
                        SubscriptionStatisticsAvailability(
                            subscription_id=UUID(
                                "00000000-0000-0000-0000-000000000001"
                            ),
                            label="Test service",
                            expected_seconds=None,
                            connected_seconds=None,
                            confirmed_downtime_seconds=None,
                            unknown_seconds=None,
                            uptime_lower_seconds=None,
                            uptime_upper_seconds=None,
                            provisional=True,
                            reason="Service lifecycle history is incomplete for this period.",
                        ),
                    ),
                ),
            },
        )
        assert (
            "Service lifecycle history is incomplete for this period." in partial_html
        )
        assert partial_html.count('aria-label="How uptime was calculated"') == 1
        assert partial_html.count('aria-label="How downtime was calculated"') == 1

        second_service = SubscriptionStatisticsAvailability(
            subscription_id=UUID("00000000-0000-0000-0000-000000000002"),
            label="Second service",
            expected_seconds=24 * 3600,
            connected_seconds=22 * 3600,
            confirmed_downtime_seconds=0,
            unknown_seconds=2 * 3600,
            uptime_lower_seconds=22 * 3600,
            uptime_upper_seconds=24 * 3600,
            provisional=True,
            reason="2.0 hours are unexplained. This time is not assumed to be uptime.",
        )
        provisional_html = template.render(
            usage_portal=result.to_template_context(),
            **{
                **context,
                "availability_stats": replace(
                    context["availability_stats"],
                    services=(
                        context["availability_stats"].services[0],
                        second_service,
                    ),
                ),
            },
        )
        assert "Second service" in provisional_html
        assert "Provisional" in provisional_html
        assert "22.0 hours–1.00 days" in provisional_html
        assert "Unknown or unattributed offline: 2.0 hours" in provisional_html
        assert provisional_html.count('aria-label="How uptime was calculated"') == 1
        assert provisional_html.count('aria-label="How downtime was calculated"') == 1

        portal_provisional_html = environment.get_template(
            "customer/usage/_content.html"
        ).render(
            **result.to_template_context(),
            availability_stats=replace(
                context["availability_stats"], services=(second_service,)
            ),
        )
        assert "22.0 hours–1.00 days" in portal_provisional_html
        assert "Second service" not in portal_provisional_html
        assert "Provisional" not in portal_provisional_html
        assert "2.0 hours are unexplained" not in portal_provisional_html
        assert "How uptime was calculated" not in portal_provisional_html
        assert "How downtime was calculated" not in portal_provisional_html

    def test_typed_custom_date_range_is_inclusive(
        self, db_session, subscriber, subscription
    ) -> None:
        from app.services.customer_portal_flow_services import (
            UsageDateRange,
            UsagePageQuery,
            UsagePeriod,
            UsageRecordProjection,
            query_usage_page,
        )

        chart_source_records = [
            UsageRecordProjection(
                recorded_at=datetime(2026, 5, 2, tzinfo=UTC),
                amount=2.5,
                usage_amount=2.5,
                download_amount=1.5,
                upload_amount=1.0,
                unit="GB",
                usage_type="Daily Usage",
                description="Total usage for 2026-05-02",
            )
        ]
        with (
            patch(
                "app.services.customer_portal_flow_services._daily_bandwidth_usage_records",
                return_value=chart_source_records,
            ) as daily_records,
            patch(
                "app.services.customer_portal_flow_services._usage_summary_stats",
                return_value={
                    "average_daily_usage_gb": 2.5,
                    "average_speed_mbps": 10.0,
                    "average_download_mbps": 6.0,
                    "average_upload_mbps": 4.0,
                },
            ),
            patch(
                "app.services.customer_portal_flow_services._get_fup_status",
                return_value=None,
            ),
        ):
            result = query_usage_page(
                db_session,
                UsagePageQuery(
                    customer_id=subscriber.id,
                    period=UsagePeriod.custom,
                    date_range=UsageDateRange(
                        start_date=date(2026, 5, 1),
                        end_date=date(2026, 5, 2),
                    ),
                ),
            )

        assert result.period is UsagePeriod.custom
        assert result.date_range is not None
        assert result.date_range.start_date == date(2026, 5, 1)
        assert result.date_range.end_date == date(2026, 5, 2)
        assert result.usage_records[0].amount == 2.5
        assert result.filtered_totals is not None
        assert result.filtered_totals.total_gb == 2.5
        assert result.filtered_totals.download_gb == 1.5
        assert result.filtered_totals.upload_gb == 1.0
        assert result.filtered_totals.daily_average_gb == 1.25
        assert result.filtered_totals.days == 2
        assert result.to_template_context()["filtered_totals"] == result.filtered_totals
        call = daily_records.call_args.kwargs
        assert call["start_at"] == datetime(2026, 5, 1, tzinfo=UTC)
        assert call["end_at"] == datetime(2026, 5, 2, 23, 59, 59, 999999, tzinfo=UTC)

    def test_custom_date_range_rejects_reversed_dates(self) -> None:
        import pytest

        from app.services.customer_portal_flow_services import (
            UsageDateRange,
            UsageQueryError,
        )

        with pytest.raises(UsageQueryError) as exc_info:
            UsageDateRange(
                start_date=date(2026, 5, 3),
                end_date=date(2026, 5, 2),
            )

        assert exc_info.value.code == "usage_date_range_reversed"

    def test_export_queries_the_complete_filtered_result(self, db_session) -> None:
        from app.services.customer_portal_flow_services import (
            UsagePageQuery,
            UsagePeriod,
            query_usage_export,
        )

        query = UsagePageQuery(
            customer_id=UUID("00000000-0000-0000-0000-000000000123"),
            period=UsagePeriod.current,
        )
        count_result = SimpleNamespace(total=12_001)
        complete_result = SimpleNamespace(total=12_001)

        with patch(
            "app.services.customer_portal_flow_services.query_usage_page",
            side_effect=[count_result, complete_result],
        ) as query_page:
            result = query_usage_export(db_session, query)

        assert result is complete_result
        assert query_page.call_count == 2
        count_query = query_page.call_args_list[0].args[1]
        export_query = query_page.call_args_list[1].args[1]
        assert count_query.per_page == 1
        assert export_query.page == 1
        assert export_query.per_page == 12_001

    def test_get_usage_page_skips_postgres_fallback_when_disabled(
        self, db_session, subscription
    ) -> None:
        from app.services.customer_portal_flow_services import get_usage_page

        customer = {"subscription_id": str(subscription.id)}

        with (
            patch(
                "app.services.customer_portal_flow_services._daily_bandwidth_usage"
            ) as daily_bandwidth_usage,
            patch(
                "app.services.customer_portal_flow_services._usage_summary_stats"
            ) as usage_summary_stats,
            patch(
                "app.services.customer_portal_flow_services._get_fup_status"
            ) as get_fup_status,
        ):
            page = get_usage_page(
                db_session,
                customer,
                allow_postgres_fallback=False,
            )

        assert page["usage_records"] == []
        assert page["chart_records"] == []
        assert page["has_subscription"] is True
        assert page["usage_source"] == "unavailable"
        assert page["filtered_totals"] is None
        daily_bandwidth_usage.assert_not_called()
        usage_summary_stats.assert_not_called()
        get_fup_status.assert_not_called()

    def test_get_usage_history_aggregates_months(
        self, db_session, subscription
    ) -> None:
        from datetime import date

        from app.models.usage import SubscriberDailyUsage
        from app.services.customer_portal_flow_services import get_usage_history

        gb = 1024**3
        rows = [
            (date(2020, 1, 5), 1 * gb, 2 * gb),  # Jan: 3 GB
            (date(2020, 1, 15), 0, 1 * gb),  # Jan: +1 GB -> 4 GB
            (date(2020, 2, 10), 1 * gb, 1 * gb),  # Feb: 2 GB
        ]
        for i, (d, up, down) in enumerate(rows):
            db_session.add(
                SubscriberDailyUsage(
                    subscription_id=subscription.id,
                    splynx_service_id=7000 + i,
                    usage_date=d,
                    upload_bytes=up,
                    download_bytes=down,
                )
            )
        db_session.commit()

        out = get_usage_history(
            db_session, {"subscription_id": str(subscription.id)}, months=12
        )

        assert out["has_history"] is True
        assert out["months_shown"] == 2
        assert out["since"] == "Jan 2020"
        assert out["total_gb"] == 6.0
        assert out["average_gb"] == 3.0
        assert [r["label"] for r in out["chart_records"]] == ["Jan", "Feb"]
        assert out["chart_records"][0]["value"] == 4.0
        assert out["chart_records"][0]["download_value"] == 3.0
        assert out["chart_records"][0]["upload_value"] == 1.0
        assert out["chart_records"][1]["value"] == 2.0

    def test_get_usage_history_aggregates_account_subscriptions(
        self, db_session, subscriber, subscription, catalog_offer
    ) -> None:
        from datetime import date

        from app.models.catalog import Subscription, SubscriptionStatus
        from app.models.usage import SubscriberDailyUsage
        from app.services.customer_portal_flow_services import get_usage_history

        subscription.created_at = datetime(2020, 1, 1, tzinfo=UTC)
        subscription.start_at = datetime(2020, 1, 1, tzinfo=UTC)
        previous_subscription = Subscription(
            subscriber_id=subscriber.id,
            offer_id=catalog_offer.id,
            status=SubscriptionStatus.canceled,
            created_at=datetime(2024, 12, 14, tzinfo=UTC),
            start_at=datetime(2024, 12, 14, tzinfo=UTC),
            canceled_at=datetime(2025, 1, 1, tzinfo=UTC),
        )
        db_session.add(previous_subscription)
        db_session.flush()

        gb = 1024**3
        db_session.add_all(
            [
                SubscriberDailyUsage(
                    subscription_id=subscription.id,
                    splynx_service_id=8101,
                    usage_date=date(2026, 1, 5),
                    upload_bytes=1 * gb,
                    download_bytes=2 * gb,
                ),
                SubscriberDailyUsage(
                    subscription_id=previous_subscription.id,
                    splynx_service_id=8102,
                    usage_date=date(2026, 1, 6),
                    upload_bytes=3 * gb,
                    download_bytes=4 * gb,
                ),
            ]
        )
        db_session.commit()

        out = get_usage_history(
            db_session,
            {"account_id": str(subscriber.id), "subscription_id": str(subscription.id)},
            months=12,
        )

        assert out["has_history"] is True
        assert out["total_gb"] == 10.0
        assert out["chart_records"][0]["value"] == 10.0
        assert out["chart_records"][0]["download_value"] == 6.0
        assert out["chart_records"][0]["upload_value"] == 4.0

    def test_get_usage_history_empty_without_history(
        self, db_session, subscription
    ) -> None:
        from app.services.customer_portal_flow_services import get_usage_history

        out = get_usage_history(
            db_session, {"subscription_id": str(subscription.id)}, months=12
        )
        assert out["has_history"] is False
        assert out["chart_records"] == []
        assert out["total_gb"] == 0.0

    def test_get_usage_page_returns_full_chart_records_with_paginated_table(
        self, db_session, subscription
    ) -> None:
        from app.services.customer_portal_flow_services import (
            UsageRecordProjection,
            get_usage_page,
        )

        customer = {"subscription_id": str(subscription.id)}
        chart_source_records = [
            UsageRecordProjection(
                recorded_at=datetime(2026, 5, 1, tzinfo=UTC),
                amount=1.25,
                usage_amount=1.25,
                download_amount=0.75,
                upload_amount=0.5,
                unit="GB",
                usage_type="Daily Usage",
                description="Total usage for 2026-05-01",
            ),
            UsageRecordProjection(
                recorded_at=datetime(2026, 5, 2, tzinfo=UTC),
                amount=2.5,
                usage_amount=2.5,
                download_amount=1.5,
                upload_amount=1.0,
                unit="GB",
                usage_type="Daily Usage",
                description="Total usage for 2026-05-02",
            ),
            UsageRecordProjection(
                recorded_at=datetime(2026, 5, 3, tzinfo=UTC),
                amount=3.75,
                usage_amount=3.75,
                download_amount=2.25,
                upload_amount=1.5,
                unit="GB",
                usage_type="Daily Usage",
                description="Total usage for 2026-05-03",
            ),
        ]

        with (
            patch(
                "app.services.customer_portal_flow_services._daily_bandwidth_usage_records",
                return_value=chart_source_records,
            ) as daily_records,
            patch(
                "app.services.customer_portal_flow_services._usage_summary_stats",
                return_value={
                    "average_daily_usage_gb": 2.5,
                    "average_speed_mbps": 10.0,
                    "average_download_mbps": 6.0,
                    "average_upload_mbps": 4.0,
                },
            ),
            patch(
                "app.services.customer_portal_flow_services._get_fup_status",
                return_value=None,
            ),
        ):
            page = get_usage_page(
                db_session,
                customer,
                page=1,
                per_page=2,
            )

        daily_records.assert_called_once()
        assert len(page["usage_records"]) == 2
        assert [record.amount for record in page["usage_records"]] == [1.25, 2.5]
        # Period total is summed over the full record set (7.5), never the
        # paginated page (which would be 1.25 + 2.5 = 3.75).
        assert page["period_total_gb"] == 7.5
        filtered_totals = page["filtered_totals"]
        assert filtered_totals.total_gb == 7.5
        assert filtered_totals.download_gb == 4.5
        assert filtered_totals.upload_gb == 3.0
        assert filtered_totals.daily_average_gb == 7.5 / filtered_totals.days
        assert len(page["chart_records"]) == 3
        assert [record["label"] for record in page["chart_records"]] == [
            "May 01",
            "May 02",
            "May 03",
        ]
        assert page["chart_records"][-1]["value"] == 3.75
        assert page["chart_records"][0]["download_value"] == 0.75
        assert page["chart_records"][0]["upload_value"] == 0.5

    def test_get_usage_page_uses_all_account_subscriptions(
        self, db_session, subscriber, subscription, catalog_offer
    ) -> None:
        from app.models.catalog import Subscription, SubscriptionStatus
        from app.services.customer_portal_flow_services import get_usage_page

        subscription.created_at = datetime(2020, 1, 1, tzinfo=UTC)
        subscription.start_at = datetime(2020, 1, 1, tzinfo=UTC)
        previous_subscription = Subscription(
            subscriber_id=subscriber.id,
            offer_id=catalog_offer.id,
            status=SubscriptionStatus.canceled,
            created_at=datetime(2024, 12, 14, tzinfo=UTC),
            start_at=datetime(2024, 12, 14, tzinfo=UTC),
            canceled_at=datetime(2025, 1, 1, tzinfo=UTC),
        )
        db_session.add(previous_subscription)
        db_session.commit()

        chart_source_records = [
            SimpleNamespace(
                recorded_at=datetime(2026, 5, 1, tzinfo=UTC),
                amount=5.0,
                usage_amount=5.0,
                download_amount=3.0,
                upload_amount=2.0,
                unit="GB",
            )
        ]

        with (
            patch(
                "app.services.customer_portal_flow_services._daily_bandwidth_usage_records",
                return_value=chart_source_records,
            ) as daily_records,
            patch(
                "app.services.customer_portal_flow_services._usage_summary_stats",
                return_value={
                    "average_daily_usage_gb": 5.0,
                    "average_speed_mbps": 0.0,
                    "average_download_mbps": 0.0,
                    "average_upload_mbps": 0.0,
                },
            ) as usage_summary_stats,
            patch(
                "app.services.customer_portal_flow_services._get_fup_status",
                return_value=None,
            ),
        ):
            page = get_usage_page(
                db_session,
                {"account_id": str(subscriber.id)},
                page=1,
                per_page=10,
            )

        expected_ids = {str(subscription.id), str(previous_subscription.id)}
        assert set(daily_records.call_args.kwargs["subscription_ids"]) == expected_ids
        assert (
            set(usage_summary_stats.call_args.kwargs["subscription_ids"])
            == expected_ids
        )
        assert page["usage_source"] == "postgres"
        assert page["chart_records"][0]["value"] == 5.0

    def test_daily_bandwidth_usage_batches_bandwidth_lookup(self) -> None:
        from app.services.customer_portal_flow_services import _daily_bandwidth_usage

        db = MagicMock()
        query = MagicMock()
        db.query.return_value = query
        query.filter.return_value = query
        query.group_by.return_value = query
        query.all.return_value = [
            SimpleNamespace(
                bucket_start=datetime(2026, 3, 20, tzinfo=UTC),
                rx_bps=8_000_000,
                tx_bps=2_000_000,
            )
        ]

        with patch(
            "app.services.customer_portal_flow_services._daily_usage_breakdown_records",
            return_value={},
        ):
            records, total = _daily_bandwidth_usage(
                db,
                subscription_id="00000000-0000-0000-0000-000000000001",
                start_at=datetime(2026, 3, 20, 0, 0, tzinfo=UTC),
                end_at=datetime(2026, 3, 20, 23, 59, tzinfo=UTC),
                page=1,
                per_page=10,
            )

        assert db.query.call_count == 2
        assert query.group_by.call_count == 2
        assert query.all.call_count == 2
        query.first.assert_not_called()
        assert total == 1
        assert len(records) == 1
        assert records[0].usage_amount > 0

    def test_daily_bandwidth_usage_records_falls_back_to_radius_accounting(
        self,
    ) -> None:
        from app.services.customer_portal_flow_services import (
            _daily_bandwidth_usage_records,
        )

        db = MagicMock()
        start_at = datetime(2026, 3, 19, 0, 0, tzinfo=UTC)
        end_at = datetime(2026, 3, 20, 23, 59, tzinfo=UTC)

        with (
            patch(
                "app.services.customer_portal_flow_services._daily_usage_breakdown_records",
                return_value={},
            ),
            patch(
                "app.services.customer_portal_flow_services._daily_bandwidth_averages",
                return_value={},
            ),
            patch(
                "app.services.customer_portal_flow_services._daily_radius_accounting_usage",
                return_value={
                    datetime(2026, 3, 19, tzinfo=UTC).date(): (1.25, 0.5, 1.75)
                },
            ),
        ):
            records = _daily_bandwidth_usage_records(
                db,
                subscription_id="00000000-0000-0000-0000-000000000001",
                start_at=start_at,
                end_at=end_at,
            )

        assert len(records) == 2
        assert records[0].recorded_at == datetime(2026, 3, 20, tzinfo=UTC)
        assert records[0].usage_amount == 0
        assert records[0].download_amount == 0
        assert records[0].upload_amount == 0
        assert records[1].recorded_at == datetime(2026, 3, 19, tzinfo=UTC)
        assert records[1].usage_amount == 1.75
        assert records[1].download_amount == 1.25
        assert records[1].upload_amount == 0.5


class TestCustomerUsageRoute:
    @pytest.mark.parametrize("has_bounds", (True, False))
    def test_admin_stats_reuses_usage_bounds_without_calendar_fallback(
        self, has_bounds
    ):
        from app.services.customer_portal_flow_services import (
            UsagePageResult,
            UsagePeriod,
            UsageSummaryProjection,
        )
        from app.services.customer_service_level import statistics_period_bounds
        from app.web.admin.customers import person_detail_stats

        customer_id = UUID("00000000-0000-0000-0000-000000000123")
        start = datetime(2026, 5, 4, 10, tzinfo=UTC)
        end = datetime(2026, 6, 3, 10, tzinfo=UTC)
        usage_page = UsagePageResult(
            usage_records=(),
            chart_records=(),
            period=UsagePeriod.last,
            page=1,
            per_page=25,
            total=0,
            total_pages=1,
            usage_summary=UsageSummaryProjection(
                average_daily_usage_gb=0,
                average_speed_mbps=0,
                average_download_mbps=0,
                average_upload_mbps=0,
            ),
            fup_status=None,
            usage_source="postgres" if has_bounds else "unavailable",
            has_subscription=True,
            period_total_gb=0,
            filtered_totals=None,
            date_range=None,
            effective_start_at=start if has_bounds else None,
            effective_end_at=end if has_bounds else None,
        )
        with (
            patch(
                "app.web.admin.customers._get_subscriber",
                return_value=SimpleNamespace(id=customer_id),
            ),
            patch(
                "app.web.admin.customers.customer_portal.query_usage_page",
                return_value=usage_page,
            ),
            patch(
                "app.web.admin.customers.resolve_customer_subscription",
                return_value=None,
            ),
            patch(
                "app.web.admin.customers._load_initial_bandwidth_stats",
                return_value=None,
            ),
            patch(
                "app.services.customer_service_level.query_customer_statistics_availability"
            ) as availability,
            patch("app.web.admin.customers.templates.TemplateResponse") as render,
        ):
            person_detail_stats(
                request=MagicMock(),
                customer_id=str(customer_id),
                usage_period="last",
                usage_page=1,
                usage_per_page=25,
                usage_view="table",
                usage_start_date=None,
                usage_end_date=None,
                db=MagicMock(),
            )
        if has_bounds:
            query = availability.call_args.kwargs["query"]
            assert query.customer_id == customer_id
            assert statistics_period_bounds(query) == (
                start,
                end + timedelta(microseconds=1),
            )
        else:
            availability.assert_not_called()
            assert render.call_args.args[1]["availability_stats"] is None

    @pytest.mark.parametrize("period", ("current", "last", "custom"))
    def test_usage_page_uses_typed_window_and_availability(
        self,
        period,
    ) -> None:
        from app.services.customer_portal_flow_services import (
            UsagePageResult,
            UsagePeriod,
            UsageSummaryProjection,
        )
        from app.services.customer_service_level import statistics_period_bounds
        from app.services.usage_summary import FilteredUsageTotals, UsageDateRange
        from app.web.customer.routes import customer_usage

        request = MagicMock()
        customer_id = UUID("00000000-0000-0000-0000-000000000123")
        customer = {"subscriber_id": str(customer_id)}
        subscription = SimpleNamespace(id="svc-123")
        usage_page = UsagePageResult(
            usage_records=(),
            chart_records=(),
            period=UsagePeriod(period),
            page=1,
            per_page=25,
            total=0,
            total_pages=1,
            usage_summary=UsageSummaryProjection(
                average_daily_usage_gb=0,
                average_speed_mbps=0,
                average_download_mbps=0,
                average_upload_mbps=0,
            ),
            fup_status=None,
            usage_source="postgres",
            has_subscription=True,
            period_total_gb=0,
            filtered_totals=FilteredUsageTotals(0, 0, 0, 0, 3),
            date_range=(
                UsageDateRange(date(2026, 5, 1), date(2026, 5, 3))
                if period == "custom"
                else None
            ),
            effective_start_at=datetime(2026, 5, 1, tzinfo=UTC),
            effective_end_at=datetime(2026, 5, 4, tzinfo=UTC)
            - timedelta(microseconds=1),
        )
        template_response = MagicMock(name="template_response")

        with (
            patch(
                "app.web.customer.routes.get_current_customer_from_request",
                return_value=customer,
            ),
            patch(
                "app.web.customer.routes.customer_portal.query_usage_page",
                return_value=usage_page,
            ) as query_usage,
            patch(
                "app.services.customer_service_level.query_customer_statistics_availability",
                return_value="availability",
            ) as query_availability,
            patch(
                "app.web.customer.routes.require_customer_subscriber_id",
                return_value=str(customer_id),
            ),
            patch(
                "app.web.customer.routes.customer_portal.get_usage_history",
                return_value={"has_history": False, "chart_records": []},
            ),
            patch(
                "app.web.customer.routes.resolve_customer_subscription",
                return_value=subscription,
            ),
            patch(
                "app.web.customer.routes._load_initial_bandwidth_stats",
                return_value={"current_rx_formatted": "9.41 Kbps"},
            ),
            patch(
                "app.web.customer.routes.templates.TemplateResponse",
                return_value=template_response,
            ) as render,
        ):
            response = customer_usage(
                request=request,
                period=period,
                page=1,
                per_page=25,
                view="table",
                start_date=date(2026, 5, 1) if period == "custom" else None,
                end_date=date(2026, 5, 3) if period == "custom" else None,
                db=MagicMock(),
            )

        assert response is template_response
        assert render.call_args.args[0] == "customer/usage/index.html"
        context = render.call_args.args[1]
        assert context["bandwidth_chart_initial_stats"] == {
            "current_rx_formatted": "9.41 Kbps"
        }
        assert context["usage_chart_records"] == usage_page.chart_records
        assert context["availability_stats"] == "availability"
        assert context["usage_filter_enabled"] is True
        assert context["usage_date_query"] == (
            "&start_date=2026-05-01&end_date=2026-05-03" if period == "custom" else ""
        )
        usage_query = query_usage.call_args.kwargs["query"]
        assert usage_query.customer_id == customer_id
        assert usage_query.date_range == usage_page.date_range
        availability_query = query_availability.call_args.kwargs["query"]
        assert availability_query.customer_id == customer_id
        assert statistics_period_bounds(availability_query) == (
            usage_page.effective_start_at,
            usage_page.effective_end_at + timedelta(microseconds=1),
        )
        assert context["usage_enable_records_chart"] is True
        assert context["usage_records_default_view"] == "table"
        assert context["usage_records_chart_id"] == "portal-usage-records-chart"
        assert context["usage_records_chart_label"] == "Daily Usage (GB)"
