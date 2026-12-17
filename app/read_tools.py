"""Read-only tool implementations: list_students, get_roadmap, list_sessions, get_progress, search_faqs."""

from __future__ import annotations

import re
from copy import deepcopy
from typing import Any

from app.auth import (
    CallerContext,
    can_view_internal_faqs,
    can_view_internal_session_notes,
    get_authorized_student_ids,
    require_student_access,
)
from app.errors import ToolError
from app.store import DataStore, parse_strict_iso_date

_STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "do", "does", "did",
    "can", "could", "will", "would", "should", "may", "might", "how",
    "what", "when", "where", "who", "why", "which", "i", "my", "me",
    "we", "our", "you", "your", "they", "their", "to", "for", "of",
    "in", "on", "at", "with", "by", "from", "there", "if", "and",
    "or", "be", "get", "it", "this", "that", "about", "any", "into",
    "many", "much", "times", "time", "often", "allowed", "possible",
    "happens", "happen", "tell", "explain", "know", "please", "give",
    "share", "details", "info", "information", "alcovia", "programme", "program",
}

_SYNONYM_MAP = {
    "long": "duration",
    "length": "duration",
    "minutes": "duration",
    "mins": "duration",
    "timing": "hour",
    "timings": "hour",
    "hours": "hour",
    "schedule": "hour",
    "holiday": "break",
    "holidays": "break",
    "vacation": "break",
    "christmas": "break",
    "december": "break",
    "january": "break",
    "college": "university",
    "universities": "university",
    "apply": "application",
    "applications": "application",
    "rescheduling": "reschedule",
    "rescheduled": "reschedule",
    "move": "reschedule",
    "change": "change",
    "switch": "change",
    "refunds": "refund",
    "money": "refund",
    "payments": "payment",
    "pay": "payment",
    "installment": "instalment",
    "installments": "instalment",
    "instalments": "instalment",
    "upi": "payment",
    "sessions": "session",
    "mentors": "mentor",
    "coaches": "coach",
    "parents": "parent",
    "students": "student",
    "workshops": "workshop",
    "missed": "miss",
    "misses": "miss",
    "skip": "miss",
    "skipped": "miss",
    "absent": "miss",
    "pausing": "pause",
    "paused": "pause",
    "freeze": "pause",
    "holdings": "pause",
    "reports": "report",
    "progress": "progress",
    "tracked": "track",
    "tracking": "track",
    "protected": "protect",
    "privacy": "protect",
    "private": "protect",
    "escalations": "escalation",
    "escalate": "escalation",
    "siblings": "sibling",
    "brother": "sibling",
    "sister": "sibling",
    "certificates": "certificate",
    "app": "app",
    "download": "download",
    "install": "download",
    "contact": "contact",
    "reach": "contact",
    "message": "contact",
    "renewal": "renewal",
    "renew": "renewal",
}


def _normalize_tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    tokens: set[str] = set()
    for w in words:
        if w in _STOPWORDS:
            continue
        mapped = _SYNONYM_MAP.get(w, w)
        if mapped.endswith("s") and len(mapped) > 4 and not mapped.endswith("ss"):
            mapped = mapped[:-1]
        tokens.add(mapped)
    return tokens


def serialize_student(student: dict[str, Any]) -> dict[str, Any]:
    """Return the public student summary shape without PII such as phone."""
    return {
        "student_id": student["student_id"],
        "name": student["name"],
        "grade": student["grade"],
        "coach_id": student["coach_id"],
        "status": student["status"],
    }


def serialize_session(
    session: dict[str, Any], include_internal_note: bool = False
) -> dict[str, Any]:
    """Serialize a session record, hiding internal_note unless caller is coach."""
    data: dict[str, Any] = {
        "session_id": session["session_id"],
        "student_id": session["student_id"],
        "type": session["type"],
        "mentor_name": session["mentor_name"],
        "start": session["start"],
        "duration_min": session["duration_min"],
        "status": session["status"],
        "summary": session["summary"],
    }
    if include_internal_note and session.get("internal_note") is not None:
        data["internal_note"] = session["internal_note"]
    return data


def list_students(
    store: DataStore, caller: CallerContext, args: dict[str, Any]
) -> dict[str, Any]:
    """Return students this caller can act for, optionally filtered by name substring."""
    name_filter = args.get("name")
    if name_filter is not None and not isinstance(name_filter, str):
        raise ToolError("invalid_request", "name must be a string when provided.")

    needle = name_filter.strip().lower() if isinstance(name_filter, str) else ""
    authorized_ids = get_authorized_student_ids(store, caller)

    results: list[dict[str, Any]] = []
    for sid in authorized_ids:
        student = store.students.get(sid)
        if not student:
            continue
        if needle and needle not in student["name"].lower():
            continue
        results.append(serialize_student(student))

    return {"students": results}


def get_roadmap(
    store: DataStore, caller: CallerContext, args: dict[str, Any]
) -> dict[str, Any]:
    """Return goals and milestones for an authorized student."""
    student = require_student_access(store, caller, args.get("student_id"))
    sid = student["student_id"]

    roadmap = store.roadmaps.get(sid)
    if roadmap is None:
        raise ToolError(
            "not_found",
            f"No roadmap has been created yet for student '{sid}'.",
        )

    data: dict[str, Any] = {
        "student_id": sid,
        "updated_at": roadmap["updated_at"],
        "goals": deepcopy(roadmap["goals"]),
    }
    warnings = store.find_roadmap_discrepancies(sid)
    if warnings:
        data["warnings"] = warnings
    return data


def list_sessions(
    store: DataStore, caller: CallerContext, args: dict[str, Any]
) -> dict[str, Any]:
    """Return sessions for an authorized student filtered by upcoming/past/all, sorted earliest first."""
    student = require_student_access(store, caller, args.get("student_id"))
    sid = student["student_id"]

    status_filter = args.get("status")
    if status_filter is not None:
        if not isinstance(status_filter, str) or status_filter.strip().lower() not in {
            "upcoming",
            "past",
        }:
            raise ToolError(
                "invalid_request",
                "status must be 'upcoming', 'past', or omitted.",
            )
        status_filter = status_filter.strip().lower()

    matching: list[dict[str, Any]] = []
    for sess in store.sessions.values():
        if sess["student_id"] != sid:
            continue
        if status_filter == "upcoming":
            if sess["start_dt"] < store.now or sess["status"] != "scheduled":
                continue
        elif status_filter == "past":
            if sess["start_dt"] >= store.now:
                continue
        matching.append(sess)

    matching.sort(key=lambda s: (s["start_dt"], s["session_id"]))
    include_notes = can_view_internal_session_notes(caller)
    return {
        "sessions": [
            serialize_session(s, include_internal_note=include_notes) for s in matching
        ]
    }


def get_progress(
    store: DataStore, caller: CallerContext, args: dict[str, Any]
) -> dict[str, Any]:
    """Return dated progress entries for an authorized student within an optional inclusive date range."""
    student = require_student_access(store, caller, args.get("student_id"))
    sid = student["student_id"]

    from_raw = args.get("from")
    to_raw = args.get("to")

    try:
        from_date = parse_strict_iso_date(from_raw) if from_raw is not None else None
        to_date = parse_strict_iso_date(to_raw) if to_raw is not None else None
    except ValueError as exc:
        raise ToolError("invalid_request", str(exc)) from exc

    if from_date and to_date and from_date > to_date:
        raise ToolError("invalid_request", "'from' date cannot be after 'to' date.")

    entries = []
    for entry in store.progress_logs.get(sid, []):
        d = entry["parsed_date"]
        if from_date and d < from_date:
            continue
        if to_date and d > to_date:
            continue
        entries.append(
            {
                "log_id": entry["log_id"],
                "student_id": entry["student_id"],
                "date": entry["date"],
                "text": entry["text"],
            }
        )

    return {"entries": entries}


def search_faqs(
    store: DataStore, caller: CallerContext, args: dict[str, Any]
) -> dict[str, Any]:
    """Search latest audience-appropriate FAQs matching query without guessing on unrelated queries."""
    query = args.get("query")
    if not isinstance(query, str) or not query.strip():
        raise ToolError("invalid_request", "query must be a non-empty string.")

    clean_query = re.sub(r"\s+", " ", query.strip().lower())
    q_tokens = _normalize_tokens(clean_query)
    if not q_tokens:
        return {"results": []}

    allow_internal = can_view_internal_faqs(caller)
    scored: list[tuple[float, dict[str, Any]]] = []

    for faq in store.faqs:
        if faq.get("audience") == "internal" and not allow_internal:
            continue

        q_text = faq["question"].lower()
        a_text = faq["answer"].lower()
        c_text = faq.get("category", "").lower()

        question_tokens = _normalize_tokens(q_text)
        body_tokens = question_tokens | _normalize_tokens(a_text) | _normalize_tokens(c_text)

        q_overlap = q_tokens & question_tokens
        body_overlap = q_tokens & body_tokens
        if not body_overlap:
            continue

        body_coverage = len(body_overlap) / len(q_tokens)
        question_coverage = len(q_overlap) / len(q_tokens)

        # Require strong evidence so unrelated queries don't return a weak guess.
        if len(q_tokens) == 1:
            if not body_overlap:
                continue
        elif len(q_tokens) == 2:
            if body_coverage < 1.0 and question_coverage < 0.5:
                continue
            if body_coverage <= 0.5 and len(q_overlap) == 0:
                continue
            # Prevent 1-of-2 partial match on a generic noun when the other qualifier is missing
            if len(body_overlap) < 2 and clean_query not in q_text:
                continue
        else:
            if body_coverage < 0.5 and len(q_overlap) < 2:
                continue

        phrase_bonus = 2.0 if (clean_query in q_text or q_text.rstrip("?") in clean_query) else 0.0
        score = phrase_bonus + (2.0 * question_coverage) + body_coverage + (0.15 * len(q_overlap))
        scored.append((score, faq))

    scored.sort(key=lambda item: (-item[0], item[1]["faq_id"]))

    return {
        "results": [
            {
                "faq_id": item["faq_id"],
                "question": item["question"],
                "answer": item["answer"],
                "updated_at": item["updated_at"],
            }
            for _, item in scored
        ]
    }
