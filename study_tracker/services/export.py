"""CSV export service for study sessions, daily reports, and monthly reports."""

from __future__ import annotations

import csv
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from study_tracker.clock import Clock
from study_tracker.db.repositories import SessionRepository
from study_tracker.services.reports import DailyReport, MonthlyReport


def format_duration_hms(total_seconds: int) -> str:
    secs = max(0, int(total_seconds))
    hours, rem = divmod(secs, 3600)
    minutes, seconds = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


class ExportService:
    """Exports sessions and daily/monthly reports to UTF-8 CSV files."""

    def __init__(self, sessions: SessionRepository, clock: Clock) -> None:
        self._sessions = sessions
        self._clock = clock

    def export_sessions_csv(
        self,
        user_id: int,
        output_path: Path,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> Path:
        local_tz = self._clock.local_tz()
        start_utc = (
            datetime.combine(start_date, time(0, 0, 0), tzinfo=local_tz).astimezone(timezone.utc)
            if start_date
            else None
        )
        end_utc = (
            datetime.combine(end_date + timedelta(days=1), time(0, 0, 0), tzinfo=local_tz).astimezone(timezone.utc)
            if end_date
            else None
        )
        sessions = self._sessions.list_for_user(
            user_id,
            start_utc=start_utc,
            end_utc=end_utc,
            include_open=False,
        )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow([
                "Session ID",
                "Subject",
                "Topic",
                "Notes",
                "Started (Local)",
                "Ended (Local)",
                "Active Seconds",
                "Active Duration",
                "End Reason",
                "Entry Type",
                "Edited",
                "Lecture Mode",
            ])
            for s in sessions:
                writer.writerow([
                    s.id,
                    s.subject_name,
                    s.topic or "",
                    s.notes or "",
                    s.started_at_utc.astimezone(local_tz).strftime("%Y-%m-%d %H:%M:%S"),
                    s.ended_at_utc.astimezone(local_tz).strftime("%Y-%m-%d %H:%M:%S") if s.ended_at_utc else "",
                    s.active_seconds,
                    format_duration_hms(s.active_seconds),
                    s.end_reason or "",
                    s.entry_type,
                    "Yes" if s.is_edited else "No",
                    "Yes" if s.lecture_mode else "No",
                ])
        return output_path

    def export_daily_report_csv(self, report: DailyReport, output_path: Path) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(["Daily Study Report", report.target_date.isoformat()])
            writer.writerow(["Total Active Seconds", report.total_seconds])
            writer.writerow(["Total Duration", format_duration_hms(report.total_seconds)])
            writer.writerow(["Daily Goal Duration", format_duration_hms(report.daily_goal_seconds)])
            writer.writerow(["Goal Met", "Yes" if report.goal_met else "No"])
            writer.writerow([])
            writer.writerow(["Subject", "Seconds", "Duration"])
            for subj, secs in report.by_subject_seconds.items():
                writer.writerow([subj, secs, format_duration_hms(secs)])
            writer.writerow([])
            writer.writerow([
                "Session ID",
                "Subject",
                "Topic",
                "Started (Local)",
                "Ended (Local)",
                "Seconds on Date",
                "End Reason",
                "Entry Type",
                "Edited",
            ])
            for item in report.sessions:
                writer.writerow([
                    item.session_id,
                    item.subject_name,
                    item.topic or "",
                    item.started_at_local.strftime("%Y-%m-%d %H:%M:%S"),
                    item.ended_at_local.strftime("%Y-%m-%d %H:%M:%S") if item.ended_at_local else "",
                    item.seconds_on_date,
                    item.end_reason or "",
                    item.entry_type,
                    "Yes" if item.is_edited else "No",
                ])
        return output_path

    def export_monthly_report_csv(self, report: MonthlyReport, output_path: Path) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(["Monthly Study Report", f"{report.year:04d}-{report.month:02d}"])
            writer.writerow(["Total Duration", format_duration_hms(report.total_seconds)])
            writer.writerow(["Days Studied", report.days_studied])
            writer.writerow(["Current Streak (Days)", report.current_streak_days])
            writer.writerow(["Average per Calendar Day", format_duration_hms(int(report.avg_per_calendar_day_seconds))])
            writer.writerow(["Average per Studied Day", format_duration_hms(int(report.avg_per_studied_day_seconds))])
            writer.writerow([
                "Projected Month Total",
                format_duration_hms(report.projected_month_seconds)
                if report.projected_month_seconds is not None
                else (report.projection_note or "Not enough data yet"),
            ])
            writer.writerow([
                "7-Day Projected Total",
                format_duration_hms(report.projected_7day_seconds)
                if report.projected_7day_seconds is not None
                else (report.projection_7day_note or "Not enough data yet"),
            ])
            writer.writerow(["Monthly Goal", format_duration_hms(report.monthly_goal_seconds)])
            writer.writerow(["On Track", "Yes" if report.on_track else "No"])
            writer.writerow(["Hours/Day Needed", f"{report.hours_per_day_needed:.2f}"])
            writer.writerow([])
            writer.writerow(["Subject", "Seconds", "Duration"])
            for subj, secs in report.by_subject_seconds.items():
                writer.writerow([subj, secs, format_duration_hms(secs)])
            writer.writerow([])
            writer.writerow(["Date", "Active Seconds", "Duration"])
            for d, secs in report.daily_totals:
                writer.writerow([d.isoformat(), secs, format_duration_hms(secs)])
        return output_path
