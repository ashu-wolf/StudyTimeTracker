"""Domain dataclasses representing persisted database records."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class User:
    id: int
    username: str
    password_hash: str
    failed_login_attempts: int
    locked_until_utc: datetime | None
    last_timeout_reason: str | None
    last_timeout_at_utc: datetime | None
    created_at_utc: datetime
    updated_at_utc: datetime
    recovery_hash: str | None = None


@dataclass(frozen=True, slots=True)
class Subject:
    id: int
    user_id: int
    name: str
    is_archived: bool
    created_at_utc: datetime


@dataclass(frozen=True, slots=True)
class Pause:
    id: int
    session_id: int
    started_at_utc: datetime
    ended_at_utc: datetime | None
    duration_seconds: int


@dataclass(frozen=True, slots=True)
class StudySession:
    id: int
    user_id: int
    subject_id: int
    subject_name: str
    topic: str | None
    notes: str | None
    started_at_utc: datetime
    ended_at_utc: datetime | None
    active_seconds: int
    status: str
    end_reason: str | None
    entry_type: str
    is_edited: bool
    lecture_mode: bool
    lecture_idle_limit_seconds: int | None
    last_heartbeat_at_utc: datetime | None
    created_at_utc: datetime
    updated_at_utc: datetime


@dataclass(frozen=True, slots=True)
class Goal:
    id: int
    user_id: int
    daily_target_seconds: int
    monthly_target_seconds: int
    updated_at_utc: datetime


@dataclass(frozen=True, slots=True)
class UserSettings:
    id: int
    user_id: int
    idle_limit_seconds: int
    break_reminder_seconds: int
    updated_at_utc: datetime


@dataclass(frozen=True, slots=True)
class AuditLogEntry:
    id: int
    session_id: int
    user_id: int
    action: str
    old_values_json: str | None
    new_values_json: str
    reason: str | None
    changed_at_utc: datetime
