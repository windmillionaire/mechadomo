"""Guided 4-step planning flow, deterministic bin-packing, multipart dump parsing, and atomicity tests."""

from __future__ import annotations

import base64
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import authed_client

from app import guided as guided_mod
from app.planner import analyze_horizon, compute_day_capacity, pack_tasks_into_days


def test_guided_four_step_flow_and_deterministic_packer(tmp_path: Path) -> None:
    client = authed_client(tmp_path)
    board = client.get("/api/board").json()
    today = board["today"]
    day2 = (date.fromisoformat(today) + timedelta(days=1)).isoformat()
    day3 = (date.fromisoformat(today) + timedelta(days=2)).isoformat()

    # Add a backlog item to pull into the plan
    bl = client.post(
        "/api/tasks",
        json={"title": "Organize backpack", "tier": "should", "est_minutes": 20, "scheduled_date": ""},
    ).json()["task"]

    # Step 1: start 3-day session with tight day 1 and day 3 off
    sess = client.post(
        "/api/plan/sessions",
        json={
            "horizon_start": today,
            "horizon_days": 3,
            "day_overrides": {
                today: {"available_mins": 120, "energy": "light", "note": "Dinner out 6pm"},
                day2: {"available_mins": 240, "energy": "normal"},
                day3: {"available_mins": 0, "energy": "light", "note": "Family trip"},
            },
        },
    ).json()["session"]
    sid = sess["id"]

    # Step 2: parse messy brain dump (fallback without API key) + backlog pull-in
    parsed = client.post(
        f"/api/plan/sessions/{sid}/parse",
        json={
            "brain_dump": "Write history essay due tomorrow\nPractice guitar 30m\nMath homework 45m",
            "include_backlog_ids": [bl["id"]],
        },
    ).json()
    tasks = parsed["tasks"]
    assert len(tasks) >= 4
    essay = next(t for t in tasks if "essay" in t["title"].lower())
    assert len(essay["split_suggestion"]) >= 2

    # Step 3: reality check
    rc = client.post(
        f"/api/plan/sessions/{sid}/reality-check",
        json={"tasks": tasks},
    ).json()
    assert rc["analysis"]["total_candidate_mins"] > 0
    assert rc["reality_note"]["headline"]

    # Step 4: draft packing respects off day (day3) and assigns tasks
    draft_res = client.post(
        f"/api/plan/sessions/{sid}/draft",
        json={"tasks": tasks},
    ).json()
    day3_draft = next(d for d in draft_res["draft"]["days"] if d["date"] == day3)
    assert day3_draft["tasks"] == []

    # Apply plan
    all_draft_items = list(draft_res["draft"]["placed"]) + list(draft_res["draft"]["overflow"])
    applied = client.post(
        f"/api/plan/sessions/{sid}/apply",
        json={"tasks": all_draft_items},
    ).json()
    assert applied["ok"] is True
    assert applied["created_count"] >= 3
    assert applied["updated_count"] == 1  # pulled backlog item updated in place


def test_planner_packer_avoids_overstuffing_and_honors_due_dates() -> None:
    profile = {"buffer_pct": 20, "default_daily_mins": 180}
    d1, d2, d3 = "2026-12-28", "2026-12-29", "2026-12-30"
    caps = [
        compute_day_capacity(d1, profile=profile, preset=None, day_setting={"available_mins": 120, "energy": "light"}),
        compute_day_capacity(d2, profile=profile, preset=None, day_setting={"available_mins": 180, "energy": "normal"}),
        compute_day_capacity(d3, profile=profile, preset=None, day_setting={"available_mins": 0, "energy": "normal"}),
    ]
    tasks = [
        {"draft_id": "1", "title": "Urgent Lab", "tier": "must", "effort": "deep", "est_minutes": 60, "due_date": d1},
        {"draft_id": "2", "title": "Essay Draft", "tier": "must", "effort": "deep", "est_minutes": 60, "due_date": d2},
        {"draft_id": "3", "title": "Painting", "tier": "want", "effort": "light", "est_minutes": 45, "due_date": ""},
        {"draft_id": "4", "title": "Huge Optional Project", "tier": "should", "effort": "deep", "est_minutes": 180, "due_date": ""},
    ]
    analysis = analyze_horizon(caps, tasks)
    assert analysis["verdict"] == "over"

    packed = pack_tasks_into_days(tasks, caps)
    placed_map = {t["title"]: t["scheduled_date"] for t in packed["placed"]}
    assert placed_map["Urgent Lab"] == d1
    assert placed_map["Essay Draft"] == d2
    assert all(t["scheduled_date"] != d3 for t in packed["placed"])
    assert any(t["title"] == "Huge Optional Project" for t in packed["overflow"])


def test_plan_parse_multipart_image_and_json(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = authed_client(tmp_path, gemini_api_key="test-gemini-key")
    board = client.get("/api/board").json()
    today = board["today"]
    day2 = (date.fromisoformat(today) + timedelta(days=1)).isoformat()

    bl = client.post(
        "/api/tasks",
        json={"title": "Clean locker", "tier": "should", "est_minutes": 15, "scheduled_date": ""},
    ).json()["task"]
    sess = client.post(
        "/api/plan/sessions",
        json={"horizon_start": today, "horizon_days": 3},
    ).json()["session"]
    sid = sess["id"]

    gemini_payloads: list[dict[str, Any]] = []

    class _FakeResp:
        ok = True
        status_code = 200
        text = ""

        def json(self) -> dict[str, Any]:
            result = {
                "tasks": [
                    {
                        "title": "Read Ch 7 notes",
                        "tier": "must",
                        "tag": "School",
                        "effort": "deep",
                        "est_minutes": 45,
                        "due_date": day2,
                        "preferred_date": today,
                        "preferred_slot": "afternoon",
                        "estimate_note": "",
                        "split_suggestion": [],
                    },
                    {
                        "title": "Sketch poster layout",
                        "tier": "want",
                        "tag": "Fun",
                        "effort": "light",
                        "est_minutes": 30,
                        "due_date": "",
                        "preferred_date": "",
                        "preferred_slot": "evening",
                        "estimate_note": "",
                        "split_suggestion": [],
                    },
                ],
                "day_hints": [
                    {
                        "date": day2,
                        "anchor": "Dentist 3pm",
                        "suggested_energy": "light",
                    }
                ],
            }
            return {
                "candidates": [{"content": {"parts": [{"text": json.dumps(result)}]}}],
                "usageMetadata": {
                    "promptTokenCount": 250,
                    "candidatesTokenCount": 140,
                    "totalTokenCount": 390,
                },
            }

    def fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: float) -> _FakeResp:
        gemini_payloads.append(json)
        return _FakeResp()

    monkeypatch.setattr(guided_mod.requests, "post", fake_post)

    # 1. Multipart image + text + backlog pull-in (using raw_dump alias)
    png_stub = b"\x89PNG\r\n\x1a\nwhiteboard-bytes"
    resp_both = client.post(
        f"/api/plan/sessions/{sid}/parse",
        data={
            "raw_dump": "Dentist tomorrow 3pm",
            "include_backlog_ids": json.dumps([bl["id"]]),
        },
        files={"file": ("whiteboard.png", png_stub, "image/png")},
    )
    assert resp_both.status_code == 200
    data_both = resp_both.json()
    assert data_both["used_ai"] is True
    assert len(data_both["tasks"]) == 3
    assert any(t["existing_task_id"] == bl["id"] for t in data_both["tasks"] if "existing_task_id" in t)
    assert data_both["day_hints"][0]["anchor"] == "Dentist 3pm"

    sent_parts = gemini_payloads[-1]["contents"][0]["parts"]
    assert len(sent_parts) == 2
    assert sent_parts[0]["inline_data"]["mime_type"] == "image/png"
    assert base64.b64decode(sent_parts[0]["inline_data"]["data"]) == png_stub
    assert "Dentist tomorrow 3pm" in sent_parts[1]["text"]

    # 2. Multipart image-only (empty text + PDF attachment)
    pdf_stub = b"%PDF-1.4 syllabus content"
    resp_img_only = client.post(
        f"/api/plan/sessions/{sid}/parse",
        files={"file": ("syllabus.pdf", pdf_stub, "application/pdf")},
    )
    assert resp_img_only.status_code == 200
    data_img_only = resp_img_only.json()
    assert data_img_only["used_ai"] is True
    assert len(data_img_only["tasks"]) == 2
    sent_pdf_parts = gemini_payloads[-1]["contents"][0]["parts"]
    assert sent_pdf_parts[0]["inline_data"]["mime_type"] == "application/pdf"
    assert base64.b64decode(sent_pdf_parts[0]["inline_data"]["data"]) == pdf_stub

    # 3. Existing JSON body still works seamlessly
    resp_json = client.post(
        f"/api/plan/sessions/{sid}/parse",
        json={"brain_dump": "Read Ch 7 notes", "include_backlog_ids": []},
    )
    assert resp_json.status_code == 200
    assert resp_json.json()["used_ai"] is True
    assert len(gemini_payloads[-1]["contents"][0]["parts"]) == 1

    # 4. Unsupported media file rejected with 400
    bad_file = client.post(
        f"/api/plan/sessions/{sid}/parse",
        files={"file": ("malware.exe", b"MZ1234", "application/octet-stream")},
    )
    assert bad_file.status_code == 400


def test_plan_and_proposal_are_atomic_and_replay_safe(tmp_path: Path) -> None:
    client = authed_client(tmp_path)
    today = client.get("/api/board").json()["today"]
    sid = client.post("/api/plan/sessions", json={"horizon_start": today}).json()["session"]["id"]
    url = f"/api/plan/sessions/{sid}/apply"
    tasks = [{"title": "First"}, {"title": "Last", "scheduled_date": "2026-02-30"}]
    plan = {"tasks": tasks, "day_overrides": {today: {"available_mins": 50}}}
    before = client.get("/api/export").json()
    for index, invalid in enumerate((tasks[1], {"title": " "}, {"title": "Last", "est_minutes": "never"})):
        tasks[1] = invalid
        proposal = {"id": f"bad{index}", "title": "Add tasks", "action": "add_tasks", "payload": {"tasks": tasks}}
        assert client.post(url, json=plan).status_code == 400
        assert client.get("/api/plan/active").json()["session"]["id"] == sid
        result = client.post("/api/advisor/proposals/batch-apply", json={"proposals": [proposal]}).json()
        assert len(result["failed"]) == 1
    after = client.get("/api/export").json()
    assert after["tasks"] == before["tasks"] == []
    assert after["day_settings"] == before["day_settings"]

    tasks[1] = {"title": "Last", "scheduled_date": today}
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: client.post(url, json=plan), range(2)))
    assert all(r.status_code == 200 for r in responses)
    assert sorted(r.json()["created_count"] for r in responses) == [0, 2]
    assert client.post(url, json=plan).json()["replayed"] is True
    saved = client.get("/api/export").json()
    assert len(saved["tasks"]) == 2
    assert {t["client_id"] for t in saved["tasks"]} == {f"plan:{sid}:0", f"plan:{sid}:1"}
    assert saved["day_settings"][0]["available_mins"] == 50

    # An offline check-off can reference an unsynced quick-add by client ID.
    task = client.post("/api/tasks", json={"title": "Offline", "client_id": "qa_retry"}).json()["task"]
    updated = client.patch("/api/tasks/qa_retry", json={"status": "done"}).json()["task"]
    assert updated["id"] == task["id"] and updated["status"] == "done"
