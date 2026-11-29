"""Thread-safe Qt signal bridge forwarding OS monitoring and engine events onto the UI thread."""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal


class AppEventBridge(QObject):
    """Marshals background OS monitor callbacks safely to the Qt main thread."""

    os_lock_requested = Signal()
    os_unlock_requested = Signal()
    os_sleep_requested = Signal()
    os_resume_requested = Signal()
    os_shutdown_requested = Signal()

    idle_warning_signal = Signal(int)
    idle_warning_cleared_signal = Signal()
    break_reminder_signal = Signal(int)
    auto_logout_signal = Signal(object)

    def emit_os_lock(self) -> None:
        self.os_lock_requested.emit()

    def emit_os_unlock(self) -> None:
        self.os_unlock_requested.emit()

    def emit_os_sleep(self) -> None:
        self.os_sleep_requested.emit()

    def emit_os_resume(self) -> None:
        self.os_resume_requested.emit()

    def emit_os_shutdown(self) -> None:
        self.os_shutdown_requested.emit()

    def emit_idle_warning(self, remaining_seconds: int) -> None:
        self.idle_warning_signal.emit(remaining_seconds)

    def emit_idle_warning_cleared(self) -> None:
        self.idle_warning_cleared_signal.emit()

    def emit_break_reminder(self, active_seconds: int) -> None:
        self.break_reminder_signal.emit(active_seconds)

    def emit_auto_logout(self, closed_event: object) -> None:
        self.auto_logout_signal.emit(closed_event)
