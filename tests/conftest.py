"""Shared pytest fixtures for database, fake clock, and services."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from study_tracker.clock import FakeClock
from study_tracker.db.connection import Database
from study_tracker.db.repositories import (
    AuditRepository,
    GoalRepository,
    SessionRepository,
    SettingsRepository,
    SubjectRepository,
    UserRepository,
)
from study_tracker.services.auth import AuthService


@pytest.fixture
def fake_clock() -> FakeClock:
    return FakeClock(start_utc=datetime(2026, 11, 15, 9, 0, 0, tzinfo=timezone.utc))


@pytest.fixture
def db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "test_tracker.db")
    database.initialize()
    yield database
    database.close()


@pytest.fixture
def repos(db: Database):
    return {
        "users": UserRepository(db),
        "subjects": SubjectRepository(db),
        "sessions": SessionRepository(db),
        "goals": GoalRepository(db),
        "settings": SettingsRepository(db),
        "audit": AuditRepository(db),
    }


@pytest.fixture
def auth_service(repos, fake_clock: FakeClock) -> AuthService:
    return AuthService(repos["users"], fake_clock)
