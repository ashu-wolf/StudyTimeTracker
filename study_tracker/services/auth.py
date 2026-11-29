"""User account registration, Argon2id authentication, lockout, and password management."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from study_tracker.clock import Clock
from study_tracker.config import (
    LOGIN_LOCKOUT_SECONDS,
    MAX_FAILED_LOGIN_ATTEMPTS,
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
    """Raised on wrong username or password."""


class AccountLockedError(AuthError):
    """Raised when too many failed attempts temporarily lock the account."""

    def __init__(self, locked_until_utc: datetime, remaining_seconds: int) -> None:
        self.locked_until_utc = locked_until_utc
        self.remaining_seconds = remaining_seconds
        super().__init__(
            f"Account temporarily locked due to failed login attempts. Try again in {remaining_seconds}s."
        )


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
    """Manages user creation, manual login/logout, lockout, and password updates."""

    def __init__(
        self,
        users: UserRepository,
        clock: Clock,
        *,
        max_failed_attempts: int = MAX_FAILED_LOGIN_ATTEMPTS,
        lockout_seconds: int = LOGIN_LOCKOUT_SECONDS,
    ) -> None:
        self._users = users
        self._clock = clock
        self._max_failed_attempts = max_failed_attempts
        self._lockout_seconds = lockout_seconds
        self._hasher = PasswordHasher()
        self._current_user: User | None = None

    @property
    def current_user(self) -> User | None:
        return self._current_user

    def register(self, username: str, password: str, confirm_password: str) -> User:
        clean_username = username.strip()
        self._validate_username(clean_username)
        self._validate_passwords(password, confirm_password)

        if self._users.get_by_username(clean_username) is not None:
            raise DuplicateUsernameError("Username is already taken.")

        password_hash = self._hasher.hash(password)
        now = self._clock.now_utc()
        user = self._users.create_user(clean_username, password_hash, now)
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
            # Perform dummy hash check to avoid obvious timing leaks
            raise InvalidCredentialsError("Invalid username or password.")

        now = self._clock.now_utc()
        if user.locked_until_utc is not None:
            if now < user.locked_until_utc:
                remaining = max(1, int((user.locked_until_utc - now).total_seconds()))
                logger.warning("Blocked login attempt on locked user id=%s", user.id)
                raise AccountLockedError(user.locked_until_utc, remaining)
            # Lockout expired; reset counter before verifying
            self._users.reset_login_failures(user.id, now)
            user = self._users.get_by_id(user.id)
            assert user is not None

        if not self._verify_password(user.password_hash, password):
            new_failures = user.failed_login_attempts + 1
            if new_failures >= self._max_failed_attempts:
                locked_until = now + timedelta(seconds=self._lockout_seconds)
                self._users.update_login_failure(user.id, new_failures, locked_until, now)
                logger.warning("User id=%s locked until %s after %s failures", user.id, locked_until, new_failures)
                raise AccountLockedError(locked_until, self._lockout_seconds)

            self._users.update_login_failure(user.id, new_failures, None, now)
            logger.info("Failed login attempt %s/%s for user id=%s", new_failures, self._max_failed_attempts, user.id)
            raise InvalidCredentialsError("Invalid username or password.")

        # Rehash if Argon2 parameters changed
        if self._hasher.check_needs_rehash(user.password_hash):
            self._users.update_password_hash(user.id, self._hasher.hash(password), now)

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
