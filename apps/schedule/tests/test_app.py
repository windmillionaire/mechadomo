from __future__ import annotations

import base64
import json
import re
import time
from collections.abc import AsyncIterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import guided as guided_mod
from app.agent_runner import ScheduleAgentRunner
from app.config import Settings
from app.main import create_schedule_app
from app.planner import analyze_horizon, compute_day_capacity, pack_tasks_into_days
from app.prompts import (
    StreamingProposalSanitizer,
    extract_proposals_from_response,
    extract_proposals_with_malformed,
)
from app.proposals import PROPOSAL_FENCE_TAG, build_proposal_registry
from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.gemini_extract import ExtractionError
from toolbox_core.ui import get_ui_version_hash


class FakeCoachRunner:
    def __init__(self, responses: list[str] | None = None) -> None:
        self.responses = list(responses or ["Here is a balanced plan."])
        self.calls: list[dict[str, Any]] = []

    def is_running(self, scope_key: str) -> bool:
        return False

    async def cancel(self, scope_key: str) -> bool:
        return False

    def auth_mode_for_role(self, user_role: str) -> str:
        return "api_key"

    async def stream_turn(
        self,
        *,
        scope_id: str,
        user_id: str,
        user_role: str,
        workspace_dir: Path,
        prompt: str,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
        active_tab: str = "",
    ) -> AsyncIterator[dict[str, Any]]:
        self.calls.append(
            {
                "scope_key": scope_id,
                "user_id": user_id,
                "prompt": prompt,
                "conversation_id": conversation_id,
                "active_tab": active_tab,
            }
        )
        text = self.responses.pop(0) if self.responses else "Done."
        sanitizer = StreamingProposalSanitizer(PROPOSAL_FENCE_TAG)
        half, prop_ev = sanitizer.feed_snapshot(text[: max(1, len(text) // 2)])
        yield {"type": "delta", "content": half}
        if prop_ev:
            yield {"type": "proposal_building", **prop_ev}
        full, prop_ev2 = sanitizer.feed_snapshot(text)
        yield {"type": "delta", "content": full}
        if prop_ev2:
            yield {"type": "proposal_building", **prop_ev2}
        clean_md, proposals, malformed = extract_proposals_with_malformed(text, fence_tag=PROPOSAL_FENCE_TAG)
        yield {
            "type": "done",
            "content": text,
            "clean_text": clean_md,
            "proposals": proposals,
            "malformed": malformed,
            "conversation_id": conversation_id or "conv_fake_1",
            "usage": {"input_tokens": 120, "output_tokens": 80, "total_tokens": 200},
            "steps": [],
            "model": model or "gemini-test",
            "auth_mode": "api_key",
            "duration_seconds": 0.25,
        }


def _make_settings(
    tmp_path: Path,
    *,
    dev_email: str = "parent@example.com",
    gemini_api_key: str = "",
) -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        root_dir=Path(__file__).resolve().parents[1],
        data_dir=data_dir,
        app_origin="http://127.0.0.1:8180",
        wake_origin="",
        google_oauth_client_id="",
        app_secret_key="0" * 64,
        admin_emails=frozenset({"parent@example.com"}),
        member_emails=frozenset({"teen@example.com", "sibling@example.com"}),
        gemini_api_key=gemini_api_key,
        member_default_model="auto",
        member_default_effort="high",
        admin_default_model="auto",
        admin_default_effort="high",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "admin-gemini",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "last-active",
        dev_bypass_email=dev_email,
    )


def _authed_client(
    tmp_path: Path,
    *,
    dev_email: str = "parent@example.com",
    runner: FakeCoachRunner | None = None,
    gemini_api_key: str = "",
    proposal_undo_window_seconds: float = 10.0,
) -> TestClient:
    settings = _make_settings(tmp_path, dev_email=dev_email, gemini_api_key=gemini_api_key)
    app = create_schedule_app(
        settings,
        coach_runner=runner,
        proposal_undo_window_seconds=proposal_undo_window_seconds,
    )
    client = TestClient(app, base_url="http://127.0.0.1:8180")
    resp = client.post("/api/auth/dev", headers={"Origin": "http://127.0.0.1:8180"})
    assert resp.status_code == 200
    return client


def test_healthz_and_auth_boundary(tmp_path: Path) -> None:
    app = create_schedule_app(_make_settings(tmp_path))
    client = TestClient(app, base_url="http://127.0.0.1:8180")

    hz = client.get("/healthz")
    assert hz.status_code == 200
    assert hz.json()["ok"] is True

    # Strict 401 on all canonical bootstrap/session routes when unauthenticated
    for path in ("/api/bootstrap", "/api/me", "/api/auth/me"):
        resp = client.get(path)
        assert resp.status_code == 401
        assert "suite" not in resp.text

    pub = client.get("/api/public-config")
    assert pub.status_code == 200
    pub_json = pub.json()
    assert pub_json["app_key"] == "schedule"
    assert "suite" not in pub_json
    assert "user" not in pub_json

    assert client.get("/api/board").status_code == 401

    # CSRF origin mismatch rejected
    bad_csrf = client.post("/api/auth/dev", headers={"Origin": "https://evil.example"})
    assert bad_csrf.status_code == 403


def test_board_tasks_reorder_carryover_and_user_isolation(tmp_path: Path) -> None:
    client_a = _authed_client(tmp_path, dev_email="teen@example.com")
    me = client_a.get("/api/auth/me").json()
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
    client_b = _authed_client(tmp_path, dev_email="sibling@example.com")
    b_sib = client_b.get("/api/board").json()
    assert b_sib["today_day"]["tasks"] == []
    assert b_sib["backlog"] == []
    assert client_b.patch(f"/api/tasks/{t2['id']}", json={"title": "Hacked"}).status_code == 404


def test_guided_four_step_flow_and_deterministic_packer(tmp_path: Path) -> None:
    client = _authed_client(tmp_path)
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


def test_advisor_streaming_and_all_five_proposals(tmp_path: Path) -> None:
    today = date.today().isoformat()
    tomorrow = (date.today() + timedelta(days=1)).isoformat()

    # Zero-leak sanitizer unit check
    san = StreamingProposalSanitizer("schedule-proposal")
    s1, ev1 = san.feed_snapshot("Sure thing!\n\n```schedule-propo")
    assert "```" not in s1
    assert ev1 and ev1["building"] is True

    raw_reply = f"""Here are concrete updates to lighten today.

```schedule-proposal
{{
  "action_type": "add_tasks",
  "title": "Add Chem quiz review & guitar",
  "summary": "Adds two realistic sessions.",
  "payload": {{
    "tasks": [
      {{"title": "Chem quiz review", "tier": "must", "est_minutes": 40, "scheduled_date": "{today}"}},
      {{"title": "Guitar jam", "tier": "want", "est_minutes": 30, "scheduled_date": "{today}"}}
    ]
  }}
}}
```

```schedule-proposal
{{
  "action_type": "update_day_capacity",
  "title": "Set today to light pace",
  "summary": "Marks today 2h light.",
  "payload": {{
    "days": [
      {{"date": "{today}", "available_mins": 120, "energy": "light", "note": "Tired after travel"}}
    ]
  }}
}}
```
"""
    clean_md, extracted = extract_proposals_from_response(raw_reply)
    assert "schedule-proposal" not in clean_md
    assert len(extracted) == 2

    runner = FakeCoachRunner([raw_reply])
    client = _authed_client(tmp_path, runner=runner)

    # Seed an existing big task to test break_down_task, rebalance_days, park_to_backlog
    big_task = client.post(
        "/api/tasks",
        json={"title": "History Paper", "tier": "must", "est_minutes": 120, "scheduled_date": today},
    ).json()["task"]

    th = client.post("/api/advisor/threads", json={"title": "Plan"}).json()["thread"]
    stream_resp = client.post(
        f"/api/advisor/threads/{th['id']}/messages",
        json={"message": "Help me lighten today", "active_tab": "today"},
    )
    assert stream_resp.status_code == 200
    events = [
        json.loads(line[6:])
        for line in stream_resp.text.splitlines()
        if line.startswith("data: ")
    ]
    done_ev = next(ev for ev in events if ev["type"] == "done")
    assert len(done_ev["proposals"]) == 2
    assert all("schedule-proposal" not in ev.get("content", "") for ev in events if ev["type"] == "delta")

    # Apply both proposals
    for p in done_ev["proposals"]:
        res = client.post(f"/api/advisor/proposals/{p['id']}/apply")
        assert res.status_code == 200
        assert res.json()["proposal"]["status"] == "applied"

    # Second turn testing break_down_task, rebalance_days, and park_to_backlog
    reply_2 = f"""Split the paper and moved guitar to tomorrow.

```schedule-proposal
{{
  "action_type": "break_down_task",
  "title": "Split History Paper",
  "summary": "Splits into 2 chunks.",
  "payload": {{
    "task_id": "{big_task['id']}",
    "chunks": [
      {{"title": "History Paper: Outline", "est_minutes": 25, "scheduled_date": "{today}"}},
      {{"title": "History Paper: Draft", "est_minutes": 50, "scheduled_date": "{tomorrow}"}}
    ]
  }}
}}
```

```schedule-proposal
{{
  "action_type": "rebalance_days",
  "title": "Move Guitar jam to tomorrow",
  "summary": "Frees 30m today.",
  "payload": {{
    "moves": [
      {{"task_title": "Guitar jam", "scheduled_date": "{tomorrow}"}}
    ]
  }}
}}
```

```schedule-proposal
{{
  "action_type": "park_to_backlog",
  "title": "Park Chem quiz review",
  "summary": "Parks for later.",
  "payload": {{
    "action": "backlog",
    "tasks": [{{"task_title": "Chem quiz review"}}]
  }}
}}
```
"""
    runner.responses.append(reply_2)
    stream_2 = client.post(
        f"/api/advisor/threads/{th['id']}/messages",
        json={"message": "Split the paper and move things around"},
    )
    done_2 = next(
        json.loads(line[6:])
        for line in stream_2.text.splitlines()
        if line.startswith("data: ") and '"type": "done"' in line
    )
    assert len(done_2["proposals"]) == 3
    for p in done_2["proposals"]:
        res = client.post(f"/api/advisor/proposals/{p['id']}/apply")
        assert res.status_code == 200

    export = client.get("/api/export?format=json")
    assert export.status_code == 200
    assert export.json()["app"] == "schedule"
    assert len(export.json()["tasks"]) >= 4


def test_task_extract_text_image_empty_and_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unauth = TestClient(create_schedule_app(_make_settings(tmp_path)), base_url="http://127.0.0.1:8180")
    assert unauth.post("/api/tasks/extract", data={"text": "Read chapter 6"}).status_code == 401

    client = _authed_client(tmp_path, gemini_api_key="test-gemini-key")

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


def test_plan_parse_multipart_image_and_json(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _authed_client(tmp_path, gemini_api_key="test-gemini-key")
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


def test_shared_ui_chassis_hashed_assets_sw_and_bootstrap(tmp_path: Path) -> None:
    client = _authed_client(tmp_path)

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert "no-store" in (index_resp.headers.get("cache-control") or "")
    html_text = index_resp.text
    ui_hash = get_ui_version_hash()

    assert "?v=" not in html_text
    assert f"/_toolbox/ui/v/{ui_hash}/tokens.css" in html_text
    assert f"/_toolbox/ui/v/{ui_hash}/advisor.css" in html_text
    assert '<script type="importmap">' in html_text
    assert "#1d4ed8" in html_text
    assert "#8ab4ff" in html_text

    css_match = re.search(r'href="(/static/v/[0-9a-f]{12}/styles\.css)"', html_text)
    js_match = re.search(r'src="(/static/v/[0-9a-f]{12}/app\.js)"', html_text)
    assert css_match is not None
    assert js_match is not None

    css_resp = client.get(css_match.group(1))
    assert css_resp.status_code == 200
    assert "immutable" in (css_resp.headers.get("cache-control") or "")
    etag = css_resp.headers.get("etag")
    assert etag
    assert client.get(css_match.group(1), headers={"If-None-Match": etag}).status_code == 304

    ui_js = client.get(f"/_toolbox/ui/v/{ui_hash}/ui.js")
    assert ui_js.status_code == 200
    assert "immutable" in (ui_js.headers.get("cache-control") or "")

    sw_resp = client.get("/sw.js")
    assert sw_resp.status_code == 200
    assert sw_resp.headers.get("service-worker-allowed") == "/"
    assert "sw-runtime.js" in sw_resp.text
    assert "schedule-shell-" in sw_resp.text
    assert "schedule-data-v1" in sw_resp.text
    assert '"/api/board"' in sw_resp.text

    boot = client.get("/api/bootstrap")
    assert boot.status_code == 200
    assert "no-store" in (boot.headers.get("cache-control") or "")
    bjson = boot.json()
    assert bjson["authenticated"] is True
    assert bjson["ui_version"] == ui_hash
    assert "suite" in bjson
    assert "profile" in bjson


def test_schedule_agent_runner_inherits_shared_kernel(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    registry = build_proposal_registry()
    runner = ScheduleAgentRunner(settings, proposal_registry=registry)

    assert isinstance(runner, ToolboxAgentRunner)
    assert runner.enable_feedback is True
    assert runner.inject_custom_prompt is True
    assert runner.write_manifest is True
    assert runner.proposal_fence_tag == "schedule-proposal"
    assert set(registry.actions()) == {
        "add_tasks",
        "break_down_task",
        "rebalance_days",
        "update_day_capacity",
        "park_to_backlog",
    }


def test_proposals_apply_undo_batch_dismiss_and_expired_window(tmp_path: Path) -> None:
    runner = FakeCoachRunner([])
    client = _authed_client(tmp_path, runner=runner, proposal_undo_window_seconds=10.0)
    today = client.get("/api/board").json()["today"]
    tomorrow = (date.fromisoformat(today) + timedelta(days=1)).isoformat()

    # Turn 1: test add_tasks + update_day_capacity via apply + 10s undo
    reply_1 = f"""Here are two proposals.

```schedule-proposal
{{
  "title": "Add Study Block",
  "action": "add_tasks",
  "summary": "Adds a 30m physics review.",
  "payload": {{
    "tasks": [
      {{"title": "Physics review", "tier": "must", "est_minutes": 30, "scheduled_date": "{today}"}}
    ]
  }}
}}
```

```schedule-proposal
{{
  "title": "Lighten Today",
  "action": "update_day_capacity",
  "summary": "Sets today to 2h light pace.",
  "payload": {{
    "days": [
      {{"date": "{today}", "available_mins": 120, "energy": "light", "note": "Low energy"}}
    ]
  }}
}}
```
"""
    runner.responses = [reply_1]

    big_task = client.post(
        "/api/tasks",
        json={"title": "Lab Report", "tier": "must", "est_minutes": 90, "scheduled_date": today},
    ).json()["task"]
    move_task = client.post(
        "/api/tasks",
        json={"title": "Read Novel", "tier": "want", "est_minutes": 30, "scheduled_date": today},
    ).json()["task"]
    park_task = client.post(
        "/api/tasks",
        json={"title": "Sort Photos", "tier": "should", "est_minutes": 25, "scheduled_date": today},
    ).json()["task"]

    th = client.post("/api/advisor/threads", json={"title": "Undo Test"}).json()["thread"]
    s1 = client.post(f"/api/advisor/threads/{th['id']}/messages", json={"message": "Add & lighten"})
    done1 = next(
        json.loads(line[6:])
        for line in s1.text.splitlines()
        if line.startswith("data: ") and '"type": "done"' in line
    )
    p_add, p_cap = done1["proposals"]

    # Apply + Undo add_tasks
    app_add = client.post(f"/api/advisor/proposals/{p_add['id']}/apply")
    assert app_add.status_code == 200
    assert app_add.json()["undoable"] is True
    assert any(t["title"] == "Physics review" for t in client.get("/api/board").json()["today_day"]["tasks"])

    undo_add = client.post(f"/api/advisor/proposals/{p_add['id']}/undo")
    assert undo_add.status_code == 200
    assert undo_add.json()["proposal"]["status"] == "undone"
    assert not any(t["title"] == "Physics review" for t in client.get("/api/board").json()["today_day"]["tasks"])

    # Apply + Undo update_day_capacity
    app_cap = client.post(f"/api/advisor/proposals/{p_cap['id']}/apply")
    assert app_cap.status_code == 200
    assert client.get("/api/board").json()["today_day"]["capacity"]["raw_mins"] == 120

    undo_cap = client.post(f"/api/advisor/proposals/{p_cap['id']}/undo")
    assert undo_cap.status_code == 200
    assert client.get("/api/board").json()["today_day"]["capacity"]["raw_mins"] == 240

    # Turn 2: test break_down_task, rebalance_days, park_to_backlog + batch-apply + undo + dismiss
    reply_2 = f"""Three more updates.

```schedule-proposal
{{
  "title": "Split Lab Report",
  "action": "break_down_task",
  "summary": "Splits into outline and writeup.",
  "payload": {{
    "task_id": "{big_task['id']}",
    "chunks": [
      {{"title": "Lab Outline", "est_minutes": 30, "scheduled_date": "{today}"}},
      {{"title": "Lab Writeup", "est_minutes": 45, "scheduled_date": "{tomorrow}"}}
    ]
  }}
}}
```

```schedule-proposal
{{
  "title": "Move Novel to Tomorrow",
  "action": "rebalance_days",
  "summary": "Frees 30m today.",
  "payload": {{
    "moves": [{{"task_id": "{move_task['id']}", "scheduled_date": "{tomorrow}"}}]
  }}
}}
```

```schedule-proposal
{{
  "title": "Park Sort Photos",
  "action": "park_to_backlog",
  "summary": "Moves to Backlog.",
  "payload": {{
    "action": "backlog",
    "tasks": [{{"task_id": "{park_task['id']}"}}]
  }}
}}
```

```schedule-proposal
{{
  "title": "Optional Extra",
  "action": "add_tasks",
  "summary": "To be dismissed.",
  "payload": {{
    "tasks": [{{"title": "Dismissed task", "est_minutes": 15, "scheduled_date": "{today}"}}]
  }}
}}
```
"""
    runner.responses.append(reply_2)
    s2 = client.post(f"/api/advisor/threads/{th['id']}/messages", json={"message": "Batch test"})
    done2 = next(
        json.loads(line[6:])
        for line in s2.text.splitlines()
        if line.startswith("data: ") and '"type": "done"' in line
    )
    p_split, p_move, p_park, p_dismiss = done2["proposals"]

    # Batch-apply first 3
    batch_res = client.post(
        "/api/advisor/proposals/batch-apply",
        json={"proposal_ids": [p_split["id"], p_move["id"], p_park["id"]]},
    )
    assert batch_res.status_code == 200
    assert len(batch_res.json()["applied"]) == 3
    assert batch_res.json()["failed"] == []

    # Undo all 3 and verify full restoration
    for pid in (p_split["id"], p_move["id"], p_park["id"]):
        ur = client.post(f"/api/advisor/proposals/{pid}/undo")
        assert ur.status_code == 200
        assert ur.json()["proposal"]["status"] == "undone"

    board_after = client.get("/api/board").json()
    today_titles = {t["title"] for t in board_after["today_day"]["tasks"] if t["status"] == "todo"}
    assert {"Lab Report", "Read Novel", "Sort Photos"} <= today_titles
    assert "Lab Outline" not in today_titles

    # Dismiss endpoint
    dis_res = client.post("/api/advisor/proposals/dismiss", json={"proposal_ids": [p_dismiss["id"]]})
    assert dis_res.status_code == 200
    assert dis_res.json()["count"] == 1
    assert dis_res.json()["dismissed"][0]["status"] == "dismissed"

    # Expired undo window -> 409 Conflict
    short_runner = FakeCoachRunner([reply_1])
    short_client = _authed_client(tmp_path / "short", runner=short_runner, proposal_undo_window_seconds=0.05)
    th_s = short_client.post("/api/advisor/threads", json={"title": "Short"}).json()["thread"]
    ss = short_client.post(f"/api/advisor/threads/{th_s['id']}/messages", json={"message": "Expire"})
    done_s = next(
        json.loads(line[6:])
        for line in ss.text.splitlines()
        if line.startswith("data: ") and '"type": "done"' in line
    )
    ps_id = done_s["proposals"][0]["id"]
    assert short_client.post(f"/api/advisor/proposals/{ps_id}/apply").status_code == 200
    time.sleep(0.08)
    expired = short_client.post(f"/api/advisor/proposals/{ps_id}/undo")
    assert expired.status_code == 409


def test_phase6_custom_prompt_guided_quotas_and_admin_usage(tmp_path: Path) -> None:
    from dataclasses import replace

    from app.db import ScheduleDB

    # 1. custom_prompt.md is loaded cleanly from cfg.data_dir (not data_dir / "custom_prompt.md" / "custom_prompt.md")
    cfg = _make_settings(tmp_path / "cp")
    (cfg.data_dir / "custom_prompt.md").write_text("Always schedule violin practice before 5pm.", encoding="utf-8")
    runner = FakeCoachRunner(["Sounds great."])
    app = create_schedule_app(cfg, coach_runner=runner)
    client = TestClient(app)
    assert client.post("/api/auth/dev").status_code == 200

    th = client.post("/api/advisor/threads", json={"title": "Custom prompt"}).json()["thread"]
    resp = client.post(f"/api/advisor/threads/{th['id']}/messages", json={"message": "Plan my day"})
    assert resp.status_code == 200
    assert len(runner.calls) == 1
    assert "Always schedule violin practice before 5pm." in runner.calls[0]["prompt"]

    # 2. Admin GET /api/usage returns monthly usage + limits; anon -> 401; member -> 403
    anon = TestClient(app)
    assert anon.get("/api/usage").status_code == 401

    usage_res = client.get("/api/usage")
    assert usage_res.status_code == 200
    u_body = usage_res.json()
    assert u_body["app"]["total_tokens"] == 200
    assert u_body["me"]["total_tokens"] == 200
    assert "limits" in u_body

    member_cfg = _make_settings(tmp_path / "mem", dev_email="teen@example.com")
    member_app = create_schedule_app(member_cfg, coach_runner=FakeCoachRunner([]))
    member_client = TestClient(member_app)
    assert member_client.post("/api/auth/dev").status_code == 200
    assert member_client.get("/api/usage").status_code == 403

    # 3. Guided endpoints (/parse, /reality-check, /draft) enforce token & USD usage budgets (429)
    q_cfg = replace(
        _make_settings(tmp_path / "quota", dev_email="teen@example.com"),
        member_monthly_usd_limit=0.05,
        app_monthly_token_limit=5000,
    )
    q_app = create_schedule_app(q_cfg, coach_runner=FakeCoachRunner([]))
    q_client = TestClient(q_app)
    assert q_client.post("/api/auth/dev").status_code == 200

    sess = q_client.post("/api/plan/sessions", json={"horizon_days": 3}).json()["session"]
    sid = sess["id"]
    q_db = ScheduleDB(q_cfg.db_path)
    uid = q_db.upsert_user(email="teen@example.com", name="Teen", picture="", role="member")["id"]
    q_db.record_usage(
        uid,
        workflow="guided_parse",
        model="gemini-4-neon",
        auth_mode="api_key",
        usage={"input_tokens": 100, "output_tokens": 100, "estimated_usd": 0.06},
    )

    assert q_client.post(f"/api/plan/sessions/{sid}/parse", json={"brain_dump": "Math homework"}).status_code == 429
    assert q_client.post(f"/api/plan/sessions/{sid}/reality-check", json={}).status_code == 429
    assert q_client.post(f"/api/plan/sessions/{sid}/draft", json={}).status_code == 429


def test_plan_and_proposal_are_atomic_and_replay_safe(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    client = _authed_client(tmp_path)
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
