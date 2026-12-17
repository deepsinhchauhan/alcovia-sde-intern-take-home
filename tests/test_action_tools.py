"""Tests for action tools, business rules, GET /tools catalog, and /reset."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app, store

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SAMPLE_CALLS = json.loads((DATA_DIR / "sample_calls.json").read_text(encoding="utf-8"))

client = TestClient(app)


@pytest.fixture(autouse=True)
def reset_between_tests() -> None:
    store.reset()
    yield
    store.reset()


def post_tool(tool: str, caller_id: str, role: str, args: dict | None = None) -> dict:
    resp = client.post(
        f"/tools/{tool}",
        json={"caller_id": caller_id, "role": role, "args": args or {}},
    )
    assert resp.status_code == 200
    return resp.json()


def read_action_log() -> list[dict]:
    if not store.actions_log_path.exists():
        return []
    lines = store.actions_log_path.read_text(encoding="utf-8").strip().splitlines()
    return [json.loads(line) for line in lines if line.strip()]


@pytest.mark.parametrize(
    "tool_name",
    ["reschedule_session", "escalate_to_coach", "log_feedback"],
)
def test_sample_calls_action_tools(tool_name: str) -> None:
    sample = next(item for item in SAMPLE_CALLS if item["tool"] == tool_name)
    body = post_tool(
        tool_name,
        sample["request"]["caller_id"],
        sample["request"]["role"],
        sample["request"]["args"],
    )
    assert body == sample["response"]
    entries = read_action_log()
    assert len(entries) == 1
    assert entries[0]["action"] == tool_name


def test_reschedule_persists_and_reset_restores() -> None:
    # Move S001 (2026-12-22) after S016 (2027-01-05) -> order in list_sessions must flip!
    res = post_tool(
        "reschedule_session",
        "ST001",
        "teen",
        {"session_id": "S001", "new_datetime": "2027-01-10T18:00:00+05:30"},
    )
    assert res["ok"] is True

    upcoming = post_tool(
        "list_sessions", "ST001", "teen", {"student_id": "ST001", "status": "upcoming"}
    )
    assert [s["session_id"] for s in upcoming["data"]["sessions"]] == ["S016", "S001"]
    assert upcoming["data"]["sessions"][1]["start"] == "2027-01-10T18:00:00+05:30"
    assert len(read_action_log()) == 1

    # Reset restores original order & clears actions_log.jsonl
    reset_resp = client.post("/reset")
    assert reset_resp.status_code == 200
    assert reset_resp.json() == {"ok": True, "data": {"reset": True}}
    assert read_action_log() == []

    upcoming_after = post_tool(
        "list_sessions", "ST001", "teen", {"student_id": "ST001", "status": "upcoming"}
    )
    assert [s["session_id"] for s in upcoming_after["data"]["sessions"]] == ["S001", "S016"]


def test_reschedule_refusals_protect_families_and_log_nothing() -> None:
    # 1. Unauthorized caller cannot reschedule another student's session
    r_unauth = post_tool(
        "reschedule_session",
        "P001",
        "parent",
        {"session_id": "S005", "new_datetime": "not-even-a-date"},
    )
    assert r_unauth["error"]["code"] == "forbidden"

    # 2. Nonexistent session -> not_found
    r_missing = post_tool(
        "reschedule_session",
        "P001",
        "parent",
        {"session_id": "S999", "new_datetime": "2026-12-28T17:30:00+05:30"},
    )
    assert r_missing["error"]["code"] == "not_found"

    # 3. Stale past session S006 (2026-12-15, status='scheduled') cannot be rescheduled
    r_past = post_tool(
        "reschedule_session",
        "P002",
        "parent",
        {"session_id": "S006", "new_datetime": "2026-12-27T17:30:00+05:30"},
    )
    assert r_past["error"]["code"] == "invalid_request"

    # 4. Cancelled session S009 cannot be rescheduled
    r_cancelled = post_tool(
        "reschedule_session",
        "ST004",
        "teen",
        {"session_id": "S009", "new_datetime": "2026-12-27T17:30:00+05:30"},
    )
    assert r_cancelled["error"]["code"] == "invalid_request"

    # 5. Completed session S010 cannot be rescheduled
    r_completed = post_tool(
        "reschedule_session",
        "ST003",
        "teen",
        {"session_id": "S010", "new_datetime": "2026-12-27T17:30:00+05:30"},
    )
    assert r_completed["error"]["code"] == "invalid_request"

    # 6. S007 starts at 2026-12-21T06:00:00Z (11:30 IST), only 1.5h after now (10:00 IST) -> < 12h notice!
    r_short_notice = post_tool(
        "reschedule_session",
        "ST007",
        "teen",
        {"session_id": "S007", "new_datetime": "2026-12-27T17:30:00+05:30"},
    )
    assert r_short_notice["error"]["code"] == "invalid_request"

    # 7. Target time < 12h from now (2026-12-21T18:00:00+05:30 is only 8h away) -> refused
    r_target_soon = post_tool(
        "reschedule_session",
        "P014",
        "parent",
        {"session_id": "S005", "new_datetime": "2026-12-21T18:00:00+05:30"},
    )
    assert r_target_soon["error"]["code"] == "invalid_request"

    # 8. Winter break dates (2026-12-30 through 2027-01-03) -> refused
    for bad_date in ("2026-12-30T17:00:00+05:30", "2027-01-01T17:00:00+05:30", "2027-01-03T17:00:00+05:30"):
        r_break = post_tool(
            "reschedule_session",
            "P014",
            "parent",
            {"session_id": "S005", "new_datetime": bad_date},
        )
        assert r_break["error"]["code"] == "invalid_request"

    # 9. Ambiguous / incomplete datetime -> needs_clarification
    r_ambig = post_tool(
        "reschedule_session",
        "P014",
        "parent",
        {"session_id": "S005", "new_datetime": "2026-12-28"},
    )
    assert r_ambig["error"]["code"] == "needs_clarification"

    # No failed attempt should be logged
    assert read_action_log() == []


def test_reschedule_monthly_limit_and_conflict_checks() -> None:
    # Mentor conflict: S002 (ST005, M01) moved to overlap S001 (ST001, M01 at 2026-12-22T18:00+05:30)
    r_mentor_conflict = post_tool(
        "reschedule_session",
        "P004",
        "parent",
        {"session_id": "S002", "new_datetime": "2026-12-22T18:15:00+05:30"},
    )
    assert r_mentor_conflict["error"]["code"] == "invalid_request"

    # Student conflict: S003 (ST006) moved to overlap S004 (ST006 at 2026-12-24T17:00+05:30)
    r_student_conflict = post_tool(
        "reschedule_session",
        "P004",
        "parent",
        {"session_id": "S003", "new_datetime": "2026-12-24T17:00:00+05:30"},
    )
    assert r_student_conflict["error"]["code"] == "invalid_request"

    # Monthly limit: ST001 can reschedule up to 3 times in Dec 2026; 4th attempt fails
    for idx, day in enumerate(("2027-01-06", "2027-01-07", "2027-01-08"), start=1):
        ok_res = post_tool(
            "reschedule_session",
            "ST001",
            "teen",
            {"session_id": "S001", "new_datetime": f"{day}T18:00:00+05:30"},
        )
        assert ok_res["ok"] is True, f"Attempt {idx} failed unexpectedly: {ok_res}"

    fourth = post_tool(
        "reschedule_session",
        "ST001",
        "teen",
        {"session_id": "S001", "new_datetime": "2027-01-09T18:00:00+05:30"},
    )
    assert fourth["ok"] is False
    assert fourth["error"]["code"] == "invalid_request"
    assert len(read_action_log()) == 3


def test_escalate_and_feedback_routing_and_validation() -> None:
    # Siblings ST005 (coach C01) and ST006 (coach C02) for parent P004 route to distinct coaches
    esc1 = post_tool(
        "escalate_to_coach",
        "P004",
        "parent",
        {"student_id": "ST005", "reason": "schedule_conflict", "summary": "Needs weekend slot."},
    )
    esc2 = post_tool(
        "escalate_to_coach",
        "P004",
        "parent",
        {"student_id": "ST006", "reason": "pause_request", "summary": "Board exams in Jan."},
    )
    assert esc1["data"]["task"]["coach_id"] == "C01"
    assert esc2["data"]["task"]["coach_id"] == "C02"
    assert esc1["data"]["task"]["task_id"] != esc2["data"]["task"]["task_id"]

    # Unauthorized escalation -> forbidden
    esc_bad = post_tool(
        "escalate_to_coach",
        "P001",
        "parent",
        {"student_id": "ST005", "reason": "test", "summary": "Attempted cross-student escalation."},
    )
    assert esc_bad["error"]["code"] == "forbidden"

    # Empty feedback text -> invalid_request
    fb_empty = post_tool(
        "log_feedback",
        "ST010",
        "teen",
        {"student_id": "ST010", "text": "   "},
    )
    assert fb_empty["error"]["code"] == "invalid_request"

    # Only the 2 valid escalations were logged
    assert len(read_action_log()) == 2


def test_tools_catalog_and_envelope_errors() -> None:
    tools_resp = client.get("/tools")
    assert tools_resp.status_code == 200
    tools = tools_resp.json()["tools"]
    names = {t["name"] for t in tools}
    assert names == {
        "list_students",
        "get_roadmap",
        "list_sessions",
        "get_progress",
        "search_faqs",
        "reschedule_session",
        "escalate_to_coach",
        "log_feedback",
    }
    for tool in tools:
        assert isinstance(tool["description"], str) and len(tool["description"]) > 40
        schema = tool["parameters"]
        assert schema["type"] == "object"
        assert "properties" in schema

    # Unknown tool returns standard error envelope
    unknown = post_tool("delete_everything", "C01", "coach", {})
    assert unknown["ok"] is False
    assert unknown["error"]["code"] == "not_found"

    # Malformed request body returns standard error envelope instead of raw 422
    bad_payload = client.post("/tools/list_students", json={"role": "parent"})
    assert bad_payload.status_code == 200
    assert bad_payload.json()["ok"] is False
    assert bad_payload.json()["error"]["code"] == "invalid_request"

    # Invalid raw JSON returns standard error envelope
    raw_bad = client.post(
        "/tools/list_students",
        content="{not valid json",
        headers={"Content-Type": "application/json"},
    )
    assert raw_bad.status_code == 200
    assert raw_bad.json()["ok"] is False
    assert raw_bad.json()["error"]["code"] == "invalid_request"


def test_paused_student_and_winter_break_escape_and_no_pii_leak() -> None:
    # ST015's S068 is initially on 2027-01-03 (winter break) -> can reschedule OUT to 2027-01-04
    escape_ok = post_tool(
        "reschedule_session",
        "ST015",
        "teen",
        {"session_id": "S068", "new_datetime": "2027-01-04T18:30:00+05:30"},
    )
    assert escape_ok["ok"] is True
    assert escape_ok["data"]["session"]["start"] == "2027-01-04T18:30:00+05:30"

    # Exact 12-hour boundary from now (2026-12-21T10:00+05:30): 21:59 fails, 22:00 succeeds
    too_soon = post_tool(
        "reschedule_session",
        "ST001",
        "teen",
        {"session_id": "S001", "new_datetime": "2026-12-21T21:59:59+05:30"},
    )
    assert too_soon["error"]["code"] == "invalid_request"

    exact_12h = post_tool(
        "reschedule_session",
        "ST001",
        "teen",
        {"session_id": "S001", "new_datetime": "2026-12-21T22:00:00+05:30"},
    )
    assert exact_12h["ok"] is True

    # Paused student ST013 cannot have a session rescheduled
    store.sessions["S900"] = {
        **store.sessions["S001"],
        "session_id": "S900",
        "student_id": "ST013",
        "start": "2026-12-28T18:00:00+05:30",
        "start_dt": store.sessions["S001"]["start_dt"].replace(day=28),
        "status": "scheduled",
    }
    paused_res = post_tool(
        "reschedule_session",
        "ST013",
        "teen",
        {"session_id": "S900", "new_datetime": "2026-12-29T18:00:00+05:30"},
    )
    assert paused_res["error"]["code"] == "invalid_request"

    # Verify no phone numbers or emails ever leak through list_students / list_sessions
    for cid, role in [("C01", "coach"), ("C02", "coach"), ("C03", "coach")]:
        ls = post_tool("list_students", cid, role, {})
        dumped = json.dumps(ls)
        assert "+91-" not in dumped
        assert "@example.com" not in dumped

