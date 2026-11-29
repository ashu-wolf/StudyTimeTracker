"""Tests for Stage 3: Idle exclusion, warning countdown, lock, sleep, shutdown, double-close, recovery, and single-instance."""

from __future__ import annotations

import sys

import pytest

from study_tracker.clock import FakeClock
from study_tracker.platform.fake import FakePlatformMonitor, FakeSingleInstanceLock
from study_tracker.services.auth import AuthService
from study_tracker.services.session_engine import SessionClosedEvent, SessionEngine


def _setup(repos, auth_service: AuthService, fake_clock: FakeClock):
    monitor = FakePlatformMonitor(fake_clock)
    warnings: list[int] = []
    cleared: list[bool] = []
    auto_logouts: list[SessionClosedEvent] = []

    engine = SessionEngine(
        sessions=repos["sessions"],
        subjects=repos["subjects"],
        settings=repos["settings"],
        auth=auth_service,
        clock=fake_clock,
        platform_monitor=monitor,
        heartbeat_interval_seconds=30,
        on_idle_warning=lambda rem: warnings.append(rem),
        on_idle_warning_cleared=lambda: cleared.append(True),
        on_auto_logout=lambda evt: auto_logouts.append(evt),
    )
    monitor.start(
        on_lock=engine.handle_os_lock,
        on_unlock=lambda: None,
        on_sleep=engine.handle_os_sleep,
        on_resume=lambda: None,
        on_shutdown=engine.handle_os_shutdown,
    )
    user = auth_service.register("alice", "Password123!", "Password123!")
    auth_service.login("alice", "Password123!")
    return user, monitor, engine, warnings, cleared, auto_logouts


def test_idle_warning_at_4_min_and_cancel_on_input(repos, auth_service: AuthService, fake_clock: FakeClock) -> None:
    user, monitor, engine, warnings, cleared, auto_logouts = _setup(repos, auth_service, fake_clock)
    engine.start_session(subject_name="Physics")

    # Active for 2 minutes with input at 2m
    fake_clock.advance(120)
    monitor.simulate_input()
    engine.tick()
    assert warnings == []

    # 3m59s idle -> no warning yet
    fake_clock.advance(239)
    engine.tick()
    assert warnings == []

    # 4m00s idle -> warning with 60s remaining
    fake_clock.advance(1)
    engine.tick()
    assert warnings == [60]
    assert auth_service.current_user is not None

    # User moves mouse -> warning cancelled, session continues
    fake_clock.advance(15)
    monitor.simulate_input()
    engine.tick()
    assert cleared == [True]
    assert engine.current_session is not None
    assert auto_logouts == []


def test_idle_timeout_excludes_idle_period_and_logs_out(
    repos, auth_service: AuthService, fake_clock: FakeClock
) -> None:
    user, monitor, engine, warnings, cleared, auto_logouts = _setup(repos, auth_service, fake_clock)
    start_time = fake_clock.now_utc()
    sess = engine.start_session(subject_name="Math")

    # Study actively for 10 minutes
    fake_clock.advance(600)
    monitor.simulate_input()
    last_input_time = fake_clock.now_utc()
    engine.tick()

    # Go idle for 5 minutes (300s)
    fake_clock.advance(300)
    engine.tick()

    # Session ended at last_input_time (NOT timeout fire time) and active_seconds == 600
    assert engine.current_session is None
    assert auth_service.current_user is None
    assert len(auto_logouts) == 1
    assert auto_logouts[0].reason == "idle"
    assert auto_logouts[0].ended_at_utc == last_input_time

    persisted = repos["sessions"].get_by_id(user.id, sess.id)
    assert persisted is not None
    assert persisted.status == "closed"
    assert persisted.end_reason == "idle"
    assert persisted.active_seconds == 600
    assert persisted.started_at_utc == start_time
    assert persisted.ended_at_utc == last_input_time

    # Next manual login displays why and when session ended
    login_res = auth_service.login("alice", "Password123!")
    assert login_res.timeout_notice is not None
    assert login_res.timeout_notice.reason == "idle"
    assert login_res.timeout_notice.ended_at_utc == last_input_time


def test_custom_idle_limit(repos, auth_service: AuthService, fake_clock: FakeClock) -> None:
    user, monitor, engine, warnings, _, _ = _setup(repos, auth_service, fake_clock)
    repos["settings"].upsert(user.id, idle_limit_seconds=600, break_reminder_seconds=3000, now_utc=fake_clock.now_utc())
    engine.start_session(subject_name="History")

    fake_clock.advance(300)
    engine.tick()
    assert engine.current_session is not None  # Still active at 5 min because limit is 10 min

    fake_clock.advance(240)  # 9 min idle -> warning at 60s remaining
    engine.tick()
    assert warnings == [60]

    fake_clock.advance(60)  # 10 min idle -> closes
    engine.tick()
    assert engine.current_session is None


def test_screen_lock_while_idle_ends_at_last_input_time(
    repos, auth_service: AuthService, fake_clock: FakeClock
) -> None:
    user, monitor, engine, _, _, auto_logouts = _setup(repos, auth_service, fake_clock)
    sess = engine.start_session(subject_name="Biology")

    fake_clock.advance(420)  # 7 min active
    monitor.simulate_input()
    last_input = fake_clock.now_utc()

    fake_clock.advance(180)  # 3 min idle (below 5 min limit)
    monitor.trigger_lock()

    persisted = repos["sessions"].get_by_id(user.id, sess.id)
    assert persisted is not None
    assert persisted.end_reason == "lock"
    assert persisted.active_seconds == 420
    assert persisted.ended_at_utc == last_input
    assert auth_service.current_user is None
    assert len(auto_logouts) == 1


def test_lock_followed_by_sleep_does_not_double_close(
    repos, auth_service: AuthService, fake_clock: FakeClock
) -> None:
    user, monitor, engine, _, _, auto_logouts = _setup(repos, auth_service, fake_clock)
    sess = engine.start_session(subject_name="Chemistry")

    fake_clock.advance(200)
    monitor.simulate_input()

    # Rapidly fire lock then sleep then shutdown
    monitor.trigger_lock()
    monitor.trigger_sleep()
    monitor.trigger_shutdown()

    persisted = repos["sessions"].get_by_id(user.id, sess.id)
    assert persisted is not None
    assert persisted.status == "closed"
    assert persisted.end_reason == "lock"
    assert len(auto_logouts) == 1


def test_sleep_and_shutdown_stop_session_without_counting_sleep_time(
    repos, auth_service: AuthService, fake_clock: FakeClock
) -> None:
    user, monitor, engine, _, _, _ = _setup(repos, auth_service, fake_clock)
    s1 = engine.start_session(subject_name="CS")
    fake_clock.advance(500)
    monitor.simulate_input()
    suspend_time = fake_clock.now_utc()

    monitor.trigger_sleep()
    # 4 hours pass while PC is asleep
    fake_clock.advance(4 * 3600)
    monitor.trigger_resume()

    p1 = repos["sessions"].get_by_id(user.id, s1.id)
    assert p1 is not None
    assert p1.end_reason == "sleep"
    assert p1.active_seconds == 500
    assert p1.ended_at_utc == suspend_time
    assert auth_service.current_user is None

    # Re-login and test shutdown
    auth_service.login("alice", "Password123!")
    s2 = engine.start_session(subject_name="CS")
    fake_clock.advance(150)
    monitor.simulate_input()
    monitor.trigger_shutdown()
    p2 = repos["sessions"].get_by_id(user.id, s2.id)
    assert p2 is not None
    assert p2.end_reason == "shutdown"
    assert p2.active_seconds == 150


def test_idle_and_lock_still_apply_while_paused(
    repos, auth_service: AuthService, fake_clock: FakeClock
) -> None:
    user, monitor, engine, _, _, _ = _setup(repos, auth_service, fake_clock)
    s1 = engine.start_session(subject_name="Economics")
    fake_clock.advance(300)
    monitor.simulate_input()

    engine.pause_session()
    pause_time = fake_clock.now_utc()

    # Wait 5 min while paused -> idle timeout triggers, active_seconds stays 300
    fake_clock.advance(300)
    engine.tick()
    p1 = repos["sessions"].get_by_id(user.id, s1.id)
    assert p1 is not None
    assert p1.status == "closed"
    assert p1.end_reason == "idle"
    assert p1.active_seconds == 300
    assert p1.ended_at_utc == pause_time
    assert auth_service.current_user is None

    # Re-login, pause, then lock
    auth_service.login("alice", "Password123!")
    s2 = engine.start_session(subject_name="Economics")
    fake_clock.advance(100)
    monitor.simulate_input()
    engine.pause_session()
    fake_clock.advance(60)
    monitor.trigger_lock()

    p2 = repos["sessions"].get_by_id(user.id, s2.id)
    assert p2 is not None
    assert p2.end_reason == "lock"
    assert p2.active_seconds == 100


def test_heartbeat_and_crash_recovery(repos, auth_service: AuthService, fake_clock: FakeClock) -> None:
    user, monitor, engine, _, _, _ = _setup(repos, auth_service, fake_clock)
    sess = engine.start_session(subject_name="Literature")

    # Advance 30s -> heartbeat saved
    fake_clock.advance(30)
    monitor.simulate_input()
    engine.tick()
    hb1_time = fake_clock.now_utc()

    # Advance 20s (before next 30s heartbeat) then simulate crash (new SessionEngine starts later)
    fake_clock.advance(20)
    monitor.simulate_input()
    fake_clock.advance(600)  # PC was off / crashed for 10 min

    fresh_auth = AuthService(repos["users"], fake_clock)
    fresh_engine = SessionEngine(
        sessions=repos["sessions"],
        subjects=repos["subjects"],
        settings=repos["settings"],
        auth=fresh_auth,
        clock=fake_clock,
    )
    recovered = fresh_engine.recover_unfinished_sessions()
    assert len(recovered) == 1
    assert recovered[0].id == sess.id
    assert recovered[0].status == "closed"
    assert recovered[0].end_reason == "recovered"
    assert recovered[0].ended_at_utc == hb1_time
    assert recovered[0].active_seconds == 30

    login_res = fresh_auth.login("alice", "Password123!")
    assert login_res.timeout_notice is not None
    assert login_res.timeout_notice.reason == "recovered"
    assert login_res.timeout_notice.ended_at_utc == hb1_time


def test_single_instance_lock_prevents_second_copy() -> None:
    shared: dict[str, bool] = {}
    lock1 = FakeSingleInstanceLock(shared, "app")
    lock2 = FakeSingleInstanceLock(shared, "app")
    assert lock1.acquire() is True
    assert lock2.acquire() is False
    lock1.release()
    assert lock2.acquire() is True
    lock2.release()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only native API sanity check")
def test_windows_native_idle_and_mutex() -> None:
    from study_tracker.platform.windows import WindowsPlatformMonitor, WindowsSingleInstanceLock

    mon = WindowsPlatformMonitor()
    idle = mon.get_idle_seconds()
    assert isinstance(idle, float)
    assert idle >= 0.0

    mutex_name = "Local\\StudyTimeTracker_Pytest_Mutex_Check"
    l1 = WindowsSingleInstanceLock(mutex_name)
    l2 = WindowsSingleInstanceLock(mutex_name)
    try:
        assert l1.acquire() is True
        assert l2.acquire() is False
    finally:
        l1.release()
        l2.release()
