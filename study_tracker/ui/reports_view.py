"""Daily and Monthly reports view with day-by-day bar chart, projections, and CSV export."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import QDate, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QDateEdit,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from study_tracker.clock import Clock
from study_tracker.db.repositories import SessionRepository, SubjectRepository
from study_tracker.services.export import ExportService, format_duration_hms
from study_tracker.services.reports import DailyReport, MonthlyReport, ReportService
from study_tracker.services.session_editor import SessionEditorService
from study_tracker.ui.history_dialog import AuditHistoryDialog, SessionFormDialog


class MonthlyBarChartWidget(QWidget):
    """Lightweight QPainter bar chart rendering day-by-day study hours for a month."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._daily_totals: list[tuple[date, int]] = []
        self.setMinimumHeight(180)

    def set_data(self, daily_totals: list[tuple[date, int]]) -> None:
        self._daily_totals = daily_totals
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = self.rect()
        painter.fillRect(rect, QColor("#111827"))
        painter.setPen(QPen(QColor("#2d3748"), 1))
        painter.drawRect(rect.adjusted(0, 0, -1, -1))

        if not self._daily_totals:
            return

        left_pad, right_pad, top_pad, bottom_pad = 42, 12, 16, 26
        plot_w = max(10, rect.width() - left_pad - right_pad)
        plot_h = max(10, rect.height() - top_pad - bottom_pad)

        max_secs = max([secs for _, secs in self._daily_totals] + [3600])
        max_hours = max(1.0, max_secs / 3600.0)

        # Horizontal baseline & top guide
        painter.setPen(QPen(QColor("#334155"), 1))
        painter.drawLine(left_pad, top_pad + plot_h, left_pad + plot_w, top_pad + plot_h)
        painter.setPen(QColor("#94a3b8"))
        painter.drawText(4, top_pad + 10, f"{max_hours:.1f}h")
        painter.drawText(4, top_pad + plot_h, "0h")

        n = len(self._daily_totals)
        slot_w = plot_w / max(1, n)
        bar_w = max(4.0, slot_w * 0.65)

        for idx, (day, secs) in enumerate(self._daily_totals):
            ratio = secs / max_secs if max_secs > 0 else 0.0
            bar_h = ratio * plot_h
            x = left_pad + idx * slot_w + (slot_w - bar_w) / 2.0
            y = top_pad + plot_h - bar_h

            color = QColor("#3b82f6") if secs > 0 else QColor("#1f2937")
            bar_draw_h = max(2.0, bar_h) if secs == 0 else bar_h
            bar_draw_y = (top_pad + plot_h - 2.0) if secs == 0 else y
            painter.fillRect(QRectF(x, bar_draw_y, bar_w, bar_draw_h), color)

            if day.day == 1 or day.day % 5 == 0 or day.day == n:
                painter.setPen(QColor("#94a3b8"))
                painter.drawText(
                    QRectF(left_pad + idx * slot_w - 6, top_pad + plot_h + 4, slot_w + 12, 18),
                    Qt.AlignmentFlag.AlignCenter,
                    str(day.day),
                )


class ReportsView(QWidget):
    """Daily & Monthly reporting screen with history navigation, projections, and CSV export."""

    back_clicked = Signal()
    sessions_modified = Signal()

    def __init__(
        self,
        *,
        reports: ReportService,
        exporter: ExportService,
        editor: SessionEditorService,
        sessions_repo: SessionRepository,
        subjects_repo: SubjectRepository,
        clock: Clock,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("reportsPage")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("#reportsPage { background: #000000; }")
        self._reports = reports
        self._exporter = exporter
        self._editor = editor
        self._sessions_repo = sessions_repo
        self._subjects_repo = subjects_repo
        self._clock = clock
        self._user_id: int | None = None
        self._live_session_id: int | None = None
        self._live_active_seconds: int | None = None
        self._last_daily: DailyReport | None = None
        self._last_monthly: MonthlyReport | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(12)

        top_bar = QHBoxLayout()
        title = QLabel("Study Reports")
        title.setStyleSheet("font-size: 20px; font-weight: 700; color: #ffffff;")
        top_bar.addWidget(title)
        top_bar.addStretch()

        self._export_all_btn = QPushButton("Export All Sessions CSV")
        back_btn = QPushButton("Back to Timer")
        self._export_all_btn.clicked.connect(self._export_all_sessions)
        back_btn.clicked.connect(self.back_clicked.emit)
        top_bar.addWidget(self._export_all_btn)
        top_bar.addWidget(back_btn)
        root.addLayout(top_bar)

        self._tabs = QTabWidget()
        self._tabs.addTab(self._build_daily_tab(), "Daily Report")
        self._tabs.addTab(self._build_monthly_tab(), "Monthly Report")
        root.addWidget(self._tabs)

    def _build_daily_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setSpacing(10)

        controls = QHBoxLayout()
        controls.addWidget(QLabel("Date:"))
        self._date_edit = QDateEdit()
        self._date_edit.setCalendarPopup(True)
        self._date_edit.setDisplayFormat("yyyy-MM-dd")
        self._date_edit.dateChanged.connect(lambda _: self.refresh())
        controls.addWidget(self._date_edit)

        today_btn = QPushButton("Today")
        today_btn.clicked.connect(self._jump_to_today)
        controls.addWidget(today_btn)
        controls.addStretch()

        export_daily_btn = QPushButton("Export Daily CSV")
        export_daily_btn.clicked.connect(self._export_daily)
        controls.addWidget(export_daily_btn)
        layout.addLayout(controls)

        summary_card = QFrame()
        summary_card.setStyleSheet("background: #1f2937; border: 1px solid #374151; border-radius: 8px; padding: 8px;")
        sum_layout = QHBoxLayout(summary_card)
        self._daily_total_lbl = QLabel("Total: 00:00:00")
        self._daily_total_lbl.setStyleSheet("font-size: 16px; font-weight: 700; color: #38bdf8;")
        self._daily_goal_lbl = QLabel("Daily Goal: —")
        self._daily_goal_bar = QProgressBar()
        self._daily_goal_bar.setRange(0, 100)
        self._daily_goal_bar.setFixedWidth(220)
        sum_layout.addWidget(self._daily_total_lbl)
        sum_layout.addStretch()
        sum_layout.addWidget(self._daily_goal_lbl)
        sum_layout.addWidget(self._daily_goal_bar)
        layout.addWidget(summary_card)

        self._daily_subjects_table = QTableWidget(0, 2)
        self._daily_subjects_table.setHorizontalHeaderLabels(["Subject", "Time"])
        self._daily_subjects_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._daily_subjects_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._daily_subjects_table.setMaximumHeight(150)
        layout.addWidget(self._daily_subjects_table)

        self._daily_sessions_table = QTableWidget(0, 7)
        self._daily_sessions_table.setHorizontalHeaderLabels(
            ["Subject", "Topic", "Start (Local)", "End (Local)", "Duration", "End Reason / Flags", "Actions"]
        )
        self._daily_sessions_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._daily_sessions_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self._daily_sessions_table, stretch=1)
        return w

    def _build_monthly_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setSpacing(10)

        controls = QHBoxLayout()
        controls.addWidget(QLabel("Month:"))
        self._month_combo = QComboBox()
        for m in range(1, 13):
            self._month_combo.addItem(date(2026, m, 1).strftime("%B"), m)
        self._year_spin = QSpinBox()
        self._year_spin.setRange(2000, 2100)
        self._month_combo.currentIndexChanged.connect(lambda _: self.refresh())
        self._year_spin.valueChanged.connect(lambda _: self.refresh())
        controls.addWidget(self._month_combo)
        controls.addWidget(self._year_spin)
        controls.addStretch()

        export_monthly_btn = QPushButton("Export Monthly CSV")
        export_monthly_btn.clicked.connect(self._export_monthly)
        controls.addWidget(export_monthly_btn)
        layout.addLayout(controls)

        kpi_grid = QGridLayout()
        self._kpi_labels: dict[str, QLabel] = {}
        kpi_keys = [
            ("total", "Month Total"),
            ("days_studied", "Days Studied"),
            ("streak", "Current Streak"),
            ("avg_cal", "Avg / Calendar Day"),
            ("avg_studied", "Avg / Studied Day"),
            ("proj_std", "Projected Month Total"),
            ("proj_7d", "7-Day Pace Projection"),
            ("goal_status", "Monthly Goal & Needed"),
        ]
        for idx, (key, label) in enumerate(kpi_keys):
            box = QFrame()
            box.setStyleSheet("background: #1f2937; border: 1px solid #374151; border-radius: 8px; padding: 6px;")
            bl = QVBoxLayout(box)
            bl.setContentsMargins(8, 6, 8, 6)
            cap = QLabel(label)
            cap.setStyleSheet("color: #94a3b8; font-size: 11px;")
            val = QLabel("—")
            val.setStyleSheet("color: #f8fafc; font-size: 13px; font-weight: 700;")
            val.setWordWrap(True)
            bl.addWidget(cap)
            bl.addWidget(val)
            self._kpi_labels[key] = val
            kpi_grid.addWidget(box, idx // 4, idx % 4)
        layout.addLayout(kpi_grid)

        self._chart = MonthlyBarChartWidget()
        layout.addWidget(self._chart)

        self._monthly_subjects_table = QTableWidget(0, 2)
        self._monthly_subjects_table.setHorizontalHeaderLabels(["Subject", "Monthly Time"])
        self._monthly_subjects_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._monthly_subjects_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._monthly_subjects_table.setMaximumHeight(150)
        layout.addWidget(self._monthly_subjects_table)
        return w

    def load_for_user(
        self,
        user_id: int,
        *,
        live_session_id: int | None = None,
        live_active_seconds: int | None = None,
    ) -> None:
        self._user_id = user_id
        self._live_session_id = live_session_id
        self._live_active_seconds = live_active_seconds
        today = self._clock.now_utc().astimezone(self._clock.local_tz()).date()
        self._date_edit.blockSignals(True)
        self._date_edit.setDate(QDate(today.year, today.month, today.day))
        self._date_edit.blockSignals(False)

        self._year_spin.blockSignals(True)
        self._month_combo.blockSignals(True)
        self._year_spin.setValue(today.year)
        self._month_combo.setCurrentIndex(today.month - 1)
        self._year_spin.blockSignals(False)
        self._month_combo.blockSignals(False)
        self.refresh()

    def set_live_context(self, live_session_id: int | None, live_active_seconds: int | None) -> None:
        self._live_session_id = live_session_id
        self._live_active_seconds = live_active_seconds

    def refresh(self) -> None:
        if self._user_id is None:
            return
        qdate = self._date_edit.date()
        target_date = date(qdate.year(), qdate.month(), qdate.day())
        daily = self._reports.get_daily_report(
            self._user_id,
            target_date,
            live_session_id=self._live_session_id,
            live_active_seconds=self._live_active_seconds,
        )
        self._last_daily = daily
        self._render_daily(daily)

        year = self._year_spin.value()
        month = int(self._month_combo.currentData())
        monthly = self._reports.get_monthly_report(
            self._user_id,
            year,
            month,
            live_session_id=self._live_session_id,
            live_active_seconds=self._live_active_seconds,
        )
        self._last_monthly = monthly
        self._render_monthly(monthly)

    def _render_daily(self, report: DailyReport) -> None:
        self._daily_total_lbl.setText(f"Total on {report.target_date.isoformat()}: {format_duration_hms(report.total_seconds)}")
        pct = min(100, int(report.goal_progress_ratio * 100))
        self._daily_goal_bar.setValue(pct)
        goal_hms = format_duration_hms(report.daily_goal_seconds)
        if report.goal_met:
            self._daily_goal_lbl.setText(f"Goal ({goal_hms}): Met")
        else:
            self._daily_goal_lbl.setText(
                f"Goal ({goal_hms}): {format_duration_hms(report.goal_remaining_seconds)} left"
            )

        self._daily_subjects_table.setRowCount(len(report.by_subject_seconds))
        for idx, (subj, secs) in enumerate(report.by_subject_seconds.items()):
            self._daily_subjects_table.setItem(idx, 0, QTableWidgetItem(subj))
            self._daily_subjects_table.setItem(idx, 1, QTableWidgetItem(format_duration_hms(secs)))

        self._daily_sessions_table.setRowCount(len(report.sessions))
        for idx, item in enumerate(report.sessions):
            flags = [item.end_reason or item.status]
            if item.entry_type == "manual_entry":
                flags.append("manual entry")
            if item.is_edited:
                flags.append("edited")
            if item.lecture_mode:
                flags.append("lecture mode")

            self._daily_sessions_table.setItem(idx, 0, QTableWidgetItem(item.subject_name))
            self._daily_sessions_table.setItem(idx, 1, QTableWidgetItem(item.topic or ""))
            self._daily_sessions_table.setItem(idx, 2, QTableWidgetItem(item.started_at_local.strftime("%H:%M:%S")))
            self._daily_sessions_table.setItem(
                idx,
                3,
                QTableWidgetItem(item.ended_at_local.strftime("%H:%M:%S") if item.ended_at_local else "Active"),
            )
            self._daily_sessions_table.setItem(idx, 4, QTableWidgetItem(format_duration_hms(item.seconds_on_date)))
            self._daily_sessions_table.setItem(idx, 5, QTableWidgetItem(", ".join(flags)))

            action_wrap = QWidget()
            al = QHBoxLayout(action_wrap)
            al.setContentsMargins(2, 2, 2, 2)
            edit_btn = QPushButton("Edit")
            edit_btn.setEnabled(item.status == "closed")
            edit_btn.clicked.connect(lambda _=False, sid=item.session_id: self._open_edit_dialog(sid))
            audit_btn = QPushButton("Audit")
            audit_btn.clicked.connect(lambda _=False, sid=item.session_id: self._open_audit_dialog(sid))
            al.addWidget(edit_btn)
            al.addWidget(audit_btn)
            self._daily_sessions_table.setCellWidget(idx, 6, action_wrap)

    def _render_monthly(self, report: MonthlyReport) -> None:
        self._kpi_labels["total"].setText(format_duration_hms(report.total_seconds))
        self._kpi_labels["days_studied"].setText(f"{report.days_studied} / {report.days_in_month}")
        self._kpi_labels["streak"].setText(f"{report.current_streak_days} day(s)")
        self._kpi_labels["avg_cal"].setText(format_duration_hms(int(report.avg_per_calendar_day_seconds)))
        self._kpi_labels["avg_studied"].setText(format_duration_hms(int(report.avg_per_studied_day_seconds)))

        if report.projected_month_seconds is not None:
            self._kpi_labels["proj_std"].setText(format_duration_hms(report.projected_month_seconds))
        else:
            self._kpi_labels["proj_std"].setText(report.projection_note or "Not enough data yet")

        if report.projected_7day_seconds is not None:
            self._kpi_labels["proj_7d"].setText(format_duration_hms(report.projected_7day_seconds))
        else:
            self._kpi_labels["proj_7d"].setText(report.projection_7day_note or "Not enough data yet")

        track_str = "On track" if report.on_track else "Behind"
        self._kpi_labels["goal_status"].setText(
            f"{format_duration_hms(report.monthly_goal_seconds)} ({track_str}, {report.hours_per_day_needed:.2f} h/day)"
        )

        self._chart.set_data(report.daily_totals)

        self._monthly_subjects_table.setRowCount(len(report.by_subject_seconds))
        for idx, (subj, secs) in enumerate(report.by_subject_seconds.items()):
            self._monthly_subjects_table.setItem(idx, 0, QTableWidgetItem(subj))
            self._monthly_subjects_table.setItem(idx, 1, QTableWidgetItem(format_duration_hms(secs)))

    def _jump_to_today(self) -> None:
        today = self._clock.now_utc().astimezone(self._clock.local_tz()).date()
        self._date_edit.setDate(QDate(today.year, today.month, today.day))

    def _open_edit_dialog(self, session_id: int) -> None:
        if self._user_id is None:
            return
        sess = self._sessions_repo.get_by_id(self._user_id, session_id)
        if sess is None:
            return
        subjects = self._subjects_repo.list_for_user(self._user_id)
        dlg = SessionFormDialog(
            user_id=self._user_id,
            subjects=subjects,
            editor=self._editor,
            local_tz=self._clock.local_tz(),
            now_utc=self._clock.now_utc(),
            existing_session=sess,
            parent=self,
        )
        if dlg.exec() == SessionFormDialog.DialogCode.Accepted:
            self.refresh()
            self.sessions_modified.emit()

    def _open_audit_dialog(self, session_id: int) -> None:
        if self._user_id is None:
            return
        entries = self._editor.get_audit_history(self._user_id, session_id)
        dlg = AuditHistoryDialog(entries, self._clock.local_tz(), parent=self)
        dlg.exec()

    def _export_all_sessions(self) -> None:
        if self._user_id is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export Sessions CSV", "study_sessions.csv", "CSV Files (*.csv)")
        if path:
            self._exporter.export_sessions_csv(self._user_id, Path(path))
            QMessageBox.information(self, "Export Complete", f"Exported sessions to:\n{path}")

    def _export_daily(self) -> None:
        if self._last_daily is None:
            return
        default_name = f"daily_report_{self._last_daily.target_date.isoformat()}.csv"
        path, _ = QFileDialog.getSaveFileName(self, "Export Daily Report CSV", default_name, "CSV Files (*.csv)")
        if path:
            self._exporter.export_daily_report_csv(self._last_daily, Path(path))
            QMessageBox.information(self, "Export Complete", f"Exported daily report to:\n{path}")

    def _export_monthly(self) -> None:
        if self._last_monthly is None:
            return
        default_name = f"monthly_report_{self._last_monthly.year:04d}_{self._last_monthly.month:02d}.csv"
        path, _ = QFileDialog.getSaveFileName(self, "Export Monthly Report CSV", default_name, "CSV Files (*.csv)")
        if path:
            self._exporter.export_monthly_report_csv(self._last_monthly, Path(path))
            QMessageBox.information(self, "Export Complete", f"Exported monthly report to:\n{path}")
