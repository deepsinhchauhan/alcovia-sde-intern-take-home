"""Action tool implementations: reschedule_session, escalate_to_coach, log_feedback."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from app.auth import (
    CallerContext,
    can_view_internal_session_notes,
    require_student_access,
)
from app.errors import ToolError
from app.read_tools import serialize_session
from app.store import (
    WINTER_BREAK_END,
    WINTER_BREAK_START,
    DataStore,
    parse_iso_datetime,
)

MIN_RESCHEDULE_NOTICE = timedelta(hours=12)
MAX_RESCHEDULES_PER_MONTH = 3


def _require_non_empty_str(args: dict[str, Any], key: str) -> str:
    value = args.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ToolError("invalid_request", f"{key} must be a non-empty string.")
    return value.strip()


def reschedule_session(
    store: DataStore, caller: CallerContext, args: dict[str, Any]
) -> dict[str, Any]:
    """Move an upcoming scheduled session to a new datetime after policy checks."""
    session_id_raw = _require_non_empty_str(args, "session_id")
    session_id = session_id_raw.upper()

    session = store.sessions.get(session_id)
    if session is None:
        raise ToolError("not_found", f"Session '{session_id_raw}' was not found.")

    student = require_student_access(store, caller, session["student_id"])
    sid = student["student_id"]

    new_dt_raw = args.get("new_datetime")
    if new_dt_raw is None or (isinstance(new_dt_raw, str) and not new_dt_raw.strip()):
        raise ToolError(
            "needs_clarification",
            "Please provide new_datetime as an ISO-8601 date and time (e.g. '2026-12-28T17:30:00+05:30').",
        )
    if not isinstance(new_dt_raw, str):
        raise ToolError("invalid_request", "new_datetime must be a string.")

    try:
        new_dt = parse_iso_datetime(new_dt_raw)
    except ValueError as exc:
        raise ToolError(
            "needs_clarification",
            f"Could not parse '{new_dt_raw}' as a full date and time ({exc}). "
            "Ask the user for an exact date and time in ISO-8601 format such as '2026-12-28T17:30:00+05:30'.",
        ) from exc

    if student["status"] == "paused":
        raise ToolError(
            "invalid_request",
            f"Cannot reschedule session '{session_id}' while student '{sid}' has status 'paused'.",
        )

    if session["status"] != "scheduled":
        raise ToolError(
            "invalid_request",
            f"Session '{session_id}' has status '{session['status']}' and cannot be rescheduled.",
        )

    if session["start_dt"] <= store.now:
        raise ToolError(
            "invalid_request",
            f"Session '{session_id}' is already in the past ({session['start']}) and cannot be rescheduled.",
        )

    if session["start_dt"] - store.now < MIN_RESCHEDULE_NOTICE:
        raise ToolError(
            "invalid_request",
            f"Session '{session_id}' starts at {session['start']}, which is less than the required 12 hours' notice from now.",
        )

    if new_dt - store.now < MIN_RESCHEDULE_NOTICE:
        raise ToolError(
            "invalid_request",
            f"Requested time '{new_dt.isoformat()}' must be at least 12 hours in the future.",
        )

    if new_dt == session["start_dt"]:
        raise ToolError(
            "invalid_request",
            f"Session '{session_id}' is already scheduled at {session['start']}.",
        )

    if WINTER_BREAK_START <= new_dt.date() <= WINTER_BREAK_END:
        raise ToolError(
            "invalid_request",
            f"Cannot reschedule to {new_dt.date().isoformat()}: no sessions are held during winter break "
            f"({WINTER_BREAK_START.isoformat()} to {WINTER_BREAK_END.isoformat()}).",
        )

    month_key = (sid, store.now.strftime("%Y-%m"))
    used = store.reschedule_counts_by_month.get(month_key, 0)
    if used >= MAX_RESCHEDULES_PER_MONTH:
        raise ToolError(
            "invalid_request",
            f"Student '{sid}' has reached the limit of {MAX_RESCHEDULES_PER_MONTH} rescheduled sessions this month.",
        )

    new_end = new_dt + timedelta(minutes=session["duration_min"])
    for other_id, other in store.sessions.items():
        if other_id == session_id or other["status"] != "scheduled":
            continue
        if other["student_id"] != sid and other["mentor_id"] != session["mentor_id"]:
            continue
        other_start = other["start_dt"]
        other_end = other_start + timedelta(minutes=other["duration_min"])
        if new_dt < other_end and other_start < new_end:
            raise ToolError(
                "invalid_request",
                f"Requested time '{new_dt.isoformat()}' conflicts with existing session '{other_id}' "
                f"({other['start']}).",
            )

    old_start = session["start"]
    session["start_dt"] = new_dt
    session["start"] = new_dt.isoformat()
    store.reschedule_counts_by_month[month_key] = used + 1

    store.append_action_log(
        {
            "action": "reschedule_session",
            "timestamp": store.now.isoformat(),
            "caller_id": caller.caller_id,
            "role": caller.role,
            "student_id": sid,
            "session_id": session_id,
            "old_start": old_start,
            "new_start": session["start"],
        }
    )

    return {
        "session": serialize_session(
            session, include_internal_note=can_view_internal_session_notes(caller)
        )
    }


def escalate_to_coach(
    store: DataStore, caller: CallerContext, args: dict[str, Any]
) -> dict[str, Any]:
    """Create a follow-up task for the student's assigned coach and log it."""
    student = require_student_access(store, caller, args.get("student_id"))
    sid = student["student_id"]
    reason = _require_non_empty_str(args, "reason")
    summary = _require_non_empty_str(args, "summary")

    coach_id = student["coach_id"]
    if coach_id not in store.coaches:
        raise ToolError("not_found", f"Assigned coach '{coach_id}' was not found.")

    task_id = store.next_task_id()
    store.append_action_log(
        {
            "action": "escalate_to_coach",
            "timestamp": store.now.isoformat(),
            "caller_id": caller.caller_id,
            "role": caller.role,
            "task_id": task_id,
            "student_id": sid,
            "coach_id": coach_id,
            "reason": reason,
            "summary": summary,
        }
    )

    return {
        "task": {
            "task_id": task_id,
            "student_id": sid,
            "coach_id": coach_id,
            "reason": reason,
        }
    }


def log_feedback(
    store: DataStore, caller: CallerContext, args: dict[str, Any]
) -> dict[str, Any]:
    """Record family or coach feedback/complaint for a student in the action log."""
    student = require_student_access(store, caller, args.get("student_id"))
    sid = student["student_id"]
    text = _require_non_empty_str(args, "text")

    feedback_id = store.next_feedback_id()
    store.append_action_log(
        {
            "action": "log_feedback",
            "timestamp": store.now.isoformat(),
            "caller_id": caller.caller_id,
            "role": caller.role,
            "feedback_id": feedback_id,
            "student_id": sid,
            "text": text,
        }
    )

    return {
        "feedback": {
            "feedback_id": feedback_id,
            "student_id": sid,
        }
    }
