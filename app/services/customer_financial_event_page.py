"""Bounded customer ledger projection owned by customer.financial_position.

Native cohort predicates and the prepaid-opening correction are shared with
the canonical full reader. SQL aggregates/window balances precede LIMIT; no
source documents or whole-history event arrays cross this boundary.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import TypeAlias, TypeVar
from uuid import UUID

from sqlalchemy import (
    Numeric,
    String,
    Uuid,
    case,
    cast,
    func,
    literal,
    or_,
    select,
    union_all,
)
from sqlalchemy.orm import InstrumentedAttribute, Session
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import CTE, Select

from app.models.billing import (
    CreditNote,
    Invoice,
    InvoiceClosure,
    LedgerEntry,
    LedgerEntryType,
    LedgerSource,
    Payment,
    PaymentAllocation,
    PaymentSettlement,
)
from app.models.prepaid_funding import PrepaidFundingBaseline
from app.services import customer_financial_ledger as ledger
from app.services.domain_errors import DomainError
from app.services.list_query import (
    ListDefinition,
    ListFieldDefinition,
    ListQuery,
    PageMeta,
)

_SQLT = TypeVar("_SQLT")
_SQL: TypeAlias = ColumnElement[_SQLT] | InstrumentedAttribute[_SQLT]
_ProjectedColumn: TypeAlias = (
    ColumnElement[str]
    | ColumnElement[UUID]
    | ColumnElement[datetime]
    | ColumnElement[Decimal]
    | ColumnElement[UUID | None]
    | ColumnElement[str | None]
)

CUSTOMER_EVENT_LIST = ListDefinition(
    key="admin-customer-financial-events",
    fields=(ListFieldDefinition("occurred_at", "Date", sortable=True),),
    default_sort="occurred_at",
    default_sort_dir="desc",
    default_per_page=10,
    per_page_options=(10,),
)


@dataclass(frozen=True, slots=True)
class CustomerFinancialPageQuery:
    account_id: UUID
    list_query: ListQuery


@dataclass(frozen=True, slots=True)
class CustomerFinancialPageRow:
    id: str
    entry_type: LedgerEntryType
    source: LedgerSource
    amount: Decimal
    currency: str
    memo: str
    occurred_at: datetime
    linked_invoice_id: UUID | None
    running_balance: Decimal


@dataclass(frozen=True, slots=True)
class CustomerFinancialCurrencyTotals:
    currency: str
    credit_count: int
    debit_count: int
    credits: Decimal
    debits: Decimal


@dataclass(frozen=True, slots=True)
class CustomerFinancialPage:
    rows: tuple[CustomerFinancialPageRow, ...]
    totals: tuple[CustomerFinancialCurrencyTotals, ...]
    list_query: ListQuery
    page_meta: PageMeta


def _money(value: _SQL[Decimal]) -> ColumnElement[Decimal]:
    return cast(func.round(func.coalesce(value, 0), 2), Numeric(20, 2))


def _text(value: _SQL[str | None]) -> ColumnElement[str]:
    return func.nullif(cast(value, String), "")


def _native_rows(*, db: Session, account_id: UUID) -> CTE:
    """Build native identity rows from the full reader's exact source cohorts."""
    queries = ledger._native_financial_queries(db, account_id=account_id, currency=None)

    def columns(
        kind: str,
        identifier: _SQL[UUID],
        entry_type: _SQL[str] | _SQL[LedgerEntryType],
        source: _SQL[str],
        amount: _SQL[Decimal],
        currency: _SQL[str],
        occurred: _SQL[datetime],
        recorded: _SQL[datetime],
        memo: _SQL[str | None],
        reference: _SQL[str | None],
        linked_invoice: _SQL[UUID] | None = None,
    ) -> tuple[_ProjectedColumn, ...]:
        return (
            literal(kind).label("kind"),
            identifier.label("record_id"),
            cast(entry_type, String).label("entry_type"),
            cast(source, String).label("source"),
            amount.label("amount"),
            currency.label("source_currency"),
            func.coalesce(occurred, func.now()).label("occurred_at"),
            func.coalesce(recorded, occurred, func.now()).label("recorded_at"),
            memo.label("memo"),
            reference.label("reference"),
            (
                linked_invoice
                if linked_invoice is not None
                else literal(None, type_=Uuid())
            ).label("linked_invoice_id"),
        )

    payment_value = case(
        (PaymentSettlement.id.is_not(None), _money(PaymentSettlement.amount)),
        else_=_money(Payment.amount),
    ) - _money(Payment.refunded_amount)
    payment_currency = func.coalesce(
        _text(
            case(
                (PaymentSettlement.id.is_not(None), PaymentSettlement.currency),
                else_=Payment.currency,
            )
        ),
        "NGN",
    )
    payments = (
        queries.payments.outerjoin(
            PaymentSettlement, PaymentSettlement.payment_id == Payment.id
        )
        .filter(payment_value > 0)
        .with_entities(
            *columns(
                "payment",
                Payment.id,
                literal("credit"),
                literal("payment"),
                payment_value,
                payment_currency,
                func.coalesce(Payment.paid_at, Payment.created_at),
                Payment.created_at,
                Payment.memo,
                Payment.receipt_number,
            )
        )
        .statement
    )
    allocations = queries.allocations.with_entities(
        *columns(
            "external-allocation",
            PaymentAllocation.id,
            literal("credit"),
            literal("payment"),
            _money(PaymentAllocation.amount),
            func.coalesce(_text(Payment.currency), _text(Invoice.currency), "NGN"),
            PaymentAllocation.created_at,
            PaymentAllocation.created_at,
            func.coalesce(_text(PaymentAllocation.memo), Payment.memo),
            literal(None, String),
            Invoice.id,
        )
    ).statement
    invoices = queries.invoices.with_entities(
        *columns(
            "invoice",
            Invoice.id,
            literal("debit"),
            literal("invoice"),
            _money(Invoice.total),
            func.coalesce(_text(Invoice.currency), "NGN"),
            func.coalesce(Invoice.issued_at, Invoice.created_at),
            Invoice.created_at,
            Invoice.memo,
            Invoice.invoice_number,
        )
    ).statement
    baseline = queries.baselines.with_entities(
        PrepaidFundingBaseline.currency.label("currency"),
        PrepaidFundingBaseline.position_at.label("position_at"),
    ).subquery("prepaid_opening_scope")
    prepaid = (
        queries.prepaid.outerjoin(
            baseline,
            baseline.c.currency == func.coalesce(_text(Invoice.currency), "NGN"),
        )
        .with_entities(
            *columns(
                "prepaid-invoice-consumption",
                Invoice.id,
                literal("debit"),
                literal("invoice"),
                _money(
                    ledger._prepaid_consumption_amount_expr(
                        baseline.c.position_at, correlate=baseline
                    )
                ),
                func.coalesce(_text(Invoice.currency), "NGN"),
                func.coalesce(Invoice.paid_at, Invoice.issued_at, Invoice.created_at),
                Invoice.created_at,
                literal(None, String),
                Invoice.invoice_number,
            )
        )
        .statement
    )
    writeoffs = queries.writeoffs.with_entities(
        *columns(
            "invoice-writeoff",
            InvoiceClosure.id,
            literal("credit"),
            literal("adjustment"),
            _money(InvoiceClosure.amount),
            func.coalesce(
                _text(InvoiceClosure.currency), _text(Invoice.currency), "NGN"
            ),
            InvoiceClosure.created_at,
            InvoiceClosure.created_at,
            InvoiceClosure.reason,
            Invoice.invoice_number,
            Invoice.id,
        )
    ).statement
    notes = queries.notes.with_entities(
        *columns(
            "credit-note",
            CreditNote.id,
            literal("credit"),
            literal("credit_note"),
            _money(CreditNote.total),
            func.coalesce(_text(CreditNote.currency), "NGN"),
            CreditNote.created_at,
            CreditNote.created_at,
            CreditNote.memo,
            CreditNote.credit_number,
        )
    ).statement
    entries = queries.entries.with_entities(
        *columns(
            "ledger",
            LedgerEntry.id,
            LedgerEntry.entry_type,
            func.coalesce(cast(LedgerEntry.source, String), "other"),
            _money(LedgerEntry.amount),
            func.coalesce(_text(LedgerEntry.currency), "NGN"),
            func.coalesce(LedgerEntry.effective_date, LedgerEntry.created_at),
            LedgerEntry.created_at,
            LedgerEntry.memo,
            literal(None, String),
        )
    ).statement
    openings = queries.baselines.with_entities(
        *columns(
            "prepaid-opening",
            PrepaidFundingBaseline.id,
            case((_money(PrepaidFundingBaseline.amount) >= 0, "credit"), else_="debit"),
            literal("adjustment"),
            func.abs(_money(PrepaidFundingBaseline.amount)),
            PrepaidFundingBaseline.currency,
            PrepaidFundingBaseline.position_at,
            PrepaidFundingBaseline.created_at,
            literal(None, String),
            literal(None, String),
        )
    ).statement
    selections: list[Select[tuple[object, ...]]] = []
    for branch in (
        payments,
        allocations,
        invoices,
        prepaid,
        writeoffs,
        notes,
        entries,
        openings,
    ):
        if not isinstance(branch, Select):
            raise RuntimeError("Native financial cohorts must be SELECT statements")
        selections.append(branch)
    native = union_all(*selections).subquery("native_financial_events")
    active_openings = queries.baselines.with_entities(
        PrepaidFundingBaseline.currency.label("currency"),
        PrepaidFundingBaseline.position_at.label("position_at"),
    ).subquery("active_openings")
    currency = func.coalesce(
        func.nullif(func.upper(func.trim(native.c.source_currency)), ""), "NGN"
    ).label("currency")
    event_id = (native.c.kind + literal(":") + cast(native.c.record_id, String)).label(
        "event_id"
    )
    return (
        select(native, currency, event_id)
        .outerjoin(
            active_openings, active_openings.c.currency == native.c.source_currency
        )
        .where(
            or_(
                native.c.kind == "prepaid-opening",
                active_openings.c.position_at.is_(None),
                native.c.occurred_at > active_openings.c.position_at,
                native.c.recorded_at > active_openings.c.position_at,
            )
        )
        .cte("canonical_financial_events")
    )


def _memo(
    *,
    kind: str,
    source: LedgerSource,
    value: str | None,
    reference: str | None,
    record_id: UUID,
    linked_invoice_id: UUID | None,
) -> str:
    if kind == "prepaid-opening":
        return "Reviewed prepaid opening position"
    if kind == "prepaid-invoice-consumption":
        return f"Prepaid service consumed by invoice {reference or record_id}"
    if value:
        return value
    if kind == "payment":
        return reference or "Payment received"
    if kind == "external-allocation":
        return "Payment allocated to invoice"
    if kind == "invoice":
        return f"Invoice {reference}" if reference else "Service invoice"
    if kind == "invoice-writeoff":
        return f"Write-off invoice {reference or linked_invoice_id}"
    if kind == "credit-note":
        return reference or "Credit note"
    return source.value.replace("_", " ").title()


def page(*, db: Session, query: CustomerFinancialPageQuery) -> CustomerFinancialPage:
    state = query.list_query
    if state.definition != CUSTOMER_EVENT_LIST:
        raise DomainError(
            code="customer.financial_position.invalid_page",
            message="Invalid customer financial page contract.",
            retryable=False,
        )
    native = _native_rows(db=db, account_id=query.account_id)
    credit = native.c.entry_type == "credit"
    totals = tuple(
        CustomerFinancialCurrencyTotals(
            currency=row.currency,
            credit_count=int(row.credit_count),
            debit_count=int(row.debit_count),
            credits=ledger._money(row.credits),
            debits=ledger._money(row.debits),
        )
        for row in db.execute(
            select(
                native.c.currency,
                func.count().filter(credit).label("credit_count"),
                func.count().filter(~credit).label("debit_count"),
                func.sum(case((credit, native.c.amount), else_=0)).label("credits"),
                func.sum(case((credit, 0), else_=native.c.amount)).label("debits"),
            )
            .group_by(native.c.currency)
            .order_by(native.c.currency)
        )
    )
    meta = PageMeta.from_query(
        state, sum(item.credit_count + item.debit_count for item in totals)
    )
    state = state.with_page(meta.page)
    signed = case((credit, native.c.amount), else_=-native.c.amount)
    balanced = select(
        native,
        func.sum(signed)
        .over(
            partition_by=native.c.currency,
            order_by=(native.c.occurred_at, native.c.event_id),
            rows=(None, 0),
        )
        .label("running_balance"),
    ).subquery("balanced_financial_events")
    descending = state.sort_dir == "desc"
    statement = (
        select(balanced)
        .order_by(
            balanced.c.occurred_at.desc()
            if descending
            else balanced.c.occurred_at.asc(),
            balanced.c.event_id.desc() if descending else balanced.c.event_id.asc(),
        )
        .limit(state.per_page)
        .offset(state.offset)
    )
    rows = tuple(
        CustomerFinancialPageRow(
            id=f"{row.kind}:{row.record_id}",
            entry_type=LedgerEntryType(row.entry_type),
            source=LedgerSource(row.source),
            amount=ledger._money(row.amount),
            currency=row.currency,
            memo=_memo(
                kind=row.kind,
                source=LedgerSource(row.source),
                value=row.memo,
                reference=row.reference,
                record_id=row.record_id,
                linked_invoice_id=row.linked_invoice_id,
            ),
            occurred_at=ledger._event_date(row.occurred_at),
            linked_invoice_id=row.linked_invoice_id,
            running_balance=ledger._money(row.running_balance),
        )
        for row in db.execute(statement)
    )
    return CustomerFinancialPage(
        rows=rows, totals=totals, list_query=state, page_meta=meta
    )
