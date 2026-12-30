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

from sqlalchemy import and_, case, func, or_, select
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
    try:
        schedule = SpeedSchedule.model_validate(raw)
    except ValueError:
        logger.warning("Invalid speed schedule for offer %s", offer.id)
        return _REMOVED
    if schedule.retired_at(now):
        return _REMOVED
    active = schedule.active_at(now)
    material = json.dumps(
        [str(offer.id), offer_revision_time(offer.updated_at), raw, active],
        sort_keys=True,
    )
    return hashlib.sha256(material.encode()).hexdigest()


PAGE_SIZE = 250
_REMOVED = "removed"
_PENDING = "pending_projection"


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
        offer.id: fingerprint
        for offer in db.scalars(
            select(CatalogOffer).where(CatalogOffer.speed_schedule.is_not(None))
        )
        if (fingerprint := _fingerprint(offer, now)) != _REMOVED
    }
    return Sweep(now, MappingProxyType(expected), False)


@dataclass(frozen=True, slots=True)
class ExecutionSummary:
    """Current policy outcomes. Restoring is a subset of outstanding lines."""

    eligible: int = 0
    applied: int = 0
    pending: int = 0
    retries: int = 0
    restricted: int = 0
    unsupported: int = 0
    restoring: int = 0


def execution_summary(db: Session, *, now: datetime) -> ExecutionSummary:
    """Group by current intent in SQL without fetching subscriber identities."""
    expected = plan_sweep(db=db, now=now).expected
    state = SpeedScheduleState
    covered = Subscription.offer_id.in_(expected.keys())
    desired = (
        case(dict(expected), value=Subscription.offer_id, else_=_REMOVED)
        if expected
        else _REMOVED
    )
    status = case(
        (
            Subscription.access_state.is_distinct_from(AccessState.active.value),
            "restricted",
        ),
        (state.fingerprint.is_distinct_from(desired), "pending"),
        (state.error == _PENDING, "pending"),
        (state.error == "unsupported_router", "unsupported"),
        (state.error.in_(("access_restricted", "plan_unavailable")), "restricted"),
        (state.error.is_not(None), "retries"),
        else_="applied",
    )
    grouped = (
        select(status.label("outcome"), (~covered).label("restoring"))
        .outerjoin(state, state.subscription_id == Subscription.id)
        .where(
            Subscription.status == SubscriptionStatus.active,
            Subscription.login.is_not(None),
            or_(covered, state.subscription_id.is_not(None)),
        )
        .subquery()
    )
    counts: dict[str, int] = {}
    restoring = 0
    for outcome, cleanup, total in db.execute(
        select(grouped.c.outcome, grouped.c.restoring, func.count()).group_by(
            grouped.c.outcome, grouped.c.restoring
        )
    ):
        counts[outcome] = counts.get(outcome, 0) + total
        if cleanup:
            restoring += total
    return ExecutionSummary(
        eligible=sum(counts.values()),
        applied=counts.get("applied", 0),
        pending=counts.get("pending", 0),
        retries=counts.get("retries", 0),
        restricted=counts.get("restricted", 0),
        unsupported=counts.get("unsupported", 0),
        restoring=restoring,
    )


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


def prepare_page(db: Session, *, ids: tuple[UUID, ...]) -> tuple[UUID, ...]:
    """Commit recoverable work before either external writer can run."""
    if not ids or len(ids) > PAGE_SIZE:
        raise ValueError("Expected one nonempty page of subscriptions")

    def operation() -> tuple[UUID, ...]:
        lines = db.execute(
            select(Subscription.id, CatalogOffer)
            .join(CatalogOffer, CatalogOffer.id == Subscription.offer_id)
            .where(
                Subscription.id.in_(ids),
                Subscription.status == SubscriptionStatus.active,
                Subscription.login.is_not(None),
            )
            .order_by(Subscription.id)
            .with_for_update(of=Subscription)
        ).all()
        states = {
            s.subscription_id: s
            for s in db.scalars(
                select(SpeedScheduleState).where(
                    SpeedScheduleState.subscription_id.in_(ids)
                )
            )
        }
        now = datetime.now(UTC)
        prepared: list[UUID] = []
        versions: dict[UUID, str] = {}
        for line_id, offer in lines:
            if offer.id not in versions:
                versions[offer.id] = _fingerprint(offer, now)
            desired = versions[offer.id]
            state = states.get(line_id)
            if state is None:
                if desired == _REMOVED:
                    continue
                state = SpeedScheduleState(subscription_id=line_id)
                db.add(state)
            if state.fingerprint != desired:
                state.failures = 0
            elif not state.error or _waiting(state, now):
                continue
            state.fingerprint = desired
            state.error = _PENDING
            state.retry_at = None
            state.updated_at = now
            prepared.append(line_id)
        return tuple(prepared)

    return execute_owner_command(
        db,
        definition=_COMMAND,
        context=CommandContext.system(
            actor="scheduler",
            scope=_COMMAND.concern,
            reason=f"Prepare scheduled rate recovery for {len(ids)} lines",
        ),
        operation=operation,
    )


def _waiting(state: SpeedScheduleState, now: datetime) -> bool:
    retry = state.retry_at
    if retry is None:
        return False
    if retry.tzinfo is None:
        retry = retry.replace(tzinfo=UTC)
    return retry > now


def project_page(
    db: Session, *, ids: tuple[UUID, ...]
) -> tuple[radius_population.ProjectedActiveRate, ...]:
    """Keep the RADIUS writer scoped and release locks before any live calls."""
    if not ids or len(ids) > PAGE_SIZE:
        raise ValueError("Expected one nonempty page of subscriptions")

    def operation() -> tuple[radius_population.ProjectedActiveRate, ...]:
        logins = db.scalars(
            select(Subscription.login)
            .join(
                SpeedScheduleState,
                SpeedScheduleState.subscription_id == Subscription.id,
            )
            .where(
                SpeedScheduleState.error == _PENDING,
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


def finish_idle_page(
    db: Session,
    *,
    receipts: tuple[radius_population.ProjectedActiveRate, ...],
) -> frozenset[UUID]:
    """Finish confirmed idle logins together. Uncertain lines take the live path."""
    if not receipts:
        return frozenset()
    if len(receipts) > PAGE_SIZE:
        raise ValueError("Too many projected rates")

    def operation() -> frozenset[UUID]:
        live = enforcement.open_session_logins(
            db=db,
            query=enforcement.OpenSessionQuery(
                usernames=frozenset(r.username for r in receipts)
            ),
        )
        idle = {
            r.subscription_id: r.username for r in receipts if r.username not in live
        }
        if not idle:
            return frozenset()
        rows = db.execute(
            select(
                Subscription.id, Subscription.login, SpeedScheduleState, CatalogOffer
            )
            .join(
                SpeedScheduleState,
                SpeedScheduleState.subscription_id == Subscription.id,
            )
            .join(CatalogOffer, CatalogOffer.id == Subscription.offer_id)
            .where(
                Subscription.id.in_(idle.keys()),
                Subscription.status == SubscriptionStatus.active,
                Subscription.access_state == AccessState.active.value,
                SpeedScheduleState.error == _PENDING,
            )
            .order_by(Subscription.id)
            .with_for_update(of=Subscription)
        ).all()
        now = datetime.now(UTC)
        completed: set[UUID] = set()
        versions: dict[UUID, str] = {}
        for line_id, login, state, offer in rows:
            if offer.id not in versions:
                versions[offer.id] = _fingerprint(offer, now)
            if login != idle[line_id] or state.fingerprint != versions[offer.id]:
                continue
            _record(db, state=state, now=now, desired=state.fingerprint, error=None)
            completed.add(line_id)
        return frozenset(completed)

    return execute_owner_command(
        db,
        definition=_COMMAND,
        context=CommandContext.system(
            actor="scheduler",
            scope=_COMMAND.concern,
            reason=f"Confirm idle scheduled rates for up to {len(receipts)} lines",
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
        if offer is None or state is None or state.error != _PENDING:
            return Outcome.unchanged
        now = datetime.now(UTC)
        desired = _fingerprint(offer, now)
        try:
            error = _project(db, sub, now, projected)
        except enforcement.UnsupportedSessionRouter:
            error = "unsupported_router"
        except Exception as exc:
            # Transport errors may contain bind values. Store only the class.
            error = type(exc).__name__
        return _record(db, state=state, now=now, desired=desired, error=error)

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


def _record(
    db: Session,
    *,
    state: SpeedScheduleState,
    now: datetime,
    desired: str,
    error: str | None,
) -> Outcome:
    """Clear the durable marker only with the final result in this transaction."""
    key = state.subscription_id
    failures = (state.failures or 0) if state.fingerprint == desired else 0
    outcome = Outcome.retry if error else Outcome.applied
    if not error and desired == _REMOVED:
        db.delete(state)
    else:
        state.failures = min(failures + 1, 7) if error else 0
        state.retry_at = (
            (now + timedelta(minutes=min(60, 2 ** (state.failures - 1))))
            if error
            else None
        )
        state.fingerprint = desired
        state.updated_at = now
        state.error = error
    if not error or not failures:
        emit_event(
            db,
            EventType.speed_schedule_reconciled,
            {
                "schema_version": 1,
                "subscription_id": str(key),
                "outcome": outcome.value,
            },
            actor="scheduler",
            subscription_id=key,
        )
    return outcome
