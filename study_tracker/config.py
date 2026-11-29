"""Application paths, constants, and default configuration values."""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "StudyTimeTracker"
APP_DISPLAY_NAME = "Study Time Tracker"
SINGLE_INSTANCE_MUTEX_NAME = "Global\\StudyTimeTracker_SingleInstance_Mutex_v1"

DEFAULT_IDLE_LIMIT_SECONDS = 300       # 5 minutes
IDLE_WARNING_LEAD_SECONDS = 60         # Warn 60s before timeout (4 min for 5 min limit)
MIN_IDLE_LIMIT_SECONDS = 30
MAX_IDLE_LIMIT_SECONDS = 3600
MAX_LECTURE_IDLE_SECONDS = 3600        # 60 minutes maximum in Lecture Mode

DEFAULT_BREAK_REMINDER_SECONDS = 3000  # 50 minutes
HEARTBEAT_INTERVAL_SECONDS = 30

MAX_FAILED_LOGIN_ATTEMPTS = 5
LOGIN_LOCKOUT_SECONDS = 300            # 5 minutes lockout after 5 failed attempts

DEFAULT_DAILY_GOAL_SECONDS = 4 * 3600
DEFAULT_MONTHLY_GOAL_SECONDS = 100 * 3600

MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 128
MIN_USERNAME_LENGTH = 3
MAX_USERNAME_LENGTH = 40

END_REASONS = (
    "manual",
    "switch",
    "idle",
    "lock",
    "sleep",
    "shutdown",
    "recovered",
)


def resource_path(relative_path: str | Path) -> Path:
    """Resolve a bundled resource path in both development and PyInstaller frozen builds."""
    rel = Path(relative_path)
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidate = Path(meipass) / rel
        if candidate.exists():
            return candidate
    project_root = Path(__file__).resolve().parent.parent
    return project_root / rel


def read_app_version() -> str:
    """Read the authoritative application version from version.txt."""
    version_file = resource_path("version.txt")
    if version_file.exists():
        text = version_file.read_text(encoding="utf-8").strip()
        if text:
            return text
    return "1.0"


def parse_windows_version_tuple(version_str: str) -> tuple[int, int, int, int]:
    """Convert '1.0' or '1.0.2' into a 4-part Windows version tuple (major, minor, patch, build)."""
    parts: list[int] = []
    for raw in version_str.strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in raw if ch.isdigit())
        if digits:
            parts.append(int(digits))
        if len(parts) == 4:
            break
    while len(parts) < 4:
        parts.append(0)
    return (parts[0], parts[1], parts[2], parts[3])


def get_app_data_dir(app_name: str = APP_NAME) -> Path:
    """Return the per-user application data directory (AppData on Windows)."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
        base_path = Path(base) if base else (Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base_path = Path.home() / "Library" / "Application Support"
    else:
        xdg = os.environ.get("XDG_DATA_HOME")
        base_path = Path(xdg) if xdg else (Path.home() / ".local" / "share")

    target = base_path / app_name
    target.mkdir(parents=True, exist_ok=True)
    return target


def get_default_db_path(app_data_dir: Path | None = None) -> Path:
    """Return the default SQLite database path inside the user's AppData directory."""
    root = app_data_dir or get_app_data_dir()
    root.mkdir(parents=True, exist_ok=True)
    return root / "study_tracker.db"


def get_default_log_path(app_data_dir: Path | None = None) -> Path:
    """Return the default log file path inside the user's AppData directory."""
    root = app_data_dir or get_app_data_dir()
    log_dir = root / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir / "study_tracker.log"
