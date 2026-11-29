"""'What are you studying?' prompt dialog with subject selector/creator and Lecture Mode."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from study_tracker.db.models import Subject


@dataclass(frozen=True, slots=True)
class SubjectSelection:
    subject_name: str
    topic: str | None
    notes: str | None
    lecture_mode: bool
    lecture_idle_limit_seconds: int | None


class SubjectPromptDialog(QDialog):
    """Prompts the user to pick or enter a subject before starting or switching a session."""

    def __init__(
        self,
        subjects: list[Subject],
        *,
        title: str = "What are you studying?",
        confirm_label: str = "Start Studying",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(420)

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        heading = QLabel(title)
        heading.setStyleSheet("font-size: 16px; font-weight: 700; color: #ffffff;")
        layout.addWidget(heading)

        self._error = QLabel()
        self._error.setStyleSheet("color: #fecaca; font-size: 12px;")
        self._error.setVisible(False)
        layout.addWidget(self._error)

        form = QFormLayout()
        form.setSpacing(10)

        self._subject_combo = QComboBox()
        self._subject_combo.setEditable(True)
        self._subject_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        for subj in subjects:
            self._subject_combo.addItem(subj.name)
        if not subjects:
            self._subject_combo.setEditText("")
        line_edit = self._subject_combo.lineEdit()
        if line_edit is not None:
            line_edit.setPlaceholderText("Pick existing or type a new subject")

        self._topic_edit = QLineEdit()
        self._topic_edit.setPlaceholderText("Optional topic (e.g., Chapter 4, Dynamic Programming)")

        self._notes_edit = QTextEdit()
        self._notes_edit.setPlaceholderText("Optional study notes")
        self._notes_edit.setFixedHeight(70)

        self._lecture_check = QCheckBox("Lecture mode (for videos or reading from paper)")
        self._lecture_minutes = QSpinBox()
        self._lecture_minutes.setRange(6, 60)
        self._lecture_minutes.setValue(30)
        self._lecture_minutes.setSuffix(" min idle limit (max 60)")
        self._lecture_minutes.setEnabled(False)
        self._lecture_check.toggled.connect(self._lecture_minutes.setEnabled)

        lecture_hint = QLabel(
            "Off by default and resets when the session ends. Screen lock & sleep still stop immediately."
        )
        lecture_hint.setWordWrap(True)
        lecture_hint.setStyleSheet("color: #94a3b8; font-size: 11px;")

        form.addRow("Subject *", self._subject_combo)
        form.addRow("Topic", self._topic_edit)
        form.addRow("Notes", self._notes_edit)
        form.addRow("", self._lecture_check)
        form.addRow("Lecture Idle", self._lecture_minutes)
        form.addRow("", lecture_hint)
        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok_btn.setText(confirm_label)
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._selection: SubjectSelection | None = None

    @property
    def selection(self) -> SubjectSelection | None:
        return self._selection

    def _on_accept(self) -> None:
        subject = self._subject_combo.currentText().strip()
        if not subject:
            self._error.setText("Please select or enter a subject name.")
            self._error.setVisible(True)
            return

        lecture_mode = self._lecture_check.isChecked()
        lecture_secs = (self._lecture_minutes.value() * 60) if lecture_mode else None
        self._selection = SubjectSelection(
            subject_name=subject,
            topic=self._topic_edit.text().strip() or None,
            notes=self._notes_edit.toPlainText().strip() or None,
            lecture_mode=lecture_mode,
            lecture_idle_limit_seconds=lecture_secs,
        )
        self.accept()
