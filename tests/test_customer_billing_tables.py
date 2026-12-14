from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import HTTPException, Request

from app.models.billing import Invoice, InvoiceStatus, Payment, PaymentStatus
from app.models.subscriber import UserType
from app.services.customer_billing_tables import (
    build_customer_billing_table_query,
    list_customer_billing_table,
)
from app.web.admin import customers as customer_routes


def test_invoice_table_filters_before_bounded_pagination(db_session, subscriber):
    start = datetime(2026, 1, 1, tzinfo=UTC)
    invoices = [
        Invoice(
            account_id=subscriber.id,
            invoice_number=f"MATCH-{index:02d}",
            status=InvoiceStatus.issued if index < 23 else InvoiceStatus.paid,
            total=Decimal(index + 1),
            balance_due=Decimal(index + 1),
            issued_at=start + timedelta(days=index),
            currency="NGN",
            is_active=True,
        )
        for index in range(30)
    ]
    invoices.append(
        Invoice(
            account_id=subscriber.id,
            invoice_number="MATCH-INACTIVE",
            status=InvoiceStatus.issued,
            total=Decimal("99"),
            balance_due=Decimal("99"),
            currency="NGN",
            is_active=False,
        )
    )
    db_session.add_all(invoices)
    db_session.flush()

    result = list_customer_billing_table(
        db_session,
        query=build_customer_billing_table_query(
            account_id=subscriber.id,
            kind="invoices",
            page=2,
            search="MATCH",
            status="issued",
        ),
    )

    assert result.page_meta.total_items == 23
    assert result.page_meta.total_pages == 3
    assert result.page_meta.page == 2
    assert len(result.rows) == 10
    assert [row.reference for row in result.rows] == [
        f"MATCH-{index:02d}" for index in range(12, 2, -1)
    ]
    assert result.list_query.params() == (
        ("search", "MATCH"),
        ("status", "issued"),
        ("sort", "date"),
        ("dir", "desc"),
        ("page", "2"),
        ("per_page", "10"),
    )


def test_payment_table_sort_and_inactive_scope(db_session, subscriber):
    db_session.add_all(
        [
            Payment(
                account_id=subscriber.id,
                receipt_number=f"RCPT-{index}",
                status=PaymentStatus.succeeded,
                amount=Decimal(index * 10),
                currency="NGN",
                is_active=index != 12,
            )
            for index in range(1, 13)
        ]
    )
    db_session.flush()

    result = list_customer_billing_table(
        db_session,
        query=build_customer_billing_table_query(
            account_id=subscriber.id,
            kind="payments",
            page=5,
            sort="amount",
            direction="asc",
        ),
    )

    assert result.page_meta.total_items == 11
    assert result.page_meta.total_pages == 2
    assert result.page_meta.page == 2
    assert result.list_query.page == 2
    assert [row.reference for row in result.rows] == ["RCPT-11"]


def test_reference_search_treats_like_wildcards_as_literal(db_session, subscriber):
    db_session.add_all(
        [
            Invoice(
                account_id=subscriber.id,
                invoice_number="INV_100%",
                status=InvoiceStatus.issued,
                total=Decimal("10.00"),
                balance_due=Decimal("10.00"),
                currency="NGN",
                is_active=True,
            ),
            Invoice(
                account_id=subscriber.id,
                invoice_number="INV-100X",
                status=InvoiceStatus.issued,
                total=Decimal("10.00"),
                balance_due=Decimal("10.00"),
                currency="NGN",
                is_active=True,
            ),
            Payment(
                account_id=subscriber.id,
                receipt_number="PAY_1",
                status=PaymentStatus.succeeded,
                amount=Decimal("10.00"),
                currency="NGN",
                is_active=True,
            ),
            Payment(
                account_id=subscriber.id,
                receipt_number="PAY-1",
                status=PaymentStatus.succeeded,
                amount=Decimal("10.00"),
                currency="NGN",
                is_active=True,
            ),
        ]
    )
    db_session.flush()

    invoices = list_customer_billing_table(
        db_session,
        query=build_customer_billing_table_query(
            account_id=subscriber.id, kind="invoices", search="_100%"
        ),
    )
    payments = list_customer_billing_table(
        db_session,
        query=build_customer_billing_table_query(
            account_id=subscriber.id, kind="payments", search="PAY_"
        ),
    )

    assert [row.reference for row in invoices.rows] == ["INV_100%"]
    assert [row.reference for row in payments.rows] == ["PAY_1"]


def test_customer_billing_table_query_rejects_unsupported_controls():
    with pytest.raises(ValueError):
        build_customer_billing_table_query(
            account_id=uuid4(), kind="payments", status="not-a-status"
        )
    with pytest.raises(ValueError):
        build_customer_billing_table_query(
            account_id=uuid4(), kind="invoices", sort="unsupported"
        )


def test_lazy_billing_route_refuses_missing_billing_permission(
    monkeypatch, db_session, subscriber
):
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": f"/admin/customers/person/{subscriber.id}/billing/payments",
            "headers": [],
        }
    )
    request.state.auth = {"principal_id": str(subscriber.id)}
    monkeypatch.setattr(customer_routes, "has_permission", lambda *_args: False)

    with pytest.raises(HTTPException) as denied:
        customer_routes.customer_billing_table(
            request=request,
            customer_id=subscriber.id,
            kind="payments",
            page=1,
            per_page=10,
            search="",
            status="",
            sort="date",
            direction="desc",
            db=db_session,
        )

    assert denied.value.status_code == 403


def test_lazy_billing_route_renders_tab_scoped_page(
    monkeypatch, db_session, subscriber
):
    subscriber.user_type = UserType.customer
    db_session.flush()
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": f"/admin/customers/person/{subscriber.id}/billing/invoices",
            "headers": [],
        }
    )
    request.state.auth = {"principal_id": str(subscriber.id)}
    monkeypatch.setattr(customer_routes, "has_permission", lambda *_args: True)

    response = customer_routes.customer_billing_table(
        request=request,
        customer_id=subscriber.id,
        kind="invoices",
        page=1,
        per_page=10,
        search="",
        status="",
        sort="date",
        direction="desc",
        db=db_session,
    )

    body = response.body.decode("utf-8")
    assert response.status_code == 200
    assert "x-show=\"billingSubTab === 'invoices'\"" in body
    assert 'data-dmui-table="sub-admin-customers-detail-invoices"' in body
    assert "Page 1 of 1" in body
