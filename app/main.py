"""FastAPI application entry point for the Alcovia tool layer."""

from __future__ import annotations

from typing import Any, Callable

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.auth import CallerContext, authenticate_caller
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

READ_HANDLERS: dict[str, ToolHandler] = {
    "list_students": list_students,
    "get_roadmap": get_roadmap,
    "list_sessions": list_sessions,
    "get_progress": get_progress,
    "search_faqs": search_faqs,
}

app = FastAPI(title="Alcovia Tool Layer", version="0.2.0")


class ToolCallRequest(BaseModel):
    caller_id: str
    role: str
    args: dict[str, Any] = Field(default_factory=dict)


@app.get("/tools")
def list_tools() -> dict[str, Any]:
    return {"tools": []}


@app.post("/reset")
def reset_state() -> dict[str, Any]:
    store.reset()
    return ok_response({"reset": True})


@app.post("/tools/{tool_name}")
def call_tool(tool_name: str, payload: ToolCallRequest) -> JSONResponse:
    handler = READ_HANDLERS.get(tool_name)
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
