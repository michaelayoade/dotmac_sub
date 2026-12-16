"""Resolve the registered NCC SLA policy for complaint reports."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.domain_settings import SettingDomain
from app.services import settings_spec
from app.services.ncc_sla_contracts import (
    NccSlaConfiguration,
    parse_ncc_sla_configuration,
)

DOMAIN = SettingDomain("reporting")
KEY = "ncc_resolution_sla_rules"


def get_configuration(db: Session) -> NccSlaConfiguration:
    value = settings_spec.resolve_value(db, DOMAIN, KEY)
    return parse_ncc_sla_configuration(value)
