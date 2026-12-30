from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.catalog import (
    CatalogOffer,
    NasVendor,
    SpeedScheduleState,
    Subscription,
    SubscriptionStatus,
)
from app.models.subscriber import Subscriber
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
    assert (
        worker.pending_subscriptions(
            db, sweep=worker.plan_sweep(db, now=datetime.now(UTC))
        )
        == ()
    )
    db.scalars.assert_called_once()
    db.execute.assert_not_called()


def test_due_lines_across_pages_retries_and_window_changes(
    db_session: Session, catalog_offer: CatalogOffer, subscriber: Subscriber
) -> None:
    """Use the shared schema and UUID bindings in both database lanes."""
    plan = offer()
    plan.name = f"Boost {plan.id}"
    plan.service_type = catalog_offer.service_type
    plan.access_type = catalog_offer.access_type
    plan.price_basis = catalog_offer.price_basis
    db_session.add(plan)
    db_session.flush()
    start = datetime(2026, 1, 1, 21, tzinfo=UTC)
    close = datetime(2026, 1, 2, 4, tzinfo=UTC)
    current = worker._fingerprint(plan, start)
    lines = sorted(uuid4() for _ in range(7))
    db_session.add_all(
        Subscription(
            id=line,
            subscriber_id=subscriber.id,
            offer_id=catalog_offer.id if i in (3, 4) else plan.id,
            status=SubscriptionStatus.pending if i == 5 else SubscriptionStatus.active,
            login=None if i == 6 else f"schedule-{line}",
        )
        for i, line in enumerate(lines)
    )
    db_session.flush()
    db_session.add_all(
        SpeedScheduleState(
            subscription_id=lines[i],
            fingerprint=current,
            error="retry" if i == 2 else None,
        )
        for i in (0, 2, 3)
    )
    db_session.flush()

    def due(
        now: datetime, *, removed: bool = False, after: UUID | None = None
    ) -> tuple[UUID, ...]:
        expected = {} if removed else {plan.id: worker._fingerprint(plan, now)}
        return worker._due_page(db_session, expected=expected, after=after, now=now)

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
            worker,
            "_project",
            side_effect=["coa_unconfirmed", "coa_unconfirmed", None, None],
        ) as apply,
    ):
        assert (
            worker.reconcile_speed_schedule(db, subscription_id=sub.id, projected=None)
            == worker.Outcome.retry
        )
        assert state.error == "coa_unconfirmed"
        assert state.failures == 1 and state.retry_at is not None
        assert (state.retry_at - state.updated_at).total_seconds() == 60
        assert (
            worker.reconcile_speed_schedule(db, subscription_id=sub.id, projected=None)
            == worker.Outcome.unchanged
        )
        state.retry_at = state.updated_at
        assert (
            worker.reconcile_speed_schedule(db, subscription_id=sub.id, projected=None)
            == worker.Outcome.retry
        )
        assert (state.retry_at - state.updated_at).total_seconds() == 120
        state.retry_at = state.updated_at
        assert (
            worker.reconcile_speed_schedule(db, subscription_id=sub.id, projected=None)
            == worker.Outcome.applied
        )
        assert state.error is None
        assert state.failures == 0 and state.retry_at is None
        assert (
            worker.reconcile_speed_schedule(db, subscription_id=sub.id, projected=None)
            == worker.Outcome.unchanged
        )
        plan.speed_schedule = None
        sub.offer_id = plan.id = uuid4()
        assert (
            worker.reconcile_speed_schedule(db, subscription_id=sub.id, projected=None)
            == worker.Outcome.applied
        )
        db.delete.assert_called_once_with(state)
        assert apply.call_count == 4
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
            enforcement, "apply_projected_session_rate", return_value=True
        ) as live,
    ):
        error = worker._project(
            db, sub, datetime.now(UTC), None if mismatch == "missing" else result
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


def test_page_projects_one_bounded_group() -> None:
    db = Mock(spec=Session)
    ids = tuple(uuid4() for _ in range(worker.PAGE_SIZE))
    users = frozenset(str(key) for key in ids)
    db.scalars.return_value = users
    with (
        patch.object(
            worker,
            "execute_owner_command",
            side_effect=lambda *a, **kw: kw["operation"](),
        ),
        patch.object(
            radius_population, "project_login_rates", return_value=()
        ) as project,
    ):
        assert worker.project_page(db=db, ids=ids) == ()
        project.assert_called_once_with(
            db=db, command=radius_population.ProjectLoginRates(usernames=users)
        )
        with pytest.raises(ValueError):
            worker.project_page(db=db, ids=ids + (uuid4(),))
        with pytest.raises(ValueError):
            worker.project_page(db=db, ids=())


def test_policy_snapshot_is_reused_across_pages() -> None:
    db = Mock(spec=Session)
    plan = offer()
    first, second = uuid4(), uuid4()
    db.scalars.side_effect = [[plan], [first], [second]]
    with patch.object(worker, "_fingerprint", wraps=worker._fingerprint) as fingerprint:
        sweep = worker.plan_sweep(db, now=datetime.now(UTC))
        assert worker.pending_subscriptions(db, sweep=sweep) == (first,)
        assert worker.pending_subscriptions(db, sweep=sweep, after=first) == (second,)
        fingerprint.assert_called_once()
