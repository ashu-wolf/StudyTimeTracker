"""Tests for Stage 2: Session timer, pauses, switching subjects, monotonic clock, and break reminders."""

from __future__ import annotations

import pytest

from study_tracker.clock import FakeClock
from study_tracker.services.auth import AuthService
from study_tracker.services.session_engine import (
    SessionEngine,
    SessionStateError,
    SessionValidationError,
)


def _make_engine(repos, auth_service: AuthService, fake_clock: FakeClock, **kwargs) -> SessionEngine:
    return SessionEngine(
        sessions=repos["sessions"],
        subjects=repos["subjects"],
        settings=repos["settings"],
        auth=auth_service,
        clock=fake_clock,
        **kwargs,
    )


def test_start_requires_login_and_subject(repos, auth_service: AuthService, fake_clock: FakeClock) -> None:
    engine = _make_engine(repos, auth_service, fake_clock)
    with pytest.raises(SessionStateError):
        engine.start_session(subject_name="Physics")

    auth_service.register("alice", "Password123!", "Password123!")
    auth_service.login("alice", "Password123!")

    with pytest.raises(SessionValidationError):
        engine.start_session(subject_name="   ")

    sess = engine.start_session(subject_name="Physics", topic="Kinematics", notes="Ch 2")
    assert sess.status == "active"
    assert sess.subject_name == "Physics"
    assert sess.topic == "Kinematics"


def test_pause_stops_counting_and_records_pause_interval(
    repos, auth_service: AuthService, fake_clock: FakeClock
) -> None:
    auth_service.register("alice", "Password123!", "Password123!")
    auth_service.login("alice", "Password123!")
    engine = _make_engine(repos, auth_service, fake_clock)

    sess = engine.start_session(subject_name="Calculus")
    fake_clock.advance(600)  # 10 min active
    assert engine.live_active_seconds() == 600

    engine.pause_session()
    fake_clock.advance(1200)  # 20 min paused -> must NOT count
    assert engine.live_active_seconds() == 600

    engine.resume_session()
    fake_clock.advance(300)  # 5 min active
    assert engine.live_active_seconds() == 900

    closed = engine.stop_session(reason="manual")
    assert closed is not None
    assert closed.active_seconds == 900
    assert closed.end_reason == "manual"

    pauses = repos["sessions"].list_pauses(sess.id)
    assert len(pauses) == 1
    assert pauses[0].duration_seconds == 1200


def test_switch_subject_closes_previous_and_starts_new(
    repos, auth_service: AuthService, fake_clock: FakeClock
) -> None:
    auth_service.register("alice", "Password123!", "Password123!")
    user = auth_service.login("alice", "Password123!").user
    engine = _make_engine(repos, auth_service, fake_clock)

    first = engine.start_session(subject_name="Algorithms")
    fake_clock.advance(1000)
    second = engine.switch_subject(subject_name="Databases", topic="Indexes")

    closed_first = repos["sessions"].get_by_id(user.id, first.id)
    assert closed_first is not None
    assert closed_first.status == "closed"
    assert closed_first.end_reason == "switch"
    assert closed_first.active_seconds == 1000

    assert second.id != first.id
    assert second.subject_name == "Databases"
    assert second.status == "active"

    fake_clock.advance(500)
    assert engine.get_today_total_seconds() == 1500


def test_monotonic_clock_immune_to_system_clock_change(
    repos, auth_service: AuthService, fake_clock: FakeClock
) -> None:
    auth_service.register("alice", "Password123!", "Password123!")
    auth_service.login("alice", "Password123!")
    engine = _make_engine(repos, auth_service, fake_clock)

    engine.start_session(subject_name="Chemistry")
    fake_clock.advance(300)
    # Simulate user jumping system wall clock forward by 2 hours
    fake_clock.jump_wall_clock(7200)
    fake_clock.advance(120)

    assert engine.live_active_seconds() == 420
    closed = engine.stop_session(reason="manual")
    assert closed is not None
    assert closed.active_seconds == 420


def test_break_reminder_fires_after_configured_duration(
    repos, auth_service: AuthService, fake_clock: FakeClock
) -> None:
    reminders: list[int] = []
    auth_service.register("alice", "Password123!", "Password123!")
    user = auth_service.login("alice", "Password123!").user
    repos["settings"].upsert(user.id, 300, 3000, fake_clock.now_utc())

    engine = _make_engine(
        repos,
        auth_service,
        fake_clock,
        on_break_reminder=lambda secs: reminders.append(secs),
    )
    engine.start_session(subject_name="Biology")
    fake_clock.advance(2999)
    engine.tick()
    assert reminders == []

    fake_clock.advance(1)
    engine.tick()
    assert reminders == [3000]

    # Does not spam repeatedly until reset
    fake_clock.advance(60)
    engine.tick()
    assert reminders == [3000]
