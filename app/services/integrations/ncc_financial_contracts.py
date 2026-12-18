"""Typed NCC financial read port and explicit ERP wire decoding."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class FinancialYearQuery:
    year: int

    def __post_init__(self) -> None:
        if not 1900 <= self.year <= 9999:
            raise ValueError("Reporting year must be between 1900 and 9999")


@dataclass(frozen=True)
class FinancialLine:
    name: str
    amount: str | None
    account_code: str | None = None
    category: str | None = None


@dataclass(frozen=True)
class FinancialSection:
    title: str
    lines: tuple[FinancialLine, ...]


@dataclass(frozen=True)
class FinancialSource:
    year: int
    start: date
    end: date
    balance_as_of: date
    summary: tuple[FinancialLine, ...]
    sections: tuple[FinancialSection, ...]
    is_balanced: bool | None
    currency: str | None
    note: str | None


def _mapping(value: object) -> Mapping[str, object]:
    if not isinstance(value, dict) or not all(isinstance(k, str) for k in value):
        raise ValueError("Invalid ERP financial report object")
    return value


def _text(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Invalid ERP financial report text")
    return value.strip() or None


def _date(value: object) -> date:
    text = _text(value)
    if text is None:
        raise ValueError("ERP financial report has no reporting date")
    return date.fromisoformat(text)


def decode_financial_source(
    payload: Mapping[str, object], *, query: FinancialYearQuery
) -> FinancialSource:
    """Decode provider display amounts without calculating or inferring totals.

    This is a transport boundary. Missing values remain missing, genuine zero
    strings remain zero, and a different annual period is refused.
    """
    period = _mapping(payload.get("period"))
    income_period = _mapping(period.get("income_statement"))
    start, end = _date(income_period.get("start")), _date(income_period.get("end"))
    balance_as_of = _date(period.get("balance_sheet_as_of"))
    if (
        period.get("year") != query.year
        or start != date(query.year, 1, 1)
        or end != date(query.year, 12, 31)
        or balance_as_of != end
    ):
        raise ValueError("ERP returned a different financial reporting period")
    summary = _mapping(payload.get("summary"))
    detail = _mapping(payload.get("detail"))
    sections: list[FinancialSection] = []
    for key, title in (
        ("income_statement_lines", "Profit or Loss"),
        ("current_assets", "Current assets"),
        ("non_current_assets", "Non-current assets"),
        ("current_liabilities", "Current liabilities"),
        ("non_current_liabilities", "Non-current liabilities"),
        ("equity", "Equity"),
        ("expense_by_category", "Expense breakdown"),
    ):
        rows = detail.get(key)
        if rows is None:
            rows = []
        if not isinstance(rows, list):
            raise ValueError("Invalid ERP financial report lines")
        lines: list[FinancialLine] = []
        for value in rows:
            row = _mapping(value)
            name = _text(
                row.get("account_name")
                if key == "expense_by_category"
                else row.get("name")
            )
            if name is None:
                raise ValueError("ERP financial report line has no name")
            lines.append(
                FinancialLine(
                    name,
                    _text(row.get("amount")),
                    _text(row.get("account_code")),
                    _text(row.get("category")),
                )
            )
        sections.append(FinancialSection(title, tuple(lines)))
    is_balanced = summary.get("is_balanced")
    if is_balanced is not None and not isinstance(is_balanced, bool):
        raise ValueError("Invalid ERP balance status")
    return FinancialSource(
        year=query.year,
        start=start,
        end=end,
        balance_as_of=balance_as_of,
        summary=tuple(
            FinancialLine(label, _text(summary.get(key)))
            for key, label in (
                ("total_revenue", "Revenue"),
                ("total_operating_expenses", "Operating expenses"),
                ("net_income", "Net income"),
                ("total_assets", "Assets"),
                ("total_liabilities", "Liabilities"),
                ("total_equity", "Equity"),
            )
        ),
        sections=tuple(sections),
        is_balanced=is_balanced,
        currency=_text(payload.get("currency")),
        note=_text(payload.get("note")),
    )
