"""Real migrated-PostgreSQL acceptance for the canonical bounded financial page."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from app.models.catalog import Subscription
from app.models.subscriber import Subscriber
from tests import test_customer_financial_ledger as scenarios
from tests import test_customer_financial_page as pages


@pytest.mark.parametrize(
    "scenario",
    [
        scenarios.test_canonical_ledger_ignores_archived_mirror_and_uses_native_documents,
        scenarios.test_settlement_net_is_customer_value_not_gross_provider_charge,
        scenarios.test_settlement_customer_value_applies_refund_once,
        scenarios.test_legacy_payment_without_settlement_keeps_gross_fallback,
        scenarios.test_canonical_ledger_includes_native_real_adjustments_only,
        scenarios.test_reviewed_opening_position_replaces_older_native_projections,
        scenarios.test_reviewed_opening_position_keeps_late_recorded_backdated_money,
        pages.test_mixed_currency_pages_keep_full_totals_and_per_currency_running_balances,
        pages.test_large_history_pages_have_two_scalar_queries_and_bounded_rows,
    ],
)
def test_financial_page_migrated_2(
    scenario: Callable[[Session, Subscriber], None],
    db_session: Session,
    subscriber: Subscriber,
) -> None:
    assert db_session.get_bind().dialect.name == "postgresql"
    scenario(db_session, subscriber)


@pytest.mark.parametrize(
    "scenario",
    [
        scenarios.test_paid_prepaid_invoice_consumes_payment_from_canonical_position,
        scenarios.test_invoice_backed_prepaid_renewal_has_one_customer_position_debit,
        scenarios.test_malformed_paid_prepaid_invoice_is_quarantined_not_projected,
        scenarios.test_paid_prepaid_invoice_without_settlement_is_quarantined_not_debited,
    ],
)
def test_financial_page_migrated_3(
    scenario: Callable[[Session, Subscriber, Subscription], None],
    db_session: Session,
    subscriber: Subscriber,
    subscription: Subscription,
) -> None:
    assert db_session.get_bind().dialect.name == "postgresql"
    # Match the deployed active-subscription invariant before old unit
    # scenarios activate it; do not weaken migration-owned constraints.
    subscription.start_at = datetime(2026, 3, 1, tzinfo=UTC)
    subscription.next_billing_at = subscription.start_at + timedelta(days=30)
    db_session.flush()
    scenario(db_session, subscriber, subscription)
