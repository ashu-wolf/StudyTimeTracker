"""Settings, goals, password change, and database backup/restore dialog."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from study_tracker.clock import Clock
from study_tracker.db.backup import BackupError, backup_database, restore_database
from study_tracker.db.connection import Database
from study_tracker.db.repositories import GoalRepository, SettingsRepository
from study_tracker.services.auth import AuthError, AuthService


class SettingsDialog(QDialog):
    """Configures idle timeout, break reminder, study goals, password, and DB backup/restore."""

    def __init__(
        self,
        *,
        user_id: int,
        db: Database,
        settings_repo: SettingsRepository,
        goals_repo: GoalRepository,
        auth: AuthService,
        clock: Clock,
        session_active: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._user_id = user_id
        self._db = db
        self._settings_repo = settings_repo
        self._goals_repo = goals_repo
        self._auth = auth
        self._clock = clock
        self._session_active = session_active
        self.restored_database = False

        self.setWindowTitle("Settings, Goals & Backup")
        self.setMinimumWidth(480)

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        current_settings = settings_repo.get_for_user(user_id)
        current_goals = goals_repo.get_for_user(user_id)

        # Timer & Goals
        prefs_group = QGroupBox("Monitoring & Study Goals")
        prefs_form = QFormLayout(prefs_group)

        self._idle_minutes = QDoubleSpinBox()
        self._idle_minutes.setRange(0.5, 60.0)
        self._idle_minutes.setSingleStep(0.5)
        self._idle_minutes.setDecimals(1)
        self._idle_minutes.setValue(current_settings.idle_limit_seconds / 60.0)
        self._idle_minutes.setSuffix(" min")

        self._break_minutes = QSpinBox()
        self._break_minutes.setRange(5, 240)
        self._break_minutes.setValue(max(5, current_settings.break_reminder_seconds // 60))
        self._break_minutes.setSuffix(" min")

        self._daily_goal_hours = QDoubleSpinBox()
        self._daily_goal_hours.setRange(0.0, 24.0)
        self._daily_goal_hours.setSingleStep(0.5)
        self._daily_goal_hours.setValue(current_goals.daily_target_seconds / 3600.0)
        self._daily_goal_hours.setSuffix(" hrs")

        self._monthly_goal_hours = QDoubleSpinBox()
        self._monthly_goal_hours.setRange(0.0, 744.0)
        self._monthly_goal_hours.setSingleStep(5.0)
        self._monthly_goal_hours.setValue(current_goals.monthly_target_seconds / 3600.0)
        self._monthly_goal_hours.setSuffix(" hrs")

        prefs_form.addRow("Idle Timeout Limit", self._idle_minutes)
        prefs_form.addRow("Break Reminder", self._break_minutes)
        prefs_form.addRow("Daily Study Goal", self._daily_goal_hours)
        prefs_form.addRow("Monthly Study Goal", self._monthly_goal_hours)
        layout.addWidget(prefs_group)

        # Change Password & Recovery Key
        pw_group = QGroupBox("Password & Recovery Key")
        pw_form = QFormLayout(pw_group)
        self._cur_pw = QLineEdit()
        self._cur_pw.setEchoMode(QLineEdit.EchoMode.Password)
        self._new_pw = QLineEdit()
        self._new_pw.setEchoMode(QLineEdit.EchoMode.Password)
        self._confirm_pw = QLineEdit()
        self._confirm_pw.setEchoMode(QLineEdit.EchoMode.Password)
        pw_btn = QPushButton("Update Password")
        pw_btn.clicked.connect(self._change_password)

        self._recovery_key = QLineEdit()
        self._recovery_key.setEchoMode(QLineEdit.EchoMode.Password)
        self._recovery_key.setPlaceholderText("Leave blank to clear recovery key")
        rec_btn = QPushButton("Save Recovery Key")
        rec_btn.clicked.connect(self._update_recovery_key)

        pw_form.addRow("Current Password", self._cur_pw)
        pw_form.addRow("New Password", self._new_pw)
        pw_form.addRow("Confirm New Password", self._confirm_pw)
        pw_form.addRow("", pw_btn)
        pw_form.addRow("Recovery Key", self._recovery_key)
        pw_form.addRow("", rec_btn)
        layout.addWidget(pw_group)

        # Backup & Restore
        db_group = QGroupBox("Database Backup & Restore")
        db_row = QHBoxLayout(db_group)
        backup_btn = QPushButton("Backup Database...")
        restore_btn = QPushButton("Restore Database...")
        backup_btn.clicked.connect(self._backup_db)
        restore_btn.clicked.connect(self._restore_db)
        db_row.addWidget(backup_btn)
        db_row.addWidget(restore_btn)
        layout.addWidget(db_group)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._save_settings)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _save_settings(self) -> None:
        now = self._clock.now_utc()
        idle_secs = max(30, min(3600, int(round(self._idle_minutes.value() * 60))))
        break_secs = max(60, min(14400, self._break_minutes.value() * 60))
        daily_secs = max(0, int(round(self._daily_goal_hours.value() * 3600)))
        monthly_secs = max(0, int(round(self._monthly_goal_hours.value() * 3600)))

        self._settings_repo.upsert(self._user_id, idle_secs, break_secs, now)
        self._goals_repo.upsert(self._user_id, daily_secs, monthly_secs, now)
        self.accept()

    def _change_password(self) -> None:
        try:
            self._auth.change_password(
                self._user_id,
                self._cur_pw.text(),
                self._new_pw.text(),
                self._confirm_pw.text(),
            )
        except AuthError as exc:
            QMessageBox.warning(self, "Password Change Failed", str(exc))
            return

        self._cur_pw.clear()
        self._new_pw.clear()
        self._confirm_pw.clear()
        QMessageBox.information(self, "Success", "Your password has been updated.")

    def _update_recovery_key(self) -> None:
        try:
            self._auth.update_recovery_key(
                self._user_id,
                self._cur_pw.text(),
                self._recovery_key.text() or None,
            )
        except AuthError as exc:
            QMessageBox.warning(self, "Recovery Key Update Failed", str(exc))
            return

        has_key = bool(self._recovery_key.text().strip())
        self._cur_pw.clear()
        self._recovery_key.clear()
        msg = "Recovery key saved." if has_key else "Recovery key cleared."
        QMessageBox.information(self, "Success", msg)

    def _backup_db(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save Database Backup",
            "study_tracker_backup.db",
            "SQLite Database (*.db)",
        )
        if not path:
            return
        try:
            backup_database(self._db, Path(path))
        except BackupError as exc:
            QMessageBox.critical(self, "Backup Failed", str(exc))
            return
        QMessageBox.information(self, "Backup Complete", f"Database backed up to:\n{path}")

    def _restore_db(self) -> None:
        if self._session_active:
            QMessageBox.warning(
                self,
                "Stop Session First",
                "Please stop the active study session before restoring a database backup.",
            )
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Restore Database Backup",
            "",
            "SQLite Database (*.db)",
        )
        if not path:
            return
        confirm = QMessageBox.question(
            self,
            "Confirm Restore",
            "Restoring a backup replaces your current database and signs you out. Continue?",
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        try:
            restore_database(self._db, Path(path))
        except BackupError as exc:
            QMessageBox.critical(self, "Restore Failed", str(exc))
            return
        self.restored_database = True
        QMessageBox.information(self, "Restore Complete", "Database restored. Please sign in again.")
        self.accept()
