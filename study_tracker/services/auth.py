"""User account registration, Argon2id authentication, password reset, and account management."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from study_tracker.clock import Clock
from study_tracker.config import (
    MAX_PASSWORD_LENGTH,
    MAX_USERNAME_LENGTH,
    MIN_PASSWORD_LENGTH,
    MIN_USERNAME_LENGTH,
)
from study_tracker.db.models import User
from study_tracker.db.repositories import UserRepository

logger = logging.getLogger("study_tracker.auth")

_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


class AuthError(Exception):
    """Base error for authentication and account operations."""


class ValidationError(AuthError):
    """Raised when registration or password-change inputs fail validation."""


class DuplicateUsernameError(AuthError):
    """Raised when registering a username that already exists."""


class InvalidCredentialsError(AuthError):
    """Raised on wrong username, password, or recovery key."""


class ActiveUserAlreadyLoggedInError(AuthError):
    """Raised when attempting to log in while another user is still logged in."""


@dataclass(frozen=True, slots=True)
class TimeoutNotice:
    reason: str
    ended_at_utc: datetime


@dataclass(frozen=True, slots=True)
class LoginResult:
    user: User
    timeout_notice: TimeoutNotice | None = None


class AuthService:
    """Manages user creation, manual login/logout, password updates, and offline password reset."""

    def __init__(self, users: UserRepository, clock: Clock) -> None:
        self._users = users
        self._clock = clock
        self._hasher = PasswordHasher()
        self._current_user: User | None = None

    @property
    def current_user(self) -> User | None:
        return self._current_user

    def register(
        self,
        username: str,
        password: str,
        confirm_password: str,
        recovery_key: str | None = None,
    ) -> User:
        clean_username = username.strip()
        self._validate_username(clean_username)
        self._validate_passwords(password, confirm_password)

        if self._users.get_by_username(clean_username) is not None:
            raise DuplicateUsernameError("Username is already taken.")

        password_hash = self._hasher.hash(password)
        clean_recovery = recovery_key.strip() if recovery_key else ""
        recovery_hash = self._hasher.hash(clean_recovery) if clean_recovery else None
        now = self._clock.now_utc()
        user = self._users.create_user(clean_username, password_hash, now, recovery_hash=recovery_hash)
        logger.info("Registered new user id=%s username=%s", user.id, user.username)
        return user

    def login(self, username: str, password: str) -> LoginResult:
        if self._current_user is not None:
            raise ActiveUserAlreadyLoggedInError(
                f"User '{self._current_user.username}' is already logged in. Log out first."
            )

        clean_username = username.strip()
        if not clean_username or not password:
            raise InvalidCredentialsError("Username and password are required.")

        user = self._users.get_by_username(clean_username)
        if user is None:
            raise InvalidCredentialsError("Invalid username or password.")

        now = self._clock.now_utc()
        if not self._verify_password(user.password_hash, password):
            logger.info("Failed login attempt for user id=%s", user.id)
            raise InvalidCredentialsError("Invalid username or password.")

        if self._hasher.check_needs_rehash(user.password_hash):
            self._users.update_password_hash(user.id, self._hasher.hash(password), now)

        if user.failed_login_attempts or user.locked_until_utc is not None:
            self._users.reset_login_failures(user.id, now)

        timeout_notice: TimeoutNotice | None = None
        if user.last_timeout_reason and user.last_timeout_at_utc:
            timeout_notice = TimeoutNotice(
                reason=user.last_timeout_reason,
                ended_at_utc=user.last_timeout_at_utc,
            )
            self._users.set_timeout_notice(user.id, None, None, now)

        fresh_user = self._users.get_by_id(user.id)
        assert fresh_user is not None
        self._current_user = fresh_user
        logger.info("User logged in id=%s username=%s", fresh_user.id, fresh_user.username)
        return LoginResult(user=fresh_user, timeout_notice=timeout_notice)

    def logout(self) -> None:
        if self._current_user is not None:
            logger.info("User logged out id=%s", self._current_user.id)
        self._current_user = None

    def record_timeout_logout(self, user_id: int, reason: str, ended_at_utc: datetime) -> None:
        """Persist timeout notice for display on next manual login and clear active user."""
        now = self._clock.now_utc()
        self._users.set_timeout_notice(user_id, reason, ended_at_utc, now)
        if self._current_user is not None and self._current_user.id == user_id:
            self._current_user = None
        logger.info("Recorded timeout logout user_id=%s reason=%s", user_id, reason)

    def change_password(
        self,
        user_id: int,
        current_password: str,
        new_password: str,
        confirm_password: str,
    ) -> None:
        user = self._users.get_by_id(user_id)
        if user is None:
            raise AuthError("User account not found.")

        if not self._verify_password(user.password_hash, current_password):
            raise InvalidCredentialsError("Current password is incorrect.")

        self._validate_passwords(new_password, confirm_password)
        if new_password == current_password:
            raise ValidationError("New password must be different from the current password.")

        now = self._clock.now_utc()
        new_hash = self._hasher.hash(new_password)
        self._users.update_password_hash(user_id, new_hash, now)
        if self._current_user is not None and self._current_user.id == user_id:
            refreshed = self._users.get_by_id(user_id)
            assert refreshed is not None
            self._current_user = refreshed
        logger.info("Password changed for user id=%s", user_id)

    def reset_password(
        self,
        username: str,
        new_password: str,
        confirm_password: str,
        recovery_key: str | None = None,
    ) -> User:
        """Reset an account password offline (verifying recovery key if one is configured)."""
        clean_username = username.strip()
        if not clean_username:
            raise ValidationError("Username is required.")

        user = self._users.get_by_username(clean_username)
        if user is None:
            raise InvalidCredentialsError("User account not found.")

        if user.recovery_hash is not None:
            clean_recovery = recovery_key.strip() if recovery_key else ""
            if not clean_recovery or not self._verify_password(user.recovery_hash, clean_recovery):
                raise InvalidCredentialsError("Invalid recovery key.")

        self._validate_passwords(new_password, confirm_password)
        now = self._clock.now_utc()
        new_hash = self._hasher.hash(new_password)
        self._users.update_password_hash(user.id, new_hash, now)
        self._users.reset_login_failures(user.id, now)
        refreshed = self._users.get_by_id(user.id)
        assert refreshed is not None
        if self._current_user is not None and self._current_user.id == refreshed.id:
            self._current_user = refreshed
        logger.info("Password reset for user id=%s", refreshed.id)
        return refreshed

    def update_recovery_key(
        self,
        user_id: int,
        current_password: str,
        recovery_key: str | None,
    ) -> None:
        """Set, update, or clear an account's optional offline recovery key."""
        user = self._users.get_by_id(user_id)
        if user is None:
            raise AuthError("User account not found.")
        if not self._verify_password(user.password_hash, current_password):
            raise InvalidCredentialsError("Current password is incorrect.")

        clean_recovery = recovery_key.strip() if recovery_key else ""
        recovery_hash = self._hasher.hash(clean_recovery) if clean_recovery else None
        now = self._clock.now_utc()
        self._users.update_recovery_hash(user_id, recovery_hash, now)
        if self._current_user is not None and self._current_user.id == user_id:
            refreshed = self._users.get_by_id(user_id)
            assert refreshed is not None
            self._current_user = refreshed
        logger.info("Recovery key updated for user id=%s configured=%s", user_id, bool(recovery_hash))

    def _verify_password(self, stored_hash: str, plain_password: str) -> bool:
        try:
            return self._hasher.verify(stored_hash, plain_password)
        except (VerifyMismatchError, InvalidHashError):
            return False

    @staticmethod
    def _validate_username(username: str) -> None:
        if len(username) < MIN_USERNAME_LENGTH or len(username) > MAX_USERNAME_LENGTH:
            raise ValidationError(
                f"Username must be between {MIN_USERNAME_LENGTH} and {MAX_USERNAME_LENGTH} characters."
            )
        if not _USERNAME_RE.match(username):
            raise ValidationError(
                "Username may only contain letters, numbers, underscores, hyphens, and dots."
            )

    @staticmethod
    def _validate_passwords(password: str, confirm_password: str) -> None:
        if len(password) < MIN_PASSWORD_LENGTH:
            raise ValidationError(
                f"Password must be at least {MIN_PASSWORD_LENGTH} characters long."
            )
        if len(password) > MAX_PASSWORD_LENGTH:
            raise ValidationError(
                f"Password must be at most {MAX_PASSWORD_LENGTH} characters long."
            )
        if password != confirm_password:
            raise ValidationError("Passwords do not match.")
