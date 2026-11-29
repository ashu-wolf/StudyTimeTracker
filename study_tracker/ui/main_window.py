"""Main PySide6 application window, system tray icon, timer tick loop, and OS event wiring."""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent, QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QMenu,
    QMessageBox,
    QStackedWidget,
    QSystemTrayIcon,
    QWidget,
)

from study_tracker.clock import Clock
from study_tracker.config import APP_DISPLAY_NAME, resource_path
from study_tracker.db.connection import Database
from study_tracker.db.repositories import (
    AuditRepository,
    GoalRepository,
    SessionRepository,
    SettingsRepository,
    SubjectRepository,
    UserRepository,
)
from study_tracker.platform.base import PlatformMonitor, SingleInstanceLock
from study_tracker.services.auth import AuthService, LoginResult
from study_tracker.services.export import ExportService, format_duration_hms
from study_tracker.services.reports import ReportService
from study_tracker.services.session_editor import SessionEditorService
from study_tracker.services.session_engine import SessionClosedEvent, SessionEngine, SessionError
from study_tracker.ui.login_view import LoginView
from study_tracker.ui.qt_bridge import AppEventBridge
from study_tracker.ui.reports_view import ReportsView
from study_tracker.ui.settings_dialog import SettingsDialog
from study_tracker.ui.subject_prompt import SubjectPromptDialog
from study_tracker.ui.tracker_view import TrackerView

logger = logging.getLogger("study_tracker.ui.main_window")


def build_tray_icon() -> QIcon:
    """Load the bundled application icon, or fall back to an in-memory vector clock icon."""
    icon_path = resource_path("assets/icons/app.ico")
    if icon_path.exists():
        icon = QIcon(str(icon_path))
        if not icon.isNull():
            return icon

    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#2563eb"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawEllipse(4, 4, 56, 56)

    painter.setPen(QPen(QColor("#ffffff"), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawLine(32, 32, 32, 16)
    painter.drawLine(32, 32, 44, 38)
    painter.end()
    return QIcon(pixmap)


class MainWindow(QMainWindow):
    """Root application window coordinating views, tray icon, 1s timer, and OS events."""

    def __init__(
        self,
        *,
        db: Database,
        clock: Clock,
        platform_monitor: PlatformMonitor,
        instance_lock: SingleInstanceLock,
        enable_tray: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._db = db
        self._clock = clock
        self._platform = platform_monitor
        self._instance_lock = instance_lock
        self._force_quit = False
        self._tray_hint_shown = False

        self.setWindowTitle(APP_DISPLAY_NAME)
        self.resize(860, 620)
        self.setStyleSheet(
            "QMainWindow, QDialog, QMessageBox { background: #000000; color: #e2e8f0; }"
            "QLabel, QCheckBox, QGroupBox { color: #e2e8f0; }"
            "QGroupBox { background: #111827; border: 1px solid #2d3748; border-radius: 8px; margin-top: 10px; padding-top: 12px; font-weight: 600; }"
            "QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: #f8fafc; }"
            "QPushButton { background: #1f2937; color: #f8fafc; border: 1px solid #374151; border-radius: 6px; padding: 6px 12px; }"
            "QPushButton:hover { background: #374151; }"
            "QPushButton:disabled { background: #0f172a; color: #64748b; border-color: #1e293b; }"
            "QTabWidget::pane { background: #111827; border: 1px solid #2d3748; border-radius: 8px; }"
            "QTabBar::tab { background: #1f2937; color: #cbd5e1; padding: 7px 14px; border-top-left-radius: 6px; border-top-right-radius: 6px; margin-right: 2px; }"
            "QTabBar::tab:selected { background: #2563eb; color: #ffffff; font-weight: 600; }"
            "QTableWidget { background: #111827; color: #e2e8f0; alternate-background-color: #0b1220; gridline-color: #2d3748; border: 1px solid #2d3748; }"
            "QHeaderView::section { background: #1f2937; color: #f8fafc; font-weight: 600; padding: 5px; border: 1px solid #2d3748; }"
            "QProgressBar { background: #1f2937; color: #f8fafc; border: 1px solid #374151; border-radius: 6px; text-align: center; }"
            "QProgressBar::chunk { background: #2563eb; border-radius: 5px; }"
            "QLineEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit, QDateTimeEdit "
            "{ background: #1f2937; color: #f8fafc; border: 1px solid #4b5563; border-radius: 6px; padding: 4px; }"
            "QComboBox QAbstractItemView { background: #1f2937; color: #f8fafc; selection-background-color: #2563eb; }"
        )
        self._app_icon = build_tray_icon()
        self.setWindowIcon(self._app_icon)

        # Repositories & services
        self._users_repo = UserRepository(db)
        self._subjects_repo = SubjectRepository(db)
        self._sessions_repo = SessionRepository(db)
        self._goals_repo = GoalRepository(db)
        self._settings_repo = SettingsRepository(db)
        self._audit_repo = AuditRepository(db)

        self._auth = AuthService(self._users_repo, clock)
        self._bridge = AppEventBridge(self)
        self._engine = SessionEngine(
            sessions=self._sessions_repo,
            subjects=self._subjects_repo,
            settings=self._settings_repo,
            auth=self._auth,
            clock=clock,
            platform_monitor=platform_monitor,
            on_idle_warning=self._bridge.emit_idle_warning,
            on_idle_warning_cleared=self._bridge.emit_idle_warning_cleared,
            on_break_reminder=self._bridge.emit_break_reminder,
            on_auto_logout=self._bridge.emit_auto_logout,
        )
        self._reports = ReportService(
            sessions=self._sessions_repo,
            goals=self._goals_repo,
            users=self._users_repo,
            clock=clock,
        )
        self._editor = SessionEditorService(
            sessions=self._sessions_repo,
            subjects=self._subjects_repo,
            audit=self._audit_repo,
            clock=clock,
        )
        self._exporter = ExportService(self._sessions_repo, clock)

        # Recover any orphaned session from prior crash/power cut
        self._engine.recover_unfinished_sessions()

        # Stacked views
        self._stack = QStackedWidget()
        self._login_view = LoginView(self._auth, clock.local_tz())
        self._tracker_view = TrackerView()
        self._reports_view = ReportsView(
            reports=self._reports,
            exporter=self._exporter,
            editor=self._editor,
            sessions_repo=self._sessions_repo,
            subjects_repo=self._subjects_repo,
            clock=clock,
        )
        self._stack.addWidget(self._login_view)
        self._stack.addWidget(self._tracker_view)
        self._stack.addWidget(self._reports_view)
        self.setCentralWidget(self._stack)

        self._wire_signals()
        self._setup_tray(enable_tray)

        # Start OS monitoring & marshal events via QueuedConnection to UI thread
        self._platform.start(
            on_lock=self._bridge.emit_os_lock,
            on_unlock=self._bridge.emit_os_unlock,
            on_sleep=self._bridge.emit_os_sleep,
            on_resume=self._bridge.emit_os_resume,
            on_shutdown=self._bridge.emit_os_shutdown,
        )

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(1000)
        self._tick_timer.timeout.connect(self._on_tick)
        self._tick_timer.start()

    def _wire_signals(self) -> None:
        self._login_view.logged_in.connect(self._on_logged_in)

        self._tracker_view.start_clicked.connect(self._prompt_start_session)
        self._tracker_view.pause_clicked.connect(self._pause_session)
        self._tracker_view.resume_clicked.connect(self._resume_session)
        self._tracker_view.stop_clicked.connect(self._stop_session)
        self._tracker_view.switch_clicked.connect(self._prompt_switch_subject)
        self._tracker_view.logout_clicked.connect(self._manual_logout)
        self._tracker_view.reports_clicked.connect(self._open_reports)
        self._tracker_view.settings_clicked.connect(self._open_settings)

        self._reports_view.back_clicked.connect(self._show_tracker)
        self._reports_view.sessions_modified.connect(self._refresh_tracker)

        # Thread-safe QueuedConnection slots for OS & engine callbacks
        qc = Qt.ConnectionType.QueuedConnection
        self._bridge.os_lock_requested.connect(self._engine.handle_os_lock, qc)
        self._bridge.os_sleep_requested.connect(self._engine.handle_os_sleep, qc)
        self._bridge.os_shutdown_requested.connect(self._on_os_shutdown, qc)
        self._bridge.idle_warning_signal.connect(self._on_idle_warning, qc)
        self._bridge.idle_warning_cleared_signal.connect(self._tracker_view.clear_idle_warning, qc)
        self._bridge.break_reminder_signal.connect(self._on_break_reminder, qc)
        self._bridge.auto_logout_signal.connect(self._on_auto_logout, qc)

    def _setup_tray(self, enable_tray: bool) -> None:
        self._tray: QSystemTrayIcon | None = None
        if not enable_tray or not QSystemTrayIcon.isSystemTrayAvailable():
            return

        tray = QSystemTrayIcon(self._app_icon, self)
        tray.setToolTip(APP_DISPLAY_NAME)
        menu = QMenu(self)

        open_act = QAction("Open Study Time Tracker", self)
        open_act.triggered.connect(self._restore_from_tray)
        self._tray_pause_act = QAction("Pause", self)
        self._tray_pause_act.triggered.connect(self._toggle_pause_from_tray)
        self._tray_stop_act = QAction("Stop Session", self)
        self._tray_stop_act.triggered.connect(self._stop_session)
        quit_act = QAction("Quit", self)
        quit_act.triggered.connect(self._request_quit)

        menu.addAction(open_act)
        menu.addSeparator()
        menu.addAction(self._tray_pause_act)
        menu.addAction(self._tray_stop_act)
        menu.addSeparator()
        menu.addAction(quit_act)

        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self._tray = tray

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._restore_from_tray()

    def _restore_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _on_logged_in(self, result: LoginResult) -> None:
        self._tracker_view.set_username(result.user.username)
        self._tracker_view.clear_idle_warning()
        self._stack.setCurrentWidget(self._tracker_view)
        self._refresh_tracker()

        if result.timeout_notice is not None:
            local_dt = result.timeout_notice.ended_at_utc.astimezone(self._clock.local_tz())
            QMessageBox.information(
                self,
                "Previous Session Ended Automatically",
                f"Your previous session ended due to '{result.timeout_notice.reason}' "
                f"at {local_dt.strftime('%Y-%m-%d %H:%M:%S')}.",
            )

        self._prompt_start_session()

    def _prompt_start_session(self) -> None:
        user = self._auth.current_user
        if user is None:
            return
        subjects = self._subjects_repo.list_for_user(user.id)
        dlg = SubjectPromptDialog(subjects, parent=self)
        if dlg.exec() == SubjectPromptDialog.DialogCode.Accepted and dlg.selection is not None:
            sel = dlg.selection
            try:
                self._engine.start_session(
                    subject_name=sel.subject_name,
                    topic=sel.topic,
                    notes=sel.notes,
                    lecture_mode=sel.lecture_mode,
                    lecture_idle_limit_seconds=sel.lecture_idle_limit_seconds,
                )
            except SessionError as exc:
                QMessageBox.warning(self, "Could Not Start Session", str(exc))
        self._refresh_tracker()

    def _prompt_switch_subject(self) -> None:
        user = self._auth.current_user
        if user is None:
            return
        subjects = self._subjects_repo.list_for_user(user.id)
        dlg = SubjectPromptDialog(
            subjects,
            title="Switch Subject — What are you studying next?",
            confirm_label="Switch Subject",
            parent=self,
        )
        if dlg.exec() == SubjectPromptDialog.DialogCode.Accepted and dlg.selection is not None:
            sel = dlg.selection
            try:
                self._engine.switch_subject(
                    subject_name=sel.subject_name,
                    topic=sel.topic,
                    notes=sel.notes,
                    lecture_mode=sel.lecture_mode,
                    lecture_idle_limit_seconds=sel.lecture_idle_limit_seconds,
                )
            except SessionError as exc:
                QMessageBox.warning(self, "Could Not Switch Subject", str(exc))
        self._refresh_tracker()

    def _pause_session(self) -> None:
        try:
            self._engine.pause_session()
        except SessionError as exc:
            QMessageBox.warning(self, "Pause Error", str(exc))
        self._refresh_tracker()

    def _resume_session(self) -> None:
        try:
            self._engine.resume_session()
        except SessionError as exc:
            QMessageBox.warning(self, "Resume Error", str(exc))
        self._refresh_tracker()

    def _toggle_pause_from_tray(self) -> None:
        sess = self._engine.current_session
        if sess is None:
            return
        if sess.status == "active":
            self._pause_session()
        elif sess.status == "paused":
            self._resume_session()

    def _stop_session(self) -> None:
        self._engine.stop_session(reason="manual", logout_user=False)
        self._tracker_view.clear_idle_warning()
        self._refresh_tracker()

    def _manual_logout(self) -> None:
        self._engine.logout()
        self._tracker_view.clear_idle_warning()
        self._login_view.clear_fields()
        self._stack.setCurrentWidget(self._login_view)
        self._update_tray_state()

    def _open_reports(self) -> None:
        user = self._auth.current_user
        if user is None:
            return
        sess = self._engine.current_session
        self._reports_view.load_for_user(
            user.id,
            live_session_id=sess.id if sess else None,
            live_active_seconds=self._engine.live_active_seconds() if sess else None,
        )
        self._stack.setCurrentWidget(self._reports_view)

    def _show_tracker(self) -> None:
        self._stack.setCurrentWidget(self._tracker_view)
        self._refresh_tracker()

    def _open_settings(self) -> None:
        user = self._auth.current_user
        if user is None:
            return
        dlg = SettingsDialog(
            user_id=user.id,
            db=self._db,
            settings_repo=self._settings_repo,
            goals_repo=self._goals_repo,
            auth=self._auth,
            clock=self._clock,
            session_active=self._engine.current_session is not None,
            parent=self,
        )
        if dlg.exec() == SettingsDialog.DialogCode.Accepted and dlg.restored_database:
            self._auth.logout()
            self._login_view.clear_fields()
            self._stack.setCurrentWidget(self._login_view)
            self._update_tray_state()

    def _on_tick(self) -> None:
        self._engine.tick()
        if self._auth.current_user is not None:
            self._refresh_tracker()
            if self._stack.currentWidget() is self._reports_view:
                sess = self._engine.current_session
                self._reports_view.set_live_context(
                    sess.id if sess else None,
                    self._engine.live_active_seconds() if sess else None,
                )

    def _refresh_tracker(self) -> None:
        status = self._engine.get_live_status()
        self._tracker_view.update_status(status)
        self._update_tray_state(status)

    def _update_tray_state(self, status=None) -> None:
        if self._tray is None:
            return
        if status is None:
            status = self._engine.get_live_status()

        if status.state == "idle":
            self._tray.setToolTip(f"{APP_DISPLAY_NAME} — Idle")
            self._tray_pause_act.setEnabled(False)
            self._tray_stop_act.setEnabled(False)
        else:
            self._tray_pause_act.setEnabled(True)
            self._tray_stop_act.setEnabled(True)
            self._tray_pause_act.setText("Pause" if status.state == "active" else "Resume")
            self._tray.setToolTip(
                f"{APP_DISPLAY_NAME} — {status.subject_name} ({format_duration_hms(status.session_active_seconds)})"
            )

    def _on_idle_warning(self, remaining_seconds: int) -> None:
        was_visible = self._tracker_view.is_idle_warning_visible()
        self._tracker_view.show_idle_warning(remaining_seconds)
        if not was_visible:
            if not self.isVisible():
                self._restore_from_tray()
            if self._tray is not None:
                self._tray.showMessage(
                    "Idle Warning",
                    f"No activity detected. Session ends in {remaining_seconds} seconds.",
                    QSystemTrayIcon.MessageIcon.Warning,
                    5000,
                )

    def _on_break_reminder(self, active_seconds: int) -> None:
        mins = max(1, active_seconds // 60)
        if self._tray is not None:
            self._tray.showMessage(
                "Time for a Break",
                f"You have studied continuously for {mins} minutes.",
                QSystemTrayIcon.MessageIcon.Information,
                6000,
            )
        reply = QMessageBox.question(
            self,
            "Break Reminder",
            f"You have been studying continuously for {mins} minutes.\n\nWould you like to pause for a break?",
        )
        if reply == QMessageBox.StandardButton.Yes:
            if self._engine.current_session and self._engine.current_session.status == "active":
                self._pause_session()
        else:
            self._engine.reset_break_reminder()

    def _on_auto_logout(self, closed_event: SessionClosedEvent) -> None:
        self._tracker_view.clear_idle_warning()
        self._login_view.clear_fields()
        self._login_view.show_timeout_notice(closed_event.reason, closed_event.ended_at_utc)
        self._stack.setCurrentWidget(self._login_view)
        self._update_tray_state()

    def _on_os_shutdown(self) -> None:
        self._engine.handle_os_shutdown()
        self._shutdown_cleanly()

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self._force_quit and self._tray is not None and self._tray.isVisible():
            event.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self._tray.showMessage(
                    APP_DISPLAY_NAME,
                    "Still running in the system tray. Right-click the tray icon to Quit.",
                    QSystemTrayIcon.MessageIcon.Information,
                    3000,
                )
            return

        if not self._confirm_and_save_before_quit():
            event.ignore()
            self._force_quit = False
            return

        self._shutdown_cleanly()
        event.accept()

    def _request_quit(self) -> None:
        if not self._confirm_and_save_before_quit():
            return
        self._force_quit = True
        self._shutdown_cleanly()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _confirm_and_save_before_quit(self) -> bool:
        if self._engine.current_session is not None:
            reply = QMessageBox.question(
                self,
                "Active Study Session",
                "A study session is currently in progress. Save the session and quit?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return False
            self._engine.stop_session(reason="manual", logout_user=False)
        self._auth.logout()
        return True

    def _shutdown_cleanly(self) -> None:
        self._tick_timer.stop()
        self._platform.stop()
        if self._tray is not None:
            self._tray.hide()
        self._db.close()
        self._instance_lock.release()
