from datetime import UTC, datetime
from pathlib import Path

from app.services import ticket_sla_reports, web_reports_extended
from app.services.billing import reporting

REPORT_TEMPLATES = Path("templates/admin/reports")


def test_every_previously_uncovered_report_exposes_an_export_control() -> None:
    expected = {
        "customer_retention_tracker.html": "/admin/customer-retention/export",
        "churn.html": "/admin/reports/churn/export",
        "ticket_sla.html": "/admin/reports/ticket-sla/export",
        "discounts.html": "/admin/reports/discounts/export",
        "subscriber_growth.html": "/admin/reports/extended-export/subscriber-growth",
        "usage_by_plan.html": "/admin/reports/extended-export/usage-by-plan",
        "upcoming_charges.html": "/admin/reports/extended-export/upcoming-charges",
        "revenue_per_plan.html": "/admin/reports/extended-export/revenue-per-plan",
        "invoices.html": "/admin/reports/extended-export/invoices",
        "statements.html": "/admin/reports/extended-export/statements",
        "tax.html": "/admin/reports/extended-export/tax",
        "mrr.html": "/admin/reports/extended-export/mrr",
        "new_services.html": "/admin/reports/extended-export/new-services",
        "custom_pricing.html": "/admin/reports/extended-export/custom-pricing",
        "revenue_categories.html": "/admin/reports/extended-export/revenue-categories",
    }
    for template_name, endpoint in expected.items():
        source = (REPORT_TEMPLATES / template_name).read_text(encoding="utf-8")
        assert endpoint in source


def test_plan_reports_use_the_shared_search_and_pagination_form() -> None:
    for name in ("usage_by_plan.html", "revenue_per_plan.html"):
        source = (REPORT_TEMPLATES / name).read_text(encoding="utf-8")
        assert '{% extends "admin/reports/_record_report.html" %}' in source
        assert "{% set search_filter = true %}" in source
    layout = (REPORT_TEMPLATES / "_record_report.html").read_text(encoding="utf-8")
    assert 'for="report-search"' in layout
    assert 'id="report-search" name="search" type="search"' in layout
    assert "list_pagination(report.list_query, report.page_meta" in layout


def test_subscriber_growth_export_uses_the_owned_chart_projection(monkeypatch) -> None:
    monkeypatch.setattr(
        web_reports_extended,
        "get_subscriber_growth_data",
        lambda _db, *, days: {
            "chart_labels": ["2026-08-30", "2026-08-31"],
            "chart_data": [10, 12],
        },
    )

    export = web_reports_extended.build_extended_report_export(
        object(),
        web_reports_extended.ExtendedReportExportQuery(
            kind=web_reports_extended.ExtendedReportExportKind.subscriber_growth,
            days=2,
        ),
    )

    assert export.filename == "subscriber-growth.csv"
    assert export.content.splitlines() == [
        "date,total_subscribers",
        "2026-08-30,10",
        "2026-08-31,12",
    ]


def test_upcoming_charges_export_preserves_the_redesigned_report_filters(
    monkeypatch,
) -> None:
    captured = {}

    def fake_page(_db, **kwargs):
        captured.update(kwargs)
        return {
            "charges": [
                {
                    "customer_name": "Ada Customer",
                    "plan_name": "Business 100",
                    "reference": "INV-100",
                    "mode": "prepaid",
                    "due_at": "2026-09-01",
                    "days_remaining": 1,
                    "amount_display": "NGN 25,000.00",
                    "funding_display": "NGN 5,000.00",
                    "needed_display": "NGN 20,000.00",
                    "status_label": "Upcoming",
                }
            ],
            "has_next": False,
        }

    monkeypatch.setattr(web_reports_extended, "get_upcoming_charges_data", fake_page)
    export = web_reports_extended.build_extended_report_export(
        object(),
        web_reports_extended.ExtendedReportExportQuery(
            kind=web_reports_extended.ExtendedReportExportKind.upcoming_charges,
            mode="prepaid",
            state="upcoming",
            band="high",
            include_funded=True,
            period=reporting.UpcomingChargePeriod(year=2026, month=9),
        ),
    )

    assert captured == {
        "mode": "prepaid",
        "state": "upcoming",
        "band": "high",
        "include_funded": True,
        "period": reporting.UpcomingChargePeriod(year=2026, month=9),
        "page": 1,
        "per_page": 50,
    }
    assert "Ada Customer,Business 100,INV-100,prepaid" in export.content


def test_ticket_sla_export_preserves_the_filter_and_columns(monkeypatch) -> None:
    class SelectedRecords:
        def yield_per(self, batch_size: int) -> tuple[()]:
            assert batch_size > 0
            return ()

    def fake_selection(
        _db, *, query: ticket_sla_reports.TicketSlaExportQuery
    ) -> SelectedRecords:
        assert query.open_only
        return SelectedRecords()

    now = datetime(2026, 12, 1, tzinfo=UTC)
    record = ticket_sla_reports.TicketSlaViolationRecord(
        ticket_id="1",
        ticket_reference="TKT-1",
        ticket_url="/admin/support/tickets/TKT-1",
        title="Slow response",
        status="open",
        priority="high",
        region="Unassigned",
        service_team_id=None,
        service_team="Support",
        assignee_person_id=None,
        assignee="Agent",
        sla_status="open",
        started_at=now,
        due_at=now,
        breached_at=now,
        breach_minutes=60,
        breach_duration="1h",
    )

    monkeypatch.setattr(ticket_sla_reports, "_violation_selection", fake_selection)
    monkeypatch.setattr(
        ticket_sla_reports, "_project_violations", lambda _rows: iter((record,))
    )
    content = ticket_sla_reports.build_violation_export_csv(
        object(), ticket_sla_reports.TicketSlaExportQuery(open_only=True)
    )

    assert "ticket_reference,title,status,service_team,assignee" in content
    assert "TKT-1,Slow response,open,Support,Agent" in content
