"""Daily and monthly study reports, streaks, goal tracking, and projections."""

from __future__ import annotations

import calendar
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone, tzinfo

from study_tracker.clock import Clock
from study_tracker.db.repositories import GoalRepository, SessionRepository, UserRepository
from study_tracker.services.time_splitter import split_session_by_local_date


@dataclass(frozen=True, slots=True)
class DailySessionItem:
    session_id: int
    subject_id: int
    subject_name: str
    topic: str | None
    notes: str | None
    started_at_local: datetime
    ended_at_local: datetime | None
    seconds_on_date: int
    total_session_active_seconds: int
    status: str
    end_reason: str | None
    entry_type: str
    is_edited: bool
    lecture_mode: bool


@dataclass(frozen=True, slots=True)
class DailyReport:
    target_date: date
    total_seconds: int
    by_subject_seconds: dict[str, int]
    sessions: list[DailySessionItem]
    daily_goal_seconds: int
    goal_progress_ratio: float
    goal_remaining_seconds: int
    goal_met: bool


@dataclass(frozen=True, slots=True)
class MonthlyReport:
    year: int
    month: int
    days_in_month: int
    total_seconds: int
    by_subject_seconds: dict[str, int]
    daily_totals: list[tuple[date, int]]
    days_studied: int
    current_streak_days: int
    avg_per_calendar_day_seconds: float
    avg_per_studied_day_seconds: float
    projected_month_seconds: int | None
    projection_note: str | None
    projected_7day_seconds: int | None
    projection_7day_note: str | None
    monthly_goal_seconds: int
    on_track: bool
    hours_per_day_needed: float


class ReportService:
    """Computes local-calendar daily and monthly reports from UTC session data."""

    def __init__(
        self,
        *,
        sessions: SessionRepository,
        goals: GoalRepository,
        users: UserRepository,
        clock: Clock,
    ) -> None:
        self._sessions = sessions
        self._goals = goals
        self._users = users
        self._clock = clock

    def get_daily_report(
        self,
        user_id: int,
        target_date: date,
        *,
        live_session_id: int | None = None,
        live_active_seconds: int | None = None,
    ) -> DailyReport:
        local_tz = self._clock.local_tz()
        now_utc = self._clock.now_utc()

        start_utc, end_utc = self._local_date_range_utc(target_date, target_date, local_tz)
        # Expand query slightly for sessions starting earlier/ending later
        sessions = self._sessions.list_for_user(
            user_id,
            start_utc=start_utc - timedelta(days=1),
            end_utc=end_utc + timedelta(days=1),
            include_open=True,
        )
        pauses_map = self._sessions.list_pauses_for_sessions([s.id for s in sessions])

        total_seconds = 0
        by_subject: dict[str, int] = defaultdict(int)
        items: list[DailySessionItem] = []

        for sess in sessions:
            is_live = live_session_id is not None and sess.id == live_session_id and sess.status != "closed"
            per_day = split_session_by_local_date(
                sess,
                pauses_map.get(sess.id, []),
                local_tz,
                live_now_utc=now_utc if is_live else None,
                live_active_seconds=live_active_seconds if is_live else None,
            )
            secs_on_date = per_day.get(target_date, 0)
            # Also show 0-second sessions that started on target_date if closed/live
            started_local_date = sess.started_at_utc.astimezone(local_tz).date()
            if secs_on_date == 0 and started_local_date != target_date:
                continue

            total_seconds += secs_on_date
            by_subject[sess.subject_name] += secs_on_date
            items.append(
                DailySessionItem(
                    session_id=sess.id,
                    subject_id=sess.subject_id,
                    subject_name=sess.subject_name,
                    topic=sess.topic,
                    notes=sess.notes,
                    started_at_local=sess.started_at_utc.astimezone(local_tz),
                    ended_at_local=sess.ended_at_utc.astimezone(local_tz) if sess.ended_at_utc else None,
                    seconds_on_date=secs_on_date,
                    total_session_active_seconds=(
                        live_active_seconds if (is_live and live_active_seconds is not None) else sess.active_seconds
                    ),
                    status=sess.status,
                    end_reason=sess.end_reason,
                    entry_type=sess.entry_type,
                    is_edited=sess.is_edited,
                    lecture_mode=sess.lecture_mode,
                )
            )

        sorted_subjects = dict(sorted(by_subject.items(), key=lambda kv: (-kv[1], kv[0].lower())))
        goal = self._goals.get_for_user(user_id)
        daily_goal = goal.daily_target_seconds
        ratio = (total_seconds / daily_goal) if daily_goal > 0 else 1.0
        remaining = max(0, daily_goal - total_seconds)
        goal_met = total_seconds >= daily_goal if daily_goal > 0 else True

        return DailyReport(
            target_date=target_date,
            total_seconds=total_seconds,
            by_subject_seconds=sorted_subjects,
            sessions=items,
            daily_goal_seconds=daily_goal,
            goal_progress_ratio=ratio,
            goal_remaining_seconds=remaining,
            goal_met=goal_met,
        )

    def get_monthly_report(
        self,
        user_id: int,
        year: int,
        month: int,
        *,
        live_session_id: int | None = None,
        live_active_seconds: int | None = None,
    ) -> MonthlyReport:
        local_tz = self._clock.local_tz()
        now_utc = self._clock.now_utc()
        today_local = now_utc.astimezone(local_tz).date()
        user = self._users.get_by_id(user_id)
        assert user is not None
        account_created_local = user.created_at_utc.astimezone(local_tz).date()

        days_in_month = calendar.monthrange(year, month)[1]
        month_start = date(year, month, 1)
        month_end = date(year, month, days_in_month)

        # Fetch sessions covering the month + prior 7 days (for 7-day average across month boundary)
        fetch_start = month_start - timedelta(days=8)
        start_utc, end_utc = self._local_date_range_utc(fetch_start, month_end, local_tz)
        sessions = self._sessions.list_for_user(
            user_id,
            start_utc=start_utc - timedelta(days=1),
            end_utc=end_utc + timedelta(days=1),
            include_open=True,
        )
        pauses_map = self._sessions.list_pauses_for_sessions([s.id for s in sessions])

        day_totals_map: dict[date, int] = defaultdict(int)
        by_subject: dict[str, int] = defaultdict(int)

        for sess in sessions:
            is_live = live_session_id is not None and sess.id == live_session_id and sess.status != "closed"
            per_day = split_session_by_local_date(
                sess,
                pauses_map.get(sess.id, []),
                local_tz,
                live_now_utc=now_utc if is_live else None,
                live_active_seconds=live_active_seconds if is_live else None,
            )
            for d, secs in per_day.items():
                day_totals_map[d] += secs
                if month_start <= d <= month_end:
                    by_subject[sess.subject_name] += secs

        daily_totals = [
            (date(year, month, day_num), day_totals_map.get(date(year, month, day_num), 0))
            for day_num in range(1, days_in_month + 1)
        ]
        total_seconds = sum(secs for _, secs in daily_totals)
        days_studied = sum(1 for _, secs in daily_totals if secs > 0)
        sorted_subjects = dict(sorted(by_subject.items(), key=lambda kv: (-kv[1], kv[0].lower())))

        # Streak calculation across all dates up to today_local
        streak = self._compute_current_streak(user_id, today_local, local_tz, now_utc, live_session_id, live_active_seconds)

        # Calendar-day and studied-day averages
        is_current_month = (year == today_local.year and month == today_local.month)
        is_past_month = (year, month) < (today_local.year, today_local.month)
        if is_past_month:
            start_bound = max(month_start, account_created_local) if account_created_local <= month_end else month_start
            elapsed_calendar_days = max(1, (month_end - start_bound).days + 1)
        elif is_current_month:
            start_bound = max(month_start, account_created_local)
            elapsed_calendar_days = max(1, (today_local - start_bound).days + 1)
        else:
            elapsed_calendar_days = 0

        avg_calendar = (total_seconds / elapsed_calendar_days) if elapsed_calendar_days > 0 else 0.0
        avg_studied = (total_seconds / days_studied) if days_studied > 0 else 0.0

        # Projections
        projected_month: int | None
        proj_note: str | None = None
        projected_7day: int | None
        proj_7day_note: str | None = None

        if is_past_month:
            projected_month = total_seconds
            projected_7day = total_seconds
        elif not is_current_month:
            projected_month = None
            proj_note = "Month has not started yet"
            projected_7day = None
            proj_7day_note = "Month has not started yet"
        else:
            projected_month, proj_note = self._compute_monthly_projection(
                year=year,
                month=month,
                days_in_month=days_in_month,
                today_local=today_local,
                account_created_local=account_created_local,
                day_totals_map=day_totals_map,
                total_so_far=total_seconds,
            )
            projected_7day, proj_7day_note = self._compute_7day_projection(
                year=year,
                month=month,
                days_in_month=days_in_month,
                today_local=today_local,
                account_created_local=account_created_local,
                day_totals_map=day_totals_map,
                total_so_far=total_seconds,
            )

        goal = self._goals.get_for_user(user_id)
        monthly_goal = goal.monthly_target_seconds
        remaining_goal_seconds = max(0, monthly_goal - total_seconds)

        if is_current_month:
            days_left_incl_today = max(1, days_in_month - today_local.day + 1)
            hours_needed = (remaining_goal_seconds / 3600.0) / days_left_incl_today
        elif is_past_month:
            hours_needed = 0.0
        else:
            hours_needed = (monthly_goal / 3600.0) / days_in_month

        if monthly_goal <= 0 or total_seconds >= monthly_goal:
            on_track = True
        elif projected_month is not None:
            on_track = projected_month >= monthly_goal
        else:
            # 1st of month / day 1 of account: check pace against daily pro-rata target
            expected_day1 = monthly_goal / days_in_month
            on_track = total_seconds >= expected_day1

        return MonthlyReport(
            year=year,
            month=month,
            days_in_month=days_in_month,
            total_seconds=total_seconds,
            by_subject_seconds=sorted_subjects,
            daily_totals=daily_totals,
            days_studied=days_studied,
            current_streak_days=streak,
            avg_per_calendar_day_seconds=avg_calendar,
            avg_per_studied_day_seconds=avg_studied,
            projected_month_seconds=projected_month,
            projection_note=proj_note,
            projected_7day_seconds=projected_7day,
            projection_7day_note=proj_7day_note,
            monthly_goal_seconds=monthly_goal,
            on_track=on_track,
            hours_per_day_needed=hours_needed,
        )

    @staticmethod
    def _compute_monthly_projection(
        *,
        year: int,
        month: int,
        days_in_month: int,
        today_local: date,
        account_created_local: date,
        day_totals_map: dict[date, int],
        total_so_far: int,
    ) -> tuple[int | None, str | None]:
        month_start = date(year, month, 1)
        is_mid_month_account = (
            account_created_local.year == year
            and account_created_local.month == month
            and account_created_local.day > 1
        )

        if today_local.day == 1 or (is_mid_month_account and today_local <= account_created_local):
            return None, "Not enough data yet"

        yesterday = today_local - timedelta(days=1)
        if is_mid_month_account:
            elapsed_start = account_created_local
            days_elapsed = (yesterday - elapsed_start).days + 1
            total_through_yesterday = sum(
                day_totals_map.get(elapsed_start + timedelta(days=i), 0)
                for i in range(days_elapsed)
            )
            average = total_through_yesterday / days_elapsed
            days_remaining_incl_today = days_in_month - today_local.day + 1
            projected = round(total_through_yesterday + (average * days_remaining_incl_today))
            return max(projected, total_so_far), None

        days_elapsed = today_local.day - 1
        total_through_yesterday = sum(
            day_totals_map.get(month_start + timedelta(days=i), 0)
            for i in range(days_elapsed)
        )
        average = total_through_yesterday / days_elapsed
        projected = round(average * days_in_month)
        return max(projected, total_so_far), None

    @staticmethod
    def _compute_7day_projection(
        *,
        year: int,
        month: int,
        days_in_month: int,
        today_local: date,
        account_created_local: date,
        day_totals_map: dict[date, int],
        total_so_far: int,
    ) -> tuple[int | None, str | None]:
        yesterday = today_local - timedelta(days=1)
        if yesterday < account_created_local:
            return None, "Not enough data yet"

        window_start = max(account_created_local, today_local - timedelta(days=7))
        window_days = (yesterday - window_start).days + 1
        window_total = sum(
            day_totals_map.get(window_start + timedelta(days=i), 0)
            for i in range(window_days)
        )
        avg_7day = window_total / window_days
        remaining_days_after_today = days_in_month - today_local.day
        projected = round(total_so_far + (avg_7day * remaining_days_after_today))
        return max(projected, total_so_far), None

    def _compute_current_streak(
        self,
        user_id: int,
        today_local: date,
        local_tz: tzinfo,
        now_utc: datetime,
        live_session_id: int | None,
        live_active_seconds: int | None,
    ) -> int:
        all_sessions = self._sessions.list_for_user(user_id, include_open=True)
        if not all_sessions:
            return 0
        pauses_map = self._sessions.list_pauses_for_sessions([s.id for s in all_sessions])
        studied_dates: set[date] = set()
        for sess in all_sessions:
            is_live = live_session_id is not None and sess.id == live_session_id and sess.status != "closed"
            per_day = split_session_by_local_date(
                sess,
                pauses_map.get(sess.id, []),
                local_tz,
                live_now_utc=now_utc if is_live else None,
                live_active_seconds=live_active_seconds if is_live else None,
            )
            for d, secs in per_day.items():
                if secs > 0 and d <= today_local:
                    studied_dates.add(d)

        if not studied_dates:
            return 0

        cursor = today_local if today_local in studied_dates else (today_local - timedelta(days=1))
        streak = 0
        while cursor in studied_dates:
            streak += 1
            cursor -= timedelta(days=1)
        return streak

    @staticmethod
    def _local_date_range_utc(
        start_local_date: date,
        end_local_date: date,
        local_tz: tzinfo,
    ) -> tuple[datetime, datetime]:
        start_utc = datetime.combine(start_local_date, time(0, 0, 0), tzinfo=local_tz).astimezone(timezone.utc)
        end_utc = datetime.combine(
            end_local_date + timedelta(days=1),
            time(0, 0, 0),
            tzinfo=local_tz,
        ).astimezone(timezone.utc)
        return start_utc, end_utc
