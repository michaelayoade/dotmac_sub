"""Account-scoped customer ledger page and mixed-currency parity."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import event
from sqlalchemy.orm import Session

from app.models.billing import (
    LedgerEntry,
    LedgerEntryType,
    LedgerSource,
    Payment,
    PaymentStatus,
)
from app.models.subscriber import Subscriber
from tests.customer_financial_page_helpers import assert_customer_financial_page_parity


def test_mixed_currency_pages_keep_full_totals_and_per_currency_running_balances(
    db_session: Session,
    subscriber: Subscriber,
) -> None:
    now = datetime(2026, 12, 16, tzinfo=UTC)
    db_session.add_all(
        [
            Payment(
                account_id=subscriber.id,
                amount=Decimal("12.50"),
                currency="NGN",
                status=PaymentStatus.succeeded,
                paid_at=now,
                created_at=now,
            ),
            Payment(
                account_id=subscriber.id,
                amount=Decimal("7.25"),
                currency="USD",
                status=PaymentStatus.succeeded,
                paid_at=now,
                created_at=now,
            ),
        ]
    )
    db_session.add_all(
        LedgerEntry(
            account_id=subscriber.id,
            entry_type=LedgerEntryType.debit,
            source=LedgerSource.adjustment,
            amount=Decimal("1.25"),
            currency=currency,
            effective_date=now,
            created_at=now,
            affects_customer_position=True,
        )
        for currency in ("NGN", "USD")
    )
    db_session.flush()
    assert_customer_financial_page_parity(db_session, account_id=subscriber.id)


def test_large_history_pages_have_two_scalar_queries_and_bounded_rows(
    db_session: Session,
    subscriber: Subscriber,
) -> None:
    from app.services import customer_financial_event_page as owner

    now = datetime(2026, 12, 16, tzinfo=UTC)
    db_session.add_all(
        LedgerEntry(
            account_id=subscriber.id,
            entry_type=LedgerEntryType.credit,
            source=LedgerSource.adjustment,
            amount=Decimal("1.00"),
            currency="NGN",
            effective_date=now + timedelta(seconds=index),
            created_at=now + timedelta(seconds=index),
            affects_customer_position=True,
        )
        for index in range(45)
    )
    db_session.flush()
    statements: list[str] = []

    def record_sql(
        connection: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        statements.append(statement)

    connection = db_session.connection()
    event.listen(connection, "before_cursor_execute", record_sql)
    try:
        result = owner.page(
            db=db_session,
            query=owner.CustomerFinancialPageQuery(
                account_id=subscriber.id,
                list_query=owner.CUSTOMER_EVENT_LIST.build_query(
                    search=None, filters={}, page=2
                ),
            ),
        )
    finally:
        event.remove(connection, "before_cursor_execute", record_sql)
    assert len(result.rows) == 10
    assert result.page_meta.total_items == 45
    assert result.totals[0].credits == Decimal("45.00")
    assert result.rows[0].running_balance == Decimal("35.00")
    assert len(statements) == 2
    assert "LIMIT" not in statements[0] and "LIMIT" in statements[1]
    assert_customer_financial_page_parity(db_session, account_id=subscriber.id)
