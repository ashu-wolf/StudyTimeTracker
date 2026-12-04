"""Headless PySide6 UI smoke tests using offscreen platform."""

from __future__ import annotations

import os
from datetime import datetime, timezone

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from study_tracker.clock import FakeClock
from study_tracker.db.connection import Database
from study_tracker.platform.fake import FakePlatformMonitor, FakeSingleInstanceLock
from study_tracker.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_main_window_bootstraps_and_handles_login_timer_and_os_lock(qapp, tmp_path) -> None:
    clock = FakeClock(start_utc=datetime(2026, 11, 15, 9, 0, 0, tzinfo=timezone.utc))
    db = Database(tmp_path / "ui_test.db")
    db.initialize()
    monitor = FakePlatformMonitor(clock)
    lock = FakeSingleInstanceLock()
    assert lock.acquire() is True

    win = MainWindow(
        db=db,
        clock=clock,
        platform_monitor=monitor,
        instance_lock=lock,
        enable_tray=False,
    )
    try:
        # Initially on LoginView
        assert win._stack.currentWidget() is win._login_view

        # Verify LoginView Reset Password flow works via UI widgets
        win._auth.register("alice", "Password123!", "Password123!")
        win._login_view._switch_mode(2)
        win._login_view._reset_user.setText("alice")
        win._login_view._reset_new_pass.setText("ResetPass123!")
        win._login_view._reset_confirm_pass.setText("ResetPass123!")
        win._login_view._handle_reset_password()
        assert win._login_view._stack.currentIndex() == 0

        # Login with new reset password + UI refresh
        result = win._auth.login("alice", "ResetPass123!")
        win._tracker_view.set_username(result.user.username)
        win._stack.setCurrentWidget(win._tracker_view)

        sess = win._engine.start_session(subject_name="Physics", topic="Optics")
        clock.advance(120)
        monitor.simulate_input()
        win._refresh_tracker()
        assert win._tracker_view._timer_label.text() == "00:02:00"

        # Trigger lock through queued Qt bridge -> processEvents twice (lock -> auto_logout)
        win._bridge.emit_os_lock()
        qapp.processEvents()
        qapp.processEvents()

        persisted = win._sessions_repo.get_by_id(result.user.id, sess.id)
        assert persisted is not None
        assert persisted.status == "closed"
        assert persisted.end_reason == "lock"
        assert win._stack.currentWidget() is win._login_view
    finally:
        win._force_quit = True
        win._shutdown_cleanly()
        win.close()
