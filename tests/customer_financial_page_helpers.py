"""Compare bounded customer pages with the canonical complete event reader."""

from decimal import Decimal
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.billing import LedgerEntryType
from app.services import customer_financial_event_page as owner
from app.services import customer_financial_ledger as canonical
from app.services.display_format import currency_code


def assert_customer_financial_page_parity(db: Session, *, account_id: UUID) -> None:
    events = canonical.list_customer_financial_events(db, account_id, currency=None)
    balances: dict[str, Decimal] = {}
    expected: list[tuple[str, LedgerEntryType, Decimal, str, str, Decimal]] = []
    credits: dict[str, Decimal] = {}
    debits: dict[str, Decimal] = {}
    for event in events:
        code = currency_code(event.currency)
        balances[code] = balances.get(code, Decimal("0")) + event.signed_amount
        amounts = credits if event.entry_type is LedgerEntryType.credit else debits
        amounts[code] = amounts.get(code, Decimal("0")) + event.amount
        expected.append(
            (event.id, event.entry_type, event.amount, code, event.memo, balances[code])
        )
    expected.reverse()
    for page in (1, 2, 999):
        result = owner.page(
            db=db,
            query=owner.CustomerFinancialPageQuery(
                account_id=account_id,
                list_query=owner.CUSTOMER_EVENT_LIST.build_query(
                    search=None, filters={}, page=page
                ),
            ),
        )
        start = result.list_query.offset
        actual = [
            (
                row.id,
                row.entry_type,
                row.amount,
                row.currency,
                row.memo,
                row.running_balance,
            )
            for row in result.rows
        ]
        assert actual == expected[start : start + result.list_query.per_page]
        assert result.page_meta.total_items == len(events)
        assert {
            item.currency: item.credits for item in result.totals if item.credit_count
        } == credits
        assert {
            item.currency: item.debits for item in result.totals if item.debit_count
        } == debits
