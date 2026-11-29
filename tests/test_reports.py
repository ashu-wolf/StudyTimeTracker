"""Tests for Stage 4: Daily & monthly reports, streaks, leap years, 1st-of-month, mid-month, and 7-day projections."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from study_tracker.clock import FakeClock
from study_tracker.services.auth import AuthService
from study_tracker.services.reports import ReportService


def _log_closed_session(repos, user_id: int, subject_name: str, start_utc: datetime, duration_seconds: int, end_reason: str = "manual"):
    subj = repos["subjects"].get_or_create(user_id, subject_name, start_utc)
    end_utc = start_utc + timedelta(seconds=duration_seconds)
    sess = repos["sessions"].create_active(
        user_id=user_id,
        subject_id=subj.id,
        topic=None,
        notes=None,
        started_at_utc=start_utc,
        lecture_mode=False,
        lecture_idle_limit_seconds=None,
        now_utc=start_utc,
    )
    return repos["sessions"].close_session(
        session_id=sess.id,
        ended_at_utc=end_utc,
        active_seconds=duration_seconds,
        end_reason=end_reason,
        now_utc=end_utc,
    )


def test_daily_report_and_past_date_history(repos) -> None:
    clock = FakeClock(start_utc=datetime(2026, 11, 10, 10, 0, 0, tzinfo=timezone.utc))
    auth = AuthService(repos["users"], clock)
    user = auth.register("alice", "Password123!", "Password123!")
    repos["goals"].upsert(user.id, daily_target_seconds=7200, monthly_target_seconds=108000, now_utc=clock.now_utc())

    _log_closed_session(repos, user.id, "Math", datetime(2026, 11, 8, 9, 0, tzinfo=timezone.utc), 3600, "manual")
    _log_closed_session(repos, user.id, "Physics", datetime(2026, 11, 8, 14, 0, tzinfo=timezone.utc), 1800, "idle")
    _log_closed_session(repos, user.id, "Math", datetime(2026, 11, 10, 8, 0, tzinfo=timezone.utc), 7200, "manual")

    reports = ReportService(sessions=repos["sessions"], goals=repos["goals"], users=repos["users"], clock=clock)

    nov8 = reports.get_daily_report(user.id, date(2026, 11, 8))
    assert nov8.total_seconds == 5400
    assert nov8.by_subject_seconds == {"Math": 3600, "Physics": 1800}
    assert len(nov8.sessions) == 2
    assert [s.end_reason for s in nov8.sessions] == ["manual", "idle"]
    assert nov8.goal_met is False
    assert nov8.goal_remaining_seconds == 1800

    nov10 = reports.get_daily_report(user.id, date(2026, 11, 10))
    assert nov10.total_seconds == 7200
    assert nov10.goal_met is True
    assert nov10.goal_remaining_seconds == 0


def test_monthly_projection_first_of_month_shows_not_enough_data(repos) -> None:
    # Account created in October; viewing Nov 1
    clock = FakeClock(start_utc=datetime(2026, 10, 20, 9, 0, 0, tzinfo=timezone.utc))
    auth = AuthService(repos["users"], clock)
    user = auth.register("alice", "Password123!", "Password123!")

    _log_closed_session(repos, user.id, "Math", datetime(2026, 10, 31, 9, 0, tzinfo=timezone.utc), 3600)
    clock.set_utc(datetime(2026, 11, 1, 12, 0, 0, tzinfo=timezone.utc))
    _log_closed_session(repos, user.id, "Math", datetime(2026, 11, 1, 10, 0, tzinfo=timezone.utc), 3600)

    reports = ReportService(sessions=repos["sessions"], goals=repos["goals"], users=repos["users"], clock=clock)
    rep = reports.get_monthly_report(user.id, 2026, 11)
    assert rep.projected_month_seconds is None
    assert rep.projection_note == "Not enough data yet"
    assert rep.total_seconds == 3600


def test_monthly_projection_standard_and_leap_year(repos) -> None:
    # Account created Jan 2024; checking Feb 2024 (leap year = 29 days) on Feb 11
    clock = FakeClock(start_utc=datetime(2024, 1, 1, 9, 0, 0, tzinfo=timezone.utc))
    auth = AuthService(repos["users"], clock)
    user = auth.register("alice", "Password123!", "Password123!")
    repos["goals"].upsert(user.id, daily_target_seconds=7200, monthly_target_seconds=50 * 3600, now_utc=clock.now_utc())

    # Study 2h/day for days 1..5 (10h total) and 0h on days 6..10 -> 10h over 10 elapsed days = 1h/day
    for d in range(1, 6):
        _log_closed_session(repos, user.id, "CS", datetime(2024, 2, d, 10, 0, tzinfo=timezone.utc), 7200)

    # On Feb 11, log 1h today
    clock.set_utc(datetime(2024, 2, 11, 15, 0, tzinfo=timezone.utc))
    _log_closed_session(repos, user.id, "CS", datetime(2024, 2, 11, 12, 0, tzinfo=timezone.utc), 3600)

    reports = ReportService(sessions=repos["sessions"], goals=repos["goals"], users=repos["users"], clock=clock)
    feb2024 = reports.get_monthly_report(user.id, 2024, 2)

    assert feb2024.days_in_month == 29
    assert feb2024.days_studied == 6
    assert feb2024.total_seconds == 11 * 3600
    # Standard projection = (10h / 10 days) * 29 days = 29h = 104400s
    assert feb2024.projected_month_seconds == 29 * 3600

    # 7-day projection on Feb 11: last 7 completed days are Feb 4..Feb 10:
    # Feb 4 = 2h, Feb 5 = 2h, Feb 6..10 = 0h -> 4h / 7 days; remaining days after Feb 11 = 29 - 11 = 18
    # total_so_far (11h) + (4h / 7) * 18 = 11*3600 + round(14400 / 7 * 18) = 39600 + 37029 = 76629
    expected_7d = 11 * 3600 + round((4 * 3600 / 7) * 18)
    assert feb2024.projected_7day_seconds == expected_7d

    # Non-leap Feb 2025 has 28 days
    feb2025 = reports.get_monthly_report(user.id, 2025, 2)
    assert feb2025.days_in_month == 28


def test_mid_month_account_projection_and_floor_at_logged_time(repos) -> None:
    # Account created Nov 10.
    clock = FakeClock(start_utc=datetime(2026, 11, 10, 9, 0, 0, tzinfo=timezone.utc))
    auth = AuthService(repos["users"], clock)
    user = auth.register("alice", "Password123!", "Password123!")

    reports = ReportService(sessions=repos["sessions"], goals=repos["goals"], users=repos["users"], clock=clock)

    # On creation day (Nov 10) -> Not enough data yet
    day1 = reports.get_monthly_report(user.id, 2026, 11)
    assert day1.projected_month_seconds is None
    assert day1.projection_note == "Not enough data yet"

    # Log 2h on Nov 10, 4h on Nov 11 -> 6h over 2 elapsed days (Nov 10, 11) = 3h/day
    _log_closed_session(repos, user.id, "Bio", datetime(2026, 11, 10, 10, 0, tzinfo=timezone.utc), 2 * 3600)
    _log_closed_session(repos, user.id, "Bio", datetime(2026, 11, 11, 10, 0, tzinfo=timezone.utc), 4 * 3600)

    # On Nov 12, remaining days incl today = 30 - 12 + 1 = 19 days.
    # Projected = 6h + (3h * 19) = 63h.
    clock.set_utc(datetime(2026, 11, 12, 12, 0, 0, tzinfo=timezone.utc))
    rep = reports.get_monthly_report(user.id, 2026, 11)
    assert rep.projected_month_seconds == 63 * 3600

    # Now test floor: if on Nov 12 user logs 100h (more than 63h), projection >= total_so_far
    _log_closed_session(repos, user.id, "Bio", datetime(2026, 11, 12, 1, 0, tzinfo=timezone.utc), 100 * 3600)
    rep_floored = reports.get_monthly_report(user.id, 2026, 11)
    assert rep_floored.projected_month_seconds == rep_floored.total_seconds


def test_streak_and_on_track_hours_needed(repos) -> None:
    clock = FakeClock(start_utc=datetime(2026, 10, 1, 9, 0, 0, tzinfo=timezone.utc))
    auth = AuthService(repos["users"], clock)
    user = auth.register("alice", "Password123!", "Password123!")
    repos["goals"].upsert(user.id, daily_target_seconds=3600, monthly_target_seconds=30 * 3600, now_utc=clock.now_utc())

    # 4-day streak crossing Oct 30, Oct 31, Nov 1, Nov 2 (2h/day)
    _log_closed_session(repos, user.id, "Lang", datetime(2026, 10, 30, 10, 0, tzinfo=timezone.utc), 7200)
    _log_closed_session(repos, user.id, "Lang", datetime(2026, 10, 31, 10, 0, tzinfo=timezone.utc), 7200)
    _log_closed_session(repos, user.id, "Lang", datetime(2026, 11, 1, 10, 0, tzinfo=timezone.utc), 7200)
    _log_closed_session(repos, user.id, "Lang", datetime(2026, 11, 2, 10, 0, tzinfo=timezone.utc), 7200)

    clock.set_utc(datetime(2026, 11, 2, 18, 0, 0, tzinfo=timezone.utc))
    reports = ReportService(sessions=repos["sessions"], goals=repos["goals"], users=repos["users"], clock=clock)
    rep = reports.get_monthly_report(user.id, 2026, 11)

    assert rep.current_streak_days == 4
    assert rep.on_track is True  # 2h on Nov 1 -> 60h projected >= 30h goal
    # Remaining goal: 30h - 4h = 26h over 29 days (Nov 2..Nov 30)
    assert abs(rep.hours_per_day_needed - (26.0 / 29.0)) < 1e-6
