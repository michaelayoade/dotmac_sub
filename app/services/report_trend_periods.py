"""Shared calendar buckets for read-only report time series."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo


@dataclass(frozen=True, slots=True)
class ReportTrendBucket:
    label: str
    start_at: datetime
    end_before: datetime


def report_trend_buckets(
    *, date_from: date, date_to: date, timezone: tzinfo = UTC
) -> tuple[ReportTrendBucket, ...]:
    """Cover inclusive calendar dates with day, week, or month buckets."""
    if date_to < date_from:
        raise ValueError("Trend start date must be on or before end date")
    span_days = (date_to - date_from).days + 1
    grain = "day" if span_days <= 45 else "week" if span_days <= 180 else "month"
    end_date = date_to + timedelta(days=1)
    cursor = date_from
    buckets: list[ReportTrendBucket] = []
    while cursor < end_date:
        if grain == "day":
            next_date = cursor + timedelta(days=1)
            label = cursor.strftime("%d %b")
        elif grain == "week":
            next_date = min(cursor + timedelta(days=7), end_date)
            label = f"{cursor:%d %b}–{next_date - timedelta(days=1):%d %b}"
        else:
            next_date = (
                date(cursor.year + 1, 1, 1)
                if cursor.month == 12
                else date(cursor.year, cursor.month + 1, 1)
            )
            next_date = min(next_date, end_date)
            label = cursor.strftime("%b %Y")
        start_at = datetime.combine(cursor, time.min, timezone).astimezone(UTC)
        end_before = datetime.combine(next_date, time.min, timezone).astimezone(UTC)
        buckets.append(
            ReportTrendBucket(label=label, start_at=start_at, end_before=end_before)
        )
        cursor = next_date
    return tuple(buckets)
