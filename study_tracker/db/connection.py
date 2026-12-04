"""SQLite database connection management, PRAGMA configuration, and transactions."""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from study_tracker.config import resource_path

_SCHEMA_PATH = resource_path("study_tracker/db/schema.sql")


class Database:
    """Thread-safe SQLite database wrapper with foreign keys, WAL mode, and transactions."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = self._create_connection()

    def _create_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self.db_path),
            check_same_thread=False,
            isolation_level=None,  # Explicit transaction control
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        if str(self.db_path) != ":memory:":
            conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        return conn

    @property
    def connection(self) -> sqlite3.Connection:
        return self._conn

    def initialize(self) -> None:
        """Apply the normalized schema DDL and lightweight column migrations."""
        schema_sql = _SCHEMA_PATH.read_text(encoding="utf-8")
        with self._lock:
            self._conn.executescript(schema_sql)
            self._conn.execute("PRAGMA foreign_keys = ON;")
            user_cols = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(users);").fetchall()
            }
            if "recovery_hash" not in user_cols:
                self._conn.execute("ALTER TABLE users ADD COLUMN recovery_hash TEXT NULL;")

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Execute statements inside an atomic SQLite transaction."""
        with self._lock:
            in_tx = self._conn.in_transaction
            if not in_tx:
                self._conn.execute("BEGIN IMMEDIATE;")
            try:
                yield self._conn
            except Exception:
                if not in_tx and self._conn.in_transaction:
                    self._conn.execute("ROLLBACK;")
                raise
            else:
                if not in_tx and self._conn.in_transaction:
                    self._conn.execute("COMMIT;")

    def execute(self, sql: str, params: tuple | dict = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, params)

    def fetchone(self, sql: str, params: tuple | dict = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(sql, params).fetchone()

    def fetchall(self, sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def reconnect(self) -> None:
        """Close and reopen the SQLite connection (used after database restore)."""
        with self._lock:
            self.close()
            self._conn = self._create_connection()
            self.initialize()

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None  # type: ignore[assignment]
