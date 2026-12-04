-- Normalized SQLite schema for Study Time Tracker
-- All timestamps are stored as canonical UTC ISO-8601 strings (...Z).

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL COLLATE NOCASE UNIQUE,
    password_hash TEXT NOT NULL,
    recovery_hash TEXT NULL,
    failed_login_attempts INTEGER NOT NULL DEFAULT 0 CHECK (failed_login_attempts >= 0),
    locked_until_utc TEXT NULL,
    last_timeout_reason TEXT NULL CHECK (
        last_timeout_reason IS NULL OR last_timeout_reason IN ('idle', 'lock', 'sleep', 'shutdown', 'recovered')
    ),
    last_timeout_at_utc TEXT NULL,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS subjects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL COLLATE NOCASE,
    is_archived INTEGER NOT NULL DEFAULT 0 CHECK (is_archived IN (0, 1)),
    created_at_utc TEXT NOT NULL,
    UNIQUE (user_id, name)
);

CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE RESTRICT,
    topic TEXT NULL,
    notes TEXT NULL,
    started_at_utc TEXT NOT NULL,
    ended_at_utc TEXT NULL,
    active_seconds INTEGER NOT NULL DEFAULT 0 CHECK (active_seconds >= 0),
    status TEXT NOT NULL CHECK (status IN ('active', 'paused', 'closed')),
    end_reason TEXT NULL CHECK (
        end_reason IS NULL OR end_reason IN ('manual', 'switch', 'idle', 'lock', 'sleep', 'shutdown', 'recovered')
    ),
    entry_type TEXT NOT NULL DEFAULT 'tracked' CHECK (entry_type IN ('tracked', 'manual_entry')),
    is_edited INTEGER NOT NULL DEFAULT 0 CHECK (is_edited IN (0, 1)),
    lecture_mode INTEGER NOT NULL DEFAULT 0 CHECK (lecture_mode IN (0, 1)),
    lecture_idle_limit_seconds INTEGER NULL CHECK (
        lecture_idle_limit_seconds IS NULL OR (lecture_idle_limit_seconds > 0 AND lecture_idle_limit_seconds <= 3600)
    ),
    last_heartbeat_at_utc TEXT NULL,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pauses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    started_at_utc TEXT NOT NULL,
    ended_at_utc TEXT NULL,
    duration_seconds INTEGER NOT NULL DEFAULT 0 CHECK (duration_seconds >= 0)
);

CREATE TABLE IF NOT EXISTS session_audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    action TEXT NOT NULL CHECK (action IN ('create_manual', 'edit', 'delete')),
    old_values_json TEXT NULL,
    new_values_json TEXT NOT NULL,
    reason TEXT NULL,
    changed_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS goals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    daily_target_seconds INTEGER NOT NULL DEFAULT 14400 CHECK (daily_target_seconds >= 0),
    monthly_target_seconds INTEGER NOT NULL DEFAULT 360000 CHECK (monthly_target_seconds >= 0),
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    idle_limit_seconds INTEGER NOT NULL DEFAULT 300 CHECK (idle_limit_seconds >= 30 AND idle_limit_seconds <= 3600),
    break_reminder_seconds INTEGER NOT NULL DEFAULT 3000 CHECK (break_reminder_seconds >= 60 AND break_reminder_seconds <= 14400),
    updated_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_subjects_user_id ON subjects(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_user_started ON sessions(user_id, started_at_utc);
CREATE INDEX IF NOT EXISTS idx_sessions_user_status ON sessions(user_id, status);
CREATE INDEX IF NOT EXISTS idx_sessions_subject_id ON sessions(subject_id);
CREATE INDEX IF NOT EXISTS idx_pauses_session_id ON pauses(session_id);
CREATE INDEX IF NOT EXISTS idx_audit_session_changed ON session_audit_logs(session_id, changed_at_utc);
CREATE INDEX IF NOT EXISTS idx_audit_user_changed ON session_audit_logs(user_id, changed_at_utc);
