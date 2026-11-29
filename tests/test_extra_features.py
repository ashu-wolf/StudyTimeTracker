"""Tests for Stage 5: CSV export, database backup/restore, and Lecture Mode."""

from __future__ import annotations

import csv
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from study_tracker.clock import FakeClock
from study_tracker.db.backup import BackupError, backup_database, restore_database
from study_tracker.db.connection import Database
from study_tracker.platform.fake import FakePlatformMonitor
from study_tracker.services.auth import AuthService
from study_tracker.services.export import ExportService
from study_tracker.services.reports import ReportService
from study_tracker.services.session_engine import SessionEngine, SessionValidationError


def test_lecture_mode_extends_idle_limit_max_60m_and_lock_still_stops(
    repos, auth_service: AuthService, fake_clock: FakeClock
) -> None:
    monitor = FakePlatformMonitor(fake_clock)
    engine = SessionEngine(
        sessions=repos["sessions"],
        subjects=repos["subjects"],
        settings=repos["settings"],
        auth=auth_service,
        clock=fake_clock,
        platform_monitor=monitor,
    )
    user = auth_service.register("alice", "Password123!", "Password123!")
    auth_service.login("alice", "Password123!")

    # > 60 minutes rejected
    with pytest.raises(SessionValidationError):
        engine.start_session(
            subject_name="Video Lecture",
            lecture_mode=True,
            lecture_idle_limit_seconds=3601,
        )

    sess = engine.start_session(
        subject_name="Video Lecture",
        lecture_mode=True,
        lecture_idle_limit_seconds=2700,  # 45 minutes
    )
    assert sess.lecture_mode is True
    assert sess.lecture_idle_limit_seconds == 2700

    # 30 minutes without input -> still running because Lecture Mode = 45 min
    fake_clock.advance(1800)
    engine.tick()
    assert engine.current_session is not None
    assert engine.live_active_seconds() == 1800

    # Manual stop turns off lecture mode for the next session
    engine.stop_session(reason="manual")
    next_sess = engine.start_session(subject_name="Practice Problems")
    assert next_sess.lecture_mode is False
    assert engine.get_effective_idle_limit_seconds() == 300
    engine.stop_session(reason="manual")

    # Screen lock still stops Lecture Mode immediately
    lec2 = engine.start_session(
        subject_name="Paper Reading",
        lecture_mode=True,
        lecture_idle_limit_seconds=3600,
    )
    fake_clock.advance(100)
    monitor.simulate_input()
    engine.handle_os_lock()
    persisted = repos["sessions"].get_by_id(user.id, lec2.id)
    assert persisted is not None
    assert persisted.end_reason == "lock"
    assert persisted.lecture_mode is True


def test_csv_exports(repos, tmp_path: Path) -> None:
    clock = FakeClock(start_utc=datetime(2026, 11, 15, 9, 0, 0, tzinfo=timezone.utc))
    auth = AuthService(repos["users"], clock)
    user = auth.register("alice", "Password123!", "Password123!")
    auth.login("alice", "Password123!")
    engine = SessionEngine(
        sessions=repos["sessions"],
        subjects=repos["subjects"],
        settings=repos["settings"],
        auth=auth,
        clock=clock,
    )
    engine.start_session(subject_name="Math", topic="Integrals")
    clock.advance(3600)
    engine.stop_session(reason="manual")

    reports = ReportService(sessions=repos["sessions"], goals=repos["goals"], users=repos["users"], clock=clock)
    daily = reports.get_daily_report(user.id, date(2026, 11, 15))
    monthly = reports.get_monthly_report(user.id, 2026, 11)

    exporter = ExportService(repos["sessions"], clock)
    sess_csv = exporter.export_sessions_csv(user.id, tmp_path / "sessions.csv")
    daily_csv = exporter.export_daily_report_csv(daily, tmp_path / "daily.csv")
    monthly_csv = exporter.export_monthly_report_csv(monthly, tmp_path / "monthly.csv")

    with sess_csv.open(encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    assert rows[0][1] == "Subject"
    assert rows[1][1] == "Math"
    assert rows[1][6] == "3600"

    assert "Daily Study Report" in daily_csv.read_text(encoding="utf-8")
    assert "Monthly Study Report" in monthly_csv.read_text(encoding="utf-8")


def test_database_backup_and_restore(db: Database, repos, tmp_path: Path) -> None:
    clock = FakeClock(start_utc=datetime(2026, 11, 15, 12, 0, 0, tzinfo=timezone.utc))
    auth = AuthService(repos["users"], clock)
    user = auth.register("alice", "Password123!", "Password123!")
    repos["subjects"].create(user.id, "Physics", clock.now_utc())

    backup_file = tmp_path / "backup.db"
    backup_database(db, backup_file)
    assert backup_file.exists()

    # Mutate live DB after backup
    repos["subjects"].create(user.id, "TemporarySubject", clock.now_utc())
    assert len(repos["subjects"].list_for_user(user.id)) == 2

    # Invalid file rejected safely
    bad_file = tmp_path / "not_a_db.db"
    bad_file.write_text("corrupt data", encoding="utf-8")
    with pytest.raises(BackupError):
        restore_database(db, bad_file)

    # Restore valid backup -> TemporarySubject disappears
    restore_database(db, backup_file)
    restored_subjects = repos["subjects"].list_for_user(user.id)
    assert [s.name for s in restored_subjects] == ["Physics"]
