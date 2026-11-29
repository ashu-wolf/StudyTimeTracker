"""SQLite database hot backup and validated restore utilities."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from study_tracker.db.connection import Database

_REQUIRED_TABLES = {
    "users",
    "subjects",
    "sessions",
    "pauses",
    "session_audit_logs",
    "goals",
    "settings",
}


class BackupError(Exception):
    """Raised when backup or restore fails validation."""


def backup_database(db: Database, destination_path: Path) -> Path:
    """Perform an atomic SQLite online backup to destination_path."""
    if str(db.db_path) == ":memory:":
        raise BackupError("Cannot back up an in-memory database.")

    destination_path.parent.mkdir(parents=True, exist_ok=True)
    if destination_path.resolve() == db.db_path.resolve():
        raise BackupError("Backup destination cannot be the active database file.")

    dest_conn = sqlite3.connect(str(destination_path))
    try:
        with db._lock:
            db.connection.backup(dest_conn)
        dest_conn.commit()
    finally:
        dest_conn.close()
    return destination_path


def validate_backup_file(backup_path: Path) -> None:
    """Verify the backup file is a valid SQLite DB with integrity_check and required tables."""
    if not backup_path.exists() or not backup_path.is_file():
        raise BackupError("Selected backup file does not exist.")

    try:
        conn = sqlite3.connect(f"file:{backup_path}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise BackupError(f"Could not open backup file: {exc}") from exc

    try:
        integrity = conn.execute("PRAGMA integrity_check;").fetchone()
        if not integrity or integrity[0] != "ok":
            raise BackupError("Backup file failed SQLite integrity check.")

        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table';"
        ).fetchall()
        existing_tables = {row[0] for row in rows}
        missing = _REQUIRED_TABLES - existing_tables
        if missing:
            raise BackupError(
                f"Backup file is missing required tables: {', '.join(sorted(missing))}"
            )
    except sqlite3.Error as exc:
        raise BackupError(f"Backup file is not a valid Study Time Tracker database: {exc}") from exc
    finally:
        conn.close()


def restore_database(db: Database, source_path: Path) -> None:
    """Validate source_path and replace the active database safely."""
    if str(db.db_path) == ":memory:":
        raise BackupError("Cannot restore into an in-memory database.")

    validate_backup_file(source_path)
    if source_path.resolve() == db.db_path.resolve():
        raise BackupError("Source backup file is already the active database.")

    # Save an automatic safety copy of current DB before overwriting
    safety_copy = db.db_path.with_suffix(".pre_restore.bak")
    db.close()
    try:
        if db.db_path.exists():
            shutil.copy2(db.db_path, safety_copy)
        for suffix in ("-wal", "-shm"):
            sidecar = Path(str(db.db_path) + suffix)
            if sidecar.exists():
                sidecar.unlink()
        shutil.copy2(source_path, db.db_path)
        db.reconnect()
    except Exception as exc:
        # Roll back to safety copy if restore/reconnect fails
        if safety_copy.exists():
            shutil.copy2(safety_copy, db.db_path)
            db.reconnect()
        raise BackupError(f"Restore failed: {exc}") from exc
    finally:
        if safety_copy.exists():
            safety_copy.unlink(missing_ok=True)
