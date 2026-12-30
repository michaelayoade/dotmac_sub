"""Catalogue speed policy ownership and atomic editing."""

from datetime import UTC, datetime, time, timedelta
from unittest.mock import patch
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.catalog import CatalogOffer, OfferRadiusProfile, RadiusProfile
from app.services.audit_adapter import AuditActor
from app.services.catalog_speed_schedule import (
    SaveSchedules,
    SaveSchedulesResult,
    ScheduleOffer,
    list_schedule_offers,
    preview_rate,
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


def test_preview_rate_enforces_eligibility_and_speed_bounds() -> None:
    offer = ScheduleOffer(uuid4(), "Basic", 10, 5, 0, None, "v1")
    schedule = _schedule()
    assert preview_rate(offer, schedule) == (20, 10)
    for change in ({"method": "fixed", "upload": 1}, {"download": 1_000_000}):
        with pytest.raises(DomainError):
            preview_rate(offer, schedule.model_copy(update=change))
    locked = ScheduleOffer(
        uuid4(), "Retired", 0, 0, 0, None, "v2", can_enable=False, has_policy=True
    )
    with pytest.raises(DomainError, match="disabled"):
        preview_rate(locked, schedule)
    assert preview_rate(locked, schedule.model_copy(update={"enabled": False})) == (
        0,
        0,
    )


@pytest.mark.parametrize(
    "issue", ["inactive", "missing_rate", "invalid_policy", "ambiguous", "bad_profile"]
)
def test_disable_uneditable_offer_through_reviewed_owner(
    db_session: Session, catalog_offer: CatalogOffer, issue: str
) -> None:
    schedule = _schedule()
    previous = {} if issue == "invalid_policy" else schedule.model_dump(mode="json")
    catalog_offer.speed_schedule = previous
    catalog_offer.speed_download_mbps = 10 if issue != "missing_rate" else None
    catalog_offer.speed_upload_mbps = 5
    catalog_offer.is_active = issue != "inactive"
    if issue in {"ambiguous", "bad_profile"}:
        for index in range(2 if issue == "ambiguous" else 1):
            profile = RadiusProfile(
                name=f"Schedule test {index}",
                mikrotik_rate_limit="bad" if issue == "bad_profile" else "5M/10M",
            )
            db_session.add(OfferRadiusProfile(offer=catalog_offer, profile=profile))
    db_session.flush()
    assert list_schedule_offers(db_session, offer_id=uuid4()) == []
    [item] = list_schedule_offers(db_session, offer_id=catalog_offer.id)
    assert item.has_policy and not item.can_enable
    if issue in {"missing_rate", "ambiguous", "bad_profile"}:
        assert (item.download_mbps, item.upload_mbps) == (0, 0)
    actor = AuditActor.user(str(uuid4()), label="Catalogue operator")
    versions = {item.id: item.version}
    db_session.commit()
    with pytest.raises(DomainError, match="disabled"):
        save_schedules(db_session, command=SaveSchedules(versions, schedule, actor))
    disabled = schedule.model_copy(update={"enabled": False})
    command = SaveSchedules(versions, disabled, actor)
    with (
        patch("app.services.catalog_speed_schedule.emit_event") as event,
        patch("app.services.catalog_speed_schedule.stage_audit_event") as audit,
    ):
        result = save_schedules(db_session, command=command)
        assert result.changed_offer_ids == (item.id,)
        event.assert_called_once()
        assert event.call_args.args[2]["wake"] is True
        assert event.call_args.args[2]["enabled"] is False
        audit.assert_called_once()
        assert audit.call_args.kwargs["details"] == {"before": previous, "after": None}
    db_session.refresh(catalog_offer)
    assert catalog_offer.speed_schedule is None
    db_session.commit()
    with pytest.raises(DomainError, match="Review"):
        save_schedules(db_session, command=command)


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
