from datetime import date, timedelta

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
