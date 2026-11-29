"""Clock abstraction (UTC wall clock + monotonic timer) with FakeClock for deterministic tests."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Protocol


def ensure_utc(dt: datetime) -> datetime:
    """Convert a datetime to timezone-aware UTC (interpreting naive datetimes as UTC)."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def format_utc_iso(dt: datetime) -> str:
    """Serialize a datetime as a canonical UTC ISO-8601 string ending in 'Z'."""
    utc_dt = ensure_utc(dt)
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def parse_utc_iso(value: str) -> datetime:
    """Parse a UTC ISO-8601 string into a timezone-aware UTC datetime."""
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    dt = datetime.fromisoformat(normalized)
    return ensure_utc(dt)


class Clock(Protocol):
    """Protocol for wall-clock UTC, monotonic duration clock, and local timezone."""

    def now_utc(self) -> datetime:
        """Return current UTC datetime (timezone-aware)."""
        ...

    def monotonic(self) -> float:
        """Return monotonic clock value in seconds."""
        ...

    def local_tz(self) -> tzinfo:
        """Return the active local timezone."""
        ...


class SystemClock:
    """Production clock backed by OS UTC clock, time.monotonic(), and local timezone."""

    def __init__(self, tz: tzinfo | None = None) -> None:
        self._tz = tz

    def now_utc(self) -> datetime:
        return datetime.now(timezone.utc)

    def monotonic(self) -> float:
        return time.monotonic()

    def local_tz(self) -> tzinfo:
        if self._tz is not None:
            return self._tz
        return datetime.now().astimezone().tzinfo or timezone.utc


class FakeClock:
    """Deterministic clock for testing time progression, clock jumps, and timezones."""

    def __init__(
        self,
        start_utc: datetime | None = None,
        monotonic_start: float = 1000.0,
        tz: tzinfo | None = None,
    ) -> None:
        self._now_utc = ensure_utc(
            start_utc or datetime(2026, 11, 29, 9, 0, 0, tzinfo=timezone.utc)
        )
        self._monotonic = float(monotonic_start)
        self._tz = tz or timezone.utc

    def now_utc(self) -> datetime:
        return self._now_utc

    def monotonic(self) -> float:
        return self._monotonic

    def local_tz(self) -> tzinfo:
        return self._tz

    def advance(self, seconds: float) -> datetime:
        """Advance both UTC wall clock and monotonic clock together."""
        if seconds < 0:
            raise ValueError("Cannot advance FakeClock backwards")
        self._now_utc = self._now_utc + timedelta(seconds=seconds)
        self._monotonic += seconds
        return self._now_utc

    def jump_wall_clock(self, seconds: float) -> datetime:
        """Shift only the UTC wall clock (simulates user clock change or unnotified sleep)."""
        self._now_utc = self._now_utc + timedelta(seconds=seconds)
        return self._now_utc

    def set_utc(self, dt: datetime) -> None:
        """Set the UTC wall clock explicitly without altering monotonic time."""
        self._now_utc = ensure_utc(dt)

    def set_tz(self, tz: tzinfo) -> None:
        """Change the local timezone returned by local_tz()."""
        self._tz = tz
