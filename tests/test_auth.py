"""Tests for Stage 1: Database schema, repositories, registration, login, lockout, and password change."""

from __future__ import annotations

from pathlib import Path

import pytest

from study_tracker.clock import FakeClock
from study_tracker.config import LOGIN_LOCKOUT_SECONDS, MAX_FAILED_LOGIN_ATTEMPTS
from study_tracker.db.connection import Database
from study_tracker.logging_setup import configure_logging
from study_tracker.services.auth import (
    AccountLockedError,
    ActiveUserAlreadyLoggedInError,
    AuthService,
    DuplicateUsernameError,
    InvalidCredentialsError,
    ValidationError,
)


def test_register_hashes_password_and_creates_defaults(auth_service: AuthService, repos) -> None:
    user = auth_service.register("Alice", "SuperSecret123!", "SuperSecret123!")

    assert user.id > 0
    assert user.username == "Alice"
    assert user.password_hash != "SuperSecret123!"
    assert user.password_hash.startswith("$argon2")

    goals = repos["goals"].get_for_user(user.id)
    settings = repos["settings"].get_for_user(user.id)
    assert goals.daily_target_seconds > 0
    assert settings.idle_limit_seconds == 300
    assert settings.break_reminder_seconds == 3000


def test_register_rejects_duplicate_and_bad_passwords(auth_service: AuthService) -> None:
    auth_service.register("alice", "Password123!", "Password123!")

    with pytest.raises(DuplicateUsernameError):
        auth_service.register("ALICE", "Password123!", "Password123!")

    with pytest.raises(ValidationError):
        auth_service.register("bob", "Password123!", "Mismatch123!")

    with pytest.raises(ValidationError):
        auth_service.register("bob", "short", "short")

    with pytest.raises(ValidationError):
        auth_service.register("x", "Password123!", "Password123!")


def test_login_logout_and_single_active_user(auth_service: AuthService) -> None:
    auth_service.register("alice", "Password123!", "Password123!")
    auth_service.register("bob", "Password456!", "Password456!")

    result = auth_service.login("alice", "Password123!")
    assert result.user.username == "alice"
    assert auth_service.current_user is not None

    with pytest.raises(ActiveUserAlreadyLoggedInError):
        auth_service.login("bob", "Password456!")

    auth_service.logout()
    assert auth_service.current_user is None

    result_bob = auth_service.login("bob", "Password456!")
    assert result_bob.user.username == "bob"


def test_lockout_after_5_failed_attempts(auth_service: AuthService, fake_clock: FakeClock) -> None:
    auth_service.register("alice", "Password123!", "Password123!")

    for _ in range(MAX_FAILED_LOGIN_ATTEMPTS - 1):
        with pytest.raises(InvalidCredentialsError):
            auth_service.login("alice", "WrongPass!")

    with pytest.raises(AccountLockedError) as exc_info:
        auth_service.login("alice", "WrongPass!")
    assert exc_info.value.remaining_seconds == LOGIN_LOCKOUT_SECONDS

    # Even the right password is rejected while locked
    with pytest.raises(AccountLockedError):
        auth_service.login("alice", "Password123!")

    # Advance past lockout duration
    fake_clock.advance(LOGIN_LOCKOUT_SECONDS + 1)
    result = auth_service.login("alice", "Password123!")
    assert result.user.username == "alice"
    assert result.user.failed_login_attempts == 0


def test_change_password_and_timeout_notice(auth_service: AuthService, fake_clock: FakeClock) -> None:
    user = auth_service.register("alice", "OldPassword123!", "OldPassword123!")
    auth_service.login("alice", "OldPassword123!")

    with pytest.raises(InvalidCredentialsError):
        auth_service.change_password(user.id, "WrongCurrent!", "NewPassword123!", "NewPassword123!")

    auth_service.change_password(user.id, "OldPassword123!", "NewPassword123!", "NewPassword123!")
    auth_service.record_timeout_logout(user.id, "idle", fake_clock.now_utc())
    assert auth_service.current_user is None

    # Old password fails, new password succeeds and returns timeout notice once
    with pytest.raises(InvalidCredentialsError):
        auth_service.login("alice", "OldPassword123!")

    res = auth_service.login("alice", "NewPassword123!")
    assert res.timeout_notice is not None
    assert res.timeout_notice.reason == "idle"
    auth_service.logout()

    res2 = auth_service.login("alice", "NewPassword123!")
    assert res2.timeout_notice is None


def test_user_data_isolation_and_foreign_keys(db: Database, auth_service: AuthService, repos, fake_clock: FakeClock) -> None:
    alice = auth_service.register("alice", "Password123!", "Password123!")
    bob = auth_service.register("bob", "Password123!", "Password123!")

    now = fake_clock.now_utc()
    sub_a = repos["subjects"].create(alice.id, "Mathematics", now)
    sub_b = repos["subjects"].create(bob.id, "Physics", now)

    assert [s.name for s in repos["subjects"].list_for_user(alice.id)] == ["Mathematics"]
    assert [s.name for s in repos["subjects"].list_for_user(bob.id)] == ["Physics"]
    assert repos["subjects"].get_by_id(alice.id, sub_b.id) is None
    assert sub_a.user_id == alice.id


def test_logging_redacts_passwords_and_notes(tmp_path: Path) -> None:
    log_path = tmp_path / "app.log"
    logger = configure_logging(log_path)
    logger.info("Attempt login password=MySecretPassword notes='Private study note'")
    for h in logger.handlers:
        h.flush()
    contents = log_path.read_text(encoding="utf-8")
    assert "MySecretPassword" not in contents
    assert "Private study note" not in contents
    assert "[REDACTED]" in contents
