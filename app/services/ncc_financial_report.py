"""Read-only annual NCC financial UI projection; ERP owns all figures."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from urllib.parse import urlencode

from sqlalchemy.orm import Session

from app.services import backoffice
from app.services.domain_errors import DomainError
from app.services.integrations.diagnostics import OperationDiagnostic, safe_diagnostic
from app.services.integrations.ncc_financial_contracts import (
    FinancialSource,
    FinancialYearQuery,
)


class FinancialReportError(DomainError):
    """Invalid annual report query."""


class FinancialReportStatus(StrEnum):
    available = "available"
    unavailable = "unavailable"
    invalid_response = "invalid_response"


@dataclass(frozen=True)
class FinancialReportQuery:
    year: int | None = None
    date_from: str | None = None
    date_to: str | None = None
    as_of: str | None = None


@dataclass(frozen=True)
class FinancialReport:
    year: int
    retrieved_at: datetime
    status: FinancialReportStatus
    source: FinancialSource | None
    message: str | None
    json_url: str
    overview_url: str
    report_url: str
    date_from: str | None
    date_to: str | None
    as_of: str | None


def query_report(*, db: Session, query: FinancialReportQuery) -> FinancialReport:
    """Fetch only financials; unrelated missing pack sections cannot block it."""
    observed_at = datetime.now(UTC)
    year = query.year if query.year is not None else observed_at.year - 1
    try:
        request = FinancialYearQuery(year=year)
    except ValueError as exc:
        raise FinancialReportError(
            code="ui.ncc_financial_report.invalid_query", message=str(exc)
        ) from exc
    params = {"year": str(year)}
    for name, value in (
        ("date_from", query.date_from),
        ("date_to", query.date_to),
        ("as_of", query.as_of),
    ):
        if value:
            params[name] = value
    source = None
    message = None
    status = FinancialReportStatus.available
    try:
        with backoffice.build_gateway(db) as client:
            source = client.read_ncc_financials(query=request)
    except ValueError:
        status = FinancialReportStatus.invalid_response
        message = "ERP returned incomplete or inconsistent financial report data. Review the source report in ERP."
    except Exception as exc:
        status = FinancialReportStatus.unavailable
        diagnostic = getattr(exc, "diagnostic", None)
        message = (
            diagnostic.message
            if isinstance(diagnostic, OperationDiagnostic)
            else safe_diagnostic(code="transport_unavailable").message
        )
    return FinancialReport(
        year=year,
        retrieved_at=observed_at,
        status=status,
        source=source,
        message=message,
        json_url="/admin/reports/ncc-regulatory-pack?" + urlencode(params),
        overview_url="/admin/reports/ncc-pack?" + urlencode(params),
        report_url="/admin/reports/ncc-pack?"
        + urlencode({**params, "tab": "financials"}),
        date_from=query.date_from,
        date_to=query.date_to,
        as_of=query.as_of,
    )
