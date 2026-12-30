"""UTC wake-up decisions under local-time schedules."""

from datetime import UTC, date, datetime, time, timedelta
from unittest.mock import create_autospec

import pytest
from sqlalchemy.orm import Session

from app.services.speed_schedule import SpeedSchedule
from app.services.speed_schedule_wakeup import next_speed_wakeup

MONDAY = SpeedSchedule(
    name="Final Monday",
    method="multiply",
    download=2,
    upload=2,
    start=time(22),
    end=time(5),
    timezone="Africa/Lagos",
    days=(0,),
    valid_until=date(2026, 12, 14),
)
START = datetime(2026, 12, 14, 21, tzinfo=UTC)


def test_expiry_uses_start_day_and_end_is_exclusive() -> None:
    end = START + timedelta(hours=7)
    assert MONDAY.next_boundary(now=START - timedelta(minutes=15)) == START
    assert MONDAY.next_boundary(now=START - timedelta(seconds=901)) is None
    assert MONDAY.next_boundary(now=START) is None
    assert MONDAY.next_boundary(now=end - timedelta(seconds=1)) == end
    assert MONDAY.next_boundary(now=end) is None
    for days in (1, 7):
        assert (
            MONDAY.next_boundary(now=START + timedelta(days=days, minutes=-1)) is None
        )


def test_short_window_crossing_local_midnight() -> None:
    rule = MONDAY.model_copy(update={"start": time(23, 59), "end": time(0, 1)})
    midnight = START + timedelta(hours=2)
    start = midnight - timedelta(minutes=1)
    assert rule.next_boundary(now=midnight - timedelta(minutes=5)) == start
    assert rule.next_boundary(now=start) == midnight + timedelta(minutes=1)
    with pytest.raises(ValueError, match="timezone-aware"):
        rule.next_boundary(now=datetime(2026, 12, 14))


@pytest.mark.parametrize(
    ("instant", "start", "end"),
    [
        (datetime(2026, 3, 8, 7, tzinfo=UTC), time(2, 30), time(4)),
        (datetime(2026, 11, 1, 6, tzinfo=UTC), time(1, 30), time(3)),
        (datetime(2026, 11, 1, 6, 30, tzinfo=UTC), time(1, 30), time(3)),
    ],
)
def test_clock_jump_or_repeated_hour(instant: datetime, start: time, end: time) -> None:
    rule = MONDAY.model_copy(
        update={
            "timezone": "America/New_York",
            "start": start,
            "end": end,
            "days": (6,),
        }
    )
    assert rule.next_boundary(now=instant - timedelta(minutes=5)) == instant


def test_selects_earliest_valid_enabled_policy_in_one_offer_query() -> None:
    db = create_autospec(Session, instance=True)
    policy = MONDAY.model_dump(mode="json")
    db.scalars.return_value = [
        {"invalid": True},
        {**policy, "enabled": False, "start": "21:55"},
        {**policy, "start": "22:02"},
        policy,
    ]
    assert next_speed_wakeup(db=db, now=START - timedelta(minutes=10)) == START
    db.scalars.assert_called_once()
    query = str(db.scalars.call_args.args[0])
    assert "SELECT DISTINCT catalog_offers.speed_schedule" in query
    assert "subscriptions" not in query
    db.scalars.return_value = []
    assert next_speed_wakeup(db=db, now=START) is None
