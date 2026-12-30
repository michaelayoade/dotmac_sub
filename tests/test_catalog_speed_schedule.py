"""Catalogue speed policy ownership and atomic editing."""

from datetime import UTC, datetime, time, timedelta
from unittest.mock import patch
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.catalog import CatalogOffer
from app.services.audit_adapter import AuditActor
from app.services.catalog_speed_schedule import (
    SaveSchedules,
    SaveSchedulesResult,
    ScheduleOffer,
    list_schedule_offers,
    save_schedules,
)
from app.services.domain_errors import DomainError
from app.services.speed_schedule import SpeedSchedule, offer_revision_time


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


def test_offer_revision_survives_utc_timestamp_round_trip() -> None:
    timestamp = datetime(2026, 1, 1, 21, tzinfo=UTC)
    version = offer_revision_time(timestamp)
    assert offer_revision_time(timestamp.replace(tzinfo=None)) == version
    assert offer_revision_time(timestamp + timedelta(microseconds=1)) != version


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
    result = save_schedules(db_session, command=command)
    assert result == SaveSchedulesResult((item.id,), (), item.active_count)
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


def test_save_result_counts_only_changed_offers(db_session: Session) -> None:
    db = db_session
    schedule = _schedule()
    first, second = sorted((uuid4(), uuid4()))
    offers = [
        CatalogOffer(id=first),
        CatalogOffer(id=second, speed_schedule=schedule.model_dump(mode="json")),
    ]
    reviewed = [
        ScheduleOffer(first, "Basic", 10, 5, 8, None, "v1"),
        ScheduleOffer(second, "Plus", 20, 10, 4, schedule, "v2"),
    ]
    command = SaveSchedules(
        {first: "v1", second: "v2"},
        schedule,
        AuditActor.user(str(uuid4()), label="Catalogue operator"),
    )
    with (
        patch.object(db, "scalars", return_value=offers),
        patch("app.services.catalog_speed_schedule._view", return_value=reviewed),
        patch("app.services.catalog_speed_schedule.emit_event") as event,
        patch("app.services.catalog_speed_schedule.stage_audit_event") as audit,
    ):
        assert save_schedules(db, command=command) == SaveSchedulesResult(
            (first,), (second,), 8
        )
        assert save_schedules(db, command=command) == SaveSchedulesResult(
            (), (first, second), 0
        )
        event.assert_called_once()
        audit.assert_called_once()
