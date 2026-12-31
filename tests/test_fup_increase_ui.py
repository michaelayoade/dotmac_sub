"""Existing FUP form, action selector, impact preview and owner commands."""

from datetime import time

import pytest
from sqlalchemy.orm import Session
from starlette.datastructures import FormData
from starlette.requests import Request

from app.models.catalog import CatalogOffer
from app.models.domain_settings import DomainSetting, SettingDomain
from app.models.fup import FupAction, FupDirection
from app.models.subscription_engine import SettingValueType
from app.services import scheduler_config, web_fup
from app.services.fup import FupRuleEngineError, fup_policies
from app.web.admin.catalog import templates
from tests.fup_helpers import fup_command_context


def _form(**overrides: str) -> FormData:
    return FormData(
        {
            "name": "Night boost",
            "action": "increase_speed",
            "speed_increase_percent": "100",
            "consumption_period": "daily",
            "threshold_amount": "",
            "direction": "up_down",
            "time_start": "22:00",
            "time_end": "05:00",
            "days_of_week": "4",
            "is_active": "on",
            **overrides,
        }
    )


def test_time_only_boost_round_trips_through_existing_form(
    db_session: Session, catalog_offer: CatalogOffer
) -> None:
    offer_id = str(catalog_offer.id)
    web_fup.handle_add_rule(
        db=db_session,
        offer_id=offer_id,
        form=_form(),
        context=fup_command_context(offer_id),
    )
    policy = fup_policies.get_by_offer(db_session, offer_id)
    assert policy is not None
    [rule] = policy.rules
    assert rule.action is FupAction.increase_speed
    assert rule.threshold_amount == 0
    assert rule.speed_increase_percent == 100
    assert rule.speed_reduction_percent is None
    assert rule.days_of_week == [4]
    assert (rule.time_start, rule.time_end) == (time(22), time(5))

    request = Request({"type": "http", "method": "GET", "path": "/", "headers": []})
    context = web_fup.fup_context(request=request, db=db_session, offer_id=offer_id)
    html = templates.env.get_template("admin/catalog/_fup_sections.html").render(
        request=request, **context
    )
    assert html.count('value="increase_speed"') == 2
    assert html.count("FUP checks are scheduled every 60 seconds.") == 2
    assert html.count('x-show="shortWindow"') == 2
    assert html.count('x-init="windowStart = $el.valueAsNumber"') == 2
    assert html.count('@input="windowEnd = $el.valueAsNumber"') == 2
    assert 'value="increase_speed" selected>Increase Speed' in html
    assert 'name="speed_increase_percent"' in html
    assert "if (!this.directionChosen)" in html
    assert "action === 'increase_speed' ? 'up_down'" in html
    assert "Time only" in html and "Speed Increase %" in html
    assert 'value="reduce_speed"' in html and "Speed Reduction %" in html
    assert 'value="' + str(rule.id) + '"' not in html

    rule_id = str(rule.id)
    web_fup.handle_update_rule(
        db=db_session,
        rule_id=rule_id,
        form=_form(
            direction="down",
            speed_increase_percent="25",
            threshold_amount="2",
            consumption_period="monthly",
        ),
        context=fup_command_context(offer_id),
    )
    db_session.refresh(rule)
    assert rule.direction is FupDirection.down
    assert rule.speed_increase_percent == 25
    assert rule.threshold_amount == 2
    web_fup.handle_update_rule(
        db=db_session,
        rule_id=rule_id,
        form=_form(),
        context=fup_command_context(offer_id),
    )
    db_session.refresh(rule)
    assert rule.threshold_amount == 0

    web_fup.handle_update_rule(
        db=db_session,
        rule_id=rule_id,
        form=_form(
            action="reduce_speed",
            consumption_period="monthly",
            threshold_amount="50",
            speed_reduction_percent="25",
        ),
        context=fup_command_context(offer_id),
    )
    db_session.refresh(rule)
    assert rule.action is FupAction.reduce_speed
    assert rule.speed_reduction_percent == 25
    assert rule.speed_increase_percent is None


def test_daily_boost_with_usage_still_requires_opt_in(
    db_session: Session,
    catalog_offer: CatalogOffer,
) -> None:
    offer_id = str(catalog_offer.id)
    with pytest.raises(FupRuleEngineError):
        web_fup.handle_add_rule(
            db=db_session,
            offer_id=offer_id,
            form=_form(threshold_amount="5"),
            context=fup_command_context(offer_id),
        )


@pytest.mark.parametrize("percentage", ["", "NaN", "0", "-1", "1001"])
def test_invalid_increase_does_not_save(
    db_session: Session, catalog_offer: CatalogOffer, percentage: str
) -> None:
    offer_id = str(catalog_offer.id)
    with pytest.raises(FupRuleEngineError):
        web_fup.handle_add_rule(
            db=db_session,
            offer_id=offer_id,
            form=_form(speed_increase_percent=percentage),
            context=fup_command_context(offer_id),
        )
    assert fup_policies.get_by_offer(db_session, offer_id) is None


def test_time_only_impact_has_no_usage_requirement(
    db_session: Session, catalog_offer: CatalogOffer
) -> None:
    result = web_fup.preview_rule_impact(
        db=db_session,
        offer_id=str(catalog_offer.id),
        action="increase_speed",
        threshold_amount="",
        consumption_period="daily",
    )
    assert result["time_only"] is True
    assert result["total_active_on_offer"] == 0
    assert "sample" not in result


def test_fup_form_uses_configured_sweep_interval(
    db_session: Session, catalog_offer: CatalogOffer
) -> None:
    db_session.add(
        DomainSetting(
            domain=SettingDomain.usage,
            key="fup_evaluation_interval_seconds",
            value_type=SettingValueType.integer,
            value_text="300",
            is_active=True,
        )
    )
    db_session.commit()
    request = Request({"type": "http", "method": "GET", "path": "/", "headers": []})
    context = web_fup.fup_context(
        request=request, db=db_session, offer_id=str(catalog_offer.id)
    )
    html = templates.env.get_template("admin/catalog/_fup_sections.html").render(
        request=request, **context
    )
    assert "FUP checks are scheduled every 300 seconds." in html
    assert "duration <= 300 * 1000" in html
    assert "(this.windowEnd - this.windowStart + day) % day" in html
    assert "The worker may miss it entirely." in html


def test_fup_form_and_scheduler_share_the_minimum_interval(
    db_session: Session,
    catalog_offer: CatalogOffer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(scheduler_config, "resolve_integer", lambda db, domain, key: 15)
    request = Request({"type": "http", "method": "GET", "path": "/", "headers": []})
    context = web_fup.fup_context(
        request=request, db=db_session, offer_id=str(catalog_offer.id)
    )
    assert context["fup_evaluation_interval_seconds"] == 60
