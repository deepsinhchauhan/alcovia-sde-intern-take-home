"""Shared error types and response envelope helpers."""

from __future__ import annotations

from typing import Any, Literal

ErrorCode = Literal["forbidden", "not_found", "invalid_request", "needs_clarification"]


class ToolError(Exception):
    """Domain error mapped directly to the standard tool error response."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def ok_response(data: dict[str, Any]) -> dict[str, Any]:
    """Return a standard success response envelope."""
    return {"ok": True, "data": data}


def error_response(code: ErrorCode, message: str) -> dict[str, Any]:
    """Return a standard error response envelope."""
    return {"ok": False, "error": {"code": code, "message": message}}
