from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.catalog import (
    CatalogOffer,
    NasVendor,
    SpeedScheduleState,
    Subscription,
    SubscriptionStatus,
)
from app.services import enforcement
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


def test_due_when_window_changes_or_policy_removed() -> None:
    plan = offer()
    start = datetime(2026, 1, 1, 21, tzinfo=UTC)
    close = datetime(2026, 1, 2, 4, tzinfo=UTC)
    sub = uuid4()
    db = Mock(spec=Session)
    db.scalars.return_value = [plan]
    db.execute.return_value = [(sub, plan.id, worker._fingerprint(plan, start), None)]
    assert worker.pending_subscriptions(db, now=start) == ()
    assert worker.pending_subscriptions(db, now=close) == (sub,)
    db.scalars.return_value = []
    assert worker.pending_subscriptions(db, now=start) == (sub,)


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


@pytest.mark.parametrize("mode", ["reject", "captive", "active"])
def test_live_change_requires_matching_projection(mode: str) -> None:
    sub = Subscription(
        id=uuid4(),
        status=SubscriptionStatus.active,
        login="line",
        access_state="active",
    )
    db = Mock(spec=Session)
    rate = EffectiveRate(None, "20M/20M", RateLayer.plan, "offer")
    result = {
        "projection_complete": True,
        "projection_plan": {
            "line": {
                "mode": mode,
                "rate": "20M/20M",
                "subscription_id": str(sub.id),
                "test_access": False,
            }
        },
    }
    with (
        patch.object(
            worker.access_rate_profile, "resolve_effective_rate", return_value=rate
        ),
        patch.object(worker.radius_population, "populate", return_value=result),
        patch.object(
            enforcement, "apply_projected_session_rate", return_value=True
        ) as live,
    ):
        error = worker._project(db, sub, datetime.now(UTC))
        if mode == "active":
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
