"""Active study timer dashboard view."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from study_tracker.services.export import format_duration_hms
from study_tracker.services.session_engine import LiveSessionStatus


class TrackerView(QWidget):
    """Main study dashboard showing subject, live timer, today's total, and session controls."""

    start_clicked = Signal()
    pause_clicked = Signal()
    resume_clicked = Signal()
    stop_clicked = Signal()
    switch_clicked = Signal()
    logout_clicked = Signal()
    reports_clicked = Signal()
    settings_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("trackerPage")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("#trackerPage { background: #000000; }")
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(16)

        # Header bar
        header = QHBoxLayout()
        self._user_label = QLabel("Signed in as: —")
        self._user_label.setStyleSheet("font-weight: 600; color: #e2e8f0; font-size: 13px;")
        header.addWidget(self._user_label)
        header.addStretch()

        self._reports_btn = QPushButton("Reports")
        self._settings_btn = QPushButton("Settings & Backup")
        self._logout_btn = QPushButton("Logout")
        for btn in (self._reports_btn, self._settings_btn, self._logout_btn):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            header.addWidget(btn)
        root.addLayout(header)

        # Idle warning banner
        self._idle_banner = QLabel()
        self._idle_banner.setVisible(False)
        self._idle_banner.setWordWrap(True)
        self._idle_banner.setStyleSheet(
            "background: #422006; border: 1px solid #d97706; color: #fde68a; "
            "padding: 12px; border-radius: 8px; font-weight: 600;"
        )
        root.addWidget(self._idle_banner)

        # Center timer card
        card = QFrame()
        card.setObjectName("timerCard")
        card.setStyleSheet(
            "#timerCard { background: #111827; border: 1px solid #2d3748; border-radius: 14px; }"
        )
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(28, 28, 28, 28)
        card_layout.setSpacing(12)
        card_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._status_badge = QLabel("IDLE")
        self._status_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._status_badge.setFixedWidth(160)
        card_layout.addWidget(self._status_badge, alignment=Qt.AlignmentFlag.AlignCenter)

        self._subject_label = QLabel("No active subject")
        self._subject_label.setStyleSheet("font-size: 22px; font-weight: 700; color: #ffffff;")
        self._subject_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(self._subject_label)

        self._topic_label = QLabel("")
        self._topic_label.setStyleSheet("font-size: 13px; color: #94a3b8;")
        self._topic_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(self._topic_label)

        self._timer_label = QLabel("00:00:00")
        self._timer_label.setStyleSheet(
            "font-size: 52px; font-weight: 700; color: #38bdf8; font-family: 'Consolas', monospace;"
        )
        self._timer_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(self._timer_label)

        self._today_label = QLabel("Today's Total: 00:00:00")
        self._today_label.setStyleSheet("font-size: 15px; font-weight: 600; color: #cbd5e1;")
        self._today_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(self._today_label)

        self._lecture_label = QLabel("")
        self._lecture_label.setStyleSheet("font-size: 12px; color: #38bdf8;")
        self._lecture_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lecture_label.setVisible(False)
        card_layout.addWidget(self._lecture_label)

        # Control buttons
        controls = QHBoxLayout()
        controls.setSpacing(10)
        self._start_btn = QPushButton("Start")
        self._pause_btn = QPushButton("Pause")
        self._resume_btn = QPushButton("Resume")
        self._stop_btn = QPushButton("Stop")
        self._switch_btn = QPushButton("Switch Subject")

        self._start_btn.setStyleSheet("background: #2563eb; color: white; font-weight: 600; padding: 10px 18px; border-radius: 6px;")
        self._pause_btn.setStyleSheet("background: #d97706; color: white; font-weight: 600; padding: 10px 18px; border-radius: 6px;")
        self._resume_btn.setStyleSheet("background: #15803d; color: white; font-weight: 600; padding: 10px 18px; border-radius: 6px;")
        self._stop_btn.setStyleSheet("background: #dc2626; color: white; font-weight: 600; padding: 10px 18px; border-radius: 6px;")
        self._switch_btn.setStyleSheet("background: #475569; color: white; font-weight: 600; padding: 10px 18px; border-radius: 6px;")

        for b in (self._start_btn, self._pause_btn, self._resume_btn, self._stop_btn, self._switch_btn):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            controls.addWidget(b)
        card_layout.addLayout(controls)
        root.addWidget(card, stretch=1)

        # Wire signals
        self._start_btn.clicked.connect(self.start_clicked.emit)
        self._pause_btn.clicked.connect(self.pause_clicked.emit)
        self._resume_btn.clicked.connect(self.resume_clicked.emit)
        self._stop_btn.clicked.connect(self.stop_clicked.emit)
        self._switch_btn.clicked.connect(self.switch_clicked.emit)
        self._logout_btn.clicked.connect(self.logout_clicked.emit)
        self._reports_btn.clicked.connect(self.reports_clicked.emit)
        self._settings_btn.clicked.connect(self.settings_clicked.emit)

    def set_username(self, username: str) -> None:
        self._user_label.setText(f"Signed in as: {username}")

    def show_idle_warning(self, remaining_seconds: int) -> None:
        self._idle_banner.setText(
            f"Inactivity detected! Session will end and log out in {remaining_seconds}s. "
            "Move mouse or press any key to cancel."
        )
        self._idle_banner.setVisible(True)

    def clear_idle_warning(self) -> None:
        self._idle_banner.setVisible(False)

    def is_idle_warning_visible(self) -> bool:
        return self._idle_banner.isVisible()

    def update_status(self, status: LiveSessionStatus) -> None:
        self._today_label.setText(f"Today's Total: {format_duration_hms(status.today_total_seconds)}")

        if status.state == "idle":
            self._status_badge.setText("READY")
            self._status_badge.setStyleSheet(
                "background: #1f2937; color: #cbd5e1; padding: 4px 10px; border-radius: 10px; font-weight: 700;"
            )
            self._subject_label.setText("No active session")
            self._topic_label.setText("Click Start to choose what you are studying.")
            self._timer_label.setText("00:00:00")
            self._lecture_label.setVisible(False)
            self._start_btn.setVisible(True)
            self._pause_btn.setVisible(False)
            self._resume_btn.setVisible(False)
            self._stop_btn.setVisible(False)
            self._switch_btn.setVisible(False)
            return

        if status.state == "active":
            self._status_badge.setText("STUDYING")
            self._status_badge.setStyleSheet(
                "background: #14532d; color: #bbf7d0; padding: 4px 10px; border-radius: 10px; font-weight: 700;"
            )
            self._pause_btn.setVisible(True)
            self._resume_btn.setVisible(False)
        else:
            self._status_badge.setText("PAUSED")
            self._status_badge.setStyleSheet(
                "background: #422006; color: #fde68a; padding: 4px 10px; border-radius: 10px; font-weight: 700;"
            )
            self._pause_btn.setVisible(False)
            self._resume_btn.setVisible(True)

        self._start_btn.setVisible(False)
        self._stop_btn.setVisible(True)
        self._switch_btn.setVisible(True)
        self._subject_label.setText(status.subject_name or "")
        self._topic_label.setText(f"Topic: {status.topic}" if status.topic else "")
        self._timer_label.setText(format_duration_hms(status.session_active_seconds))

        if status.lecture_mode:
            mins = status.effective_idle_limit_seconds // 60
            self._lecture_label.setText(f"Lecture Mode active ({mins} min idle limit)")
            self._lecture_label.setVisible(True)
        else:
            self._lecture_label.setVisible(False)
