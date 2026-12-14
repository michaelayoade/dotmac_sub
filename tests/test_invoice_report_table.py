"""The invoice report counts and pages the same filtered record set."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.models.billing import Invoice, InvoiceStatus
from app.services.web_reports_extended import (
    INVOICE_REPORT_LIST,
    get_invoice_report_page,
)


def test_invoice_report_filters_before_counting_and_paging(db_session, subscriber):
    issued_at = datetime(2026, 1, 10, tzinfo=UTC)
    db_session.add_all(
        Invoice(
            account_id=subscriber.id,
            invoice_number=f"INV-{index:03d}",
            status=InvoiceStatus.draft,
            issued_at=issued_at + timedelta(minutes=index),
            total=Decimal(index),
        )
        for index in range(26)
    )
    db_session.add(
        Invoice(
            account_id=subscriber.id,
            invoice_number="REF%001",
            status=InvoiceStatus.paid,
            issued_at=issued_at,
            total=Decimal("100.00"),
        )
    )
    db_session.flush()

    first = get_invoice_report_page(
        db_session,
        list_query=INVOICE_REPORT_LIST.build_query(
            search="INV-",
            filters={"status": "draft"},
            page=1,
        ),
    )
    second = get_invoice_report_page(
        db_session,
        list_query=INVOICE_REPORT_LIST.build_query(
            search="INV-",
            filters={"status": "draft"},
            page=2,
        ),
    )
    assert first.page_meta.total_items == 26
    assert first.page_meta.total_pages == 2
    assert len(first.invoices) == 25
    assert [invoice.invoice_number for invoice in second.invoices] == ["INV-000"]
    assert second.list_query.filter_value("status") == "draft"

    literal = get_invoice_report_page(
        db_session,
        list_query=INVOICE_REPORT_LIST.build_query(search="%", filters={}, page=5),
    )
    assert literal.page_meta.total_items == 1
    assert literal.page_meta.page == 1
    assert [invoice.invoice_number for invoice in literal.invoices] == ["REF%001"]
