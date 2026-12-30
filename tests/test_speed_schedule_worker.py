from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models.catalog import (
    CatalogOffer,
    NasVendor,
    SpeedScheduleState,
    Subscription,
    SubscriptionStatus,
)
from app.services import enforcement, radius_population
from app.services import speed_schedule_worker as worker
from app.services.access_rate_profile import EffectiveRate, RateLayer


def offer() -> CatalogOffer:
    return CatalogOffer(
        id=uuid4(),
        updated_at=datetime(2026, 1, 1, tzinfo=UTC),
        speed_schedule=dict(
            name="Night",
            method="multiply",
            download=2,
            upload=2,
            start="22:00",
            end="05:00",
            timezone="Africa/Lagos",
            days=list(range(7)),
        ),
    )


def test_no_policy_or_cleanup_skips_subscription_query() -> None:
    db = Mock(spec=Session)
    db.scalars.return_value = []
    db.scalar.return_value = None
    assert worker.pending_subscriptions(db, now=datetime.now(UTC)) == ()
    db.scalars.assert_called_once()
    db.execute.assert_not_called()


def test_due_lines_across_pages_retries_and_window_changes() -> None:
    """Fast SQL selection unit test only, independent of the deployed schema."""
    plan = offer()
    start = datetime(2026, 1, 1, 21, tzinfo=UTC)
    close = datetime(2026, 1, 2, 4, tzinfo=UTC)
    current = worker._fingerprint(plan, start)
    lines = sorted(uuid4() for _ in range(7))
    other = uuid4()
    with Session(create_engine("sqlite://")) as db:
        connection = db.connection()
        connection.exec_driver_sql(
            "CREATE TABLE subscriptions (id TEXT, offer_id TEXT, status TEXT, login TEXT)"
        )
        connection.exec_driver_sql(
            "CREATE TABLE speed_schedule_states (subscription_id TEXT, fingerprint TEXT, error TEXT)"
        )
        connection.exec_driver_sql(
            "INSERT INTO subscriptions VALUES (?, ?, ?, ?)",
            [
                (
                    line.hex,
                    (other if i in (3, 4) else plan.id).hex,
                    "inactive" if i == 5 else "active",
                    None if i == 6 else "user",
                )
                for i, line in enumerate(lines)
            ],
        )
        connection.exec_driver_sql(
            "INSERT INTO speed_schedule_states VALUES (?, ?, ?)",
            [(lines[i].hex, current, "retry" if i == 2 else None) for i in (0, 2, 3)],
        )

        def due(
            now: datetime, *, removed: bool = False, after: UUID | None = None
        ) -> tuple[UUID, ...]:
            expected = {} if removed else {plan.id: worker._fingerprint(plan, now)}
            return worker._due_page(db, expected=expected, after=after)

        assert due(start) == tuple(lines[1:4])
        assert due(close) == tuple(lines[:4])
        assert due(start, removed=True) == (lines[0], lines[2], lines[3])
        with patch.object(worker, "PAGE_SIZE", 2):
            first = due(start)
            assert first == tuple(lines[1:3])
            assert due(start, after=first[-1]) == (lines[3],)


def test_retry_and_cleanup_on_offer_move() -> None:
    plan = offer()
    sub = Subscription(
        id=uuid4(),
        offer_id=plan.id,
        status=SubscriptionStatus.active,
        login="line",
        access_state="active",
    )
    db = Mock(spec=Session)
    state = SpeedScheduleState(subscription_id=sub.id)
    db.get.side_effect = lambda model, key, **kw: {
        Subscription: sub,
        CatalogOffer: plan,
        SpeedScheduleState: state,
    }[model]
    with (
        patch.object(worker, "emit_event") as emit,
        patch.object(
            worker,
            "execute_owner_command",
            side_effect=lambda *a, **kw: kw["operation"](),
        ),
        patch.object(
            worker, "_project", side_effect=["coa_unconfirmed", None, None]
        ) as apply,
    ):
        assert (
            worker.reconcile_speed_schedule(db, subscription_id=sub.id)
            == worker.Outcome.retry
        )
        assert state.error == "coa_unconfirmed"
        assert (
            worker.reconcile_speed_schedule(db, subscription_id=sub.id)
            == worker.Outcome.applied
        )
        assert state.error is None
        assert (
            worker.reconcile_speed_schedule(db, subscription_id=sub.id)
            == worker.Outcome.unchanged
        )
        plan.speed_schedule = None
        sub.offer_id = plan.id = uuid4()
        assert (
            worker.reconcile_speed_schedule(db, subscription_id=sub.id)
            == worker.Outcome.applied
        )
        db.delete.assert_called_once_with(state)
        assert apply.call_count == 3
        assert emit.call_count == 3


@pytest.mark.parametrize("mismatch", ["login", "subscription", "rate", "missing", None])
def test_live_change_requires_matching_projection(mismatch: str | None) -> None:
    sub = Subscription(
        id=uuid4(),
        status=SubscriptionStatus.active,
        login="line",
        access_state="active",
    )
    db = Mock(spec=Session)
    rate = EffectiveRate(None, "20M/20M", RateLayer.plan, "offer")
    result = radius_population.ProjectedActiveRate(
        username="other" if mismatch == "login" else "line",
        subscription_id=uuid4() if mismatch == "subscription" else sub.id,
        rate_limit="10M/10M" if mismatch == "rate" else "20M/20M",
    )
    with (
        patch.object(
            worker.access_rate_profile, "resolve_effective_rate", return_value=rate
        ),
        patch.object(
            radius_population,
            "project_login_rate",
            return_value=None if mismatch == "missing" else result,
        ) as project,
        patch.object(
            enforcement, "apply_projected_session_rate", return_value=True
        ) as live,
    ):
        error = worker._project(db, sub, datetime.now(UTC))
        project.assert_called_once_with(
            db=db, command=radius_population.ProjectLoginRate(username="line")
        )
        if mismatch is None:
            assert error is None
            live.assert_called_once_with(db, username="line", rate_limit="20M/20M")
        else:
            assert error == "projection_mismatch"
            live.assert_not_called()


def test_unconfirmed_coa_never_disconnects() -> None:
    session = {"nas_ip": "192.0.2.5", "session_id": "acct", "framed_ip": None}
    nas = SimpleNamespace(id=uuid4(), vendor=NasVendor.mikrotik)
    with (
        patch.object(
            enforcement, "_open_radacct_sessions_for_username", return_value=[session]
        ),
        patch.object(enforcement, "_nas_device_by_ip", return_value=nas),
        patch.object(
            enforcement, "_attempt_coa_update", return_value=(False, "timeout")
        ) as send,
        patch.object(enforcement, "_record_coa_evidence"),
        patch.object(enforcement, "_send_coa_disconnect") as disconnect,
    ):
        assert not enforcement.apply_projected_session_rate(
            Mock(spec=Session), username="line", rate_limit="20M/20M"
        )
        assert send.call_args.kwargs["rate_only"]
        disconnect.assert_not_called()
