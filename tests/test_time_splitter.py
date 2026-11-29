"""Tests for pause-aware midnight, month-end, and timezone splitting."""

from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from study_tracker.db.models import Pause, StudySession
from study_tracker.services.time_splitter import split_session_by_local_date


def _make_session(
    started: datetime,
    ended: datetime,
    active_seconds: int,
    *,
    status: str = "closed",
) -> StudySession:
    return StudySession(
        id=1,
        user_id=1,
        subject_id=1,
        subject_name="Math",
        topic=None,
        notes=None,
        started_at_utc=started,
        ended_at_utc=ended,
        active_seconds=active_seconds,
        status=status,
        end_reason="manual",
        entry_type="tracked",
        is_edited=False,
        lecture_mode=False,
        lecture_idle_limit_seconds=None,
        last_heartbeat_at_utc=ended,
        created_at_utc=started,
        updated_at_utc=ended,
    )


def test_split_across_local_midnight_with_non_utc_timezone() -> None:
    # Asia/Kolkata is UTC+05:30.
    # 2026-11-15 18:00 UTC = 2026-11-15 23:30 IST
    # 2026-11-15 19:00 UTC = 2026-11-16 00:30 IST
    ist = ZoneInfo("Asia/Kolkata")
    start = datetime(2026, 11, 15, 18, 0, 0, tzinfo=timezone.utc)
    end = datetime(2026, 11, 15, 19, 0, 0, tzinfo=timezone.utc)
    sess = _make_session(start, end, 3600)

    buckets = split_session_by_local_date(sess, [], ist)
    assert buckets == {
        date(2026, 11, 15): 1800,
        date(2026, 11, 16): 1800,
    }


def test_split_across_month_boundary_and_leap_day() -> None:
    # 2024-02-29 23:30 UTC -> 2024-03-01 00:45 UTC (leap year Feb 29 -> Mar 1)
    start = datetime(2024, 2, 29, 23, 30, 0, tzinfo=timezone.utc)
    end = datetime(2024, 3, 1, 0, 45, 0, tzinfo=timezone.utc)
    sess = _make_session(start, end, 4500)

    buckets = split_session_by_local_date(sess, [], timezone.utc)
    assert buckets == {
        date(2024, 2, 29): 1800,
        date(2024, 3, 1): 2700,
    }


def test_split_respects_pause_spanning_midnight() -> None:
    # Study 23:40 -> 23:50 (10m active), pause 23:50 -> 00:10 (20m paused), study 00:10 -> 00:30 (20m active)
    start = datetime(2026, 11, 30, 23, 40, 0, tzinfo=timezone.utc)
    pause_start = datetime(2026, 11, 30, 23, 50, 0, tzinfo=timezone.utc)
    pause_end = datetime(2026, 12, 1, 0, 10, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 1, 0, 30, 0, tzinfo=timezone.utc)

    sess = _make_session(start, end, 1800)
    pause = Pause(id=1, session_id=1, started_at_utc=pause_start, ended_at_utc=pause_end, duration_seconds=1200)

    buckets = split_session_by_local_date(sess, [pause], timezone.utc)
    assert buckets == {
        date(2026, 11, 30): 600,
        date(2026, 12, 1): 1200,
    }
