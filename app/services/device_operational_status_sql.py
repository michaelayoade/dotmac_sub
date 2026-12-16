"""Live SQL projection of the OLT policy owned by network.device_state.

Parity with derive_olt_operational_status is an executable contract. This
module never persists an independent interpretation or freshness clock.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import String, and_, case, cast, func, literal, or_
from sqlalchemy.sql.elements import ColumnElement

from app.models.network import OLTDevice
from app.models.network_monitoring import NetworkDevice
from app.services.device_operational_status import (
    _OLT_FRESH_SECONDS,
    NOT_WORKING,
    WORKING,
)
from app.services.topology.live_status import STALE_POLL_AFTER_SECONDS


@dataclass(frozen=True, slots=True)
class OltStatusQuery:
    now: datetime
    warm_stale: bool


@dataclass(frozen=True, slots=True)
class OltStatusExpressions:
    status: ColumnElement[str]
    reason: ColumnElement[str]
    attention: ColumnElement[bool]


def olt_status_expressions(*, query: OltStatusQuery) -> OltStatusExpressions:
    boundary = query.now - timedelta(seconds=_OLT_FRESH_SECONDS)
    fresh_poll = OLTDevice.last_poll_at >= boundary
    fresh_ping = OLTDevice.last_ping_at >= boundary
    poll = cast(OLTDevice.last_poll_status, String)
    observed = case(
        (NetworkDevice.last_ping_at.is_(None), NetworkDevice.last_snmp_at),
        (NetworkDevice.last_snmp_at.is_(None), NetworkDevice.last_ping_at),
        (
            NetworkDevice.last_ping_at >= NetworkDevice.last_snmp_at,
            NetworkDevice.last_ping_at,
        ),
        else_=NetworkDevice.last_snmp_at,
    )
    live = func.lower(func.trim(func.coalesce(NetworkDevice.live_status, "")))
    contradicted = or_(
        NetworkDevice.is_active.is_(False),
        and_(
            observed.is_not(None),
            or_(
                observed < query.now - timedelta(seconds=STALE_POLL_AFTER_SECONDS),
                literal(query.warm_stale),
            ),
        ),
    )
    linked = case((and_(live == "up", contradicted), "unknown"), else_=live)
    successful_poll = and_(fresh_poll, poll == "success")
    positive_ping = and_(fresh_ping, OLTDevice.last_ping_ok.is_(True))
    negative_ping = and_(fresh_ping, OLTDevice.last_ping_ok.is_(False))
    impaired_ping = and_(positive_ping, fresh_poll, poll.is_not(None), poll != "")
    status = case(
        (successful_poll, WORKING),
        (positive_ping, WORKING),
        (negative_ping, NOT_WORKING),
        (linked.in_(("up", "problem")), WORKING),
        else_=NOT_WORKING,
    )
    reason = case(
        (successful_poll, "observed_working_poll"),
        (impaired_ping, "poll_" + poll),
        (positive_ping, "observed_working"),
        (negative_ping, "ping_failed"),
        (linked == "up", "observed_working_linked"),
        (linked == "down", "observed_not_working_linked"),
        (linked == "problem", "active_trigger_linked"),
        (
            and_(OLTDevice.last_ping_ok.is_(None), OLTDevice.last_ping_at.is_(None)),
            "verification_not_started",
        ),
        else_="verification_expired",
    )
    attention = case(
        (successful_poll, False),
        (impaired_ping, True),
        (positive_ping, False),
        (negative_ping, True),
        (linked.in_(("down", "problem")), True),
        else_=False,
    )
    return OltStatusExpressions(status=status, reason=reason, attention=attention)
