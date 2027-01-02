"""Tests for SCHEDULE-1 (Alastair Matrix & guardrails), SCHEDULE-2 (Wrap-Up & capacity bar), and SCHEDULE-3 (Rhythm calibration & structured anchors)."""

from __future__ import annotations

import json
import re
import subprocess
from datetime import date, timedelta
from pathlib import Path

from conftest import authed_client, make_settings
from fastapi.testclient import TestClient

from app.main import create_schedule_app
from app.planner import compute_day_capacity

APP_DIR = Path(__file__).resolve().parents[1]
STATIC_DIR = APP_DIR / "app" / "static"


def test_rhythm_auth_validation_and_empty_state(tmp_path: Path) -> None:
    unauth = TestClient(create_schedule_app(make_settings(tmp_path)), base_url="http://127.0.0.1:8180")
    assert unauth.get("/api/rhythm").status_code == 401

    client = authed_client(tmp_path)
    assert client.get("/api/rhythm?days=3").status_code == 422
    assert client.get("/api/rhythm?days=90").status_code == 422

    res = client.get("/api/rhythm?days=14")
    assert res.status_code == 200
    body = res.json()
    assert body["days_window"] == 14
    assert body["active_days_count"] == 0
    assert body["total_tasks"] == 0
    assert body["avg_completed_mins"] == 0
    assert body["rollover_friction_count"] == 0
    assert body["has_calibration_delta"] is False
    assert body["dropped_tasks"] == []
    assert len(body["weekdays"]) == 7
    assert all(w["has_data"] is False for w in body["weekdays"])
    # Empty history must preserve the active preset's default 240m targets (never zero them out)
    assert all(body["suggested_weekday_mins"][str(i)] == 240 for i in range(7))


def test_rhythm_calibration_window_dropped_restore_and_user_isolation(tmp_path: Path) -> None:
    client_a = authed_client(tmp_path, dev_email="teen@example.com")
    board = client_a.get("/api/board").json()
    today = date.fromisoformat(board["today"])

    # Switch to School / Work Week preset (Mon-Thu 150m, Fri 180m, Sat-Sun 240m, buffer 20%)
    school = next(p for p in board["presets"] if p["kind"] == "school")
    assert client_a.post(f"/api/presets/{school['id']}/activate").status_code == 200

    # Pick two recent dates inside the 14-day window and one older date only inside 30-day window
    d_recent_1 = today - timedelta(days=2)
    d_recent_2 = today - timedelta(days=9)  # same weekday as d_recent_1!
    d_old_20 = today - timedelta(days=20)
    wd_recent = d_recent_1.weekday()
    assert d_recent_2.weekday() == wd_recent

    # Day 1: 60m done (must) + 45m open (should) = 105m planned, 60m completed
    t_done_1 = client_a.post(
        "/api/tasks",
        json={"title": "Bio notes", "tier": "must", "est_minutes": 60, "scheduled_date": d_recent_1.isoformat()},
    ).json()["task"]
    assert client_a.patch(f"/api/tasks/{t_done_1['id']}", json={"status": "done"}).status_code == 200

    t_open_1 = client_a.post(
        "/api/tasks",
        json={"title": "Math set", "tier": "should", "est_minutes": 45, "scheduled_date": d_recent_1.isoformat()},
    ).json()["task"]
    # Simulate 2 rollovers on t_open_1 so it counts toward rollover_friction_count
    next_d1 = (d_recent_1 + timedelta(days=1)).isoformat()
    assert client_a.patch(f"/api/tasks/{t_open_1['id']}", json={"scheduled_date": next_d1}).status_code == 200
    next_d2 = (d_recent_1 + timedelta(days=2)).isoformat()
    moved = client_a.patch(f"/api/tasks/{t_open_1['id']}", json={"scheduled_date": next_d2}).json()["task"]
    assert moved["rollover_count"] == 2
    # Move back to d_recent_1 (moving earlier does not change rollover_count)
    assert client_a.patch(f"/api/tasks/{t_open_1['id']}", json={"scheduled_date": d_recent_1.isoformat()}).status_code == 200

    # Day 2 (same weekday, 1 week earlier): 90m done (want) -> avg completed across both = 75m
    t_done_2 = client_a.post(
        "/api/tasks",
        json={"title": "Art project", "tier": "want", "est_minutes": 90, "scheduled_date": d_recent_2.isoformat()},
    ).json()["task"]
    assert client_a.patch(f"/api/tasks/{t_done_2['id']}", json={"status": "done"}).status_code == 200

    # Day 20 days ago: 120m done -> visible in days=30, excluded from days=14
    t_old = client_a.post(
        "/api/tasks",
        json={"title": "Old lab", "tier": "must", "est_minutes": 120, "scheduled_date": d_old_20.isoformat()},
    ).json()["task"]
    assert client_a.patch(f"/api/tasks/{t_old['id']}", json={"status": "done"}).status_code == 200

    # Create a dropped task to verify recovery
    t_drop = client_a.post(
        "/api/tasks",
        json={"title": "Clean garage", "tier": "should", "est_minutes": 40, "scheduled_date": d_recent_1.isoformat()},
    ).json()["task"]
    assert client_a.patch(f"/api/tasks/{t_drop['id']}", json={"status": "dropped"}).status_code == 200

    r14 = client_a.get("/api/rhythm?days=14").json()
    assert r14["days_window"] == 14
    assert r14["active_preset_id"] == school["id"]
    assert r14["active_days_count"] == 2
    assert r14["total_tasks"] == 3  # excludes dropped task and 20-day-old task
    assert r14["avg_completed_mins"] == 75
    assert r14["rollover_friction_count"] == 1
    assert r14["tier_completion"]["must"] == {"done": 1, "total": 1, "rate_pct": 100}
    assert r14["tier_completion"]["should"] == {"done": 0, "total": 1, "rate_pct": 0}
    assert r14["tier_completion"]["want"] == {"done": 1, "total": 1, "rate_pct": 100}

    wd_stat = r14["weekdays"][wd_recent]
    assert wd_stat["has_data"] is True
    assert wd_stat["sample_days"] == 2
    assert wd_stat["avg_completed_mins"] == 75
    assert wd_stat["avg_planned_mins"] == 98  # round((105 + 90) / 2)
    assert wd_stat["rollover_count"] == 1
    # 75 / 0.8 = 93.75 -> ceil to 15m = 105
    assert wd_stat["suggested_raw_mins"] == 105
    assert r14["suggested_weekday_mins"][str(wd_recent)] == 105
    assert r14["has_calibration_delta"] is True

    # Weekdays without history retain their existing preset minutes
    for i in range(7):
        if i != wd_recent:
            assert r14["weekdays"][i]["has_data"] is False
            assert r14["suggested_weekday_mins"][str(i)] == school["weekday_mins"][str(i)]

    # 30-day window includes the 20-day-old task
    r30 = client_a.get("/api/rhythm?days=30").json()
    assert r30["days_window"] == 30
    assert r30["active_days_count"] == 3
    assert r30["total_tasks"] == 4
    assert r30["tier_completion"]["must"] == {"done": 2, "total": 2, "rate_pct": 100}

    # Dropped task appears and can be restored to Backlog
    assert [d["id"] for d in r14["dropped_tasks"]] == [t_drop["id"]]
    restored = client_a.patch(
        f"/api/tasks/{t_drop['id']}",
        json={"status": "todo", "scheduled_date": ""},
    )
    assert restored.status_code == 200
    assert restored.json()["task"]["status"] == "todo"
    assert restored.json()["task"]["scheduled_date"] == ""
    assert client_a.get("/api/rhythm?days=14").json()["dropped_tasks"] == []
    assert any(t["id"] == t_drop["id"] for t in client_a.get("/api/board").json()["backlog"])

    # Applying suggested calibration updates preset cleanly
    patched_pre = client_a.patch(
        f"/api/presets/{school['id']}",
        json={"weekday_mins": r14["suggested_weekday_mins"]},
    )
    assert patched_pre.status_code == 200
    assert patched_pre.json()["preset"]["weekday_mins"][str(wd_recent)] == 105

    # User isolation: sibling sees zero of teen's history or dropped tasks
    client_b = authed_client(tmp_path, dev_email="sibling@example.com")
    r_sib = client_b.get("/api/rhythm?days=30").json()
    assert r_sib["active_days_count"] == 0
    assert r_sib["dropped_tasks"] == []


def test_structured_preset_anchors_roundtrip_and_day_capacity(tmp_path: Path) -> None:
    client = authed_client(tmp_path)
    board = client.get("/api/board").json()
    preset = board["active_preset"]

    structured_anchors = [
        {
            "title": "School / Work",
            "days": [0, 1, 2, 3, 4],
            "start_time": "08:30",
            "end_time": "15:30",
            "note": "Core hours",
        },
        {
            "title": "Track practice",
            "days": [1, 3],
            "start_time": "16:00",
            "end_time": "17:30",
            "note": "Bring spikes",
        },
    ]
    res = client.patch(
        f"/api/presets/{preset['id']}",
        json={
            "weekday_mins": {"0": 150, "1": 120, "2": 150, "3": 120, "4": 180, "5": 240, "6": 240},
            "anchors": structured_anchors,
            "buffer_pct": 20,
        },
    )
    assert res.status_code == 200
    saved = res.json()["preset"]
    assert saved["anchors"] == structured_anchors
    assert saved["weekday_mins"]["4"] == 180

    # Verify compute_day_capacity surfaces Track practice ONLY on Tue (1) and Thu (3)
    prof = client.get("/api/board").json()["profile"]
    mon_cap = compute_day_capacity("2026-12-28", profile=prof, preset=saved, day_setting=None)  # Mon
    tue_cap = compute_day_capacity("2026-12-29", profile=prof, preset=saved, day_setting=None)  # Tue
    sat_cap = compute_day_capacity("2027-01-02", profile=prof, preset=saved, day_setting=None)  # Sat

    assert mon_cap["anchors"] == ["School / Work (08:30–15:30)"]
    assert tue_cap["anchors"] == ["School / Work (08:30–15:30)", "Track practice (16:00–17:30)"]
    assert sat_cap["anchors"] == []


def test_wrapup_split_rollover_and_deep_count_summary(tmp_path: Path) -> None:
    client = authed_client(tmp_path)
    board = client.get("/api/board").json()
    today = board["today"]
    tomorrow = (date.fromisoformat(today) + timedelta(days=1)).isoformat()

    t1 = client.post(
        "/api/tasks",
        json={"title": "Essay outline", "tier": "must", "effort": "deep", "est_minutes": 60, "scheduled_date": today},
    ).json()["task"]
    t2 = client.post(
        "/api/tasks",
        json={"title": "Problem set", "tier": "should", "effort": "deep", "est_minutes": 45, "scheduled_date": today},
    ).json()["task"]
    t3 = client.post(
        "/api/tasks",
        json={"title": "Done task", "tier": "must", "effort": "light", "est_minutes": 30, "scheduled_date": today, "status": "done"},
    ).json()["task"]
    t4 = client.post(
        "/api/tasks",
        json={"title": "Optional chore", "tier": "want", "effort": "light", "est_minutes": 20, "scheduled_date": today},
    ).json()["task"]

    b1 = client.get("/api/board").json()
    summ = b1["today_day"]["summary"]
    assert summ["done_mins"] == 30
    assert summ["planned_mins"] == 125
    assert summ["total_mins"] == 155
    assert summ["deep_count"] == 2
    assert t3["id"] in [t["id"] for t in b1["today_day"]["tasks"]]

    # Simulate Wrap-Up commit: split t1 (20m tomorrow + 40m backlog), rollover t2->tomorrow, t4->backlog, update tomorrow pace
    split_res = client.post(
        f"/api/tasks/{t1['id']}/split",
        json={
            "replace_original": True,
            "chunks": [
                {"title": "Essay outline: thesis", "est_minutes": 20, "scheduled_date": tomorrow},
                {"title": "Essay outline: body", "est_minutes": 40, "scheduled_date": ""},
            ],
        },
    )
    assert split_res.status_code == 200
    assert len(split_res.json()["tasks"]) == 2

    assert client.post(
        "/api/tasks/rollover",
        json={"action": "date", "target_date": tomorrow, "task_ids": [t2["id"]]},
    ).status_code == 200
    assert client.post(
        "/api/tasks/rollover",
        json={"action": "backlog", "task_ids": [t4["id"]]},
    ).status_code == 200
    day_put = client.put(
        f"/api/days/{tomorrow}",
        json={"energy": "light", "note": "Focus before 2pm"},
    )
    assert day_put.status_code == 200
    assert day_put.json()["capacity"]["energy"] == "light"
    assert day_put.json()["capacity"]["usable_mins"] == 144  # 240 * 0.75 * 0.8

    b2 = client.get("/api/board").json()
    assert b2["today_day"]["summary"]["open_count"] == 0
    assert b2["today_day"]["summary"]["done_mins"] == 30
    tmrw_day = next(d for d in b2["days"] if d["date"] == tomorrow)
    tmrw_titles = {t["title"] for t in tmrw_day["tasks"]}
    assert {"Essay outline: thesis", "Problem set"} <= tmrw_titles
    bl_titles = {t["title"] for t in b2["backlog"]}
    assert {"Essay outline: body", "Optional chore"} <= bl_titles


def test_schedule_upgrades_markup_css_and_core4_primitives(tmp_path: Path) -> None:
    client = authed_client(tmp_path)
    html = client.get("/").text
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")

    # SCHEDULE-2: Single canonical Alastair Matrix view (Board mode & duplicate controls retired)
    assert "data-upcoming-view=" not in html
    assert 'id="board-toggle-backlog-btn"' not in html
    assert 'id="mobile-day-strip"' not in html
    assert 'id="days-board-wrap"' not in html
    assert not (STATIC_DIR / "js" / "views" / "days.js").exists()
    assert 'id="upcoming-filter-chips"' in html
    assert 'id="upcoming-triage-alert"' in html
    assert 'id="matrix-done-details"' in html
    assert 'id="matrix-done-summary"' in html
    assert 'id="matrix-done-list"' in html
    assert 'role="region" aria-label="Alastair multi-day scheduling matrix"' in html
    assert "@container matrix-shell (inline-size < 600px)" in css

    # SCHEDULE-3: Single Split entry in Task Modal footer; Ask AI to Split tucked inside #td-split-panel
    assert 'id="td-mobile-split-ai-btn"' not in html
    split_panel_match = re.search(r'<section id="td-split-panel"[\s\S]*?</section>', html)
    assert split_panel_match is not None
    assert 'id="td-split-ai-btn"' in split_panel_match.group(0)
    foot_left_match = re.search(r'<div class="modal-foot-left">[\s\S]*?</div>', html)
    assert foot_left_match is not None
    assert 'id="td-split-btn"' in foot_left_match.group(0)
    assert 'id="td-split-ai-btn"' not in foot_left_match.group(0)

    # SCHEDULE-5: Write-only Routine Preset Type (#pd-kind) dropdown removed
    assert 'id="pd-kind"' not in html

    # SCHEDULE-2: CORE-4 .tb-stacked-bar, --tb-viz-done, .tb-delta*, Wrap-Up dialog
    assert 'id="today-capacity-fill-done"' in html
    assert 'data-series="done"' in html
    assert "tb-stacked-bar" in html
    assert "tb-delta" in html
    assert 'id="wrapup-dialog"' in html
    assert 'id="wrapup-tmrw-bar"' in html
    assert 'id="wrapup-tmrw-note"' in html
    assert "--tb-viz-done" in css
    assert "--tb-viz-track" in css

    # SCHEDULE-3: Rhythm card & structured anchor editor (no lossy pd-anchors textarea)
    assert 'id="rhythm-card"' in html
    assert 'data-rhythm-days="14"' in html
    assert 'data-rhythm-days="30"' in html
    assert 'id="rhythm-dropped-details"' in html
    assert 'id="pd-anchor-rows"' in html
    assert 'id="pd-anchor-preview"' in html
    assert 'id="pd-anchors"' not in html

    # Verify iOS anti-zoom compliance on new dynamic inputs
    assert re.search(r"\.anchor-title-input\s*\{[^}]*font-size:\s*1rem;", css, re.DOTALL)
    assert re.search(r"\.anchor-time-input\s*\{[^}]*font-size:\s*1rem;", css, re.DOTALL)
    assert re.search(r"\.wrapup-split-mins\s*\{[^}]*font-size:\s*1rem;", css, re.DOTALL)

    # Wave 3: Routine Preset, Today, Carryover & Empty State flush .tb-card-actions, Quick-Add flush footer,
    # un-nested mobile Routine sections, and 44x44 mobile Tag Palette delete targets
    today_js = (STATIC_DIR / "js" / "views" / "today.js").read_text(encoding="utf-8")
    routine_js = (STATIC_DIR / "js" / "views" / "routine.js").read_text(encoding="utf-8")
    state_js = (STATIC_DIR / "js" / "state.js").read_text(encoding="utf-8")

    assert ".today-actions-more-btn" not in css
    assert ".is-actions-open" not in css
    assert ".preset-card-actions" not in css
    assert "today-actions-more-btn" not in today_js
    assert "expandedTodayActionsTaskId" not in today_js
    assert "expandedTodayActionsTaskId" not in state_js
    assert "createCardActions" in today_js
    assert "createCardActions" in routine_js
    assert "tb-card-drawer" in today_js
    assert 'class="tb-card-actions empty-card-actions"' in html
    assert 'id="today-start-plan-btn" class="tb-card-act is-primary"' in html
    assert 'id="today-open-upcoming-btn" class="tb-card-act"' in html
    assert re.search(
        r"\.quick-add\s*\{[^}]*--tb-card-pad-t:[^}]*--tb-card-pad-x:[^}]*--tb-card-pad-b:[^}]*--tb-card-radius:[^}]*corner-shape:\s*squircle;[^}]*gap:\s*0;",
        css,
        re.DOTALL,
    )
    assert re.search(
        r"\.empty-card\s*\{[^}]*--tb-card-pad-t:[^}]*--tb-card-pad-x:[^}]*--tb-card-pad-b:[^}]*--tb-card-radius:[^}]*corner-shape:\s*squircle;[^}]*gap:\s*0;",
        css,
        re.DOTALL,
    )
    assert re.search(
        r"\.preset-card\s*\{[^}]*--tb-card-pad-t:[^}]*--tb-card-pad-x:[^}]*--tb-card-pad-b:[^}]*--tb-card-radius:[^}]*corner-shape:\s*squircle;[^}]*gap:\s*0;",
        css,
        re.DOTALL,
    )
    assert re.search(
        r"#prof-tags-widget\s+\.tb-chip\.tag-chip-pill\s*>\s*\.btn-chip-close\s*\{[^}]*inline-size:\s*44px;[^}]*block-size:\s*44px;",
        css,
        re.DOTALL,
    )
    # Flat 1px borders on Today task cards (zero 3px left fingernail)
    task_card_block = re.search(r"\.task-card\s*\{[^}]*\}", css, re.DOTALL)
    assert task_card_block is not None
    assert "border-left:" not in task_card_block.group(0)
    assert "border-inline-start: 3px" not in task_card_block.group(0)

    # Playtest Wave fixes: X6 Advisor boot-closed / + New / thread bar / stacked starter cards / sticky height
    advisor_js = (STATIC_DIR / "js" / "advisor.js").read_text(encoding="utf-8")
    assert 'id="workspace-layout" class="workspace-layout advisor-collapsed"' in html
    assert 'id="chat-reset-btn"' in html and "><span>+ New</span></button>" in html
    assert "<span>New Chat</span>" not in html
    assert 'id="advisor-prompts" class="advisor-prompts">' in html
    assert "hideThreadBarWhenSingle: false" in advisor_js
    assert "grid-template-rows: minmax(0, 1fr);" in css

    # 8.45: Mobile .lbl-full uses visually-hidden clip-path instead of display: none
    mobile_lbl_block = re.search(r"@media\s*\(max-width:\s*640px\)\s*\{[\s\S]*?\.lbl-full\s*\{[^}]*\}", css)
    assert mobile_lbl_block is not None
    assert "clip-path: inset(50%)" in mobile_lbl_block.group(0)
    assert "display: none" not in mobile_lbl_block.group(0)

    # R2 Findings #16, #18, #19: single <main>, sticky/clip desktop advisor height lock,
    # single-row 7-col weekday pills in New Routine, and explicit aria-label on responsive buttons
    assert len(re.findall(r"<main\b", html)) == 1
    assert '<section id="auth-view" class="auth-gate" hidden>' in html
    assert "calc(var(--tb-vv-height, 100dvh) - var(--topbar-min-h, 54px) - var(--tb-sample-banner-h, 0px))" in css
    assert re.search(r"\.wd-pills\s*\{[^}]*repeat\(7,\s*minmax\(0,\s*1fr\)\)", css, re.DOTALL)
    for btn_id in (
        "today-adjust-btn",
        "today-print-btn",
        "today-wrapup-btn",
        "today-rebalance-btn",
        "plan-reset-btn",
        "plan-to-step2-btn",
        "rhythm-apply-btn",
        "preset-new-btn",
    ):
        btn_tag = re.search(rf'<button[^>]*id="{btn_id}"[^>]*>', html)
        assert btn_tag is not None and 'aria-label="' in btn_tag.group(0), btn_id
    today_js = (STATIC_DIR / "js" / "views" / "today.js").read_text(encoding="utf-8")
    assert 'wrapupBtn.setAttribute("aria-label", wrapupFullText)' in today_js

    # 8.48 & 8.50: Desktop & mobile grouped preset summaries, full buffer copy, Overplanned legend,
    # right-aligned split modal footer, 7-col Adjust Day chips, and Wrap-Up textarea
    assert ".preset-week-strip" not in css
    assert re.search(r"%\s*buf\b", routine_js) is None
    assert "rhythm-key-strain" in html and ".rhythm-key-strain" in css
    assert re.search(r"\.modal-foot-right\s*\{[^}]*margin-inline-start:\s*auto;", css, re.DOTALL)
    assert re.search(r"#dd-mins-chips\s*\{[^}]*repeat\(7,\s*minmax\(0,\s*1fr\)\)", css, re.DOTALL)
    assert re.search(r'<textarea[^>]*id="wrapup-tmrw-note"', html) is not None
    assert 'id="pd-anchor-preview" class="anchor-preview" hidden' in html


def test_schedule_frontend_helpers_via_node() -> None:
    dom_path = STATIC_DIR / "js" / "dom.js"
    matrix_path = STATIC_DIR / "js" / "views" / "matrix.js"
    wrapup_path = STATIC_DIR / "js" / "modals" / "wrapup.js"
    routine_path = STATIC_DIR / "js" / "views" / "routine.js"
    today_path = STATIC_DIR / "js" / "views" / "today.js"

    script = f"""
import assert from "node:assert/strict";
import {{ registerHooks }} from "node:module";
import {{ pathToFileURL }} from "node:url";

registerHooks({{
  resolve(specifier, context, nextResolve) {{
    if (specifier === "toolbox-ui") {{
      return {{ shortCircuit: true, url: "data:text/javascript," + encodeURIComponent(`
        export function ariaNotify() {{}}
        export function closeDialog() {{}}
        export function confirmDialog() {{ return Promise.resolve(true); }}
        export function openDialog() {{}}
        export function showToast() {{}}
        export function showUndoToast() {{}}
        export function focusIfFinePointer() {{}}
        export function getEffectiveTimezone() {{ return "UTC"; }}
        export function getTimezoneHeaders() {{ return {{}}; }}
        export function checkServerAwake() {{ return Promise.resolve(true); }}
        export function preserveViewportState(_, fn) {{ return fn(); }}
        export function printSection() {{ return true; }}
        export function openActionMenu() {{ return true; }}
        export function createOverflowButton(opts) {{
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "btn-icon btn-icon-ghost tb-row-more-btn" + (opts?.className ? " " + opts.className : "");
          btn.setAttribute("aria-label", opts?.ariaLabel || "More actions");
          btn.setAttribute("aria-haspopup", "menu");
          btn._overflowItems = opts?.items;
          return btn;
        }}
        export function createCardActions(opts = {{}}) {{
          const bar = document.createElement("div");
          bar.className = "tb-card-actions" + (opts.className ? " " + opts.className : "");
          bar._opts = opts;
          if (opts.meta) {{
            const metaEl = document.createElement("span");
            metaEl.className = "tb-card-actions-meta";
            metaEl.append(opts.meta);
            bar.append(metaEl);
          }}
          for (const act of opts.primary || []) {{
            if (!act || act.hidden) continue;
            const b = document.createElement("button");
            b.type = "button";
            const extraCls = [
              act.variant === "primary" ? "is-primary" : "",
              act.active ? "is-active" : "",
              act.className || "",
            ].filter(Boolean).join(" ");
            b.className = "tb-card-act" + (extraCls ? " " + extraCls : "");
            if (act.dataset) Object.assign(b.dataset, act.dataset);
            b.textContent = act.label;
            bar.append(b);
          }}
          if (typeof opts.overflow === "function" || (Array.isArray(opts.overflow) && opts.overflow.length)) {{
            const m = document.createElement("button");
            m.type = "button";
            m.className = "tb-card-act tb-card-act-more";
            m.setAttribute("aria-label", opts.moreLabel || "More actions");
            m._overflowItems = opts.overflow;
            bar.append(m);
          }}
          return bar;
        }}
        export function createOfflineQueue() {{
          return {{
            setUserScope() {{}},
            list() {{ return Promise.resolve([]); }},
            enqueue() {{ return Promise.resolve(); }},
            remove() {{ return Promise.resolve(); }},
          }};
        }}
        export function createQueryEpoch() {{
          let n = 0;
          return {{
            next() {{
              const id = ++n;
              return {{ epoch: id, signal: undefined, isCurrent: () => id === n }};
            }},
            abort() {{ n += 1; return n; }},
            current() {{ return n; }},
            isCurrent(id) {{ return id === n; }},
          }};
        }}
        export function disableAutofill(el) {{
          el.setAttribute("autocomplete", "off");
          el.setAttribute("data-1p-ignore", "true");
          el.setAttribute("data-lpignore", "true");
          el.setAttribute("data-bwignore", "true");
          el.setAttribute("data-form-type", "other");
          return el;
        }}
        export function tbIcon(name) {{
          return {{ tagName: "SVG", name, className: "", children: [] }};
        }}
      `) }};
    }}
    return nextResolve(specifier, context);
  }},
}});

class FakeEl {{
  constructor() {{
    this.hidden = false;
    this.attrs = new Map();
    this.styles = new Map();
    this.classes = new Set();
    this.style = {{ setProperty: (k, v) => this.styles.set(k, v) }};
    this.classList = {{ toggle: (k, on) => (on ? this.classes.add(k) : this.classes.delete(k)) }};
  }}
  setAttribute(k, v) {{ this.attrs.set(k, String(v)); }}
}}

const domMod = await import(pathToFileURL({json.dumps(str(dom_path))}).href);
const matrixMod = await import(pathToFileURL({json.dumps(str(matrix_path))}).href);
const wrapupMod = await import(pathToFileURL({json.dumps(str(wrapup_path))}).href);
const routineMod = await import(pathToFileURL({json.dumps(str(routine_path))}).href);
const todayMod = await import(pathToFileURL({json.dumps(str(today_path))}).href);

// 1. SCHEDULE-2: setStackedCapacityBar truthfully plots done_mins ahead of open tiers
const bar = new FakeEl();
const doneEl = new FakeEl();
const mustEl = new FakeEl();
const shouldEl = new FakeEl();
const wantEl = new FakeEl();
domMod.setStackedCapacityBar(
  bar,
  {{ doneEl, mustEl, shouldEl, wantEl }},
  {{
    usable_mins: 200,
    done_mins: 80,
    planned_mins: 100,
    total_mins: 180,
    must_mins: 60,
    should_mins: 40,
    want_mins: 0,
    load_pct: 90,
    status: "full",
  }},
);
assert.equal(doneEl.hidden, false);
assert.equal(doneEl.styles.get("--seg"), "40%");
assert.equal(mustEl.styles.get("--seg"), "30%");
assert.equal(shouldEl.styles.get("--seg"), "20%");
assert.equal(wantEl.hidden, true);
assert.equal(bar.attrs.get("aria-valuenow"), "90");

// 2. SCHEDULE-2: computeWrapUpTomorrowUsable matches Python compute_day_capacity
assert.equal(wrapupMod.computeWrapUpTomorrowUsable({{ rawMins: 240, bufferPct: 20, isOverride: false, energy: "normal" }}), 192);
assert.equal(wrapupMod.computeWrapUpTomorrowUsable({{ rawMins: 240, bufferPct: 20, isOverride: false, energy: "light" }}), 144);
assert.equal(wrapupMod.computeWrapUpTomorrowUsable({{ rawMins: 240, bufferPct: 20, isOverride: false, energy: "high" }}), 221);
assert.equal(wrapupMod.computeWrapUpTomorrowUsable({{ rawMins: 180, bufferPct: 20, isOverride: true, energy: "light" }}), 144);
assert.equal(wrapupMod.computeWrapUpTomorrowUsable({{ rawMins: 0, bufferPct: 20, isOverride: false, energy: "normal" }}), 0);

// 3. SCHEDULE-1: Matrix filters, deadline guardrails & sorting
const today = "2026-12-30";
const cutoff = matrixMod.getDueSoonCutoff(today);
assert.equal(cutoff, "2027-01-02");

const tPastDue = {{ id: "1", title: "Essay", tier: "must", tag: "School", effort: "deep", status: "todo", scheduled_date: "2027-01-01", due_date: "2026-12-31", sort_order: 20 }};
const tBacklogDue = {{ id: "2", title: "Quiz", tier: "must", tag: "School", effort: "light", status: "todo", scheduled_date: "", due_date: "2026-12-31", sort_order: 10 }};
const tWant = {{ id: "3", title: "Guitar", tier: "want", tag: "Fun", effort: "light", status: "todo", scheduled_date: "2026-12-30", due_date: "", sort_order: 30 }};

assert.equal(matrixMod.isPastDueConflict(tPastDue), true);
assert.equal(matrixMod.isPastDueConflict(tBacklogDue), false);
assert.equal(matrixMod.isUnscheduledDueSoon(tBacklogDue, cutoff), true);
assert.equal(matrixMod.isUnscheduledDueSoon(tWant, cutoff), false);

assert.equal(matrixMod.matchesUpcomingFilter(tPastDue, "tag:school", cutoff), true);
assert.equal(matrixMod.matchesUpcomingFilter(tPastDue, "deep", cutoff), true);
assert.equal(matrixMod.matchesUpcomingFilter(tWant, "due", cutoff), false);
assert.equal(matrixMod.matchesUpcomingFilter(tBacklogDue, "due", cutoff), true);

const byDue = matrixMod.sortUpcomingTasks([tWant, tBacklogDue, tPastDue], "due");
assert.deepEqual(byDue.map((t) => t.id), ["1", "2", "3"]);

const byBl = matrixMod.sortUpcomingTasks([tWant, tPastDue, tBacklogDue], "backlog");
assert.equal(byBl[0].id, "2");

const byDay = matrixMod.sortUpcomingTasks([tBacklogDue, tPastDue, tWant], "day");
assert.deepEqual(byDay.map((t) => t.id), ["3", "1", "2"]);

const visibleDays = [
  {{ date: "2026-12-30", capacity: {{ is_off: false }}, summary: {{ remaining_mins: 40 }} }},
  {{ date: "2026-12-31", capacity: {{ is_off: false }}, summary: {{ remaining_mins: 120 }} }},
  {{ date: "2027-01-01", capacity: {{ is_off: true }}, summary: {{ remaining_mins: 0 }} }},
];
assert.equal(matrixMod.pickOnTimeTargetDate(tPastDue, visibleDays, today), "2026-12-31");
assert.equal(
  matrixMod.pickOnTimeTargetDate({{ ...tBacklogDue, due_date: "2026-12-28" }}, visibleDays, today),
  today,
);

// 3b. SCHEDULE-2: Honest Matrix completed-task header accounting & slot badges
const doneOnlyDay = {{
  date: "2026-12-30",
  is_today: true,
  capacity: {{ usable_mins: 192, is_off: false }},
  summary: {{ planned_mins: 0, done_mins: 120, total_mins: 120, status: "comfortable", load_pct: 63 }},
  tasks: [
    {{ id: "d_done", title: "Finished Essay", tier: "must", est_minutes: 120, time_slot: "morning", status: "done", scheduled_date: "2026-12-30" }},
  ],
}};
const capDoneOnly = matrixMod.formatMatrixDayCapSummary(doneOnlyDay);
assert.equal(capDoneOnly.primary, "0m open / 3h 12m");
assert.equal(capDoneOnly.mobilePrimary, "0m open");
assert.equal(capDoneOnly.doneNote, "2h done");

const capOpenOnly = matrixMod.formatMatrixDayCapSummary({{
  capacity: {{ usable_mins: 192, is_off: false }},
  summary: {{ planned_mins: 60, done_mins: 0, total_mins: 60 }},
}});
assert.equal(capOpenOnly.primary, "1h / 3h 12m");
assert.equal(capOpenOnly.doneNote, "");

const capMixed = matrixMod.formatMatrixDayCapSummary({{
  capacity: {{ usable_mins: 192, is_off: false }},
  summary: {{ planned_mins: 45, done_mins: 30, total_mins: 75 }},
}});
assert.equal(capMixed.primary, "45m open / 3h 12m");
assert.equal(capMixed.doneNote, "30m done");

const capOffWithDone = matrixMod.formatMatrixDayCapSummary({{
  capacity: {{ usable_mins: 0, is_off: true }},
  summary: {{ planned_mins: 0, done_mins: 30, total_mins: 30 }},
}});
assert.equal(capOffWithDone.primary, "Day off");
assert.equal(capOffWithDone.doneNote, "30m done");

assert.deepEqual(matrixMod.collectUpcomingDoneTasks([doneOnlyDay]).map((t) => t.id), ["d_done"]);

// Render Matrix DOM with a slot-tagged open task + a done-only day to verify slot badge & Show done disclosure
class MiniDomNode {{
  constructor(tag) {{
    this.tagName = tag.toUpperCase();
    this.className = "";
    this.textContent = "";
    this.title = "";
    this.scope = "";
    this.colSpan = 1;
    this.type = "";
    this.checked = false;
    this.hidden = false;
    this.dataset = {{}};
    this.attrs = new Map();
    this.styles = new Map();
    this.children = [];
    this.style = {{ setProperty: (k, v) => this.styles.set(k, v) }};
    this.classList = {{
      add: (...names) => {{
        const cur = new Set(String(this.className || "").split(/\\s+/).filter(Boolean));
        for (const n of names) cur.add(n);
        this.className = Array.from(cur).join(" ");
      }},
      remove: (...names) => {{
        const cur = new Set(String(this.className || "").split(/\\s+/).filter(Boolean));
        for (const n of names) cur.delete(n);
        this.className = Array.from(cur).join(" ");
      }},
      toggle: () => {{}},
    }};
  }}
  setAttribute(k, v) {{ this.attrs.set(k, String(v)); }}
  getAttribute(k) {{ return this.attrs.get(k) ?? null; }}
  querySelector(sel) {{
    const cls = sel.startsWith(".") ? sel.slice(1) : "";
    return this.findAll((n) => (cls ? String(n.className || "").split(/\\s+/).includes(cls) : false))[0] || null;
  }}
  addEventListener() {{}}
  append(...nodes) {{
    for (const n of nodes) {{
      if (n !== null && n !== undefined) this.children.push(n);
    }}
  }}
  replaceChildren(...nodes) {{
    this.children = [];
    this.append(...nodes);
  }}
  findAll(pred) {{
    const out = [];
    const walk = (node) => {{
      for (const ch of node.children || []) {{
        if (ch && typeof ch === "object") {{
          if (pred(ch)) out.push(ch);
          walk(ch);
        }}
      }}
    }};
    walk(this);
    return out;
  }}
}}
const domById = new Map([
  ["matrix-view-wrap", new MiniDomNode("div")],
  ["matrix-head", new MiniDomNode("thead")],
  ["matrix-body", new MiniDomNode("tbody")],
  ["matrix-mobile-cap-summary", new MiniDomNode("div")],
  ["matrix-done-details", new MiniDomNode("details")],
  ["matrix-done-summary", new MiniDomNode("summary")],
  ["matrix-done-list", new MiniDomNode("div")],
  ["workspace-main", new MiniDomNode("main")],
]);
globalThis.document = {{
  createElement: (tag) => new MiniDomNode(tag),
  createTextNode: (t) => ({{ tagName: "#TEXT", textContent: String(t), children: [] }}),
  getElementById: (id) => domById.get(id) || null,
  querySelectorAll: () => [],
}};
const statePath = {json.dumps(str(STATIC_DIR / "js" / "state.js"))};
const {{ state }} = await import(pathToFileURL(statePath).href);
state.today = "2026-12-30";
state.backlog = [];
state.upcomingFilter = "all";
state.upcomingSort = "due";

// Case A: open task with time_slot="morning" + done task on same day
const openMorningTask = {{ id: "o1", title: "Lab Review", tier: "must", est_minutes: 45, time_slot: "morning", status: "todo", scheduled_date: "2026-12-30" }};
const openAnytimeTask = {{ id: "o2", title: "Desk Tidy", tier: "should", est_minutes: 15, time_slot: "anytime", status: "todo", scheduled_date: "2026-12-30" }};
matrixMod.renderAlastairMatrix([doneOnlyDay], [openMorningTask, openAnytimeTask], [doneOnlyDay.tasks[0]]);
const slotBadges = domById.get("matrix-body").findAll((n) => n.className.includes("matrix-slot-badge"));
assert.equal(slotBadges.length, 1);
assert.equal(slotBadges[0].textContent, "Morning");
assert.equal(slotBadges[0].dataset.timeSlot, "morning");
assert.equal(domById.get("matrix-done-details").hidden, false);
assert.equal(domById.get("matrix-done-summary").textContent, "Show done (1 · 2h)");
const doneRows = domById.get("matrix-done-list").findAll((n) => n.className.includes("matrix-done-row"));
assert.equal(doneRows.length, 1);

// Case B: 0 open tasks, 1 done task -> empty row explicitly points to completed disclosure & header shows 0m open
matrixMod.renderAlastairMatrix([doneOnlyDay], [], [doneOnlyDay.tasks[0]]);
const emptyCell = domById.get("matrix-body").findAll((n) => n.tagName === "TD")[0];
assert.ok(emptyCell.textContent.includes("1 completed below"));
const headCaps = domById.get("matrix-head").findAll((n) => n.className.includes("col-day-cap"));
assert.equal(headCaps[0].textContent, "0m open / 3h 12m");
const headDones = domById.get("matrix-head").findAll((n) => n.className.includes("col-day-done"));
assert.equal(headDones[0].textContent, "2h done");

// 4. SCHEDULE-3: Anchor formatting & net usable preview helpers
assert.equal(routineMod.formatAnchorDays([0, 1, 2, 3, 4]), "Mon–Fri");
assert.equal(routineMod.formatAnchorDays([5, 6]), "Sat–Sun");
assert.equal(routineMod.formatAnchorDays([0, 1, 2, 3, 4, 5, 6]), "Daily");
assert.equal(routineMod.formatAnchorDays([3, 1]), "Tue, Thu");
assert.equal(
  routineMod.formatAnchorLabel({{ title: "Track", days: [1, 3], start_time: "16:00", end_time: "17:30" }}),
  "Track (Tue, Thu · 16:00–17:30)",
);
assert.equal(
  routineMod.formatAnchorLabel({{ title: "Track", days: [1, 3], start_time: "16:00", end_time: "17:30" }}, {{ includeDays: false }}),
  "Track (16:00–17:30)",
);
assert.equal(routineMod.computeNetUsableMins(150, 20), 120);
assert.equal(routineMod.computeNetUsableMins(0, 20), 0);

// 5. Wave 3: Routine Preset .tb-card-actions, Today row overflow menu, and Carryover row overflow menu
const presetsGrid = new MiniDomNode("div");
domById.set("presets-grid", presetsGrid);
state.profile = {{ active_preset_id: "pre_1", tags: ["School"] }};
state.presets = [
  {{ id: "pre_1", name: "School Week", buffer_pct: 20, weekday_mins: {{ "0": 150, "1": 150, "2": 150, "3": 150, "4": 180, "5": 240, "6": 240 }}, anchors: [] }},
  {{ id: "pre_2", name: "Open Days", buffer_pct: 15, weekday_mins: {{ "0": 240, "1": 240, "2": 240, "3": 240, "4": 240, "5": 240, "6": 240 }}, anchors: [] }},
];
routineMod.renderRoutineView();
const presetCards = presetsGrid.findAll((n) => String(n.className || "").split(/\\s+/).includes("preset-card"));
assert.equal(presetCards.length, 2);
assert.equal(presetCards[0].tagName, "ARTICLE");
assert.equal(presetCards[0].findAll((n) => n.className.includes("preset-week-groups")).length, 1);
assert.equal(presetCards[0].findAll((n) => n.className.includes("preset-week-strip")).length, 0);
const badgeText0 = presetCards[0].findAll((n) => n.className.includes("badge"))[0].textContent;
assert.equal(badgeText0, "Active · 20% buffer");
const activeBar = presetCards[0].findAll((n) => n.className.includes("tb-card-actions"))[0];
assert.ok(activeBar);
assert.equal(activeBar.findAll((n) => n.className.includes("tb-card-actions-meta")).length, 1);
const activeMore = activeBar.findAll((n) => n.className.includes("tb-card-act-more"))[0];
assert.deepEqual(
  activeMore._overflowItems.filter((i) => !i.divider).map((i) => [i.label, i.icon, i.tone || "default"]),
  [["Edit", "edit", "default"], ["Delete", "trash", "danger"]],
);
const inactiveBar = presetCards[1].findAll((n) => n.className.includes("tb-card-actions"))[0];
const switchBtn = inactiveBar.findAll((n) => n.className.includes("is-primary"))[0];
assert.equal(switchBtn.textContent, "Switch to this");

// Single remaining preset omits Delete from overflow menu
state.presets = [state.presets[0]];
routineMod.renderRoutineView();
const soloMore = presetsGrid.findAll((n) => n.className.includes("tb-card-act-more"))[0];
assert.deepEqual(
  soloMore._overflowItems.filter((i) => !i.divider).map((i) => i.label),
  ["Edit"],
);

// Today task card: .today-task-body + flush .tb-card-actions (slot toggle + Tmrw + overflow) + .tb-card-drawer
const todoA = {{ id: "t_a", title: "Review PR", tier: "must", est_minutes: 45, time_slot: "morning", status: "todo", scheduled_date: "2026-12-30" }};
const todoB = {{ id: "t_b", title: "Draft memo", tier: "should", est_minutes: 30, time_slot: "morning", status: "todo", scheduled_date: "2026-12-30" }};
state.expandedSlotTaskId = "t_a";
const cardA = todayMod.buildTodayTaskCard(todoA, 0, [todoA, todoB], "2026-12-30");
assert.equal(cardA.findAll((n) => n.className.includes("today-actions-more-btn")).length, 0);
assert.equal(cardA.findAll((n) => n.className.includes("today-task-body")).length, 1);
assert.equal(cardA.findAll((n) => n.className.includes("today-task-head")).length, 1);
assert.equal(cardA.findAll((n) => n.className.includes("today-task-meta")).length, 1);
const todayBarA = cardA.findAll((n) => n.className.includes("tb-card-actions"))[0];
assert.ok(todayBarA);
const slotToggleA = todayBarA.findAll((n) => n.className.includes("today-slot-toggle-btn"))[0];
assert.ok(slotToggleA);
assert.equal(slotToggleA.getAttribute("aria-expanded"), "true");
assert.equal(todayBarA.findAll((n) => n.className.includes("today-tmrw-btn")).length, 1);
const drawerA = cardA.findAll((n) => n.className.includes("tb-card-drawer"))[0];
assert.ok(drawerA);
assert.equal(drawerA.findAll((n) => n.className.includes("today-slot-choice-btn")).length, 4);
const todayMoreA = todayBarA.findAll((n) => n.className.includes("tb-card-act-more"))[0];
assert.ok(todayMoreA);
const menuA = todayMoreA._overflowItems().filter((i) => !i.divider);
assert.deepEqual(
  menuA.map((i) => [i.label, i.icon || "", Boolean(i.disabled), i.tone || "default"]),
  [
    ["Move…", "chevron-right", false, "default"],
    ["Move up", "arrow-up", true, "default"],
    ["Move down", "arrow-down", false, "default"],
    ["Edit", "edit", false, "default"],
    ["Delete", "trash", false, "danger"],
  ],
);
state.expandedSlotTaskId = "";

// 6. 8.46: Preset dialog hides empty anchor preview when adding a block and blocks saving untitled rows
const pdRows = new MiniDomNode("div");
const pdPreview = new MiniDomNode("div");
const pdDialog = new MiniDomNode("dialog");
const pdTitle = new MiniDomNode("h2");
const pdId = new MiniDomNode("input");
const pdName = new MiniDomNode("input");
const pdBuf = new MiniDomNode("input");
const pdDel = new MiniDomNode("button");
domById.set("preset-dialog", pdDialog);
domById.set("preset-dialog-title", pdTitle);
domById.set("pd-id", pdId);
domById.set("pd-name", pdName);
domById.set("pd-buffer", pdBuf);
domById.set("pd-delete-btn", pdDel);
domById.set("pd-anchor-rows", pdRows);
domById.set("pd-anchor-preview", pdPreview);
for (let i = 0; i < 7; i += 1) {{
  domById.set(`pd-wd-${{i}}`, new MiniDomNode("input"));
  domById.set(`pd-wd-net-${{i}}`, new MiniDomNode("span"));
}}
routineMod.openPresetDialog(null);
assert.equal(pdPreview.hidden, true);
assert.equal(pdRows.findAll((n) => n.className.includes("anchor-empty-hint")).length, 1);

routineMod.addPresetAnchorRow();
assert.equal(pdRows.findAll((n) => n.className.includes("anchor-empty-hint")).length, 0);
assert.equal(pdPreview.hidden, true);
const addedTimes = pdRows.findAll((n) => n.className.includes("anchor-time-input"));
assert.equal(addedTimes.length, 2);
assert.equal(addedTimes[0].value, "09:00");
assert.equal(addedTimes[1].value, "12:00");

let fetchCalled = false;
globalThis.fetch = async () => {{ fetchCalled = true; return {{ ok: true, status: 200, headers: {{ get: () => "application/json" }}, json: async () => ({{}}) }}; }};
pdName.value = "Exam Week";
await routineMod.savePresetDialog({{ preventDefault() {{}} }});
assert.equal(fetchCalled, false, "Untitled recurring block must not be silently dropped on save");

// Carryover card: flush .tb-card-actions (Today primary + Tomorrow + overflow Backlog/Drop)
const stripEl = new MiniDomNode("section");
const carryListEl = new MiniDomNode("div");
domById.set("carryover-strip", stripEl);
domById.set("carryover-list", carryListEl);
state.carryover = [{{ id: "c_1", title: "Renew passport", est_minutes: 30, scheduled_date: "2026-12-28", rollover_count: 2 }}];
todayMod.renderCarryoverStrip();
const carryRow = carryListEl.findAll((n) => n.className.includes("carryover-item"))[0];
assert.equal(carryRow.tagName, "ARTICLE");
const carryBar = carryRow.findAll((n) => n.className.includes("tb-card-actions"))[0];
assert.ok(carryBar);
const carryActs = carryBar.findAll((n) => n.className.includes("carryover-act-btn"));
assert.equal(carryActs.length, 2);
assert.ok(carryActs[0].className.includes("is-primary"));
assert.equal(carryActs[0].textContent, "Today");
assert.equal(carryActs[1].textContent, "Tomorrow");
const carryMore = carryBar.findAll((n) => n.className.includes("tb-card-act-more"))[0];
assert.ok(carryMore);
assert.deepEqual(
  carryMore._overflowItems().filter((i) => !i.divider).map((i) => [i.label, i.icon, i.tone || "default"]),
  [["Backlog", "archive", "default"], ["Drop", "trash", "danger"]],
);
"""
    res = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"Node schedule helper tests failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
