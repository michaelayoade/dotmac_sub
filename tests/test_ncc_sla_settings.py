"""NCC report SLA settings select category and subcategory deadlines."""

from datetime import UTC, datetime, timedelta

import pytest

from app.services.ncc_sla_contracts import (
    NccSlaConfiguration,
    NccSlaMode,
    NccSlaRule,
    parse_ncc_sla_configuration,
    resolved_within_sla,
    serialize_ncc_sla_configuration,
)
from app.services.web_ncc_sla_settings import _submitted_rule

CREATED = datetime(2026, 12, 1, 10, tzinfo=UTC)


def _result(config: NccSlaConfiguration, *, issue_code: str = "A1") -> str:
    return resolved_within_sla(
        config=config,
        category_code="A",
        issue_code=issue_code,
        status="Resolved",
        created_at=CREATED,
        resolved_at=CREATED + timedelta(hours=30),
        ticket_due_at=CREATED + timedelta(hours=12),
    )


def test_category_custom_hours_apply_to_inheriting_subcategory() -> None:
    config = NccSlaConfiguration(
        {"A": NccSlaRule(NccSlaMode.custom, 48)},
        {"A1": NccSlaRule(NccSlaMode.inherit)},
    )
    assert _result(config) == "Yes"
    assert _result(config, issue_code="A2") == "Yes"
    assert (
        parse_ncc_sla_configuration(serialize_ncc_sla_configuration(config)) == config
    )


def test_subcategory_can_use_ticket_due_date_or_own_hours() -> None:
    category = {"A": NccSlaRule(NccSlaMode.custom, 48)}
    assert (
        _result(NccSlaConfiguration(category, {"A1": NccSlaRule(NccSlaMode.ticket)}))
        == "No"
    )
    assert (
        _result(
            NccSlaConfiguration(category, {"A1": NccSlaRule(NccSlaMode.custom, 36)})
        )
        == "Yes"
    )


def test_default_uses_ticket_due_date_and_unknown_deadline_stays_blank() -> None:
    config = NccSlaConfiguration({}, {})
    assert _result(config) == "No"
    assert (
        resolved_within_sla(
            config=config,
            category_code="A",
            issue_code="A1",
            status="Resolved",
            created_at=CREATED,
            resolved_at=CREATED + timedelta(hours=1),
            ticket_due_at=None,
        )
        == ""
    )


@pytest.mark.parametrize("hours", ["", "0", "8761", "1.5"])
def test_custom_hours_must_be_valid_whole_hours(hours: str) -> None:
    with pytest.raises(ValueError):
        _submitted_rule(
            {"subcategory__A1__mode": "custom", "subcategory__A1__hours": hours},
            prefix="subcategory__A1",
            subcategory=True,
        )


def test_category_cannot_inherit() -> None:
    with pytest.raises(ValueError):
        parse_ncc_sla_configuration(
            {
                "version": 1,
                "categories": {"A": {"mode": "inherit"}},
                "subcategories": {},
            }
        )
