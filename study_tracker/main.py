"""Application bootstrap and runtime wiring."""

from __future__ import annotations

import logging
import sys

from PySide6.QtWidgets import QApplication, QMessageBox

from study_tracker.clock import SystemClock
from study_tracker.config import APP_DISPLAY_NAME, get_default_db_path, get_default_log_path
from study_tracker.db.connection import Database
from study_tracker.logging_setup import configure_logging
from study_tracker.platform.factory import create_platform_monitor, create_single_instance_lock
from study_tracker.ui.main_window import MainWindow


def main() -> int:
    """Initialize logging, single-instance lock, database, and run the Qt event loop."""
    log_path = get_default_log_path()
    configure_logging(log_path)
    logger = logging.getLogger("study_tracker.main")

    app = QApplication(sys.argv)
    app.setApplicationName(APP_DISPLAY_NAME)
    app.setQuitOnLastWindowClosed(False)

    instance_lock = create_single_instance_lock()
    if not instance_lock.acquire():
        QMessageBox.warning(
            None,
            APP_DISPLAY_NAME,
            "Another copy of Study Time Tracker is already running.",
        )
        return 1

    db = Database(get_default_db_path())
    db.initialize()
    logger.info("Started Study Time Tracker using database=%s", db.db_path)

    clock = SystemClock()
    platform_monitor = create_platform_monitor()

    window = MainWindow(
        db=db,
        clock=clock,
        platform_monitor=platform_monitor,
        instance_lock=instance_lock,
    )
    window.show()
    return app.exec()
