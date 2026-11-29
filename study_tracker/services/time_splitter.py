"""Pause-aware splitting of study sessions across local midnight and month boundaries."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone, tzinfo

from study_tracker.clock import ensure_utc
from study_tracker.db.models import Pause, StudySession


def compute_active_intervals(
    started_at_utc: datetime,
    ended_at_utc: datetime,
    pauses: list[Pause],
) -> list[tuple[datetime, datetime]]:
    """Subtract pause intervals from [started_at_utc, ended_at_utc] to yield active intervals."""
    start = ensure_utc(started_at_utc)
    end = ensure_utc(ended_at_utc)
    if end <= start:
        return []

    if not pauses:
        return [(start, end)]

    # Normalize and merge overlapping/adjacent pauses within [start, end]
    normalized_pauses: list[tuple[datetime, datetime]] = []
    for p in pauses:
        p_start = max(start, ensure_utc(p.started_at_utc))
        p_end = min(end, ensure_utc(p.ended_at_utc) if p.ended_at_utc else end)
        if p_end > p_start:
            normalized_pauses.append((p_start, p_end))

    if not normalized_pauses:
        return [(start, end)]

    normalized_pauses.sort(key=lambda pair: pair[0])
    merged: list[tuple[datetime, datetime]] = [normalized_pauses[0]]
    for p_start, p_end in normalized_pauses[1:]:
        prev_start, prev_end = merged[-1]
        if p_start <= prev_end:
            merged[-1] = (prev_start, max(prev_end, p_end))
        else:
            merged.append((p_start, p_end))

    active: list[tuple[datetime, datetime]] = []
    cursor = start
    for p_start, p_end in merged:
        if p_start > cursor:
            active.append((cursor, p_start))
        cursor = max(cursor, p_end)
    if cursor < end:
        active.append((cursor, end))
    return active


def _local_midnight_utc(local_day: date, local_tz: tzinfo) -> datetime:
    """Return the UTC datetime corresponding to 00:00:00 on local_day in local_tz."""
    return datetime.combine(local_day, time(0, 0, 0), tzinfo=local_tz).astimezone(timezone.utc)


def split_interval_by_local_date(
    interval_start_utc: datetime,
    interval_end_utc: datetime,
    local_tz: tzinfo,
) -> dict[date, float]:
    """Split a single active UTC interval into fractional seconds per local calendar date."""
    start = ensure_utc(interval_start_utc)
    end = ensure_utc(interval_end_utc)
    if end <= start:
        return {}

    buckets: dict[date, float] = defaultdict(float)
    cursor = start
    while cursor < end:
        local_day = cursor.astimezone(local_tz).date()
        next_day = local_day + timedelta(days=1)
        next_midnight_utc = _local_midnight_utc(next_day, local_tz)
        # Guard against unusual TZ edge cases where next_midnight_utc <= cursor
        if next_midnight_utc <= cursor:
            next_midnight_utc = end
        segment_end = min(end, next_midnight_utc)
        seconds = (segment_end - cursor).total_seconds()
        if seconds > 0:
            buckets[local_day] += seconds
        cursor = segment_end
    return dict(buckets)


def _allocate_integer_seconds(
    fractional_by_day: dict[date, float],
    target_total_seconds: int,
) -> dict[date, int]:
    """Allocate an exact integer total across days using largest-remainder rounding."""
    if target_total_seconds <= 0 or not fractional_by_day:
        return {}

    total_fractional = sum(fractional_by_day.values())
    if total_fractional <= 0:
        first_day = min(fractional_by_day.keys())
        return {first_day: target_total_seconds}

    scale = target_total_seconds / total_fractional
    scaled = {day: secs * scale for day, secs in fractional_by_day.items()}
    floored = {day: int(val) for day, val in scaled.items()}
    remainder = target_total_seconds - sum(floored.values())

    if remainder > 0:
        ranked_days = sorted(
            scaled.keys(),
            key=lambda d: (scaled[d] - floored[d], scaled[d]),
            reverse=True,
        )
        for day in ranked_days[:remainder]:
            floored[day] += 1

    return {day: secs for day, secs in floored.items() if secs > 0}


def split_session_by_local_date(
    session: StudySession,
    pauses: list[Pause],
    local_tz: tzinfo,
    *,
    live_now_utc: datetime | None = None,
    live_active_seconds: int | None = None,
) -> dict[date, int]:
    """Split a session's active seconds across local calendar dates, respecting pauses."""
    effective_end = (
        ensure_utc(session.ended_at_utc)
        if session.ended_at_utc is not None
        else ensure_utc(live_now_utc or session.last_heartbeat_at_utc or session.started_at_utc)
    )
    target_seconds = (
        live_active_seconds
        if (session.status != "closed" and live_active_seconds is not None)
        else session.active_seconds
    )
    if target_seconds <= 0:
        return {}

    active_intervals = compute_active_intervals(session.started_at_utc, effective_end, pauses)
    if not active_intervals:
        start_day = ensure_utc(session.started_at_utc).astimezone(local_tz).date()
        return {start_day: target_seconds}

    fractional_totals: dict[date, float] = defaultdict(float)
    for iv_start, iv_end in active_intervals:
        for day, secs in split_interval_by_local_date(iv_start, iv_end, local_tz).items():
            fractional_totals[day] += secs

    if not fractional_totals:
        start_day = ensure_utc(session.started_at_utc).astimezone(local_tz).date()
        return {start_day: target_seconds}

    return _allocate_integer_seconds(dict(fractional_totals), target_seconds)
