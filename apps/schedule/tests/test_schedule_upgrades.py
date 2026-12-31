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
    prof = client.get("/api/profile").json()["profile"]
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

    # SCHEDULE-1: Matrix & Board toggle, filter strip, triage alert, responsive table region
    assert 'data-upcoming-view="matrix"' in html
    assert 'data-upcoming-view="board"' in html
    assert 'id="upcoming-filter-chips"' in html
    assert 'id="upcoming-triage-alert"' in html
    assert 'role="region" aria-label="Alastair multi-day scheduling matrix"' in html
    assert "@container matrix-shell (inline-size < 600px)" in css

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


def test_schedule_frontend_helpers_via_node() -> None:
    dom_path = STATIC_DIR / "js" / "dom.js"
    matrix_path = STATIC_DIR / "js" / "views" / "matrix.js"
    wrapup_path = STATIC_DIR / "js" / "modals" / "wrapup.js"
    routine_path = STATIC_DIR / "js" / "views" / "routine.js"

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
        export function openDialog() {{}}
        export function showToast() {{}}
        export function showUndoToast() {{}}
        export function focusIfFinePointer() {{}}
        export function getEffectiveTimezone() {{ return "UTC"; }}
        export function getTimezoneHeaders() {{ return {{}}; }}
        export function checkServerAwake() {{ return Promise.resolve(true); }}
        export function preserveViewportState(_, fn) {{ return fn(); }}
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
          return {{ tagName: "SVG", name }};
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
"""
    res = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"Node schedule helper tests failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
