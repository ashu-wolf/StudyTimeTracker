"""Parameterized SQLite repositories for all domain tables."""

from __future__ import annotations

import sqlite3
from datetime import datetime

from study_tracker.clock import format_utc_iso, parse_utc_iso
from study_tracker.config import (
    DEFAULT_BREAK_REMINDER_SECONDS,
    DEFAULT_DAILY_GOAL_SECONDS,
    DEFAULT_IDLE_LIMIT_SECONDS,
    DEFAULT_MONTHLY_GOAL_SECONDS,
)
from study_tracker.db.connection import Database
from study_tracker.db.models import (
    AuditLogEntry,
    Goal,
    Pause,
    StudySession,
    Subject,
    User,
    UserSettings,
)


def _opt_dt(val: str | None) -> datetime | None:
    return parse_utc_iso(val) if val is not None else None


def _row_to_user(row: sqlite3.Row) -> User:
    keys = row.keys()
    return User(
        id=row["id"],
        username=row["username"],
        password_hash=row["password_hash"],
        recovery_hash=row["recovery_hash"] if "recovery_hash" in keys else None,
        failed_login_attempts=row["failed_login_attempts"],
        locked_until_utc=_opt_dt(row["locked_until_utc"]),
        last_timeout_reason=row["last_timeout_reason"],
        last_timeout_at_utc=_opt_dt(row["last_timeout_at_utc"]),
        created_at_utc=parse_utc_iso(row["created_at_utc"]),
        updated_at_utc=parse_utc_iso(row["updated_at_utc"]),
    )


def _row_to_subject(row: sqlite3.Row) -> Subject:
    return Subject(
        id=row["id"],
        user_id=row["user_id"],
        name=row["name"],
        is_archived=bool(row["is_archived"]),
        created_at_utc=parse_utc_iso(row["created_at_utc"]),
    )


def _row_to_pause(row: sqlite3.Row) -> Pause:
    return Pause(
        id=row["id"],
        session_id=row["session_id"],
        started_at_utc=parse_utc_iso(row["started_at_utc"]),
        ended_at_utc=_opt_dt(row["ended_at_utc"]),
        duration_seconds=row["duration_seconds"],
    )


def _row_to_session(row: sqlite3.Row) -> StudySession:
    return StudySession(
        id=row["id"],
        user_id=row["user_id"],
        subject_id=row["subject_id"],
        subject_name=row["subject_name"],
        topic=row["topic"],
        notes=row["notes"],
        started_at_utc=parse_utc_iso(row["started_at_utc"]),
        ended_at_utc=_opt_dt(row["ended_at_utc"]),
        active_seconds=row["active_seconds"],
        status=row["status"],
        end_reason=row["end_reason"],
        entry_type=row["entry_type"],
        is_edited=bool(row["is_edited"]),
        lecture_mode=bool(row["lecture_mode"]),
        lecture_idle_limit_seconds=row["lecture_idle_limit_seconds"],
        last_heartbeat_at_utc=_opt_dt(row["last_heartbeat_at_utc"]),
        created_at_utc=parse_utc_iso(row["created_at_utc"]),
        updated_at_utc=parse_utc_iso(row["updated_at_utc"]),
    )


def _row_to_goal(row: sqlite3.Row) -> Goal:
    return Goal(
        id=row["id"],
        user_id=row["user_id"],
        daily_target_seconds=row["daily_target_seconds"],
        monthly_target_seconds=row["monthly_target_seconds"],
        updated_at_utc=parse_utc_iso(row["updated_at_utc"]),
    )


def _row_to_settings(row: sqlite3.Row) -> UserSettings:
    return UserSettings(
        id=row["id"],
        user_id=row["user_id"],
        idle_limit_seconds=row["idle_limit_seconds"],
        break_reminder_seconds=row["break_reminder_seconds"],
        updated_at_utc=parse_utc_iso(row["updated_at_utc"]),
    )


def _row_to_audit(row: sqlite3.Row) -> AuditLogEntry:
    return AuditLogEntry(
        id=row["id"],
        session_id=row["session_id"],
        user_id=row["user_id"],
        action=row["action"],
        old_values_json=row["old_values_json"],
        new_values_json=row["new_values_json"],
        reason=row["reason"],
        changed_at_utc=parse_utc_iso(row["changed_at_utc"]),
    )


class UserRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def create_user(
        self,
        username: str,
        password_hash: str,
        now_utc: datetime,
        recovery_hash: str | None = None,
    ) -> User:
        now_iso = format_utc_iso(now_utc)
        with self._db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO users (
                    username, password_hash, recovery_hash, failed_login_attempts,
                    locked_until_utc, last_timeout_reason, last_timeout_at_utc,
                    created_at_utc, updated_at_utc
                ) VALUES (?, ?, ?, 0, NULL, NULL, NULL, ?, ?)
                """,
                (username, password_hash, recovery_hash, now_iso, now_iso),
            )
            user_id = cur.lastrowid
            conn.execute(
                """
                INSERT INTO goals (user_id, daily_target_seconds, monthly_target_seconds, updated_at_utc)
                VALUES (?, ?, ?, ?)
                """,
                (user_id, DEFAULT_DAILY_GOAL_SECONDS, DEFAULT_MONTHLY_GOAL_SECONDS, now_iso),
            )
            conn.execute(
                """
                INSERT INTO settings (user_id, idle_limit_seconds, break_reminder_seconds, updated_at_utc)
                VALUES (?, ?, ?, ?)
                """,
                (user_id, DEFAULT_IDLE_LIMIT_SECONDS, DEFAULT_BREAK_REMINDER_SECONDS, now_iso),
            )
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        assert row is not None
        return _row_to_user(row)

    def get_by_id(self, user_id: int) -> User | None:
        row = self._db.fetchone("SELECT * FROM users WHERE id = ?", (user_id,))
        return _row_to_user(row) if row else None

    def get_by_username(self, username: str) -> User | None:
        row = self._db.fetchone("SELECT * FROM users WHERE username = ?", (username,))
        return _row_to_user(row) if row else None

    def update_login_failure(
        self,
        user_id: int,
        failed_attempts: int,
        locked_until_utc: datetime | None,
        now_utc: datetime,
    ) -> None:
        locked_iso = format_utc_iso(locked_until_utc) if locked_until_utc else None
        now_iso = format_utc_iso(now_utc)
        with self._db.transaction() as conn:
            conn.execute(
                """
                UPDATE users
                SET failed_login_attempts = ?, locked_until_utc = ?, updated_at_utc = ?
                WHERE id = ?
                """,
                (failed_attempts, locked_iso, now_iso, user_id),
            )

    def reset_login_failures(self, user_id: int, now_utc: datetime) -> None:
        now_iso = format_utc_iso(now_utc)
        with self._db.transaction() as conn:
            conn.execute(
                """
                UPDATE users
                SET failed_login_attempts = 0, locked_until_utc = NULL, updated_at_utc = ?
                WHERE id = ?
                """,
                (now_iso, user_id),
            )

    def update_password_hash(self, user_id: int, new_hash: str, now_utc: datetime) -> None:
        now_iso = format_utc_iso(now_utc)
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE users SET password_hash = ?, updated_at_utc = ? WHERE id = ?",
                (new_hash, now_iso, user_id),
            )

    def update_recovery_hash(
        self, user_id: int, recovery_hash: str | None, now_utc: datetime
    ) -> None:
        now_iso = format_utc_iso(now_utc)
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE users SET recovery_hash = ?, updated_at_utc = ? WHERE id = ?",
                (recovery_hash, now_iso, user_id),
            )

    def set_timeout_notice(
        self,
        user_id: int,
        reason: str | None,
        ended_at_utc: datetime | None,
        now_utc: datetime,
    ) -> None:
        ended_iso = format_utc_iso(ended_at_utc) if ended_at_utc else None
        now_iso = format_utc_iso(now_utc)
        with self._db.transaction() as conn:
            conn.execute(
                """
                UPDATE users
                SET last_timeout_reason = ?, last_timeout_at_utc = ?, updated_at_utc = ?
                WHERE id = ?
                """,
                (reason, ended_iso, now_iso, user_id),
            )


class SubjectRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def create(self, user_id: int, name: str, now_utc: datetime) -> Subject:
        clean_name = name.strip()
        now_iso = format_utc_iso(now_utc)
        with self._db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO subjects (user_id, name, is_archived, created_at_utc)
                VALUES (?, ?, 0, ?)
                """,
                (user_id, clean_name, now_iso),
            )
            row = conn.execute("SELECT * FROM subjects WHERE id = ?", (cur.lastrowid,)).fetchone()
        assert row is not None
        return _row_to_subject(row)

    def get_by_id(self, user_id: int, subject_id: int) -> Subject | None:
        row = self._db.fetchone(
            "SELECT * FROM subjects WHERE id = ? AND user_id = ?",
            (subject_id, user_id),
        )
        return _row_to_subject(row) if row else None

    def get_by_name(self, user_id: int, name: str) -> Subject | None:
        row = self._db.fetchone(
            "SELECT * FROM subjects WHERE user_id = ? AND name = ?",
            (user_id, name.strip()),
        )
        return _row_to_subject(row) if row else None

    def list_for_user(self, user_id: int, include_archived: bool = False) -> list[Subject]:
        if include_archived:
            rows = self._db.fetchall(
                "SELECT * FROM subjects WHERE user_id = ? ORDER BY name COLLATE NOCASE ASC",
                (user_id,),
            )
        else:
            rows = self._db.fetchall(
                "SELECT * FROM subjects WHERE user_id = ? AND is_archived = 0 ORDER BY name COLLATE NOCASE ASC",
                (user_id,),
            )
        return [_row_to_subject(r) for r in rows]

    def get_or_create(self, user_id: int, name: str, now_utc: datetime) -> Subject:
        existing = self.get_by_name(user_id, name)
        if existing is not None:
            if existing.is_archived:
                with self._db.transaction() as conn:
                    conn.execute(
                        "UPDATE subjects SET is_archived = 0 WHERE id = ? AND user_id = ?",
                        (existing.id, user_id),
                    )
                updated = self.get_by_id(user_id, existing.id)
                assert updated is not None
                return updated
            return existing
        return self.create(user_id, name, now_utc)


class SessionRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    _BASE_SELECT = """
        SELECT s.*, sub.name AS subject_name
        FROM sessions s
        JOIN subjects sub ON sub.id = s.subject_id
    """

    def create_active(
        self,
        *,
        user_id: int,
        subject_id: int,
        topic: str | None,
        notes: str | None,
        started_at_utc: datetime,
        lecture_mode: bool,
        lecture_idle_limit_seconds: int | None,
        now_utc: datetime,
    ) -> StudySession:
        start_iso = format_utc_iso(started_at_utc)
        now_iso = format_utc_iso(now_utc)
        with self._db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO sessions (
                    user_id, subject_id, topic, notes,
                    started_at_utc, ended_at_utc, active_seconds,
                    status, end_reason, entry_type, is_edited,
                    lecture_mode, lecture_idle_limit_seconds, last_heartbeat_at_utc,
                    created_at_utc, updated_at_utc
                ) VALUES (?, ?, ?, ?, ?, NULL, 0, 'active', NULL, 'tracked', 0, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    subject_id,
                    topic.strip() if topic and topic.strip() else None,
                    notes.strip() if notes and notes.strip() else None,
                    start_iso,
                    1 if lecture_mode else 0,
                    lecture_idle_limit_seconds if lecture_mode else None,
                    start_iso,
                    now_iso,
                    now_iso,
                ),
            )
            row = conn.execute(
                self._BASE_SELECT + " WHERE s.id = ?",
                (cur.lastrowid,),
            ).fetchone()
        assert row is not None
        return _row_to_session(row)

    def get_by_id(self, user_id: int, session_id: int) -> StudySession | None:
        row = self._db.fetchone(
            self._BASE_SELECT + " WHERE s.id = ? AND s.user_id = ?",
            (session_id, user_id),
        )
        return _row_to_session(row) if row else None

    def get_open_sessions(self, user_id: int | None = None) -> list[StudySession]:
        if user_id is None:
            rows = self._db.fetchall(
                self._BASE_SELECT + " WHERE s.status IN ('active', 'paused') ORDER BY s.started_at_utc ASC"
            )
        else:
            rows = self._db.fetchall(
                self._BASE_SELECT
                + " WHERE s.user_id = ? AND s.status IN ('active', 'paused') ORDER BY s.started_at_utc ASC",
                (user_id,),
            )
        return [_row_to_session(r) for r in rows]

    def list_for_user(
        self,
        user_id: int,
        start_utc: datetime | None = None,
        end_utc: datetime | None = None,
        include_open: bool = True,
    ) -> list[StudySession]:
        clauses = ["s.user_id = ?"]
        params: list[object] = [user_id]
        if not include_open:
            clauses.append("s.status = 'closed'")
        if start_utc is not None:
            clauses.append("(s.ended_at_utc IS NULL OR s.ended_at_utc >= ?)")
            params.append(format_utc_iso(start_utc))
        if end_utc is not None:
            clauses.append("s.started_at_utc <= ?")
            params.append(format_utc_iso(end_utc))
        sql = (
            self._BASE_SELECT
            + " WHERE "
            + " AND ".join(clauses)
            + " ORDER BY s.started_at_utc ASC"
        )
        rows = self._db.fetchall(sql, tuple(params))
        return [_row_to_session(r) for r in rows]

    def update_heartbeat(
        self,
        session_id: int,
        active_seconds: int,
        heartbeat_utc: datetime,
        now_utc: datetime,
    ) -> None:
        hb_iso = format_utc_iso(heartbeat_utc)
        now_iso = format_utc_iso(now_utc)
        with self._db.transaction() as conn:
            conn.execute(
                """
                UPDATE sessions
                SET active_seconds = ?, last_heartbeat_at_utc = ?, updated_at_utc = ?
                WHERE id = ? AND status IN ('active', 'paused')
                """,
                (active_seconds, hb_iso, now_iso, session_id),
            )

    def start_pause(
        self,
        session_id: int,
        paused_at_utc: datetime,
        active_seconds: int,
        now_utc: datetime,
    ) -> Pause:
        paused_iso = format_utc_iso(paused_at_utc)
        now_iso = format_utc_iso(now_utc)
        with self._db.transaction() as conn:
            conn.execute(
                """
                UPDATE sessions
                SET status = 'paused', active_seconds = ?, last_heartbeat_at_utc = ?, updated_at_utc = ?
                WHERE id = ? AND status = 'active'
                """,
                (active_seconds, paused_iso, now_iso, session_id),
            )
            cur = conn.execute(
                """
                INSERT INTO pauses (session_id, started_at_utc, ended_at_utc, duration_seconds)
                VALUES (?, ?, NULL, 0)
                """,
                (session_id, paused_iso),
            )
            row = conn.execute("SELECT * FROM pauses WHERE id = ?", (cur.lastrowid,)).fetchone()
        assert row is not None
        return _row_to_pause(row)

    def end_pause(
        self,
        session_id: int,
        resumed_at_utc: datetime,
        now_utc: datetime,
    ) -> Pause | None:
        resumed_iso = format_utc_iso(resumed_at_utc)
        now_iso = format_utc_iso(now_utc)
        with self._db.transaction() as conn:
            open_row = conn.execute(
                "SELECT * FROM pauses WHERE session_id = ? AND ended_at_utc IS NULL ORDER BY id DESC LIMIT 1",
                (session_id,),
            ).fetchone()
            if open_row is None:
                conn.execute(
                    "UPDATE sessions SET status = 'active', updated_at_utc = ? WHERE id = ? AND status = 'paused'",
                    (now_iso, session_id),
                )
                return None
            started_dt = parse_utc_iso(open_row["started_at_utc"])
            dur = max(0, int((resumed_at_utc - started_dt).total_seconds()))
            conn.execute(
                "UPDATE pauses SET ended_at_utc = ?, duration_seconds = ? WHERE id = ?",
                (resumed_iso, dur, open_row["id"]),
            )
            conn.execute(
                """
                UPDATE sessions
                SET status = 'active', last_heartbeat_at_utc = ?, updated_at_utc = ?
                WHERE id = ? AND status = 'paused'
                """,
                (resumed_iso, now_iso, session_id),
            )
            updated = conn.execute("SELECT * FROM pauses WHERE id = ?", (open_row["id"],)).fetchone()
        assert updated is not None
        return _row_to_pause(updated)

    def close_session(
        self,
        *,
        session_id: int,
        ended_at_utc: datetime,
        active_seconds: int,
        end_reason: str,
        now_utc: datetime,
    ) -> StudySession | None:
        ended_iso = format_utc_iso(ended_at_utc)
        now_iso = format_utc_iso(now_utc)
        with self._db.transaction() as conn:
            # Close any open pause cleanly
            open_pause = conn.execute(
                "SELECT * FROM pauses WHERE session_id = ? AND ended_at_utc IS NULL ORDER BY id DESC LIMIT 1",
                (session_id,),
            ).fetchone()
            if open_pause is not None:
                p_start = parse_utc_iso(open_pause["started_at_utc"])
                effective_pause_end = max(p_start, ended_at_utc)
                p_dur = max(0, int((effective_pause_end - p_start).total_seconds()))
                conn.execute(
                    "UPDATE pauses SET ended_at_utc = ?, duration_seconds = ? WHERE id = ?",
                    (format_utc_iso(effective_pause_end), p_dur, open_pause["id"]),
                )

            cur = conn.execute(
                """
                UPDATE sessions
                SET status = 'closed',
                    ended_at_utc = ?,
                    active_seconds = ?,
                    end_reason = ?,
                    last_heartbeat_at_utc = ?,
                    updated_at_utc = ?
                WHERE id = ? AND status IN ('active', 'paused')
                """,
                (ended_iso, max(0, active_seconds), end_reason, ended_iso, now_iso, session_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(self._BASE_SELECT + " WHERE s.id = ?", (session_id,)).fetchone()
        return _row_to_session(row) if row else None

    def update_edited_session(
        self,
        *,
        user_id: int,
        session_id: int,
        subject_id: int,
        topic: str | None,
        notes: str | None,
        now_utc: datetime,
    ) -> StudySession:
        now_iso = format_utc_iso(now_utc)
        with self._db.transaction() as conn:
            conn.execute(
                """
                UPDATE sessions
                SET subject_id = ?,
                    topic = ?,
                    notes = ?,
                    is_edited = 1,
                    updated_at_utc = ?
                WHERE id = ? AND user_id = ? AND status = 'closed'
                """,
                (
                    subject_id,
                    topic.strip() if topic and topic.strip() else None,
                    notes.strip() if notes and notes.strip() else None,
                    now_iso,
                    session_id,
                    user_id,
                ),
            )
            row = conn.execute(
                self._BASE_SELECT + " WHERE s.id = ? AND s.user_id = ?",
                (session_id, user_id),
            ).fetchone()
        assert row is not None
        return _row_to_session(row)

    def list_pauses(self, session_id: int) -> list[Pause]:
        rows = self._db.fetchall(
            "SELECT * FROM pauses WHERE session_id = ? ORDER BY started_at_utc ASC",
            (session_id,),
        )
        return [_row_to_pause(r) for r in rows]

    def list_pauses_for_sessions(self, session_ids: list[int]) -> dict[int, list[Pause]]:
        if not session_ids:
            return {}
        placeholders = ",".join("?" for _ in session_ids)
        rows = self._db.fetchall(
            f"SELECT * FROM pauses WHERE session_id IN ({placeholders}) ORDER BY started_at_utc ASC",
            tuple(session_ids),
        )
        grouped: dict[int, list[Pause]] = {sid: [] for sid in session_ids}
        for row in rows:
            p = _row_to_pause(row)
            grouped.setdefault(p.session_id, []).append(p)
        return grouped


class GoalRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def get_for_user(self, user_id: int) -> Goal:
        row = self._db.fetchone("SELECT * FROM goals WHERE user_id = ?", (user_id,))
        assert row is not None
        return _row_to_goal(row)

    def upsert(
        self,
        user_id: int,
        daily_target_seconds: int,
        monthly_target_seconds: int,
        now_utc: datetime,
    ) -> Goal:
        now_iso = format_utc_iso(now_utc)
        with self._db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO goals (user_id, daily_target_seconds, monthly_target_seconds, updated_at_utc)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    daily_target_seconds = excluded.daily_target_seconds,
                    monthly_target_seconds = excluded.monthly_target_seconds,
                    updated_at_utc = excluded.updated_at_utc
                """,
                (user_id, daily_target_seconds, monthly_target_seconds, now_iso),
            )
            row = conn.execute("SELECT * FROM goals WHERE user_id = ?", (user_id,)).fetchone()
        assert row is not None
        return _row_to_goal(row)


class SettingsRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def get_for_user(self, user_id: int) -> UserSettings:
        row = self._db.fetchone("SELECT * FROM settings WHERE user_id = ?", (user_id,))
        assert row is not None
        return _row_to_settings(row)

    def upsert(
        self,
        user_id: int,
        idle_limit_seconds: int,
        break_reminder_seconds: int,
        now_utc: datetime,
    ) -> UserSettings:
        now_iso = format_utc_iso(now_utc)
        with self._db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO settings (user_id, idle_limit_seconds, break_reminder_seconds, updated_at_utc)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    idle_limit_seconds = excluded.idle_limit_seconds,
                    break_reminder_seconds = excluded.break_reminder_seconds,
                    updated_at_utc = excluded.updated_at_utc
                """,
                (user_id, idle_limit_seconds, break_reminder_seconds, now_iso),
            )
            row = conn.execute("SELECT * FROM settings WHERE user_id = ?", (user_id,)).fetchone()
        assert row is not None
        return _row_to_settings(row)


class AuditRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def record(
        self,
        *,
        session_id: int,
        user_id: int,
        action: str,
        old_values_json: str | None,
        new_values_json: str,
        reason: str | None,
        changed_at_utc: datetime,
    ) -> AuditLogEntry:
        changed_iso = format_utc_iso(changed_at_utc)
        with self._db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO session_audit_logs (
                    session_id, user_id, action, old_values_json, new_values_json, reason, changed_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (session_id, user_id, action, old_values_json, new_values_json, reason, changed_iso),
            )
            row = conn.execute(
                "SELECT * FROM session_audit_logs WHERE id = ?",
                (cur.lastrowid,),
            ).fetchone()
        assert row is not None
        return _row_to_audit(row)

    def list_for_session(self, user_id: int, session_id: int) -> list[AuditLogEntry]:
        rows = self._db.fetchall(
            """
            SELECT * FROM session_audit_logs
            WHERE user_id = ? AND session_id = ?
            ORDER BY changed_at_utc ASC, id ASC
            """,
            (user_id, session_id),
        )
        return [_row_to_audit(r) for r in rows]

    def list_for_user(self, user_id: int) -> list[AuditLogEntry]:
        rows = self._db.fetchall(
            """
            SELECT * FROM session_audit_logs
            WHERE user_id = ?
            ORDER BY changed_at_utc DESC, id DESC
            """,
            (user_id,),
        )
        return [_row_to_audit(r) for r in rows]
