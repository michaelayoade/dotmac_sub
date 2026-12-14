"""Extended report service functions for 04_administration features."""

from __future__ import annotations

import calendar
import csv
import io
import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.billing import Invoice
from app.schemas.status_presentation import StatusPresentation
from app.services.billing import reporting as billing_reporting
from app.services.common import parse_date_filter as _parse_date
from app.services.list_query import (
    ListDefinition,
    ListFieldDefinition,
    ListQuery,
    PageMeta,
)
from app.services.status_presentation import invoice_status_presentation
from app.services.ui_contracts import ChartProjection, ChartSeries, StateValue

logger = logging.getLogger(__name__)

INVOICE_REPORT_LIST = ListDefinition(
    key="invoice-report",
    fields=(
        ListFieldDefinition(
            "invoice_number", "Invoice number", searchable=True, sortable=True
        ),
        ListFieldDefinition("status", "Status", filterable=True, sortable=True),
        ListFieldDefinition("issued_at", "Issued", sortable=True),
        ListFieldDefinition("total", "Total", sortable=True),
        ListFieldDefinition("date_from", "From", filterable=True),
        ListFieldDefinition("date_to", "To", filterable=True),
    ),
    default_sort="issued_at",
)


@dataclass(frozen=True, slots=True)
class InvoiceReportPage:
    invoices: tuple[Invoice, ...]
    invoice_status_presentations: dict[str, StatusPresentation]
    list_query: ListQuery
    page_meta: PageMeta

    def to_context(self) -> dict[str, object]:
        return {
            "invoices": self.invoices,
            "invoice_status_presentations": self.invoice_status_presentations,
            "list_query": self.list_query,
            "page_meta": self.page_meta,
            "date_from": self.list_query.filter_value("date_from") or "",
            "date_to": self.list_query.filter_value("date_to") or "",
            "status_filter": self.list_query.filter_value("status") or "",
        }


def get_invoice_report_page(db: Session, *, list_query: ListQuery) -> InvoiceReportPage:
    """Count and fetch one stable invoice page after all filters and search."""
    if list_query.definition != INVOICE_REPORT_LIST:
        raise ValueError("Invoice report list definition is required")
    conditions = []
    if issued_from := _parse_date(list_query.filter_value("date_from")):
        conditions.append(Invoice.issued_at >= issued_from)
    if issued_to := _parse_date(list_query.filter_value("date_to")):
        conditions.append(Invoice.issued_at < issued_to + timedelta(days=1))
    if status := list_query.filter_value("status"):
        conditions.append(Invoice.status == status)
    if list_query.search:
        escaped = (
            list_query.search.replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        conditions.append(Invoice.invoice_number.ilike(f"%{escaped}%", escape="\\"))

    total = db.scalar(select(func.count()).select_from(Invoice).where(*conditions)) or 0
    page_meta = PageMeta.from_query(list_query, total)
    effective_query = list_query.with_page(page_meta.page)
    sort_columns = {
        "invoice_number": Invoice.invoice_number,
        "status": Invoice.status,
        "issued_at": Invoice.issued_at,
        "total": Invoice.total,
    }
    sort_column = sort_columns[effective_query.sort_by]
    direction = (
        sort_column.asc() if effective_query.sort_dir == "asc" else sort_column.desc()
    )
    invoices = tuple(
        db.scalars(
            select(Invoice)
            .where(*conditions)
            .order_by(direction.nulls_last(), Invoice.id.desc())
            .limit(effective_query.per_page)
            .offset(effective_query.offset)
        ).all()
    )
    return InvoiceReportPage(
        invoices=invoices,
        invoice_status_presentations={
            str(invoice.id): invoice_status_presentation(invoice.status)
            for invoice in invoices
        },
        list_query=effective_query,
        page_meta=page_meta,
    )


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
# 4.26 Usage by Plan
# ---------------------------------------------------------------------------


def get_usage_by_plan_data(db: Session) -> dict:
    """Subscriber counts per catalog offer (read owner: billing.reporting)."""
    from app.services.billing import reporting as billing_reporting

    try:
        plans = billing_reporting.get_subscription_count_by_offer(db)
    except Exception as exc:
        logger.warning("Could not query plan usage: %s", exc)
        plans = []

    return {"plans": plans, "total_plans": len(plans)}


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
# 4.29 Revenue Per Plan
# ---------------------------------------------------------------------------


def get_revenue_per_plan_data(
    db: Session, date_from: str | None = None, date_to: str | None = None
) -> dict:
    """Revenue aggregated by plan (read owner: billing.reporting)."""
    from app.services.billing import reporting as billing_reporting

    try:
        d_from = _parse_date(date_from)
        d_to = _parse_date(date_to)
        plans = billing_reporting.get_revenue_by_offer(
            db,
            issued_from=d_from,
            issued_before=(d_to + timedelta(days=1)) if d_to else None,
        )
    except Exception as exc:
        logger.warning("Could not query revenue per plan: %s", exc)
        plans = []

    return {
        "plans": plans,
        "date_from": date_from or "",
        "date_to": date_to or "",
        "chart_labels": [p["name"] for p in plans[:20]],
        "chart_values": [float(p["revenue"]) for p in plans[:20]],
    }


def get_invoice_report_data(
    db: Session,
    date_from: str | None = None,
    date_to: str | None = None,
    status: str | None = None,
) -> dict:
    """Detailed invoice listing with tax breakdown."""
    try:
        from app.models.billing import Invoice

        stmt = select(Invoice).order_by(Invoice.issued_at.desc()).limit(200)
        d_from = _parse_date(date_from)
        d_to = _parse_date(date_to)
        if d_from:
            stmt = stmt.where(Invoice.issued_at >= d_from)
        if d_to:
            stmt = stmt.where(Invoice.issued_at < d_to + timedelta(days=1))
        if status:
            stmt = stmt.where(Invoice.status == status)

        invoices = list(db.scalars(stmt).all())
    except Exception as exc:
        logger.warning("Could not query invoices: %s", exc)
        invoices = []

    return {
        "invoices": invoices,
        "invoice_status_presentations": {
            str(invoice.id): invoice_status_presentation(invoice.status)
            for invoice in invoices
        },
        "total_count": len(invoices),
        "date_from": date_from or "",
        "date_to": date_to or "",
        "status_filter": status or "",
    }


# ---------------------------------------------------------------------------
# 4.31 Statements
# ---------------------------------------------------------------------------


def get_statements_data(db: Session) -> dict:
    """Customer financial summaries (read owner: billing.reporting)."""
    from app.services.billing import reporting as billing_reporting

    try:
        statements = billing_reporting.get_customer_statement_totals(db)
    except Exception as exc:
        logger.warning("Could not query statements: %s", exc)
        statements = []

    return {"statements": statements}


# ---------------------------------------------------------------------------
# 4.32 Tax Report
# ---------------------------------------------------------------------------


def get_tax_report_data(
    db: Session,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
) -> dict[str, object]:
    """Delegate tax-report meaning to the tax-accounting owner."""
    from app.services import tax_accounting

    return tax_accounting.build_tax_report(
        db,
        date_from=date_from,
        date_to=date_to,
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


def get_new_services_data(
    db: Session, date_from: str | None = None, date_to: str | None = None
) -> dict:
    """Recently activated subscriptions."""
    try:
        from app.models.catalog import CatalogOffer, Subscription
        from app.models.subscriber import Subscriber

        stmt = (
            select(
                (Subscriber.first_name + " " + Subscriber.last_name).label("full_name"),
                CatalogOffer.name,
                Subscription.unit_price,
                Subscription.start_at,
                Subscription.status,
            )
            .join(CatalogOffer, Subscription.offer_id == CatalogOffer.id)
            .join(Subscriber, Subscription.subscriber_id == Subscriber.id)
            .order_by(Subscription.start_at.desc())
            .limit(200)
        )
        d_from = _parse_date(date_from)
        d_to = _parse_date(date_to)
        if d_from:
            stmt = stmt.where(Subscription.start_at >= d_from)
        if d_to:
            stmt = stmt.where(Subscription.start_at < d_to + timedelta(days=1))

        rows = db.execute(stmt).all()
        services = [
            {
                "subscriber": r[0],
                "plan": r[1],
                "price": r[2],
                "start_date": r[3],
                "status": r[4],
            }
            for r in rows
        ]
    except Exception as exc:
        logger.warning("Could not query new services: %s", exc)
        services = []

    return {
        "services": services,
        "date_from": date_from or "",
        "date_to": date_to or "",
    }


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


def get_custom_pricing_data(db: Session) -> dict:
    """Subscriptions with custom pricing overrides or active add-ons."""
    try:
        from app.models.catalog import CatalogOffer, Subscription, SubscriptionAddOn
        from app.models.subscriber import Subscriber

        # Subscriptions where unit_price differs from offer price
        stmt = (
            select(
                (Subscriber.first_name + " " + Subscriber.last_name).label(
                    "subscriber"
                ),
                CatalogOffer.name.label("plan"),
                Subscription.unit_price,
                Subscription.status,
                Subscription.id.label("sub_id"),
            )
            .join(CatalogOffer, Subscription.offer_id == CatalogOffer.id)
            .join(Subscriber, Subscription.subscriber_id == Subscriber.id)
            .where(Subscription.unit_price.isnot(None))
            .where(Subscription.is_active.is_(True))
            .order_by(Subscription.unit_price.desc())
            .limit(100)
        )
        rows = db.execute(stmt).all()
        overrides = [
            {
                "subscriber": r[0],
                "plan": r[1],
                "price": float(r[2] or 0),
                "status": r[3].value if hasattr(r[3], "value") else str(r[3]),
            }
            for r in rows
        ]

        # Active add-ons (SubscriptionAddOn has no is_active column — "active"
        # means not yet ended).
        addon_stmt = select(func.count(SubscriptionAddOn.id)).where(
            (SubscriptionAddOn.end_at.is_(None))
            | (SubscriptionAddOn.end_at > datetime.now(UTC))
        )
        addon_count = db.scalar(addon_stmt) or 0
    except Exception as exc:
        logger.warning("Could not query custom pricing: %s", exc)
        overrides = []
        addon_count = 0

    return {"overrides": overrides, "total": len(overrides), "addon_count": addon_count}


def build_extended_report_export(
    db: Session, query: ExtendedReportExportQuery
) -> CsvReportExport:
    """Build a CSV from the same owned projection used by the report page."""

    kind = query.kind
    headers: Sequence[str]
    rows: Iterable[Sequence[object]]
    if kind is ExtendedReportExportKind.subscriber_growth:
        data = get_subscriber_growth_data(db, days=query.days)
        headers = ("date", "total_subscribers")
        rows = zip(data["chart_labels"], data["chart_data"], strict=True)
    elif kind is ExtendedReportExportKind.usage_by_plan:
        data = get_usage_by_plan_data(db)
        headers = ("plan", "price", "subscribers")
        rows = (
            (_value(r, "name"), _value(r, "price"), _value(r, "count"))
            for r in data["plans"]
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
        data = get_revenue_per_plan_data(db, query.date_from, query.date_to)
        headers = ("plan", "price", "invoices", "revenue")
        rows = (
            (
                _value(r, "name"),
                _value(r, "price"),
                _value(r, "invoice_count"),
                _value(r, "revenue"),
            )
            for r in data["plans"]
        )
    elif kind is ExtendedReportExportKind.invoices:
        data = get_invoice_report_data(db, query.date_from, query.date_to, query.status)
        headers = (
            "invoice_number",
            "status",
            "tax_amount",
            "total_amount",
            "issued_at",
        )
        rows = (
            (
                _value(r, "invoice_number") or str(_value(r, "id"))[:8],
                getattr(_value(r, "status"), "value", _value(r, "status")),
                _value(r, "tax_total", 0),
                _value(r, "total", 0),
                _value(r, "issued_at"),
            )
            for r in data["invoices"]
        )
    elif kind is ExtendedReportExportKind.statements:
        data = get_statements_data(db)
        headers = ("customer", "documents", "total")
        rows = (
            (_value(r, "name"), _value(r, "doc_count"), _value(r, "total"))
            for r in data["statements"]
        )
    elif kind is ExtendedReportExportKind.tax:
        from app.services import tax_accounting

        report = tax_accounting.build_tax_report(
            db, date_from=query.date_from, date_to=query.date_to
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
        rows = (
            *(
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
            *(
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
            *(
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
    elif kind is ExtendedReportExportKind.new_services:
        data = get_new_services_data(db, query.date_from, query.date_to)
        headers = ("subscriber", "plan", "price", "start_date", "status")
        rows = (
            tuple(
                _value(r, key)
                for key in ("subscriber", "plan", "price", "start_date", "status")
            )
            for r in data["services"]
        )
    elif kind is ExtendedReportExportKind.custom_pricing:
        data = get_custom_pricing_data(db)
        headers = ("subscriber", "plan", "unit_price", "status")
        rows = (
            tuple(_value(r, key) for key in ("subscriber", "plan", "price", "status"))
            for r in data["overrides"]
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
