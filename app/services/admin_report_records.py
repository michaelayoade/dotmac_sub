"""Live read projections shared by record reports and their CSV exports."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from decimal import Decimal
from enum import StrEnum
from typing import Generic, TypeAlias, TypeVar, cast
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from sqlalchemy.sql import Select
from sqlalchemy.sql.elements import ColumnElement

from app.models.billing import Invoice, InvoiceStatus
from app.models.catalog import (
    CatalogOffer,
    Subscription,
    SubscriptionAddOn,
    SubscriptionStatus,
)
from app.models.subscriber import Subscriber
from app.services.domain_errors import DomainError
from app.services.list_query import (
    ListDefinition,
    ListFieldDefinition,
    ListQuery,
    PageMeta,
)
from app.services.status_presentation import (
    StatusPresentation,
    invoice_status_presentation,
)


class RecordReport(StrEnum):
    invoices = "invoices"
    statements = "statements"
    new_services = "new-services"
    custom_pricing = "custom-pricing"


class InvalidRecordReportQuery(DomainError):
    def __init__(self, message: str) -> None:
        super().__init__(
            code="ui.admin_report_records.invalid_query",
            message=message,
            retryable=False,
        )


DateFilter = tuple[date | None, date | None]
ReportValue = str | int | Decimal | date | datetime | None


@dataclass(frozen=True, slots=True)
class RecordReportQuery:
    report: RecordReport
    dates: DateFilter = (None, None)
    status: InvoiceStatus | None = None
    page: int = 1
    per_page: int = 25
    sort: str | None = None
    direction: str | None = None

    def list_query(self) -> ListQuery:
        start, end = self.dates
        if start and end and start > end:
            raise InvalidRecordReportQuery(
                "Choose an end date on or after the start date."
            )
        filters: dict[str, date | str | None] = {}
        if self.report in (RecordReport.invoices, RecordReport.new_services):
            filters.update(date_from=start, date_to=end)
        if self.report is RecordReport.invoices:
            filters["status"] = self.status.value if self.status else None
        try:
            return DEFINITIONS[self.report].build_query(
                search=None,
                filters=filters,
                sort_by=self.sort,
                sort_dir=self.direction,
                page=self.page,
                per_page=self.per_page,
            )
        except ValueError as exc:
            raise InvalidRecordReportQuery(
                "Choose an available sort or page size."
            ) from exc


@dataclass(frozen=True, slots=True)
class InvoiceReportRow:
    reference: str
    status: InvoiceStatus
    tax: Decimal
    total: Decimal
    issued_at: datetime | None
    currency: str

    @property
    def status_presentation(self) -> StatusPresentation:
        return invoice_status_presentation(self.status)


@dataclass(frozen=True, slots=True)
class StatementReportRow:
    name: str | None
    doc_count: int
    total: Decimal
    currency: str | None


@dataclass(frozen=True, slots=True)
class NewServiceReportRow:
    subscriber: str | None
    plan: str | None
    price: Decimal | None
    start_at: datetime | None
    status: SubscriptionStatus


@dataclass(frozen=True, slots=True)
class CustomPriceReportRow:
    subscriber: str | None
    plan: str | None
    price: Decimal | None
    status: SubscriptionStatus


ReportRow = (
    InvoiceReportRow | StatementReportRow | NewServiceReportRow | CustomPriceReportRow
)


@dataclass(frozen=True, slots=True)
class RecordReportPage:
    rows: tuple[ReportRow, ...]
    list_query: ListQuery
    page_meta: PageMeta
    active_addon_count: int | None


_DATES = (
    ListFieldDefinition("date_from", "From", filterable=True),
    ListFieldDefinition("date_to", "To", filterable=True),
)
DEFINITIONS = {
    RecordReport.invoices: ListDefinition(
        "report-invoices",
        (
            *_DATES,
            ListFieldDefinition("status", "Status", filterable=True),
            ListFieldDefinition("issued", "Issued", sortable=True),
        ),
        default_sort="issued",
    ),
    RecordReport.statements: ListDefinition(
        "report-statements",
        (ListFieldDefinition("customer", "Customer", sortable=True),),
        default_sort="customer",
        default_sort_dir="asc",
    ),
    RecordReport.new_services: ListDefinition(
        "report-new-services",
        (*_DATES, ListFieldDefinition("started", "Started", sortable=True)),
        default_sort="started",
    ),
    RecordReport.custom_pricing: ListDefinition(
        "report-custom-pricing",
        (ListFieldDefinition("price", "Unit price", sortable=True),),
        default_sort="price",
    ),
}


def _date_filters(
    column: ColumnElement[datetime | None], dates: DateFilter
) -> tuple[ColumnElement[bool], ...]:
    start, end = dates
    conditions = []
    if start:
        conditions.append(column >= datetime.combine(start, time.min, tzinfo=UTC))
    if end:
        conditions.append(column <= datetime.combine(end, time.max, tzinfo=UTC))
    return tuple(conditions)


InvoiceRecord: TypeAlias = tuple[
    UUID, str | None, InvoiceStatus, Decimal, Decimal, datetime | None, str
]
StatementRecord: TypeAlias = tuple[str | None, int, Decimal, str | None]
NewServiceRecord: TypeAlias = tuple[
    str, str, Decimal | None, datetime | None, SubscriptionStatus
]
CustomPriceRecord: TypeAlias = tuple[str, str, Decimal | None, SubscriptionStatus]


T = TypeVar("T", bound=tuple[object, ...])


@dataclass(frozen=True, slots=True)
class _RecordSelection(Generic[T]):
    filtered: Select[T]
    ordered: Select[T]


def _invoice_selection(
    query: RecordReportQuery, order: ListQuery
) -> _RecordSelection[InvoiceRecord]:
    stmt = select(
        Invoice.id,
        Invoice.invoice_number,
        Invoice.status,
        Invoice.tax_total,
        Invoice.total,
        Invoice.issued_at,
        Invoice.currency,
    ).where(*_date_filters(Invoice.issued_at.expression, query.dates))
    if query.status is not None:
        stmt = stmt.where(Invoice.status == query.status)
    sort = (
        Invoice.issued_at.asc() if order.sort_dir == "asc" else Invoice.issued_at.desc()
    )
    return _RecordSelection(stmt, stmt.order_by(sort.nulls_last(), Invoice.id))


def _statement_selection(order: ListQuery) -> _RecordSelection[StatementRecord]:
    name = (Subscriber.first_name + " " + Subscriber.last_name).label("name")
    stmt = (
        select(
            name,
            func.count(Invoice.id),
            func.coalesce(func.sum(Invoice.total), Decimal("0")),
            Invoice.currency,
        )
        .select_from(Subscriber)
        .outerjoin(Invoice, Invoice.account_id == Subscriber.id)
        .group_by(Subscriber.id, name, Invoice.currency)
    )
    sort = name.asc() if order.sort_dir == "asc" else name.desc()
    # SQLAlchemy does not widen the expression types across an outer join.
    filtered = cast(Select[StatementRecord], stmt)
    return _RecordSelection(
        filtered, filtered.order_by(sort.nulls_last(), Subscriber.id, Invoice.currency)
    )


def _new_service_selection(
    query: RecordReportQuery, order: ListQuery
) -> _RecordSelection[NewServiceRecord]:
    name = (Subscriber.first_name + " " + Subscriber.last_name).label("name")
    stmt = select(
        name,
        CatalogOffer.name,
        Subscription.unit_price,
        Subscription.start_at,
        Subscription.status,
    )
    stmt = (
        stmt.select_from(Subscription)
        .join(CatalogOffer, Subscription.offer_id == CatalogOffer.id)
        .join(Subscriber, Subscription.subscriber_id == Subscriber.id)
        .where(*_date_filters(Subscription.start_at.expression, query.dates))
    )
    sort = (
        Subscription.start_at.asc()
        if order.sort_dir == "asc"
        else Subscription.start_at.desc()
    )
    return _RecordSelection(stmt, stmt.order_by(sort.nulls_last(), Subscription.id))


def _price_selection(order: ListQuery) -> _RecordSelection[CustomPriceRecord]:
    name = (Subscriber.first_name + " " + Subscriber.last_name).label("name")
    stmt = select(
        name, CatalogOffer.name, Subscription.unit_price, Subscription.status
    ).select_from(Subscription)
    stmt = (
        stmt.join(CatalogOffer, Subscription.offer_id == CatalogOffer.id)
        .join(Subscriber, Subscription.subscriber_id == Subscriber.id)
        .where(
            Subscription.unit_price.is_not(None),
            Subscription.status == SubscriptionStatus.active,
        )
    )
    sort = (
        Subscription.unit_price.asc()
        if order.sort_dir == "asc"
        else Subscription.unit_price.desc()
    )
    return _RecordSelection(stmt, stmt.order_by(sort, Subscription.id))


def _select_rows(
    db: Session, selection: _RecordSelection[T], page: PageMeta | None
) -> Iterator[T]:
    stmt = selection.ordered
    if page is None:
        stmt = stmt.execution_options(yield_per=500)
    else:
        stmt = stmt.offset((page.page - 1) * page.per_page).limit(page.per_page)
    result = db.execute(stmt).tuples()
    try:
        yield from result
    finally:
        result.close()


def _project(
    db: Session, query: RecordReportQuery, order: ListQuery, *, for_export: bool
) -> tuple[PageMeta, Iterator[ReportRow]]:
    def page_for(selection: _RecordSelection[T]) -> PageMeta:
        total = (
            0
            if for_export
            else db.scalar(
                select(func.count()).select_from(selection.filtered.subquery())
            )
        )
        return PageMeta.from_query(order, int(total or 0))

    match query.report:
        case RecordReport.invoices:
            invoices = _invoice_selection(query, order)
            page = page_for(invoices)
            rows = (
                InvoiceReportRow(
                    number or str(record_id)[:8],
                    status,
                    tax,
                    total,
                    issued_at,
                    currency,
                )
                for record_id, number, status, tax, total, issued_at, currency in _select_rows(
                    db, invoices, None if for_export else page
                )
            )
            return page, rows
        case RecordReport.statements:
            statements = _statement_selection(order)
            page = page_for(statements)
            return page, (
                StatementReportRow(*row)
                for row in _select_rows(db, statements, None if for_export else page)
            )
        case RecordReport.new_services:
            services = _new_service_selection(query, order)
            page = page_for(services)
            return page, (
                NewServiceReportRow(*row)
                for row in _select_rows(db, services, None if for_export else page)
            )
        case RecordReport.custom_pricing:
            prices = _price_selection(order)
            page = page_for(prices)
            return page, (
                CustomPriceReportRow(*row)
                for row in _select_rows(db, prices, None if for_export else page)
            )


def read_page(db: Session, *, query: RecordReportQuery) -> RecordReportPage:
    order = query.list_query()
    page, rows = _project(db, query, order, for_export=False)
    active_addons = None
    if query.report is RecordReport.custom_pricing:
        active_addons = (
            db.scalar(
                select(func.count(SubscriptionAddOn.id)).where(
                    SubscriptionAddOn.end_at.is_(None)
                    | (SubscriptionAddOn.end_at > datetime.now(UTC))
                )
            )
            or 0
        )
    return RecordReportPage(
        tuple(rows), order.with_page(page.page), page, active_addons
    )


CSV_HEADERS = {
    RecordReport.invoices: (
        "invoice_number",
        "status",
        "tax_amount",
        "total_amount",
        "issued_at",
        "currency",
    ),
    RecordReport.statements: ("customer", "documents", "total", "currency"),
    RecordReport.new_services: ("subscriber", "plan", "price", "start_date", "status"),
    RecordReport.custom_pricing: ("subscriber", "plan", "unit_price", "status"),
}


def export_rows(
    db: Session, *, query: RecordReportQuery
) -> Iterator[tuple[ReportValue, ...]]:
    _, rows = _project(db, query, query.list_query(), for_export=True)
    for row in rows:
        match row:
            case InvoiceReportRow():
                yield (
                    row.reference,
                    row.status.value,
                    row.tax,
                    row.total,
                    row.issued_at,
                    row.currency,
                )
            case StatementReportRow():
                yield row.name, row.doc_count, row.total, row.currency
            case NewServiceReportRow():
                yield (
                    row.subscriber,
                    row.plan,
                    row.price,
                    row.start_at,
                    row.status.value,
                )
            case CustomPriceReportRow():
                yield row.subscriber, row.plan, row.price, row.status.value
