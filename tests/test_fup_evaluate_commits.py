"""evaluate_fup_rules must commit per subscription so the periodic sweep never
holds one transaction across the whole active-subscriber list — the long-lived
"idle in transaction" on `subscriptions` that pinned a DB pool slot and blocked
autovacuum in prod.

Driven with mocks because the production owner boundary commits each command,
which the rollback-isolated ``db_session`` fixture cannot host.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import ANY, MagicMock, patch
from uuid import uuid4

from tests.fup_helpers import execute_owner_command_for_test


def _fake_sub():
    return MagicMock(id=uuid4(), offer_id=uuid4(), subscriber_id=uuid4())


def _set_query_subscriptions(session, subs):
    query = session.query.return_value
    joined = query.outerjoin.return_value.outerjoin.return_value
    joined.filter.return_value = joined
    joined.all.return_value = subs


def _run_with_subs(subs):
    lock_session = MagicMock()
    lock_session.bind.dialect.name = "sqlite"
    session = MagicMock()
    _set_query_subscriptions(session, subs)
    fup_state_mock = MagicMock()
    fup_state_mock.get_for_update.return_value = None  # no period-boundary reset
    bucket = MagicMock(used_gb=0, period_end=None)
    by_id = {sub.id: sub for sub in subs}

    with (
        patch(
            "app.tasks.usage.SessionLocal",
            side_effect=[lock_session, session],
        ),
        patch("app.services.fup_state.fup_state", fup_state_mock),
        patch(
            "app.services.fup_enforcement._current_quota_bucket",
            return_value=bucket,
        ),
        patch(
            "app.services.fup_enforcement._subscription_for_evaluation",
            side_effect=lambda _db, subscription_id: by_id[subscription_id],
        ),
        patch(
            "app.services.fup_enforcement._sweep_policy",
            return_value=(False, 0.8, False),
        ),
        patch(
            "app.services.fup_enforcement._execute",
            side_effect=execute_owner_command_for_test,
        ),
        patch("app.services.fup.evaluate_rules", return_value=[]),
    ):
        from app.tasks.usage import evaluate_fup_rules

        result = evaluate_fup_rules()
    return session, result


def test_commits_once_per_subscription():
    subs = [_fake_sub(), _fake_sub(), _fake_sub()]
    session, result = _run_with_subs(subs)

    assert result["processed"] == len(subs)
    # The owner executor commits one complete decision per subscription.
    assert session.commit.call_count == len(subs)
    session.close.assert_called_once()
    session.rollback.assert_not_called()


def test_no_subscriptions_is_clean_noop():
    session, result = _run_with_subs([])
    assert result["processed"] == 0
    session.close.assert_called_once()
    session.rollback.assert_not_called()


def test_targeted_run_filters_to_changed_subscription_ids():
    changed_sub = _fake_sub()
    lock_session = MagicMock()
    lock_session.bind.dialect.name = "sqlite"
    session = MagicMock()
    _set_query_subscriptions(session, [changed_sub])
    fup_state_mock = MagicMock()
    fup_state_mock.get_for_update.return_value = None
    bucket = MagicMock(used_gb=0, period_end=None)

    with (
        patch(
            "app.tasks.usage.SessionLocal",
            side_effect=[lock_session, session],
        ),
        patch("app.services.fup_state.fup_state", fup_state_mock),
        patch(
            "app.services.fup_enforcement._current_quota_bucket",
            return_value=bucket,
        ),
        patch(
            "app.services.fup_enforcement._subscription_for_evaluation",
            return_value=changed_sub,
        ),
        patch(
            "app.services.fup_enforcement._sweep_policy",
            return_value=(False, 0.8, False),
        ),
        patch(
            "app.services.fup_enforcement._execute",
            side_effect=execute_owner_command_for_test,
        ),
        patch("app.services.fup.evaluate_rules", return_value=[]),
    ):
        from app.tasks.usage import evaluate_fup_rules

        result = evaluate_fup_rules(
            subscription_ids=[str(changed_sub.id)],
            source="usage_metering",
        )

    assert result["processed"] == 1
    assert result["targeted"] == 1
    joined = session.query.return_value.outerjoin.return_value.outerjoin.return_value
    assert joined.filter.call_count == 2
    assert "subscriptions.id IN" in str(joined.filter.call_args.args[0])


def test_lifts_existing_fup_state_after_cap_reset_even_if_not_active():
    sub = _fake_sub()
    lock_session = MagicMock()
    lock_session.bind.dialect.name = "sqlite"
    session = MagicMock()
    _set_query_subscriptions(session, [sub])
    state = MagicMock(boost_until=None)
    state.cap_resets_at = datetime.now(UTC) - timedelta(minutes=1)
    fup_state_mock = MagicMock()
    fup_state_mock.get_for_update.return_value = state

    with (
        patch(
            "app.tasks.usage.SessionLocal",
            side_effect=[lock_session, session],
        ),
        patch("app.services.fup_state.fup_state", fup_state_mock),
        patch(
            "app.services.fup_enforcement._subscription_for_evaluation",
            return_value=sub,
        ),
        patch(
            "app.services.fup_enforcement._sweep_policy",
            return_value=(False, 0.8, False),
        ),
        patch(
            "app.services.fup_enforcement._execute",
            side_effect=execute_owner_command_for_test,
        ),
        patch("app.services.enforcement.lift_fup_enforcement") as mock_lift,
    ):
        from app.tasks.usage import evaluate_fup_rules

        result = evaluate_fup_rules()

    assert result["processed"] == 1
    assert result["reset"] == 1
    mock_lift.assert_called_once_with(session, str(sub.id), evaluated_at=ANY)
    session.close.assert_called_once()


def test_skips_when_another_fup_run_holds_lock():
    lock_session = MagicMock()
    lock_session.bind.dialect.name = "postgresql"
    lock_session.execute.return_value.scalar.return_value = False

    with patch("app.tasks.usage.SessionLocal", return_value=lock_session):
        from app.tasks.usage import evaluate_fup_rules

        result = evaluate_fup_rules()

    assert result["skipped_locked"] == 1
    assert result["processed"] == 0
    lock_session.commit.assert_called_once()
    lock_session.close.assert_called_once()
