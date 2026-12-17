"""Data loading, normalization, discrepancy checks, and reset state management."""

from __future__ import annotations

import json
import re
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

IST = timezone(timedelta(hours=5, minutes=30))
WINTER_BREAK_START = date(2026, 12, 30)
WINTER_BREAK_END = date(2027, 1, 3)

_ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = _ROOT_DIR / "data"
DEFAULT_ACTIONS_LOG = _ROOT_DIR / "actions_log.jsonl"


def parse_iso_datetime(value: str) -> datetime:
    """Parse an ISO-8601 datetime string into an IST-aware datetime.

    Requires both date and time components (rejects bare dates).
    Naive full datetimes are interpreted in Asia/Kolkata (+05:30).
    """
    if not isinstance(value, str):
        raise ValueError("Datetime must be a string.")
    text = value.strip()
    if "T" not in text and " " not in text:
        raise ValueError("Datetime must include both date and time.")
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST)
    return dt.astimezone(IST)


def parse_flexible_date(value: str) -> date:
    """Parse YYYY-MM-DD or DD/MM/YYYY date strings into a date object."""
    text = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return date.fromisoformat(text)
    if re.fullmatch(r"\d{2}/\d{2}/\d{4}", text):
        return datetime.strptime(text, "%d/%m/%Y").date()
    raise ValueError(f"Unsupported date format: {value!r}")


def parse_strict_iso_date(value: str) -> date:
    """Parse a strict YYYY-MM-DD date string."""
    if not isinstance(value, str):
        raise ValueError("Date must be a string.")
    text = value.strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise ValueError(f"Date must use YYYY-MM-DD format: {value!r}")
    return date.fromisoformat(text)


class DataStore:
    """In-memory normalized store backed by the JSON files in data/."""

    def __init__(
        self,
        data_dir: Path | None = None,
        actions_log_path: Path | None = None,
    ) -> None:
        self.data_dir = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
        self.actions_log_path = (
            Path(actions_log_path) if actions_log_path else DEFAULT_ACTIONS_LOG
        )
        self.now: datetime = datetime.now(IST)
        self.students: dict[str, dict[str, Any]] = {}
        self.parents: dict[str, dict[str, Any]] = {}
        self.coaches: dict[str, dict[str, Any]] = {}
        self.roadmaps: dict[str, dict[str, Any]] = {}
        self.sessions: dict[str, dict[str, Any]] = {}
        self.progress_logs: dict[str, list[dict[str, Any]]] = {}
        self.faqs: list[dict[str, Any]] = []
        self.reschedule_counts_by_month: dict[tuple[str, str], int] = {}
        self.task_seq: int = 0
        self.feedback_seq: int = 0
        self.load()

    def _read_json(self, filename: str) -> Any:
        return json.loads((self.data_dir / filename).read_text(encoding="utf-8"))

    def load(self) -> None:
        """Load and normalize all data files from disk."""
        meta = self._read_json("meta.json")
        self.now = parse_iso_datetime(meta["now"])

        raw_students = self._read_json("students.json")
        self.students = {}
        for item in raw_students:
            sid = item["student_id"].strip().upper()
            record = deepcopy(item)
            record["student_id"] = sid
            record["name"] = record["name"].strip()
            record["coach_id"] = record["coach_id"].strip().upper()
            record["parent_ids"] = [p.strip().upper() for p in record.get("parent_ids", [])]
            self.students[sid] = record

        raw_parents = self._read_json("parents.json")
        self.parents = {}
        for item in raw_parents:
            pid = item["parent_id"].strip().upper()
            record = deepcopy(item)
            record["parent_id"] = pid
            record["student_ids"] = [s.strip().upper() for s in record.get("student_ids", [])]
            self.parents[pid] = record

        raw_coaches = self._read_json("coaches.json")
        self.coaches = {}
        for item in raw_coaches:
            cid = item["coach_id"].strip().upper()
            record = deepcopy(item)
            record["coach_id"] = cid
            record["student_ids"] = [s.strip().upper() for s in record.get("student_ids", [])]
            self.coaches[cid] = record

        raw_roadmaps = self._read_json("roadmaps.json")
        self.roadmaps = {}
        for item in raw_roadmaps:
            sid = item["student_id"].strip().upper()
            record = deepcopy(item)
            record["student_id"] = sid
            self.roadmaps[sid] = record

        raw_sessions = self._read_json("sessions.json")
        self.sessions = {}
        for item in raw_sessions:
            sess_id = item["session_id"].strip().upper()
            if sess_id in self.sessions:
                # Deduplicate identical duplicate session rows (e.g. S057)
                continue
            start_dt = parse_iso_datetime(item["start"])
            summary = (item.get("summary_for_family") or "").strip() or None
            internal_note = (item.get("internal_note") or "").strip() or None
            self.sessions[sess_id] = {
                "session_id": sess_id,
                "student_id": item["student_id"].strip().upper(),
                "mentor_id": item["mentor_id"].strip().upper(),
                "mentor_name": item["mentor_name"].strip(),
                "type": item["type"],
                "start": start_dt.isoformat(),
                "start_dt": start_dt,
                "duration_min": int(item["duration_min"]),
                "status": item["status"].strip().lower(),
                "summary": summary,
                "internal_note": internal_note,
            }

        raw_logs = self._read_json("progress_logs.json")
        self.progress_logs = {}
        for item in raw_logs:
            sid = item["student_id"].strip().upper()
            parsed_date = parse_flexible_date(item["date"])
            entry = {
                "log_id": item["log_id"].strip().upper(),
                "student_id": sid,
                "date": parsed_date.isoformat(),
                "parsed_date": parsed_date,
                "text": item["text"],
            }
            self.progress_logs.setdefault(sid, []).append(entry)

        for entries in self.progress_logs.values():
            entries.sort(key=lambda e: (e["parsed_date"], e["log_id"]))

        raw_faqs = self._read_json("faqs.json")
        latest_by_question: dict[str, dict[str, Any]] = {}
        for item in raw_faqs:
            q_key = re.sub(r"\s+", " ", item["question"].strip().lower())
            updated = parse_strict_iso_date(item["updated_at"])
            existing = latest_by_question.get(q_key)
            if existing is None or updated > existing["_parsed_updated_at"]:
                copy_item = deepcopy(item)
                copy_item["_parsed_updated_at"] = updated
                latest_by_question[q_key] = copy_item
        self.faqs = list(latest_by_question.values())

        self.reschedule_counts_by_month = {}
        self.task_seq = 0
        self.feedback_seq = 0

    def reset(self) -> None:
        """Restore initial dataset state and clear the actions log."""
        if self.actions_log_path.exists():
            self.actions_log_path.unlink()
        self.load()

    def append_action_log(self, entry: dict[str, Any]) -> None:
        """Append a JSON line to actions_log.jsonl."""
        self.actions_log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.actions_log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def next_task_id(self) -> str:
        self.task_seq += 1
        return f"T-{self.task_seq:04d}"

    def next_feedback_id(self) -> str:
        self.feedback_seq += 1
        return f"FB-{self.feedback_seq:04d}"

    def find_roadmap_discrepancies(self, student_id: str) -> list[str]:
        """Flag progress logs newer than roadmap.updated_at that contradict milestone status."""
        roadmap = self.roadmaps.get(student_id)
        if not roadmap:
            return []
        updated_at = parse_strict_iso_date(roadmap["updated_at"])
        logs = self.progress_logs.get(student_id, [])
        newer_logs = [e for e in logs if e["parsed_date"] > updated_at]
        if not newer_logs:
            return []

        negative_markers = ("pending", "not submitted", "not started", "incomplete", "delayed")
        warnings: list[str] = []
        for goal in roadmap.get("goals", []):
            for milestone in goal.get("milestones", []):
                if milestone.get("status") != "done":
                    continue
                title_lower = milestone["title"].strip().lower()
                for entry in newer_logs:
                    text_lower = entry["text"].lower()
                    if title_lower in text_lower and any(m in text_lower for m in negative_markers):
                        warnings.append(
                            f"Milestone '{milestone['title']}' ({milestone['milestone_id']}) "
                            f"is marked 'done' as of {roadmap['updated_at']}, but progress log "
                            f"{entry['log_id']} on {entry['date']} notes: {entry['text']}"
                        )
        return warnings
