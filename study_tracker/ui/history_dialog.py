"""Dialogs for editing session subject/topic/notes (timings read-only) and viewing audit history."""

from __future__ import annotations

import json
from datetime import datetime, tzinfo

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from study_tracker.db.models import AuditLogEntry, StudySession, Subject
from study_tracker.services.export import format_duration_hms
from study_tracker.services.session_editor import SessionEditorError, SessionEditorService


class AuditHistoryDialog(QDialog):
    """Displays the immutable edit audit trail for a study session."""

    def __init__(
        self,
        entries: list[AuditLogEntry],
        local_tz: tzinfo,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Session Audit History")
        self.resize(680, 340)

        layout = QVBoxLayout(self)
        table = QTableWidget(len(entries), 5)
        table.setHorizontalHeaderLabels(["Changed At (Local)", "Action", "Reason", "Before", "After"])
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)

        for row_idx, entry in enumerate(entries):
            dt_str = entry.changed_at_utc.astimezone(local_tz).strftime("%Y-%m-%d %H:%M:%S")
            table.setItem(row_idx, 0, QTableWidgetItem(dt_str))
            table.setItem(row_idx, 1, QTableWidgetItem(entry.action))
            table.setItem(row_idx, 2, QTableWidgetItem(entry.reason or ""))
            table.setItem(row_idx, 3, QTableWidgetItem(self._summarize(entry.old_values_json)))
            table.setItem(row_idx, 4, QTableWidgetItem(self._summarize(entry.new_values_json)))

        layout.addWidget(table)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        layout.addWidget(close_btn, alignment=Qt.AlignmentFlag.AlignRight)

    @staticmethod
    def _summarize(raw_json: str | None) -> str:
        if not raw_json:
            return "—"
        try:
            data = json.loads(raw_json)
            subj = data.get("subject_name", "")
            secs = int(data.get("active_seconds", 0))
            return f"{subj} ({format_duration_hms(secs)})"
        except Exception:
            return raw_json


class SessionFormDialog(QDialog):
    """Edit session subject, topic, and notes while keeping all recorded timings strictly read-only."""

    def __init__(
        self,
        *,
        user_id: int,
        subjects: list[Subject],
        editor: SessionEditorService,
        local_tz: tzinfo,
        now_utc: datetime,
        existing_session: StudySession,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._user_id = user_id
        self._editor = editor
        self._existing = existing_session
        self.saved_session: StudySession | None = None

        self.setWindowTitle("Edit Session")
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)
        self._error = QLabel()
        self._error.setWordWrap(True)
        self._error.setVisible(False)
        self._error.setStyleSheet(
            "color: #fecaca; background: #450a0a; border: 1px solid #dc2626; padding: 8px; border-radius: 6px;"
        )
        layout.addWidget(self._error)

        form = QFormLayout()
        form.setSpacing(10)

        self._subject_combo = QComboBox()
        self._subject_combo.setEditable(True)
        for s in subjects:
            self._subject_combo.addItem(s.name)
        self._subject_combo.setCurrentText(existing_session.subject_name)

        self._topic_edit = QLineEdit(existing_session.topic or "")
        self._notes_edit = QTextEdit()
        self._notes_edit.setPlainText(existing_session.notes or "")
        self._notes_edit.setFixedHeight(64)

        s_loc = existing_session.started_at_utc.astimezone(local_tz).strftime("%Y-%m-%d %H:%M:%S")
        e_loc = (existing_session.ended_at_utc or now_utc).astimezone(local_tz).strftime("%Y-%m-%d %H:%M:%S")
        dur_str = format_duration_hms(existing_session.active_seconds)

        started_lbl = QLabel(s_loc)
        ended_lbl = QLabel(e_loc)
        duration_lbl = QLabel(dur_str)
        for lbl in (started_lbl, ended_lbl, duration_lbl):
            lbl.setStyleSheet("color: #94a3b8;")

        self._reason_edit = QLineEdit()
        self._reason_edit.setPlaceholderText("Reason for edit (stored in audit log)")

        form.addRow("Subject *", self._subject_combo)
        form.addRow("Topic", self._topic_edit)
        form.addRow("Notes", self._notes_edit)
        form.addRow("Started (Local)", started_lbl)
        form.addRow("Ended (Local)", ended_lbl)
        form.addRow("Active Duration", duration_lbl)
        form.addRow("Audit Reason", self._reason_edit)
        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _save(self) -> None:
        self._error.setVisible(False)
        subject = self._subject_combo.currentText().strip()
        topic = self._topic_edit.text().strip() or None
        notes = self._notes_edit.toPlainText().strip() or None
        reason = self._reason_edit.text().strip() or None

        try:
            self.saved_session = self._editor.edit_session(
                user_id=self._user_id,
                session_id=self._existing.id,
                subject_name=subject,
                topic=topic,
                notes=notes,
                reason=reason,
            )
        except SessionEditorError as exc:
            self._error.setText(str(exc))
            self._error.setVisible(True)
            return

        self.accept()
