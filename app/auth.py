"""Centralized caller authentication and authorization rules."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.errors import ToolError
from app.store import DataStore

VALID_ROLES = {"teen", "parent", "coach"}


@dataclass(frozen=True)
class CallerContext:
    """Authenticated caller identity from the host app."""

    caller_id: str
    role: str


def authenticate_caller(store: DataStore, caller_id: Any, role: Any) -> CallerContext:
    """Verify that role is valid and caller_id exists for that role."""
    if not isinstance(role, str) or role.strip().lower() not in VALID_ROLES:
        raise ToolError("invalid_request", "role must be one of 'teen', 'parent', or 'coach'.")
    norm_role = role.strip().lower()

    if not isinstance(caller_id, str) or not caller_id.strip():
        raise ToolError("invalid_request", "caller_id must be a non-empty string.")
    norm_id = caller_id.strip().upper()

    if norm_role == "teen":
        exists = norm_id in store.students
    elif norm_role == "parent":
        exists = norm_id in store.parents
    else:
        exists = norm_id in store.coaches

    if not exists:
        raise ToolError(
            "forbidden",
            f"Caller '{caller_id}' is not a recognized {norm_role}.",
        )
    return CallerContext(caller_id=norm_id, role=norm_role)


def get_authorized_student_ids(store: DataStore, caller: CallerContext) -> list[str]:
    """Return the ordered list of student_ids this caller is permitted to act for."""
    if caller.role == "teen":
        return [caller.caller_id]
    if caller.role == "parent":
        return list(store.parents[caller.caller_id]["student_ids"])
    return list(store.coaches[caller.caller_id]["student_ids"])


def require_student_access(
    store: DataStore, caller: CallerContext, student_id: Any
) -> dict[str, Any]:
    """Validate student_id, verify existence, and enforce caller authorization."""
    authorized_ids = get_authorized_student_ids(store, caller)

    if student_id is None or (isinstance(student_id, str) and not student_id.strip()):
        if len(authorized_ids) > 1:
            raise ToolError(
                "needs_clarification",
                "Multiple students are linked to this account; specify student_id from list_students.",
            )
        raise ToolError("invalid_request", "student_id is required.")

    if not isinstance(student_id, str):
        raise ToolError("invalid_request", "student_id must be a string.")

    sid = student_id.strip().upper()
    if sid not in store.students:
        raise ToolError("not_found", f"Student '{student_id}' was not found.")

    if sid not in authorized_ids:
        raise ToolError(
            "forbidden",
            f"Caller '{caller.caller_id}' ({caller.role}) is not authorized to access student '{sid}'.",
        )
    return store.students[sid]


def can_view_internal_faqs(caller: CallerContext) -> bool:
    """Only coaches may access internal-audience FAQs."""
    return caller.role == "coach"


def can_view_internal_session_notes(caller: CallerContext) -> bool:
    """Only coaches may see internal mentor/session notes."""
    return caller.role == "coach"
