"""Local-time windows evaluated from UTC instants, including both sides of DST folds."""

import asyncio
import time
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Window(BaseModel):
    model_config = ConfigDict(extra="forbid")
    weekdays: list[int] = Field(default=list(range(7)), min_length=1, max_length=7)
    start: str = "00:00"
    end: str = "24:00"

    @field_validator("weekdays")
    @classmethod
    def days(cls, value: list[int]) -> list[int]:
        if len(set(value)) != len(value) or any(day not in range(7) for day in value):
            raise ValueError("Weekdays must be unique integers from Monday=0 to Sunday=6")
        return value

    @field_validator("start", "end")
    @classmethod
    def clock(cls, value: str) -> str:
        import re

        if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]|24:00", value):
            raise ValueError("Use HH:MM, with 24:00 allowed only as an end")
        return value

    @model_validator(mode="after")
    def span(self) -> Window:
        if self.start == "24:00" or self.start == self.end:
            raise ValueError("Use 00:00–24:00 for a full day; empty windows are invalid")
        return self

    def contains(self, local: datetime) -> bool:
        start, end = minutes(self.start), minutes(self.end)
        minute = local.hour * 60 + local.minute
        if start < end:
            return local.weekday() in self.weekdays and start <= minute < end
        return (local.weekday() in self.weekdays and minute >= start) or (
            (local.weekday() - 1) % 7 in self.weekdays and minute < end
        )


def minutes(value: str) -> int:
    hour, minute = map(int, value.split(":"))
    return hour * 60 + minute


class BandwidthWindow(Window):
    download_bytes_per_second: int = Field(default=0, ge=0, le=1073741824)
    upload_bytes_per_second: int = Field(default=0, ge=0, le=1073741824)

    @field_validator("download_bytes_per_second", "upload_bytes_per_second")
    @classmethod
    def practical_rate(cls, value: int) -> int:
        if 0 < value < 1024:
            raise ValueError("Use zero for unlimited or at least 1024 bytes per second")
        return value


class DownloadOperations(BaseModel):
    model_config = ConfigDict(extra="forbid")
    timezone: str = "UTC"
    paused: bool = False
    windows: list[Window] = Field(default_factory=list, max_length=32)
    bandwidth_windows: list[BandwidthWindow] = Field(default_factory=list, max_length=32)
    max_concurrent: int = Field(default=2, ge=1, le=8)
    download_bytes_per_second: int = Field(default=0, ge=0, le=1073741824)
    upload_bytes_per_second: int = Field(default=0, ge=0, le=1073741824)

    @field_validator("download_bytes_per_second", "upload_bytes_per_second")
    @classmethod
    def practical_rate(cls, value: int) -> int:
        return BandwidthWindow.practical_rate(value)

    @field_validator("timezone")
    @classmethod
    def zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError, ValueError:
            raise ValueError("Use an installed IANA time zone") from None
        return value


def utc_now() -> datetime:
    return datetime.now(UTC)


def allowed(policy: DownloadOperations, now: datetime | None = None) -> bool:
    current = now or utc_now()
    if current.tzinfo is None:
        raise ValueError("An aware instant is required")
    local = current.astimezone(ZoneInfo(policy.timezone))
    return not policy.paused and (
        not policy.windows or any(w.contains(local) for w in policy.windows)
    )


def limits(policy: DownloadOperations, now: datetime | None = None) -> tuple[int, int]:
    local = (now or utc_now()).astimezone(ZoneInfo(policy.timezone))
    active = [policy, *[w for w in policy.bandwidth_windows if w.contains(local)]]
    values = []
    for field in ("download_bytes_per_second", "upload_bytes_per_second"):
        caps = [getattr(w, field) for w in active if getattr(w, field) > 0]
        # Fixed shares keep the aggregate bounded even as other workers start or stop.
        values.append(max(1, min(caps) // policy.max_concurrent) if caps else 0)
    return values[0], values[1]


def status(policy: DownloadOperations, now: datetime | None = None) -> dict[str, Any]:
    now = now or utc_now()
    opened = allowed(policy, now)
    next_open = now if opened else None
    if not opened and not policy.paused:
        # Walk UTC, never attach a zone to a nonexistent spring-forward local time.
        cursor = now.astimezone(UTC).replace(second=0, microsecond=0)
        for _ in range(8 * 24 * 60):
            cursor += timedelta(minutes=1)
            if allowed(policy, cursor):
                next_open = cursor
                break
    down, up = limits(policy, now)
    return {
        "allowed": opened,
        "next_open_at": next_open,
        "download_share_bytes_per_second": down,
        "upload_share_bytes_per_second": up,
        "configuration": policy.model_dump(),
    }


class Deferred(Exception):
    """A normal operational wait, not a failed download attempt."""


class RateLimiter:
    def __init__(self) -> None:
        self.until = time.monotonic()
        self.rate = 0

    async def reserve(self, count: int, rate: int) -> None:
        now = time.monotonic()
        if rate != self.rate:
            self.until, self.rate = now, rate
        if not rate:
            return
        # Prepay reads, bounding a single user's burst to the bounded read size.
        self.until = max(now, self.until) + count / rate
        await asyncio.sleep(max(0, self.until - time.monotonic()))
