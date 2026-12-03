from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest

from app.models.catalog import NasDevice, Subscription, SubscriptionStatus
from app.models.customer_region import CustomerRegion
from app.models.subscriber import UserType
from app.services.web_reports import (
    PopSiteRegionalReportData,
    PopSiteRegionalRow,
    RegionalConnectionTypeColumn,
    RegionalConnectionTypeCount,
    RegionalReportData,
    RegionalReportMoney,
    RegionalReportQuery,
    RegionalReportRow,
    _regional_report_window,
    build_pop_site_regional_report_csv,
    build_regional_report_csv,
    get_pop_site_regional_report_data,
    get_regional_report_data,
)
from app.web.admin.reports import _regional_report_query

REGIONAL_REPORT_TEMPLATE = Path("templates/admin/reports/regional_performance.html")


def test_regional_report_query_treats_blank_region_as_all_regions():
    query = _regional_report_query(
        date_from="2026-06-28",
        date_to="2026-08-28",
        region_id="",
    )

    assert query == RegionalReportQuery(
        date_from=date(2026, 6, 28),
        date_to=date(2026, 8, 28),
        region_id=None,
    )


def test_regional_report_query_preserves_a_selected_region():
    region_id = uuid4()

    query = _regional_report_query(
        date_from=None,
        date_to=None,
        region_id=str(region_id),
    )

    assert query == RegionalReportQuery(
        date_from=None,
        date_to=None,
        region_id=region_id,
    )


def test_regional_report_window_treats_end_date_as_inclusive():
    start, end, effective_from, effective_to = _regional_report_window(
        date_from="2026-06-28",
        date_to="2026-08-28",
    )

    assert start == datetime(2026, 6, 28, tzinfo=UTC)
    assert end == datetime(2026, 8, 29, tzinfo=UTC)
    assert effective_from == "2026-06-28"
    assert effective_to == "2026-08-28"


def test_regional_report_window_rejects_unbounded_date_ranges():
    with pytest.raises(ValueError, match="limited to 366 days"):
        _regional_report_window(date_from="2020-01-01", date_to="2022-01-01")


def test_regional_report_csv_preserves_status_and_connection_dimensions():
    row = RegionalReportRow(
        region_id="region-1",
        name="Gudu",
        color="#0ea5e9",
        is_unassigned=False,
        total_customers=5,
        active_services=3,
        active_customers=2,
        suspended_customers=1,
        disabled_customers=0,
        canceled_customers=0,
        blocked_customers=1,
        other_customers=1,
        connection_type_counts=(
            RegionalConnectionTypeCount(code="wireless", count=2),
            RegionalConnectionTypeCount(code="wired", count=2),
            RegionalConnectionTypeCount(code="both", count=0),
        ),
        unspecified_customers=1,
        money=(
            RegionalReportMoney(
                currency="NGN",
                billed=Decimal("1000"),
                collected=Decimal("800"),
                outstanding=Decimal("200"),
            ),
        ),
    )

    csv_text = build_regional_report_csv(
        RegionalReportData(
            rows=(row,),
            currency_totals=row.money,
            region_options=(),
            connection_type_columns=(
                RegionalConnectionTypeColumn(
                    code="wireless", name="Wireless", is_active=True
                ),
                RegionalConnectionTypeColumn(
                    code="wired", name="Wired", is_active=True
                ),
                RegionalConnectionTypeColumn(code="both", name="Both", is_active=True),
            ),
            date_from="2026-06-28",
            date_to="2026-08-28",
            selected_region_id=row.region_id,
            configured_region_count=1,
            total_customers=row.total_customers,
            total_active_services=row.active_services,
            unassigned_customers=0,
            primary_currency="NGN",
            primary_collected_max=Decimal("800"),
        )
    )

    assert "other_customers" in csv_text.splitlines()[0]
    assert "wireless_customers" in csv_text.splitlines()[0]
    assert "both_customers" in csv_text.splitlines()[0]
    assert "Gudu,NGN,1000,800,200,5,3,2,1,0,0,1,1,2,2,0,1" in csv_text


def test_regional_report_links_supported_customer_drilldowns_only():
    template = REGIONAL_REPORT_TEMPLATE.read_text(encoding="utf-8")

    assert "{{ customer_filter }}&status=suspended" in template
    assert "{{ customer_filter }}&status=disabled" in template
    assert "{{ customer_filter }}&status=canceled" in template
    assert "{{ customer_filter }}&status=blocked" in template
    assert 'title="View customers in {{ row.name }}"' in template
    assert "&connection_type=" not in template
    assert "active_service=" not in template


def test_regional_report_uses_one_assignment_query_for_all_metric_groups():
    source = Path("app/services/web_reports.py").read_text(encoding="utf-8")

    assert (
        "report_stmt = union_all(status_stmt, active_stmt, invoice_stmt, payment_stmt)"
        in source
    )
    assert source.count("db.execute(report_stmt)") == 1
    assert "MAX_REGIONAL_REPORT_DAYS = 366" in source


def test_pop_site_report_export_uses_regional_totals_and_separate_currencies():
    row = PopSiteRegionalRow(
        region_id="region-1",
        name="Gudu",
        color="#0ea5e9",
        pop_site_count=3,
        active_site_count=2,
        nas_count=6,
        active_customers=8,
        suspended_customers=2,
        money=(
            RegionalReportMoney("NGN", Decimal("1000"), Decimal("700"), Decimal("300")),
            RegionalReportMoney("USD", Decimal("20"), Decimal("15"), Decimal("5")),
        ),
    )
    data = PopSiteRegionalReportData(
        rows=(row,),
        currency_totals=row.money,
        region_options=(),
        date_from="2026-06-01",
        date_to="2026-06-30",
        selected_region_id=None,
        primary_currency="NGN",
        primary_collected_max=Decimal("700"),
    )

    lines = build_pop_site_regional_report_csv(data).splitlines()

    assert lines[0] == (
        "region,bts_pop_sites,nas_devices,active_customers,suspended_customers,"
        "currency,collected,billed,outstanding"
    )
    assert lines[1:] == [
        "Gudu,3,6,8,2,NGN,700,1000,300",
        "Gudu,3,6,8,2,USD,15,20,5",
    ]


def test_pop_site_report_template_shows_totals_and_keeps_view_in_filters():
    template = REGIONAL_REPORT_TEMPLATE.read_text(encoding="utf-8")

    assert 'name="view" value="{{ report_view }}"' in template
    assert "Show POP sites by region" in template
    assert "row.pop_site_count" in template
    assert "row.nas_count" in template
    assert "row.active_customers" in template
    assert "row.suspended_customers" in template
    assert "px-3 py-2 text-sm" in template
    assert "NGN collections" not in template


def test_regional_reports_count_services_by_their_own_nas_links(
    db_session, pop_site, subscriber, catalog_offer
):
    subscriber.user_type = UserType.customer
    mapped_nas = NasDevice(
        name=f"Mapped report NAS {uuid4().hex}",
        pop_site_id=pop_site.id,
        is_active=True,
    )
    unmapped_nas = NasDevice(
        name=f"Unmapped report NAS {uuid4().hex}",
        pop_site_id=pop_site.id,
        is_active=True,
    )
    region = CustomerRegion(
        name=f"Report region {uuid4().hex}", nas_devices=[mapped_nas]
    )
    db_session.add_all([mapped_nas, unmapped_nas, region])
    db_session.commit()
    db_session.add_all(
        [
            Subscription(
                subscriber_id=subscriber.id,
                offer_id=catalog_offer.id,
                provisioning_nas_device_id=nas.id,
                status=SubscriptionStatus.active,
            )
            for nas in (mapped_nas, unmapped_nas)
        ]
    )
    db_session.commit()

    query = RegionalReportQuery(
        date_from=date(2026, 6, 1), date_to=date(2026, 6, 30), region_id=None
    )
    customer_report = get_regional_report_data(db_session, query=query)
    by_name = {row.name: row for row in customer_report.rows}
    assert customer_report.total_active_services == 2
    assert by_name[region.name].active_services == 1
    assert by_name["Unassigned"].active_services == 1

    pop_report = get_pop_site_regional_report_data(db_session, query=query)
    pop_by_name = {row.name: row for row in pop_report.rows}
    assert pop_by_name[region.name].pop_site_count == 1
    assert pop_by_name[region.name].nas_count == 1
    assert pop_by_name[region.name].active_customers == 1
    assert pop_by_name["Unassigned"].nas_count == 1
    assert pop_by_name["Unassigned"].active_customers == 1
