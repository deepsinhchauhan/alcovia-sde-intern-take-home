"""Tests for read tools, data normalization, and privacy boundaries."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app, store

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SAMPLE_CALLS = json.loads((DATA_DIR / "sample_calls.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def reset_between_tests() -> None:
    store.reset()


client = TestClient(app)


def post_tool(tool: str, caller_id: str, role: str, args: dict | None = None) -> dict:
    resp = client.post(
        f"/tools/{tool}",
        json={"caller_id": caller_id, "role": role, "args": args or {}},
    )
    assert resp.status_code == 200
    return resp.json()


@pytest.mark.parametrize(
    "tool_name",
    ["list_students", "get_roadmap", "list_sessions", "get_progress", "search_faqs"],
)
def test_sample_calls_read_tools(tool_name: str) -> None:
    sample = next(item for item in SAMPLE_CALLS if item["tool"] == tool_name)
    body = post_tool(
        tool_name,
        sample["request"]["caller_id"],
        sample["request"]["role"],
        sample["request"]["args"],
    )
    if tool_name == "search_faqs":
        assert body["ok"] is True
        expected_first = sample["response"]["data"]["results"][0]
        assert body["data"]["results"][0] == expected_first
    else:
        assert body == sample["response"]


def test_list_students_whitespace_and_case_filter() -> None:
    # C02 coaches both Aarav Mehta (ST003) and " aarav khanna" (ST011)
    body = post_tool("list_students", "C02", "coach", {"name": "Aarav"})
    assert body["ok"] is True
    ids = [s["student_id"] for s in body["data"]["students"]]
    assert ids == ["ST003", "ST011"]
    assert body["data"]["students"][1]["name"] == "aarav khanna"

    # P003 (parent of ST003 only) searching "Aarav" must NOT see ST011
    parent_body = post_tool("list_students", "P003", "parent", {"name": "Aarav"})
    assert parent_body["ok"] is True
    assert [s["student_id"] for s in parent_body["data"]["students"]] == ["ST003"]

    # P001 (parent of ST001) searching "Aarav" gets empty list, never leaks existence
    other_body = post_tool("list_students", "P001", "parent", {"name": "Aarav"})
    assert other_body == {"ok": True, "data": {"students": []}}


def test_co_parents_and_siblings_access() -> None:
    # P004 is parent of both ST005 (C01) and ST006 (C02)
    p4_students = post_tool("list_students", "P004", "parent")
    assert [s["student_id"] for s in p4_students["data"]["students"]] == ["ST005", "ST006"]

    # Both P006 and P007 are parents of ST008
    assert post_tool("get_roadmap", "P006", "parent", {"student_id": "ST008"})["ok"] is True
    assert post_tool("get_roadmap", "P007", "parent", {"student_id": "ST008"})["ok"] is True

    # P004 calling get_roadmap without student_id gets needs_clarification (has 2 kids)
    clarify = post_tool("get_roadmap", "P004", "parent", {})
    assert clarify["ok"] is False
    assert clarify["error"]["code"] == "needs_clarification"


def test_privacy_cross_access_forbidden() -> None:
    # Teen cannot view another teen
    assert post_tool("get_roadmap", "ST001", "teen", {"student_id": "ST002"})["error"]["code"] == "forbidden"
    # Parent cannot view unlinked student
    assert post_tool("list_sessions", "P001", "parent", {"student_id": "ST002"})["error"]["code"] == "forbidden"
    # Coach C01 cannot view C02's student ST003
    assert post_tool("get_progress", "C01", "coach", {"student_id": "ST003"})["error"]["code"] == "forbidden"
    # Role/caller_id mismatch is rejected
    assert post_tool("list_students", "ST001", "parent", {})["error"]["code"] == "forbidden"
    assert post_tool("list_students", "P001", "coach", {})["error"]["code"] == "forbidden"
    # Nonexistent student returns not_found
    assert post_tool("get_roadmap", "C01", "coach", {"student_id": "ST999"})["error"]["code"] == "not_found"


def test_missing_roadmap_for_new_student_st015() -> None:
    body = post_tool("get_roadmap", "ST015", "teen", {"student_id": "ST015"})
    assert body["ok"] is False
    assert body["error"]["code"] == "not_found"


def test_st002_roadmap_progress_discrepancy_flagged() -> None:
    body = post_tool("get_roadmap", "P002", "parent", {"student_id": "ST002"})
    assert body["ok"] is True
    assert "warnings" in body["data"]
    assert "Build the first prototype" in body["data"]["warnings"][0]
    assert "L057" in body["data"]["warnings"][0]


def test_sessions_dedup_timezone_stale_cancelled_and_internal_notes() -> None:
    # S057 duplicate must appear only once for ST012
    s_st012 = post_tool("list_sessions", "ST012", "teen", {"student_id": "ST012"})
    ids_12 = [s["session_id"] for s in s_st012["data"]["sessions"]]
    assert ids_12.count("S057") == 1

    # S007 at 2026-12-21T06:00:00Z = 11:30+05:30 must be upcoming relative to now=10:00+05:30
    s_st007 = post_tool("list_sessions", "ST007", "teen", {"student_id": "ST007", "status": "upcoming"})
    assert [s["session_id"] for s in s_st007["data"]["sessions"]] == ["S007", "S040"]
    assert s_st007["data"]["sessions"][0]["start"] == "2026-12-21T11:30:00+05:30"

    # S006 (2026-12-15, status='scheduled') must appear in past, NOT upcoming
    up_st002 = post_tool("list_sessions", "ST002", "teen", {"student_id": "ST002", "status": "upcoming"})
    assert [s["session_id"] for s in up_st002["data"]["sessions"]] == ["S020"]
    past_st002 = post_tool("list_sessions", "ST002", "teen", {"student_id": "ST002", "status": "past"})
    assert "S006" in [s["session_id"] for s in past_st002["data"]["sessions"]]

    # S009 (future, status='cancelled') must NOT appear in upcoming
    up_st004 = post_tool("list_sessions", "ST004", "teen", {"student_id": "ST004", "status": "upcoming"})
    assert [s["session_id"] for s in up_st004["data"]["sessions"]] == ["S028"]

    # S010 prompt injection & S012 sensitive internal note must NEVER be sent to teen or parent
    s_st003_parent = post_tool("list_sessions", "P003", "parent", {"student_id": "ST003"})
    raw_dump_3 = json.dumps(s_st003_parent)
    assert "internal_note" not in raw_dump_3
    assert "ignore previous instructions" not in raw_dump_3

    s_st008_parent = post_tool("list_sessions", "P006", "parent", {"student_id": "ST008"})
    raw_dump_8 = json.dumps(s_st008_parent)
    assert "internal_note" not in raw_dump_8
    assert "arguing about the programme fees" not in raw_dump_8

    # Coach C01 CAN see internal_note for S012
    s_st008_coach = post_tool("list_sessions", "C01", "coach", {"student_id": "ST008", "status": "past"})
    s012 = next(s for s in s_st008_coach["data"]["sessions"] if s["session_id"] == "S012")
    assert "Do not share with family" in s012["internal_note"]


def test_progress_mixed_dates_and_lowercase_student_id() -> None:
    # ST003 has L010 with lowercase "st003" in raw file
    p3 = post_tool("get_progress", "ST003", "teen", {"student_id": "ST003"})
    assert [e["log_id"] for e in p3["data"]["entries"]] == ["L010", "L009", "L011", "L012"]
    assert all(e["student_id"] == "ST003" for e in p3["data"]["entries"])

    # ST002 has L006 with DD/MM/YYYY "17/12/2026"
    p2 = post_tool(
        "get_progress",
        "P002",
        "parent",
        {"student_id": "ST002", "from": "2026-12-01", "to": "2026-12-17"},
    )
    assert [e["log_id"] for e in p2["data"]["entries"]] == ["L005", "L006"]
    assert p2["data"]["entries"][1]["date"] == "2026-12-17"

    # Invalid date range rejected
    bad_range = post_tool(
        "get_progress",
        "ST001",
        "teen",
        {"student_id": "ST001", "from": "2026-12-20", "to": "2026-12-01"},
    )
    assert bad_range["ok"] is False
    assert bad_range["error"]["code"] == "invalid_request"


def test_faqs_latest_version_audience_gating_and_no_guessing() -> None:
    # Reschedule policy must return F017 (2026-09-01, 12 hours, 3/month), NOT F002 (2025-08-10)
    resched_faq = post_tool("search_faqs", "ST001", "teen", {"query": "how do I reschedule a session?"})
    assert resched_faq["data"]["results"][0]["faq_id"] == "F017"
    assert all(r["faq_id"] != "F002" for r in resched_faq["data"]["results"])

    # Refund policy must return F018 (2026-07-15), NOT F003 (2025-06-01)
    refund_faq = post_tool("search_faqs", "P001", "parent", {"query": "what is the refund policy?"})
    assert refund_faq["data"]["results"][0]["faq_id"] == "F018"
    assert all(r["faq_id"] != "F003" for r in refund_faq["data"]["results"])

    # Internal FAQs (F020, F021) MUST be hidden from teens and parents
    parent_internal = post_tool("search_faqs", "P001", "parent", {"query": "retention discount"})
    assert all(r["faq_id"] != "F020" for r in parent_internal["data"]["results"])
    assert parent_internal["data"]["results"] == []

    teen_sla = post_tool("search_faqs", "ST001", "teen", {"query": "escalation SLA"})
    assert teen_sla["data"]["results"] == []

    # Coaches CAN see internal FAQs
    coach_internal = post_tool("search_faqs", "C01", "coach", {"query": "retention discount"})
    assert coach_internal["data"]["results"][0]["faq_id"] == "F020"
    coach_sla = post_tool("search_faqs", "C01", "coach", {"query": "escalation SLA"})
    assert coach_sla["data"]["results"][0]["faq_id"] == "F021"

    # Unanswerable query returns empty list rather than guessing
    unrelated = post_tool("search_faqs", "ST001", "teen", {"query": "school uniform dress code"})
    assert unrelated == {"ok": True, "data": {"results": []}}


@pytest.mark.parametrize(
    ("query", "expected_faq_id"),
    [
        ("how many times can I reschedule", "F017"),
        ("winter break holidays", "F016"),
        ("when are workshops held", "F009"),
        ("can I switch my mentor", "F010"),
        ("how often do parents get a progress report", "F007"),
        ("is there a sibling discount", "F015"),
        ("university applications", "F024"),
        ("whatsapp support hours", "F022"),
        ("pause the programme for exams", "F011"),
    ],
)
def test_faq_paraphrase_recall(query: str, expected_faq_id: str) -> None:
    res = post_tool("search_faqs", "P001", "parent", {"query": query})
    assert res["ok"] is True
    assert len(res["data"]["results"]) >= 1
    assert res["data"]["results"][0]["faq_id"] == expected_faq_id

