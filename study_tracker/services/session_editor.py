"""Metadata editing (subject, topic, notes) and audit history with immutable session timings."""

from __future__ import annotations

import json
import logging

from study_tracker.clock import Clock, format_utc_iso
from study_tracker.db.models import AuditLogEntry, StudySession
from study_tracker.db.repositories import AuditRepository, SessionRepository, SubjectRepository

logger = logging.getLogger("study_tracker.session_editor")


class SessionEditorError(Exception):
    """Base error for session metadata editing."""


class SessionEditorValidationError(SessionEditorError):
    """Raised when session edit inputs are invalid."""


class SessionEditorService:
    """Edits session subject/topic/notes with immutable audit records. Timings are never editable."""

    def __init__(
        self,
        *,
        sessions: SessionRepository,
        subjects: SubjectRepository,
        audit: AuditRepository,
        clock: Clock,
    ) -> None:
        self._sessions = sessions
        self._subjects = subjects
        self._audit = audit
        self._clock = clock

    def edit_session(
        self,
        *,
        user_id: int,
        session_id: int,
        subject_name: str,
        topic: str | None = None,
        notes: str | None = None,
        reason: str | None = None,
    ) -> StudySession:
        existing = self._sessions.get_by_id(user_id, session_id)
        if existing is None:
            raise SessionEditorValidationError("Session not found.")
        if existing.status != "closed":
            raise SessionEditorValidationError("Stop the active session before editing it.")

        clean_subject = subject_name.strip()
        if not clean_subject:
            raise SessionEditorValidationError("Subject is required.")

        now_utc = self._clock.now_utc()
        old_snapshot = self._snapshot_json(existing)
        subject = self._subjects.get_or_create(user_id, clean_subject, now_utc)
        updated = self._sessions.update_edited_session(
            user_id=user_id,
            session_id=session_id,
            subject_id=subject.id,
            topic=topic,
            notes=notes,
            now_utc=now_utc,
        )
        self._audit.record(
            session_id=updated.id,
            user_id=user_id,
            action="edit",
            old_values_json=old_snapshot,
            new_values_json=self._snapshot_json(updated),
            reason=reason.strip() if reason and reason.strip() else "Session edited",
            changed_at_utc=now_utc,
        )
        logger.info("Edited session metadata id=%s user_id=%s", updated.id, user_id)
        return updated

    def get_audit_history(self, user_id: int, session_id: int) -> list[AuditLogEntry]:
        return self._audit.list_for_session(user_id, session_id)

    @staticmethod
    def _snapshot_json(sess: StudySession) -> str:
        payload = {
            "subject_id": sess.subject_id,
            "subject_name": sess.subject_name,
            "topic": sess.topic,
            "notes_present": bool(sess.notes),
            "started_at_utc": format_utc_iso(sess.started_at_utc),
            "ended_at_utc": format_utc_iso(sess.ended_at_utc) if sess.ended_at_utc else None,
            "active_seconds": sess.active_seconds,
            "entry_type": sess.entry_type,
            "is_edited": sess.is_edited,
        }
        return json.dumps(payload, sort_keys=True)
