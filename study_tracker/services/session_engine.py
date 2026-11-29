"""Session timer state machine, heartbeat, break reminders, idle/lock/sleep handling, and crash recovery."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from study_tracker.clock import Clock, ensure_utc
from study_tracker.config import (
    DEFAULT_BREAK_REMINDER_SECONDS,
    DEFAULT_IDLE_LIMIT_SECONDS,
    HEARTBEAT_INTERVAL_SECONDS,
    IDLE_WARNING_LEAD_SECONDS,
    MAX_LECTURE_IDLE_SECONDS,
)
from study_tracker.db.models import StudySession
from study_tracker.db.repositories import SessionRepository, SettingsRepository, SubjectRepository
from study_tracker.platform.base import PlatformMonitor
from study_tracker.services.auth import AuthService
from study_tracker.services.time_splitter import compute_active_intervals, split_session_by_local_date

logger = logging.getLogger("study_tracker.session_engine")


class SessionError(Exception):
    """Base exception for session timer errors."""


class SessionValidationError(SessionError):
    """Raised when session parameters (subject, lecture duration) are invalid."""


class SessionStateError(SessionError):
    """Raised when an operation is invalid in the current session state."""


@dataclass(frozen=True, slots=True)
class LiveSessionStatus:
    state: str  # 'idle' | 'active' | 'paused'
    session_id: int | None
    subject_name: str | None
    topic: str | None
    session_active_seconds: int
    today_total_seconds: int
    lecture_mode: bool
    effective_idle_limit_seconds: int
    idle_warning_remaining_seconds: int | None


@dataclass(frozen=True, slots=True)
class SessionClosedEvent:
    session: StudySession
    reason: str
    ended_at_utc: datetime
    logged_out: bool


class SessionEngine:
    """Thread-safe study session state machine backed by SQLite and monotonic timing."""

    def __init__(
        self,
        *,
        sessions: SessionRepository,
        subjects: SubjectRepository,
        settings: SettingsRepository,
        auth: AuthService,
        clock: Clock,
        platform_monitor: PlatformMonitor | None = None,
        heartbeat_interval_seconds: int = HEARTBEAT_INTERVAL_SECONDS,
        on_idle_warning: Callable[[int], None] | None = None,
        on_idle_warning_cleared: Callable[[], None] | None = None,
        on_break_reminder: Callable[[int], None] | None = None,
        on_auto_logout: Callable[[SessionClosedEvent], None] | None = None,
    ) -> None:
        self._sessions = sessions
        self._subjects = subjects
        self._settings = settings
        self._auth = auth
        self._clock = clock
        self._platform = platform_monitor
        self._heartbeat_interval = max(1, heartbeat_interval_seconds)

        self._on_idle_warning = on_idle_warning
        self._on_idle_warning_cleared = on_idle_warning_cleared
        self._on_break_reminder = on_break_reminder
        self._on_auto_logout = on_auto_logout

        self._lock = threading.RLock()
        self._current_session: StudySession | None = None
        self._accumulated_active_seconds: float = 0.0
        self._segment_start_mono: float | None = None
        self._last_heartbeat_mono: float = 0.0
        self._pause_started_at_utc: datetime | None = None

        self._active_since_break_accumulated: float = 0.0
        self._break_reminder_sent: bool = False
        self._idle_warning_active: bool = False

    @property
    def current_session(self) -> StudySession | None:
        with self._lock:
            return self._current_session

    def get_effective_idle_limit_seconds(self) -> int:
        with self._lock:
            if self._current_session is None:
                user = self._auth.current_user
                if user is None:
                    return DEFAULT_IDLE_LIMIT_SECONDS
                return self._settings.get_for_user(user.id).idle_limit_seconds
            if (
                self._current_session.lecture_mode
                and self._current_session.lecture_idle_limit_seconds is not None
            ):
                return self._current_session.lecture_idle_limit_seconds
            return self._settings.get_for_user(self._current_session.user_id).idle_limit_seconds

    def get_break_reminder_seconds(self) -> int:
        with self._lock:
            user = self._auth.current_user
            uid = self._current_session.user_id if self._current_session else (user.id if user else None)
            if uid is None:
                return DEFAULT_BREAK_REMINDER_SECONDS
            return self._settings.get_for_user(uid).break_reminder_seconds

    def start_session(
        self,
        *,
        subject_name: str,
        topic: str | None = None,
        notes: str | None = None,
        lecture_mode: bool = False,
        lecture_idle_limit_seconds: int | None = None,
    ) -> StudySession:
        with self._lock:
            user = self._auth.current_user
            if user is None:
                raise SessionStateError("User must be logged in to start a session.")
            if self._current_session is not None:
                raise SessionStateError("A study session is already in progress.")

            clean_subject = subject_name.strip()
            if not clean_subject:
                raise SessionValidationError("Subject is required.")

            validated_lecture_limit: int | None = None
            if lecture_mode:
                if lecture_idle_limit_seconds is None:
                    raise SessionValidationError("Lecture mode requires an idle duration.")
                if lecture_idle_limit_seconds <= 0 or lecture_idle_limit_seconds > MAX_LECTURE_IDLE_SECONDS:
                    raise SessionValidationError(
                        f"Lecture mode idle limit must be between 1 and {MAX_LECTURE_IDLE_SECONDS} seconds."
                    )
                validated_lecture_limit = int(lecture_idle_limit_seconds)

            now_utc = self._clock.now_utc()
            now_mono = self._clock.monotonic()

            subject = self._subjects.get_or_create(user.id, clean_subject, now_utc)
            session = self._sessions.create_active(
                user_id=user.id,
                subject_id=subject.id,
                topic=topic,
                notes=notes,
                started_at_utc=now_utc,
                lecture_mode=lecture_mode,
                lecture_idle_limit_seconds=validated_lecture_limit,
                now_utc=now_utc,
            )

            self._current_session = session
            self._accumulated_active_seconds = 0.0
            self._segment_start_mono = now_mono
            self._last_heartbeat_mono = now_mono
            self._pause_started_at_utc = None
            self._active_since_break_accumulated = 0.0
            self._break_reminder_sent = False
            self._idle_warning_active = False

            logger.info(
                "Started session id=%s user_id=%s subject=%s lecture_mode=%s",
                session.id,
                user.id,
                subject.name,
                lecture_mode,
            )
            return session

    def pause_session(self) -> StudySession:
        with self._lock:
            if self._current_session is None:
                raise SessionStateError("No active session to pause.")
            if self._current_session.status != "active":
                raise SessionStateError("Session is already paused.")

            now_utc = self._clock.now_utc()
            now_mono = self._clock.monotonic()
            segment_elapsed = self._current_segment_elapsed(now_mono)
            self._accumulated_active_seconds += segment_elapsed
            self._segment_start_mono = None
            self._pause_started_at_utc = now_utc

            # Reset break continuous counter on manual pause
            self._active_since_break_accumulated = 0.0
            self._break_reminder_sent = False

            active_int = int(self._accumulated_active_seconds)
            self._sessions.start_pause(
                self._current_session.id,
                paused_at_utc=now_utc,
                active_seconds=active_int,
                now_utc=now_utc,
            )
            refreshed = self._sessions.get_by_id(self._current_session.user_id, self._current_session.id)
            assert refreshed is not None
            self._current_session = refreshed
            self._last_heartbeat_mono = now_mono
            logger.info("Paused session id=%s at active_seconds=%s", refreshed.id, active_int)
            return refreshed

    def resume_session(self) -> StudySession:
        with self._lock:
            if self._current_session is None:
                raise SessionStateError("No active session to resume.")
            if self._current_session.status != "paused":
                raise SessionStateError("Session is not paused.")

            now_utc = self._clock.now_utc()
            now_mono = self._clock.monotonic()
            self._sessions.end_pause(self._current_session.id, resumed_at_utc=now_utc, now_utc=now_utc)
            self._segment_start_mono = now_mono
            self._pause_started_at_utc = None
            self._last_heartbeat_mono = now_mono
            self._active_since_break_accumulated = 0.0
            self._break_reminder_sent = False

            refreshed = self._sessions.get_by_id(self._current_session.user_id, self._current_session.id)
            assert refreshed is not None
            self._current_session = refreshed
            logger.info("Resumed session id=%s", refreshed.id)
            return refreshed

    def stop_session(
        self,
        *,
        reason: str = "manual",
        ended_at_utc: datetime | None = None,
        idle_deduction_seconds: float = 0.0,
        logout_user: bool = False,
    ) -> StudySession | None:
        """Idempotently close the current session. Returns None if already closed or idle."""
        closed_event: SessionClosedEvent | None = None
        with self._lock:
            if self._current_session is None:
                if logout_user and self._auth.current_user is not None:
                    self._auth.logout()
                return None

            session = self._current_session
            now_utc = self._clock.now_utc()
            now_mono = self._clock.monotonic()

            if session.status == "active":
                raw_segment = self._current_segment_elapsed(now_mono)
                earned_segment = max(0.0, raw_segment - max(0.0, idle_deduction_seconds))
                total_active = int(self._accumulated_active_seconds + earned_segment)
            else:
                # Paused: active time stopped when paused; do not add anything.
                total_active = int(self._accumulated_active_seconds)

            effective_end = ensure_utc(ended_at_utc) if ended_at_utc is not None else now_utc
            if effective_end < session.started_at_utc:
                effective_end = session.started_at_utc
            if effective_end > now_utc:
                effective_end = now_utc

            closed = self._sessions.close_session(
                session_id=session.id,
                ended_at_utc=effective_end,
                active_seconds=total_active,
                end_reason=reason,
                now_utc=now_utc,
            )

            # Clear in-memory state immediately so a concurrent event cannot close it twice.
            self._clear_in_memory_state()

            if closed is None:
                return None

            if logout_user:
                self._auth.record_timeout_logout(closed.user_id, reason, effective_end)
                closed_event = SessionClosedEvent(
                    session=closed,
                    reason=reason,
                    ended_at_utc=effective_end,
                    logged_out=True,
                )

            logger.info(
                "Closed session id=%s reason=%s active_seconds=%s logout=%s",
                closed.id,
                reason,
                closed.active_seconds,
                logout_user,
            )

        if self._idle_warning_active and self._on_idle_warning_cleared is not None:
            self._idle_warning_active = False
            self._on_idle_warning_cleared()

        if closed_event is not None and self._on_auto_logout is not None:
            self._on_auto_logout(closed_event)

        return closed

    def switch_subject(
        self,
        *,
        subject_name: str,
        topic: str | None = None,
        notes: str | None = None,
        lecture_mode: bool = False,
        lecture_idle_limit_seconds: int | None = None,
    ) -> StudySession:
        with self._lock:
            if self._auth.current_user is None:
                raise SessionStateError("User must be logged in to switch subjects.")
            clean_subject = subject_name.strip()
            if not clean_subject:
                raise SessionValidationError("Subject is required.")
            if lecture_mode:
                if (
                    lecture_idle_limit_seconds is None
                    or lecture_idle_limit_seconds <= 0
                    or lecture_idle_limit_seconds > MAX_LECTURE_IDLE_SECONDS
                ):
                    raise SessionValidationError(
                        f"Lecture mode idle limit must be between 1 and {MAX_LECTURE_IDLE_SECONDS} seconds."
                    )

            if self._current_session is not None:
                self.stop_session(reason="switch", logout_user=False)
            return self.start_session(
                subject_name=clean_subject,
                topic=topic,
                notes=notes,
                lecture_mode=lecture_mode,
                lecture_idle_limit_seconds=lecture_idle_limit_seconds,
            )

    def logout(self) -> StudySession | None:
        """Stop any running session cleanly and log out the current user."""
        with self._lock:
            closed = self.stop_session(reason="manual", logout_user=False)
            self._auth.logout()
            return closed

    def live_active_seconds(self) -> int:
        with self._lock:
            if self._current_session is None:
                return 0
            if self._current_session.status == "active":
                return int(self._accumulated_active_seconds + self._current_segment_elapsed(self._clock.monotonic()))
            return int(self._accumulated_active_seconds)

    def get_today_total_seconds(self, user_id: int | None = None) -> int:
        with self._lock:
            uid = user_id or (self._auth.current_user.id if self._auth.current_user else None)
            if uid is None:
                return 0
            now_utc = self._clock.now_utc()
            local_tz = self._clock.local_tz()
            today_local = now_utc.astimezone(local_tz).date()

            # Query a generous UTC window around today_local to catch midnight crossings
            window_start = now_utc - timedelta(days=2)
            window_end = now_utc + timedelta(days=1)
            sessions = self._sessions.list_for_user(uid, start_utc=window_start, end_utc=window_end)
            # Also ensure current live session is included even if started >2 days ago
            if (
                self._current_session is not None
                and self._current_session.user_id == uid
                and all(s.id != self._current_session.id for s in sessions)
            ):
                sessions.append(self._current_session)

            pauses_map = self._sessions.list_pauses_for_sessions([s.id for s in sessions])
            total = 0
            live_secs = self.live_active_seconds()
            for sess in sessions:
                is_live = self._current_session is not None and sess.id == self._current_session.id
                per_day = split_session_by_local_date(
                    sess,
                    pauses_map.get(sess.id, []),
                    local_tz,
                    live_now_utc=now_utc if is_live else None,
                    live_active_seconds=live_secs if is_live else None,
                )
                total += per_day.get(today_local, 0)
            return total

    def get_live_status(self) -> LiveSessionStatus:
        with self._lock:
            user = self._auth.current_user
            today_total = self.get_today_total_seconds(user.id) if user else 0
            if self._current_session is None:
                return LiveSessionStatus(
                    state="idle",
                    session_id=None,
                    subject_name=None,
                    topic=None,
                    session_active_seconds=0,
                    today_total_seconds=today_total,
                    lecture_mode=False,
                    effective_idle_limit_seconds=self.get_effective_idle_limit_seconds(),
                    idle_warning_remaining_seconds=None,
                )

            idle_limit = self.get_effective_idle_limit_seconds()
            warning_remaining: int | None = None
            if self._idle_warning_active and self._platform is not None:
                idle_secs = self._platform.get_idle_seconds()
                warning_remaining = max(0, int(idle_limit - idle_secs))

            return LiveSessionStatus(
                state=self._current_session.status,
                session_id=self._current_session.id,
                subject_name=self._current_session.subject_name,
                topic=self._current_session.topic,
                session_active_seconds=self.live_active_seconds(),
                today_total_seconds=today_total,
                lecture_mode=self._current_session.lecture_mode,
                effective_idle_limit_seconds=idle_limit,
                idle_warning_remaining_seconds=warning_remaining,
            )

    def tick(self) -> None:
        """Periodic check (typically every 1s) for heartbeat, break reminder, and idle timeout."""
        break_callback_arg: int | None = None
        warning_remaining_arg: int | None = None
        warning_cleared = False

        with self._lock:
            if self._current_session is None:
                return

            now_utc = self._clock.now_utc()
            now_mono = self._clock.monotonic()

            # 1. Idle check (applies while BOTH active and paused)
            if self._platform is not None:
                idle_seconds = max(0.0, self._platform.get_idle_seconds())
                idle_limit = self.get_effective_idle_limit_seconds()
                warning_threshold = self._compute_warning_threshold(idle_limit)

                if idle_seconds >= idle_limit:
                    last_input_utc = self._compute_last_input_utc(now_utc, idle_seconds)
                    self.stop_session(
                        reason="idle",
                        ended_at_utc=last_input_utc,
                        idle_deduction_seconds=idle_seconds,
                        logout_user=True,
                    )
                    return

                if idle_seconds >= warning_threshold:
                    self._idle_warning_active = True
                    warning_remaining_arg = max(1, int(idle_limit - idle_seconds))
                elif self._idle_warning_active:
                    self._idle_warning_active = False
                    warning_cleared = True

            # 2. Heartbeat every 30 seconds
            if now_mono - self._last_heartbeat_mono >= self._heartbeat_interval:
                active_int = self.live_active_seconds()
                self._sessions.update_heartbeat(
                    self._current_session.id,
                    active_seconds=active_int,
                    heartbeat_utc=now_utc,
                    now_utc=now_utc,
                )
                self._last_heartbeat_mono = now_mono

            # 3. Break reminder (only accumulates while active)
            if self._current_session.status == "active" and not self._break_reminder_sent:
                break_limit = self.get_break_reminder_seconds()
                continuous = int(self._active_since_break_accumulated + self._current_segment_elapsed(now_mono))
                if continuous >= break_limit:
                    self._break_reminder_sent = True
                    break_callback_arg = continuous

        if warning_cleared and self._on_idle_warning_cleared is not None:
            self._on_idle_warning_cleared()
        if warning_remaining_arg is not None and self._on_idle_warning is not None:
            self._on_idle_warning(warning_remaining_arg)
        if break_callback_arg is not None and self._on_break_reminder is not None:
            self._on_break_reminder(break_callback_arg)

    def reset_break_reminder(self) -> None:
        """Reset continuous break counter (e.g. after break reminder is dismissed)."""
        with self._lock:
            now_mono = self._clock.monotonic()
            if self._current_session is not None and self._current_session.status == "active":
                self._accumulated_active_seconds += self._current_segment_elapsed(now_mono)
                self._segment_start_mono = now_mono
            self._active_since_break_accumulated = 0.0
            self._break_reminder_sent = False

    def handle_os_lock(self) -> StudySession | None:
        """Handle Windows session lock: immediately end session and log out.

        If the user was already idle when the screen locked, close at the last input time.
        """
        with self._lock:
            if self._current_session is None:
                if self._auth.current_user is not None:
                    self._auth.logout()
                return None

            now_utc = self._clock.now_utc()
            idle_seconds = max(0.0, self._platform.get_idle_seconds()) if self._platform else 0.0
            last_input_utc = self._compute_last_input_utc(now_utc, idle_seconds)
            # Only attribute idle deduction if user had measurable idle (>= 1s)
            deduction = idle_seconds if idle_seconds >= 1.0 else 0.0
            ended_at = last_input_utc if idle_seconds >= 1.0 else now_utc
            return self.stop_session(
                reason="lock",
                ended_at_utc=ended_at,
                idle_deduction_seconds=deduction,
                logout_user=True,
            )

    def handle_os_sleep(self) -> StudySession | None:
        """Handle Windows sleep/hibernate: immediately stop session at suspend time and log out."""
        with self._lock:
            if self._current_session is None:
                if self._auth.current_user is not None:
                    self._auth.logout()
                return None

            now_utc = self._clock.now_utc()
            idle_seconds = max(0.0, self._platform.get_idle_seconds()) if self._platform else 0.0
            idle_limit = self.get_effective_idle_limit_seconds()
            if idle_seconds >= idle_limit:
                ended_at = self._compute_last_input_utc(now_utc, idle_seconds)
                deduction = idle_seconds
            else:
                ended_at = now_utc
                deduction = 0.0
            return self.stop_session(
                reason="sleep",
                ended_at_utc=ended_at,
                idle_deduction_seconds=deduction,
                logout_user=True,
            )

    def handle_os_shutdown(self) -> StudySession | None:
        """Handle Windows sign-out or shutdown: immediately save session and log out."""
        with self._lock:
            if self._current_session is None:
                if self._auth.current_user is not None:
                    self._auth.logout()
                return None
            return self.stop_session(
                reason="shutdown",
                ended_at_utc=self._clock.now_utc(),
                idle_deduction_seconds=0.0,
                logout_user=True,
            )

    def recover_unfinished_sessions(self) -> list[StudySession]:
        """Close any sessions left active/paused after a crash or power cut at their last heartbeat."""
        recovered: list[StudySession] = []
        with self._lock:
            now_utc = self._clock.now_utc()
            open_sessions = self._sessions.get_open_sessions()
            for sess in open_sessions:
                if self._current_session is not None and sess.id == self._current_session.id:
                    continue
                hb_utc = sess.last_heartbeat_at_utc or sess.started_at_utc
                if hb_utc < sess.started_at_utc:
                    hb_utc = sess.started_at_utc
                if hb_utc > now_utc:
                    hb_utc = now_utc

                # Compute active seconds accurately up to last heartbeat if DB active_seconds lags
                pauses = self._sessions.list_pauses(sess.id)
                active_secs = sess.active_seconds
                if sess.status == "active" and active_secs == 0 and hb_utc > sess.started_at_utc:
                    intervals = compute_active_intervals(sess.started_at_utc, hb_utc, pauses)
                    active_secs = int(sum((e - s).total_seconds() for s, e in intervals))

                closed = self._sessions.close_session(
                    session_id=sess.id,
                    ended_at_utc=hb_utc,
                    active_seconds=active_secs,
                    end_reason="recovered",
                    now_utc=now_utc,
                )
                if closed is not None:
                    self._auth.record_timeout_logout(closed.user_id, "recovered", hb_utc)
                    recovered.append(closed)
                    logger.warning(
                        "Recovered orphaned session id=%s user_id=%s closed at heartbeat=%s",
                        closed.id,
                        closed.user_id,
                        hb_utc,
                    )
        return recovered

    def _current_segment_elapsed(self, now_mono: float) -> float:
        if self._segment_start_mono is None:
            return 0.0
        return max(0.0, now_mono - self._segment_start_mono)

    def _compute_last_input_utc(self, now_utc: datetime, idle_seconds: float) -> datetime:
        assert self._current_session is not None
        candidate = now_utc - timedelta(seconds=idle_seconds)
        if candidate < self._current_session.started_at_utc:
            candidate = self._current_session.started_at_utc
        if self._pause_started_at_utc is not None and candidate < self._pause_started_at_utc:
            # If user paused and had no further input, session ended at pause start (or last input if earlier? Keep >= started_at)
            pass
        return candidate

    @staticmethod
    def _compute_warning_threshold(idle_limit_seconds: int) -> float:
        if idle_limit_seconds > IDLE_WARNING_LEAD_SECONDS:
            return float(idle_limit_seconds - IDLE_WARNING_LEAD_SECONDS)
        return idle_limit_seconds * 0.8

    def _clear_in_memory_state(self) -> None:
        self._current_session = None
        self._accumulated_active_seconds = 0.0
        self._segment_start_mono = None
        self._last_heartbeat_mono = 0.0
        self._pause_started_at_utc = None
        self._active_since_break_accumulated = 0.0
        self._break_reminder_sent = False
