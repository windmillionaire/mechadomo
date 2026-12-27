from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_schedule_app
from app.planner import analyze_horizon, compute_day_capacity, pack_tasks_into_days
from app.prompts import StreamingProposalSanitizer, extract_proposals_from_response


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

    async def run_turn(
        self,
        *,
        scope_key: str,
        turn_id: str,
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
                "scope_key": scope_key,
                "user_id": user_id,
                "prompt": prompt,
                "conversation_id": conversation_id,
                "active_tab": active_tab,
            }
        )
        text = self.responses.pop(0) if self.responses else "Done."
        yield {"type": "delta", "content": text[: max(1, len(text) // 2)]}
        yield {"type": "delta", "content": text}
        yield {
            "type": "done",
            "content": text,
            "conversation_id": conversation_id or "conv_fake_1",
            "usage": {"input_tokens": 120, "output_tokens": 80, "total_tokens": 200},
            "steps": [],
            "model": model or "gemini-test",
            "auth_mode": "api_key",
            "duration_seconds": 0.25,
        }


def _make_settings(tmp_path: Path, *, dev_email: str = "parent@example.com") -> Settings:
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
        gemini_api_key="",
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
) -> TestClient:
    settings = _make_settings(tmp_path, dev_email=dev_email)
    app = create_schedule_app(settings, coach_runner=runner)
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

    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["authenticated"] is False
    assert "suite" not in me.json()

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
