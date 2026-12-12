import csv
from dataclasses import replace
from datetime import UTC, date, datetime, time
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.models.billing import Invoice, InvoiceLine, InvoiceStatus
from app.models.catalog import (
    AccessType,
    CatalogOffer,
    PriceBasis,
    ServiceType,
    Subscription,
)
from app.models.subscriber import Subscriber
from app.services import admin_report_records as records
from app.services import tax_accounting, web_reports_extended
from app.services.billing import reporting


def _invoice(
    subscriber: Subscriber,
    *,
    reference: str,
    issued: datetime,
    currency: str = "NGN",
    status: InvoiceStatus = InvoiceStatus.issued,
) -> Invoice:
    return Invoice(
        account_id=subscriber.id,
        invoice_number=reference,
        issued_at=issued,
        due_at=issued,
        status=status,
        currency=currency,
        subtotal=Decimal("100"),
        tax_total=Decimal("10"),
        total=Decimal("110"),
        balance_due=Decimal("110"),
        is_active=True,
    )


def test_invoice_pages_and_csv_share_the_full_filtered_set(
    db_session: Session, subscriber: Subscriber
) -> None:
    day = date(2026, 11, 2)
    issued = datetime.combine(day, time.max, tzinfo=UTC)
    db_session.add_all(
        [
            _invoice(subscriber, reference=f"REPORT-{i}", issued=issued)
            for i in range(205)
        ]
    )
    db_session.add_all(
        [
            _invoice(
                subscriber,
                reference="WRONG-STATUS",
                issued=issued,
                status=InvoiceStatus.paid,
            ),
            _invoice(
                subscriber,
                reference="WRONG-DATE",
                issued=datetime(2026, 11, 3, tzinfo=UTC),
            ),
        ]
    )
    db_session.flush()
    query = records.RecordReportQuery(
        records.RecordReport.invoices,
        dates=(day, day),
        status=InvoiceStatus.issued,
        per_page=100,
    )
    first = records.read_page(db_session, query=query)
    second = records.read_page(db_session, query=replace(query, page=2))
    last = records.read_page(db_session, query=replace(query, page=99))
    assert first.page_meta.total_items == 205
    assert last.page_meta.page == last.list_query.page == 3
    assert [len(page.rows) for page in (first, second, last)] == [100, 100, 5]

    export = web_reports_extended.build_extended_report_export(
        db_session,
        query=web_reports_extended.ExtendedReportExportQuery(
            kind=web_reports_extended.ExtendedReportExportKind.invoices,
            record_query=query,
        ),
    )
    references = [line.split(",")[0] for line in export.content.splitlines()[1:]]
    visible = [
        row.reference
        for page in (first, second, last)
        for row in page.rows
        if isinstance(row, records.InvoiceReportRow)
    ]
    assert references == visible
    assert len(set(references)) == 205


def test_statement_keeps_currencies_separate(
    db_session: Session, subscriber: Subscriber
) -> None:
    issued = datetime(2026, 11, 2, tzinfo=UTC)
    db_session.add_all(
        [
            _invoice(subscriber, reference="NGN-1", issued=issued),
            _invoice(subscriber, reference="USD-1", issued=issued, currency="USD"),
        ]
    )
    db_session.flush()
    page = records.read_page(
        db_session, query=records.RecordReportQuery(records.RecordReport.statements)
    )
    assert {
        (row.currency, row.doc_count, row.total)
        for row in page.rows
        if isinstance(row, records.StatementReportRow)
    } == {("NGN", 1, Decimal("110")), ("USD", 1, Decimal("110"))}


def test_invalid_report_period_is_not_treated_as_an_empty_result() -> None:
    query = records.RecordReportQuery(
        records.RecordReport.new_services, dates=(date(2026, 12, 5), date(2026, 12, 1))
    )
    with pytest.raises(records.InvalidRecordReportQuery, match="end date"):
        query.list_query()


def test_tax_page_preserves_full_totals_and_csv_exceeds_preview_limit(
    db_session: Session, subscriber: Subscriber
) -> None:
    issued = datetime(2026, 11, 2, tzinfo=UTC)
    db_session.add_all(
        [_invoice(subscriber, reference=f"TAX-{i}", issued=issued) for i in range(201)]
    )
    db_session.flush()
    report = tax_accounting.build_tax_report(
        db_session,
        sections=tax_accounting.TaxReportSections(
            invoices=tax_accounting.TaxReportSectionQuery(page=2, page_size=50)
        ),
    )
    assert (report.invoice_page.number, report.invoice_page.pages) == (2, 5)
    assert len(report.invoice_rows) == 50
    assert report.output_tax_invoice_count == 201
    assert report.wht_page.number == 1
    export = web_reports_extended.build_extended_report_export(
        db_session,
        query=web_reports_extended.ExtendedReportExportQuery(
            kind=web_reports_extended.ExtendedReportExportKind.tax,
        ),
    )
    assert len(export.content.splitlines()) == 202


@pytest.mark.parametrize("kind", list(reporting.PlanReportKind))
def test_plan_report_pages_and_export_share_the_full_plan_selection(
    db_session: Session, subscriber: Subscriber, kind: reporting.PlanReportKind
) -> None:
    day = date(2026, 11, 2)
    for i in range(25):
        offer = CatalogOffer(
            name=f"Fiber {'50%' if i < 23 else '500'} {i:02d}",
            service_type=ServiceType.residential,
            access_type=AccessType.fiber,
            price_basis=PriceBasis.flat,
        )
        db_session.add(offer)
        db_session.flush()
        sub = Subscription(subscriber_id=subscriber.id, offer_id=offer.id)
        db_session.add(sub)
        db_session.flush()
        issued = datetime.combine(day, time.max, tzinfo=UTC)
        invoice = _invoice(subscriber, reference=f"PLAN-{i}", issued=issued)
        outside = _invoice(
            subscriber, reference=f"NEXT-{i}", issued=datetime(2026, 11, 3, tzinfo=UTC)
        )
        db_session.add_all([invoice, outside])
        db_session.flush()
        db_session.add_all(
            [
                InvoiceLine(
                    invoice_id=invoice.id,
                    subscription_id=sub.id,
                    description="Usage",
                    amount=Decimal("10"),
                ),
                InvoiceLine(
                    invoice_id=invoice.id,
                    subscription_id=sub.id,
                    description="Additional usage",
                    amount=Decimal("5"),
                ),
                InvoiceLine(
                    invoice_id=outside.id,
                    subscription_id=sub.id,
                    description="Next day",
                    amount=Decimal("80"),
                ),
            ]
        )
    db_session.flush()
    query = reporting.PlanReportQuery(
        kind=kind, search=" fIBER 50% ", date_from=day, date_to=day, per_page=10
    )
    pages = [
        reporting.get_plan_report_page(db_session, query=replace(query, page=number))
        for number in (1, 2, 99)
    ]
    assert [len(page.rows) for page in pages] == [10, 10, 3]
    assert all(page.page_meta.total_items == 23 for page in pages)
    assert pages[-1].page_meta.page == pages[-1].list_query.page == 3
    visible = [row for page in pages for row in page.rows]
    assert [row.name for row in visible] == [f"Fiber 50% {i:02d}" for i in range(23)]
    assert all(row.count == 1 for row in visible)
    if kind is reporting.PlanReportKind.revenue:
        assert all(row.revenue == Decimal("15") for row in visible)
        assert pages[0].chart_rows == pages[-1].chart_rows == tuple(visible[:20])
    else:
        assert not pages[0].chart_rows
    export = web_reports_extended.build_extended_report_export(
        db_session,
        query=web_reports_extended.ExtendedReportExportQuery(
            kind=web_reports_extended.ExtendedReportExportKind(kind.value),
            plan_query=replace(query, page=2),
        ),
    )
    assert [line["plan"] for line in csv.DictReader(export.content.splitlines())] == [
        row.name for row in visible
    ]
