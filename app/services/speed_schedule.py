"""Validated recurring local-time adjustments to the ordinary plan ceiling."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, model_validator

# RadiusProfile stores Kbps in signed PostgreSQL INTEGER columns.
MAX_SPEED_MBPS = 2_147_483.647


def adjusted_mbps(base: float, amount: float, method: str) -> float:
    """Apply one adjustment to the original rate, never to a previous boost."""
    rate, value = Decimal(str(base)), Decimal(str(amount))
    match method:
        case "multiply":
            return float(rate * value)
        case "percent":
            return float(rate * (1 + value / 100))
        case "add":
            return float(rate + value)
        case "fixed":
            return amount
        case _:
            raise ValueError("Unknown speed adjustment method")


class SpeedSchedule(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", str_strip_whitespace=True, allow_inf_nan=False
    )

    name: str = Field(min_length=1, max_length=120)
    enabled: bool = True
    method: Literal["multiply", "percent", "add", "fixed"]
    download: float = Field(gt=0, le=MAX_SPEED_MBPS)
    upload: float = Field(gt=0, le=MAX_SPEED_MBPS)
    start: time
    end: time
    timezone: str
    days: tuple[int, ...] = Field(min_length=1, max_length=7)
    valid_until: date | None = None

    @model_validator(mode="after")
    def validate_schedule(self) -> Self:
        if self.method == "multiply" and min(self.download, self.upload) < 1:
            raise ValueError("Multipliers cannot reduce the plan speed")
        if self.start == self.end or self.start.tzinfo or self.end.tzinfo:
            raise ValueError(
                "Choose distinct local start and end times without offsets"
            )
        if len(set(self.days)) != len(self.days) or not set(self.days) <= set(range(7)):
            raise ValueError("Choose unique weekdays from Monday (0) to Sunday (6)")
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("Choose a valid IANA time zone") from exc
        return self

    def active_at(self, now: datetime) -> bool:
        """Use the local start date for both weekday and inclusive expiry."""
        if not self.enabled:
            return False
        if now.utcoffset() is None:
            raise ValueError("Speed evaluation requires a timezone-aware instant")
        local = now.astimezone(ZoneInfo(self.timezone))
        day, clock = local.date(), local.time()
        if self.start < self.end:
            if not self.start <= clock < self.end:
                return False
        elif clock < self.end:
            day -= timedelta(days=1)
        elif clock < self.start:
            return False
        return day.weekday() in self.days and (
            self.valid_until is None or day <= self.valid_until
        )
