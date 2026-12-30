"""Rebuild scheduled access rates from the current plan, never from a prior boost."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from types import MappingProxyType
from uuid import UUID

from sqlalchemy import and_, case, or_, select
from sqlalchemy.orm import Session

from app.models.catalog import (
    AccessState,
    CatalogOffer,
    SpeedScheduleState,
    Subscription,
    SubscriptionStatus,
)
from app.services import access_rate_profile, enforcement, radius_population
from app.services.events import EventType, emit_event
from app.services.owner_commands import (
    CommandContext,
    OwnerCommandDefinition,
    execute_owner_command,
)
from app.services.speed_schedule import (
    RECOVERY_SECONDS,
    SpeedSchedule,
    offer_revision_time,
)

logger = logging.getLogger(__name__)
_COMMAND = OwnerCommandDefinition(
    owner="access.speed_schedule_worker",
    concern="scheduled rate reconciliation",
    name="reconcile_speed_schedule",
)


class Outcome(StrEnum):
    unchanged = "unchanged"
    applied = "applied"
    retry = "retry"


def _fingerprint(offer: CatalogOffer, now: datetime) -> str:
    raw = offer.speed_schedule
    if raw is None:
        return _REMOVED
    active = False
    try:
        active = SpeedSchedule.model_validate(raw).active_at(now)
    except ValueError:
        logger.warning("Invalid speed schedule for offer %s", offer.id)
    material = json.dumps(
        [str(offer.id), offer_revision_time(offer.updated_at), raw, active],
        sort_keys=True,
    )
    return hashlib.sha256(material.encode()).hexdigest()


PAGE_SIZE = 250
_REMOVED = "removed"


@dataclass(frozen=True, slots=True)
class Sweep:
    at: datetime
    expected: Mapping[UUID, str]
    retry_only: bool


def plan_sweep(db: Session, *, now: datetime, retry_only: bool = False) -> Sweep:
    """One immutable selection snapshot per sweep. Writes recheck current state."""
    if retry_only:
        return Sweep(now, MappingProxyType({}), True)
    expected = {
        offer.id: _fingerprint(offer, now)
        for offer in db.scalars(
            select(CatalogOffer).where(CatalogOffer.speed_schedule.is_not(None))
        )
    }
    return Sweep(now, MappingProxyType(expected), False)


def pending_subscriptions(
    db: Session, *, sweep: Sweep, after: UUID | None = None
) -> tuple[UUID, ...]:
    return _due_page(
        db,
        expected=sweep.expected,
        after=after,
        now=sweep.at,
        retry_only=sweep.retry_only,
    )


def _due_page(
    db: Session,
    *,
    expected: Mapping[UUID, str],
    after: UUID | None,
    now: datetime,
    retry_only: bool = False,
) -> tuple[UUID, ...]:
    link = SpeedScheduleState.subscription_id == Subscription.id
    state = SpeedScheduleState
    due_retry = and_(
        state.error.is_not(None), or_(state.retry_at.is_(None), state.retry_at <= now)
    )
    if retry_only:
        query = select(Subscription.id).join(state, link).where(due_retry)
    elif expected:
        desired = case(dict(expected), value=Subscription.offer_id, else_=_REMOVED)
        query = (
            select(Subscription.id)
            .outerjoin(SpeedScheduleState, link)
            .where(
                or_(
                    Subscription.offer_id.in_(expected.keys()),
                    state.subscription_id.is_not(None),
                ),
                or_(
                    due_retry,
                    SpeedScheduleState.fingerprint.is_distinct_from(desired),
                ),
            )
        )
    else:
        if db.scalar(select(SpeedScheduleState.subscription_id).limit(1)) is None:
            return ()
        query = (
            select(Subscription.id)
            .join(state, link)
            .where(or_(state.fingerprint != _REMOVED, due_retry))
        )
    query = query.where(
        Subscription.status == SubscriptionStatus.active,
        Subscription.login.is_not(None),
    )
    if after is not None:
        query = query.where(Subscription.id > after)
    return tuple(db.scalars(query.order_by(Subscription.id).limit(PAGE_SIZE)))


def next_retry(db: Session, *, now: datetime) -> datetime | None:
    """One near-term timer for all outstanding retries, backed by the recovery sweep."""
    retry = db.scalar(
        select(SpeedScheduleState.retry_at)
        .join(Subscription, Subscription.id == SpeedScheduleState.subscription_id)
        .where(
            SpeedScheduleState.retry_at <= now + timedelta(seconds=RECOVERY_SECONDS),
            Subscription.status == SubscriptionStatus.active,
            Subscription.login.is_not(None),
        )
        .order_by(SpeedScheduleState.retry_at)
        .limit(1)
    )
    if retry is None:
        return None
    if retry.tzinfo is None:
        retry = retry.replace(tzinfo=UTC)
    return max(retry, now + timedelta(seconds=10))


def project_page(
    db: Session, *, ids: tuple[UUID, ...]
) -> tuple[radius_population.ProjectedActiveRate, ...]:
    """Keep the RADIUS writer scoped and release locks before any live calls."""
    if not ids or len(ids) > PAGE_SIZE:
        raise ValueError("Expected one nonempty page of subscriptions")

    def operation() -> tuple[radius_population.ProjectedActiveRate, ...]:
        logins = db.scalars(
            select(Subscription.login)
            .where(
                Subscription.id.in_(ids),
                Subscription.status == SubscriptionStatus.active,
                Subscription.access_state == AccessState.active.value,
            )
            .order_by(Subscription.id)
            .with_for_update()
        )
        names = frozenset(login for login in logins if login and login.strip())
        if not names:
            return ()
        return radius_population.project_login_rates(
            db=db, command=radius_population.ProjectLoginRates(usernames=names)
        )

    return execute_owner_command(
        db,
        definition=_COMMAND,
        context=CommandContext.system(
            actor="scheduler",
            scope=_COMMAND.concern,
            reason=f"Project scheduled rates for {len(ids)} subscriptions",
        ),
        operation=operation,
    )


def _project(
    db: Session,
    subscription: Subscription,
    now: datetime,
    projected: radius_population.ProjectedActiveRate | None,
) -> str | None:
    """A CoA must match the actual selected login, mode and projected rate."""
    login = subscription.login
    if not login or subscription.access_state != AccessState.active.value:
        return "access_restricted"
    if projected is None:
        return "projection_mismatch"
    rate = access_rate_profile.resolve_effective_rate(db, subscription, now=now)
    if (
        rate.layer != access_rate_profile.RateLayer.plan
        or rate.plan_ambiguous
        or not rate.rate_limit
    ):
        return "plan_unavailable"
    if projected != radius_population.ProjectedActiveRate(
        username=login, subscription_id=subscription.id, rate_limit=rate.rate_limit
    ):
        return "projection_mismatch"
    if not enforcement.apply_projected_session_rate(
        db, username=login, rate_limit=rate.rate_limit
    ):
        return "coa_unconfirmed"
    return None


def reconcile_speed_schedule(
    db: Session,
    *,
    subscription_id: UUID,
    projected: radius_population.ProjectedActiveRate | None,
) -> Outcome:
    """Serialize with service changes and re-evaluate the clock after waiting."""

    def operation() -> Outcome:
        sub = db.get(Subscription, subscription_id, with_for_update=True)
        if sub is None or sub.status != SubscriptionStatus.active or not sub.login:
            return Outcome.unchanged
        offer = db.get(CatalogOffer, sub.offer_id)
        state = db.get(SpeedScheduleState, sub.id)
        if offer is None or (offer.speed_schedule is None and state is None):
            return Outcome.unchanged
        now = datetime.now(UTC)
        desired = _fingerprint(offer, now)
        same = state is not None and state.fingerprint == desired
        if same and state is not None:
            retry_at = state.retry_at
            if retry_at is not None and retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=UTC)
            if not state.error or (retry_at and retry_at > now):
                return Outcome.unchanged
        try:
            error = _project(db, sub, now, projected)
        except Exception as exc:
            # Transport errors may contain bind values. Store only the class.
            error = type(exc).__name__
        changed = state is None or state.fingerprint != desired or state.error != error
        if not error and offer.speed_schedule is None:
            if state is not None:
                db.delete(state)
        else:
            if state is None:
                state = SpeedScheduleState(subscription_id=sub.id)
                db.add(state)
            failures = (state.failures or 0) if same else 0
            state.failures = min(failures + 1, 7) if error else 0
            state.retry_at = (
                (now + timedelta(minutes=min(60, 2 ** (state.failures - 1))))
                if error
                else None
            )
            state.fingerprint = desired
            state.updated_at = now
            state.error = error
        outcome = Outcome.retry if error else Outcome.applied
        if changed:
            emit_event(
                db,
                EventType.speed_schedule_reconciled,
                {
                    "schema_version": 1,
                    "subscription_id": str(sub.id),
                    "outcome": outcome.value,
                },
                actor="scheduler",
                subscription_id=sub.id,
            )
        return outcome

    return execute_owner_command(
        db,
        definition=_COMMAND,
        context=CommandContext.system(
            actor="scheduler",
            scope=_COMMAND.concern,
            reason=f"Reconcile scheduled access rate for {subscription_id}",
        ),
        operation=operation,
    )
