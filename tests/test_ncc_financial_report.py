"""Financial read UI uses source amounts, exact annual dates and safe states."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from jinja2 import (
    ChoiceLoader,
    DictLoader,
    Environment,
    FileSystemLoader,
    select_autoescape,
)
from sqlalchemy.orm import Session

from app.services import ncc_financial_report as report_service
from app.services.backoffice import BackofficeGateway
from app.services.integrations.ncc_financial_contracts import (
    FinancialSource,
    FinancialYearQuery,
    decode_financial_source,
)


def payload() -> dict[str, object]:
    return {
        "period": {
            "year": 2025,
            "income_statement": {"start": "2025-01-01", "end": "2025-12-31"},
            "balance_sheet_as_of": "2025-12-31",
        },
        "summary": {
            "total_revenue": "₦1,234.50",
            "net_income": "0.00",
            "is_balanced": False,
        },
        "detail": {
            "income_statement_lines": [
                {"name": "Revenue <script>", "amount": "₦1,234.50"}
            ],
            "expense_by_category": [
                {
                    "account_code": "5100",
                    "account_name": "Energy",
                    "category": "Operations",
                    "amount": "100.00",
                }
            ],
        },
        "note": "<script>upstream</script>",
    }


def source() -> FinancialSource:
    return decode_financial_source(payload(), query=FinancialYearQuery(2025))


def test_source_retains_zero_missing_amounts_and_account_metadata() -> None:
    result = source()
    assert result.summary[2].amount == "0.00"
    assert result.summary[1].amount is None
    assert result.sections[-1].lines[0].account_code == "5100"
    assert result.sections[-1].lines[0].category == "Operations"
    assert result.currency is None


@pytest.mark.parametrize("field", ["year", "income_statement", "balance_sheet_as_of"])
def test_source_refuses_an_incorrect_annual_period(field: str) -> None:
    data = payload()
    period = dict(data["period"])
    period[field] = (
        {"start": "2025-02-01", "end": "2025-12-31"}
        if field == "income_statement"
        else (2024 if field == "year" else "2025-12-30")
    )
    data["period"] = period
    with pytest.raises(ValueError):
        decode_financial_source(data, query=FinancialYearQuery(2025))


def test_query_calls_typed_port_once_and_preserves_navigation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = Mock()
    client.__enter__ = Mock(return_value=client)
    client.__exit__ = Mock(return_value=None)
    client.read_ncc_financials.return_value = source()
    monkeypatch.setattr(report_service.backoffice, "build_gateway", lambda db: client)
    result = report_service.query_report(
        db=Mock(),
        query=report_service.FinancialReportQuery(
            year=2025, as_of="2025-12-31", date_from="2025-01-01", date_to="2025-12-31"
        ),
    )
    client.read_ncc_financials.assert_called_once_with(query=FinancialYearQuery(2025))
    assert result.status is report_service.FinancialReportStatus.available
    assert "year=2025" in result.json_url
    assert "as_of=2025-12-31" in result.overview_url
    assert "date_from=2025-01-01" in result.report_url
    assert "tab=financials" in result.report_url


@pytest.mark.parametrize(
    "error, status",
    [
        (RuntimeError("secret upstream payload"), "unavailable"),
        (ValueError("secret upstream payload"), "invalid_response"),
    ],
)
def test_query_failure_does_not_expose_upstream_text(
    monkeypatch: pytest.MonkeyPatch, error: Exception, status: str
) -> None:
    def fail(db: Session) -> BackofficeGateway:
        raise error

    monkeypatch.setattr(report_service.backoffice, "build_gateway", fail)
    result = report_service.query_report(
        db=Mock(), query=report_service.FinancialReportQuery(year=2025)
    )
    assert result.source is None
    assert result.status.value == status
    assert "secret" not in result.message


def render(report: report_service.FinancialReport, *, export: bool) -> str:
    env = Environment(
        loader=FileSystemLoader("templates"), autoescape=select_autoescape(["html"])
    )
    # Exercise the actual report template without unrelated DB-backed layout.
    env.loader = ChoiceLoader(
        [
            DictLoader({"layouts/admin.html": "{% block content %}{% endblock %}"}),
            env.loader,
        ]
    )
    env.globals.update(can=lambda request, permission: export)
    return env.get_template("admin/reports/ncc_financials.html").render(
        report=report, request=SimpleNamespace()
    )


def report() -> report_service.FinancialReport:
    return report_service.FinancialReport(
        year=2025,
        retrieved_at=datetime(2026, 1, 1, tzinfo=UTC),
        status=report_service.FinancialReportStatus.available,
        source=source(),
        message=None,
        json_url="/admin/reports/ncc-regulatory-pack?year=2025",
        overview_url="/admin/reports/ncc-pack?year=2025",
        report_url="/admin/reports/ncc-pack?tab=financials&year=2025",
        date_from=None,
        date_to=None,
        as_of="2025-12-31",
    )


def test_ui_shows_real_figures_warnings_and_escaped_source_text() -> None:
    body = render(report(), export=True)
    assert "₦1,234.50" in body
    assert "0.00" in body
    assert "Not supplied" in body
    assert "does not balance" in body
    assert "Revenue &lt;script&gt;" in body
    assert "<script>upstream</script>" not in body
    assert "Print / Save PDF" in body
    assert 'name="year"' in body and 'value="2025"' in body
    assert "2025-01-01" in body and "2025-12-31" in body


def test_read_only_ui_hides_export_actions() -> None:
    body = render(report(), export=False)
    assert "View JSON" not in body
    assert "Print / Save PDF" not in body
    assert "Revenue" in body


def test_unavailable_ui_has_no_financial_figures() -> None:
    from dataclasses import replace

    body = render(
        replace(
            report(),
            source=None,
            status=report_service.FinancialReportStatus.unavailable,
            message="ERP connection unavailable",
        ),
        export=True,
    )
    assert "Financial report unavailable" in body
    assert "₦1,234.50" not in body
    assert "Print / Save PDF" not in body


@pytest.mark.parametrize("year", [0, 1899, 10000])
def test_invalid_year_fails_before_fetch(
    monkeypatch: pytest.MonkeyPatch, year: int
) -> None:
    gateway = Mock()
    monkeypatch.setattr(report_service.backoffice, "build_gateway", gateway)
    with pytest.raises(report_service.FinancialReportError):
        report_service.query_report(
            db=Mock(), query=report_service.FinancialReportQuery(year=year)
        )
    gateway.assert_not_called()


def test_omitted_year_selects_last_completed_year(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway = Mock(side_effect=RuntimeError("offline"))
    monkeypatch.setattr(report_service.backoffice, "build_gateway", gateway)
    result = report_service.query_report(
        db=Mock(), query=report_service.FinancialReportQuery()
    )
    assert result.year == datetime.now(UTC).year - 1


def test_missing_reporting_dates_are_not_relabelled() -> None:
    data = payload()
    data["period"] = {"year": 2025}
    with pytest.raises(ValueError):
        decode_financial_source(data, query=FinancialYearQuery(2025))
