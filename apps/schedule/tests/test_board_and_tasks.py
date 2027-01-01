"""Board projection, tasks CRUD/reorder/carryover/split, user isolation, and task extraction tests."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import authed_client, make_settings
from fastapi.testclient import TestClient

from app import guided as guided_mod
from app.main import create_schedule_app
from toolbox_core.gemini_extract import ExtractionError


def test_board_tasks_reorder_carryover_and_user_isolation(tmp_path: Path) -> None:
    client_a = authed_client(tmp_path, dev_email="teen@example.com")
    me = client_a.get("/api/bootstrap").json()
    assert me["authenticated"] is True
    assert "suite" in me

    board = client_a.get("/api/board").json()
    today = board["today"]
    yesterday = (date.fromisoformat(today) - timedelta(days=1)).isoformat()
    tomorrow = (date.fromisoformat(today) + timedelta(days=1)).isoformat()

    # Starter presets seeded (Break / Open Days active by default)
    assert len(board["presets"]) == 2
    assert board["active_preset"]["kind"] == "break"
    assert board["today_day"]["date"] == today
    assert board["today_day"]["capacity"]["raw_mins"] == 240
    assert board["today_day"]["capacity"]["usable_mins"] == 192  # 20% buffer

    # Create tasks (including offline idempotency via client_id)
    t1 = client_a.post(
        "/api/tasks",
        json={
            "title": "AP Bio Chapter 6",
            "tier": "must",
            "est_minutes": 45,
            "scheduled_date": today,
            "time_slot": "morning",
            "client_id": "offline-1",
        },
    ).json()["task"]
    t1_dup = client_a.post(
        "/api/tasks",
        json={
            "title": "AP Bio Chapter 6",
            "tier": "must",
            "est_minutes": 45,
            "scheduled_date": today,
            "client_id": "offline-1",
        },
    ).json()["task"]
    assert t1_dup["id"] == t1["id"]

    t2 = client_a.post(
        "/api/tasks",
        json={
            "title": "Practice guitar",
            "tier": "want",
            "est_minutes": 30,
            "scheduled_date": today,
            "time_slot": "evening",
        },
    ).json()["task"]

    # Create a past-dated unfinished task -> shows up in carryover
    old_task = client_a.post(
        "/api/tasks",
        json={
            "title": "Clean desk",
            "tier": "should",
            "est_minutes": 25,
            "scheduled_date": yesterday,
        },
    ).json()["task"]

    b2 = client_a.get("/api/board").json()
    assert [t["id"] for t in b2["carryover"]] == [old_task["id"]]
    assert b2["today_day"]["summary"]["planned_mins"] == 75
    assert b2["today_day"]["summary"]["must_mins"] == 45
    assert b2["today_day"]["summary"]["want_mins"] == 30

    # Shifted board window still keeps today_day pinned to today
    future_start = (date.fromisoformat(today) + timedelta(days=5)).isoformat()
    shifted = client_a.get(f"/api/board?start={future_start}&days=3").json()
    assert shifted["days"][0]["date"] == future_start
    assert shifted["today_day"]["date"] == today
    assert shifted["today_day"]["summary"]["planned_mins"] == 75

    # Reorder within today and drag to tomorrow
    reordered = client_a.post(
        "/api/tasks/reorder",
        json={"scheduled_date": today, "ordered_ids": [t2["id"], t1["id"]]},
    ).json()
    assert [t["id"] for t in reordered["tasks"]] == [t2["id"], t1["id"]]

    # Rollover yesterday's task to today increments rollover_count
    rolled = client_a.post(
        "/api/tasks/rollover",
        json={"action": "today", "task_ids": [old_task["id"]]},
    ).json()
    assert rolled["tasks"][0]["scheduled_date"] == today
    assert rolled["tasks"][0]["rollover_count"] == 1

    # Split task into chunks
    split_res = client_a.post(
        f"/api/tasks/{t1['id']}/split",
        json={
            "replace_original": True,
            "chunks": [
                {"title": "AP Bio Ch 6: Read notes", "est_minutes": 20, "scheduled_date": today},
                {"title": "AP Bio Ch 6: Practice questions", "est_minutes": 25, "scheduled_date": tomorrow},
            ],
        },
    ).json()
    assert len(split_res["tasks"]) == 2

    # User isolation: sibling signing into same DB sees zero of teen's tasks
    client_b = authed_client(tmp_path, dev_email="sibling@example.com")
    b_sib = client_b.get("/api/board").json()
    assert b_sib["today_day"]["tasks"] == []
    assert b_sib["backlog"] == []
    assert client_b.patch(f"/api/tasks/{t2['id']}", json={"title": "Hacked"}).status_code == 404


def test_task_extract_text_image_empty_and_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unauth = TestClient(create_schedule_app(make_settings(tmp_path)), base_url="http://127.0.0.1:8180")
    assert unauth.post("/api/tasks/extract", data={"text": "Read chapter 6"}).status_code == 401

    client = authed_client(tmp_path, gemini_api_key="test-gemini-key")

    # 1. Empty input -> 400
    empty_resp = client.post("/api/tasks/extract", data={"text": "   "})
    assert empty_resp.status_code == 400

    empty_file_resp = client.post(
        "/api/tasks/extract",
        files={"file": ("blank.png", b"", "image/png")},
    )
    assert empty_file_resp.status_code == 400

    # 2. Text-only extraction + field normalization
    captured: list[dict[str, Any]] = []

    def fake_extract_text(**kwargs: Any) -> dict[str, Any]:
        captured.append(kwargs)
        return {
            "title": "  AP Bio Lab 4 writeup  ",
            "tier": "MUST",
            "est_minutes": 73,
            "scheduled_date": "2026-12-29",
            "slot": "AFTERNOON",
            "effort": "DEEP",
            "tag": "school",
            "due_date": "2026-12-30",
            "notes": "Include graph from page 42",
        }

    monkeypatch.setattr(guided_mod, "extract_structured_json", fake_extract_text)
    res = client.post(
        "/api/tasks/extract",
        data={"text": "AP Bio Lab 4 due Dec 30, work on it Tuesday afternoon", "today": "2026-12-28"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["title"] == "AP Bio Lab 4 writeup"
    assert body["tier"] == "must"
    assert body["est_minutes"] == 75
    assert body["scheduled_date"] == "2026-12-29"
    assert body["slot"] == "afternoon"
    assert body["effort"] == "deep"
    assert body["tag"] == "School"
    assert body["due_date"] == "2026-12-30"
    assert body["notes"] == "Include graph from page 42"
    assert body["task"]["title"] == "AP Bio Lab 4 writeup"
    assert captured[-1]["media_bytes"] is None
    assert "2026-12-28" in captured[-1]["system_prompt"]

    # 3. Image + text extraction + clamping of invalid enums/dates/tags
    png_stub = b"\x89PNG\r\n\x1a\nfake-image-payload"

    def fake_extract_media(**kwargs: Any) -> dict[str, Any]:
        captured.append(kwargs)
        return {
            "title": "Whiteboard Math Problem Set",
            "tier": "urgent",
            "est_minutes": 999,
            "scheduled_date": "2026-02-30",
            "slot": "midnight",
            "effort": "extreme",
            "tag": "NotInProfileTags",
            "due_date": "2026-12-31",
            "notes": "Problems 1-12",
        }

    monkeypatch.setattr(guided_mod, "extract_structured_json", fake_extract_media)
    res_img = client.post(
        "/api/tasks/extract",
        data={"text": "Photo from class"},
        files={"file": ("board.png", png_stub, "image/png")},
    )
    assert res_img.status_code == 200
    img_body = res_img.json()
    assert img_body["title"] == "Whiteboard Math Problem Set"
    assert img_body["tier"] == "should"
    assert img_body["est_minutes"] == 480
    assert img_body["scheduled_date"] == ""
    assert img_body["slot"] == "anytime"
    assert img_body["effort"] == "medium"
    assert img_body["tag"] == ""
    assert img_body["due_date"] == "2026-12-31"
    assert captured[-1]["media_bytes"] == png_stub
    assert captured[-1]["mime_type"] == "image/png"
    assert captured[-1]["filename"] == "board.png"

    # 4. ExtractionError translated to HTTPException with matching status_code
    def fake_extract_rate_limited(**kwargs: Any) -> dict[str, Any]:
        raise ExtractionError("Upstream rate limit hit.", status_code=429)

    monkeypatch.setattr(guided_mod, "extract_structured_json", fake_extract_rate_limited)
    err_resp = client.post("/api/tasks/extract", data={"text": "Finish essay"})
    assert err_resp.status_code == 429
    assert "Upstream rate limit hit." in err_resp.json()["detail"]

    def fake_extract_missing_key(**kwargs: Any) -> dict[str, Any]:
        raise ExtractionError("GEMINI_API_KEY is not configured on the server.", status_code=503)

    monkeypatch.setattr(guided_mod, "extract_structured_json", fake_extract_missing_key)
    key_resp = client.post("/api/tasks/extract", data={"text": "Finish essay"})
    assert key_resp.status_code == 503


def test_reorder_tasks_resolves_qa_client_ids_and_enforces_user_isolation(tmp_path: Path) -> None:
    """SCHEDULE-4: reorder_tasks resolves temporary offline qa_* client_ids and respects user scope."""
    client_a = authed_client(tmp_path, dev_email="teen@example.com")
    today = client_a.get("/api/board").json()["today"]

    offline_created = client_a.post(
        "/api/tasks",
        json={
            "title": "Offline Quick Add",
            "tier": "must",
            "est_minutes": 25,
            "scheduled_date": today,
            "time_slot": "morning",
            "client_id": "qa_offline_slot_1",
        },
    ).json()["task"]
    normal_task = client_a.post(
        "/api/tasks",
        json={
            "title": "Normal Task",
            "tier": "should",
            "est_minutes": 30,
            "scheduled_date": today,
            "time_slot": "afternoon",
        },
    ).json()["task"]

    # Reorder referencing the temporary qa_* client_id ahead of normal_task in evening slot
    reord = client_a.post(
        "/api/tasks/reorder",
        json={
            "scheduled_date": today,
            "time_slot": "evening",
            "ordered_ids": ["qa_offline_slot_1", normal_task["id"]],
        },
    )
    assert reord.status_code == 200
    body = reord.json()
    assert body["ok"] is True
    assert [t["id"] for t in body["tasks"]] == [offline_created["id"], normal_task["id"]]
    assert all(t["time_slot"] == "evening" for t in body["tasks"])
    assert body["tasks"][0]["sort_order"] < body["tasks"][1]["sort_order"]

    # Sibling user cannot resolve or reorder teen's qa_* client_id
    client_b = authed_client(tmp_path, dev_email="sibling@example.com")
    sib_reord = client_b.post(
        "/api/tasks/reorder",
        json={
            "scheduled_date": today,
            "time_slot": "morning",
            "ordered_ids": ["qa_offline_slot_1"],
        },
    )
    assert sib_reord.status_code == 200
    assert sib_reord.json()["tasks"] == []

    # Teen's task remains untouched in evening slot
    board_a = client_a.get("/api/board").json()
    refreshed = next(t for t in board_a["today_day"]["tasks"] if t["id"] == offline_created["id"])
    assert refreshed["time_slot"] == "evening"
