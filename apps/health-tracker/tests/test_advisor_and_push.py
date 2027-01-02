"""AI Advisor streaming, proposals, daily check-in, custom prompts, and Web Push tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from conftest import FakePushClient, FakeRunner, _login, make_settings, read_all_static_js
from fastapi.testclient import TestClient

from app.main import create_health_app


def test_advisor_streaming_and_one_click_proposal_apply(tmp_path: Path) -> None:
    runner = FakeRunner(advisor_text="")
    app = create_health_app(make_settings(tmp_path), runner=runner)
    client = TestClient(app)
    _login(client)

    med = client.post(
        "/api/meds",
        json={"name": "Magnesium Glycinate", "kind": "supplement", "dose": "400 mg", "schedule_slot": "bedtime"},
    ).json()

    advisor_reply = (
        "Based on your logs, tracking Magnesium Glycinate against sleep looks promising.\n\n"
        "```health-proposal\n"
        + json.dumps(
            {
                "action": "start_experiment",
                "title": "Start Magnesium 400 mg sleep trial",
                "summary": "14-day regimen-linked sleep trial",
                "payload": {
                    "regimen_id": med["id"],
                    "title": "Magnesium 400 mg sleep trial",
                    "rule_text": "Take Magnesium Glycinate 400 mg at bedtime",
                    "target_metric": "sleep_hours",
                    "target_direction": "higher",
                    "outcome_lag_days": 1,
                    "duration_days": 14,
                },
            }
        )
        + "\n```\n"
        "```health-proposal\n"
        '{"action":"add_doctor_question","title":"Ask about ApoB lab",'
        '"summary":"Follow up on LDL 128 mg/dL",'
        '"payload":{"question":"Should we check ApoB alongside my next lipid panel?"}}\n'
        "```\n"
        "```health-proposal\n"
        '{"action":"start_experiment","title":"Unlinked habit should fail",'
        '"summary":"Missing regimen_id",'
        '"payload":{"title":"Unlinked Walk","rule_text":"Walk 20 min","target_metric":"sleep_hours","target_direction":"higher","duration_days":14}}\n'
        "```"
    )
    app.state.runner = FakeRunner(advisor_text=advisor_reply)

    th = client.post("/api/advisor/threads", json={"title": "Sleep chat"}).json()
    resp = client.post("/api/advisor/stream", json={"thread_id": th["id"], "message": "How can I sleep better?"})
    assert resp.status_code == 200
    assert "data:" in resp.text

    detail = client.get(f"/api/advisor/threads/{th['id']}").json()
    assert len(detail["proposals"]) == 3
    assert "health-proposal" not in detail["messages"][-1]["content"]

    p_linked, p_doc, p_unlinked = detail["proposals"]
    # Apply the two valid clinical proposals
    for p in (p_linked, p_doc):
        ap = client.post("/api/advisor/proposals/apply", json={"proposal_id": p["id"]})
        assert ap.status_code == 200, ap.text
        assert ap.json()["proposal"]["status"] == "applied"

    # Unlinked start_experiment without regimen_id is rejected with 400 (HEALTH-1)
    ap_bad = client.post("/api/advisor/proposals/apply", json={"proposal_id": p_unlinked["id"]})
    assert ap_bad.status_code == 400
    assert "regimen_id" in ap_bad.json()["detail"]

    # Verify both valid proposals took effect via /api/dashboard
    dash = client.get("/api/dashboard?days=30").json()
    assert any(
        i["title"] == "Magnesium 400 mg sleep trial" and i["regimen_id"] == med["id"]
        for i in dash["interventions"]
    )
    assert any("ApoB" in q for q in dash["profile"]["doctor_questions"])


def test_streaming_proposal_sanitizer_and_zero_leak_sse(tmp_path: Path) -> None:
    from app.prompts import StreamingProposalSanitizer

    # 1. Unit tests: incremental chunk & cumulative snapshot zero-flicker + non-proposal preservation
    inc = StreamingProposalSanitizer("health-proposal")
    sample_stream = [
        "Great progress! ",
        "```py",
        "thon\nprint(1)\n```\n",
        "Try this next:\n",
        "`",
        "``",
        "health-p",
        "roposal\n",
        '{"action":"start_experiment","title":"Earlier dinner","summary":"Before 7:30 PM","payload":{}}\n',
        "```",
        "\nLet me know!",
    ]
    out_chunks: list[str] = []
    prop_events: list[dict[str, Any]] = []
    for piece in sample_stream:
        delta, pev = inc.feed_chunk(piece)
        out_chunks.append(delta)
        if pev:
            prop_events.append(pev)
        # Never expose partial opening fence or raw proposal JSON in incremental deltas
        assert "health-proposal" not in delta
        assert "start_experiment" not in delta
    out_chunks.append(inc.flush_chunk())
    full_safe = "".join(out_chunks)
    assert "```python\nprint(1)\n```" in full_safe
    assert "Great progress!" in full_safe
    assert "Let me know!" in full_safe
    assert "health-proposal" not in full_safe
    assert any("Earlier dinner" in (ev.get("titles") or []) for ev in prop_events)

    # Cumulative snapshot mode
    snap = StreamingProposalSanitizer("health-proposal")
    s1, p1 = snap.feed_snapshot("Hello `")
    assert s1 == "Hello "
    assert p1 is None
    s2, p2 = snap.feed_snapshot("Hello ```health-p")
    assert s2 == "Hello "
    assert p2 is not None and p2["building"] is True
    s3, p3 = snap.feed_snapshot('Hello ```health-proposal\n{"title":"Cut late coffee","action":"start_experiment"}')
    assert s3 == "Hello "
    assert p3 is not None and p3["titles"] == ["Cut late coffee"]

    # False-positive partial prefix (```health-plan) flips building back to False cleanly
    snap_fp = StreamingProposalSanitizer("health-proposal")
    _, fp1 = snap_fp.feed_snapshot("Note ```health-p")
    assert fp1 is not None and fp1["building"] is True
    fp_text, fp2 = snap_fp.feed_snapshot("Note ```health-plan\nwalk daily\n```")
    assert "```health-plan" in fp_text
    assert fp2 is not None and fp2["building"] is False and fp2["count"] == 0

    # Verify collapsed desktop grid uses single minmax(0, 1fr) track (never 0px 0px collapse bug) via shared chassis
    from toolbox_core.ui import UI_STATIC_DIR

    advisor_css = (UI_STATIC_DIR / "advisor.css").read_text(encoding="utf-8")
    assert ".workspace-layout.advisor-collapsed {\n    grid-template-columns: minmax(0, 1fr);\n  }" in advisor_css
    index_html = (Path(__file__).resolve().parents[1] / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert "<!-- TOOLBOX_UI_HEAD -->" in index_html

    # 2. Integration SSE zero-leak on BOTH Advisor Chat AND Weekly Review
    class ChunkedFakeRunner(FakeRunner):
        async def run_turn(self, **kwargs: Any):
            self.turn_calls.append(kwargs)
            parts = [
                "Sleep looks better on walk days.\n\n",
                "`",
                "``health-pro",
                "posal\n",
                '{"action":"start_experiment","title":"Evening 20m walk","summary":"Walk after dinner",',
                '"payload":{"title":"Evening 20m walk","rule_text":"Walk 20 min","target_metric":"sleep_hours","target_direction":"higher","duration_days":14}}\n',
                "```",
            ]
            acc = ""
            for p in parts:
                acc += p
                yield {"type": "delta", "content": acc}
            yield {
                "type": "done",
                "content": acc,
                "conversation_id": "conv_chunked_1",
                "usage": {"input_tokens": 100, "output_tokens": 50, "cached_tokens": 0},
                "steps": [],
                "model": "gemini-4-neon-medium",
                "auth_mode": "subscription",
                "duration_seconds": 0.9,
            }

    app = create_health_app(make_settings(tmp_path), runner=ChunkedFakeRunner())
    client = TestClient(app)
    _login(client)

    def _parse_sse(raw_text: str) -> list[dict[str, Any]]:
        events = []
        for frame in raw_text.split("\n\n"):
            for line in frame.splitlines():
                line = line.strip()
                if line.startswith("data:"):
                    events.append(json.loads(line[5:].strip()))
        return events

    # Advisor chat SSE
    th = client.post("/api/advisor/threads", json={"title": "Zero leak test"}).json()
    chat_resp = client.post("/api/advisor/stream", json={"thread_id": th["id"], "message": "Sleep tips?"})
    assert chat_resp.status_code == 200
    chat_events = _parse_sse(chat_resp.text)
    chat_deltas = [e for e in chat_events if e.get("type") == "delta"]
    assert chat_deltas
    for d in chat_deltas:
        assert "health-proposal" not in d["content"]
        assert "start_experiment" not in d["content"]
        assert not d["content"].endswith("`")
    chat_building = [e for e in chat_events if e.get("type") == "proposal_building"]
    assert any("Evening 20m walk" in (e.get("titles") or []) for e in chat_building)
    chat_done = next(e for e in chat_events if e.get("type") == "done")
    assert len(chat_done["proposals"]) == 1
    assert "health-proposal" not in chat_done["message"]["content"]

    # Weekly review SSE
    rev_resp = client.post("/api/weekly-reviews/generate")
    assert rev_resp.status_code == 200
    rev_events = _parse_sse(rev_resp.text)
    rev_deltas = [e for e in rev_events if e.get("type") == "delta"]
    assert rev_deltas
    for d in rev_deltas:
        assert "health-proposal" not in d["content"]
        assert "start_experiment" not in d["content"]
        assert not d["content"].endswith("`")
    assert any(e.get("type") == "proposal_building" for e in rev_events)
    rev_done = next(e for e in rev_events if e.get("type") == "done")
    assert "health-proposal" not in rev_done["review"]["content"]
    assert len(rev_done["proposals"]) == 1
    assert rev_done["proposal_thread_id"]
    rev_thread = client.get(f"/api/advisor/threads/{rev_done['proposal_thread_id']}").json()
    assert len(rev_thread["proposals"]) == 1


def test_daily_checkin_log_proposal_nudges_and_mark_done(tmp_path: Path, monkeypatch) -> None:
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    import toolbox_core.tz as tz_mod

    # 8:15 PM Pacific on 2026-12-24 -> evening mode
    fixed_utc = datetime(2026, 12, 25, 4, 15, tzinfo=UTC)
    monkeypatch.setattr(
        tz_mod,
        "now_in_tz",
        lambda tz_name: fixed_utc.astimezone(ZoneInfo(tz_mod.validate_tz(tz_name) or "UTC")),
    )

    checkin_reply = (
        "Got it — here's your 1-click Evening Check-In card:\n\n"
        "```health-proposal\n"
        + json.dumps(
            {
                "action": "log_checkin_items",
                "title": "Save Evening Check-In",
                "summary": "Log PM BP 122/78, dinner, bedtime meds, habit check-off, and ratings.",
                "payload": {
                    "local_date": "2026-12-24",
                    "entries": [
                        {
                            "entry_type": "meal",
                            "title": "Grilled salmon & broccoli",
                            "meal_slot": "dinner",
                            "occurred_at": "2026-12-24T18:45",
                            "tags": ["high_protein", "vegetables"],
                            "metrics": {"kcal": 620, "protein_g": 45, "fiber_g": 8, "sodium_mg": 520},
                        }
                    ],
                    "vitals": [
                        {
                            "vital_type": "bp",
                            "systolic": 122,
                            "diastolic": 78,
                            "pulse": 64,
                            "time_of_day": "pm",
                        }
                    ],
                    "med_stacks": ["evening"],
                },
            }
        )
        + "\n```\n\n"
        "```health-proposal\n"
        + json.dumps(
            {
                "action": "set_nudge",
                "title": "Add BP timing reminder",
                "summary": "Note pre/post coffee for BP readings this week.",
                "payload": {"text": "Note if BP was pre-coffee", "prefill": "BP ", "days": 7},
            }
        )
        + "\n```"
    )

    class CheckinRunner(FakeRunner):
        async def run_turn(self, **kwargs: Any):
            self.turn_calls.append(kwargs)
            reply = checkin_reply
            yield {"type": "delta", "content": reply}
            yield {
                "type": "done",
                "content": reply,
                "conversation_id": "conv_chk_1",
                "usage": {"input_tokens": 200, "output_tokens": 100, "cached_tokens": 0},
                "steps": [],
                "model": "gemini-4-neon-medium",
                "auth_mode": "subscription",
                "duration_seconds": 0.9,
            }

    runner = CheckinRunner()
    fake_push = FakePushClient(configured=True)
    app = create_health_app(make_settings(tmp_path), runner=runner, push_client=fake_push)
    client = TestClient(app)
    _login(client)
    hdrs = {"X-Timezone": "America/Los_Angeles"}

    # Seed sample data (gives 14-day routine baseline!) + add untaken evening med, 0-min workout, & unlinked legacy habit
    assert client.post("/api/sample/seed", headers=hdrs).status_code == 200
    client.post(
        "/api/meds",
        headers=hdrs,
        json={"name": "Omega-3 Fish Oil", "kind": "supplement", "dose": "1000 mg", "schedule_slot": "evening"},
    )
    workout = client.post(
        "/api/entries",
        headers=hdrs,
        json={
            "entry_type": "activity",
            "title": "Pull Day (Fitbod)",
            "local_date": "2026-12-24",
            "occurred_at": "2026-12-24T12:15",
            "metrics": {"duration_min": 0, "active_kcal": 210},
        },
    ).json()
    client.post(
        "/api/interventions",
        headers=hdrs,
        json={
            "title": "30-min evening walk",
            "rule_text": "Walk 30 min",
            "status": "testing",
            "target_metric": "bp_systolic",
            "target_direction": "lower",
        },
    )

    # Dashboard at 8:15 PM surfaces evening check-in nudge + named due med nudge (no standalone habits!)
    dash = client.get("/api/dashboard?days=30", headers=hdrs).json()
    assert dash["evening_checkin"]["is_evening"] is True
    assert dash["evening_checkin"]["completed"] is False
    nudge_ids = [n["id"] for n in dash["nudges"]]
    assert "evening_checkin" in nudge_ids
    assert "subjective_checkin" not in nudge_ids
    assert any(n["label"] == "Omega-3 Fish Oil due" for n in dash["nudges"])
    assert dash["routine_baseline"]["bp_days"] >= 3

    # 1. Start Daily Check-In -> instant deterministic overview table + Turn-1 Yes/No cards for due meds ONLY (ZERO LLM calls!)
    res1 = client.post("/api/advisor/daily-checkin", headers=hdrs, json={})
    assert res1.status_code == 200
    events1 = [
        json.loads(line[6:]) for line in res1.text.splitlines() if line.startswith("data: ")
    ]
    done1 = next(e for e in events1 if e.get("type") == "done")
    assert done1["model"] == "instant"
    assert len(runner.turn_calls) == 0
    overview_md = done1["message"]["content"]
    assert "| Today | Summary |" in overview_md
    assert "Pull Day (Fitbod)" in overview_md
    assert "_Open:_" not in overview_md
    turn1_props = done1["proposals"]
    assert turn1_props, "Instant check-in should emit Turn-1 Yes/No proposal cards for due meds"
    assert all(p.get("meta", {}).get("confirm_style") == "yes_no" for p in turn1_props)
    assert any("Omega-3 Fish Oil" in p["title"] for p in turn1_props)
    # Standalone habits must NOT leak into Evening Check-In Yes/No cards (HEALTH-1)
    assert not any("30-min evening walk" in p["title"] for p in turn1_props)
    thread_id = next(e["thread"]["id"] for e in events1 if e.get("type") == "thread")

    # Completing check-in via Done endpoint marks it completed cleanly
    comp_res = client.post("/api/advisor/daily-checkin/complete", headers=hdrs)
    assert comp_res.status_code == 200 and comp_res.json()["ok"] is True

    # 2. Second click on same day reuses existing check-in thread without new LLM turn
    res2 = client.post("/api/advisor/daily-checkin", headers=hdrs, json={})
    events2 = [
        json.loads(line[6:]) for line in res2.text.splitlines() if line.startswith("data: ")
    ]
    assert any(e.get("type") == "reused" for e in events2)
    assert len(runner.turn_calls) == 0

    # 3. User sends follow-up in check-in thread -> prompt includes Today's Check-In Context + entry IDs
    res3 = client.post(
        "/api/advisor/stream",
        headers=hdrs,
        json={"thread_id": thread_id, "message": "BP 122/78, salmon & broccoli at 6:45, took Omega-3 Fish Oil"},
    )
    assert res3.status_code == 200
    assert len(runner.turn_calls) == 1
    assert "Today's Check-In Context (2026-12-24)" in runner.turn_calls[0]["prompt"]
    assert workout["id"] in runner.turn_calls[0]["prompt"]

    detail = client.get(f"/api/advisor/threads/{thread_id}", headers=hdrs).json()
    followup_log_prop = next(
        p for p in detail["proposals"] if p["action"] == "log_checkin_items" and p.get("title") == "Save Evening Check-In"
    )
    nudge_prop = next(p for p in detail["proposals"] if p["action"] == "set_nudge")

    # 4. Apply log_checkin_items -> logs meal, PM BP, evening med & marks evening done (no checkin/habit rows)
    ap = client.post("/api/advisor/proposals/apply", json={"proposal_id": followup_log_prop["id"]}, headers=hdrs)
    assert ap.status_code == 200, ap.text
    logged = ap.json()["result"]["logged"]
    assert len(logged["entries"]) == 1
    assert logged["entries"][0]["title"] == "Grilled salmon & broccoli"
    assert len(logged["vitals"]) == 1
    assert logged["vitals"][0]["systolic"] == 122
    assert len(logged["med_stack_events"]) >= 1
    assert "checkin" not in logged
    assert "intervention_checkins" not in logged

    # 5. Verify entry_updates patches existing workout in place (preserving active_kcal) + 10s Undo reverts it
    upd_prop_msg = app.state.db.append_message(
        detail["thread"]["user_id"],
        thread_id,
        role="assistant",
        content="Updated workout duration.",
        proposals=[
            {
                "action": "log_checkin_items",
                "title": "Update Pull Day duration",
                "summary": "Set Pull Day (Fitbod) to 45 min.",
                "payload": {
                    "local_date": "2026-12-24",
                    "entry_updates": [{"entry_id": workout["id"], "metrics": {"duration_min": 45}}],
                },
            }
        ],
        auto_title=False,
    )
    upd_prop_id = upd_prop_msg["proposals"][0]["id"]
    ap_upd = client.post("/api/advisor/proposals/apply", json={"proposal_id": upd_prop_id}, headers=hdrs)
    assert ap_upd.status_code == 200, ap_upd.text
    patched_w = app.state.db.get_entry(detail["thread"]["user_id"], workout["id"])
    assert patched_w is not None
    assert patched_w["metrics"]["duration_min"] == 45
    assert patched_w["metrics"]["active_kcal"] == 210

    undo_upd = client.post("/api/advisor/proposals/undo", json={"proposal_id": upd_prop_id}, headers=hdrs)
    assert undo_upd.status_code == 200, undo_upd.text
    reverted_w = app.state.db.get_entry(detail["thread"]["user_id"], workout["id"])
    assert reverted_w is not None
    assert reverted_w["metrics"]["duration_min"] == 0

    # Apply set_nudge -> shows up in dashboard nudges and can be deleted via DELETE /api/nudges/{id}
    ap_nudge = client.post("/api/advisor/proposals/apply", json={"proposal_id": nudge_prop["id"]}, headers=hdrs)
    assert ap_nudge.status_code == 200
    nudge_id = ap_nudge.json()["result"]["nudge"]["id"]

    dash_after = client.get("/api/dashboard?days=30", headers=hdrs).json()
    assert dash_after["evening_checkin"]["completed"] is True
    assert any(n.get("nudge_note_id") == nudge_id for n in dash_after["nudges"])
    assert "evening_checkin" not in [n["id"] for n in dash_after["nudges"]]

    del_resp = client.delete(f"/api/nudges/{nudge_id}", headers=hdrs)
    assert del_resp.status_code == 200
    dash_clean = client.get("/api/dashboard?days=30", headers=hdrs).json()
    assert not any(n.get("nudge_note_id") == nudge_id for n in dash_clean["nudges"])


def test_push_endpoints_and_keygen(tmp_path: Path) -> None:
    from dataclasses import replace

    from app.push_keygen import generate_push_credentials

    creds = generate_push_credentials()
    assert len(creds["PUSH_API_TOKEN"]) == 64
    assert len(creds["VAPID_PUBLIC_KEY"]) >= 80
    assert len(creds["VAPID_PRIVATE_KEY"]) >= 40

    base_cfg = replace(
        make_settings(tmp_path),
        push_worker_url="https://health.example.com",
        push_api_token=creds["PUSH_API_TOKEN"],
        vapid_public_key=creds["VAPID_PUBLIC_KEY"],
    )
    fake_push = FakePushClient(configured=True)
    app = create_health_app(base_cfg, runner=FakeRunner(), push_client=fake_push)
    client = TestClient(app)
    _login(client)
    hdrs = {"X-Timezone": "America/Los_Angeles"}

    cfg_resp = client.get("/api/push/settings", headers=hdrs).json()
    assert cfg_resp["configured"] is True
    assert cfg_resp["vapid_public_key"] == creds["VAPID_PUBLIC_KEY"]
    assert cfg_resp["subscriptions_count"] == 0

    # Subscribe a device -> stored in SQLite and synced to Worker
    sub_resp = client.post(
        "/api/push/subscribe",
        headers=hdrs,
        json={
            "endpoint": "https://fcm.googleapis.com/fcm/send/device-token-abc",
            "p256dh": "BTestP256dhKeyValue1234567890",
            "auth": "TestAuthSecret123",
            "device_label": "Android PWA",
        },
    )
    assert sub_resp.status_code == 200
    sub_id = sub_resp.json()["sub_id"]
    assert sub_resp.json()["synced"] is True
    assert len(fake_push.synced) == 1

    # Update reminder preferences -> re-syncs subscribed device
    pref_resp = client.put(
        "/api/push/preferences",
        headers=hdrs,
        json={
            "evening_enabled": True,
            "evening_time": "21:00",
            "morning_enabled": True,
            "morning_time": "08:00",
            "skip_if_done": True,
        },
    )
    assert pref_resp.status_code == 200
    assert pref_resp.json()["synced_count"] == 1
    assert pref_resp.json()["preferences"]["evening_time"] == "21:00"
    assert pref_resp.json()["preferences"]["morning_enabled"] is True

    # Send test notification -> includes live daily rundown (without subjective energy prompt)
    test_resp = client.post("/api/push/test", headers=hdrs, json={})
    assert test_resp.status_code == 200
    assert test_resp.json()["sent"] == 1
    assert len(fake_push.test_calls) == 1
    assert "energy" not in str(fake_push.test_calls[0]["body"] or "").lower()
    assert "wrap-up" in str(fake_push.test_calls[0]["body"] or "").lower()

    # Reconcile KV-pruned expired subscription on GET /api/push/settings
    fake_push.active_sub_ids = set()
    reconciled = client.get("/api/push/settings", headers=hdrs).json()
    assert reconciled["pruned_expired"] == 1
    assert reconciled["subscriptions_count"] == 0

    # Re-subscribe & unsubscribe cleanly
    sub2 = client.post(
        "/api/push/subscribe",
        headers=hdrs,
        json={
            "endpoint": "https://fcm.googleapis.com/fcm/send/device-token-fresh",
            "p256dh": "BTestP256dhKeyValue1234567890",
            "auth": "TestAuthSecret123",
            "device_label": "Android PWA",
        },
    )
    assert sub2.status_code == 200
    sub_id = sub2.json()["sub_id"]
    unsub = client.delete(f"/api/push/subscribe?sub_id={sub_id}", headers=hdrs)
    assert unsub.status_code == 200
    assert unsub.json()["removed"] == 1
    assert sub_id in fake_push.deleted


def test_push_keygen_cli_write_env_and_secret_safety(tmp_path: Path, capsys) -> None:
    import stat

    from app.push_keygen import main as keygen_main

    # 1. Default invocation without flags warns and refuses to print secrets
    rc_default = keygen_main([])
    captured_default = capsys.readouterr()
    assert rc_default == 2
    assert "VAPID_PRIVATE_KEY=" not in captured_default.out
    assert "PUSH_API_TOKEN=" not in captured_default.out
    assert "--write-env" in captured_default.err

    # 2. --write-env writes 0600 file and prints ONLY VAPID_PUBLIC_KEY + confirmation (never private key or token!)
    env_file = tmp_path / "push-secrets.env"
    rc_write = keygen_main(["--write-env", str(env_file)])
    captured_write = capsys.readouterr()
    assert rc_write == 0
    assert env_file.is_file()
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600

    kv = {}
    for line in env_file.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            kv[k.strip()] = v.strip()
    assert set(kv.keys()) == {"VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY", "PUSH_API_TOKEN"}
    assert len(kv["PUSH_API_TOKEN"]) == 64
    assert kv["VAPID_PUBLIC_KEY"] in captured_write.out
    assert str(env_file) in captured_write.out
    assert kv["VAPID_PRIVATE_KEY"] not in captured_write.out
    assert kv["VAPID_PRIVATE_KEY"] not in captured_write.err
    assert kv["PUSH_API_TOKEN"] not in captured_write.out
    assert kv["PUSH_API_TOKEN"] not in captured_write.err

    # 3. Re-running --write-env preserves unrelated lines in an existing file and keeps 0600
    env_file.write_text("# Keep comment\nEXISTING_VAR=hello\n" + env_file.read_text(encoding="utf-8"), encoding="utf-8")
    assert keygen_main(["--write-env", str(env_file)]) == 0
    _ = capsys.readouterr()
    updated_text = env_file.read_text(encoding="utf-8")
    assert "# Keep comment" in updated_text
    assert "EXISTING_VAR=hello" in updated_text
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600

    # 4. --print-secrets prints full credentials with stderr warning
    rc_print = keygen_main(["--print-secrets"])
    captured_print = capsys.readouterr()
    assert rc_print == 0
    assert "VAPID_PUBLIC_KEY=" in captured_print.out
    assert "VAPID_PRIVATE_KEY=" in captured_print.out
    assert "PUSH_API_TOKEN=" in captured_print.out
    assert "Warning:" in captured_print.err


def test_custom_prompt_override_and_sandbox_isolation(tmp_path: Path, monkeypatch) -> None:
    from app.agent_runner import DockerAgyRunner

    settings = make_settings(tmp_path)
    (settings.data_dir / "custom_prompt.md").write_text(
        "Always emphasize Zone 2 cardio and potassium intake.",
        encoding="utf-8",
    )
    runner = FakeRunner(advisor_text="All set.")
    app = create_health_app(settings, runner=runner)
    client = TestClient(app)
    _login(client)

    th = client.post("/api/advisor/threads", json={"title": "Custom prompt test"}).json()
    resp = client.post(
        "/api/advisor/stream",
        json={"thread_id": th["id"], "message": "What should I focus on?", "active_tab": "trends"},
    )
    assert resp.status_code == 200
    assert runner.turn_calls
    assert "Always emphasize Zone 2 cardio and potassium intake." in runner.turn_calls[-1]["prompt"]
    assert runner.turn_calls[-1]["active_tab"] == "trends"

    # Verify DockerAgyRunner isolates admin OAuth dir and applies sandbox resource overrides
    src_admin = settings.admin_gemini_dir
    (src_admin / "antigravity-cli").mkdir(parents=True)
    (src_admin / "antigravity-cli" / "antigravity-oauth-token-unified").write_text("tok", encoding="utf-8")
    (src_admin / "conversation_summaries.db").write_text("do-not-copy", encoding="utf-8")

    monkeypatch.setenv("TOOLBOX_SANDBOX_MEMORY", "3g")
    real_runner = DockerAgyRunner(settings)
    ws = settings.user_workspace_dir("usr_1")
    cmd, env_file, auth_mode = real_runner._build_docker_cmd(
        container_name="app-run-health-test",
        user_id="usr_1",
        user_role="admin",
        workspace_dir=ws,
        prompt="hi",
        model="gemini-4-neon-medium",
        effort="medium",
    )
    assert env_file is None
    assert auth_mode == "subscription"
    assert "wake-hub.keep-awake=true" in cmd
    assert "--memory=3g" in cmd
    iso_dir = settings.users_dir / "usr_1" / "gemini-state" / "admin"
    assert f"{iso_dir}:/home/student/.gemini" in cmd
    assert f"{src_admin}:/home/student/.gemini" not in cmd
    assert (iso_dir / "antigravity-cli" / "antigravity-oauth-token-unified").is_file()
    assert not (iso_dir / "conversation_summaries.db").exists()


def test_evening_push_rundown_formatter_and_sw_self_heal(tmp_path: Path) -> None:
    import app.prompts as prompts_mod
    from app.analytics import build_evening_push_rundown, format_due_med_names
    from app.push_client import HEALTH_PUSH_SLOTS
    from toolbox_core.ui import UI_STATIC_DIR

    # Unused build_daily_checkin_prompt removed (HEALTH-1), and push copy removes 'energy rating (1-5)' (HEALTH-5)
    assert not hasattr(prompts_mod, "build_daily_checkin_prompt")
    evening_slot = next(s for s in HEALTH_PUSH_SLOTS if s.id == "evening")
    assert "energy" not in evening_slot.description.lower()
    assert "energy" not in evening_slot.body.lower()

    # HEALTH-2: due-med suggestion formatter names untaken meds instead of 'Weekly — Friday'
    _, disp_fri, nudge_fri = format_due_med_names(
        {
            "slot": "weekly",
            "schedule_day": "friday",
            "label": "Weekly — Friday",
            "overdue": False,
            "meds": [{"name": "Vitamin D2", "taken": False}],
        }
    )
    assert disp_fri == "Vitamin D2"
    assert nudge_fri == "Vitamin D2 due"

    _, disp_overdue, nudge_overdue = format_due_med_names(
        {
            "slot": "weekly",
            "schedule_day": "friday",
            "label": "Weekly — Friday",
            "overdue": True,
            "meds": [{"name": "Vitamin D2", "taken": False}],
        }
    )
    assert disp_overdue == "Vitamin D2 (Fri)"
    assert nudge_overdue == "Vitamin D2 due (Fri)"

    _, disp_multi, nudge_multi = format_due_med_names(
        {
            "slot": "morning",
            "label": "Morning Medications",
            "meds": [
                {"name": "Amlodipine", "taken": False},
                {"name": "Vitamin D3", "taken": False},
                {"name": "Fish Oil", "taken": True},
            ],
        }
    )
    assert disp_multi == "Amlodipine +1"
    assert nudge_multi == "Amlodipine +1 due"

    empty_msg = build_evening_push_rundown({"today_summary": {}, "routine_baseline": {}})
    assert "Nothing logged yet today." in empty_msg
    assert "energy" not in empty_msg.lower()
    assert len(empty_msg) <= 250

    busy_msg = build_evening_push_rundown(
        {
            "today_summary": {
                "meal_count": 2,
                "kcal_est": 1340,
                "active_min": 35,
                "bp_systolic": 124.0,
                "bp_diastolic": 79.0,
                "sleep_hours": 7.4,
                "weight_lb": 200.2,
                "has_dinner": False,
                "due_med_stacks": [
                    {
                        "slot": "weekly",
                        "schedule_day": "friday",
                        "label": "Weekly — Friday",
                        "med_names": ["Vitamin D2"],
                        "display_name": "Vitamin D2 (Fri)",
                        "overdue": True,
                        "remaining": 1,
                    }
                ],
            },
            "routine_baseline": {"bp_pm_days": 5},
        }
    )
    assert "2 meals (~1,340 kcal)" in busy_msg
    assert "35m active" in busy_msg
    assert "BP 124/79" in busy_msg
    assert "7.4h sleep" in busy_msg
    assert "energy (1–5)" not in busy_msg.lower()
    assert "Vitamin D2 (Fri)" in busy_msg
    assert "Weekly — Friday" not in busy_msg
    assert len(busy_msg) <= 250

    done_msg = build_evening_push_rundown(
        {
            "today_summary": {
                "meal_count": 3,
                "kcal_est": 1900,
                "has_dinner": True,
            },
            "routine_baseline": {},
        }
    )
    assert "How was your energy" not in done_msg
    assert "3 meals" in done_msg

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    sw_js = TestClient(create_health_app(make_settings(tmp_path), runner=FakeRunner())).get("/sw.js").text
    sw_runtime = (UI_STATIC_DIR / "sw-runtime.js").read_text(encoding="utf-8")
    core_push_js = (UI_STATIC_DIR / "push.js").read_text(encoding="utf-8")
    app_js = read_all_static_js(static_dir)
    assert 'addEventListener("pushsubscriptionchange"' in sw_runtime
    assert '"enablePush": true' in sw_js or "enablePush: true" in sw_js
    assert "syncPushSubscriptionOnLoad" in app_js
    assert "subscribeFreshPushEndpoint" in core_push_js
    assert "subIdForEndpoint" in core_push_js


def test_push_background_dispatcher_bounds_workers_coalesces_and_shuts_down(
    tmp_path: Path,
    monkeypatch,
) -> None:
    import threading
    import time

    from app.db import Database
    from app.routes import deps

    db = Database(make_settings(tmp_path).db_path)
    user = db.upsert_user(email="admin@example.com", name="Admin", picture="", role="admin")
    uid = user["id"]
    db.upsert_push_subscription(
        uid,
        sub_id="sub_coalesce_1",
        endpoint="https://fcm.googleapis.com/fcm/send/coalesce-1",
        p256dh="BTestKey",
        auth="TestAuth",
        device_label="Phone",
    )

    fake_push = FakePushClient(configured=True)
    dispatcher = deps.PushBackgroundDispatcher(max_workers=2)

    first_started = threading.Event()
    release_first = threading.Event()
    compute_calls = 0
    compute_lock = threading.Lock()

    def _fake_compute(_db: Any, _uid: str, _tz: str) -> tuple[str, str]:
        nonlocal compute_calls
        with compute_lock:
            compute_calls += 1
            call_num = compute_calls
        if call_num == 1:
            first_started.set()
            release_first.wait(timeout=3.0)
        return "2026-12-24", f"Rundown pass #{call_num}"

    monkeypatch.setattr(deps, "compute_live_evening_rundown", _fake_compute)

    # First call starts running and pauses on the barrier; 7 more rapid calls for the same (uid, date)
    # must coalesce into at most ONE follow-up run instead of 7 extra dashboard queries.
    deps.fire_push_daily_summary(db, fake_push, uid, "UTC", dispatcher=dispatcher)
    assert first_started.wait(timeout=2.0)
    for _ in range(7):
        deps.fire_push_daily_summary(db, fake_push, uid, "UTC", dispatcher=dispatcher)
    release_first.set()
    dispatcher.flush(timeout=3.0)

    assert compute_calls == 2
    assert len(fake_push.daily_summaries) == 2
    assert fake_push.daily_summaries[-1]["body"] == "Rundown pass #2"

    # Verify bounded concurrency: max concurrent mark_done workers never exceeds max_workers=2.
    active = 0
    peak_active = 0
    active_lock = threading.Lock()
    orig_mark_done = fake_push.mark_done_safe

    def _tracked_mark_done(**kwargs: Any) -> bool:
        nonlocal active, peak_active
        with active_lock:
            active += 1
            peak_active = max(peak_active, active)
        try:
            time.sleep(0.03)
            return orig_mark_done(**kwargs)
        finally:
            with active_lock:
                active -= 1

    monkeypatch.setattr(fake_push, "mark_done_safe", _tracked_mark_done)
    for i in range(8):
        deps.fire_push_mark_done(fake_push, uid, "evening", f"2026-12-{10 + i:02d}", dispatcher=dispatcher)

    dispatcher.shutdown(wait=True)
    assert dispatcher.is_shutdown is True
    assert peak_active <= 2
    assert len(fake_push.marked_done) == 8

    # After shutdown, further submissions are safely ignored.
    deps.fire_push_mark_done(fake_push, uid, "morning", "2026-12-25", dispatcher=dispatcher)
    assert len(fake_push.marked_done) == 8


def test_health_app_lifespan_shuts_down_push_dispatcher_cleanly(tmp_path: Path) -> None:
    fake_push = FakePushClient(configured=True)
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner(), push_client=fake_push)
    dispatcher = app.state.push_dispatcher
    assert dispatcher.max_workers == 2
    assert dispatcher.is_shutdown is False

    with TestClient(app) as client:
        _login(client)
        r = client.post(
            "/api/vitals",
            headers={"X-Timezone": "America/Los_Angeles"},
            json={
                "vital_type": "bp",
                "systolic": 122,
                "diastolic": 78,
                "time_of_day": "am",
                "local_date": "2026-12-24",
            },
        )
        assert r.status_code == 200
        assert dispatcher.is_shutdown is False

    # Lifespan shutdown waits for pending mark_done task and closes the bounded executor.
    assert dispatcher.is_shutdown is True
    assert any(item["slot"] == "morning" and item["local_date"] == "2026-12-24" for item in fake_push.marked_done)


def test_health_suite_settings_push_resync_and_internal_context_bridge(tmp_path: Path) -> None:
    from dataclasses import replace

    from app.push_client import WorkerPushClient, opaque_user_key

    cfg = replace(
        make_settings(tmp_path),
        internal_context_token="bridge-secret-token-health-12345",
        push_worker_url="https://health.example.com",
        push_api_token="push-tok-123",
        vapid_public_key="BTestVapidPublicKeyValue0123456789abcdefghijklmnopqrstuvwxyz",
    )
    fake_push = FakePushClient(configured=True)
    runner = FakeRunner(advisor_text="Looks good.")
    app = create_health_app(cfg, runner=runner, push_client=fake_push)
    client = TestClient(app)
    _login(client, "admin@example.com")

    # 1. WorkerPushClient preserves legacy health:<user_id> HMAC key format
    real_push = WorkerPushClient(cfg)
    assert real_push.derive_user_key("usr_abc123") == opaque_user_key("usr_abc123", cfg.app_secret_key)

    # 2. GET /api/suite/settings returns push, health_context bridge, health notes, exports, sample, usage
    st = client.get("/api/suite/settings", headers={"X-Timezone": "America/Los_Angeles"})
    assert st.status_code == 200, st.text
    st_body = st.json()
    assert st_body["push"]["supported"] is True
    assert st_body["push"]["configured"] is True
    assert st_body["app"]["ai_notes"]["supported"] is True
    assert st_body["app"]["ai_notes"]["label"] == "Health Notes"
    assert any(p["name"] == "health_context" and p["active"] for p in st_body["bridges"]["provides"])
    assert st_body["usage"]["supported"] is True
    assert len(st_body["data_actions"]["exports"]) == 2

    # 3. PATCH /api/suite/app-settings persists Health Notes onto user_profile
    notes_res = client.patch(
        "/api/suite/app-settings",
        json={"ai_notes": "Sensitive to late caffeine; prefer low-sodium dinners."},
    )
    assert notes_res.status_code == 200, notes_res.text
    assert notes_res.json()["ai_notes"] == "Sensitive to late caffeine; prefer low-sodium dinners."
    assert (
        client.get("/api/dashboard?days=30").json()["profile"]["health_notes"]
        == "Sensitive to late caffeine; prefer low-sodium dinners."
    )

    # 4. Subscribe push device, then PATCH /api/suite/settings -> syncs units, TZ, quiet hours, and resyncs push
    sub = client.post(
        "/api/push/subscribe",
        headers={"X-Timezone": "America/Los_Angeles"},
        json={
            "endpoint": "https://fcm.googleapis.com/fcm/send/suite-sync-device",
            "p256dh": "BTestP256dhKeyValue1234567890",
            "auth": "TestAuthSecret123",
            "device_label": "Android PWA",
        },
    )
    assert sub.status_code == 200
    assert len(fake_push.synced) == 1

    patch_suite = client.patch(
        "/api/suite/settings",
        json={
            "timezone_mode": "pinned",
            "timezone": "America/New_York",
            "units": "metric",
            "quiet_hours_start": "22:30",
            "quiet_hours_end": "07:00",
            "suite_ai_notes": "Always give concise bullet points.",
        },
    )
    assert patch_suite.status_code == 200, patch_suite.text
    assert len(fake_push.synced) == 2
    assert fake_push.synced[-1]["timezone"] == "America/New_York"
    assert fake_push.synced[-1]["quiet_hours_start"] == "22:30"
    assert fake_push.synced[-1]["quiet_hours_end"] == "07:00"

    prof_after = client.get("/api/dashboard?days=30", headers={"X-Timezone": "Asia/Tokyo"}).json()["profile"]
    assert prof_after["units"] == "metric"
    assert prof_after["effective_timezone"] == "America/New_York"

    # Bootstrap includes suite_prefs
    boot = client.get("/api/bootstrap").json()
    assert boot["suite_prefs"]["units"] == "metric"
    assert boot["suite_prefs"]["timezone_mode"] == "pinned"
    assert boot["suite_prefs"]["timezone"] == "America/New_York"

    # Advisor prompt inherits suite_ai_notes
    th = client.post("/api/advisor/threads", json={"title": "Suite notes check"}).json()
    chat_res = client.post("/api/advisor/stream", json={"thread_id": th["id"], "message": "Check my week"})
    assert chat_res.status_code == 200
    assert "Always give concise bullet points." in runner.turn_calls[-1]["prompt"]

    # 5. GET /internal/context bridge: enforces token & proxy headers, returns active meds only
    client.post(
        "/api/meds",
        json={"name": "Magnesium Glycinate", "kind": "supplement", "dose": "400 mg", "schedule_slot": "bedtime", "notes": "Sleep support"},
    )
    client.post(
        "/api/meds",
        json={"name": "Old Med", "kind": "medication", "dose": "10 mg", "schedule_slot": "morning", "active": False},
    )
    assert client.get("/internal/context", params={"email": "admin@example.com"}).status_code == 403
    assert (
        client.get(
            "/internal/context",
            params={"email": "admin@example.com"},
            headers={"X-Internal-Context-Token": cfg.internal_context_token, "CF-Connecting-IP": "1.2.3.4"},
        ).status_code
        == 403
    )
    ctx_ok = client.get(
        "/internal/context",
        params={"email": "admin@example.com"},
        headers={"X-Internal-Context-Token": cfg.internal_context_token},
    )
    assert ctx_ok.status_code == 200
    ctx_body = ctx_ok.json()
    assert ctx_body["found"] is True
    assert ctx_body["app_key"] == "health"
    meds_out = ctx_body["data"]["med_regimen"]
    assert len(meds_out) == 1
    assert meds_out[0] == {
        "name": "Magnesium Glycinate",
        "kind": "supplement",
        "dose": "400 mg",
        "schedule_slot": "bedtime",
        "notes": "Sleep support",
        "intended_effect": "",
    }

    # Verify daily telemetry metrics & available_metrics metadata exported alongside med_regimen
    from toolbox_core.tz import today_iso_in_tz

    today_s = today_iso_in_tz("America/New_York")
    client.post(
        "/api/vitals",
        json={"vital_type": "sleep", "sleep_hours": 7.4, "sleep_quality": 4, "hrv_ms": 58.0, "local_date": today_s},
    )
    ctx_metrics = client.get(
        "/internal/context",
        params={"email": "admin@example.com", "days": 30},
        headers={"X-Internal-Context-Token": cfg.internal_context_token},
    ).json()
    assert ctx_metrics["found"] is True
    assert any(r["date"] == today_s and r.get("sleep_hours") == 7.4 for r in ctx_metrics["data"]["daily_metrics"])
    sleep_meta = next(m for m in ctx_metrics["data"]["available_metrics"] if m["key"] == "sleep_hours")
    assert sleep_meta["unit"] == "hrs"
    assert sleep_meta["default_lag_days"] == 1
    assert sleep_meta["sample_days"] >= 1
    # Expanded available_fields exposes variables + outcomes + dynamic med taken/time fields (and excludes energy/mood/stress)
    avail_keys = {f["key"] for f in ctx_metrics["data"]["available_fields"]}
    assert {"sleep_hours", "last_caffeine_time_min", "protein_g", "walk_min", "med_magnesium_glycinate_taken", "med_magnesium_glycinate_time_min"}.issubset(avail_keys)
    assert {"energy", "mood", "stress"}.isdisjoint(avail_keys)

    ctx_missing = client.get(
        "/internal/context",
        params={"email": "nobody@example.com"},
        headers={"X-Internal-Context-Token": cfg.internal_context_token},
    )
    assert ctx_missing.status_code == 200
    assert ctx_missing.json()["found"] is False
    assert ctx_missing.json()["data"]["med_regimen"] == []
    assert ctx_missing.json()["data"]["daily_metrics"] == []


def test_health3_update_intervention_field_contract_apply_and_undo(tmp_path: Path) -> None:
    """CORE-5 + HEALTH-3 (fb_8f29176a9f1a2524): update_intervention parity across DB, registry, prompt, apply, and 10s Undo."""
    from app.db import Database
    from app.prompts import build_advisor_prompt
    from app.proposals import UPDATE_INTERVENTION_ALLOWED_FIELDS, build_proposal_registry
    from toolbox_core.testing import assert_proposal_field_contract

    # 1. CORE-5 zero-drift contract check across ProposalRegistry, Database.update_intervention, and build_advisor_prompt
    registry = build_proposal_registry()
    prompt_text = build_advisor_prompt(
        profile={},
        dashboard={"today": "2026-03-15", "kpis": {}, "interventions": [], "correlations": [], "regression_alerts": []},
        user_message="Refine my evening walk experiment.",
    )
    assert_proposal_field_contract(
        registry,
        "update_intervention",
        db_updater=Database.update_intervention,
        executor_fields=UPDATE_INTERVENTION_ALLOWED_FIELDS,
        prompt_text=prompt_text,
        ignored_db_fields=("graduated_at", "archived_at"),
        extra_proposal_fields=("intervention_id", "duration_days"),
    )

    # 2. End-to-end advisor update_intervention apply + 10s compensating Undo covering all editable fields
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    med = client.post(
        "/api/meds",
        json={"name": "Magnesium Glycinate", "kind": "supplement", "dose": "200 mg", "schedule_slot": "bedtime"},
    ).json()

    orig = client.post(
        "/api/interventions",
        json={
            "title": "Magnesium 200 mg trial",
            "rule_text": "Take 200 mg at bedtime",
            "hypothesis": "Initial hypothesis",
            "status": "testing",
            "target_metric": "sleep_hours",
            "target_direction": "higher",
            "outcome_lag_days": 0,
            "start_date": "2026-03-01",
            "duration_days": 14,
            "baseline_days": 14,
            "regimen_id": med["id"],
        },
    ).json()
    iv_id = orig["id"]

    update_reply = (
        "I refined the linked trial target, duration, and rule.\n\n"
        "```health-proposal\n"
        + json.dumps(
            {
                "action": "update_intervention",
                "title": "Refine Magnesium linked trial",
                "summary": "Target awakenings for 21 days at 400 mg bedtime dose",
                "payload": {
                    "intervention_id": iv_id,
                    "title": "Magnesium 400 mg sleep trial",
                    "rule_text": "Take Magnesium Glycinate 400 mg 45 min before bed",
                    "hypothesis": "Cuts middle-of-the-night awakenings",
                    "status": "testing",
                    "target_metric": "awakenings",
                    "target_direction": "lower",
                    "outcome_lag_days": 1,
                    "start_date": "2026-03-05",
                    "duration_days": 21,
                    "baseline_days": 30,
                    "target_biomarker": "HbA1c",
                    "proven_effect_summary": "Preliminary -1.1 awakenings",
                    "outcome_notes": "Refined during week 1 check-in",
                    "unknown_ignored_field": "should_not_break",
                },
            }
        )
        + "\n```"
    )
    app.state.runner = FakeRunner(advisor_text=update_reply)
    th = client.post("/api/advisor/threads", json={"title": "Refine trial"}).json()
    chat_res = client.post("/api/advisor/stream", json={"thread_id": th["id"], "message": "Refine my magnesium trial"})
    assert chat_res.status_code == 200
    detail = client.get(f"/api/advisor/threads/{th['id']}").json()
    assert len(detail["proposals"]) == 1
    prop_id = detail["proposals"][0]["id"]

    ap = client.post("/api/advisor/proposals/apply", json={"proposal_id": prop_id})
    assert ap.status_code == 200, ap.text
    after = next(i for i in client.get("/api/dashboard?days=30").json()["interventions"] if i["id"] == iv_id)
    assert after["title"] == "Magnesium 400 mg sleep trial"
    assert after["rule_text"] == "Take Magnesium Glycinate 400 mg 45 min before bed"
    assert after["hypothesis"] == "Cuts middle-of-the-night awakenings"
    assert after["target_metric"] == "awakenings"
    assert after["target_direction"] == "lower"
    assert after["outcome_lag_days"] == 1
    assert after["start_date"] == "2026-03-05"
    assert after["planned_end_date"] == "2026-03-26"
    assert after["baseline_days"] == 30
    assert after["target_biomarker"] == "HbA1c"
    assert after["proven_effect_summary"] == "Preliminary -1.1 awakenings"
    assert after["outcome_notes"] == "Refined during week 1 check-in"

    # 10s compensating Undo restores every single field cleanly!
    un = client.post("/api/advisor/proposals/undo", json={"proposal_id": prop_id})
    assert un.status_code == 200, un.text
    reverted = next(i for i in client.get("/api/dashboard?days=30").json()["interventions"] if i["id"] == iv_id)
    for k in (
        "title",
        "rule_text",
        "hypothesis",
        "status",
        "target_metric",
        "target_direction",
        "outcome_lag_days",
        "start_date",
        "planned_end_date",
        "baseline_days",
        "target_biomarker",
        "proven_effect_summary",
        "outcome_notes",
    ):
        assert reverted[k] == orig[k], f"Field {k!r} did not revert on undo: {reverted[k]!r} != {orig[k]!r}"


def test_polish_health3_update_med_regimen_field_contract_apply_undo_and_bridge(tmp_path: Path) -> None:
    """CORE-5 + POLISH-HEALTH-3: update_med_regimen parity across DB, registry, prompt, dated dose history, 10s Undo, and /internal/context."""
    from dataclasses import replace

    from app.db import Database
    from app.prompts import build_advisor_prompt
    from app.proposals import UPDATE_MED_REGIMEN_ALLOWED_FIELDS, build_proposal_registry
    from toolbox_core.testing import assert_proposal_field_contract

    # 1. CORE-5 zero-drift contract check across ProposalRegistry, Database.update_med, and build_advisor_prompt
    registry = build_proposal_registry()
    prompt_text = build_advisor_prompt(
        profile={},
        dashboard={"today": "2026-03-18", "kpis": {}, "interventions": [], "correlations": [], "regression_alerts": []},
        user_message="Update my Magnesium Glycinate dose to 400 mg starting March 10.",
    )
    assert_proposal_field_contract(
        registry,
        "update_med_regimen",
        db_updater=Database.update_med,
        executor_fields=UPDATE_MED_REGIMEN_ALLOWED_FIELDS,
        prompt_text=prompt_text,
        extra_proposal_fields=("med_id", "effective_on"),
    )

    # 2. End-to-end dated titration + metadata update + 10s Undo + /internal/context backward compatibility
    cfg = replace(make_settings(tmp_path), internal_context_token="bridge-tok-polish3")
    app = create_health_app(cfg, runner=FakeRunner())
    client = TestClient(app)
    _login(client, "admin@example.com")

    orig = client.post(
        "/api/meds",
        json={
            "name": "Magnesium Glycinate",
            "kind": "supplement",
            "dose": "200 mg",
            "schedule_slot": "bedtime",
            "started_on": "2026-02-01",
            "intended_effect": "Fewer night wakeups",
            "change_note": "Initial 200 mg",
            "notes": "30 min before bed",
        },
    ).json()
    med_id = orig["id"]
    assert len(orig["dose_history"]) == 1

    titrate_reply = (
        "Here is a 1-click update to record your 400 mg titration step.\n\n"
        "```health-proposal\n"
        + json.dumps(
            {
                "action": "update_med_regimen",
                "title": "Step Magnesium Glycinate to 400 mg",
                "summary": "Record 400 mg bedtime titration effective 2026-03-10.",
                "payload": {
                    "med_id": med_id,
                    "name": "Magnesium Glycinate (Chelated)",
                    "kind": "supplement",
                    "dose": "400 mg",
                    "effective_on": "2026-03-10",
                    "schedule_slot": "evening",
                    "intended_effect": "Cut 3 AM awakenings and deepen sleep",
                    "change_note": "Stepped up after 5 weeks of good tolerance",
                    "notes": "Take with dinner or 60 min before bed",
                    "unknown_ignored": "ignored",
                },
            }
        )
        + "\n```"
    )
    app.state.runner = FakeRunner(advisor_text=titrate_reply)
    th = client.post("/api/advisor/threads", json={"title": "Magnesium titration"}).json()
    chat_res = client.post("/api/advisor/stream", json={"thread_id": th["id"], "message": "Log my Mg increase to 400 mg"})
    assert chat_res.status_code == 200
    detail = client.get(f"/api/advisor/threads/{th['id']}").json()
    assert len(detail["proposals"]) == 1
    prop_id = detail["proposals"][0]["id"]

    ap = client.post("/api/advisor/proposals/apply", json={"proposal_id": prop_id})
    assert ap.status_code == 200, ap.text
    assert ap.json()["undoable"] is True

    meds_after = client.get("/api/meds").json()["meds"]
    after = next(m for m in meds_after if m["id"] == med_id)
    assert after["name"] == "Magnesium Glycinate (Chelated)"
    assert after["dose"] == "400 mg"
    assert after["schedule_slot"] == "evening"
    assert after["intended_effect"] == "Cut 3 AM awakenings and deepen sleep"
    assert after["change_note"] == "Stepped up after 5 weeks of good tolerance"
    assert after["notes"] == "Take with dinner or 60 min before bed"
    assert [(s["effective_on"], s["dose"]) for s in after["dose_history"]] == [
        ("2026-02-01", "200 mg"),
        ("2026-03-10", "400 mg"),
    ]

    # Verify GET /internal/context bridge reflects updated active regimen with 100% backward-compatible schema
    ctx_after = client.get(
        "/internal/context",
        params={"email": "admin@example.com"},
        headers={"X-Internal-Context-Token": cfg.internal_context_token},
    )
    assert ctx_after.status_code == 200
    assert ctx_after.json()["data"]["med_regimen"] == [
        {
            "name": "Magnesium Glycinate (Chelated)",
            "kind": "supplement",
            "dose": "400 mg",
            "schedule_slot": "evening",
            "notes": "Take with dinner or 60 min before bed",
            "intended_effect": "Cut 3 AM awakenings and deepen sleep",
        }
    ]

    # 10s compensating Undo restores EVERY field AND removes the appended med_dose_history step!
    un = client.post("/api/advisor/proposals/undo", json={"proposal_id": prop_id})
    assert un.status_code == 200, un.text
    meds_reverted = client.get("/api/meds").json()["meds"]
    reverted = next(m for m in meds_reverted if m["id"] == med_id)
    for k in (
        "name",
        "kind",
        "dose",
        "schedule_slot",
        "schedule_day",
        "active",
        "started_on",
        "ended_on",
        "intended_effect",
        "change_note",
        "notes",
    ):
        assert reverted[k] == orig[k], f"Field {k!r} did not revert on undo: {reverted[k]!r} != {orig[k]!r}"
    assert [(s["effective_on"], s["dose"]) for s in reverted["dose_history"]] == [("2026-02-01", "200 mg")]

    # 3. Stop regimen via update_med_regimen (auto-sets ended_on from effective_on) + bridge exclusion + Undo restores active
    stop_reply = (
        "Marking Magnesium Glycinate stopped.\n\n"
        "```health-proposal\n"
        + json.dumps(
            {
                "action": "update_med_regimen",
                "title": "Stop Magnesium Glycinate",
                "summary": "Pause supplement after completing 30-day trial.",
                "payload": {
                    "med_id": med_id,
                    "active": False,
                    "effective_on": "2026-03-18",
                    "change_note": "Trial completed",
                },
            }
        )
        + "\n```"
    )
    app.state.runner = FakeRunner(advisor_text=stop_reply)
    chat_stop = client.post("/api/advisor/stream", json={"thread_id": th["id"], "message": "Stop Magnesium Glycinate"})
    assert chat_stop.status_code == 200
    detail2 = client.get(f"/api/advisor/threads/{th['id']}").json()
    stop_prop = next(p for p in detail2["proposals"] if p["title"] == "Stop Magnesium Glycinate")

    ap_stop = client.post("/api/advisor/proposals/apply", json={"proposal_id": stop_prop["id"]})
    assert ap_stop.status_code == 200, ap_stop.text
    stopped = next(m for m in client.get("/api/meds").json()["meds"] if m["id"] == med_id)
    assert stopped["active"] is False
    assert stopped["ended_on"] == "2026-03-18"
    assert stopped["change_note"] == "Trial completed"

    # Stopped med excluded from active /internal/context feed
    ctx_stopped = client.get(
        "/internal/context",
        params={"email": "admin@example.com"},
        headers={"X-Internal-Context-Token": cfg.internal_context_token},
    )
    assert ctx_stopped.status_code == 200
    assert ctx_stopped.json()["data"]["med_regimen"] == []

    # Undo restores active=True, ended_on="", and /internal/context entry
    un_stop = client.post("/api/advisor/proposals/undo", json={"proposal_id": stop_prop["id"]})
    assert un_stop.status_code == 200, un_stop.text
    restored_active = next(m for m in client.get("/api/meds").json()["meds"] if m["id"] == med_id)
    assert restored_active["active"] is True
    assert restored_active["ended_on"] == ""
    ctx_restored = client.get(
        "/internal/context",
        params={"email": "admin@example.com"},
        headers={"X-Internal-Context-Token": cfg.internal_context_token},
    )
    assert len(ctx_restored.json()["data"]["med_regimen"]) == 1
    assert ctx_restored.json()["data"]["med_regimen"][0]["dose"] == "200 mg"

    # 4. Missing med_id returns clean 404/error
    bad_apply = client.post(
        "/api/advisor/proposals/apply",
        json={
            "action": "update_med_regimen",
            "title": "Update missing med",
            "payload": {"med_id": "med_does_not_exist", "dose": "10 mg"},
        },
    )
    assert bad_apply.status_code == 404


def test_infra_firewall_errors_redacted_from_weekly_review_advisor_and_omni(
    tmp_path: Path, caplog
) -> None:
    """4.20: Raw sandbox/firewall commands are logged server-side and never exposed to end users."""
    import logging

    raw_infra_msg = (
        "Restricted sandbox network 'toolbox-restricted' is not active. "
        "Run: sudo ./host/setup-firewall.sh (or set TOOLBOX_SANDBOX_EGRESS=open temporarily)."
    )

    class FailingInfraRunner(FakeRunner):
        async def run_turn(self, **kwargs: Any):
            if False:
                yield {}
            raise RuntimeError(raw_infra_msg)

        async def run_omni_parse(self, **kwargs: Any) -> dict[str, Any]:
            return {
                "ok": False,
                "error": raw_infra_msg,
                "usage": {},
                "model": "gemini-helium-low",
                "auth_mode": "subscription",
            }

    app = create_health_app(make_settings(tmp_path), runner=FailingInfraRunner())
    client = TestClient(app)
    _login(client)

    with caplog.at_level(logging.WARNING):
        # 1. Weekly Health Review SSE yields calm error without sudo/setup-firewall
        rev_resp = client.post("/api/weekly-reviews/generate")
        assert rev_resp.status_code == 200
        assert "setup-firewall" not in rev_resp.text
        assert "sudo" not in rev_resp.text
        assert "TOOLBOX_SANDBOX_EGRESS" not in rev_resp.text
        assert "AI review is unavailable right now" in rev_resp.text

        # 2. Advisor SSE yields calm error without sudo/setup-firewall
        th = client.post("/api/advisor/threads", json={"title": "Infra test"}).json()
        adv_resp = client.post(
            "/api/advisor/stream",
            json={"thread_id": th["id"], "message": "Check my trends"},
        )
        assert adv_resp.status_code == 200
        assert "setup-firewall" not in adv_resp.text
        assert "sudo" not in adv_resp.text
        assert "AI Advisor is unavailable right now" in adv_resp.text

        # 3. Quick Omni-Log text fallback & file-only 502 omit raw firewall error
        omni_text = client.post("/api/omni-log", data={"text": "Chicken bowl for lunch"})
        assert omni_text.status_code == 200
        reason = omni_text.json()["ai_fallback_reason"]
        assert "setup-firewall" not in reason
        assert "sudo" not in reason
        assert "unavailable" in reason.lower()

        omni_file = client.post(
            "/api/omni-log",
            data={"text": "", "allow_raw_image": "true"},
            files={"file": ("meal.png", b"\x89PNG\r\n\x1a\nfake", "image/png")},
        )
        assert omni_file.status_code == 502
        detail = omni_file.json()["detail"]
        assert "setup-firewall" not in detail
        assert "sudo" not in detail
        assert "unavailable" in detail.lower()

    # Raw diagnostic was logged server-side for host debugging
    assert any("setup-firewall.sh" in rec.message for rec in caplog.records)
