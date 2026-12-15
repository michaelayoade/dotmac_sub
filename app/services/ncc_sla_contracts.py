"""Typed NCC resolution-SLA rules shared by settings writes and reports."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum


class NccSlaMode(StrEnum):
    inherit = "inherit"
    ticket = "ticket"
    custom = "custom"


@dataclass(frozen=True, slots=True)
class NccSlaRule:
    mode: NccSlaMode
    hours: int | None = None


@dataclass(frozen=True, slots=True)
class NccSlaConfiguration:
    categories: dict[str, NccSlaRule]
    subcategories: dict[str, NccSlaRule]


def _rule(value: object, *, subcategory: bool) -> NccSlaRule:
    if not isinstance(value, dict) or set(value) - {"mode", "hours"}:
        raise ValueError("Each NCC SLA rule needs a mode and optional hours.")
    mode_value = value.get("mode")
    if not isinstance(mode_value, str):
        raise ValueError("Choose a valid NCC SLA mode.")
    try:
        mode = NccSlaMode(mode_value)
    except ValueError as exc:
        raise ValueError("Choose a valid NCC SLA mode.") from exc
    if mode is NccSlaMode.inherit and not subcategory:
        raise ValueError("A category cannot inherit an SLA rule.")
    hours = value.get("hours")
    if mode is NccSlaMode.custom:
        if type(hours) is not int or not 1 <= hours <= 8760:
            raise ValueError("Custom NCC SLA hours must be between 1 and 8760.")
    elif hours is not None:
        raise ValueError("Only a custom NCC SLA rule may contain hours.")
    return NccSlaRule(mode=mode, hours=hours)


def parse_ncc_sla_configuration(value: object) -> NccSlaConfiguration:
    if not isinstance(value, dict) or set(value) - {
        "version",
        "categories",
        "subcategories",
    }:
        raise ValueError("NCC SLA settings must be an object with known fields.")
    if value.get("version", 1) != 1:
        raise ValueError("Unsupported NCC SLA settings version.")
    categories = value.get("categories", {})
    subcategories = value.get("subcategories", {})
    if not isinstance(categories, dict) or not isinstance(subcategories, dict):
        raise ValueError("NCC SLA categories and subcategories must be objects.")
    if len(categories) > 100 or len(subcategories) > 1000:
        raise ValueError("Too many NCC SLA rules were submitted.")
    if any(not re.fullmatch(r"[A-Z]{1,4}", key) for key in categories):
        raise ValueError("An NCC category code is invalid.")
    if any(not re.fullmatch(r"[A-Z]{1,4}[0-9]{1,4}", key) for key in subcategories):
        raise ValueError("An NCC subcategory code is invalid.")
    return NccSlaConfiguration(
        categories={
            key: _rule(item, subcategory=False) for key, item in categories.items()
        },
        subcategories={
            key: _rule(item, subcategory=True) for key, item in subcategories.items()
        },
    )


def ncc_sla_setting_error(value: object) -> str | None:
    try:
        parse_ncc_sla_configuration(value)
    except ValueError as exc:
        return str(exc)
    return None


def serialize_ncc_sla_configuration(config: NccSlaConfiguration) -> dict[str, object]:
    def serialize(rules: dict[str, NccSlaRule]) -> dict[str, dict[str, object]]:
        return {
            code: {
                "mode": rule.mode.value,
                **({"hours": rule.hours} if rule.hours is not None else {}),
            }
            for code, rule in sorted(rules.items())
        }

    return {
        "version": 1,
        "categories": serialize(config.categories),
        "subcategories": serialize(config.subcategories),
    }


def effective_rule(
    config: NccSlaConfiguration, *, category_code: str, issue_code: str
) -> NccSlaRule:
    issue = config.subcategories.get(issue_code)
    if issue is not None and issue.mode is not NccSlaMode.inherit:
        return issue
    return config.categories.get(category_code, NccSlaRule(NccSlaMode.ticket))


def resolved_within_sla(
    *,
    config: NccSlaConfiguration,
    category_code: str,
    issue_code: str,
    status: str,
    created_at: datetime | None,
    resolved_at: datetime | None,
    ticket_due_at: datetime | None,
) -> str:
    if status != "Resolved" or resolved_at is None:
        return ""
    rule = effective_rule(config, category_code=category_code, issue_code=issue_code)
    due_at: datetime | None
    if rule.mode is NccSlaMode.custom:
        if created_at is None or rule.hours is None:
            return ""
        due_at = created_at + timedelta(hours=rule.hours)
    else:
        due_at = ticket_due_at
    if due_at is None:
        return ""

    def utc(value: datetime) -> datetime:
        return (
            value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
        )

    return "Yes" if utc(resolved_at) <= utc(due_at) else "No"
