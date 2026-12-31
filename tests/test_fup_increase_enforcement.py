"""End-to-end rule decisions, participant transitions and effective access rates."""

from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from unittest.mock import Mock
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.orm import Session

from app.models.catalog import (
    AccessCredential,
    CatalogOffer,
    RadiusProfile,
    Subscription,
    SubscriptionStatus,
)
from app.models.fup import FupDirection
from app.models.fup_state import FupActionStatus, FupState
from app.services import fup_usage, usage_summary
from app.services.access_rate_profile import RateContext, RateLayer, derive
from app.services.db_session_adapter import db_session_adapter
from app.services.events.handlers import enforcement
from app.services.events.types import Event, EventType
from app.services.fup import (
    AddFupRuleCommand,
    DeleteFupRuleCommand,
    FupRuleSpec,
    fup_policies,
)
from app.services.fup_enforcement import (
    EvaluateFupSubscriptionCommand,
    FupSubscriptionOutcome,
    evaluate_fup_subscription,
)
from app.services.fup_state import fup_state
from tests.fup_helpers import fup_command_context

OPEN = datetime(2026, 6, 22, 21, tzinfo=UTC)
END = OPEN + timedelta(hours=7)


def _run(db: Session, sub_id: UUID, now: datetime) -> FupSubscriptionOutcome:
    cmd = EvaluateFupSubscriptionCommand(
        context=fup_command_context(str(sub_id)),
        subscription_id=sub_id,
        evaluated_at=now,
        warning_enabled=True,
        warning_ratio=0.8,
        throttle_profile_configured=False,
    )
    db_session_adapter.release_read_transaction(db)
    return evaluate_fup_subscription(db=db, command=cmd)


def test_existing_sweep_increases_once_and_restores_without_usage(
    db_session: Session,
    active_subscription: Subscription,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        usage_summary, "_subscriber_tz", lambda *_: ZoneInfo("Africa/Lagos")
    )
    usage = Mock(side_effect=AssertionError("time-only rules must not query traffic"))
    monkeypatch.setattr(fup_usage, "get_fup_usage_gb", usage)
    sub = active_subscription
    sub_id, offer_id = sub.id, str(sub.offer_id)
    spec = FupRuleSpec(
        name="Night",
        consumption_period="daily",
        direction="up_down",
        threshold_amount=0,
        threshold_unit="gb",
        action="increase_speed",
        speed_increase_percent=50,
        time_start=time(22),
        time_end=time(5),
    )
    for rule in (
        spec,
        replace(spec, name="Second", sort_order=2, speed_increase_percent=100),
    ):
        db_session_adapter.release_read_transaction(db_session)
        fup_policies.add_rule(
            db=db_session,
            command=AddFupRuleCommand(
                context=fup_command_context(offer_id), offer_id=offer_id, spec=rule
            ),
        )
    assert _run(db_session, sub_id, OPEN).enforced == 1
    state = fup_state.get(db_session, sub_id)
    assert state and state.boost_percent == 100
    assert state.action_status == FupActionStatus.none
    assert _run(db_session, sub_id, OPEN + timedelta(hours=4)).enforced == 0
    # Removing the winning rule mid-window promotes the remaining one.
    assert state.boost_rule_id
    delete = DeleteFupRuleCommand(
        context=fup_command_context(offer_id), rule_id=str(state.boost_rule_id)
    )
    db_session_adapter.release_read_transaction(db_session)
    fup_policies.delete_rule(db=db_session, command=delete)
    assert _run(db_session, sub_id, OPEN + timedelta(hours=5)).enforced == 1
    state = fup_state.get(db_session, sub_id)
    assert state and state.boost_percent == 50
    assert _run(db_session, sub_id, END).enforced == 1
    state = fup_state.get(db_session, sub_id)
    assert state and state.boost_percent is None and state.boost_until is None
    assert _run(db_session, sub_id, END + timedelta(minutes=1)).enforced == 0
    usage.assert_not_called()


@pytest.mark.parametrize(
    ("direction", "expected"),
    [
        (FupDirection.up_down, "20M/40M"),
        (FupDirection.up, "20M/20M"),
        (FupDirection.down, "10M/40M"),
    ],
)
def test_rate_is_based_on_original_plan_and_restrictions_win(
    direction: FupDirection, expected: str
) -> None:
    offer = CatalogOffer(id=uuid4(), speed_download_mbps=20, speed_upload_mbps=10)
    sub = Subscription(
        id=uuid4(), offer_id=offer.id, offer=offer, status=SubscriptionStatus.active
    )
    state = FupState(
        id=uuid4(),
        subscription_id=sub.id,
        offer_id=offer.id,
        action_status=FupActionStatus.notified,
        boost_rule_id=uuid4(),
        boost_percent=100,
        boost_direction=direction,
        boost_until=END,
    )
    ctx = RateContext(fup_by_subscription={sub.id: state}, as_of=OPEN)
    for _ in range(2):
        assert derive(ctx, sub, None).rate_limit == expected
    assert derive(ctx, sub, None, include_enforcement=False).rate_limit == "10M/20M"
    assert derive(replace(ctx, as_of=END), sub, None).layer == RateLayer.plan
    profile = RadiusProfile(id=uuid4(), mikrotik_rate_limit="1M/1M")
    ctx.profiles[profile.id] = profile
    ctx.collections_profile_id = profile.id
    credential = AccessCredential(id=uuid4(), radius_profile_id=profile.id)
    assert derive(ctx, sub, credential).layer == RateLayer.collections_throttle
    state.action_status = FupActionStatus.throttled
    state.throttle_profile_id = profile.id
    assert derive(ctx, sub, None).rate_limit == "1M/1M"
    state.throttle_profile_id = None
    state.action_status = FupActionStatus.blocked
    assert derive(ctx, sub, None).layer == RateLayer.plan
    state.action_status = FupActionStatus.none
    sub.status = SubscriptionStatus.suspended
    assert derive(ctx, sub, None).layer == RateLayer.plan


def test_boost_transition_reuses_subscription_speed_delivery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = Mock(spec=Session)
    sub = Subscription(id=uuid4(), status=SubscriptionStatus.active)
    db.get.return_value = sub
    handler = enforcement.EnforcementHandler()
    refresh = Mock()
    monkeypatch.setattr(handler, "_handle_subscription_speed_change", refresh)
    event = Event(
        event_type=EventType.fup_runtime_state_changed,
        subscription_id=sub.id,
        payload={"transition": "boost_changed"},
    )
    handler.handle(db, event)
    refresh.assert_called_once_with(db, event)
    sub.status = SubscriptionStatus.suspended
    handler.handle(db, event)
    sub.status = SubscriptionStatus.active
    handler.handle(db, replace(event, payload={"transition": "action_applied"}))
    refresh.assert_called_once()
