"""Increase Speed belongs to the same FUP writer and evaluator as usage rules."""

from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.orm import Session

from app.models.catalog import CatalogOffer
from app.models.fup import FupAction, FupRule
from app.services.db_session_adapter import db_session_adapter
from app.services.fup import (
    AddFupRuleCommand,
    DeleteFupRuleCommand,
    FupRuleEngineError,
    FupRulePatch,
    FupRuleSpec,
    UpdateFupRuleCommand,
    evaluate_rules,
    fup_policies,
    simulate_fup,
)
from app.services.fup_usage import FupUsageWindow, fup_window_bounds
from tests.fup_helpers import fup_command_context

LAGOS = ZoneInfo("Africa/Lagos")
OPEN = datetime(2026, 6, 22, 21, tzinfo=UTC)  # Monday 22:00 Lagos
CLOSE = OPEN + timedelta(hours=7)
NIGHT = FupRuleSpec(
    name="Overnight",
    consumption_period="daily",
    direction="up_down",
    threshold_amount=0,
    threshold_unit="gb",
    action="increase_speed",
    speed_increase_percent=100,
    time_start=time(22),
    time_end=time(5),
    days_of_week=[0],
)


def _add(db: Session, offer_id: str, spec: FupRuleSpec) -> FupRule:
    command = AddFupRuleCommand(
        context=fup_command_context(offer_id), offer_id=offer_id, spec=spec
    )
    db_session_adapter.release_read_transaction(db)
    return fup_policies.add_rule(db=db, command=command)


def _edit(db: Session, rule_id: str, patch: FupRulePatch) -> FupRule:
    command = UpdateFupRuleCommand(
        context=fup_command_context(rule_id), rule_id=rule_id, patch=patch
    )
    db_session_adapter.release_read_transaction(db)
    return fup_policies.update_rule(db=db, command=command)


def test_overnight_uses_local_start_day_without_metering(
    db_session: Session, catalog_offer: CatalogOffer
) -> None:
    offer_id = str(catalog_offer.id)
    _add(db_session, offer_id, NIGHT)
    for moment in (OPEN, CLOSE - timedelta(seconds=1)):
        [row] = evaluate_rules(
            db=db_session,
            offer_id=offer_id,
            current_usage_gb=0,
            current_time=moment,
            tz=LAGOS,
            usage_by_period={},
        )
        assert row["triggered"]
        assert row["action"] == "increase_speed"
        assert row["speed_increase_percent"] == 100
        assert row["direction"] == "up_down"
        assert row["window_start"] == OPEN.isoformat()
        assert row["window_end"] == CLOSE.isoformat()
        assert row["current_usage_gb"] is None
    for moment in (OPEN - timedelta(seconds=1), CLOSE, OPEN + timedelta(days=1)):
        [row] = evaluate_rules(
            db=db_session,
            offer_id=offer_id,
            current_usage_gb=0,
            current_time=moment,
            tz=LAGOS,
        )
        assert not row["triggered"]
    simulated = simulate_fup(
        db=db_session, offer_id=offer_id, current_time=OPEN.astimezone(LAGOS)
    )
    assert simulated["summary"]["status"] == "boosted"


def test_optional_threshold_requires_its_own_period_and_expires_at_reset(
    db_session: Session,
    catalog_offer: CatalogOffer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.services.control_registry.is_enabled", lambda db, key: True
    )
    offer_id = str(catalog_offer.id)
    _add(db_session, offer_id, replace(NIGHT, threshold_amount=5))
    day = fup_window_bounds("daily", OPEN, LAGOS)
    for amount, source, active in (
        (4, "samples", False),
        (5, "samples", True),
        (6, "no_data", False),
    ):
        measured = FupUsageWindow(
            used_gb=amount, window=day, source=source, is_authoritative=False
        )
        [row] = evaluate_rules(
            db=db_session,
            offer_id=offer_id,
            current_usage_gb=999,
            current_time=OPEN,
            tz=LAGOS,
            usage_by_period={"daily": measured},
        )
        assert row["triggered"] is active
        assert row["window_end"] == day.end.isoformat()


@pytest.mark.parametrize(
    "invalid",
    [
        replace(NIGHT, time_start=None),
        replace(NIGHT, time_end=NIGHT.time_start),
        replace(NIGHT, threshold_amount=-1),
        replace(NIGHT, speed_increase_percent=None),
        replace(NIGHT, speed_increase_percent=0),
        replace(NIGHT, speed_increase_percent=float("nan")),
        replace(NIGHT, speed_increase_percent=1001),
        replace(NIGHT, speed_reduction_percent=50),
        replace(NIGHT, action="reduce_speed", speed_increase_percent=None),
    ],
)
def test_reject_invalid_increase_and_zero_threshold_throttle(
    db_session: Session, catalog_offer: CatalogOffer, invalid: FupRuleSpec
) -> None:
    with pytest.raises(FupRuleEngineError):
        _add(db_session, str(catalog_offer.id), invalid)


def test_edit_revalidates_combined_rule_and_clears_increase(
    db_session: Session, catalog_offer: CatalogOffer
) -> None:
    rule_id = str(_add(db_session, str(catalog_offer.id), NIGHT).id)
    with pytest.raises(FupRuleEngineError):
        _edit(
            db_session,
            rule_id,
            FupRulePatch(updated_fields=frozenset({"time_end"}), time_end=time(22)),
        )
    edited = _edit(
        db_session,
        rule_id,
        FupRulePatch(
            updated_fields=frozenset(
                {"action", "threshold_amount", "speed_reduction_percent"}
            ),
            action="reduce_speed",
            threshold_amount=5,
            speed_reduction_percent=50,
        ),
    )
    assert edited.action == FupAction.reduce_speed
    assert edited.speed_increase_percent is None
    assert edited.speed_reduction_percent == 50


def test_increase_cannot_activate_a_block(
    db_session: Session, catalog_offer: CatalogOffer
) -> None:
    offer_id = str(catalog_offer.id)
    boost = _add(db_session, offer_id, NIGHT)
    with pytest.raises(FupRuleEngineError, match="cannot activate"):
        _add(
            db_session,
            offer_id,
            replace(
                NIGHT,
                name="Stop",
                action="block",
                speed_increase_percent=None,
                threshold_amount=1,
                enabled_by_rule_id=str(boost.id),
            ),
        )


def test_delete_cannot_turn_conditional_increase_into_unconditional_increase(
    db_session: Session, catalog_offer: CatalogOffer
) -> None:
    offer_id = str(catalog_offer.id)
    prior = _add(
        db_session,
        offer_id,
        replace(
            NIGHT,
            name="Warn",
            consumption_period="monthly",
            action="notify",
            speed_increase_percent=None,
            threshold_amount=1,
        ),
    )
    prior_id = str(prior.id)
    _add(db_session, offer_id, replace(NIGHT, enabled_by_rule_id=prior_id))
    db_session_adapter.release_read_transaction(db_session)
    with pytest.raises(FupRuleEngineError, match="dependent speed increases"):
        fup_policies.delete_rule(
            db=db_session,
            command=DeleteFupRuleCommand(
                context=fup_command_context(prior_id), rule_id=prior_id
            ),
        )


def test_partial_edit_enforces_submonthly_gate_on_final_values(
    db_session: Session,
    catalog_offer: CatalogOffer,
) -> None:
    rule_id = str(_add(db_session, str(catalog_offer.id), NIGHT).id)
    with pytest.raises(FupRuleEngineError, match="fup_submonthly_rules"):
        _edit(
            db_session,
            rule_id,
            FupRulePatch(
                updated_fields=frozenset({"threshold_amount"}), threshold_amount=1
            ),
        )
