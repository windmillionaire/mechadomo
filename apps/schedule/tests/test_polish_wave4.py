"""Tests for Wave 4 Schedule polish:
- POLISH-SCHEDULE-1: Printable Daily Focus Card & Emergent Task Sheet (CORE-1)
- POLISH-SCHEDULE-2: Guided Plan energy multipliers, one-tap day_hints, Step 3 warnings
- POLISH-SCHEDULE-3: Slot-level reassignment on Today via POST /api/tasks/reorder time_slot
- POLISH-SCHEDULE-4: Parent / sub-chunk progress rollup & split_task(replace_original=False)
"""

from __future__ import annotations

import json
import re
import subprocess
from datetime import date, timedelta
from pathlib import Path

from conftest import FakeCoachRunner, authed_client

APP_DIR = Path(__file__).resolve().parents[1]
STATIC_DIR = APP_DIR / "app" / "static"


def test_polish_1_settings_print_enabled_and_focus_card_markup(tmp_path: Path) -> None:
    client = authed_client(tmp_path)

    # CORE-1: data_actions.print is now enabled in Settings -> Data & AI
    settings_res = client.get("/api/suite/settings")
    assert settings_res.status_code == 200
    assert settings_res.json()["data_actions"]["print"] is True

    html = client.get("/").text
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    print_js = (STATIC_DIR / "js" / "views" / "print_card.js").read_text(encoding="utf-8")

    assert 'id="today-print-btn"' in html
    assert 'id="today-print-card" class="tb-print-sheet tb-print-only focus-card-sheet"' in html
    assert 'id="print-card-dialog"' in html
    assert 'closedby="any"' in html
    assert 'data-print-card-size="half-page"' in html
    assert 'data-print-card-size="index-3x5"' in html
    assert 'class="panel-container tb-no-print"' in html
    assert "printSection(" in print_js
    assert "#today-print-card" in print_js

    assert "@media print" in css
    assert 'body:not([data-tb-printing-section="true"]) .tab-panel' in css
    assert '.focus-card-sheet[data-card-size="half-page"]' in css
    assert '.focus-card-sheet[data-card-size="index-3x5"]' in css
    # #today-print-card must live outside #tab-today so Ctrl+P / Settings->Print works from any tab
    today_panel_match = re.search(r'<section id="tab-today"[\s\S]*?</section>\s*<!-- Tab 2:', html)
    assert today_panel_match is not None
    assert 'id="today-print-card"' not in today_panel_match.group(0)
    assert re.search(r'<article id="today-print-card"[\s\S]*?</article>\s*</main>', html) is not None


def test_polish_3_today_slot_reassignment_over_reorder(tmp_path: Path) -> None:
    client = authed_client(tmp_path)
    today = client.get("/api/board").json()["today"]

    t1 = client.post(
        "/api/tasks",
        json={"title": "Review slides", "tier": "must", "est_minutes": 30, "scheduled_date": today, "time_slot": "morning"},
    ).json()["task"]
    t2 = client.post(
        "/api/tasks",
        json={"title": "Draft outline", "tier": "should", "est_minutes": 45, "scheduled_date": today, "time_slot": "anytime"},
    ).json()["task"]
    t3 = client.post(
        "/api/tasks",
        json={"title": "Read chapter", "tier": "want", "est_minutes": 25, "scheduled_date": today, "time_slot": "evening"},
    ).json()["task"]

    # Move t1 and t2 into afternoon in explicit order via POST /api/tasks/reorder with time_slot
    reord = client.post(
        "/api/tasks/reorder",
        json={"scheduled_date": today, "time_slot": "afternoon", "ordered_ids": [t2["id"], t1["id"]]},
    )
    assert reord.status_code == 200
    tasks_out = reord.json()["tasks"]
    assert [t["id"] for t in tasks_out] == [t2["id"], t1["id"]]
    assert all(t["time_slot"] == "afternoon" for t in tasks_out)
    # Same-day slot reassignment must NOT increment rollover_count
    assert all(t["rollover_count"] == 0 for t in tasks_out)

    # Move t1 into evening ahead of t3
    reord_ev = client.post(
        "/api/tasks/reorder",
        json={"scheduled_date": today, "time_slot": "evening", "ordered_ids": [t1["id"], t3["id"]]},
    )
    assert reord_ev.status_code == 200
    assert [t["id"] for t in reord_ev.json()["tasks"]] == [t1["id"], t3["id"]]
    assert all(t["time_slot"] == "evening" for t in reord_ev.json()["tasks"])

    board = client.get("/api/board").json()
    by_id = {t["id"]: t for t in board["today_day"]["tasks"]}
    assert by_id[t2["id"]]["time_slot"] == "afternoon"
    assert by_id[t1["id"]]["time_slot"] == "evening"
    assert by_id[t3["id"]]["time_slot"] == "evening"
    assert by_id[t1["id"]]["sort_order"] < by_id[t3["id"]]["sort_order"]


def test_polish_4_parent_subchunk_rollup_capacity_and_proposal_undo(tmp_path: Path) -> None:
    client = authed_client(tmp_path, dev_email="teen@example.com")
    board = client.get("/api/board").json()
    today = board["today"]
    tomorrow = (date.fromisoformat(today) + timedelta(days=1)).isoformat()
    past_day = (date.fromisoformat(today) - timedelta(days=10)).isoformat()

    # Create parent task scheduled Today (120m)
    parent = client.post(
        "/api/tasks",
        json={
            "title": "History Paper",
            "tier": "must",
            "tag": "School",
            "est_minutes": 120,
            "scheduled_date": today,
            "time_slot": "morning",
        },
    ).json()["task"]

    # Split with replace_original=False into 3 chunks across Today, Tomorrow, and Backlog
    split_res = client.post(
        f"/api/tasks/{parent['id']}/split",
        json={
            "replace_original": False,
            "chunks": [
                {"title": "History Paper: Outline", "est_minutes": 30, "scheduled_date": today},
                {"title": "History Paper: Draft", "est_minutes": 50, "scheduled_date": tomorrow},
                {"title": "History Paper: Revise", "est_minutes": 40, "scheduled_date": ""},
            ],
        },
    )
    assert split_res.status_code == 200
    chunks = split_res.json()["tasks"]
    assert len(chunks) == 3
    assert all(c["parent_id"] == parent["id"] for c in chunks)

    # Parent is parked in Backlog so Today does NOT double-count 120m + 30m
    b1 = client.get("/api/board").json()
    assert b1["today_day"]["summary"]["planned_mins"] == 30
    assert parent["id"] not in [t["id"] for t in b1["today_day"]["tasks"]]
    bl_parent = next(t for t in b1["backlog"] if t["id"] == parent["id"])
    assert bl_parent["status"] == "todo"
    assert bl_parent["chunk_progress"] == {
        "done": 0,
        "total": 3,
        "done_mins": 0,
        "total_mins": 120,
        "pct": 0,
    }
    assert len(bl_parent["subtasks"]) == 3
    assert parent["id"] in b1["task_parents"]

    today_chunk = next(t for t in b1["today_day"]["tasks"] if t["id"] == chunks[0]["id"])
    assert today_chunk["parent_summary"]["id"] == parent["id"]
    assert today_chunk["parent_summary"]["title"] == "History Paper"
    assert today_chunk["parent_summary"]["done"] == 0
    assert today_chunk["parent_summary"]["total"] == 3

    # Mark chunk 1 done and move it outside the active date window -> rollup still counts 1/3 accurately!
    assert client.patch(
        f"/api/tasks/{chunks[0]['id']}",
        json={"status": "done", "scheduled_date": past_day},
    ).status_code == 200
    b2 = client.get("/api/board").json()
    bl_parent_2 = next(t for t in b2["backlog"] if t["id"] == parent["id"])
    assert bl_parent_2["chunk_progress"] == {
        "done": 1,
        "total": 3,
        "done_mins": 30,
        "total_mins": 120,
        "pct": 33,
    }
    tmrw_day = next(d for d in b2["days"] if d["date"] == tomorrow)
    tmrw_chunk = next(t for t in tmrw_day["tasks"] if t["id"] == chunks[1]["id"])
    assert tmrw_chunk["parent_summary"]["done"] == 1
    assert tmrw_chunk["parent_summary"]["total"] == 3
    assert tmrw_chunk["parent_summary"]["pct"] == 33

    # Even if parent is marked done (leaving Backlog), task_parents still exposes it for active child links
    assert client.patch(f"/api/tasks/{parent['id']}", json={"status": "done"}).status_code == 200
    b3 = client.get("/api/board").json()
    assert parent["id"] in b3["task_parents"]
    assert b3["task_parents"][parent["id"]]["status"] == "done"

    # User isolation: sibling sees zero of teen's parent rollups
    sibling = authed_client(tmp_path, dev_email="sibling@example.com")
    b_sib = sibling.get("/api/board").json()
    assert b_sib["task_parents"] == {}
    assert sibling.post(
        f"/api/tasks/{parent['id']}/split",
        json={"replace_original": False, "chunks": [{"title": "Sneaky", "est_minutes": 15}]},
    ).status_code == 404

    # Advisor break_down_task with replace_original=False restores parent's scheduled_date on Undo
    reply = f"""Keep parent and split.

```schedule-proposal
{{
  "title": "Split Science Lab",
  "action": "break_down_task",
  "summary": "Splits lab while keeping parent.",
  "payload": {{
    "task_title": "Science Lab",
    "replace_original": false,
    "chunks": [
      {{"title": "Science Lab: Setup", "est_minutes": 20, "scheduled_date": "{today}"}},
      {{"title": "Science Lab: Writeup", "est_minutes": 30, "scheduled_date": "{tomorrow}"}}
    ]
  }}
}}
```
"""
    p_client = authed_client(tmp_path / "prop", runner=FakeCoachRunner([reply]))
    lab = p_client.post(
        "/api/tasks",
        json={"title": "Science Lab", "tier": "must", "est_minutes": 50, "scheduled_date": today},
    ).json()["task"]
    th = p_client.post("/api/advisor/threads", json={"title": "Lab"}).json()["thread"]
    stream = p_client.post("/api/advisor/stream", json={"thread_id": th["id"], "message": "Split lab"})
    done_ev = next(
        json.loads(line[6:])
        for line in stream.text.splitlines()
        if line.startswith("data: ") and '"type": "done"' in line
    )
    prop_id = done_ev["proposals"][0]["id"]
    assert p_client.post("/api/advisor/proposals/apply", json={"proposal_id": prop_id}).status_code == 200
    after_apply = p_client.get("/api/board").json()
    assert any(t["id"] == lab["id"] and t["chunk_progress"]["total"] == 2 for t in after_apply["backlog"])

    assert p_client.post("/api/advisor/proposals/undo", json={"proposal_id": prop_id}).status_code == 200
    after_undo = p_client.get("/api/board").json()
    assert any(t["id"] == lab["id"] and t["scheduled_date"] == today for t in after_undo["today_day"]["tasks"])


def test_polish_wave4_markup_css_touch_targets_and_progress_rules(tmp_path: Path) -> None:
    client = authed_client(tmp_path)
    html = client.get("/").text
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")

    # POLISH-SCHEDULE-2: Step 3 warnings mount & >=44px day_hints apply buttons
    assert 'id="plan-reality-warnings"' in html
    assert re.search(r"\.plan-hint-btn\s*\{[^}]*min-block-size:\s*44px;", css, re.DOTALL)

    # POLISH-SCHEDULE-3: Today slot dock & >=44px tap slot-move controls
    assert 'id="today-slot-dock"' in html
    assert re.search(r"\.today-slot-choice-btn\s*\{[^}]*min-block-size:\s*44px;", css, re.DOTALL)

    # POLISH-SCHEDULE-4: Task dialog parent banner, chunk rollup, split panel, autofill & progress rules
    assert 'id="td-parent-banner"' in html
    assert 'id="td-chunks-section"' in html
    assert 'id="td-split-panel"' in html
    assert 'id="td-split-btn"' in html
    assert 'id="td-split-keep-parent"' in html

    # Modern Web Guidance <progress> rules: separate webkit & moz pseudo-elements, appearance: none
    assert re.search(r"\.chunk-progress-bar\s*\{[^}]*appearance:\s*none;", css, re.DOTALL)
    assert ".chunk-progress-bar::-webkit-progress-value" in css
    assert ".chunk-progress-bar::-moz-progress-bar" in css
    assert "::-webkit-progress-value," not in css

    # iOS anti-zoom compliance on dynamic split inputs
    assert re.search(r"\.td-split-title-input\s*\{[^}]*font-size:\s*1rem;", css, re.DOTALL)
    assert re.search(r"\.td-split-mins-input\s*\{[^}]*font-size:\s*1rem;", css, re.DOTALL)


def test_polish_wave4_frontend_helpers_via_node() -> None:
    plan_path = STATIC_DIR / "js" / "views" / "plan.js"
    print_path = STATIC_DIR / "js" / "views" / "print_card.js"
    tasks_path = STATIC_DIR / "js" / "tasks.js"
    api_path = STATIC_DIR / "js" / "api.js"
    chunks_path = STATIC_DIR / "js" / "chunks.js"
    dialogs_path = STATIC_DIR / "js" / "modals" / "dialogs.js"
    state_path = STATIC_DIR / "js" / "state.js"

    script = f"""
import assert from "node:assert/strict";
import {{ registerHooks }} from "node:module";
import {{ pathToFileURL }} from "node:url";

const printCalls = [];
registerHooks({{
  resolve(specifier, context, nextResolve) {{
    if (specifier === "toolbox-ui") {{
      return {{ shortCircuit: true, url: "data:text/javascript," + encodeURIComponent(`
        export function ariaNotify() {{}}
        export function attachAutofillPane() {{ return {{ reset() {{}}, setMode() {{}} }}; }}
        export function closeDialog() {{}}
        export function openDialog() {{}}
        export function showToast() {{}}
        export function showUndoToast() {{}}
        export function getEffectiveTimezone() {{ return "UTC"; }}
        export function getTimezoneHeaders() {{ return {{}}; }}
        export function checkServerAwake() {{ return Promise.resolve(true); }}
        export function createOfflineQueue() {{
          return {{
            setUserScope() {{}},
            list() {{ return Promise.resolve([...(globalThis.__TEST_OFFLINE_OPS__ || [])]); }},
            enqueue() {{ return Promise.resolve(); }},
            remove(ids) {{
              globalThis.__TEST_OFFLINE_REMOVED__.push(...ids);
              globalThis.__TEST_OFFLINE_OPS__ = (globalThis.__TEST_OFFLINE_OPS__ || []).filter((o) => !ids.includes(o.client_id));
              return Promise.resolve();
            }},
          }};
        }}
        export function printSection(sel, opts) {{
          globalThis.__PRINT_CALLS__.push({{ sel, opts }});
          return true;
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
          const el = globalThis.document.createElement("svg");
          el.setAttribute("data-icon", name);
          return el;
        }}
      `) }};
    }}
    return nextResolve(specifier, context);
  }},
}});

globalThis.__PRINT_CALLS__ = printCalls;
globalThis.__TEST_OFFLINE_OPS__ = [];
globalThis.__TEST_OFFLINE_REMOVED__ = [];

class MiniNode {{
  constructor(tag) {{
    this.tagName = tag.toUpperCase();
    this.className = "";
    this.textContent = "";
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.dataset = {{}};
    this.attrs = new Map();
    this.listeners = new Map();
    this.children = [];
    this.hidden = false;
    this.open = false;
  }}
  setAttribute(k, v) {{ this.attrs.set(k, String(v)); }}
  getAttribute(k) {{ return this.attrs.get(k) ?? null; }}
  removeAttribute(k) {{ this.attrs.delete(k); }}
  focus() {{}}
  addEventListener(type, fn) {{
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }}
  dispatch(type, extra = {{}}) {{
    let defaultPrevented = false;
    const ev = {{
      type,
      target: this,
      isComposing: false,
      preventDefault() {{ defaultPrevented = true; }},
      get defaultPrevented() {{ return defaultPrevented; }},
      ...extra,
    }};
    for (const fn of this.listeners.get(type) || []) fn(ev);
    return ev;
  }}
  append(...nodes) {{
    for (const n of nodes) {{
      if (n !== null && n !== undefined) this.children.push(n);
    }}
  }}
  replaceChildren(...nodes) {{
    this.children = [];
    this.append(...nodes);
  }}
  allText() {{
    let out = this.textContent || "";
    for (const c of this.children) {{
      if (typeof c === "string") out += c;
      else if (c && typeof c.allText === "function") out += " " + c.allText();
    }}
    return out;
  }}
  findAll(pred) {{
    const out = [];
    const walk = (node) => {{
      for (const ch of node.children) {{
        if (ch && typeof ch === "object") {{
          if (pred(ch)) out.push(ch);
          if (Array.isArray(ch.children)) walk(ch);
        }}
      }}
    }};
    walk(this);
    return out;
  }}
}}

const elementsById = new Map();
globalThis.document = {{
  createElement: (tag) => new MiniNode(tag),
  createTextNode: (txt) => ({{ tagName: "#TEXT", textContent: String(txt), children: [], allText: () => String(txt) }}),
  getElementById: (id) => elementsById.get(id) || null,
  querySelectorAll: () => [],
}};

const stateMod = await import(pathToFileURL({json.dumps(str(state_path))}).href);
const planMod = await import(pathToFileURL({json.dumps(str(plan_path))}).href);
const printMod = await import(pathToFileURL({json.dumps(str(print_path))}).href);
const tasksMod = await import(pathToFileURL({json.dumps(str(tasks_path))}).href);
const apiMod = await import(pathToFileURL({json.dumps(str(api_path))}).href);
const chunksMod = await import(pathToFileURL({json.dumps(str(chunks_path))}).href);
const dialogsMod = await import(pathToFileURL({json.dumps(str(dialogs_path))}).href);

const {{ state, appHooks }} = stateMod;

// 1. POLISH-SCHEDULE-1: calcTimeBubbles, buildFocusCardModel, renderFocusCardMarkup & printSection()
assert.deepEqual(printMod.calcTimeBubbles(15), {{ count: 1, overflow: 0, totalBlocks: 1 }});
assert.deepEqual(printMod.calcTimeBubbles(45), {{ count: 3, overflow: 0, totalBlocks: 3 }});
assert.deepEqual(printMod.calcTimeBubbles(50), {{ count: 4, overflow: 0, totalBlocks: 4 }});
assert.deepEqual(printMod.calcTimeBubbles(300), {{ count: 16, overflow: 4, totalBlocks: 20 }});

const sampleToday = {{
  date: "2026-12-30",
  capacity: {{ usable_mins: 192, raw_mins: 240, is_off: false, energy: "normal", anchors: ["Dentist 3pm"], note: "Focus AM" }},
  summary: {{ planned_mins: 75, done_mins: 30, total_mins: 105 }},
  tasks: [
    {{ id: "a", title: "Finish lab", tier: "must", est_minutes: 45, time_slot: "morning", status: "todo", sort_order: 10, parent_summary: {{ id: "p1", title: "Bio Lab", done: 1, total: 3 }} }},
    {{ id: "b", title: "Guitar", tier: "want", est_minutes: 30, time_slot: "evening", status: "todo", sort_order: 20 }},
    {{ id: "c", title: "Inbox", tier: "should", est_minutes: 30, time_slot: "morning", status: "done", sort_order: 5 }},
  ],
}};

const halfModel = printMod.buildFocusCardModel(sampleToday, {{ size: "half-page", activePreset: {{ name: "School Week" }}, todayIso: "2026-12-30" }});
assert.equal(halfModel.emergedRows, 6);
assert.equal(halfModel.emergedBubblesPerRow, 4);
assert.equal(halfModel.openTasks.length, 2);

const cardModel = printMod.buildFocusCardModel(sampleToday, {{ size: "index-3x5", activePreset: {{ name: "School Week" }}, todayIso: "2026-12-30" }});
assert.equal(cardModel.emergedRows, 3);
assert.equal(cardModel.emergedBubblesPerRow, 3);

const printTarget = new MiniNode("article");
elementsById.set("today-print-card", printTarget);
state.today = "2026-12-30";
state.todayDay = sampleToday;
state.activePreset = {{ name: "School Week", buffer_pct: 20, weekday_mins: {{ "0": 240, "1": 240, "2": 240, "3": 240, "4": 180, "5": 240, "6": 240 }} }};
state.printCardSize = "half-page";

printMod.renderFocusCardMarkup(printTarget, sampleToday, {{ size: "half-page", activePreset: state.activePreset, todayIso: "2026-12-30" }});
const renderedText = printTarget.allText();
assert.ok(renderedText.includes("Emerged Today"));
assert.ok(renderedText.includes("Finish lab"));
assert.ok(renderedText.includes("Bio Lab (1/3)"));
assert.ok(printTarget.findAll((n) => n.className.includes("fc-bubble")).length >= 6);
assert.ok(printTarget.findAll((n) => n.className.includes("tb-print-cols-2")).length === 1);

assert.equal(printMod.printTodayFocusCard(), true);
assert.equal(printCalls.length, 1);
assert.equal(printCalls[0].sel, "#today-print-card");

// 2. POLISH-SCHEDULE-2: effectivePlanDayUsableMins energy multipliers, day_hints toggle, Step 3 warnings
state.profile = {{ buffer_pct: 20, default_daily_mins: 240 }};
state.days = [
  {{ date: "2026-12-30", capacity: {{ raw_mins: 240, is_override: false, energy: "normal" }}, setting: {{ anchors: ["Standup 9am"] }} }},
  {{ date: "2026-12-31", capacity: {{ raw_mins: 180, is_override: true, energy: "normal" }}, setting: {{ anchors: [] }} }},
];
state.plan.dayOverrides = {{}};

assert.equal(planMod.effectivePlanDayUsableMins("2026-12-30"), 192);
state.plan.dayOverrides["2026-12-30"] = {{ energy: "light" }};
assert.equal(planMod.effectivePlanDayUsableMins("2026-12-30"), 144); // 240 * 0.75 * 0.8
state.plan.dayOverrides["2026-12-30"] = {{ energy: "high" }};
assert.equal(planMod.effectivePlanDayUsableMins("2026-12-30"), 221); // round(round(240 * 1.15) * 0.8)
// Explicit override ignores energy multiplier (matching Python compute_day_capacity)
state.plan.dayOverrides["2026-12-31"] = {{ energy: "light" }};
assert.equal(planMod.effectivePlanDayUsableMins("2026-12-31"), 144); // 180 * 0.8
// Day off returns 0
state.plan.dayOverrides["2026-12-30"] = {{ available_mins: 0, energy: "high" }};
assert.equal(planMod.effectivePlanDayUsableMins("2026-12-30"), 0);

// day_hints one-tap apply + remove preserves existing anchors and handles energy cleanly
const overrides = {{}};
const hint = {{ date: "2026-12-30", anchor: "Dentist 3pm", suggested_energy: "light" }};
assert.equal(planMod.isPlanDayHintApplied(hint, overrides, state.days), false);
const rApply = planMod.togglePlanDayHint(hint, overrides, state.days);
assert.equal(rApply.applied, true);
assert.deepEqual(overrides["2026-12-30"].anchors, ["Standup 9am", "Dentist 3pm"]);
assert.equal(overrides["2026-12-30"].energy, "light");
assert.equal(planMod.isPlanDayHintApplied(hint, overrides, state.days), true);

// Idempotent forceApply does not duplicate anchor
planMod.togglePlanDayHint(hint, overrides, state.days, {{ forceApply: true }});
assert.deepEqual(overrides["2026-12-30"].anchors, ["Standup 9am", "Dentist 3pm"]);

// Second toggle removes hint anchor & restores energy
const rRemove = planMod.togglePlanDayHint(hint, overrides, state.days);
assert.equal(rRemove.applied, false);
assert.deepEqual(overrides["2026-12-30"].anchors, ["Standup 9am"]);
assert.equal(overrides["2026-12-30"].energy, undefined);

// Step 3 analyze_horizon() tight_deadlines & big_tasks warnings (reactive to included flag)
const step3Tasks = [
  {{ draft_id: "d1", title: "History Essay", est_minutes: 110, due_date: "2026-12-31", included: true }},
  {{ draft_id: "d2", title: "Quick Email", est_minutes: 20, due_date: "2026-12-30", included: true }},
  {{ draft_id: "d3", title: "Excluded Big Task", est_minutes: 90, due_date: "2026-12-30", included: false }},
  {{ draft_id: "d4", title: "Future Project", est_minutes: 60, due_date: "2027-01-10", included: true }},
];
const w1 = planMod.computeStep3Warnings(
  {{ days: [{{ date: "2026-12-30" }}, {{ date: "2026-12-31" }}] }},
  step3Tasks,
  ["2026-12-30", "2026-12-31"],
);
assert.deepEqual(w1.tightDeadlines.map((x) => x.title), ["Quick Email", "History Essay"]);
assert.deepEqual(w1.bigTasks.map((x) => x.title), ["History Essay"]);

// Fallback to analysis arrays when tasks list is empty
const wFallback = planMod.computeStep3Warnings(
  {{
    days: [{{ date: "2026-12-30" }}],
    tight_deadlines: [{{ title: "Fallback Due", due_date: "2026-12-30", est_minutes: 30 }}],
    big_tasks: [{{ title: "Fallback Big", est_minutes: 95 }}],
  }},
  [],
);
assert.equal(wFallback.tightDeadlines.length, 1);
assert.equal(wFallback.bigTasks.length, 1);

// 3. POLISH-SCHEDULE-3: buildSlotReorderPayload constructs exact POST /api/tasks/reorder time_slot payload
const dayTasks = [
  {{ id: "t1", status: "todo", time_slot: "morning" }},
  {{ id: "t2", status: "todo", time_slot: "afternoon" }},
  {{ id: "t3", status: "todo", time_slot: "afternoon" }},
  {{ id: "t4", status: "done", time_slot: "afternoon" }},
];
assert.deepEqual(
  tasksMod.buildSlotReorderPayload("2026-12-30", dayTasks, "t1", "afternoon"),
  {{ scheduled_date: "2026-12-30", time_slot: "afternoon", ordered_ids: ["t2", "t3", "t1"] }},
);
assert.deepEqual(
  tasksMod.buildSlotReorderPayload("2026-12-30", dayTasks, "t1", "afternoon", "t3"),
  {{ scheduled_date: "2026-12-30", time_slot: "afternoon", ordered_ids: ["t2", "t1", "t3"] }},
);
assert.deepEqual(
  tasksMod.buildSlotReorderPayload("2026-12-30", dayTasks, "t1", "evening"),
  {{ scheduled_date: "2026-12-30", time_slot: "evening", ordered_ids: ["t1"] }},
);

// 4. POLISH-SCHEDULE-4: chunk rollup formatting, summary math, Enter key handling & td-date/slot sync
assert.equal(chunksMod.formatChunkProgressLabel({{ done: 2, total: 4 }}), "2/4 chunks done");
assert.equal(chunksMod.formatChunkProgressLabel({{ done: 1, total: 1 }}), "1/1 chunk done");
assert.deepEqual(
  chunksMod.summarizeSubtaskRollup([
    {{ status: "done", est_minutes: 25 }},
    {{ status: "todo", est_minutes: 35 }},
    {{ status: "done", est_minutes: 40 }},
  ]),
  {{ done: 2, total: 3, done_mins: 65, total_mins: 100, pct: 67 }},
);

// Verify applyTaskSplitPanel syncs #td-date & #td-slot when keepParent parks parent in Backlog,
// and Enter inside split / add-subchunk inputs prevents accidental #task-dialog-form submission.
const fetchCalls = [];
globalThis.fetch = async (url, init) => {{
  fetchCalls.push({{ url: String(url), method: init?.method || "GET", body: init?.body ? JSON.parse(init.body) : null }});
  return {{
    ok: true,
    status: 200,
    headers: {{ get: () => "application/json" }},
    json: async () => ({{ ok: true, tasks: [] }}),
  }};
}};

for (const id of [
  "task-dialog", "task-dialog-title", "td-id", "td-title", "td-tier", "td-mins",
  "td-date", "td-slot", "td-effort", "td-due", "td-notes",
  "td-delete-btn", "td-split-ai-btn", "td-split-btn", "td-parent-banner",
  "td-chunks-section", "td-split-panel", "td-split-rows", "td-split-keep-parent", "td-split-apply-btn",
]) {{
  elementsById.set(id, new MiniNode("div"));
}}
const parentTask = {{
  id: "tsk_parent",
  title: "History Paper",
  tier: "must",
  tag: "School",
  effort: "deep",
  est_minutes: 90,
  due_date: "",
  scheduled_date: "2026-12-30",
  time_slot: "morning",
  status: "todo",
}};
state.todayDay = {{ date: "2026-12-30", tasks: [parentTask] }};
state.days = [state.todayDay];
state.backlog = [];
state.taskParents = {{}};

appHooks.loadBoard = async () => {{
  const parked = {{
    ...parentTask,
    scheduled_date: "",
    time_slot: "anytime",
    chunk_progress: {{ done: 0, total: 2, done_mins: 0, total_mins: 90, pct: 0 }},
    subtasks: [
      {{ id: "c1", title: "History Paper: part 1", status: "todo", est_minutes: 35, scheduled_date: "2026-12-30", time_slot: "morning", tier: "must" }},
      {{ id: "c2", title: "History Paper: part 2", status: "todo", est_minutes: 55, scheduled_date: "2026-12-31", time_slot: "anytime", tier: "must" }},
    ],
  }};
  state.todayDay = {{ date: "2026-12-30", tasks: [] }};
  state.days = [state.todayDay];
  state.backlog = [parked];
  state.taskParents = {{ [parked.id]: parked }};
}};

dialogsMod.openTaskDialog(parentTask);
assert.equal(elementsById.get("td-date").value, "2026-12-30");
assert.equal(elementsById.get("td-slot").value, "morning");

dialogsMod.openTaskSplitPanel();
const splitInputs = elementsById.get("td-split-rows").findAll((n) => n.className.includes("td-split-title-input"));
assert.equal(splitInputs.length, 2);

// IME composing Enter is ignored
const imeSplitEv = splitInputs[0].dispatch("keydown", {{ key: "Enter", isComposing: true }});
assert.equal(imeSplitEv.defaultPrevented, false);
assert.equal(fetchCalls.length, 0);

// Non-composing Enter prevents form submit and triggers split
const enterSplitEv = splitInputs[0].dispatch("keydown", {{ key: "Enter", isComposing: false }});
assert.equal(enterSplitEv.defaultPrevented, true);
await new Promise((r) => setTimeout(r, 10));
assert.equal(fetchCalls.length, 1);
assert.equal(fetchCalls[0].url, "/api/tasks/tsk_parent/split");
assert.equal(fetchCalls[0].body.replace_original, false);

// #td-date and #td-slot synced to parked parent's Backlog state so Save won't double-count!
assert.equal(elementsById.get("td-date").value, "");
assert.equal(elementsById.get("td-slot").value, "anytime");

// Enter inside inline Add sub-chunk input prevents form submit and POSTs child task
const addInputs = elementsById.get("td-chunks-section").findAll((n) => n.className.includes("td-split-title-input"));
assert.equal(addInputs.length, 1);
addInputs[0].value = "Final proofread";
const enterAddEv = addInputs[0].dispatch("keydown", {{ key: "Enter", isComposing: false }});
assert.equal(enterAddEv.defaultPrevented, true);
await new Promise((r) => setTimeout(r, 10));
assert.equal(fetchCalls.length, 2);
assert.equal(fetchCalls[1].url, "/api/tasks");
assert.equal(fetchCalls[1].body.parent_id, "tsk_parent");
assert.equal(fetchCalls[1].body.title, "Final proofread");

// 5. SCHEDULE-4: flushOfflineQueue accepts {{ ok: true, tasks: [...] }} from /api/tasks/reorder without deadlocking
const queueFetches = [];
let loadBoardCount = 0;
appHooks.loadBoard = async () => {{ loadBoardCount += 1; }};
globalThis.__TEST_OFFLINE_OPS__ = [
  {{ client_id: "op_reorder", user_scope: "u1", payload: {{ method: "POST", url: "/api/tasks/reorder", body: {{ scheduled_date: "2026-12-30", time_slot: "evening", ordered_ids: ["qa_1"] }} }} }},
  {{ client_id: "op_patch", user_scope: "u1", payload: {{ method: "PATCH", url: "/api/tasks/qa_1", body: {{ status: "done" }} }} }},
];
globalThis.__TEST_OFFLINE_REMOVED__ = [];
globalThis.fetch = async (url, init) => {{
  queueFetches.push(String(url));
  const payload = String(url).includes("/reorder")
    ? {{ ok: true, tasks: [{{ id: "tsk_real_1", time_slot: "evening" }}] }}
    : {{ task: {{ id: "tsk_real_1", status: "done" }} }};
  return {{
    ok: true,
    status: 200,
    headers: {{ get: (h) => (String(h).toLowerCase() === "content-type" ? "application/json" : null) }},
    json: async () => payload,
  }};
}};
const flushed = await apiMod.flushOfflineQueue();
assert.equal(flushed, true);
assert.deepEqual(globalThis.__TEST_OFFLINE_REMOVED__, ["op_reorder", "op_patch"]);
assert.equal(globalThis.__TEST_OFFLINE_OPS__.length, 0);
assert.equal(loadBoardCount, 1);

// Non-acked response stops replay without deleting the queued item
globalThis.__TEST_OFFLINE_OPS__ = [
  {{ client_id: "op_unacked", user_scope: "u1", payload: {{ method: "POST", url: "/api/tasks/reorder", body: {{}} }} }},
];
globalThis.__TEST_OFFLINE_REMOVED__ = [];
globalThis.fetch = async () => ({{
  ok: true,
  status: 200,
  headers: {{ get: (h) => (String(h).toLowerCase() === "content-type" ? "application/json" : null) }},
  json: async () => ({{ ok: false }}),
}});
const flushedUnacked = await apiMod.flushOfflineQueue();
assert.equal(flushedUnacked, false);
assert.deepEqual(globalThis.__TEST_OFFLINE_REMOVED__, []);
assert.equal(globalThis.__TEST_OFFLINE_OPS__.length, 1);

// 6. Bonus fix (a): runPlanRealityCheck auto-parses when only Backlog items are selected in Step 2
for (const id of [
  "plan-brain-dump", "plan-parse-btn", "plan-parse-status", "plan-to-step3-btn",
  "plan-backlog-pull", "plan-backlog-checks", "plan-day-hints", "plan-candidates-list",
  "plan-reality-headline", "plan-reality-badge", "plan-reality-numbers", "plan-reality-gap",
  "plan-reality-observation", "plan-reality-suggestions", "plan-reality-warnings", "plan-reality-list",
  "plan-reality-bar", "plan-reality-fill-must", "plan-reality-fill-should", "plan-reality-fill-want",
  "plan-mobile-step-eyebrow", "plan-step-1", "plan-step-2", "plan-step-3", "plan-step-4",
]) {{
  elementsById.set(id, new MiniNode("div"));
}}
elementsById.get("plan-brain-dump").value = "";
state.plan.sessionId = "pln_bl_only";
state.plan.step = 2;
state.plan.tasks = [];
state.plan.dumpFile = null;
state.plan.selectedBacklogIds = new Set(["tsk_bl_1"]);
const planCalls = [];
globalThis.fetch = async (url, init) => {{
  const body = init?.body ? JSON.parse(init.body) : null;
  planCalls.push({{ url: String(url), body }});
  if (String(url).endsWith("/parse")) {{
    return {{
      ok: true,
      status: 200,
      headers: {{ get: (h) => (String(h).toLowerCase() === "content-type" ? "application/json" : null) }},
      json: async () => ({{
        tasks: [{{ draft_id: "bl_tsk_bl_1", existing_task_id: "tsk_bl_1", title: "Pulled Backlog Item", tier: "should", est_minutes: 30, included: true }}],
        day_hints: [],
      }}),
    }};
  }}
  return {{
    ok: true,
    status: 200,
    headers: {{ get: (h) => (String(h).toLowerCase() === "content-type" ? "application/json" : null) }},
    json: async () => ({{
      analysis: {{ total_free_mins: 180, total_candidate_mins: 30, days: [{{ date: "2026-12-30" }}] }},
      reality_note: {{ headline: "Fits easily", observation: "Plenty of room.", suggestions: [] }},
    }}),
  }};
}};
await planMod.runPlanRealityCheck();
assert.equal(planCalls.length, 2);
assert.equal(planCalls[0].url, "/api/plan/sessions/pln_bl_only/parse");
assert.deepEqual(planCalls[0].body.include_backlog_ids, ["tsk_bl_1"]);
assert.equal(planCalls[1].url, "/api/plan/sessions/pln_bl_only/reality-check");
assert.equal(planCalls[1].body.tasks.length, 1);
assert.equal(planCalls[1].body.tasks[0].existing_task_id, "tsk_bl_1");
assert.equal(state.plan.step, 3);
"""
    res = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"Node Wave 4 helper tests failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
