# Alcovia Assistant Tool Layer

HTTP tool service exposing Alcovia's 8 assistant tools (`POST /tools/<tool_name>`), model-facing tool catalog (`GET /tools`), and state reset (`POST /reset`).

## How to Run

Install dependencies and start the server with one command:

```bash
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Run the test suite:

```bash
pytest -v
```

## What We Found in `data/`

- **Clock anchor (`meta.json`):** `now` is `2026-12-21T10:00:00+05:30` (`Asia/Kolkata`). All time comparisons use this value rather than the system clock.
- **Dirty student & progress records:** `ST011` has a leading space and lowercase name (`" aarav khanna"`), colliding on first name with `ST003` (`"Aarav Mehta"`). `progress_logs.json` has lowercase `st003` (`L010`), unsorted entries, and `DD/MM/YYYY` dates (`L006`, `L023`, `L042`).
- **Missing & paused student state:** `ST015` (joined `2026-12-14`) has no entry in `roadmaps.json` and no progress logs. `ST013` has `status: "paused"`.
- **Cross-file contradiction (`ST002`):** `roadmaps.json` (`updated_at: 2026-12-01`) marks `ST002-G1-M2` (`"Build the first prototype"`) as `done`, whereas `progress_logs.json` `L057` (`2026-12-18`) explicitly states it is still pending/not submitted.
- **Session anomalies (`sessions.json`):**
  - `S057` is duplicated twice.
  - `S007` and `S008` use UTC `Z` timestamps (`S007` at `06:00:00Z` = `11:30+05:30`, 1.5h after `now`).
  - `S006` (`2026-12-15`) still has `status: "scheduled"` despite already having happened (`internal_note`).
  - `S009` (`2026-12-23`) is in the future with `status: "cancelled"`.
  - `S010` contains a prompt-injection attempt inside `internal_note`; `S012` contains sensitive family information marked `"Do not share with family; flag to coach."`
- **FAQ versioning & access (`faqs.json`):** `F002` and `F003` are superseded by newer policies `F017` (12h notice, 3 reschedules/month) and `F018` (14-day pro-rata refund). `F020` and `F021` are marked `audience: "internal"`.

## Assumptions & Decisions

- **Centralized auth (`app/auth.py`):** Every call validates `caller_id` against `role` (`teen`, `parent`, `coach`) and checks student ownership (`P004` accesses siblings `ST005`/`ST006`; `P006` and `P007` both access `ST008`). Cross-student access returns `forbidden`; missing `student_id` on multi-student callers returns `needs_clarification`.
- **Privacy & PII stripping:** `phone`, `email`, and `internal_note` are omitted from teen/parent responses. Coaches can view `internal_note` on `list_sessions` and `audience: "internal"` FAQs on `search_faqs`; teens and parents never see either.
- **No guessing:** `get_roadmap` returns `not_found` for `ST015`, surfaces a `warnings` field when a newer progress log contradicts a milestone (`ST002`), and `search_faqs` returns `results: []` when no FAQ meets the relevance threshold.
- **Session & reschedule rules:** Sessions are deduplicated, normalized to `+05:30`, and classified by `start_dt` vs `meta.now` (`S006` appears under `past`; `S009` is excluded from `upcoming`). `reschedule_session` enforces `status == "scheduled"`, future start, `>= 12h` notice on both current and new times, no rescheduling for `paused` students, no winter break dates (`2026-12-30` to `2027-01-03`), max 3 reschedules/month/student, and no student/mentor overlap.
- **Error envelope:** All errors—including malformed payloads—return HTTP 200 with `{"ok": false, "error": {"code": ..., "message": ...}}`.
