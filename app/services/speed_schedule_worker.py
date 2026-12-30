"""Rebuild scheduled access rates from the current plan, never from a prior boost."""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID

from sqlalchemy import case, or_, select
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
from app.services.speed_schedule import SpeedSchedule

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
    active = False
    if raw is not None:
        try:
            active = SpeedSchedule.model_validate(raw).active_at(now)
        except ValueError:
            # The rate owner also falls back to the ordinary rate for invalid JSON.
            logger.warning("Invalid speed schedule for offer %s", offer.id)
    material = json.dumps(
        [str(offer.id), str(offer.updated_at), raw, active], sort_keys=True
    )
    return hashlib.sha256(material.encode()).hexdigest()


PAGE_SIZE = 250


def pending_subscriptions(
    db: Session, *, now: datetime, after: UUID | None = None
) -> tuple[UUID, ...]:
    """Page only due lines. An unchanged line never leaves the database."""
    expected = {
        offer.id: _fingerprint(offer, now)
        for offer in db.scalars(
            select(CatalogOffer).where(CatalogOffer.speed_schedule.is_not(None))
        )
    }
    return _due_page(db, expected=expected, after=after)


def _due_page(
    db: Session, *, expected: dict[UUID, str], after: UUID | None
) -> tuple[UUID, ...]:
    link = SpeedScheduleState.subscription_id == Subscription.id
    if expected:
        # A missing state means first application. A missing offer in the
        # CASE means cleanup after a plan move or removal (NULL vs old hash).
        desired = case(expected, value=Subscription.offer_id)
        query = (
            select(Subscription.id)
            .outerjoin(SpeedScheduleState, link)
            .where(
                or_(
                    SpeedScheduleState.error.is_not(None),
                    SpeedScheduleState.fingerprint.is_distinct_from(desired),
                )
            )
        )
    else:
        if db.scalar(select(SpeedScheduleState.subscription_id).limit(1)) is None:
            return ()
        query = select(Subscription.id).join(SpeedScheduleState, link)
    query = query.where(
        Subscription.status == SubscriptionStatus.active,
        Subscription.login.is_not(None),
    )
    if after is not None:
        query = query.where(Subscription.id > after)
    return tuple(db.scalars(query.order_by(Subscription.id).limit(PAGE_SIZE)))


def _project(db: Session, subscription: Subscription, now: datetime) -> str | None:
    """A CoA must match the actual selected login, mode and projected rate."""
    login = subscription.login
    if not login or subscription.access_state != AccessState.active.value:
        return "access_restricted"
    rate = access_rate_profile.resolve_effective_rate(db, subscription, now=now)
    if (
        rate.layer != access_rate_profile.RateLayer.plan
        or rate.plan_ambiguous
        or not rate.rate_limit
    ):
        return "plan_unavailable"
    projected = radius_population.project_login_rate(
        db=db, command=radius_population.ProjectLoginRate(username=login)
    )
    if projected != radius_population.ProjectedActiveRate(
        username=login, subscription_id=subscription.id, rate_limit=rate.rate_limit
    ):
        return "projection_mismatch"
    if not enforcement.apply_projected_session_rate(
        db, username=login, rate_limit=rate.rate_limit
    ):
        return "coa_unconfirmed"
    return None


def reconcile_speed_schedule(db: Session, *, subscription_id: UUID) -> Outcome:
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
        if state is not None and state.fingerprint == desired and not state.error:
            return Outcome.unchanged
        try:
            error = _project(db, sub, now)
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
