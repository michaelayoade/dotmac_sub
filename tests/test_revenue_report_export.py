from __future__ import annotations

import csv
import io
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.models.billing import Payment, PaymentMethod, PaymentMethodType, PaymentStatus
from app.services import web_reports
from app.services.billing import reporting as billing_reporting
from app.services.inclusive_date_range import InclusiveDateRange


def _payment(
    db_session,
    *,
    account_id,
    paid_at: datetime,
    payment_method_id,
    amount: str,
    status: PaymentStatus = PaymentStatus.succeeded,
) -> Payment:
    payment = Payment(
        account_id=account_id,
        payment_method_id=payment_method_id,
        amount=Decimal(amount),
        currency="NGN",
        status=status,
        paid_at=paid_at,
        created_at=paid_at,
        is_active=True,
    )
    db_session.add(payment)
    db_session.commit()
    return payment


def test_revenue_export_uses_payment_method_label(db_session, subscriber):
    method = PaymentMethod(
        account_id=subscriber.id,
        method_type=PaymentMethodType.transfer,
        label="Bank transfer",
        is_active=True,
    )
    db_session.add(method)
    db_session.commit()

    paid_at = datetime(2026, 10, 28, 12, 0, tzinfo=UTC)
    _payment(
        db_session,
        account_id=subscriber.id,
        paid_at=paid_at,
        payment_method_id=method.id,
        amount="1250.00",
    )

    rows = list(
        csv.DictReader(
            io.StringIO(
                web_reports.build_revenue_export_csv(
                    db_session,
                    query=web_reports.RevenueReportQuery(
                        date_from=date(2026, 10, 28),
                        date_to=date(2026, 10, 28),
                    ),
                )
            )
        )
    )

    assert len(rows) == 1
    assert rows[0]["account_id"] == str(subscriber.id)
    assert rows[0]["amount"] == "1250.00"
    assert rows[0]["status"] == PaymentStatus.succeeded.value
    assert rows[0]["payment_method"] == "Bank transfer"


def test_revenue_export_uses_inclusive_dates_before_selecting_rows(
    db_session, subscriber
):
    for day, hour in ((27, 23), (28, 0), (28, 23), (29, 0)):
        _payment(
            db_session,
            account_id=subscriber.id,
            paid_at=datetime(2026, 10, day, hour, 0, tzinfo=UTC),
            payment_method_id=None,
            amount="10.00",
        )

    rows = list(
        csv.DictReader(
            io.StringIO(
                web_reports.build_revenue_export_csv(
                    db_session,
                    query=web_reports.RevenueReportQuery(
                        date_from=date(2026, 10, 28),
                        date_to=date(2026, 10, 28),
                    ),
                )
            )
        )
    )

    assert [datetime.fromisoformat(row["paid_at"]).hour for row in rows] == [23, 0]
    assert all(
        datetime.fromisoformat(row["paid_at"]).date() == date(2026, 10, 28)
        for row in rows
    )
    summary = billing_reporting.get_period_collections_summary(
        db_session,
        window=InclusiveDateRange.from_dates(
            start_date=date(2026, 10, 28),
            end_date=date(2026, 10, 28),
        ),
    )
    assert summary.total == Decimal("20.00")
    assert summary.trend.labels == ("28 Oct",)


def test_revenue_export_matches_successful_collections(db_session, subscriber):
    paid_at = datetime(2026, 10, 28, 12, tzinfo=UTC)
    _payment(
        db_session,
        account_id=subscriber.id,
        paid_at=paid_at,
        payment_method_id=None,
        amount="50.00",
    )
    _payment(
        db_session,
        account_id=subscriber.id,
        paid_at=paid_at,
        payment_method_id=None,
        amount="80.00",
        status=PaymentStatus.failed,
    )

    rows = list(
        csv.DictReader(
            io.StringIO(
                web_reports.build_revenue_export_csv(
                    db_session,
                    query=web_reports.RevenueReportQuery(
                        date_from=date(2026, 10, 28),
                        date_to=date(2026, 10, 28),
                    ),
                )
            )
        )
    )
    assert [row["amount"] for row in rows] == ["50.00"]


@pytest.mark.parametrize(
    ("query", "message"),
    [
        (
            web_reports.RevenueReportQuery(date_from=date(2026, 10, 1)),
            "Select both",
        ),
        (
            web_reports.RevenueReportQuery(
                date_from=date(2026, 10, 29), date_to=date(2026, 10, 28)
            ),
            "on or before",
        ),
        (
            web_reports.RevenueReportQuery(
                date_from=date(2025, 1, 1), date_to=date(2026, 10, 28)
            ),
            "366 days",
        ),
    ],
)
def test_revenue_report_rejects_invalid_date_ranges(query, message):
    with pytest.raises(ValueError, match=message):
        web_reports._revenue_report_window(query)
