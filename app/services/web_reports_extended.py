"""Extended report service functions for 04_administration features."""

from __future__ import annotations

import calendar
import csv
import io
import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from itertools import chain

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.services import admin_report_records, tax_accounting
from app.services.billing import reporting as billing_reporting
from app.services.common import parse_date_filter as _parse_date
from app.services.ui_contracts import ChartProjection, ChartSeries, StateValue

logger = logging.getLogger(__name__)


class ExtendedReportExportKind(StrEnum):
    subscriber_growth = "subscriber-growth"
    usage_by_plan = "usage-by-plan"
    upcoming_charges = "upcoming-charges"
    revenue_per_plan = "revenue-per-plan"
    invoices = "invoices"
    statements = "statements"
    tax = "tax"
    mrr = "mrr"
    new_services = "new-services"
    custom_pricing = "custom-pricing"
    revenue_categories = "revenue-categories"


@dataclass(frozen=True, slots=True)
class ExtendedReportExportQuery:
    kind: ExtendedReportExportKind
    date_from: str | None = None
    date_to: str | None = None
    status: str | None = None
    year: int | None = None
    days: int = 30
    mode: str = "postpaid"
    state: str = "all"
    band: str | None = None
    include_funded: bool | None = None
    period: billing_reporting.UpcomingChargePeriod | None = None
    record_query: admin_report_records.RecordReportQuery | None = None
    plan_query: billing_reporting.PlanReportQuery | None = None


@dataclass(frozen=True, slots=True)
class CsvReportExport:
    filename: str
    content: str


def _csv_content(headers: Sequence[str], rows: Iterable[Sequence[object]]) -> str:
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(headers)
    writer.writerows(tuple(_csv_value(value) for value in row) for row in rows)
    return output.getvalue()


def _csv_value(value: object) -> object:
    primitive = getattr(value, "value", value)
    if isinstance(primitive, (datetime,)):
        return primitive.isoformat()
    return primitive


def _value(row: object, key: str, default: object = "") -> object:
    if isinstance(row, dict):
        return row.get(key, default)
    return getattr(row, key, default)


def _default_report_window(days: int | None = 30) -> tuple[datetime, datetime]:
    end = datetime.now(UTC)
    start = end - timedelta(days=days or 30)
    return start, end


def _resolve_report_window(
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    days: int | None = 30,
) -> tuple[datetime, datetime, str, str]:
    start, end = _default_report_window(days)
    parsed_from = _parse_date(date_from)
    parsed_to = _parse_date(date_to)
    if parsed_from is not None:
        start = parsed_from
    if parsed_to is not None:
        end = parsed_to + timedelta(days=1)
    if end <= start:
        end = start + timedelta(days=1)
    return (
        start,
        end,
        start.date().isoformat(),
        (end - timedelta(days=1)).date().isoformat(),
    )


def _gb_from_avg_bps(
    avg_bps: float | int | Decimal | None, span_seconds: float
) -> float:
    return (float(avg_bps or 0) / 8.0 * span_seconds) / (1024**3)


# ---------------------------------------------------------------------------
# 4.25 Subscriber Growth Chart
# ---------------------------------------------------------------------------


def get_subscriber_growth_data(db: Session, *, days: int = 30) -> dict:
    """Daily subscriber counts by status over last N days.

    Read owner: app.services.subscriber_growth — this function composes the
    owner's counts/series and owns presentation only.
    """
    from app.services import subscriber_growth

    signups = subscriber_growth.daily_cumulative_signups(db, days=days)

    return {
        "total_subscribers": signups["total"],
        "status_counts": subscriber_growth.status_counts(db),
        "new_this_month": signups["new_this_month"],
        "chart_labels": signups["labels"],
        "chart_data": signups["data"],
        "days": days,
    }


# ---------------------------------------------------------------------------
# 4.28 Upcoming Charges / Future Charges
# ---------------------------------------------------------------------------


def get_upcoming_charges_data(
    db: Session,
    *,
    mode: str = "postpaid",
    state: str = "all",
    band: str | None = None,
    include_funded: bool | None = None,
    period: billing_reporting.UpcomingChargePeriod | None = None,
    page: int = 1,
    per_page: int = 25,
    include_summary: bool = False,
) -> dict:
    """Present one lazy page from the registered billing reporting owner."""
    from app.services import display_format
    from app.services.prepaid_currency import resolve_prepaid_enforcement_currency

    try:
        selected_mode = billing_reporting.UpcomingChargeMode(mode)
    except ValueError:
        selected_mode = billing_reporting.UpcomingChargeMode.postpaid
    try:
        selected_state = billing_reporting.UpcomingChargeState(state)
    except ValueError:
        selected_state = billing_reporting.UpcomingChargeState.all

    config, result = billing_reporting.get_upcoming_charges_page(
        db,
        query=billing_reporting.UpcomingChargesQuery(
            mode=selected_mode,
            state=selected_state,
            band_key=band,
            include_funded=include_funded,
            page=page,
            per_page=per_page,
            period=period,
            include_summary=include_summary,
        ),
    )
    prepaid_currency = resolve_prepaid_enforcement_currency(db)
    bands = []
    for item in config.prepaid_amount_bands:
        minimum = display_format.format_money(item.minimum, currency=prepaid_currency)
        maximum = (
            display_format.format_money(item.maximum, currency=prepaid_currency)
            if item.maximum is not None
            else None
        )
        bands.append(
            {
                "key": item.key,
                "label": f"{minimum} – {maximum}" if maximum else f"{minimum}+",
            }
        )
    charges = [
        {
            "account_id": row.account_id,
            "customer_url": (
                f"/admin/customers/{'business' if row.is_business else 'person'}/"
                f"{row.account_id}"
            ),
            "subscription_id": row.subscription_id,
            "invoice_id": row.invoice_id,
            "customer_name": row.customer_name,
            "reference": row.reference,
            "plan_name": row.plan_name,
            "mode": row.billing_mode.value,
            "due_at": row.due_at,
            "days_remaining": row.days_remaining,
            "amount_display": display_format.format_money(
                row.amount, currency=row.currency
            ),
            "funding_display": display_format.format_money(
                row.available_funding, currency=row.currency
            ),
            "needed_display": display_format.format_money(
                row.amount_needed, currency=row.currency
            ),
            "status_label": row.status_label,
            "status_tone": row.status_tone,
        }
        for row in result.rows
    ]
    resolved_include_funded = (
        config.include_funded_prepaid_default
        if include_funded is None
        else include_funded
    )
    summary = result.summary
    if include_summary and summary is None:
        raise RuntimeError("Upcoming Charges summary was not returned")
    summary_amounts = (
        tuple(
            {
                "expected": display_format.format_money(
                    item.expected, currency=item.currency
                ),
                "received": display_format.format_money(
                    item.received, currency=item.currency
                ),
                "not_received": display_format.format_money(
                    item.not_received, currency=item.currency
                ),
            }
            for item in summary.amounts
        )
        if summary is not None
        else ()
    )
    return {
        "charges": charges,
        "candidate_count": result.candidate_count,
        "page": result.page,
        "per_page": result.per_page,
        "has_previous": result.has_previous,
        "has_next": result.has_next,
        "mode": selected_mode.value,
        "state": selected_state.value,
        "selected_band": band or "",
        "include_funded": resolved_include_funded,
        "amount_bands": bands,
        "postpaid_lead_days": config.postpaid_lead_days,
        "prepaid_lead_days": config.prepaid_lead_days,
        "selected_month": period.month if period else None,
        "selected_year": period.year if period else None,
        "month_options": tuple(
            (month, calendar.month_name[month]) for month in range(1, 13)
        ),
        "summary_amounts": summary_amounts,
        "summary_unpriced_count": summary.unpriced_count if summary is not None else 0,
    }


# ---------------------------------------------------------------------------
# 4.31 Statements
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 4.32 Tax Report
# ---------------------------------------------------------------------------


def get_tax_report_data(
    db: Session,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    sections: tax_accounting.TaxReportSections = tax_accounting.TaxReportSections(),
) -> dict[str, object]:
    """Delegate tax-report meaning to the tax-accounting owner."""

    return tax_accounting.build_tax_report(
        db,
        date_from=date_from,
        date_to=date_to,
        sections=sections,
    ).to_context()


# ---------------------------------------------------------------------------
# 4.36 MRR Net Change
# ---------------------------------------------------------------------------


def get_mrr_data(
    db: Session,
    year: int | None = None,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
) -> dict:
    """Monthly recurring revenue movement with real subscription data.

    The per-month movement counts are owned by billing.reporting
    (get_subscription_movement); this function windows the months to the
    requested date range and presents them.
    """
    from app.services.billing import reporting as billing_reporting

    parsed_from = _parse_date(date_from)
    parsed_to = _parse_date(date_to)
    if parsed_from is not None:
        year = parsed_from.year
    if not year:
        year = datetime.now(UTC).year
    range_start = parsed_from
    range_end = parsed_to + timedelta(days=1) if parsed_to is not None else None

    movement = billing_reporting.get_subscription_movement(db, year=year)

    months = []
    for m, entry in enumerate(movement, start=1):
        month_start = datetime(year, m, 1, tzinfo=UTC)
        if m < 12:
            month_end = datetime(year, m + 1, 1, tzinfo=UTC)
        else:
            month_end = datetime(year + 1, 1, 1, tzinfo=UTC)

        if range_start is not None and month_end <= range_start:
            continue
        if range_end is not None and month_start >= range_end:
            continue

        months.append(entry)

    total = billing_reporting.get_active_subscription_count(db)

    return {
        "months": months,
        "year": year,
        "total_subscribers": total,
        "date_from": date_from or "",
        "date_to": date_to or "",
    }


# ---------------------------------------------------------------------------
# 4.37 New Services
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Bandwidth & Usage Analytics
# ---------------------------------------------------------------------------


def get_bandwidth_report_data(
    db: Session,
    *,
    days: int | None = 30,
    date_from: str | None = None,
    date_to: str | None = None,
    show_chart: bool = False,
) -> dict:
    """Network usage analytics — total usage, per-plan, top consumers.

    The window aggregations are owned by app.services.usage_summary; this
    function composes them and owns presentation (unit conversion, rounding,
    chart shaping) only.
    """
    from app.models.catalog import CatalogOffer, Subscription
    from app.models.subscriber import Subscriber
    from app.services import usage_summary

    start, end, date_from_value, date_to_value = _resolve_report_window(
        date_from=date_from,
        date_to=date_to,
        days=days,
    )
    span_seconds = max(0.0, (end - start).total_seconds())
    usage = usage_summary.subscription_bandwidth_usage_subquery(
        start, end, span_seconds
    )

    totals = usage_summary.bandwidth_report_totals(db, usage)
    usage_bytes = totals["usage_bytes"]
    avg_rx = totals["avg_rx"]
    avg_tx = totals["avg_tx"]
    peak_rx = totals["peak_rx"]
    peak_tx = totals["peak_tx"]
    active_subs = totals["active_subs"]
    total_gb = usage_bytes / (1024**3)

    top_rows = db.execute(
        select(
            usage.c.subscription_id,
            usage.c.avg_total,
            usage.c.usage_bytes,
            Subscriber.first_name,
            Subscriber.last_name,
            Subscriber.company_name,
            Subscriber.display_name,
            CatalogOffer.name.label("plan_name"),
        )
        .select_from(usage)
        .join(Subscription, Subscription.id == usage.c.subscription_id, isouter=True)
        .join(Subscriber, Subscriber.id == Subscription.subscriber_id, isouter=True)
        .join(CatalogOffer, CatalogOffer.id == Subscription.offer_id, isouter=True)
        .order_by(usage.c.usage_bytes.desc())
        .limit(20)
    ).all()

    top_consumers = [
        {
            "subscriber": (
                r.company_name
                or r.display_name
                or f"{r.first_name or ''} {r.last_name or ''}".strip()
                or "Unknown"
            ),
            "plan": r.plan_name or "Unknown",
            "avg_mbps": round(float(r.avg_total or 0) / 1_000_000, 2),
            "usage_gb": round(float(r.usage_bytes or 0) / (1024**3), 2),
        }
        for r in top_rows
    ]

    plan_rows = usage_summary.bandwidth_usage_by_plan(db, usage)
    usage_by_plan = [
        {
            "name": r.name or "Unlinked",
            "avg_mbps": round(float(r.avg_bps or 0) / 1_000_000, 2),
            "usage_gb": round(float(r.usage_bytes or 0) / (1024**3), 2),
            "subscribers": r.sub_count,
        }
        for r in plan_rows
    ]

    return {
        "days": days,
        "date_from": date_from_value,
        "date_to": date_to_value,
        "show_chart": show_chart,
        "total_gb": round(total_gb, 2),
        "avg_rx_mbps": round(avg_rx / 1_000_000, 2),
        "avg_tx_mbps": round(avg_tx / 1_000_000, 2),
        "peak_rx_mbps": round(peak_rx / 1_000_000, 2),
        "peak_tx_mbps": round(peak_tx / 1_000_000, 2),
        "active_subscribers": active_subs,
        "chart_labels": [],
        "chart_rx": [],
        "chart_tx": [],
        "plan_chart_labels": [row["name"] for row in usage_by_plan[:20]],
        "plan_chart_values": [row["usage_gb"] for row in usage_by_plan[:20]],
        "top_consumers": top_consumers,
        "usage_by_plan": usage_by_plan,
    }


def build_bandwidth_report_export_csv(data: dict) -> str:
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Bandwidth & Usage Report"])
    writer.writerow(["date_from", data.get("date_from", "")])
    writer.writerow(["date_to", data.get("date_to", "")])
    writer.writerow(["total_usage_gb", data.get("total_gb", 0)])
    writer.writerow(["active_subscribers", data.get("active_subscribers", 0)])
    writer.writerow([])
    writer.writerow(["Usage by Plan"])
    writer.writerow(["plan", "usage_gb", "avg_mbps", "subscribers"])
    for row in data.get("usage_by_plan", []):
        writer.writerow(
            [
                row.get("name", ""),
                row.get("usage_gb", 0),
                row.get("avg_mbps", 0),
                row.get("subscribers", 0),
            ]
        )
    writer.writerow([])
    writer.writerow(["Top Consumers"])
    writer.writerow(["subscriber", "plan", "usage_gb", "avg_mbps"])
    for row in data.get("top_consumers", []):
        writer.writerow(
            [
                row.get("subscriber", ""),
                row.get("plan", ""),
                row.get("usage_gb", 0),
                row.get("avg_mbps", 0),
            ]
        )
    content = output.getvalue()
    output.close()
    return content


# ---------------------------------------------------------------------------
# Revenue by Category (real data from invoice lines + offers)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RevenueCategoryReportRow:
    name: str
    invoice_count: int
    revenue: float


@dataclass(frozen=True, slots=True)
class RevenueCategoriesReportData:
    categories: tuple[RevenueCategoryReportRow, ...]
    category_count: StateValue
    total_revenue: StateValue
    revenue_mix_chart: ChartProjection

    @classmethod
    def unavailable(cls) -> RevenueCategoriesReportData:
        return cls(
            categories=(),
            category_count=StateValue.unavailable(),
            total_revenue=StateValue.unavailable(),
            revenue_mix_chart=ChartProjection.unavailable(
                "Revenue category data is temporarily unavailable."
            ),
        )


def get_revenue_categories_data(db: Session) -> RevenueCategoriesReportData:
    """Revenue segmented by offer service type (read owner: billing.reporting)."""
    from app.services.billing import reporting as billing_reporting

    rows = billing_reporting.get_revenue_by_service_type(db=db)
    categories = tuple(
        RevenueCategoryReportRow(
            name=(
                row.service_type.value
                if row.service_type is not None
                else "Uncategorized"
            ),
            invoice_count=row.invoice_count,
            revenue=float(row.total),
        )
        for row in rows
    )

    total_revenue = sum(category.revenue for category in categories)
    chart_categories = tuple(
        category for category in categories if category.revenue > 0
    )
    if not categories:
        revenue_mix_chart = ChartProjection.empty(
            "No categorized invoice revenue is available."
        )
    elif not chart_categories:
        revenue_mix_chart = ChartProjection.empty(
            "Categorized invoice lines contain no positive revenue."
        )
    else:
        revenue_mix_chart = ChartProjection.present(
            labels=tuple(category.name for category in chart_categories),
            series=(
                ChartSeries(
                    label="Revenue",
                    values=tuple(category.revenue for category in chart_categories),
                ),
            ),
            as_of=datetime.now(UTC),
        )
    return RevenueCategoriesReportData(
        categories=categories,
        category_count=StateValue.present(len(categories)),
        total_revenue=StateValue.present(total_revenue),
        revenue_mix_chart=revenue_mix_chart,
    )


def build_extended_report_export(
    db: Session, query: ExtendedReportExportQuery
) -> CsvReportExport:
    """Build a CSV from the same owned projection used by the report page."""

    kind = query.kind
    headers: Sequence[str]
    rows: Iterable[Sequence[object]]
    if query.record_query is not None:
        headers = admin_report_records.CSV_HEADERS[query.record_query.report]
        rows = admin_report_records.export_rows(db, query=query.record_query)
    elif kind is ExtendedReportExportKind.subscriber_growth:
        data = get_subscriber_growth_data(db, days=query.days)
        headers = ("date", "total_subscribers")
        rows = zip(data["chart_labels"], data["chart_data"], strict=True)
    elif kind is ExtendedReportExportKind.usage_by_plan:
        headers = ("plan", "price", "subscribers")
        rows = (
            (row.name, "", row.count)
            for row in billing_reporting.iter_plan_report_rows(
                db=db,
                query=query.plan_query
                or billing_reporting.PlanReportQuery(
                    billing_reporting.PlanReportKind.usage
                ),
            )
        )
    elif kind is ExtendedReportExportKind.upcoming_charges:
        charge_rows: list[Sequence[object]] = []
        page = 1
        while True:
            data = get_upcoming_charges_data(
                db,
                mode=query.mode,
                state=query.state,
                band=query.band,
                include_funded=query.include_funded,
                period=query.period,
                page=page,
                per_page=50,
            )
            charge_rows.extend(
                (
                    _value(row, "customer_name"),
                    _value(row, "plan_name"),
                    _value(row, "reference"),
                    _value(row, "mode"),
                    _value(row, "due_at"),
                    _value(row, "days_remaining"),
                    _value(row, "amount_display"),
                    _value(row, "funding_display"),
                    _value(row, "needed_display"),
                    _value(row, "status_label"),
                )
                for row in data["charges"]
            )
            if not data["has_next"]:
                break
            page += 1
        headers = (
            "customer",
            "plan",
            "reference",
            "billing_mode",
            "due_at",
            "days_remaining",
            "amount",
            "available_funding",
            "amount_needed",
            "status",
        )
        rows = charge_rows
    elif kind is ExtendedReportExportKind.revenue_per_plan:
        headers = ("plan", "price", "invoices", "revenue")
        rows = (
            (row.name, "", row.count, row.revenue)
            for row in billing_reporting.iter_plan_report_rows(
                db=db,
                query=query.plan_query
                or billing_reporting.PlanReportQuery(
                    billing_reporting.PlanReportKind.revenue,
                    date_from=date.fromisoformat(query.date_from)
                    if query.date_from
                    else None,
                    date_to=date.fromisoformat(query.date_to)
                    if query.date_to
                    else None,
                ),
            )
        )
    elif kind is ExtendedReportExportKind.tax:
        all_records = tax_accounting.TaxReportSectionQuery(page_size=None)
        report = tax_accounting.build_tax_report(
            db,
            date_from=query.date_from,
            date_to=query.date_to,
            sections=tax_accounting.TaxReportSections(
                all_records, all_records, all_records
            ),
        )
        headers = (
            "record_type",
            "reference",
            "recognized_at",
            "currency",
            "tax_amount",
            "gross_amount",
            "status",
        )
        rows = chain(
            (
                (
                    "invoice",
                    r.invoice_number or str(r.invoice_id),
                    r.tax_point_at,
                    r.currency,
                    r.tax_amount,
                    r.gross_amount,
                    r.status,
                )
                for r in report.invoice_rows
            ),
            (
                (
                    "credit_note",
                    r.credit_number or str(r.credit_note_id),
                    r.recognized_at,
                    r.currency,
                    r.tax_adjustment_amount,
                    r.gross_credit_amount,
                    r.status,
                )
                for r in report.credit_note_rows
            ),
            (
                (
                    "withholding_tax",
                    str(r.record_id),
                    r.recognized_at,
                    r.currency,
                    r.wht_amount,
                    r.gross_amount,
                    r.status.value,
                )
                for r in report.wht_rows
            ),
        )
    elif kind is ExtendedReportExportKind.mrr:
        data = get_mrr_data(
            db, query.year, date_from=query.date_from, date_to=query.date_to
        )
        headers = ("month", "start", "new", "cancellations", "end", "net_change")
        rows = (
            tuple(
                _value(r, key)
                for key in (
                    "month",
                    "start_count",
                    "new",
                    "cancellations",
                    "end_count",
                    "net_change",
                )
            )
            for r in data["months"]
        )
    else:
        data = get_revenue_categories_data(db)
        headers = ("category", "invoices", "revenue")
        rows = (
            tuple(_value(r, key) for key in ("name", "invoice_count", "revenue"))
            for r in data.categories
        )
    return CsvReportExport(
        filename=f"{kind.value}.csv", content=_csv_content(headers, rows)
    )
