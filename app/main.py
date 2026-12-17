"""FastAPI application entry point for the Alcovia tool layer."""

from __future__ import annotations

from typing import Any, Callable

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.action_tools import escalate_to_coach, log_feedback, reschedule_session
from app.auth import CallerContext, authenticate_caller
from app.catalog import TOOL_CATALOG
from app.errors import ToolError, error_response, ok_response
from app.read_tools import (
    get_progress,
    get_roadmap,
    list_sessions,
    list_students,
    search_faqs,
)
from app.store import DataStore

store = DataStore()

ToolHandler = Callable[[DataStore, CallerContext, dict[str, Any]], dict[str, Any]]

TOOL_HANDLERS: dict[str, ToolHandler] = {
    "list_students": list_students,
    "get_roadmap": get_roadmap,
    "list_sessions": list_sessions,
    "get_progress": get_progress,
    "search_faqs": search_faqs,
    "reschedule_session": reschedule_session,
    "escalate_to_coach": escalate_to_coach,
    "log_feedback": log_feedback,
}

app = FastAPI(title="Alcovia Tool Layer", version="1.0.0")


class ToolCallRequest(BaseModel):
    caller_id: str
    role: str
    args: dict[str, Any] | None = Field(default_factory=dict)


@app.exception_handler(RequestValidationError)
def handle_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
    """Return standard tool error envelope on malformed request payloads."""
    return JSONResponse(
        status_code=200,
        content=error_response(
            "invalid_request",
            f"Invalid request payload: {exc.errors()}",
        ),
    )


@app.get("/tools")
def list_tools() -> dict[str, Any]:
    """Return all available tools with model-facing descriptions and parameter schemas."""
    return {"tools": TOOL_CATALOG}


@app.post("/reset")
def reset_state() -> dict[str, Any]:
    """Restore original dataset state and clear actions_log.jsonl."""
    store.reset()
    return ok_response({"reset": True})


@app.post("/tools/{tool_name}")
def call_tool(tool_name: str, payload: ToolCallRequest) -> JSONResponse:
    """Execute a tool on behalf of an authenticated caller."""
    handler = TOOL_HANDLERS.get(tool_name)
    if handler is None:
        return JSONResponse(
            status_code=200,
            content=error_response("not_found", f"Unknown tool '{tool_name}'."),
        )
    try:
        caller = authenticate_caller(store, payload.caller_id, payload.role)
        data = handler(store, caller, payload.args or {})
        return JSONResponse(status_code=200, content=ok_response(data))
    except ToolError as exc:
        return JSONResponse(
            status_code=200,
            content=error_response(exc.code, exc.message),
        )
