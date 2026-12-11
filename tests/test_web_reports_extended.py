from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.dialects import postgresql

from app.models.bandwidth import BandwidthSample
from app.models.catalog import (
    BillingMode,
    PlanCategory,
    ServiceType,
    SubscriptionStatus,
)
from app.services import usage_summary, web_reports_extended
from app.services.billing import reporting as billing_reporting


def test_bandwidth_total_bps_expr_casts_columns_before_addition():
    expr = usage_summary._bandwidth_total_bps_expr()
    sql = str(
        select(func.avg(expr))
        .order_by(func.avg(expr).desc())
        .compile(dialect=postgresql.dialect())
    )

    assert "CAST(bandwidth_samples.rx_bps AS BIGINT)" in sql
    assert "CAST(bandwidth_samples.tx_bps AS BIGINT)" in sql


def test_report_window_uses_inclusive_date_inputs():
    start, end, date_from, date_to = web_reports_extended._resolve_report_window(
        date_from="2026-01-15",
        date_to="2026-03-31",
    )

    assert start.isoformat() == "2026-01-15T00:00:00+00:00"
    assert end.isoformat() == "2026-04-01T00:00:00+00:00"
    assert date_from == "2026-01-15"
    assert date_to == "2026-03-31"


def test_usage_by_plan_filters_and_csv_share_subscription_counts(
    db_session, subscription, catalog_offer
):
    default = billing_reporting.UsageByPlanQuery()
    result = web_reports_extended.get_usage_by_plan_data(db_session, query=default)
    assert [(row.offer_id, row.count) for row in result.plans] == [
        (catalog_offer.id, 1)
    ]
    assert result.options[0].offer_id == catalog_offer.id

    selected = billing_reporting.UsageByPlanQuery(
        search="standard",
        status=SubscriptionStatus.pending,
        offer_ids=(catalog_offer.id, uuid4()),
        billing_mode=BillingMode.postpaid,
        service_type=ServiceType.residential,
        plan_category=PlanCategory.internet,
    )
    filtered = web_reports_extended.get_usage_by_plan_data(db_session, query=selected)
    assert filtered.plans == result.plans

    export = web_reports_extended.build_extended_report_export(
        db_session,
        web_reports_extended.ExtendedReportExportQuery(
            kind=web_reports_extended.ExtendedReportExportKind.usage_by_plan,
            usage_by_plan=selected,
        ),
    )
    assert export.content.splitlines()[1] == f"{catalog_offer.name},,1"

    for excluded in (
        billing_reporting.UsageByPlanQuery(offer_ids=(uuid4(),)),
        billing_reporting.UsageByPlanQuery(search="Business"),
        billing_reporting.UsageByPlanQuery(search="%"),
        billing_reporting.UsageByPlanQuery(service_type=ServiceType.business),
        billing_reporting.UsageByPlanQuery(plan_category=PlanCategory.bundle),
    ):
        assert not web_reports_extended.get_usage_by_plan_data(
            db_session, query=excluded
        ).plans

    for unmatched_subscription in (
        billing_reporting.UsageByPlanQuery(status=SubscriptionStatus.active),
        billing_reporting.UsageByPlanQuery(billing_mode=BillingMode.prepaid),
    ):
        assert (
            web_reports_extended.get_usage_by_plan_data(
                db_session, query=unmatched_subscription
            )
            .plans[0]
            .count
            == 0
        )


def test_bandwidth_export_contains_filtered_usage_by_plan():
    content = web_reports_extended.build_bandwidth_report_export_csv(
        {
            "date_from": "2026-01-01",
            "date_to": "2026-03-31",
            "total_gb": 300,
            "active_subscribers": 12,
            "usage_by_plan": [
                {
                    "name": "Unlimited Basic",
                    "usage_gb": 300,
                    "avg_mbps": 9.25,
                    "subscribers": 8,
                }
            ],
            "top_consumers": [
                {
                    "subscriber": "Jane Customer",
                    "plan": "Unlimited Basic",
                    "usage_gb": 42,
                    "avg_mbps": 1.29,
                }
            ],
        }
    )

    assert "2026-01-01" in content
    assert "Unlimited Basic,300,9.25,8" in content
    assert "Jane Customer,Unlimited Basic,42,1.29" in content


def test_bandwidth_report_aggregates_once_per_subscription(
    db_session, subscriber, subscription, catalog_offer
):
    subscriber.first_name = "Jane"
    subscriber.last_name = "Customer"
    db_session.add(
        BandwidthSample(
            subscription_id=subscription.id,
            rx_bps=8_000_000,
            tx_bps=2_000_000,
            sample_at=datetime(2026, 1, 15, 12, tzinfo=UTC),
        )
    )
    db_session.commit()

    data = web_reports_extended.get_bandwidth_report_data(
        db_session,
        date_from="2026-01-15",
        date_to="2026-01-15",
    )

    expected_gb = (10_000_000 / 8 * 86_400) / (1024**3)
    assert data["total_gb"] == pytest.approx(expected_gb, abs=0.01)
    assert data["avg_rx_mbps"] == 8
    assert data["avg_tx_mbps"] == 2
    assert data["active_subscribers"] == 1
    assert data["usage_by_plan"] == [
        {
            "name": catalog_offer.name,
            "avg_mbps": 10.0,
            "usage_gb": pytest.approx(expected_gb, abs=0.01),
            "subscribers": 1,
        }
    ]
    assert data["top_consumers"][0]["subscriber"] == "Jane Customer"
    assert data["top_consumers"][0]["plan"] == catalog_offer.name
