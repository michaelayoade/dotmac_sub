"""Atomic edits to per-offer speed schedules. Network work follows committed policy."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.audit import AuditActorType
from app.models.catalog import (
    CatalogOffer,
    OfferRadiusProfile,
    RadiusProfile,
    Subscription,
    SubscriptionStatus,
)
from app.services.access_rate_profile import parse_rate_limit_speed_mbps, rate_limit_for
from app.services.audit_adapter import AuditActor, stage_audit_event
from app.services.domain_errors import DomainError
from app.services.events import EventType, emit_event
from app.services.owner_commands import (
    CommandContext,
    OwnerCommandDefinition,
    execute_owner_command,
)
from app.services.speed_schedule import (
    MAX_SPEED_MBPS,
    SpeedSchedule,
    adjusted_mbps,
    offer_revision_time,
)

_SAVE = OwnerCommandDefinition(
    owner="catalog.speed_schedule",
    concern="offer speed schedule",
    name="save_schedules",
)


@dataclass(frozen=True, slots=True)
class ScheduleOffer:
    id: UUID
    name: str
    download_mbps: float
    upload_mbps: float
    active_count: int
    schedule: SpeedSchedule | None
    version: str
    can_enable: bool = True
    has_policy: bool = False


@dataclass(frozen=True, slots=True)
class SaveSchedules:
    offer_versions: dict[UUID, str]
    schedule: SpeedSchedule
    actor: AuditActor


@dataclass(frozen=True, slots=True)
class SaveSchedulesResult:
    """Committed policy changes and the active population at review time."""

    changed_offer_ids: tuple[UUID, ...]
    unchanged_offer_ids: tuple[UUID, ...]
    affected_active_subscriptions: int


def _conflict(message: str) -> DomainError:
    return DomainError(
        code="catalog.speed_schedule.conflict", message=message, retryable=False
    )


def preview_rate(offer: ScheduleOffer, schedule: SpeedSchedule) -> tuple[float, float]:
    """Apply the same eligibility and rate checks at preview and under lock."""
    if not schedule.enabled:
        return offer.download_mbps, offer.upload_mbps
    if not offer.can_enable:
        raise _conflict("This offer can only have its existing schedule disabled.")

    def target(base: float, amount: float) -> float:
        value = adjusted_mbps(base=base, amount=amount, method=schedule.method)
        if value > MAX_SPEED_MBPS:
            raise _conflict("Scheduled rate exceeds the supported maximum.")
        if value < base:
            raise _conflict(
                "Choose a rate at least as high as every selected offer's base speed."
            )
        return value

    return target(offer.download_mbps, schedule.download), target(
        offer.upload_mbps, schedule.upload
    )


def _view(
    db: Session, offers: list[CatalogOffer], *, lock: bool = False
) -> list[ScheduleOffer]:
    if not offers:
        return []
    ids = [o.id for o in offers]
    profiles: dict[UUID, list[RadiusProfile]] = {}
    query = (
        select(OfferRadiusProfile.offer_id, RadiusProfile)
        .join(RadiusProfile, RadiusProfile.id == OfferRadiusProfile.profile_id)
        .where(OfferRadiusProfile.offer_id.in_(ids))
        .order_by(RadiusProfile.id)
    )
    if lock:
        query = query.with_for_update()
    for key, profile in db.execute(query):
        profiles.setdefault(key, []).append(profile)
    counts = {
        key: count
        for key, count in db.execute(
            select(Subscription.offer_id, func.count(Subscription.id))
            .where(
                Subscription.offer_id.in_(ids),
                Subscription.status == SubscriptionStatus.active,
            )
            .group_by(Subscription.offer_id)
        )
    }
    result = []
    for offer in offers:
        linked = profiles.get(offer.id, [])
        raw = offer.speed_schedule
        try:
            schedule = SpeedSchedule.model_validate(raw) if raw is not None else None
        except ValidationError:
            # A malformed policy must remain removable from the same audited editor.
            schedule = None
        rate = rate_limit_for(linked[0] if linked else None, offer)
        pair = parse_rate_limit_speed_mbps(rate) if len(linked) <= 1 else None
        download = float(pair.download_mbps) if pair and pair.download_mbps else 0.0
        upload = float(pair.upload_mbps) if pair and pair.upload_mbps else 0.0
        can_enable = (
            offer.is_active
            and all(profile.is_active for profile in linked)
            and 0 < download <= MAX_SPEED_MBPS
            and 0 < upload <= MAX_SPEED_MBPS
            and (raw is None or schedule is not None)
        )
        if not can_enable and raw is None:
            continue
        active = counts.get(offer.id, 0)
        version = hashlib.sha256(
            json.dumps(
                [
                    str(offer.id),
                    offer.name,
                    offer.is_active,
                    [(str(profile.id), profile.is_active) for profile in linked],
                    rate,
                    active,
                    raw,
                    offer_revision_time(offer.updated_at),
                ],
                sort_keys=True,
            ).encode()
        ).hexdigest()
        result.append(
            ScheduleOffer(
                offer.id,
                offer.name,
                download,
                upload,
                active,
                schedule,
                version,
                can_enable=can_enable,
                has_policy=raw is not None,
            )
        )
    return result


def list_schedule_offers(
    db: Session, *, offer_id: UUID | None = None
) -> list[ScheduleOffer]:
    query = select(CatalogOffer).where(
        or_(CatalogOffer.is_active.is_(True), CatalogOffer.speed_schedule.is_not(None))
    )
    if offer_id is not None:
        query = query.where(CatalogOffer.id == offer_id)
    offers = list(db.scalars(query.order_by(CatalogOffer.name, CatalogOffer.id)))
    return _view(db, offers)


def save_schedules(db: Session, *, command: SaveSchedules) -> SaveSchedulesResult:
    actor = command.actor
    if actor.actor_type != AuditActorType.user or not actor.actor_id or not actor.label:
        raise _conflict("A verified staff account is required.")

    def operation() -> SaveSchedulesResult:
        versions = command.offer_versions
        offers = list(
            db.scalars(
                select(CatalogOffer)
                .where(CatalogOffer.id.in_(versions))
                .order_by(CatalogOffer.id)
                .with_for_update()
            )
        )
        current = _view(db, offers, lock=True)
        if not versions or {row.id: row.version for row in current} != versions:
            raise _conflict(
                "Offers or their active subscription counts changed. Review the selection again."
            )
        schedule = command.schedule
        for row in current:
            preview_rate(offer=row, schedule=schedule)
        policy = schedule.model_dump(mode="json") if schedule.enabled else None
        changed: list[UUID] = []
        unchanged: list[UUID] = []
        affected = 0
        for offer, reviewed in zip(offers, current, strict=True):
            if offer.speed_schedule == policy:
                unchanged.append(offer.id)
                continue
            changed.append(offer.id)
            affected += reviewed.active_count
            previous = offer.speed_schedule
            offer.speed_schedule = policy
            emit_event(
                db,
                EventType.catalog_speed_schedule_updated,
                {
                    "schema_version": 1,
                    "offer_id": str(offer.id),
                    "enabled": schedule.enabled,
                    "wake": len(changed) == 1,
                },
                actor=actor.actor_id,
            )
            stage_audit_event(
                db,
                actor=actor,
                action="catalog.speed_schedule.updated",
                entity_type="catalog_offer",
                entity_id=str(offer.id),
                details={"before": previous, "after": policy},
            )
        db.flush()
        return SaveSchedulesResult(tuple(changed), tuple(unchanged), affected)

    return execute_owner_command(
        db,
        definition=_SAVE,
        context=CommandContext.system(
            actor=actor.actor_id,
            scope=_SAVE.concern,
            reason="Apply reviewed catalogue speed schedule",
        ),
        operation=operation,
    )
