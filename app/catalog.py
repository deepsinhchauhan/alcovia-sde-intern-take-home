"""Model-facing tool catalog exposed by GET /tools."""

from __future__ import annotations

from typing import Any

ERROR_CODES_GUIDE = (
    "Errors return {\"ok\": false, \"error\": {\"code\": ..., \"message\": ...}}. "
    "Codes: 'forbidden' = caller is not authorized for this student or identity (do not retry with guessed IDs); "
    "'not_found' = student, session, or roadmap does not exist; "
    "'invalid_request' = malformed argument or business-policy violation (explain the rule from message); "
    "'needs_clarification' = ambiguous or incomplete input (ask the user to clarify, e.g., pick a student_id or exact time)."
)

TOOL_CATALOG: list[dict[str, Any]] = [
    {
        "name": "list_students",
        "description": (
            "List the students that the authenticated caller is authorized to act for "
            "(self for teen, linked children for parent, assigned students for coach). "
            "Call this first when you need a student_id or want to disambiguate between students "
            "(such as siblings or students with similar names). Returns an empty list if no authorized "
            "student matches the optional name filter. " + ERROR_CODES_GUIDE
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Optional case-insensitive substring of the student's name to filter by.",
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_roadmap",
        "description": (
            "Fetch a student's personal roadmap of goals and milestones (with statuses and due dates). "
            "Use for questions about goals, milestones, or what is left on the roadmap. "
            "Returns 'not_found' if the student is newly onboarded and does not have a roadmap yet. "
            "If a newer progress log contradicts a milestone status, a 'warnings' list is included—always "
            "surface those warnings rather than presenting stale milestone statuses as certain. " + ERROR_CODES_GUIDE
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "Student ID (e.g. 'ST001'). Obtain from list_students if unknown.",
                }
            },
            "required": ["student_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_sessions",
        "description": (
            "List mentor sessions for an authorized student, sorted chronologically from earliest to latest. "
            "All timestamps are normalized to Asia/Kolkata (+05:30). "
            "Use status='upcoming' for future scheduled sessions, status='past' for sessions before the current time, "
            "or omit status to see all sessions (including cancelled ones). "
            "Do not use for general session policies—use search_faqs for policy rules. " + ERROR_CODES_GUIDE
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "Student ID (e.g. 'ST001').",
                },
                "status": {
                    "type": "string",
                    "enum": ["upcoming", "past"],
                    "description": "Optional filter: 'upcoming' for future scheduled sessions, 'past' for sessions before now, or omit for all.",
                },
            },
            "required": ["student_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_progress",
        "description": (
            "Fetch dated coach progress log entries for an authorized student, sorted earliest first. "
            "Optional 'from' and 'to' dates are inclusive and must use YYYY-MM-DD format. "
            "Returns an empty list when no entries fall in the requested range. " + ERROR_CODES_GUIDE
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "Student ID (e.g. 'ST012').",
                },
                "from": {
                    "type": "string",
                    "description": "Optional inclusive start date in YYYY-MM-DD format.",
                },
                "to": {
                    "type": "string",
                    "description": "Optional inclusive end date in YYYY-MM-DD format.",
                },
            },
            "required": ["student_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "search_faqs",
        "description": (
            "Search Alcovia program FAQs for general rules, policies, timings, payments, and support info. "
            "Automatically returns the most recently updated policy entry when policies were revised, and hides "
            "internal staff-only FAQs from teens and parents. Returns an empty results list when no FAQ answers "
            "the query—never invent an answer if results is empty. " + ERROR_CODES_GUIDE
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Natural-language question or keywords to search for.",
                }
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "reschedule_session",
        "description": (
            "Move an existing upcoming scheduled session to a new date and time. "
            "Only call after confirming the session_id (via list_sessions) and the exact target date/time. "
            "Enforces program rules: only 'scheduled' future sessions can be moved, at least 12 hours' notice "
            "is required from current time for both the original session and the new time, maximum 3 reschedules "
            "per student per month, no sessions during winter break (2026-12-30 to 2027-01-03), no rescheduling "
            "for paused students, and no overlap with existing student or mentor sessions. " + ERROR_CODES_GUIDE
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "session_id": {
                    "type": "string",
                    "description": "Session ID to reschedule (e.g. 'S005').",
                },
                "new_datetime": {
                    "type": "string",
                    "description": "New start date and time in ISO-8601 format with timezone offset (e.g. '2026-12-28T17:30:00+05:30').",
                },
            },
            "required": ["session_id", "new_datetime"],
            "additionalProperties": False,
        },
    },
    {
        "name": "escalate_to_coach",
        "description": (
            "Create a follow-up task for the student's assigned guidance coach when human action is needed "
            "(for example: mentor change, program pause, billing/refund request, or coach intervention). "
            "Use this rather than log_feedback whenever the coach needs to take action or follow up. " + ERROR_CODES_GUIDE
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "Student ID (e.g. 'ST009').",
                },
                "reason": {
                    "type": "string",
                    "description": "Short category/reason for escalation (e.g. 'mentor_change', 'pause_request', 'billing').",
                },
                "summary": {
                    "type": "string",
                    "description": "Clear, concise summary of what the caller requested and any relevant context or preferences.",
                },
            },
            "required": ["student_id", "reason", "summary"],
            "additionalProperties": False,
        },
    },
    {
        "name": "log_feedback",
        "description": (
            "Record feedback, praise, or a complaint about a session, workshop, or program experience for a student. "
            "Use this to log sentiment or feedback; if an issue requires coach action (like changing a mentor or "
            "pausing the program), use escalate_to_coach instead. " + ERROR_CODES_GUIDE
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "Student ID (e.g. 'ST010').",
                },
                "text": {
                    "type": "string",
                    "description": "The feedback or complaint text to record.",
                },
            },
            "required": ["student_id", "text"],
            "additionalProperties": False,
        },
    },
]
