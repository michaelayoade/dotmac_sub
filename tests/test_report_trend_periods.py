from datetime import date, timedelta

import pytest

from app.services.report_trend_periods import report_trend_buckets


def test_trend_buckets_cover_inclusive_custom_range_without_gaps() -> None:
    for start, end, expected_count in (
        (date(2026, 10, 28), date(2026, 10, 28), 1),
        (date(2026, 1, 1), date(2026, 3, 1), 9),
        (date(2026, 1, 1), date(2026, 8, 1), 8),
    ):
        buckets = report_trend_buckets(date_from=start, date_to=end)
        assert len(buckets) == expected_count
        assert buckets[0].start_at.date() == start
        assert buckets[-1].end_before.date() == end + timedelta(days=1)
        assert all(
            left.end_before == right.start_at
            for left, right in zip(buckets, buckets[1:], strict=False)
        )


def test_trend_buckets_reject_an_unrepresentable_exclusive_end() -> None:
    with pytest.raises(ValueError, match="before 9999-12-31"):
        report_trend_buckets(date_from=date.max, date_to=date.max)


def test_trend_buckets_can_end_on_the_last_supported_day() -> None:
    final_day = date.max - timedelta(days=1)
    for span in (1, 50, 200):
        buckets = report_trend_buckets(
            date_from=final_day - timedelta(days=span - 1),
            date_to=final_day,
        )
        assert buckets[-1].end_before.date() == date.max
