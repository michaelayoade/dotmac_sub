"""Service helpers for web/admin report routes."""

from __future__ import annotations

import csv
import io
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, TypedDict
from urllib.parse import urlencode
from uuid import UUID

from sqlalchemy import (
    Numeric,
    String,
    and_,
    case,
    func,
    literal,
    or_,
    select,
    union_all,
)
from sqlalchemy import (
    cast as sa_cast,
)
from sqlalchemy.orm import Session, joinedload
from sqlalchemy.sql.elements import ColumnElement

from app.models.billing import Invoice, InvoiceStatus, Payment, PaymentStatus
from app.models.catalog import NasDevice, Subscription, SubscriptionStatus
from app.models.customer_region import CustomerRegion, customer_region_nas_devices
from app.models.network_monitoring import PopSite
from app.models.subscriber import AccountStatus, Subscriber, SubscriberCategory
from app.schemas.status_presentation import StatusTone
from app.services import crm_reporting as crm_reporting_service
from app.services import customer_connection_types as customer_connection_types_service
from app.services import subscriber as subscriber_service
from app.services import subscriber_growth
from app.services import usage_summary as usage_summary_service
from app.services.customer_regions import (
    DEFAULT_REGION_COLOR,
    RegionOption,
    customer_region_assignment_cte,
    list_regions,
)
from app.services.inclusive_date_range import (
    InclusiveDateRange,
    InclusiveDateRangeError,
)
from app.services.invoice_classification import REGIONAL_REPORT_INVOICE_STATUSES
from app.services.list_query import (
    ListDefinition,
    ListFieldDefinition,
    ListQuery,
    PageMeta,
    SortDirection,
)
from app.services.report_trend_periods import report_trend_buckets
from app.services.ui_contracts import ChartProjection, ChartSeries, Kpi, StateValue
from app.timezone import APP_TIMEZONE

if TYPE_CHECKING:
    from app.models.provisioning import InstallAppointment
    from app.services.provisioning_managers import TechnicianReportRow

logger = logging.getLogger(__name__)

MAX_REGIONAL_REPORT_DAYS = 366
MAX_REVENUE_REPORT_DAYS = 366


@dataclass(frozen=True, slots=True)
class RecentSubscriberReportRow:
    """Immutable presentation projection for the recent-signups panel."""

    name: str
    created_at: datetime | None
    derived_status: AccountStatus


@dataclass(frozen=True, slots=True)
class NetworkPoolReportRow:
    name: str
    cidr: str
    used_count: int
    total_count: int


@dataclass(frozen=True, slots=True)
class NetworkReportQuery:
    date_from: date | None = None
    date_to: date | None = None


@dataclass(frozen=True, slots=True)
class NetworkReportData:
    olts: tuple[crm_reporting_service.NetworkOltFacts, ...]
    total_olts: int
    active_olts: int
    total_onts: int
    connected_onts: int
    recent_ont_activity: tuple[crm_reporting_service.NetworkOntFacts, ...]
    pool_data: tuple[NetworkPoolReportRow, ...]
    used_ips: int
    total_ips: int
    ip_pool_usage: float
    active_vlans: int
    pon_capacity: int
    pon_utilization: float
    fiber_status: Mapping[str, int]
    total_fiber_strands: int
    available_fiber_strands: int
    total_fdh: int
    splitter_capacity: int
    device_health_chart: ChartProjection
    ip_pool_chart: ChartProjection
    date_from: date | None = None
    date_to: date | None = None
    as_of: datetime | None = None
    activity_total: int = 0
    activity_online: int = 0


@dataclass(frozen=True, slots=True)
class CollectionsTrendSeries:
    labels: tuple[str, ...]
    values: tuple[float, ...]
    observation_count: int


@dataclass(frozen=True, slots=True)
class PeriodCollectionsSummary:
    total: Decimal
    trend: CollectionsTrendSeries


@dataclass(frozen=True, slots=True)
class PeriodPaymentQuery:
    window: InclusiveDateRange
    status: PaymentStatus | None = None
    limit: int | None = None


@dataclass(frozen=True, slots=True)
class RevenueReportQuery:
    date_from: date | None = None
    date_to: date | None = None
    days: int | None = None


@dataclass(frozen=True, slots=True)
class RevenueReportData:
    date_from: date
    date_to: date
    total_collections: Decimal
    recurring_revenue: Decimal
    outstanding_amount: Decimal
    outstanding_count: int
    collection_rate: float
    recent_payments: tuple[Payment, ...]
    revenue_chart: ChartProjection


@dataclass(frozen=True, slots=True)
class RegionalReportQuery:
    """Validated filters for the regional performance projection."""

    date_from: date | None
    date_to: date | None
    region_id: UUID | None


@dataclass(frozen=True, slots=True)
class RegionalReportMoney:
    """Regional financial totals kept separate by currency."""

    currency: str
    billed: Decimal
    collected: Decimal
    outstanding: Decimal


@dataclass(frozen=True, slots=True)
class RegionalConnectionTypeColumn:
    code: str
    name: str
    is_active: bool


@dataclass(frozen=True, slots=True)
class RegionalConnectionTypeCount:
    code: str
    count: int


@dataclass(frozen=True, slots=True)
class RegionalReportRow:
    """One bounded report row for a configured region or unassigned customers."""

    region_id: str | None
    name: str
    color: str
    is_unassigned: bool
    total_customers: int
    active_services: int
    active_customers: int
    suspended_customers: int
    disabled_customers: int
    canceled_customers: int
    blocked_customers: int
    other_customers: int
    connection_type_counts: tuple[RegionalConnectionTypeCount, ...]
    unspecified_customers: int
    money: tuple[RegionalReportMoney, ...]


@dataclass(frozen=True, slots=True)
class RegionalReportData:
    """Typed presentation projection for the regional performance report."""

    rows: tuple[RegionalReportRow, ...]
    currency_totals: tuple[RegionalReportMoney, ...]
    region_options: tuple[RegionOption, ...]
    connection_type_columns: tuple[RegionalConnectionTypeColumn, ...]
    date_from: str
    date_to: str
    selected_region_id: str | None
    configured_region_count: int
    total_customers: int
    total_active_services: int
    unassigned_customers: int
    primary_currency: str | None
    primary_collected_max: Decimal


@dataclass(frozen=True, slots=True)
class PopSiteRegionalRow:
    region_id: str | None
    name: str
    color: str
    pop_site_count: int
    active_site_count: int
    nas_count: int
    active_customers: int
    suspended_customers: int
    money: tuple[RegionalReportMoney, ...]


@dataclass(frozen=True, slots=True)
class PopSiteRegionalReportData:
    rows: tuple[PopSiteRegionalRow, ...]
    currency_totals: tuple[RegionalReportMoney, ...]
    region_options: tuple[RegionOption, ...]
    date_from: str
    date_to: str
    selected_region_id: str | None
    primary_currency: str | None
    primary_collected_max: Decimal


class CustomerGrowthSeries(TypedDict):
    labels: list[str]
    total: list[int]
    new: list[int]


@dataclass(frozen=True, slots=True)
class CustomerReportOverviewQuery:
    date_from: date | None = None
    date_to: date | None = None
    status: AccountStatus | None = None


@dataclass(frozen=True, slots=True)
class CustomerReportOverview:
    subscriber_kpis: dict[str, Kpi]
    subscriber_growth: float | None
    new_this_month: int
    date_from: str
    date_to: str
    status_filter: str
    status_options: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CustomerReportUsage:
    total_gb: float
    has_data: bool
    includes_estimate: bool


@dataclass(frozen=True, slots=True)
class CustomerReportPageQuery:
    cohort: CustomerReportOverviewQuery
    page: int = 1
    per_page: int = 50
    search: str = ""
    sort_by: str = "created_at"
    sort_dir: SortDirection = "desc"

    def __post_init__(self) -> None:
        if self.page < 1 or not 10 <= self.per_page <= 200:
            raise ValueError("Invalid customer report page")
        if len(self.search) > 120:
            raise ValueError("Customer report search is too long")


CUSTOMER_REPORT_LIST = ListDefinition(
    key="customer_report_customers",
    fields=(
        ListFieldDefinition("created_at", "Created", sortable=True),
        ListFieldDefinition("date_from", "From", filterable=True),
        ListFieldDefinition("date_to", "To", filterable=True),
        ListFieldDefinition("status", "Status", filterable=True),
        ListFieldDefinition("show_customers", "Show customers", filterable=True),
    ),
    default_sort="created_at",
    default_per_page=50,
    per_page_options=tuple(range(10, 201)),
)


def customer_report_list_query(query: CustomerReportPageQuery) -> ListQuery:
    return CUSTOMER_REPORT_LIST.build_query(
        search=query.search,
        filters={
            "date_from": query.cohort.date_from.isoformat()
            if query.cohort.date_from
            else None,
            "date_to": query.cohort.date_to.isoformat()
            if query.cohort.date_to
            else None,
            "status": query.cohort.status.value if query.cohort.status else None,
            "show_customers": "true",
        },
        page=query.page,
        per_page=query.per_page,
        sort_by=query.sort_by,
        sort_dir=query.sort_dir,
    )


@dataclass(frozen=True, slots=True)
class CustomerReportCustomerRow:
    name: str
    detail_url: str
    status: AccountStatus | None
    period_usage_gb: float
    period_avg_mbps: float
    period_usage_source: usage_summary_service.PeriodUsageSource
    email: str | None
    created_at: datetime | None


@dataclass(frozen=True, slots=True)
class CustomerReportPage:
    customers: tuple[CustomerReportCustomerRow, ...]
    list_query: ListQuery
    meta: PageMeta
    usage_date_from: str
    usage_date_to: str
    total: int
    page: int
    per_page: int
    has_previous: bool
    has_next: bool
    search: str


@dataclass(frozen=True, slots=True)
class CustomerReportUsageDetails:
    total_usage_gb: float
    usage_has_data: bool
    usage_includes_estimate: bool
    usage_date_from: str
    usage_date_to: str


def get_customer_report_overview(
    db: Session, *, query: CustomerReportOverviewQuery
) -> CustomerReportOverview:
    """Small first-paint projection; cohort details load in a separate request."""
    date_from = query.date_from.isoformat() if query.date_from else None
    date_to = query.date_to.isoformat() if query.date_to else None
    status = query.status.value if query.status else None
    now = datetime.now(UTC)
    month_start_iso = now.replace(day=1).date().isoformat()
    new_this_month = _report_new_since_count(
        db, since_iso=month_start_iso, date_to=date_to, status=status
    )
    cohort_total, cohort_by_status = _report_status_cohort_counts(
        db, date_from=date_from, date_to=date_to
    )
    subscriber_kpis = {
        "total": Kpi(
            label="Total Customers",
            value=StateValue.present(cohort_total),
            cohort_url=_customers_report_cohort_url(
                date_from=date_from, date_to=date_to, show_customers=True
            ),
        ),
        "new_this_month": Kpi(
            label="New This Month",
            value=StateValue.present(new_this_month),
            cohort_url=_customers_report_cohort_url(
                status=status,
                date_from=month_start_iso,
                date_to=date_to,
                show_customers=True,
            ),
            tone=StatusTone.positive,
        ),
        "active": Kpi(
            label="Active",
            value=StateValue.present(
                cohort_by_status.get(AccountStatus.active.value, 0)
            ),
            cohort_url=_customers_report_cohort_url(
                status=AccountStatus.active.value,
                date_from=date_from,
                date_to=date_to,
                show_customers=True,
            ),
            tone=StatusTone.info,
        ),
        "suspended": Kpi(
            label="Suspended",
            value=StateValue.present(
                cohort_by_status.get(AccountStatus.suspended.value, 0)
            ),
            cohort_url=_customers_report_cohort_url(
                status=AccountStatus.suspended.value,
                date_from=date_from,
                date_to=date_to,
                show_customers=True,
            ),
            tone=StatusTone.warning,
        ),
    }
    return CustomerReportOverview(
        subscriber_kpis=subscriber_kpis,
        subscriber_growth=_subscriber_growth_percent(db),
        new_this_month=new_this_month,
        date_from=date_from or "",
        date_to=date_to or "",
        status_filter=status or "",
        status_options=tuple(item.value for item in AccountStatus),
    )


class RegionalSubscriberReportRow(TypedDict):
    region: str
    subscribers: int
    tickets: int


@dataclass(frozen=True, slots=True)
class CustomerReportDetails:
    total_subscribers: int
    status_breakdown: dict[str, int]
    recent_subscribers: tuple[RecentSubscriberReportRow, ...]
    date_from: str
    date_to: str
    status_filter: str
    growth_data: CustomerGrowthSeries
    growth_chart: ChartProjection
    plan_distribution: dict[str, int]
    regional_breakdown: tuple[RegionalSubscriberReportRow, ...]


@dataclass(frozen=True, slots=True)
class ChurnReportData:
    churn_kpis: Mapping[str, Kpi]
    churn_rate: float
    retention_rate: float
    cancelled_count: int
    suspended_count: int
    churn_reasons: Mapping[str, int]
    recent_events: tuple[subscriber_growth.RecentChurnEvent, ...]
    churn_chart: ChartProjection
    period: str
    status_filter: str
    date_from: str
    date_to: str


class TechnicianReportData(TypedDict):
    total_technicians: int
    jobs_completed: int
    avg_completion_hours: float
    appointment_completion_rate: float
    technician_stats: list[TechnicianReportRow]
    job_type_breakdown: dict[str, int]
    recent_completions: list[InstallAppointment]
    date_from: str
    date_to: str
    trend_chart: ChartProjection
    trend_range: str


def _customers_report_cohort_url(
    *,
    status: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    show_customers: bool = False,
) -> str:
    """Drill-down to the customer report narrowed to exactly the cohort a KPI
    counts. Mirrors the ledger idiom: a status tile sets ``status`` while the
    surrounding date filters travel with the link, so a headline and the list
    it links to can never diverge (KPI-parity)."""
    params = {
        "status": status,
        "date_from": date_from,
        "date_to": date_to,
        "show_customers": "true" if show_customers else None,
    }
    query = urlencode({key: value for key, value in params.items() if value})
    return (
        "/admin/reports/customers"
        + (f"?{query}" if query else "")
        + ("#matching-customers" if show_customers else "")
    )


def _ensure_aware_datetime(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def get_network_report_data(
    db: Session, *, query: NetworkReportQuery = NetworkReportQuery()
) -> NetworkReportData:
    start_at = (
        datetime.combine(query.date_from, datetime.min.time(), UTC)
        if query.date_from
        else None
    )
    end_at = (
        datetime.combine(query.date_to + timedelta(days=1), datetime.min.time(), UTC)
        if query.date_to
        else None
    )
    facts = crm_reporting_service.network_infrastructure_facts(
        db=db, activity_start_at=start_at, activity_end_at=end_at
    )
    as_of = datetime.now(UTC)
    pool_data = tuple(
        NetworkPoolReportRow(
            name=pool.name,
            cidr=pool.cidr,
            used_count=pool.used_count,
            total_count=pool.total_count,
        )
        for pool in facts.pools
    )
    fiber_status = dict(facts.fiber_status)
    total_fiber_strands = sum(fiber_status.values())
    available_fiber_strands = fiber_status.get("available", 0)
    device_health_chart = (
        ChartProjection.present(
            labels=(
                "Online OLTs",
                "Offline OLTs",
                "Connected ONTs",
                "Disconnected ONTs",
            ),
            series=(
                ChartSeries(
                    label="Devices",
                    values=(
                        facts.active_olts,
                        facts.total_olts - facts.active_olts,
                        facts.connected_onts,
                        facts.total_onts - facts.connected_onts,
                    ),
                ),
            ),
            as_of=as_of,
        )
        if facts.total_olts or facts.total_onts
        else ChartProjection.empty("No OLT or ONT inventory is available.")
    )
    ip_pool_chart = (
        ChartProjection.present(
            labels=tuple(pool.name for pool in facts.pools),
            series=(
                ChartSeries(
                    label="Utilization",
                    values=tuple(
                        round(pool.used_count / pool.total_count * 100, 2)
                        if pool.total_count
                        else 0
                        for pool in facts.pools
                    ),
                ),
            ),
            as_of=as_of,
        )
        if facts.pools
        else ChartProjection.empty("No IP pools are configured.")
    )

    return NetworkReportData(
        olts=tuple(facts.olts),
        total_olts=facts.total_olts,
        active_olts=facts.active_olts,
        total_onts=facts.total_onts,
        connected_onts=facts.connected_onts,
        recent_ont_activity=tuple(facts.recent_ont_activity),
        pool_data=pool_data,
        used_ips=facts.used_ips,
        total_ips=facts.total_ips,
        ip_pool_usage=(
            facts.used_ips / facts.total_ips * 100 if facts.total_ips > 0 else 0
        ),
        active_vlans=facts.active_vlans,
        pon_capacity=facts.pon_capacity,
        pon_utilization=(
            facts.total_onts / facts.pon_capacity * 100 if facts.pon_capacity else 0
        ),
        fiber_status=fiber_status,
        total_fiber_strands=total_fiber_strands,
        available_fiber_strands=available_fiber_strands,
        total_fdh=facts.total_fdh,
        splitter_capacity=facts.splitter_capacity,
        device_health_chart=device_health_chart,
        ip_pool_chart=ip_pool_chart,
        date_from=query.date_from,
        date_to=query.date_to,
        as_of=as_of,
        activity_total=facts.activity_total,
        activity_online=facts.activity_online,
    )


def build_network_export_csv(*, data: NetworkReportData) -> str:
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["metric", "value"])
    writer.writerow(["total_olts", data.total_olts])
    writer.writerow(["active_olts", data.active_olts])
    writer.writerow(["total_onts", data.total_onts])
    writer.writerow(["connected_onts", data.connected_onts])
    writer.writerow(["used_ips", data.used_ips])
    writer.writerow(["total_ips", data.total_ips])
    writer.writerow(["ip_pool_usage_percent", f"{data.ip_pool_usage:.2f}"])
    writer.writerow(["active_vlans", data.active_vlans])
    writer.writerow(["pon_capacity", data.pon_capacity])
    writer.writerow(["pon_utilization_percent", f"{data.pon_utilization:.2f}"])
    writer.writerow(["total_fiber_strands", data.total_fiber_strands])
    writer.writerow(["available_fiber_strands", data.available_fiber_strands])
    writer.writerow(["active_fdh", data.total_fdh])
    writer.writerow(["splitter_output_capacity", data.splitter_capacity])
    writer.writerow(["date_from", data.date_from.isoformat() if data.date_from else ""])
    writer.writerow(["date_to", data.date_to.isoformat() if data.date_to else ""])
    writer.writerow(["data_as_of", data.as_of.isoformat() if data.as_of else ""])
    writer.writerow(["ont_records_updated_in_range", data.activity_total])
    writer.writerow(["currently_online_in_range", data.activity_online])
    writer.writerow([])
    writer.writerow(["pool_name", "cidr", "used_count", "total_count", "usage_percent"])
    for pool in data.pool_data:
        usage = pool.used_count / pool.total_count * 100 if pool.total_count else 0
        writer.writerow(
            [
                pool.name,
                pool.cidr,
                pool.used_count,
                pool.total_count,
                f"{usage:.2f}",
            ]
        )
    writer.writerow([])
    writer.writerow(
        ["ont_model", "serial_number", "olt_name", "current_status", "last_updated_at"]
    )
    for ont in data.recent_ont_activity:
        writer.writerow(
            [
                ont.model or "",
                ont.serial_number,
                ont.olt_name or "",
                "online" if ont.is_online else "offline",
                ont.updated_at.isoformat() if ont.updated_at else "",
            ]
        )
    content = output.getvalue()
    output.close()
    return content


def _derive_subscriber_status(subscriber: Subscriber) -> AccountStatus:
    if subscriber.status is not None:
        return subscriber.status
    return AccountStatus.active if subscriber.is_active else AccountStatus.canceled


def _date_range_values(
    *, date_from: str | None = None, date_to: str | None = None
) -> tuple[datetime | None, datetime | None, str, str]:
    from app.services.common import parse_date_filter

    start = parse_date_filter(date_from)
    parsed_to = parse_date_filter(date_to)
    end = parsed_to + timedelta(days=1) if parsed_to else None
    return start, end, date_from or "", date_to or ""


def _load_report_subscribers(
    db: Session,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    status: str | None = None,
    limit: int | None = None,
) -> list[Subscriber]:
    start, end, _, _ = _date_range_values(date_from=date_from, date_to=date_to)
    stmt = (
        select(Subscriber)
        .where(subscriber_service.visible_subscriber_clause())
        .order_by(Subscriber.created_at.desc())
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    if start is not None:
        stmt = stmt.where(Subscriber.created_at >= start)
    if end is not None:
        stmt = stmt.where(Subscriber.created_at < end)
    status_filter = (status or "").strip().lower()
    if status_filter in {item.value for item in AccountStatus}:
        stmt = stmt.where(Subscriber.status == AccountStatus(status_filter))
    return list(db.scalars(stmt).all())


def _report_new_since_count(
    db: Session,
    *,
    since_iso: str,
    date_to: str | None,
    status: str | None,
) -> int:
    """Count subscribers whose drill-down cohort the "New This Month" tile links
    to: raw ``Subscriber.created_at`` within [since, date_to] under the page
    status filter — the exact same rule ``_load_report_subscribers`` applies.

    Counting on raw ``created_at`` (not the effective/source signup date) and on
    ``since`` (not the page ``date_from``) keeps the tile value equal to the list
    it links to, including for imported subscribers whose source signup month
    differs from their persisted ``created_at`` (KPI-parity)."""
    start, end, _, _ = _date_range_values(date_from=since_iso, date_to=date_to)
    stmt = select(func.count(Subscriber.id)).where(
        subscriber_service.visible_subscriber_clause()
    )
    if start is not None:
        stmt = stmt.where(Subscriber.created_at >= start)
    if end is not None:
        stmt = stmt.where(Subscriber.created_at < end)
    status_filter = (status or "").strip().lower()
    if status_filter in {item.value for item in AccountStatus}:
        stmt = stmt.where(Subscriber.status == AccountStatus(status_filter))
    return int(db.scalar(stmt) or 0)


def _report_status_cohort_counts(
    db: Session,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
) -> tuple[int, dict[str, int]]:
    """Grouped per-status counts for the customer-report cohort within the date
    window, INDEPENDENT of any page ``status`` filter.

    A KPI tile is a fixed overview number: it must count exactly the rows its
    ``cohort_url`` links to, not the page-filtered result set below it. The
    ``status`` drill-down (``_load_report_subscribers``) filters strictly on the
    persisted ``Subscriber.status``, so these counts use the same strict rule —
    the ``total`` tile counts every visible row (any status, including NULL),
    each per-status tile counts only its own persisted status. This keeps a
    headline value equal to the list it links to (KPI-parity)."""
    start, end, _, _ = _date_range_values(date_from=date_from, date_to=date_to)
    stmt = select(Subscriber.status, func.count(Subscriber.id)).where(
        subscriber_service.visible_subscriber_clause()
    )
    if start is not None:
        stmt = stmt.where(Subscriber.created_at >= start)
    if end is not None:
        stmt = stmt.where(Subscriber.created_at < end)
    stmt = stmt.group_by(Subscriber.status)

    total = 0
    by_status: dict[str, int] = {}
    for status_value, count in db.execute(stmt).all():
        count = int(count or 0)
        total += count
        if status_value is not None:
            key = getattr(status_value, "value", str(status_value))
            by_status[key] = by_status.get(key, 0) + count
    return total, by_status


def _customer_report_usage_window(
    *,
    days: int | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
) -> tuple[datetime, datetime, str, str]:
    from app.services.web_reports_extended import _resolve_report_window

    if date_to and not date_from:
        try:
            selected_end = date.fromisoformat(date_to)
        except ValueError:
            selected_end = None
        if selected_end is not None:
            date_from = (selected_end - timedelta(days=(days or 30) - 1)).isoformat()
    return _resolve_report_window(
        date_from=date_from,
        date_to=date_to,
        days=days or 30,
    )


def _attach_period_usage_to_subscribers(
    db: Session,
    subscribers: list[Subscriber],
    *,
    start: datetime,
    end: datetime,
) -> CustomerReportUsage:
    # Report-only fields stuffed onto ORM instances for template consumption.
    for sub in subscribers:
        sub.period_usage_gb = 0.0  # type: ignore[attr-defined]
        sub.period_avg_mbps = 0.0  # type: ignore[attr-defined]
        sub.period_active_services = 0  # type: ignore[attr-defined]
        sub.period_usage_source = usage_summary_service.PeriodUsageSource.unavailable  # type: ignore[attr-defined]

    subscriber_ids = [sub.id for sub in subscribers if getattr(sub, "id", None)]
    if not subscriber_ids:
        return CustomerReportUsage(0.0, False, False)

    rows = usage_summary_service.period_usage_by_subscriber(
        db,
        query=usage_summary_service.PeriodUsageQuery(
            subscriber_ids=tuple(subscriber_ids), start=start, end=end
        ),
    )

    by_subscriber = {row.subscriber_id: row for row in rows}
    total_usage_gb = 0.0
    has_data = False
    includes_estimate = False
    for sub in subscribers:
        row = by_subscriber.get(sub.id)
        if row is None:
            continue
        usage_gb = float(row.usage_bytes or 0) / (1024**3)
        sub.period_usage_gb = round(usage_gb, 2)  # type: ignore[attr-defined]
        sub.period_avg_mbps = round(  # type: ignore[attr-defined]
            float(row.avg_bps or 0) / 1_000_000, 2
        )
        sub.period_active_services = int(row.active_services or 0)  # type: ignore[attr-defined]
        sub.period_usage_source = row.source  # type: ignore[attr-defined]
        has_data = (
            has_data
            or row.source != usage_summary_service.PeriodUsageSource.unavailable
        )
        includes_estimate = includes_estimate or row.source in {
            usage_summary_service.PeriodUsageSource.bandwidth_estimate,
            usage_summary_service.PeriodUsageSource.mixed,
        }
        total_usage_gb += usage_gb
    return CustomerReportUsage(round(total_usage_gb, 2), has_data, includes_estimate)


def _invoice_amount_due(invoice: object) -> Decimal | int | float:
    for attr in ("balance_due", "amount_due", "total"):
        value = getattr(invoice, attr, None)
        if isinstance(value, (Decimal, int, float)):
            return value
    return 0


def _account_display_name(account: object | None) -> str:
    if not account:
        return ""
    organization = getattr(account, "organization", None)
    if organization is not None:
        return str(getattr(organization, "name", "") or "")
    name = f"{getattr(account, 'first_name', '')} {getattr(account, 'last_name', '')}".strip()
    if name:
        return name
    display_name = getattr(account, "display_name", None)
    if display_name:
        return str(display_name)
    return getattr(account, "account_number", "") or str(getattr(account, "id", ""))


def _payment_primary_invoice_id(payment) -> str | None:
    if not payment or not payment.allocations:
        return None
    allocation = min(
        payment.allocations,
        key=lambda entry: entry.created_at or datetime.min.replace(tzinfo=UTC),
    )
    return str(allocation.invoice_id)


def _percent_change(
    current: Decimal | int | float,
    previous: Decimal | int | float,
) -> float | None:
    if not previous:
        return None
    current_value = float(current)
    previous_value = float(previous)
    return round(((current_value - previous_value) / previous_value) * 100, 1)


def _regional_report_window(
    *, date_from: str | None, date_to: str | None
) -> tuple[datetime, datetime, str, str]:
    """Resolve an inclusive report window, defaulting to the current month."""

    from app.services.common import parse_date_filter

    now = datetime.now(UTC)
    default_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    default_end = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(
        days=1
    )
    start = parse_date_filter(date_from) or default_start
    parsed_end = parse_date_filter(date_to)
    end = parsed_end + timedelta(days=1) if parsed_end else default_end
    if end <= start:
        raise ValueError("The report end date must be on or after the start date")
    if (end - start).days > MAX_REGIONAL_REPORT_DAYS:
        raise ValueError(
            f"Regional reports are limited to {MAX_REGIONAL_REPORT_DAYS} days"
        )
    return (
        start,
        end,
        start.date().isoformat(),
        (end - timedelta(days=1)).date().isoformat(),
    )


def regional_collections_trend(
    db: Session,
    *,
    query: RegionalReportQuery,
    view: str,
    currency: str | None,
) -> ChartProjection:
    """Successful collections using the same region allocation as report totals."""
    if currency is None:
        return ChartProjection.empty("No regional collections are available.")
    start, end, _, _ = _regional_report_window(
        date_from=query.date_from.isoformat() if query.date_from else None,
        date_to=query.date_to.isoformat() if query.date_to else None,
    )
    active_ids = tuple(region.id for region in list_regions(db, include_inactive=False))
    assignments = customer_region_assignment_cte().prefix_with("MATERIALIZED")
    if view == "pop-sites":
        active_region_nas = (
            select(
                customer_region_nas_devices.c.nas_device_id,
                CustomerRegion.id.label("region_id"),
            )
            .select_from(customer_region_nas_devices)
            .join(
                CustomerRegion,
                CustomerRegion.id == customer_region_nas_devices.c.region_id,
            )
            .where(CustomerRegion.is_active.is_(True))
            .cte("trend_active_region_nas")
        )
        sites = (
            select(
                NasDevice.id.label("nas_id"),
                active_region_nas.c.region_id.label("region_id"),
            )
            .select_from(PopSite)
            .outerjoin(NasDevice, NasDevice.pop_site_id == PopSite.id)
            .outerjoin(
                active_region_nas,
                active_region_nas.c.nas_device_id == NasDevice.id,
            )
            .cte("trend_pop_sites")
        )
        memberships = (
            select(
                Subscription.subscriber_id.label("subscriber_id"),
                sites.c.region_id.label("region_id"),
            )
            .select_from(Subscription)
            .join(Subscriber, Subscriber.id == Subscription.subscriber_id)
            .join(sites, sites.c.nas_id == Subscription.provisioning_nas_device_id)
            .join(
                assignments,
                and_(
                    assignments.c.subscriber_id == Subscription.subscriber_id,
                    or_(
                        assignments.c.region_id == sites.c.region_id,
                        and_(
                            assignments.c.region_id.is_(None),
                            sites.c.region_id.is_(None),
                        ),
                    ),
                ),
            )
            .where(subscriber_service.visible_subscriber_clause())
            .distinct()
            .cte("trend_pop_region_memberships")
        )
        weighted = select(
            memberships.c.subscriber_id,
            memberships.c.region_id,
            func.count()
            .over(partition_by=memberships.c.subscriber_id)
            .label("region_count"),
        ).cte("trend_weighted_pop_memberships")
        statement = select(
            func.date(Payment.paid_at),
            func.sum(
                (Payment.amount - func.coalesce(Payment.refunded_amount, 0))
                / weighted.c.region_count
            ),
            func.count(Payment.id),
        ).join(weighted, Payment.account_id == weighted.c.subscriber_id)
        region_column = weighted.c.region_id
    elif view == "regions":
        statement = (
            select(
                func.date(Payment.paid_at),
                func.sum(
                    (Payment.amount - func.coalesce(Payment.refunded_amount, 0))
                    / func.coalesce(assignments.c.region_count, 1)
                ),
                func.count(Payment.id),
            )
            .outerjoin(Subscriber, Subscriber.id == Payment.account_id)
            .outerjoin(
                assignments,
                and_(
                    assignments.c.subscriber_id == Payment.account_id,
                    assignments.c.assignment_rank == 1,
                ),
            )
            .where(
                or_(
                    Subscriber.id.is_(None),
                    subscriber_service.visible_subscriber_clause(),
                )
            )
        )
        region_column = assignments.c.region_id
    else:
        raise ValueError("Unsupported regional report view")
    region_filter = (
        region_column == query.region_id
        if query.region_id is not None
        else or_(region_column.in_(active_ids), region_column.is_(None))
    )
    day_expression = func.date(Payment.paid_at)
    daily = {
        date.fromisoformat(str(day)): (float(amount or 0), int(count or 0))
        for day, amount, count in db.execute(
            statement.where(
                Payment.is_active.is_(True),
                Payment.status == PaymentStatus.succeeded,
                Payment.currency == currency,
                Payment.paid_at >= start,
                Payment.paid_at < end,
                region_filter,
            ).group_by(day_expression)
        )
    }
    buckets = report_trend_buckets(
        date_from=start.date(), date_to=(end - timedelta(days=1)).date()
    )
    values = tuple(
        round(
            sum(
                amount
                for day, (amount, _) in daily.items()
                if bucket.start_at.date() <= day < bucket.end_before.date()
            ),
            2,
        )
        for bucket in buckets
    )
    if not sum(count for _, count in daily.values()):
        return ChartProjection.empty("No regional collections are in this period.")
    return ChartProjection.present(
        labels=tuple(bucket.label for bucket in buckets),
        series=(ChartSeries(label=f"Collections ({currency})", values=values),),
        as_of=datetime.now(UTC),
    )


def get_regional_report_data(
    db: Session,
    *,
    query: RegionalReportQuery,
) -> RegionalReportData:
    """Aggregate regional customer and billing facts without loading customers.

    Customer assignment is resolved once in the canonical SQL CTE. The metric
    aggregates are combined into one statement so the materialized spatial
    relation is evaluated once per report request, not once per metric group.
    """

    start, end, effective_from, effective_to = _regional_report_window(
        date_from=query.date_from.isoformat() if query.date_from else None,
        date_to=query.date_to.isoformat() if query.date_to else None,
    )
    region_id = query.region_id
    regions = list_regions(db, include_inactive=False)
    connection_type_definitions = customer_connection_types_service.list_definitions(db)
    connection_type_columns = tuple(
        RegionalConnectionTypeColumn(
            code=definition.code,
            name=definition.name,
            is_active=definition.is_active,
        )
        for definition in connection_type_definitions
    )
    connection_type_codes = {item.code for item in connection_type_columns}
    region_options = tuple(
        RegionOption(id=region.id, name=region.name, color=region.color)
        for region in regions
    )
    visible_clause = subscriber_service.visible_subscriber_clause()
    # Materialize current NAS membership once for the bounded report query.
    # Customer-wide money is split equally across each customer's regions.
    assignments = customer_region_assignment_cte().prefix_with("MATERIALIZED")
    winning_assignment = assignments.c.assignment_rank == 1

    region_keys: tuple[UUID | None, ...]
    if region_id is not None:
        region_keys = (region_id,)
    else:
        region_keys = tuple(region.id for region in regions) + (None,)

    status_counts: dict[UUID | None, dict[str, int]] = {
        key: {
            "active": 0,
            "suspended": 0,
            "disabled": 0,
            "canceled": 0,
            "blocked": 0,
            "other": 0,
        }
        for key in region_keys
    }
    connection_counts: dict[UUID | None, dict[str, int]] = {
        key: {**dict.fromkeys(connection_type_codes, 0), "unspecified": 0}
        for key in region_keys
    }
    active_services: dict[UUID | None, int] = dict.fromkeys(region_keys, 0)
    money: dict[UUID | None, dict[str, list[Decimal]]] = {
        key: {} for key in region_keys
    }

    invoice_statuses = (
        InvoiceStatus.issued,
        InvoiceStatus.partially_paid,
        InvoiceStatus.paid,
        InvoiceStatus.overdue,
    )
    region_filter = (
        (assignments.c.region_id == region_id) if region_id is not None else None
    )
    null_string = sa_cast(literal(None), String)
    zero_numeric = sa_cast(literal(0), Numeric)
    status_stmt = (
        select(
            assignments.c.region_id,
            literal("status", type_=String).label("metric"),
            sa_cast(Subscriber.status, String).label("dimension_a"),
            sa_cast(Subscriber.connection_type, String).label("dimension_b"),
            sa_cast(func.count(func.distinct(Subscriber.id)), Numeric).label(
                "value_one"
            ),
            zero_numeric.label("value_two"),
            null_string.label("currency"),
        )
        .select_from(Subscriber)
        .join(
            assignments,
            and_(
                assignments.c.subscriber_id == Subscriber.id,
                winning_assignment,
            ),
            isouter=True,
        )
        .where(visible_clause)
        .group_by(
            assignments.c.region_id,
            Subscriber.status,
            Subscriber.connection_type,
        )
    )
    active_stmt = (
        select(
            assignments.c.region_id,
            literal("active_services", type_=String).label("metric"),
            null_string.label("dimension_a"),
            null_string.label("dimension_b"),
            sa_cast(func.count(func.distinct(Subscription.id)), Numeric).label(
                "value_one"
            ),
            zero_numeric.label("value_two"),
            null_string.label("currency"),
        )
        .select_from(Subscription)
        .join(Subscriber, Subscriber.id == Subscription.subscriber_id)
        .join(
            assignments,
            and_(
                assignments.c.subscriber_id == Subscription.subscriber_id,
                winning_assignment,
            ),
            isouter=True,
        )
        .where(
            visible_clause,
            Subscription.status == SubscriptionStatus.active,
            or_(
                assignments.c.region_id.is_(None),
                select(customer_region_nas_devices.c.region_id)
                .where(
                    customer_region_nas_devices.c.region_id == assignments.c.region_id,
                    customer_region_nas_devices.c.nas_device_id
                    == Subscription.provisioning_nas_device_id,
                )
                .exists(),
            ),
        )
        .group_by(assignments.c.region_id)
    )
    invoice_stmt = (
        select(
            assignments.c.region_id,
            literal("invoice", type_=String).label("metric"),
            null_string.label("dimension_a"),
            null_string.label("dimension_b"),
            sa_cast(
                func.coalesce(
                    func.sum(Invoice.total / assignments.c.region_count), Decimal("0")
                ),
                Numeric,
            ).label("value_one"),
            sa_cast(
                func.coalesce(
                    func.sum(Invoice.balance_due / assignments.c.region_count),
                    Decimal("0"),
                ),
                Numeric,
            ).label("value_two"),
            sa_cast(Invoice.currency, String).label("currency"),
        )
        .select_from(Invoice)
        .join(Subscriber, Subscriber.id == Invoice.account_id)
        .join(
            assignments,
            and_(
                assignments.c.subscriber_id == Invoice.account_id,
                winning_assignment,
            ),
            isouter=True,
        )
        .where(
            visible_clause,
            Invoice.is_active.is_(True),
            Invoice.is_proforma.is_(False),
            Invoice.status.in_(invoice_statuses),
            Invoice.issued_at.isnot(None),
            Invoice.issued_at >= start,
            Invoice.issued_at < end,
        )
        .group_by(assignments.c.region_id, Invoice.currency)
    )
    payment_stmt = (
        select(
            assignments.c.region_id,
            literal("payment", type_=String).label("metric"),
            null_string.label("dimension_a"),
            null_string.label("dimension_b"),
            sa_cast(
                func.coalesce(
                    func.sum(
                        (Payment.amount - func.coalesce(Payment.refunded_amount, 0))
                        / func.coalesce(assignments.c.region_count, 1)
                    ),
                    Decimal("0"),
                ),
                Numeric,
            ).label("value_one"),
            zero_numeric.label("value_two"),
            sa_cast(Payment.currency, String).label("currency"),
        )
        .select_from(Payment)
        .join(Subscriber, Subscriber.id == Payment.account_id, isouter=True)
        .join(
            assignments,
            and_(
                assignments.c.subscriber_id == Payment.account_id,
                winning_assignment,
            ),
            isouter=True,
        )
        .where(
            Payment.is_active.is_(True),
            Payment.status == PaymentStatus.succeeded,
            Payment.paid_at.isnot(None),
            Payment.paid_at >= start,
            Payment.paid_at < end,
            or_(Subscriber.id.is_(None), visible_clause),
        )
        .group_by(assignments.c.region_id, Payment.currency)
    )
    if region_filter is not None:
        status_stmt = status_stmt.where(region_filter)
        active_stmt = active_stmt.where(region_filter)
        invoice_stmt = invoice_stmt.where(region_filter)
        payment_stmt = payment_stmt.where(region_filter)
    report_stmt = union_all(status_stmt, active_stmt, invoice_stmt, payment_stmt)

    for metric_row in db.execute(report_stmt).all():
        assigned_region = metric_row.region_id
        if assigned_region not in status_counts:
            continue
        if metric_row.metric == "status":
            status_key = metric_row.dimension_a or "other"
            if status_key not in status_counts[assigned_region]:
                status_key = "other"
            status_counts[assigned_region][status_key] += int(metric_row.value_one or 0)
            connection_key = metric_row.dimension_b or "unspecified"
            if connection_key not in connection_type_codes:
                connection_key = "unspecified"
            connection_counts[assigned_region][connection_key] += int(
                metric_row.value_one or 0
            )
        elif metric_row.metric == "active_services":
            if assigned_region in active_services:
                active_services[assigned_region] = int(metric_row.value_one or 0)
        elif metric_row.metric in {"invoice", "payment"}:
            values = money[assigned_region].setdefault(
                str(metric_row.currency or "NGN"),
                [Decimal("0"), Decimal("0"), Decimal("0")],
            )
            if metric_row.metric == "invoice":
                values[0] += metric_row.value_one or Decimal("0")
                values[2] += metric_row.value_two or Decimal("0")
            else:
                values[1] += metric_row.value_one or Decimal("0")

    rows: list[RegionalReportRow] = []
    for region in regions:
        if region_id is not None and region.id != region_id:
            continue
        counts = status_counts.get(region.id, {})
        connection_breakdown = connection_counts.get(region.id, {})
        rows.append(
            RegionalReportRow(
                region_id=str(region.id),
                name=region.name,
                color=region.color or DEFAULT_REGION_COLOR,
                is_unassigned=False,
                total_customers=sum(counts.values()),
                active_services=active_services.get(region.id, 0),
                active_customers=counts.get("active", 0),
                suspended_customers=counts.get("suspended", 0),
                disabled_customers=counts.get("disabled", 0),
                canceled_customers=counts.get("canceled", 0),
                blocked_customers=counts.get("blocked", 0),
                other_customers=counts.get("other", 0),
                connection_type_counts=tuple(
                    RegionalConnectionTypeCount(
                        code=column.code,
                        count=connection_breakdown.get(column.code, 0),
                    )
                    for column in connection_type_columns
                ),
                unspecified_customers=connection_breakdown.get("unspecified", 0),
                money=tuple(
                    RegionalReportMoney(
                        currency=currency,
                        billed=values[0],
                        collected=values[1],
                        outstanding=values[2],
                    )
                    for currency, values in sorted(money.get(region.id, {}).items())
                ),
            )
        )

    if region_id is None:
        unassigned_counts = status_counts.get(None, {})
        unassigned_connection_breakdown = connection_counts.get(None, {})
        rows.append(
            RegionalReportRow(
                region_id=None,
                name="Unassigned",
                color="#94a3b8",
                is_unassigned=True,
                total_customers=sum(unassigned_counts.values()),
                active_services=active_services.get(None, 0),
                active_customers=unassigned_counts.get("active", 0),
                suspended_customers=unassigned_counts.get("suspended", 0),
                disabled_customers=unassigned_counts.get("disabled", 0),
                canceled_customers=unassigned_counts.get("canceled", 0),
                blocked_customers=unassigned_counts.get("blocked", 0),
                other_customers=unassigned_counts.get("other", 0),
                connection_type_counts=tuple(
                    RegionalConnectionTypeCount(
                        code=column.code,
                        count=unassigned_connection_breakdown.get(column.code, 0),
                    )
                    for column in connection_type_columns
                ),
                unspecified_customers=unassigned_connection_breakdown.get(
                    "unspecified", 0
                ),
                money=tuple(
                    RegionalReportMoney(
                        currency=currency,
                        billed=values[0],
                        collected=values[1],
                        outstanding=values[2],
                    )
                    for currency, values in sorted(money.get(None, {}).items())
                ),
            )
        )

    totals: dict[str, list[Decimal]] = {}
    for row in rows:
        for item in row.money:
            values = totals.setdefault(
                item.currency, [Decimal("0"), Decimal("0"), Decimal("0")]
            )
            values[0] += item.billed
            values[1] += item.collected
            values[2] += item.outstanding
    currency_totals = tuple(
        RegionalReportMoney(
            currency=currency,
            billed=values[0],
            collected=values[1],
            outstanding=values[2],
        )
        for currency, values in sorted(totals.items())
    )
    primary_currency = currency_totals[0].currency if currency_totals else None
    primary_collected_max = max(
        (
            item.collected
            for row in rows
            for item in row.money
            if item.currency == primary_currency
        ),
        default=Decimal("0"),
    )
    total_customers_stmt = select(func.count(func.distinct(Subscriber.id))).where(
        visible_clause
    )
    if region_id is not None:
        total_customers_stmt = total_customers_stmt.join(
            assignments,
            and_(
                assignments.c.subscriber_id == Subscriber.id,
                assignments.c.region_id == region_id,
            ),
        )
    total_customers = int(db.scalar(total_customers_stmt) or 0)
    total_active_services_stmt = (
        select(func.count(func.distinct(Subscription.id)))
        .join(Subscriber, Subscriber.id == Subscription.subscriber_id)
        .where(visible_clause, Subscription.status == SubscriptionStatus.active)
    )
    if region_id is not None:
        total_active_services_stmt = total_active_services_stmt.join(
            customer_region_nas_devices,
            and_(
                customer_region_nas_devices.c.nas_device_id
                == Subscription.provisioning_nas_device_id,
                customer_region_nas_devices.c.region_id == region_id,
            ),
        )
    total_active_services = int(db.scalar(total_active_services_stmt) or 0)
    return RegionalReportData(
        rows=tuple(rows),
        currency_totals=currency_totals,
        region_options=region_options,
        connection_type_columns=connection_type_columns,
        date_from=effective_from,
        date_to=effective_to,
        selected_region_id=str(region_id) if region_id else None,
        configured_region_count=len(regions),
        total_customers=total_customers,
        total_active_services=total_active_services,
        unassigned_customers=next(
            (row.total_customers for row in rows if row.is_unassigned), 0
        ),
        primary_currency=primary_currency,
        primary_collected_max=primary_collected_max,
    )


def get_pop_site_regional_report_data(
    db: Session, *, query: RegionalReportQuery
) -> PopSiteRegionalReportData:
    """Regional totals from POP site NAS membership, with shared money split equally."""
    start, end, effective_from, effective_to = _regional_report_window(
        date_from=query.date_from.isoformat() if query.date_from else None,
        date_to=query.date_to.isoformat() if query.date_to else None,
    )
    regions = list_regions(db, include_inactive=False)
    options = tuple(
        RegionOption(id=region.id, name=region.name, color=region.color)
        for region in regions
    )
    active_region_nas = (
        select(
            customer_region_nas_devices.c.nas_device_id,
            CustomerRegion.id.label("region_id"),
        )
        .select_from(customer_region_nas_devices)
        .join(
            CustomerRegion, CustomerRegion.id == customer_region_nas_devices.c.region_id
        )
        .where(CustomerRegion.is_active.is_(True))
        .cte("active_pop_region_nas")
    )
    sites = (
        select(
            PopSite.id.label("site_id"),
            PopSite.is_active.label("site_is_active"),
            NasDevice.id.label("nas_id"),
            active_region_nas.c.region_id.label("region_id"),
        )
        .select_from(PopSite)
        .outerjoin(NasDevice, NasDevice.pop_site_id == PopSite.id)
        .outerjoin(active_region_nas, active_region_nas.c.nas_device_id == NasDevice.id)
        .cte("regional_pop_sites")
    )
    assignments = customer_region_assignment_cte().prefix_with("MATERIALIZED")
    memberships = (
        select(
            Subscription.subscriber_id.label("subscriber_id"),
            sites.c.region_id.label("region_id"),
        )
        .select_from(Subscription)
        .join(Subscriber, Subscriber.id == Subscription.subscriber_id)
        .join(sites, sites.c.nas_id == Subscription.provisioning_nas_device_id)
        .join(
            assignments,
            and_(
                assignments.c.subscriber_id == Subscription.subscriber_id,
                or_(
                    assignments.c.region_id == sites.c.region_id,
                    and_(
                        assignments.c.region_id.is_(None),
                        sites.c.region_id.is_(None),
                    ),
                ),
            ),
        )
        .where(subscriber_service.visible_subscriber_clause())
        .distinct()
        .cte("pop_region_memberships")
    )
    weighted = select(
        memberships.c.subscriber_id,
        memberships.c.region_id,
        func.count()
        .over(partition_by=memberships.c.subscriber_id)
        .label("region_count"),
    ).cte("weighted_pop_memberships")
    site_counts = {
        row.region_id: (
            int(row.site_count),
            int(row.active_site_count),
            int(row.nas_count),
        )
        for row in db.execute(
            select(
                sites.c.region_id,
                func.count(func.distinct(sites.c.site_id)).label("site_count"),
                func.count(
                    func.distinct(
                        case((sites.c.site_is_active.is_(True), sites.c.site_id))
                    )
                ).label("active_site_count"),
                func.count(func.distinct(sites.c.nas_id)).label("nas_count"),
            )
            .select_from(sites)
            .group_by(sites.c.region_id)
        )
    }
    customer_counts: dict[UUID | None, dict[str, int]] = {}
    for row in db.execute(
        select(
            memberships.c.region_id,
            sa_cast(Subscriber.status, String).label("status"),
            func.count().label("customer_count"),
        )
        .join(Subscriber, Subscriber.id == memberships.c.subscriber_id)
        .group_by(memberships.c.region_id, Subscriber.status)
    ):
        customer_counts.setdefault(row.region_id, {})[row.status] = int(
            row.customer_count
        )
    money: dict[UUID | None, dict[str, list[Decimal]]] = {}
    for row in db.execute(
        select(
            weighted.c.region_id,
            Invoice.currency,
            func.sum(Invoice.total / weighted.c.region_count).label("billed"),
            func.sum(Invoice.balance_due / weighted.c.region_count).label(
                "outstanding"
            ),
        )
        .join(Invoice, Invoice.account_id == weighted.c.subscriber_id)
        .where(
            Invoice.is_active.is_(True),
            Invoice.is_proforma.is_(False),
            Invoice.status.in_(REGIONAL_REPORT_INVOICE_STATUSES),
            Invoice.issued_at.isnot(None),
            Invoice.issued_at >= start,
            Invoice.issued_at < end,
        )
        .group_by(weighted.c.region_id, Invoice.currency)
    ):
        values = money.setdefault(row.region_id, {}).setdefault(
            str(row.currency or "NGN"), [Decimal("0"), Decimal("0"), Decimal("0")]
        )
        values[0] += row.billed or Decimal("0")
        values[2] += row.outstanding or Decimal("0")
    for row in db.execute(
        select(
            weighted.c.region_id,
            Payment.currency,
            func.sum(
                (Payment.amount - func.coalesce(Payment.refunded_amount, 0))
                / weighted.c.region_count
            ).label("collected"),
        )
        .join(Payment, Payment.account_id == weighted.c.subscriber_id)
        .where(
            Payment.is_active.is_(True),
            Payment.status == PaymentStatus.succeeded,
            Payment.paid_at.isnot(None),
            Payment.paid_at >= start,
            Payment.paid_at < end,
        )
        .group_by(weighted.c.region_id, Payment.currency)
    ):
        values = money.setdefault(row.region_id, {}).setdefault(
            str(row.currency or "NGN"), [Decimal("0"), Decimal("0"), Decimal("0")]
        )
        values[1] += row.collected or Decimal("0")
    region_rows: list[tuple[UUID | None, str, str]] = [
        (region.id, region.name, region.color or DEFAULT_REGION_COLOR)
        for region in regions
        if query.region_id is None or region.id == query.region_id
    ]
    if query.region_id is None and (
        None in site_counts or None in customer_counts or None in money
    ):
        region_rows.append((None, "Unassigned", "#94a3b8"))
    rows = tuple(
        PopSiteRegionalRow(
            region_id=str(region_key) if region_key else None,
            name=name,
            color=color,
            pop_site_count=site_counts.get(region_key, (0, 0, 0))[0],
            active_site_count=site_counts.get(region_key, (0, 0, 0))[1],
            nas_count=site_counts.get(region_key, (0, 0, 0))[2],
            active_customers=customer_counts.get(region_key, {}).get("active", 0),
            suspended_customers=customer_counts.get(region_key, {}).get("suspended", 0),
            money=tuple(
                RegionalReportMoney(currency, values[0], values[1], values[2])
                for currency, values in sorted(money.get(region_key, {}).items())
            ),
        )
        for region_key, name, color in region_rows
    )
    totals: dict[str, list[Decimal]] = {}
    for region_row in rows:
        for item in region_row.money:
            values = totals.setdefault(
                item.currency, [Decimal("0"), Decimal("0"), Decimal("0")]
            )
            values[0] += item.billed
            values[1] += item.collected
            values[2] += item.outstanding
    currency_totals = tuple(
        RegionalReportMoney(currency, values[0], values[1], values[2])
        for currency, values in sorted(totals.items())
    )
    primary_currency = currency_totals[0].currency if currency_totals else None
    return PopSiteRegionalReportData(
        rows=rows,
        currency_totals=currency_totals,
        region_options=options,
        date_from=effective_from,
        date_to=effective_to,
        selected_region_id=str(query.region_id) if query.region_id else None,
        primary_currency=primary_currency,
        primary_collected_max=max(
            (
                item.collected
                for row in rows
                for item in row.money
                if item.currency == primary_currency
            ),
            default=Decimal("0"),
        ),
    )


def build_pop_site_regional_report_csv(data: PopSiteRegionalReportData) -> str:
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "region",
            "bts_pop_sites",
            "nas_devices",
            "active_customers",
            "suspended_customers",
            "currency",
            "collected",
            "billed",
            "outstanding",
        ]
    )
    for row in data.rows:
        for item in row.money or (
            RegionalReportMoney("", Decimal("0"), Decimal("0"), Decimal("0")),
        ):
            writer.writerow(
                [
                    row.name,
                    row.pop_site_count,
                    row.nas_count,
                    row.active_customers,
                    row.suspended_customers,
                    item.currency,
                    item.collected,
                    item.billed,
                    item.outstanding,
                ]
            )
    return output.getvalue()


def build_regional_report_csv(data: RegionalReportData) -> str:
    """Serialize the same regional projection shown in the report table."""

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "region",
            "currency",
            "billed",
            "collected",
            "outstanding",
            "total_customers",
            "active_services",
            "active_customers",
            "suspended_customers",
            "disabled_customers",
            "canceled_customers",
            "blocked_customers",
            "other_customers",
            *(f"{column.code}_customers" for column in data.connection_type_columns),
            "unspecified_customers",
        ]
    )
    for row in data.rows:
        connection_counts = {
            item.code: item.count for item in row.connection_type_counts
        }
        money_rows = row.money or (
            RegionalReportMoney(
                currency="",
                billed=Decimal("0"),
                collected=Decimal("0"),
                outstanding=Decimal("0"),
            ),
        )
        for item in money_rows:
            writer.writerow(
                [
                    row.name,
                    item.currency,
                    item.billed,
                    item.collected,
                    item.outstanding,
                    row.total_customers,
                    row.active_services,
                    row.active_customers,
                    row.suspended_customers,
                    row.disabled_customers,
                    row.canceled_customers,
                    row.blocked_customers,
                    row.other_customers,
                    *(
                        connection_counts.get(column.code, 0)
                        for column in data.connection_type_columns
                    ),
                    row.unspecified_customers,
                ]
            )
    return output.getvalue()


def get_period_collections_summary(
    db: Session, *, window: InclusiveDateRange
) -> PeriodCollectionsSummary:
    """Read successful payment observations for the selected report window."""
    if window.start_date is None or window.end_date is None:
        raise ValueError("A collections report requires both dates")
    day_expression = func.date(Payment.paid_at)
    daily = {
        date.fromisoformat(str(day)): (amount or Decimal("0"), int(count or 0))
        for day, amount, count in db.execute(
            select(
                day_expression,
                func.coalesce(func.sum(Payment.amount), 0),
                func.count(Payment.id),
            )
            .where(
                Payment.is_active.is_(True),
                Payment.status == PaymentStatus.succeeded,
                Payment.paid_at >= window.start_at,
                Payment.paid_at < window.end_before,
            )
            .group_by(day_expression)
        )
    }
    buckets = report_trend_buckets(date_from=window.start_date, date_to=window.end_date)
    values = tuple(
        float(
            sum(
                (
                    amount
                    for day, (amount, _) in daily.items()
                    if bucket.start_at.date() <= day < bucket.end_before.date()
                ),
                Decimal("0"),
            )
        )
        for bucket in buckets
    )
    return PeriodCollectionsSummary(
        total=sum((amount for amount, _ in daily.values()), Decimal("0")),
        trend=CollectionsTrendSeries(
            labels=tuple(bucket.label for bucket in buckets),
            values=values,
            observation_count=sum(count for _, count in daily.values()),
        ),
    )


def list_period_payments(
    db: Session, *, query: PeriodPaymentQuery
) -> tuple[Payment, ...]:
    """Read display/export payment rows from one bounded report window."""
    if query.window.start_at is None or query.window.end_before is None:
        raise ValueError("A payment report requires both dates")
    stmt = (
        select(Payment)
        .options(
            joinedload(Payment.account),
            joinedload(Payment.payment_method),
            joinedload(Payment.provider),
        )
        .where(
            Payment.is_active.is_(True),
            Payment.paid_at >= query.window.start_at,
            Payment.paid_at < query.window.end_before,
        )
        .order_by(Payment.paid_at.desc(), Payment.id.asc())
    )
    if query.status is not None:
        stmt = stmt.where(Payment.status == query.status)
    if query.limit is not None:
        stmt = stmt.limit(query.limit)
    return tuple(db.scalars(stmt).all())


def _revenue_report_window(query: RevenueReportQuery) -> InclusiveDateRange:
    today = datetime.now(UTC).date()
    if query.days is not None:
        if query.date_from is not None or query.date_to is not None:
            raise ValueError("Choose a custom date range or a preset period")
        if query.days < 1 or query.days > MAX_REVENUE_REPORT_DAYS:
            raise ValueError("Revenue report periods are limited to 366 days")
        start_date, end_date = today - timedelta(days=query.days - 1), today
    elif query.date_from is None and query.date_to is None:
        start_date, end_date = today - timedelta(days=29), today
    elif query.date_from is None or query.date_to is None:
        raise ValueError("Select both revenue report dates")
    else:
        start_date, end_date = query.date_from, query.date_to
    if end_date == date.max:
        raise ValueError("Revenue report end date must be before 9999-12-31")
    try:
        window = InclusiveDateRange.from_dates(start_date=start_date, end_date=end_date)
    except InclusiveDateRangeError as exc:
        raise ValueError("Start date must be on or before end date") from exc
    if (end_date - start_date).days + 1 > MAX_REVENUE_REPORT_DAYS:
        raise ValueError("Revenue report periods are limited to 366 days")
    return window


def get_revenue_report_data(
    db: Session, *, query: RevenueReportQuery
) -> RevenueReportData:
    """Compose selected-period collections and current billing snapshots.

    The billing owner supplies lifetime/current financial figures; this read
    projection groups successful payment observations by selected calendar date.
    """
    from app.services.billing import reporting as billing_reporting

    window = _revenue_report_window(query)
    assert window.start_date is not None and window.end_date is not None
    collections = get_period_collections_summary(db=db, window=window)
    lifetime_collections = billing_reporting.get_payments_revenue_summary(db=db)
    outstanding = billing_reporting.get_outstanding_receivables(db=db)
    total_invoiced = billing_reporting.get_total_invoiced(db=db)
    try:
        recurring_revenue = billing_reporting.get_recurring_revenue(db=db)
    except Exception:
        logger.debug("Failed to compute recurring revenue", exc_info=True)
        recurring_revenue = Decimal("0")

    recent_payments = list_period_payments(
        db=db,
        query=PeriodPaymentQuery(
            window=window, status=PaymentStatus.succeeded, limit=10
        ),
    )
    collection_rate = (
        (float(lifetime_collections.total) / float(total_invoiced) * 100)
        if total_invoiced
        else 0
    )
    revenue_chart = (
        ChartProjection.present(
            labels=collections.trend.labels,
            series=(
                ChartSeries(label="Collections (NGN)", values=collections.trend.values),
            ),
            as_of=datetime.now(UTC),
        )
        if collections.trend.observation_count
        else ChartProjection.empty(
            "No successful collections were recorded in this period."
        )
    )
    return RevenueReportData(
        date_from=window.start_date,
        date_to=window.end_date,
        total_collections=collections.total,
        recurring_revenue=recurring_revenue,
        outstanding_amount=outstanding.amount,
        outstanding_count=outstanding.count,
        collection_rate=collection_rate,
        recent_payments=recent_payments,
        revenue_chart=revenue_chart,
    )


def _subscriber_growth_percent(db: Session) -> float | None:
    """Month-over-month new-signup growth; counts owned by subscriber_growth."""
    current_new, previous_new = subscriber_growth.monthly_new_counts(db)
    return _percent_change(current_new, previous_new)


def build_revenue_export_csv(db: Session, *, query: RevenueReportQuery) -> str:
    window = _revenue_report_window(query)
    payments = list_period_payments(
        db=db,
        query=PeriodPaymentQuery(window=window, status=PaymentStatus.succeeded),
    )
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "paid_at",
            "account",
            "account_id",
            "invoice_id",
            "amount",
            "currency",
            "status",
            "payment_method",
            "provider",
        ]
    )
    for payment in payments:
        writer.writerow(
            [
                payment.paid_at.isoformat() if payment.paid_at else "",
                _account_display_name(payment.account),
                str(payment.account_id) if payment.account_id else "",
                _payment_primary_invoice_id(payment) or "",
                str(payment.amount or ""),
                payment.currency or "",
                payment.status.value if payment.status else "",
                (
                    payment.payment_method.label
                    or payment.payment_method.method_type.value
                    if payment.payment_method
                    else ""
                ),
                payment.provider.name if payment.provider else "",
            ]
        )
    content = output.getvalue()
    output.close()
    return content


def _customer_report_scope(
    query: CustomerReportOverviewQuery,
) -> tuple[ColumnElement[bool], ...]:
    start, end, _, _ = _date_range_values(
        date_from=query.date_from.isoformat() if query.date_from else None,
        date_to=query.date_to.isoformat() if query.date_to else None,
    )
    filters: list[ColumnElement[bool]] = [
        subscriber_service.visible_subscriber_clause()
    ]
    if start is not None:
        filters.append(Subscriber.created_at >= start)
    if end is not None:
        filters.append(Subscriber.created_at < end)
    if query.status is not None:
        filters.append(Subscriber.status == query.status)
    return tuple(filters)


def get_customer_report_details(
    db: Session, *, query: CustomerReportOverviewQuery
) -> CustomerReportDetails:
    """Bounded report summary; never load the whole customer cohort as rows."""
    scope = _customer_report_scope(query)
    status_breakdown: dict[str, int] = {}
    total = 0
    for persisted_status, is_active, count in db.execute(
        select(Subscriber.status, Subscriber.is_active, func.count(Subscriber.id))
        .where(*scope)
        .group_by(Subscriber.status, Subscriber.is_active)
    ).all():
        key = (
            persisted_status.value
            if persisted_status is not None
            else (AccountStatus.active if is_active else AccountStatus.canceled).value
        )
        status_breakdown[key] = status_breakdown.get(key, 0) + int(count)
        total += int(count)
    recent = tuple(
        RecentSubscriberReportRow(
            name=sub.name,
            created_at=sub.created_at,
            derived_status=_derive_subscriber_status(sub),
        )
        for sub in db.scalars(
            select(Subscriber)
            .where(*scope)
            .order_by(Subscriber.created_at.desc(), Subscriber.id.desc())
            .limit(10)
        ).all()
    )
    start, end, date_from, date_to = _date_range_values(
        date_from=query.date_from.isoformat() if query.date_from else None,
        date_to=query.date_to.isoformat() if query.date_to else None,
    )
    segments = crm_reporting_service.subscriber_segment_facts(
        db,
        query=crm_reporting_service.SubscriberSegmentQuery(
            start_at=start, end_at=end, status=query.status
        ),
    )
    ticket_counts = dict(segments.ticket_counts_by_region)
    regions: tuple[RegionalSubscriberReportRow, ...] = tuple(
        {
            "region": region,
            "subscribers": count,
            "tickets": ticket_counts.get(region, 0),
        }
        for region, count in segments.customer_counts_by_region
    )
    growth = subscriber_growth.customer_report_growth_series(
        db,
        query=subscriber_growth.CustomerGrowthQuery(
            start_at=start, end_at=end, status=query.status
        ),
    )
    current_scope = f" currently {query.status.value}" if query.status else ""
    growth_chart = (
        ChartProjection.present(
            labels=growth.labels,
            series=(
                ChartSeries(
                    label=f"Visible customers{current_scope}",
                    values=growth.total,
                ),
                ChartSeries(
                    label=f"New sign-ups{current_scope}",
                    values=growth.new,
                ),
            ),
            as_of=datetime.now(UTC),
        )
        if growth.labels and (any(growth.total) or any(growth.new))
        else ChartProjection.empty("No customer history is available for this scope.")
    )
    return CustomerReportDetails(
        total_subscribers=total,
        status_breakdown=status_breakdown,
        recent_subscribers=recent,
        date_from=date_from,
        date_to=date_to,
        status_filter=query.status.value if query.status else "",
        growth_data={
            "labels": list(growth.labels),
            "total": list(growth.total),
            "new": list(growth.new),
        },
        growth_chart=growth_chart,
        plan_distribution=dict(segments.plan_distribution),
        regional_breakdown=regions,
    )


def get_customer_report_page(
    db: Session, *, query: CustomerReportPageQuery
) -> CustomerReportPage:
    """Search and page in SQL, then calculate usage for only visible rows."""
    list_query = customer_report_list_query(query)
    filters = list(_customer_report_scope(query.cohort))
    search = list_query.search or ""
    if search:
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        filters.append(
            or_(
                Subscriber.email.ilike(pattern, escape="\\"),
                Subscriber.first_name.ilike(pattern, escape="\\"),
                Subscriber.last_name.ilike(pattern, escape="\\"),
                (
                    func.coalesce(Subscriber.first_name, "")
                    + " "
                    + func.coalesce(Subscriber.last_name, "")
                ).ilike(pattern, escape="\\"),
                Subscriber.company_name.ilike(pattern, escape="\\"),
                Subscriber.display_name.ilike(pattern, escape="\\"),
                Subscriber.account_number.ilike(pattern, escape="\\"),
                Subscriber.subscriber_number.ilike(pattern, escape="\\"),
            )
        )
    total = int(db.scalar(select(func.count(Subscriber.id)).where(*filters)) or 0)
    meta = PageMeta.from_query(list_query, total)
    list_query = list_query.with_page(meta.page)
    created_order = (
        Subscriber.created_at.desc()
        if list_query.sort_dir == "desc"
        else Subscriber.created_at.asc()
    )
    id_order = (
        Subscriber.id.desc() if list_query.sort_dir == "desc" else Subscriber.id.asc()
    )
    subscribers = list(
        db.scalars(
            select(Subscriber)
            .where(*filters)
            .order_by(created_order, id_order)
            .limit(list_query.per_page)
            .offset(list_query.offset)
        ).all()
    )
    usage_start, usage_end, usage_date_from, usage_date_to = (
        _customer_report_usage_window(
            date_from=query.cohort.date_from.isoformat()
            if query.cohort.date_from
            else None,
            date_to=query.cohort.date_to.isoformat() if query.cohort.date_to else None,
        )
    )
    _attach_period_usage_to_subscribers(
        db, subscribers, start=usage_start, end=usage_end
    )
    customers = tuple(
        CustomerReportCustomerRow(
            name=sub.name,
            detail_url=f"/admin/customers/person/{sub.id}",
            status=sub.status,
            period_usage_gb=getattr(sub, "period_usage_gb", 0.0),
            period_avg_mbps=getattr(sub, "period_avg_mbps", 0.0),
            period_usage_source=getattr(
                sub,
                "period_usage_source",
                usage_summary_service.PeriodUsageSource.unavailable,
            ),
            email=sub.email,
            created_at=sub.created_at,
        )
        for sub in subscribers
    )
    return CustomerReportPage(
        customers=customers,
        list_query=list_query,
        meta=meta,
        usage_date_from=usage_date_from,
        usage_date_to=usage_date_to,
        total=total,
        page=meta.page,
        per_page=meta.per_page,
        has_previous=meta.has_previous,
        has_next=meta.has_next,
        search=search,
    )


def get_customer_report_period_usage(
    db: Session, *, query: CustomerReportOverviewQuery
) -> CustomerReportUsageDetails:
    """Calculate the exact whole-cohort usage only when the operator requests it."""
    usage_start, usage_end, shown_start, shown_end = _customer_report_usage_window(
        date_from=query.date_from.isoformat() if query.date_from else None,
        date_to=query.date_to.isoformat() if query.date_to else None,
    )
    subscriber_ids = tuple(
        db.scalars(select(Subscriber.id).where(*_customer_report_scope(query))).all()
    )
    rows = usage_summary_service.period_usage_by_subscriber(
        db,
        query=usage_summary_service.PeriodUsageQuery(
            subscriber_ids=subscriber_ids, start=usage_start, end=usage_end
        ),
    )
    return CustomerReportUsageDetails(
        total_usage_gb=round(sum(row.usage_bytes for row in rows) / (1024**3), 2),
        usage_has_data=any(
            row.source != usage_summary_service.PeriodUsageSource.unavailable
            for row in rows
        ),
        usage_includes_estimate=any(
            row.source
            in {
                usage_summary_service.PeriodUsageSource.bandwidth_estimate,
                usage_summary_service.PeriodUsageSource.mixed,
            }
            for row in rows
        ),
        usage_date_from=shown_start,
        usage_date_to=shown_end,
    )


def build_subscribers_export_csv(
    db: Session,
    days: int | None = None,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    status: str | None = None,
) -> str:
    all_subscribers = _load_report_subscribers(
        db,
        date_from=date_from,
        date_to=date_to,
        status=status,
    )
    if days:
        cutoff = datetime.now(UTC) - timedelta(days=days)
        all_subscribers = [
            sub
            for sub in all_subscribers
            if (created_at := _ensure_aware_datetime(sub.created_at)) is not None
            and created_at >= cutoff
        ]
    usage_start, usage_end, _, _ = _customer_report_usage_window(
        days=days,
        date_from=date_from,
        date_to=date_to,
    )
    _attach_period_usage_to_subscribers(
        db,
        all_subscribers,
        start=usage_start,
        end=usage_end,
    )
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "subscriber_id",
            "name",
            "type",
            "status",
            "created_at",
            "period_usage_gb",
            "period_avg_mbps",
            "period_active_services",
            "period_usage_source",
        ]
    )
    for sub in all_subscribers:
        derived_status = _derive_subscriber_status(sub)
        name = (
            sub.company_name
            if sub.category == SubscriberCategory.business
            else f"{sub.first_name} {sub.last_name}".strip()
            or sub.display_name
            or "Subscriber"
        )
        subscriber_type = (
            "organization" if sub.category == SubscriberCategory.business else "person"
        )
        writer.writerow(
            [
                str(sub.id),
                name,
                subscriber_type or "",
                derived_status.value if derived_status else "",
                (
                    created_at.isoformat()
                    if (created_at := subscriber_service.get_effective_created_at(sub))
                    is not None
                    else ""
                ),
                getattr(sub, "period_usage_gb", 0),
                getattr(sub, "period_avg_mbps", 0),
                getattr(sub, "period_active_services", 0),
                getattr(
                    sub,
                    "period_usage_source",
                    usage_summary_service.PeriodUsageSource.unavailable,
                ).value,
            ]
        )
    content = output.getvalue()
    output.close()
    return content


def _churn_filter_url(
    *,
    status: str,
    period: str | None,
    date_from: str | None,
    date_to: str | None,
) -> str:
    if not date_from and not date_to and not period:
        return _customers_report_cohort_url(status=status)
    return _churn_overview_url(
        status=status, period=period, date_from=date_from, date_to=date_to
    )


def _churn_overview_url(
    *,
    status: str | None,
    period: str | None,
    date_from: str | None,
    date_to: str | None,
) -> str:
    params = urlencode(
        {
            key: value
            for key, value in {
                "status": status,
                "period": period,
                "date_from": date_from,
                "date_to": date_to,
            }.items()
            if value
        }
    )
    return f"/admin/reports/churn{f'?{params}' if params else ''}#churn-summary"


def get_churn_report_data(
    db: Session,
    *,
    status: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    period: str | None = None,
) -> ChurnReportData:
    """Compose the churn report from the subscriber growth/churn read owner.

    Counts, the monthly churn series, and the recent churn-event list are
    owned by app.services.subscriber_growth; this function assembles and
    presents.
    """
    status_filter = subscriber_growth.normalize_churn_status(status)
    period_filter = period or ("custom" if date_from or date_to else "")
    filter_kwargs = {
        key: value
        for key, value in {
            "status": status_filter,
            "date_from": date_from,
            "date_to": date_to,
        }.items()
        if value is not None
    }
    if filter_kwargs:
        summary = subscriber_growth.churn_summary(db=db, **filter_kwargs)
    else:
        # Preserve the narrow call shape for lightweight report doubles and
        # keep the unfiltered path identical to the historical report.
        summary = subscriber_growth.churn_summary(db=db)
    total_subscribers = summary.total
    suspended_count = summary.suspended_count
    # KPI-parity: churn_summary() uses the strict persisted status rule that
    # drives the selected event/date window, so the Cancellations tile cannot
    # silently ignore the active report filters.
    cancelled_count = summary.cancelled_count
    active_count = summary.active_count
    event_count = (
        suspended_count
        if status_filter == AccountStatus.suspended.value
        else cancelled_count
        if status_filter == AccountStatus.canceled.value
        else summary.churn_count or cancelled_count + suspended_count
    )
    churn_rate = (event_count / total_subscribers * 100) if total_subscribers > 0 else 0
    # Retention is the strict active share, not the complement of cancellations
    # (which also includes suspended and other non-cancelled states).
    retention_rate = (
        (active_count / total_subscribers * 100) if total_subscribers > 0 else 0
    )
    # Tone is owned by the report, not re-derived in the template: churn worsens
    # as it rises, so its semantic signal flips at the same thresholds the
    # dashboard reads. Count tiles drill into exact customer cohorts; rate tiles
    # return to the overview showing the identical aggregate (KPI-parity).
    churn_tone = (
        StatusTone.negative
        if churn_rate > 10
        else StatusTone.warning
        if churn_rate > 5
        else StatusTone.positive
    )
    churn_kpis = {
        "churn_rate": Kpi(
            label="Churn Rate",
            value=StateValue.present(f"{churn_rate:.1f}%"),
            # A rate is an aggregate over the full population, not the
            # cancelled numerator alone. Drill back to the overview that shows
            # the identical aggregate rather than a mismatched entity list.
            cohort_url=_churn_overview_url(
                status=status_filter,
                period=period_filter,
                date_from=date_from,
                date_to=date_to,
            ),
            tone=churn_tone,
        ),
        "cancelled": Kpi(
            label="Cancellations",
            value=StateValue.present(cancelled_count),
            cohort_url=_churn_filter_url(
                status=AccountStatus.canceled.value,
                period=period_filter,
                date_from=date_from,
                date_to=date_to,
            ),
            tone=StatusTone.negative,
        ),
        "suspended": Kpi(
            label="Suspensions",
            value=StateValue.present(suspended_count),
            cohort_url=_churn_filter_url(
                status=AccountStatus.suspended.value,
                period=period_filter,
                date_from=date_from,
                date_to=date_to,
            ),
            tone=StatusTone.warning,
        ),
        "retention_rate": Kpi(
            label="Retention Rate",
            value=StateValue.present(f"{retention_rate:.1f}%"),
            cohort_url=_churn_overview_url(
                status=status_filter,
                period=period_filter,
                date_from=date_from,
                date_to=date_to,
            ),
            tone=StatusTone.positive,
        ),
    }
    if date_from or date_to:
        churn_start, churn_end = subscriber_growth.churn_window(
            date_from=date_from, date_to=date_to
        )
        churn_reasons = dict(
            crm_reporting_service.subscription_churn_reason_counts(
                db=db,
                status=status_filter,
                date_from=churn_start,
                date_to=churn_end,
            )
        )
    elif status_filter:
        churn_reasons = dict(
            crm_reporting_service.subscription_churn_reason_counts(
                db=db, status=status_filter
            )
        )
    else:
        churn_reasons = dict(
            crm_reporting_service.subscription_churn_reason_counts(db=db)
        )
    if filter_kwargs:
        monthly_churn = subscriber_growth.monthly_churn_series(
            db=db,
            status=status_filter,
            date_from=date_from,
            date_to=date_to,
        )
    else:
        monthly_churn = subscriber_growth.monthly_churn_series(db=db)
    chart_event_label = (
        "Cancellations"
        if status_filter == AccountStatus.canceled.value
        else "Suspensions"
        if status_filter == AccountStatus.suspended.value
        else "Churn events"
    )
    empty_event_label = (
        "cancellations"
        if status_filter == AccountStatus.canceled.value
        else "suspensions"
        if status_filter == AccountStatus.suspended.value
        else "cancellations or suspensions"
    )
    churn_chart = (
        ChartProjection.present(
            labels=monthly_churn.labels,
            series=(
                ChartSeries(
                    label="Churn rate (% of opening customers)",
                    values=monthly_churn.rates,
                ),
                ChartSeries(label=chart_event_label, values=monthly_churn.counts),
            ),
            as_of=datetime.now(UTC),
        )
        if monthly_churn.labels and total_subscribers > 0
        else ChartProjection.empty(
            f"No {empty_event_label} were recorded in the selected period."
        )
    )
    return ChurnReportData(
        churn_kpis=churn_kpis,
        churn_rate=churn_rate,
        retention_rate=retention_rate,
        cancelled_count=cancelled_count,
        suspended_count=suspended_count,
        churn_reasons=churn_reasons,
        recent_events=tuple(
            subscriber_growth.recent_churn_events(
                db=db,
                limit=10,
                status=status_filter,
                date_from=date_from,
                date_to=date_to,
            )
        ),
        churn_chart=churn_chart,
        period=period_filter,
        status_filter=status_filter or "",
        date_from=date_from or "",
        date_to=date_to or "",
    )


def build_churn_export_csv(
    db: Session,
    days: int | None = None,
    *,
    status: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
) -> str:
    # Keep export semantics identical to the page: both read from the same
    # normalized lifecycle-event projection instead of loading every
    # subscriber and applying the date filter in Python.
    status_filter = subscriber_growth.normalize_churn_status(status)
    if days and not date_from:
        now = datetime.now(UTC).astimezone(APP_TIMEZONE)
        date_from = (now - timedelta(days=days - 1)).date().isoformat()
        date_to = date_to or now.date().isoformat()
    summary = subscriber_growth.churn_summary(
        db=db,
        status=status_filter,
        date_from=date_from,
        date_to=date_to,
    )
    events = subscriber_growth.recent_churn_events(
        db=db,
        limit=None,
        status=status_filter,
        date_from=date_from,
        date_to=date_to,
    )
    # Keep lightweight report doubles and genuinely empty databases useful
    # without reintroducing the production full-table path. Real legacy rows
    # are already represented by the fallback branch in _churn_event_source.
    if not events and summary.total == 0:
        legacy_subscribers = _load_report_subscribers(db)
        legacy_rows = [
            sub
            for sub in legacy_subscribers
            if status_filter is None
            or _derive_subscriber_status(sub).value == status_filter
        ]
        if legacy_rows:
            cancelled_count = sum(
                _derive_subscriber_status(sub) == AccountStatus.canceled
                for sub in legacy_rows
            )
            suspended_count = sum(
                _derive_subscriber_status(sub) == AccountStatus.suspended
                for sub in legacy_rows
            )
            active_count = sum(
                _derive_subscriber_status(sub) == AccountStatus.active
                for sub in legacy_rows
            )
            summary = subscriber_growth.ChurnSummary(
                total=len(legacy_rows),
                cancelled_count=cancelled_count,
                suspended_count=suspended_count,
                active_count=active_count,
                churn_count=(
                    cancelled_count
                    if status_filter == AccountStatus.canceled.value
                    else suspended_count
                    if status_filter == AccountStatus.suspended.value
                    else cancelled_count + suspended_count
                ),
            )
            events = [
                subscriber_growth.RecentChurnEvent(
                    subscriber=sub,
                    status=_derive_subscriber_status(sub).value,
                    occurred_at=(
                        subscriber_service.get_effective_updated_at(sub)
                        or datetime.now(UTC)
                    ),
                )
                for sub in legacy_rows
                if _derive_subscriber_status(sub)
                in (AccountStatus.canceled, AccountStatus.suspended)
            ]
    total_subscribers = summary.total
    event_count = (
        summary.suspended_count
        if status_filter == AccountStatus.suspended.value
        else summary.cancelled_count
        if status_filter == AccountStatus.canceled.value
        else summary.churn_count
    )
    churn_rate = (event_count / total_subscribers * 100) if total_subscribers else 0
    retention_rate = (
        (summary.active_count / total_subscribers * 100) if total_subscribers else 0
    )
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["metric", "value"])
    writer.writerow(["total_subscribers", total_subscribers])
    writer.writerow(["cancelled_count", summary.cancelled_count])
    writer.writerow(["suspended_count", summary.suspended_count])
    writer.writerow(["churn_rate_percent", f"{churn_rate:.2f}"])
    writer.writerow(["retention_rate_percent", f"{retention_rate:.2f}"])
    writer.writerow(["report_window_days", days or ""])
    writer.writerow(["status_filter", status_filter or "all"])
    writer.writerow(["date_from", date_from or ""])
    writer.writerow(["date_to", date_to or ""])
    writer.writerow([])
    writer.writerow(["subscriber_id", "name", "status", "updated_at"])
    for event in events:
        sub = event.subscriber
        name = (
            sub.company_name
            if sub.category == SubscriberCategory.business
            else f"{sub.first_name} {sub.last_name}".strip()
            or sub.display_name
            or "Subscriber"
        )
        writer.writerow(
            [
                str(sub.id),
                name,
                event.status,
                (event.occurred_at.isoformat() if event.occurred_at else ""),
            ]
        )
    content = output.getvalue()
    output.close()
    return content


def get_technician_report_data(
    db: Session,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
) -> TechnicianReportData:
    """Compose the technician report from the provisioning read owner.

    The aggregated figures are owned by
    app.services.provisioning_managers.technician_report_stats; this function
    assembles them with the recent-completion listing and owns presentation
    (the top-10 slice) only.
    """
    from app.services import provisioning_managers

    start_at, end_at, _, _ = _date_range_values(date_from=date_from, date_to=date_to)
    stats = provisioning_managers.technician_report_stats(
        db, start_at=start_at, end_at=end_at
    )
    recent_completions = provisioning_managers.recent_completed_appointments(
        db,
        start_at=start_at,
        end_at=end_at,
        limit=10,
    )
    trend_chart = provisioning_managers.technician_completion_trend(
        db,
        query=provisioning_managers.TechnicianTrendQuery(
            start_at=start_at, end_before=end_at
        ),
    )

    return {
        "total_technicians": stats["total_technicians"],
        "jobs_completed": stats["jobs_completed"],
        "avg_completion_hours": stats["avg_completion_hours"],
        "appointment_completion_rate": stats["appointment_completion_rate"],
        "technician_stats": stats["technician_stats"][:10],
        "job_type_breakdown": stats["job_type_breakdown"],
        "recent_completions": recent_completions,
        "date_from": date_from or "",
        "date_to": date_to or "",
        "trend_chart": trend_chart,
        "trend_range": (
            f"{date_from} – {date_to}" if date_from and date_to else "Available history"
        ),
    }


def build_technician_export_csv(
    db: Session,
    days: int | None = None,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
) -> str:
    if days and not date_from:
        date_from = (datetime.now(UTC) - timedelta(days=days)).date().isoformat()
    report_data = get_technician_report_data(db, date_from=date_from, date_to=date_to)
    technician_stats = list(report_data.get("technician_stats") or [])
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "technician",
            "total_jobs",
            "completed_jobs",
            "avg_completion_hours",
            "completion_rate_percent",
            "jobs_completed_total",
            "report_window_days",
        ]
    )
    jobs_completed = report_data.get("jobs_completed", 0)
    for tech in technician_stats:
        writer.writerow(
            [
                tech["name"],
                tech["total_jobs"],
                tech["completed_jobs"],
                tech["avg_hours"],
                tech["completion_rate"],
                jobs_completed,
                days or "",
            ]
        )
    content = output.getvalue()
    output.close()
    return content
