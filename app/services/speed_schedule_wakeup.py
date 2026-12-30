"""Plan a single near-term wake-up from committed offer policies."""

import logging
from datetime import datetime

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.catalog import CatalogOffer
from app.services.speed_schedule import SpeedSchedule

logger = logging.getLogger(__name__)


def next_speed_wakeup(db: Session, *, now: datetime) -> datetime | None:
    """Read only distinct policies, never subscriber rows or RADIUS state."""
    policies = db.scalars(
        select(CatalogOffer.speed_schedule)
        .where(CatalogOffer.speed_schedule.is_not(None))
        .distinct()
    )
    earliest: datetime | None = None
    for policy in policies:
        try:
            schedule = SpeedSchedule.model_validate(policy)
        except ValidationError:
            logger.warning("Ignoring invalid speed schedule while planning wake-up")
            continue
        candidate = schedule.next_boundary(now=now)
        if candidate is not None and (earliest is None or candidate < earliest):
            earliest = candidate
    return earliest
