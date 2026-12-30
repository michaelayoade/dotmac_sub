"""Catalogue speed policy ownership and atomic editing."""

from datetime import time
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.catalog import CatalogOffer
from app.services.audit_adapter import AuditActor
from app.services.catalog_speed_schedule import (
    SaveSchedules,
    list_schedule_offers,
    save_schedules,
)
from app.services.domain_errors import DomainError
from app.services.speed_schedule import SpeedSchedule


def _schedule() -> SpeedSchedule:
    return SpeedSchedule(
        name="Night Boost",
        method="multiply",
        download=2,
        upload=2,
        start=time(22),
        end=time(5),
        timezone="Africa/Lagos",
        days=tuple(range(7)),
    )


def test_offer_save_preserves_base_and_rejects_stale_edits(
    db_session: Session, catalog_offer: CatalogOffer
) -> None:
    catalog_offer.speed_download_mbps = 10
    catalog_offer.speed_upload_mbps = 5
    db_session.flush()
    item = next(o for o in list_schedule_offers(db_session) if o.id == catalog_offer.id)
    actor = AuditActor.user(str(uuid4()), label="Catalogue operator")
    command = SaveSchedules({item.id: item.version}, _schedule(), actor)
    db_session.commit()
    save_schedules(db_session, command=command)
    db_session.expire_all()
    saved = db_session.get(CatalogOffer, item.id)
    assert saved is not None
    assert saved.speed_schedule == command.schedule.model_dump(mode="json")
    assert (saved.speed_download_mbps, saved.speed_upload_mbps) == (10, 5)
    db_session.commit()
    with pytest.raises(DomainError, match="Review"):
        save_schedules(db_session, command=command)


def test_bulk_conflict_changes_nothing(
    db_session: Session, catalog_offer: CatalogOffer
) -> None:
    catalog_offer.speed_download_mbps = 10
    catalog_offer.speed_upload_mbps = 10
    db_session.flush()
    item = next(o for o in list_schedule_offers(db_session) if o.id == catalog_offer.id)
    db_session.commit()
    command = SaveSchedules(
        {item.id: item.version, uuid4(): "missing"},
        _schedule(),
        AuditActor.user(str(uuid4()), label="Catalogue operator"),
    )
    with pytest.raises(DomainError, match="Review"):
        save_schedules(db_session, command=command)
    db_session.refresh(catalog_offer)
    assert catalog_offer.speed_schedule is None
