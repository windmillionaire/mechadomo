"""AI Advisor streaming, 5-action proposal lifecycle, undo windows, custom prompt, and quota tests."""

from __future__ import annotations

import json
import time
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

from conftest import FakeCoachRunner, authed_client, make_settings
from fastapi.testclient import TestClient

from app.agent_runner import ScheduleAgentRunner
from app.db import ScheduleDB
from app.main import create_schedule_app
from app.prompts import StreamingProposalSanitizer, extract_proposals_from_response
from app.proposals import build_proposal_registry
from toolbox_core.agent_runner import ToolboxAgentRunner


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
    client = authed_client(tmp_path, runner=runner)

    # Seed an existing big task to test break_down_task, rebalance_days, park_to_backlog
    big_task = client.post(
        "/api/tasks",
        json={"title": "History Paper", "tier": "must", "est_minutes": 120, "scheduled_date": today},
    ).json()["task"]

    th = client.post("/api/advisor/threads", json={"title": "Plan"}).json()["thread"]
    stream_resp = client.post(
        "/api/advisor/stream",
        json={"thread_id": th["id"], "message": "Help me lighten today", "active_tab": "today"},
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
        res = client.post("/api/advisor/proposals/apply", json={"proposal_id": p["id"]})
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
        "/api/advisor/stream",
        json={"thread_id": th["id"], "message": "Split the paper and move things around"},
    )
    done_2 = next(
        json.loads(line[6:])
        for line in stream_2.text.splitlines()
        if line.startswith("data: ") and '"type": "done"' in line
    )
    assert len(done_2["proposals"]) == 3
    for p in done_2["proposals"]:
        res = client.post("/api/advisor/proposals/apply", json={"proposal_id": p["id"]})
        assert res.status_code == 200

    export = client.get("/api/export?format=json")
    assert export.status_code == 200
    assert export.json()["app"] == "schedule"
    assert len(export.json()["tasks"]) >= 4


def test_schedule_agent_runner_inherits_shared_kernel(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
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
    client = authed_client(tmp_path, runner=runner, proposal_undo_window_seconds=10.0)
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
    s1 = client.post("/api/advisor/stream", json={"thread_id": th["id"], "message": "Add & lighten"})
    done1 = next(
        json.loads(line[6:])
        for line in s1.text.splitlines()
        if line.startswith("data: ") and '"type": "done"' in line
    )
    p_add, p_cap = done1["proposals"]

    # Apply + Undo add_tasks
    app_add = client.post("/api/advisor/proposals/apply", json={"proposal_id": p_add["id"]})
    assert app_add.status_code == 200
    assert app_add.json()["undoable"] is True
    assert any(t["title"] == "Physics review" for t in client.get("/api/board").json()["today_day"]["tasks"])

    undo_add = client.post("/api/advisor/proposals/undo", json={"proposal_id": p_add["id"]})
    assert undo_add.status_code == 200
    assert undo_add.json()["proposal"]["status"] == "undone"
    assert not any(t["title"] == "Physics review" for t in client.get("/api/board").json()["today_day"]["tasks"])

    # Apply + Undo update_day_capacity
    app_cap = client.post("/api/advisor/proposals/apply", json={"proposal_id": p_cap["id"]})
    assert app_cap.status_code == 200
    assert client.get("/api/board").json()["today_day"]["capacity"]["raw_mins"] == 120

    undo_cap = client.post("/api/advisor/proposals/undo", json={"proposal_id": p_cap["id"]})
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
    s2 = client.post("/api/advisor/stream", json={"thread_id": th["id"], "message": "Batch test"})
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
        ur = client.post("/api/advisor/proposals/undo", json={"proposal_id": pid})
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
    short_client = authed_client(tmp_path / "short", runner=short_runner, proposal_undo_window_seconds=0.05)
    th_s = short_client.post("/api/advisor/threads", json={"title": "Short"}).json()["thread"]
    ss = short_client.post("/api/advisor/stream", json={"thread_id": th_s["id"], "message": "Expire"})
    done_s = next(
        json.loads(line[6:])
        for line in ss.text.splitlines()
        if line.startswith("data: ") and '"type": "done"' in line
    )
    ps_id = done_s["proposals"][0]["id"]
    assert short_client.post("/api/advisor/proposals/apply", json={"proposal_id": ps_id}).status_code == 200
    time.sleep(0.08)
    expired = short_client.post("/api/advisor/proposals/undo", json={"proposal_id": ps_id})
    assert expired.status_code == 409


def test_phase6_custom_prompt_guided_quotas_and_admin_usage(tmp_path: Path) -> None:
    # 1. custom_prompt.md is loaded cleanly from cfg.data_dir (not data_dir / "custom_prompt.md" / "custom_prompt.md")
    cfg = make_settings(tmp_path / "cp")
    (cfg.data_dir / "custom_prompt.md").write_text("Always schedule violin practice before 5pm.", encoding="utf-8")
    runner = FakeCoachRunner(["Sounds great."])
    app = create_schedule_app(cfg, coach_runner=runner)
    client = TestClient(app)
    assert client.post("/api/auth/dev").status_code == 200

    th = client.post("/api/advisor/threads", json={"title": "Custom prompt"}).json()["thread"]
    resp = client.post("/api/advisor/stream", json={"thread_id": th["id"], "message": "Plan my day"})
    assert resp.status_code == 200
    assert len(runner.calls) == 1
    assert "Always schedule violin practice before 5pm." in runner.calls[0]["prompt"]

    # 2. Unified GET /api/usage returns monthly usage + limits; anon -> 401;
    #    member -> 200 with me only (app=None) and 403 on CSV export
    anon = TestClient(app)
    assert anon.get("/api/usage").status_code == 401

    usage_res = client.get("/api/usage")
    assert usage_res.status_code == 200
    u_body = usage_res.json()
    assert u_body["app"]["total_tokens"] == 200
    assert u_body["me"]["total_tokens"] == 200
    assert any(row["email"] == "parent@example.com" and row["calls"] == 1 for row in u_body["app"]["by_user"])
    assert "limits" in u_body
    admin_csv = client.get("/api/usage?format=csv")
    assert admin_csv.status_code == 200
    assert "parent@example.com" in admin_csv.text

    member_cfg = make_settings(tmp_path / "mem", dev_email="teen@example.com")
    member_app = create_schedule_app(member_cfg, coach_runner=FakeCoachRunner([]))
    member_client = TestClient(member_app)
    assert member_client.post("/api/auth/dev").status_code == 200
    mem_usage = member_client.get("/api/usage")
    assert mem_usage.status_code == 200
    assert mem_usage.json()["app"] is None
    assert mem_usage.json()["me"]["total_tokens"] == 0
    assert member_client.get("/api/usage?format=csv").status_code == 403

    # 3. Guided endpoints (/parse, /reality-check, /draft) enforce token & USD usage budgets (429)
    q_cfg = replace(
        make_settings(tmp_path / "quota", dev_email="teen@example.com"),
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


def test_unified_settings_unorphaned_daily_mins_tz_and_ai_prefs(tmp_path: Path, monkeypatch) -> None:
    """Verify unified settings routes, un-orphaned default_daily_mins, pinned TZ, and AI tier/notes."""
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    import app.routes.deps as deps_mod

    fixed_utc = datetime(2026, 12, 25, 1, 30, 0, tzinfo=UTC)
    monkeypatch.setattr(
        deps_mod,
        "today_iso_in_tz",
        lambda tz_name: fixed_utc.astimezone(ZoneInfo(tz_name or "UTC")).date().isoformat(),
    )

    runner = FakeCoachRunner(["Planned with your preferences."])
    client = authed_client(tmp_path / "settings", runner=runner)

    # 1. GET /api/suite/settings exposes no shadowed buffer_pct/default_daily_mins;
    #    Routine Presets deep link + Advisor notes remain the single source of truth
    res = client.get("/api/suite/settings")
    assert res.status_code == 200
    data = res.json()
    schema_keys = [f["key"] for f in data["app"]["schema"]]
    assert schema_keys == []
    assert data["app"]["values"] == {}
    assert data["app"]["ai_notes"]["supported"] is True
    assert data["app"]["deep_links"][0]["tab"] == "routine"
    assert data["data_actions"]["exports"] == [{"label": "Export JSON", "url": "/api/export?format=json"}]
    assert data["admin"] is not None
    assert data["admin"]["custom_prompt"]["editable"] is True

    # 2. PATCH /api/suite/app-settings rejects retired shadowed keys and updates user_profiles.notes
    bad_buf = client.patch("/api/suite/app-settings", json={"values": {"buffer_pct": 25}})
    assert bad_buf.status_code == 400
    bad_mins = client.patch("/api/suite/app-settings", json={"values": {"default_daily_mins": 300}})
    assert bad_mins.status_code == 400

    upd = client.patch(
        "/api/suite/app-settings",
        json={
            "values": {},
            "ai_notes": "Focus best between 9am and noon.",
        },
    )
    assert upd.status_code == 200
    assert upd.json()["values"] == {}
    assert upd.json()["ai_notes"] == "Focus best between 9am and noon."

    # Retired uncalled GET /api/profile & GET /api/presets endpoints return 405; /api/board serves profile
    assert client.get("/api/profile").status_code == 405
    assert client.get("/api/presets").status_code == 405

    prof = client.get("/api/board").json()["profile"]
    assert prof["notes"] == "Focus best between 9am and noon."

    # PATCH /api/profile remains active for Tag Palette updates
    leg_upd = client.patch("/api/profile", json={"tags": ["Work", "Deep", "Fun"]})
    assert leg_upd.status_code == 200
    assert leg_upd.json()["profile"]["tags"] == ["Work", "Deep", "Fun"]

    # 3. PATCH /api/suite/settings pins TZ + sets ai_tier="fast" + suite_ai_notes
    suite_upd = client.patch(
        "/api/suite/settings",
        json={
            "timezone_mode": "pinned",
            "timezone": "Asia/Tokyo",
            "ai_tier": "fast",
            "suite_ai_notes": "Keep summaries concise.",
        },
    )
    assert suite_upd.status_code == 200
    boot = client.get("/api/bootstrap").json()
    assert boot["suite_prefs"]["timezone_mode"] == "pinned"
    assert boot["suite_prefs"]["timezone"] == "Asia/Tokyo"

    # Pinned suite TZ overrides X-Timezone header on /api/board (Dec 25 in Tokyo vs Dec 24 in LA)
    board_tokyo = client.get("/api/board", headers={"X-Timezone": "America/Los_Angeles"}).json()
    assert board_tokyo["today"] == "2026-12-25"

    # Auto mode falls back to X-Timezone header
    assert client.patch("/api/suite/settings", json={"timezone_mode": "auto"}).status_code == 200
    board_la = client.get("/api/board", headers={"X-Timezone": "America/Los_Angeles"}).json()
    assert board_la["today"] == "2026-12-24"

    # 4. Advisor stream uses ai_tier="fast" -> gemini-helium-low and forwards suite_ai_notes
    th = client.post("/api/advisor/threads", json={"title": "Tier test"}).json()["thread"]
    stream = client.post("/api/advisor/stream", json={"thread_id": th["id"], "message": "Plan my morning"})
    assert stream.status_code == 200
    assert len(runner.calls) == 1
    assert runner.calls[0]["model"] == "gemini-helium-low"
    assert runner.calls[0]["user_suite_notes"] == "Keep summaries concise."
    assert "Focus best between 9am and noon." in runner.calls[0]["prompt"]

    # 5. Admin custom prompt edit succeeds; member gets 403
    cp = client.put("/api/suite/admin/custom-prompt", json={"content": "Prefer 30-min blocks."})
    assert cp.status_code == 200
    assert cp.json()["exists"] is True

    member_client = authed_client(tmp_path / "settings_mem", dev_email="teen@example.com")
    assert member_client.get("/api/suite/settings").json()["admin"] is None
    assert member_client.put("/api/suite/admin/custom-prompt", json={"content": "nope"}).status_code == 403


def test_preset_buffer_syncs_profile_capacity_and_advisor_prompt(tmp_path: Path) -> None:
    """SCHEDULE-1: Routine preset buffer_pct is single source of truth across profile, board, and Advisor."""
    runner = FakeCoachRunner(["Buffer checked."])
    client = authed_client(tmp_path / "buf_sync", runner=runner)

    board = client.get("/api/board").json()
    active_preset = board["active_preset"]
    other_preset = next(p for p in board["presets"] if p["id"] != active_preset["id"])

    # Updating active preset buffer syncs user_profiles.buffer_pct and board capacity
    patch_res = client.patch(f"/api/presets/{active_preset['id']}", json={"buffer_pct": 35})
    assert patch_res.status_code == 200
    assert patch_res.json()["preset"]["buffer_pct"] == 35
    assert patch_res.json()["profile"]["buffer_pct"] == 35

    # Updating non-active preset buffer must NOT overwrite user_profiles.buffer_pct
    other_res = client.patch(f"/api/presets/{other_preset['id']}", json={"buffer_pct": 10})
    assert other_res.status_code == 200
    assert other_res.json()["profile"]["buffer_pct"] == 35

    b2 = client.get("/api/board").json()
    assert b2["profile"]["buffer_pct"] == 35
    assert b2["active_preset"]["buffer_pct"] == 35
    assert b2["today_day"]["capacity"]["buffer_pct"] == 35
    assert b2["today_day"]["capacity"]["usable_mins"] == 156  # round(240 * 0.65)

    # Advisor prompt reads active_preset['buffer_pct']
    th = client.post("/api/advisor/threads", json={"title": "Buffer Check"}).json()["thread"]
    stream = client.post("/api/advisor/stream", json={"thread_id": th["id"], "message": "Check my buffer"})
    assert stream.status_code == 200
    assert "(buffer: 35%)" in runner.calls[0]["prompt"]

    # Deleting active preset syncs user_profiles.buffer_pct to the fallback preset
    del_res = client.delete(f"/api/presets/{active_preset['id']}")
    assert del_res.status_code == 200
    assert del_res.json()["profile"]["active_preset_id"] == other_preset["id"]
    assert del_res.json()["profile"]["buffer_pct"] == 10


def test_break_down_task_default_preserves_parent_and_prompt_includes_rollup(tmp_path: Path) -> None:
    """SCHEDULE-3: break_down_task defaults to replace_original=False and Advisor prompt includes rollup context."""
    from app.proposals import BreakDownTaskPayload

    assert BreakDownTaskPayload().replace_original is False

    today = date.today().isoformat()
    tomorrow = (date.today() + timedelta(days=1)).isoformat()

    split_reply = f"""Here is a 2-step breakdown.

```schedule-proposal
{{
  "title": "Split Research Paper",
  "action": "break_down_task",
  "summary": "Keeps the parent in Backlog and schedules 2 linked chunks.",
  "payload": {{
    "task_title": "Research Paper",
    "chunks": [
      {{"title": "Research Paper: Sources", "est_minutes": 25, "scheduled_date": "{today}"}},
      {{"title": "Research Paper: Draft", "est_minutes": 45, "scheduled_date": "{tomorrow}"}}
    ]
  }}
}}
```
"""
    runner = FakeCoachRunner([split_reply, "Noted the progress."])
    client = authed_client(tmp_path / "split_rollup", runner=runner)

    paper = client.post(
        "/api/tasks",
        json={"title": "Research Paper", "tier": "must", "est_minutes": 90, "scheduled_date": today},
    ).json()["task"]

    th = client.post("/api/advisor/threads", json={"title": "Split Rollup"}).json()["thread"]
    s1 = client.post("/api/advisor/stream", json={"thread_id": th["id"], "message": "Split my paper"})
    assert s1.status_code == 200
    # Prompt teaches replace_original: false by default
    assert '"replace_original": false' in runner.calls[0]["prompt"]

    done1 = next(
        json.loads(line[6:])
        for line in s1.text.splitlines()
        if line.startswith("data: ") and '"type": "done"' in line
    )
    prop_id = done1["proposals"][0]["id"]
    app_res = client.post("/api/advisor/proposals/apply", json={"proposal_id": prop_id})
    assert app_res.status_code == 200

    # Parent stays parked in Backlog (not dropped!) with linked chunks and progress rollup
    board = client.get("/api/board").json()
    bl_parent = next((t for t in board["backlog"] if t["id"] == paper["id"]), None)
    assert bl_parent is not None
    assert bl_parent["status"] == "todo"
    assert bl_parent["chunk_progress"]["done"] == 0
    assert bl_parent["chunk_progress"]["total"] == 2
    today_chunk = next(t for t in board["today_day"]["tasks"] if t["title"] == "Research Paper: Sources")
    assert today_chunk["parent_id"] == paper["id"]

    # Follow-up advisor turn includes compact parent & chunk rollup context in snapshot
    s2 = client.post("/api/advisor/stream", json={"thread_id": th["id"], "message": "How is my paper looking?"})
    assert s2.status_code == 200
    followup_prompt = runner.calls[1]["prompt"]
    assert "parent: 0/2 chunks done" in followup_prompt
    assert f"part of [{paper['id']}] Research Paper (0/2 done)" in followup_prompt
