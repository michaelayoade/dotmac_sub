"""Typed presentation and update boundary for NCC report SLA rules."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.services import (
    domain_settings,
    ncc_filing,
    ncc_sla_policy,
    ncc_workbook,
    settings_spec,
)
from app.services.ncc_sla_contracts import (
    NccSlaConfiguration,
    NccSlaMode,
    NccSlaRule,
    serialize_ncc_sla_configuration,
)
from app.services.owner_commands import CommandContext
from app.services.web_system_settings_forms import (
    RegisteredSettingsUpdateCommand,
    update_registered_settings,
)


@dataclass(frozen=True, slots=True)
class NccSlaIssueRow:
    code: str
    label: str
    rule: NccSlaRule


@dataclass(frozen=True, slots=True)
class NccSlaCategoryRow:
    code: str
    label: str
    rule: NccSlaRule
    issues: tuple[NccSlaIssueRow, ...]


@dataclass(frozen=True, slots=True)
class NccSlaSettingsView:
    categories: tuple[NccSlaCategoryRow, ...]
    fingerprint: str


@dataclass(frozen=True, slots=True)
class NccSlaSettingsUpdateCommand:
    values: Mapping[str, object]
    expected_value_fingerprint: str


def _catalog(db: Session) -> dict[str, tuple[str, dict[str, str]]]:
    catalog: dict[str, tuple[str, dict[str, str]]] = {
        str(details["code"]): (label, {})
        for label, details in ncc_workbook.CATEGORY_SLA.items()
    }
    for row in ncc_workbook.SUBCATEGORY_ROWS:
        category_label = str(row["category"])
        category_code = str(ncc_workbook.CATEGORY_SLA[category_label]["code"])
        catalog[category_code][1][str(row["issue_code"])] = str(row["name"])
    for version in ncc_filing.list_versions(db):
        for issue in version.profile.issues:
            if issue.category_code not in catalog:
                catalog[issue.category_code] = (issue.category, {})
            catalog[issue.category_code][1][issue.code] = issue.label
    return catalog


def read_settings(db: Session) -> NccSlaSettingsView:
    config = ncc_sla_policy.get_configuration(db)
    return NccSlaSettingsView(
        categories=tuple(
            NccSlaCategoryRow(
                code=code,
                label=label,
                rule=config.categories.get(code, NccSlaRule(NccSlaMode.ticket)),
                issues=tuple(
                    NccSlaIssueRow(
                        code=issue_code,
                        label=issue_label,
                        rule=config.subcategories.get(
                            issue_code, NccSlaRule(NccSlaMode.inherit)
                        ),
                    )
                    for issue_code, issue_label in sorted(issues.items())
                ),
            )
            for code, (label, issues) in sorted(_catalog(db).items())
        ),
        fingerprint=domain_settings.admin_setting_value_fingerprint(
            db, domain=ncc_sla_policy.DOMAIN, key=ncc_sla_policy.KEY
        ),
    )


def _submitted_rule(
    values: Mapping[str, object], *, prefix: str, subcategory: bool
) -> NccSlaRule:
    mode_value = values.get(f"{prefix}__mode")
    if not isinstance(mode_value, str):
        raise ValueError("Choose a valid SLA option for every row.")
    try:
        mode = NccSlaMode(mode_value)
    except ValueError as exc:
        raise ValueError("Choose a valid SLA option for every row.") from exc
    if mode is NccSlaMode.inherit and not subcategory:
        raise ValueError("A category cannot inherit an SLA rule.")
    if mode is not NccSlaMode.custom:
        return NccSlaRule(mode)
    try:
        hours = int(str(values[f"{prefix}__hours"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Enter whole hours for each custom SLA.") from exc
    if not 1 <= hours <= 8760:
        raise ValueError("Custom SLA hours must be between 1 and 8760.")
    return NccSlaRule(mode, hours)


def save_settings(
    db: Session, *, command: NccSlaSettingsUpdateCommand, context: CommandContext
) -> tuple[str, ...]:
    view = read_settings(db)
    expected = {"_csrf_token", "expected_value_fingerprint"}
    if len(command.expected_value_fingerprint) != 64:
        return ("Reload the NCC SLA page before saving.",)
    categories: dict[str, NccSlaRule] = {}
    subcategories: dict[str, NccSlaRule] = {}
    try:
        for category in view.categories:
            prefix = f"category__{category.code}"
            expected.update((f"{prefix}__mode", f"{prefix}__hours"))
            categories[category.code] = _submitted_rule(
                command.values, prefix=prefix, subcategory=False
            )
            for issue in category.issues:
                prefix = f"subcategory__{issue.code}"
                expected.update((f"{prefix}__mode", f"{prefix}__hours"))
                subcategories[issue.code] = _submitted_rule(
                    command.values, prefix=prefix, subcategory=True
                )
        if set(command.values) - expected:
            raise ValueError("The submission contains unknown NCC SLA fields.")
    except ValueError as exc:
        return (str(exc),)
    config = NccSlaConfiguration(categories, subcategories)
    spec = settings_spec.get_spec(ncc_sla_policy.DOMAIN, ncc_sla_policy.KEY)
    if spec is None:
        return ("The NCC SLA setting is not registered.",)
    result = update_registered_settings(
        db,
        command=RegisteredSettingsUpdateCommand(
            specs=(spec,),
            values={spec.key: serialize_ncc_sla_configuration(config)},
            expected_value_fingerprint=command.expected_value_fingerprint,
        ),
        context=context,
    )
    return result.errors
