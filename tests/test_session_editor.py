"""Tests for Stage 5: Metadata-only session editing (immutable timings) and audit logs."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from study_tracker.clock import FakeClock
from study_tracker.services.auth import AuthService
from study_tracker.services.session_editor import (
    SessionEditorService,
    SessionEditorValidationError,
)
from study_tracker.services.session_engine import SessionEngine


def test_manual_session_entry_removed_and_metadata_edit_preserves_timings(repos) -> None:
    clock = FakeClock(start_utc=datetime(2026, 11, 15, 9, 0, 0, tzinfo=timezone.utc))
    auth = AuthService(repos["users"], clock)
    user = auth.register("alice", "Password123!", "Password123!")
    auth.login("alice", "Password123!")

    engine = SessionEngine(
        sessions=repos["sessions"],
        subjects=repos["subjects"],
        settings=repos["settings"],
        auth=auth,
        clock=clock,
    )
    editor = SessionEditorService(
        sessions=repos["sessions"],
        subjects=repos["subjects"],
        audit=repos["audit"],
        clock=clock,
    )

    assert not hasattr(editor, "add_manual_session")

    sess = engine.start_session(subject_name="History", topic="Ancient Rome", notes="Ch 1")
    clock.advance(5400)  # 90 minutes tracked

    # Cannot edit an active session before stopping
    with pytest.raises(SessionEditorValidationError):
        editor.edit_session(
            user_id=user.id,
            session_id=sess.id,
            subject_name="World History",
        )

    closed = engine.stop_session(reason="manual")
    assert closed is not None
    orig_start = closed.started_at_utc
    orig_end = closed.ended_at_utc
    orig_active = closed.active_seconds
    assert orig_active == 5400

    clock.advance(600)
    edited = editor.edit_session(
        user_id=user.id,
        session_id=closed.id,
        subject_name="World History",
        topic="Modern Era",
        notes="Updated chapter notes",
        reason="Corrected subject name",
    )
    assert edited.is_edited is True
    assert edited.subject_name == "World History"
    assert edited.topic == "Modern Era"
    assert edited.notes == "Updated chapter notes"
    # Timings must remain completely unchanged
    assert edited.started_at_utc == orig_start
    assert edited.ended_at_utc == orig_end
    assert edited.active_seconds == orig_active

    # Calling edit_session with timing args must fail (not accepted)
    with pytest.raises(TypeError):
        editor.edit_session(  # type: ignore[call-arg]
            user_id=user.id,
            session_id=closed.id,
            subject_name="World History",
            started_at=datetime(2026, 11, 15, 8, 0, 0, tzinfo=timezone.utc),
        )

    history = editor.get_audit_history(user.id, closed.id)
    assert [h.action for h in history] == ["edit"]
    assert history[0].old_values_json is not None
    assert "History" in history[0].old_values_json
    assert "World History" in history[0].new_values_json
