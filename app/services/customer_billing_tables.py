"""Bounded read models for customer detail billing tables."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.billing import Invoice, InvoiceStatus, Payment, PaymentStatus
from app.schemas.status_presentation import StatusPresentation
from app.services.list_query import (
    ListDefinition,
    ListFieldDefinition,
    ListQuery,
    PageMeta,
)
from app.services.status_presentation import (
    invoice_status_presentation,
    payment_status_presentation,
)

BillingTableKind = Literal["invoices", "payments"]

_BILLING_TABLE_FIELDS = (
    ListFieldDefinition("reference", "Reference", searchable=True, sortable=True),
    ListFieldDefinition("date", "Date", sortable=True),
    ListFieldDefinition("status", "Status", filterable=True),
    ListFieldDefinition("amount", "Amount", sortable=True),
)
CUSTOMER_INVOICE_TABLE_DEFINITION = ListDefinition(
    key="customer_detail_invoices",
    fields=_BILLING_TABLE_FIELDS,
    default_sort="date",
    default_per_page=10,
    per_page_options=(10, 25, 50),
)
CUSTOMER_PAYMENT_TABLE_DEFINITION = ListDefinition(
    key="customer_detail_payments",
    fields=_BILLING_TABLE_FIELDS,
    default_sort="date",
    default_per_page=10,
    per_page_options=(10, 25, 50),
)


@dataclass(frozen=True, slots=True)
class CustomerBillingTableQuery:
    account_id: UUID
    kind: BillingTableKind
    list_query: ListQuery
    status: InvoiceStatus | PaymentStatus | None = None

    def __post_init__(self) -> None:
        if self.kind not in ("invoices", "payments"):
            raise ValueError("Invalid customer billing table kind")
        expected_definition = (
            CUSTOMER_INVOICE_TABLE_DEFINITION
            if self.kind == "invoices"
            else CUSTOMER_PAYMENT_TABLE_DEFINITION
        )
        if self.list_query.definition != expected_definition:
            raise ValueError("Invalid customer billing table definition")
        if len(self.list_query.search or "") > 80:
            raise ValueError("Customer billing table search is too long")
        if self.list_query.filter_value("status") != (
            self.status.value if self.status is not None else None
        ):
            raise ValueError("Customer billing status filter is inconsistent")
        if (
            self.kind == "invoices"
            and self.status is not None
            and not isinstance(self.status, InvoiceStatus)
        ):
            raise ValueError("Invalid invoice status filter")
        if (
            self.kind == "payments"
            and self.status is not None
            and not isinstance(self.status, PaymentStatus)
        ):
            raise ValueError("Invalid payment status filter")


def build_customer_billing_table_query(
    *,
    account_id: UUID,
    kind: BillingTableKind,
    page: int = 1,
    per_page: int | None = None,
    search: str = "",
    status: str = "",
    sort: str | None = None,
    direction: str | None = None,
) -> CustomerBillingTableQuery:
    """Normalize the detail table through Sub's shared list contract."""
    definition = (
        CUSTOMER_INVOICE_TABLE_DEFINITION
        if kind == "invoices"
        else CUSTOMER_PAYMENT_TABLE_DEFINITION
    )
    status_type = InvoiceStatus if kind == "invoices" else PaymentStatus
    normalized_status = status.strip()
    status_filter = status_type(normalized_status) if normalized_status else None
    list_query = definition.build_query(
        search=search,
        filters={"status": status_filter.value if status_filter else None},
        sort_by=sort,
        sort_dir=direction,
        page=page,
        per_page=per_page,
    )
    return CustomerBillingTableQuery(
        account_id=account_id,
        kind=kind,
        list_query=list_query,
        status=status_filter,
    )


@dataclass(frozen=True, slots=True)
class CustomerBillingTableRow:
    id: UUID
    reference: str
    occurred_at: datetime | None
    status: StatusPresentation
    amount: Decimal
    balance: Decimal | None
    currency: str


@dataclass(frozen=True, slots=True)
class CustomerBillingTablePage:
    kind: BillingTableKind
    rows: tuple[CustomerBillingTableRow, ...]
    status_options: tuple[str, ...]
    list_query: ListQuery
    page_meta: PageMeta


def _literal_contains_pattern(value: str) -> str:
    """Treat a reference search as text, not SQL LIKE wildcards."""
    escaped = value.replace("/", "//").replace("%", "/%").replace("_", "/_")
    return f"%{escaped}%"


def list_customer_billing_table(
    db: Session, *, query: CustomerBillingTableQuery
) -> CustomerBillingTablePage:
    """Filter and count one account before fetching its requested page."""
    list_query = query.list_query
    search = list_query.search or ""
    if query.kind == "invoices":
        statement = db.query(Invoice).filter(
            Invoice.account_id == query.account_id, Invoice.is_active.is_(True)
        )
        if search:
            statement = statement.filter(
                Invoice.invoice_number.ilike(
                    _literal_contains_pattern(search), escape="/"
                )
            )
        if query.status is not None:
            statement = statement.filter(Invoice.status == query.status)
        date_column = func.coalesce(Invoice.issued_at, Invoice.created_at)
        sort_column = {
            "date": date_column,
            "reference": Invoice.invoice_number,
            "amount": Invoice.total,
        }[list_query.sort_by]
        total = statement.count()
        page_meta = PageMeta.from_query(list_query, total)
        order = (
            sort_column.asc() if list_query.sort_dir == "asc" else sort_column.desc()
        )
        invoices = (
            statement.order_by(order, Invoice.id.desc())
            .offset((page_meta.page - 1) * list_query.per_page)
            .limit(list_query.per_page)
            .all()
        )
        rows = tuple(
            CustomerBillingTableRow(
                id=invoice.id,
                reference=invoice.invoice_number or str(invoice.id)[:8].upper(),
                occurred_at=invoice.issued_at or invoice.created_at,
                status=invoice_status_presentation(invoice.status),
                amount=invoice.total or Decimal("0.00"),
                balance=invoice.balance_due or Decimal("0.00"),
                currency=invoice.currency or "NGN",
            )
            for invoice in invoices
        )
    else:
        payment_statement = db.query(Payment).filter(
            Payment.account_id == query.account_id, Payment.is_active.is_(True)
        )
        if search:
            payment_statement = payment_statement.filter(
                Payment.receipt_number.ilike(
                    _literal_contains_pattern(search), escape="/"
                )
            )
        if query.status is not None:
            payment_statement = payment_statement.filter(Payment.status == query.status)
        date_column = func.coalesce(Payment.paid_at, Payment.created_at)
        sort_column = {
            "date": date_column,
            "reference": Payment.receipt_number,
            "amount": Payment.amount,
        }[list_query.sort_by]
        total = payment_statement.count()
        page_meta = PageMeta.from_query(list_query, total)
        order = (
            sort_column.asc() if list_query.sort_dir == "asc" else sort_column.desc()
        )
        payments = (
            payment_statement.order_by(order, Payment.id.desc())
            .offset((page_meta.page - 1) * list_query.per_page)
            .limit(list_query.per_page)
            .all()
        )
        rows = tuple(
            CustomerBillingTableRow(
                id=payment.id,
                reference=payment.receipt_number or str(payment.id)[:8].upper(),
                occurred_at=payment.paid_at or payment.created_at,
                status=payment_status_presentation(payment.status),
                amount=payment.amount or Decimal("0.00"),
                balance=None,
                currency=payment.currency or "NGN",
            )
            for payment in payments
        )
    return CustomerBillingTablePage(
        kind=query.kind,
        rows=rows,
        status_options=tuple(
            status.value
            for status in (InvoiceStatus if query.kind == "invoices" else PaymentStatus)
        ),
        list_query=list_query.with_page(page_meta.page),
        page_meta=page_meta,
    )
