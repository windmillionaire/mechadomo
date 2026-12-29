from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.main import create_focus_app
from tests.conftest import FakeCoachRunner, login_as, make_settings


def test_coach_sse_and_proposal_apply(tmp_path: Path) -> None:
    reply = (
        "Your med days show stronger focus but more flat afternoons.\n\n"
        "```focus-proposal\n"
        + json.dumps(
            {
                "action_type": "start_experiment",
                "title": "Any protein in the morning",
                "summary": "Test morning protein for 7 days to see if afternoons feel smoother.",
                "payload": {
                    "catalog_key": "protein_first",
                    "title": "Any protein in the morning",
                    "lift": "micro",
                    "goal": "meds",
                    "target_days": 7,
                },
            }
        )
        + "\n```"
    )
    fake_runner = FakeCoachRunner(reply)
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg, coach_runner=fake_runner)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    th = client.post("/api/advisor/threads", json={"title": "Weekly check"}).json()["thread"]
    resp = client.post(
        f"/api/advisor/threads/{th['id']}/chat",
        json={"message": "What stands out?", "today": "2026-12-24"},
    )
    assert resp.status_code == 200
    events = [
        json.loads(line[5:].strip())
        for line in resp.text.splitlines()
        if line.startswith("data:")
    ]
    done_ev = next(e for e in events if e["type"] == "done")
    assert fake_runner.calls[0]["workspace_exists"] is True
    assert len(done_ev["proposals"]) == 1
    prop_id = done_ev["proposals"][0]["id"]

    applied = client.post(f"/api/advisor/proposals/{prop_id}/apply").json()
    assert applied["ok"] is True
    assert applied["proposal"]["status"] == "applied"
    assert applied["result"]["experiment"]["catalog_key"] == "protein_first"


def test_custom_tags_suggestions_medications_and_agent_proposals(tmp_path: Path) -> None:
    reply = (
        "I noticed 'energy drink' keeps showing up before crashes.\n\n"
        "```focus-proposal\n"
        + json.dumps(
            {
                "action_type": "add_context_tag",
                "title": "Add tag: Energy drink",
                "summary": "Track energy drinks with one tap.",
                "payload": {"label": "Energy drink", "category": "context"},
            }
        )
        + "\n```\n\n```focus-proposal\n"
        + json.dumps(
            {
                "action_type": "add_catalog_idea",
                "title": "Add to Lab: Post-lunch 10-min walk",
                "summary": "Save to Lab deck for next week.",
                "payload": {
                    "title": "Post-lunch 10-min walk",
                    "rule_text": "Walk outside 10 min after lunch.",
                    "why_it_helps": "Tests whether light movement eases the afternoon slump.",
                    "goal": "mood",
                    "effort": "medium",
                    "target_days": 7,
                },
            }
        )
        + "\n```"
    )
    fake_runner = FakeCoachRunner(reply)
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg, coach_runner=fake_runner)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    # 1. Medications CRUD + med-tagged entries -> by_medication analytics
    m1 = client.post(
        "/api/medications",
        json={"name": "Vyvanse", "dose": "30mg", "med_type": "stimulant"},
    ).json()["medication"]
    m2 = client.post(
        "/api/medications",
        json={"name": "Adderall IR", "dose": "5mg", "med_type": "stimulant"},
    ).json()["medication"]
    assert client.patch(f"/api/medications/{m2['id']}", json={"active": False}).json()["medication"]["active"] == 0

    for d, note in (
        ("2026-12-22", "had energy drink before class"),
        ("2026-12-23", "another energy drink in afternoon"),
        ("2026-12-24", "energy drink made me jittery"),
    ):
        r = client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "time_label": "10:00",
                "focus": 3,
                "mood": 2,
                "med_event": "took_med",
                "med_id": m1["id"],
                "activity": "library",
                "note": note,
            },
        )
        assert r.status_code == 200
        assert r.json()["pulse"]["med_name"] == "Vyvanse 30mg"

    # 2. Tag suggestions surface recurring activity ("library") & note phrase ("energy drink")
    tags_res = client.get("/api/tags").json()
    sug_slugs = {s["slug"] for s in tags_res["suggestions"]}
    assert "library" in sug_slugs
    assert "energy_drink" in sug_slugs

    # User adds "Library", hides default "stuck", restores defaults
    assert client.post("/api/tags", json={"label": "Library"}).status_code == 200
    assert client.delete("/api/tags/stuck").status_code == 200
    tags_mid = client.get("/api/tags").json()
    assert tags_mid["has_hidden_defaults"] is True
    assert all(t["slug"] != "stuck" for t in tags_mid["tags"])
    assert any(t["slug"] == "library" for t in tags_mid["tags"])
    assert "library" not in {s["slug"] for s in tags_mid["suggestions"]}
    assert client.post("/api/tags/restore").status_code == 200
    assert any(t["slug"] == "stuck" for t in client.get("/api/tags").json()["tags"])

    # 3. Dashboard includes per-medication breakdown
    dash = client.get("/api/dashboard?today=2026-12-24").json()
    by_med = dash["analytics"]["med_comparison"]["by_medication"]
    assert len(by_med) == 1
    assert by_med[0]["med_name"] == "Vyvanse 30mg"
    assert by_med[0]["days"] == 3

    # 4. Advisor proposes add_context_tag + add_catalog_idea -> apply both
    th = client.post("/api/advisor/threads", json={"title": "Knobs"}).json()["thread"]
    resp = client.post(
        f"/api/advisor/threads/{th['id']}/chat",
        json={"message": "What tags or ideas should I add?", "today": "2026-12-24"},
    )
    assert resp.status_code == 200
    events = [json.loads(line[5:].strip()) for line in resp.text.splitlines() if line.startswith("data:")]
    done_ev = next(e for e in events if e["type"] == "done")
    props = done_ev["proposals"]
    assert len(props) == 2

    for pr in props:
        res = client.post(f"/api/advisor/proposals/{pr['id']}/apply")
        assert res.status_code == 200
        assert res.json()["proposal"]["status"] == "applied"

    assert any(t["slug"] == "energy_drink" for t in client.get("/api/tags").json()["tags"])
    deal = client.get("/api/catalog/deal?goal=all&effort=low_medium&count=3").json()
    assert any(i["title"] == "Post-lunch 10-min walk" and i["source"] == "advisor" for i in deal["items"])

    # 5. User can also save a custom idea straight to Lab deck and delete it
    idea = client.post(
        "/api/catalog/ideas",
        json={"title": "Earplugs during reading", "rule_text": "Wear foam earplugs for 20 min.", "effort": "low"},
    ).json()["idea"]
    all_cat = client.get("/api/catalog/all").json()["items"]
    assert any(i.get("id") == idea["id"] for i in all_cat)
    assert client.delete(f"/api/catalog/ideas/{idea['id']}").status_code == 200


def test_streaming_proposal_sanitizer_zero_leak_and_sse(tmp_path: Path) -> None:
    from app.prompts import StreamingProposalSanitizer

    full_reply = (
        "Here is a quick python check:\n"
        "```python\n"
        "print(42)\n"
        "```\n\n"
        "Based on your logs, try morning protein.\n\n"
        "```focus-proposal\n"
        + json.dumps(
            {
                "action_type": "add_context_tag",
                "title": "Add tag: Matcha",
                "summary": "Track matcha separately from coffee.",
                "payload": {"label": "Matcha", "category": "context"},
            }
        )
        + "\n```\n"
    )

    # 1. Cumulative snapshot mode (character-by-character): zero backtick/JSON leak
    snap_san = StreamingProposalSanitizer("focus-proposal")
    seen_events: list[dict[str, Any]] = []
    for i in range(1, len(full_reply) + 1):
        safe, ev = snap_san.feed_snapshot(full_reply[:i])
        assert "focus-proposal" not in safe.lower()
        assert '"action_type"' not in safe
        assert '"payload"' not in safe
        if ev:
            seen_events.append(ev)
    assert "print(42)" in safe
    assert "Based on your logs, try morning protein." in safe
    assert any(ev.get("building") and "Add tag: Matcha" in (ev.get("titles") or []) for ev in seen_events)

    # 2. Incremental chunk mode (character-by-character)
    inc_san = StreamingProposalSanitizer("focus-proposal")
    emitted = ""
    for ch in full_reply:
        delta, _ = inc_san.feed_chunk(ch)
        emitted += delta
        assert "focus-proposal" not in emitted.lower()
        assert '"action_type"' not in emitted
    emitted += inc_san.flush_chunk()
    assert "print(42)" in emitted
    assert "Based on your logs, try morning protein." in emitted
    assert "focus-proposal" not in emitted.lower()

    # 2b. Non-proposal fence sharing >=6-char prefix (e.g. ```focus-notes) resets building -> False
    fp_san = StreamingProposalSanitizer("focus-proposal")
    _, ev_on = fp_san.feed_snapshot("Note:\n```focus-")
    assert ev_on is not None and ev_on["building"] is True
    safe_after, ev_off = fp_san.feed_snapshot("Note:\n```focus-notes\nhello\n```")
    assert ev_off is not None and ev_off["building"] is False
    assert "```focus-notes" in safe_after

    # 3. End-to-end SSE stream with multi-step snapshots never leaks JSON on wire
    class MultiSnapshotRunner(FakeCoachRunner):
        async def run_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
            for cut in (30, 80, len(self.reply_text) - 50, len(self.reply_text)):
                yield {"type": "delta", "content": self.reply_text[:cut]}
            yield {
                "type": "done",
                "content": self.reply_text,
                "conversation_id": "conv_zero_leak",
                "usage": {"input_tokens": 50, "output_tokens": 50, "cached_tokens": 0},
                "steps": [],
                "model": "fake-model",
                "auth_mode": "subscription",
                "duration_seconds": 0.5,
            }

    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg, coach_runner=MultiSnapshotRunner(full_reply))
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    th = client.post("/api/advisor/threads", json={"title": "Zero leak"}).json()["thread"]
    resp = client.post(
        f"/api/advisor/threads/{th['id']}/chat",
        json={"message": "Check my logs", "today": "2026-12-24"},
    )
    assert resp.status_code == 200
    events = [json.loads(line[5:].strip()) for line in resp.text.splitlines() if line.startswith("data:")]
    deltas = [e["content"] for e in events if e["type"] == "delta"]
    assert deltas
    for d in deltas:
        assert "focus-proposal" not in d.lower()
        assert '"action_type"' not in d
    assert any(e["type"] == "proposal_building" for e in events)
    done_ev = next(e for e in events if e["type"] == "done")
    assert len(done_ev["proposals"]) == 1
    assert done_ev["proposals"][0]["title"] == "Add tag: Matcha"
    assert "focus-proposal" not in done_ev["message"]["content"].lower()


def test_advisor_cancel_emits_clean_cancelled_event(tmp_path: Path) -> None:
    class CancelledRunner(FakeCoachRunner):
        async def run_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
            yield {"type": "delta", "content": "Starting analysis..."}
            yield {"type": "cancelled", "content": "Starting analysis...", "duration_seconds": 1.2}

    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg, coach_runner=CancelledRunner(""))
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    th = client.post("/api/advisor/threads", json={"title": "Cancel test"}).json()["thread"]
    resp = client.post(
        f"/api/advisor/threads/{th['id']}/chat",
        json={"message": "Analyze", "today": "2026-12-24"},
    )
    assert resp.status_code == 200
    events = [json.loads(line[5:].strip()) for line in resp.text.splitlines() if line.startswith("data:")]
    assert any(e["type"] == "cancelled" for e in events)
    assert all("137" not in json.dumps(e) for e in events)


def test_tag_rename_and_advisor_facets_and_manage_tags_proposals(tmp_path: Path) -> None:
    reply = (
        "Got it — I can swap the Focus bar labels and tidy up your tags.\n\n"
        "```focus-proposal\n"
        + json.dumps(
            {
                "action_type": "update_facets",
                "title": "Customize Focus bar",
                "summary": "Rename Focus buttons to Foggy / Fine / Sharp.",
                "payload": {
                    "continuity": "mapped",
                    "facets": {
                        "focus": {
                            "label": "Brain",
                            "options": {"1": "Foggy", "2": "Fine", "3": "Sharp"},
                            "enabled": True,
                        }
                    },
                },
            }
        )
        + "\n```\n\n```focus-proposal\n"
        + json.dumps(
            {
                "action_type": "manage_tags",
                "title": "Tidy tags",
                "summary": "Add Gaming, rename Moved to Workout, hide Stuck.",
                "payload": {
                    "add": [{"label": "Gaming", "category": "context"}],
                    "rename": [{"from_slug": "moved", "to_label": "Workout"}],
                    "remove": ["stuck"],
                },
            }
        )
        + "\n```"
    )
    fake_runner = FakeCoachRunner(reply)
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg, coach_runner=fake_runner)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    # 1. Create a typo tag, log a pulse with it, then rename via PATCH /api/tags/{slug}
    assert client.post("/api/tags", json={"label": "Excercised", "category": "context"}).status_code == 200
    p = client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-24",
            "time_label": "09:30",
            "focus": 3,
            "tags": ["excercised", "moved"],
        },
    ).json()["pulse"]

    ren = client.patch("/api/tags/excercised", json={"label": "Exercised"})
    assert ren.status_code == 200
    assert ren.json()["tag"]["slug"] == "exercised"

    pulses = client.get("/api/pulses?date=2026-12-24").json()["pulses"]
    assert pulses[0]["id"] == p["id"]
    assert "exercised" in pulses[0]["tags"]
    assert "excercised" not in pulses[0]["tags"]

    # 2. Run Advisor chat & inspect prompt + proposals + zero-leak SSE
    th = client.post("/api/advisor/threads", json={"title": "Custom setup"}).json()["thread"]
    resp = client.post(
        f"/api/advisor/threads/{th['id']}/chat",
        json={"message": "Can we rename Focus to Brain and fix my tags?", "today": "2026-12-24"},
    )
    assert resp.status_code == 200
    events = [json.loads(line[5:].strip()) for line in resp.text.splitlines() if line.startswith("data:")]
    deltas = "".join(e.get("content", "") for e in events if e["type"] == "delta")
    assert "focus-proposal" not in deltas

    done_ev = next(e for e in events if e["type"] == "done")
    assert "focus-proposal" not in (done_ev.get("message", {}).get("content", ""))
    props = done_ev["proposals"]
    assert len(props) == 2
    assert {pr["action_type"] for pr in props} == {"update_facets", "manage_tags"}

    # Check Turn 1 prompt tone, brevity, habits, no-internal-filename, and facet summary
    prompt_1 = fake_runner.calls[0]["prompt"]
    assert "teacher or therapist" in prompt_1
    assert "2–5 short sentences" in prompt_1
    assert "Never mention internal filenames" in prompt_1
    assert '"Habits"' in prompt_1
    assert "update_facets" in prompt_1
    assert "manage_tags" in prompt_1
    assert "Current button bars (1-3):" in prompt_1

    # Apply both proposals
    for pr in props:
        res = client.post(f"/api/advisor/proposals/{pr['id']}/apply")
        assert res.status_code == 200
        assert res.json()["proposal"]["status"] == "applied"

    # Verify update_facets took effect
    fc = client.get("/api/facets").json()["facet_config"]
    assert fc["facets"]["focus"]["label"] == "Brain"
    assert fc["facets"]["focus"]["options"] == {"1": "Foggy", "2": "Fine", "3": "Sharp"}

    # Verify manage_tags added Gaming, renamed Moved -> Workout (migrating pulse!), hid Stuck
    tags_after = {t["slug"]: t for t in client.get("/api/tags").json()["tags"]}
    assert "gaming" in tags_after
    assert "workout" in tags_after
    assert "moved" not in tags_after
    assert "stuck" not in tags_after

    pulses_after = client.get("/api/pulses?date=2026-12-24").json()["pulses"]
    assert "workout" in pulses_after[0]["tags"]
    assert "moved" not in pulses_after[0]["tags"]

    # Check Turn 2 follow-up prompt includes brevity reminder
    resp2 = client.post(
        f"/api/advisor/threads/{th['id']}/chat",
        json={"message": "Thanks!", "today": "2026-12-24"},
    )
    assert resp2.status_code == 200
    prompt_2 = fake_runner.calls[1]["prompt"]
    assert "2–5 short sentences" in prompt_2
    assert "1–2 short questions" in prompt_2


def test_custom_prompt_override_active_tab_and_sandbox_isolation(tmp_path: Path, monkeypatch) -> None:
    from app.agent_runner import DockerCoachRunner
    from toolbox_core.overrides import clear_override_caches

    clear_override_caches()
    cfg = make_settings(tmp_path)
    (cfg.data_dir / "custom_prompt.md").write_text(
        "Prefer low-friction evening wind-down experiments.",
        encoding="utf-8",
    )
    fake_runner = FakeCoachRunner("Noted — let's keep it simple.")
    app = create_focus_app(cfg, coach_runner=fake_runner)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    th = client.post("/api/advisor/threads", json={"title": "Custom"}).json()["thread"]
    resp = client.post(
        f"/api/advisor/threads/{th['id']}/chat",
        json={"message": "Any ideas?", "today": "2026-12-24", "active_tab": "patterns"},
    )
    assert resp.status_code == 200
    assert "Prefer low-friction evening wind-down experiments." in fake_runner.calls[0]["prompt"]
    assert fake_runner.calls[0]["active_tab"] == "patterns"

    # DockerCoachRunner isolates admin OAuth dir & honors TOOLBOX_SANDBOX_* overrides
    (cfg.admin_gemini_dir / "antigravity-cli").mkdir(parents=True, exist_ok=True)
    (cfg.admin_gemini_dir / "antigravity-cli" / "antigravity-oauth-token-unified").write_text(
        "tok", encoding="utf-8"
    )
    (cfg.admin_gemini_dir / "antigravity-cli" / "conversation_summaries.db").write_text(
        "sqlite-lock-risk", encoding="utf-8"
    )
    monkeypatch.setenv("TOOLBOX_SANDBOX_PIDS_LIMIT", "384")
    runner = DockerCoachRunner(cfg)
    ws = tmp_path / "ws"
    cmd, env_file, auth_mode = runner._build_docker_cmd(
        container_name="app-run-focus-t1",
        user_id="u1",
        user_role="admin",
        workspace_dir=ws,
        prompt="hello",
        model="gemini-4-neon-medium",
        effort="high",
    )
    assert env_file is None
    assert auth_mode == "subscription"
    assert "wake-hub.keep-awake=true" in cmd
    assert "--pids-limit=384" in cmd
    isolated = cfg.users_dir / "u1" / "gemini-state" / "admin-oauth"
    assert f"{isolated}:/home/student/.gemini" in cmd
    assert (isolated / "antigravity-cli" / "antigravity-oauth-token-unified").is_file()
    assert not (isolated / "antigravity-cli" / "conversation_summaries.db").exists()


def test_manage_tags_merge_folds_duplicates_and_retags_history(tmp_path: Path) -> None:
    reply = (
        "Combined those for you.\n\n```focus-proposal\n"
        + json.dumps(
            {
                "action_type": "manage_tags",
                "title": "Merge exercise tags",
                "summary": "Fold Moved + typo into Exercised.",
                "payload": {
                    "merge": [{"from_slugs": ["moved", "excercised"], "into_slug": "exercise", "into_label": "Exercised"}],
                },
            }
        )
        + "\n```"
    )
    fake_runner = FakeCoachRunner(reply)
    cfg = make_settings(tmp_path)
    client = TestClient(create_focus_app(cfg, coach_runner=fake_runner))
    login_as(client, cfg, "admin@example.com")

    for lbl in ("Excercised", "Exercise"):
        assert client.post("/api/tags", json={"label": lbl, "category": "context"}).status_code == 200
    client.post(
        "/api/pulses",
        json={"local_date": "2026-12-24", "time_label": "09:30", "focus": 3, "tags": ["excercised", "moved"]},
    )
    client.post(
        "/api/pulses",
        json={"local_date": "2026-12-24", "time_label": "15:00", "focus": 2, "tags": ["exercise"]},
    )

    th = client.post("/api/advisor/threads", json={"title": "Tags"}).json()["thread"]
    resp = client.post(f"/api/advisor/threads/{th['id']}/chat", json={"message": "merge them", "today": "2026-12-24"})
    events = [json.loads(line[5:].strip()) for line in resp.text.splitlines() if line.startswith("data:")]
    prop = next(e for e in events if e["type"] == "done")["proposals"][0]
    assert "merge" in fake_runner.calls[0]["prompt"]

    res = client.post(f"/api/advisor/proposals/{prop['id']}/apply")
    assert res.status_code == 200, res.text
    merged = res.json()["result"]["merged"]
    assert merged[0]["into"]["slug"] == "exercised"
    assert sorted(merged[0]["from_slugs"]) == ["excercised", "moved"]

    slugs = {t["slug"] for t in client.get("/api/tags").json()["tags"]}
    assert "exercised" in slugs
    assert not slugs & {"moved", "excercised", "exercise"}

    for pulse in client.get("/api/pulses?date=2026-12-24").json()["pulses"]:
        assert pulse["tags"] == ["exercised"]


def test_proposal_canonical_apply_batch_dismiss_and_10s_compensating_undo(tmp_path: Path) -> None:
    import time

    reply = (
        "Here are four adjustments you can test.\n\n"
        + "```focus-proposal\n"
        + json.dumps(
            {
                "title": "Start morning walk",
                "action": "start_experiment",
                "summary": "7-day morning walk experiment.",
                "payload": {
                    "title": "Morning walk",
                    "rule_text": "Walk 10 minutes before desk work.",
                    "goal": "focus",
                    "effort": "low",
                    "target_days": 7,
                },
            }
        )
        + "\n```\n\n```focus-proposal\n"
        + json.dumps(
            {
                "title": "Merge exercise tags",
                "action": "manage_tags",
                "summary": "Fold Moved + typo into Exercised.",
                "payload": {
                    "merge": [{"from_slugs": ["moved", "excercised"], "into_slug": "exercise", "into_label": "Exercised"}],
                },
            }
        )
        + "\n```\n\n```focus-proposal\n"
        + json.dumps(
            {
                "title": "Rename Focus bar",
                "action": "update_facets",
                "summary": "Use Foggy / Meh / Sharp.",
                "payload": {
                    "facets": {"focus": {"label": "Clarity", "options": {"1": "Foggy", "2": "Meh", "3": "Sharp"}}},
                    "continuity": "mapped",
                },
            }
        )
        + "\n```\n\n```focus-proposal\n"
        + json.dumps(
            {
                "title": "Save evening tea idea",
                "action": "add_catalog_idea",
                "summary": "Save herbal tea wind-down idea for later.",
                "payload": {
                    "title": "Herbal tea wind-down",
                    "rule_text": "Make tea at 9pm.",
                    "goal": "sleep",
                    "effort": "low",
                },
            }
        )
        + "\n```"
    )
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg, coach_runner=FakeCoachRunner(reply), proposal_undo_window_seconds=10.0)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    # Seed typo tag + pulse to verify manage_tags undo restores pulse history too
    client.post("/api/tags", json={"label": "Excercised", "category": "context"})
    p = client.post(
        "/api/pulses",
        json={"local_date": "2026-12-24", "time_label": "09:00", "focus": 3, "tags": ["excercised"]},
    ).json()["pulse"]

    th = client.post("/api/advisor/threads", json={"title": "Undo test"}).json()["thread"]
    resp = client.post(
        f"/api/advisor/threads/{th['id']}/chat",
        json={"message": "Help tune my setup", "today": "2026-12-24"},
    )
    assert resp.status_code == 200
    events = [json.loads(line[5:].strip()) for line in resp.text.splitlines() if line.startswith("data:")]
    done_ev = next(e for e in events if e["type"] == "done")
    props = done_ev["proposals"]
    assert len(props) == 4
    by_action = {pr["action"]: pr for pr in props}

    # 1. Batch-apply start_experiment + manage_tags + update_facets
    batch = client.post(
        "/api/advisor/proposals/batch-apply",
        json={
            "proposal_ids": [
                by_action["start_experiment"]["id"],
                by_action["manage_tags"]["id"],
                by_action["update_facets"]["id"],
            ]
        },
    )
    assert batch.status_code == 200
    bjson = batch.json()
    assert bjson["applied_count"] == 3
    assert bjson["failed_count"] == 0

    assert any(e["title"] == "Morning walk" for e in client.get("/api/experiments").json()["experiments"])
    assert client.get("/api/facets").json()["facet_config"]["facets"]["focus"]["label"] == "Clarity"
    pulses_after_merge = client.get("/api/pulses?date=2026-12-24").json()["pulses"]
    assert "exercised" in pulses_after_merge[0]["tags"]

    # 2. Compensating Undo on all 3 restores experiments, facets, AND pre-merge pulse tags!
    for act_name in ("start_experiment", "manage_tags", "update_facets"):
        u = client.post(f"/api/advisor/proposals/{by_action[act_name]['id']}/undo")
        assert u.status_code == 200, u.text
        assert u.json()["proposal"]["status"] == "undone"

    assert not any(e["title"] == "Morning walk" for e in client.get("/api/experiments").json()["experiments"])
    assert client.get("/api/facets").json()["facet_config"]["facets"]["focus"]["label"] == "Focus"
    pulses_after_undo = client.get("/api/pulses?date=2026-12-24").json()["pulses"]
    assert pulses_after_undo[0]["id"] == p["id"]
    assert "excercised" in pulses_after_undo[0]["tags"]
    assert "exercised" not in pulses_after_undo[0]["tags"]

    # 3. Dismiss remaining proposal via canonical /api/advisor/proposals/dismiss
    dis = client.post(
        "/api/advisor/proposals/dismiss",
        json={"proposal_id": by_action["add_catalog_idea"]["id"]},
    )
    assert dis.status_code == 200
    assert dis.json()["count"] == 1
    assert dis.json()["dismissed"][0]["status"] == "dismissed"

    # 4. Apply add_catalog_idea + graduate_experiment and verify Undo expiry returns HTTP 409
    short_cfg = make_settings(tmp_path / "short_undo")
    short_reply = (
        "Saving idea.\n\n```focus-proposal\n"
        + json.dumps(
            {
                "title": "Box breathing",
                "action": "add_catalog_idea",
                "summary": "2-minute breathing reset.",
                "payload": {"title": "Box breathing", "rule_text": "4-4-4-4 breathing", "goal": "mood"},
            }
        )
        + "\n```"
    )
    short_app = create_focus_app(
        short_cfg,
        coach_runner=FakeCoachRunner(short_reply),
        proposal_undo_window_seconds=0.05,
    )
    sc = TestClient(short_app)
    login_as(sc, short_cfg, "admin@example.com")
    th2 = sc.post("/api/advisor/threads", json={"title": "Expiry"}).json()["thread"]
    r2 = sc.post(f"/api/advisor/threads/{th2['id']}/chat", json={"message": "Save idea", "today": "2026-12-24"})
    evs2 = [json.loads(line[5:].strip()) for line in r2.text.splitlines() if line.startswith("data:")]
    pr_idea = next(e for e in evs2 if e["type"] == "done")["proposals"][0]

    ap = sc.post("/api/advisor/apply-proposal", json={"proposal_id": pr_idea["id"]})
    assert ap.status_code == 200
    assert ap.json()["undoable"] is True
    time.sleep(0.08)
    expired = sc.post(f"/api/advisor/proposals/{pr_idea['id']}/undo")
    assert expired.status_code == 409
