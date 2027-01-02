"""Tests for TRAVEL-1 (Matrix & Consensus Sort), TRAVEL-2 (3x5 Day Spread), and TRAVEL-3 (Offline Show Card & Bifold Print)."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from app.main import create_travel_app

APP_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = APP_ROOT.parents[1]
STATIC_DIR = APP_ROOT / "app" / "static"
TOOLBOX_UI_JS = REPO_ROOT / "packages" / "toolbox-core" / "toolbox_core" / "ui" / "static" / "ui.js"


def _run_node_module_test(script_body: str) -> None:
    """Run an ES module test snippet in Node with 'toolbox-ui' mapped to the real shared ui.js."""
    loader_src = f"""
export async function resolve(specifier, context, nextResolve) {{
  if (specifier === "toolbox-ui") {{
    return {{ url: {json.dumps(TOOLBOX_UI_JS.as_uri())}, shortCircuit: true }};
  }}
  return nextResolve(specifier, context);
}}
"""
    loader_url = "data:text/javascript," + subprocess.list2cmdline([""])[:0] + ""
    del loader_url
    from urllib.parse import quote

    hook_data_url = "data:text/javascript;charset=utf-8," + quote(loader_src)
    bootstrap = f"""
import {{ register }} from "node:module";
register({json.dumps(hook_data_url)});
{script_body}
"""
    res = subprocess.run(
        ["node", "--input-type=module", "-e", bootstrap],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=20,
    )
    assert res.returncode == 0, f"Node test failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"


def test_travel3_local_address_persistence_extraction_templates_and_offline_plan(
    make_settings, sign_in_client, fake_runner, fake_extractor, csrf_headers
) -> None:
    from app.extractor import (
        normalize_extracted_decision,
        normalize_extracted_schedule,
        normalize_prefilled_decision,
    )
    from app.templates import normalize_artifact_payload, normalize_plan_updates_payload

    # 1. Extractor normalizers preserve & trim local_address
    norm_s = normalize_extracted_schedule({
        "title": "Kikunoi Roan",
        "day_date": "2027-10-14",
        "start_time": "19:30",
        "time_slot": "dinner",
        "category": "food",
        "booking_status": "booked",
        "address": "118 Nabeyacho, Nakagyo Ward, Kyoto",
        "local_address": "  〒604-8013 京都市中京区木屋町通四条上ル鍋屋町118  ",
        "confirmation_code": "KIK2049",
    })
    assert norm_s["local_address"] == "〒604-8013 京都市中京区木屋町通四条上ル鍋屋町118"

    norm_d = normalize_extracted_decision({
        "title": "The Shinmonzen",
        "summary": "4 nights Oct 14–18",
        "booking_status": "booked",
        "confirmation_code": "KYT84921",
        "address": "235 Nishinocho, Higashiyama Ward, Kyoto",
        "local_address": "〒605-0082 京都市東山区新門前通西之町235",
    })
    assert norm_d["local_address"] == "〒605-0082 京都市東山区新門前通西之町235"

    norm_pf = normalize_prefilled_decision(
        {
            "title": "The Shinmonzen",
            "summary": "Kyoto riverside boutique stay",
            "leg_id": "",
            "leg_name": "Kyoto",
            "booking_status": "booked",
            "local_address": "〒605-0082 京都市東山区新門前通西之町235",
        },
        legs=[{"id": "leg-kyoto", "name": "Kyoto"}],
    )
    assert norm_pf["leg_id"] == "leg-kyoto"
    assert norm_pf["local_address"] == "〒605-0082 京都市東山区新門前通西之町235"

    # 2. Artifact template normalizers preserve local_address across stay, activity, and day_plan_proposal
    _, _, _, _, stay_data = normalize_artifact_payload({
        "template_type": "stay_comparison",
        "title": "Kyoto Stays",
        "options": [{
            "id": "stay-shin",
            "name": "The Shinmonzen",
            "address": "235 Nishinocho, Kyoto",
            "local_address": "〒605-0082 京都市東山区新門前通西之町235",
            "nightly_rate": 420,
        }],
    })
    assert stay_data["options"][0]["local_address"] == "〒605-0082 京都市東山区新門前通西之町235"

    _, _, _, _, act_data = normalize_artifact_payload({
        "template_type": "activity_food_shortlist",
        "title": "Kyoto Food",
        "options": [{
            "id": "act-kik",
            "name": "Kikunoi Roan",
            "category": "food",
            "address": "118 Nabeyacho, Kyoto",
            "local_address": "〒604-8013 京都市中京区鍋屋町118",
        }],
    })
    assert act_data["options"][0]["local_address"] == "〒604-8013 京都市中京区鍋屋町118"

    _, _, _, _, prop_data = normalize_artifact_payload({
        "template_type": "day_plan_proposal",
        "title": "Kyoto Day 1",
        "days": [{
            "id": "d1",
            "day_date": "2027-10-14",
            "day_index": 1,
            "leg_name": "Kyoto",
            "blocks": [{
                "id": "b1",
                "time_slot": "dinner",
                "start_time": "19:30",
                "title": "Kikunoi Roan",
                "address": "118 Nabeyacho, Kyoto",
                "local_address": "〒604-8013 京都市中京区鍋屋町118",
            }],
        }],
    })
    assert prop_data["days"][0]["blocks"][0]["local_address"] == "〒604-8013 京都市中京区鍋屋町118"

    # 3. plan_updates normalization carries local_address on both decisions and schedule_items
    plan_upd = normalize_plan_updates_payload({
        "decisions": [{
            "stage": "accommodations",
            "title": "The Shinmonzen",
            "address": "235 Nishinocho, Kyoto",
            "local_address": "〒605-0082 京都市東山区新門前通西之町235",
        }],
        "schedule_items": [{
            "title": "Kikunoi Roan",
            "day_date": "2027-10-14",
            "time_slot": "dinner",
            "local_address": "〒604-8013 京都市中京区鍋屋町118",
        }],
    })
    assert plan_upd is not None
    assert plan_upd["decisions"][0]["details"]["local_address"] == "〒605-0082 京都市東山区新門前通西之町235"
    assert plan_upd["schedule_items"][0]["local_address"] == "〒604-8013 京都市中京区鍋屋町118"

    # 4. Full HTTP API integration: create/patch schedule item, lock stay decision, apply proposal, inspect /plan
    cfg = make_settings()
    app = create_travel_app(cfg, runner=fake_runner, extractor=fake_extractor)
    admin = sign_in_client(app, cfg, "admin@example.com", "Alex", "admin")

    trip = admin.post(
        "/api/trips",
        headers=csrf_headers,
        json={
            "title": "Japan Autumn 2027",
            "legs": [{
                "name": "Kyoto",
                "country": "Japan",
                "start_date": "2027-10-14",
                "end_date": "2027-10-17",
                "nights": 3,
            }],
        },
    ).json()["trip"]
    tid = trip["id"]
    leg_id = admin.get(f"/api/trips/{tid}").json()["legs"][0]["id"]

    # Create stay decision with details.local_address
    dec_res = admin.post(
        f"/api/trips/{tid}/decisions",
        headers=csrf_headers,
        json={
            "stage": "accommodations",
            "leg_id": leg_id,
            "title": "The Shinmonzen",
            "summary": "Check-in 15:00",
            "booking_status": "booked",
            "confirmation_code": "KYT84921",
            "details": {
                "address": "235 Nishinocho, Higashiyama Ward, Kyoto",
                "local_address": "〒605-0082 京都市東山区新門前通西之町235",
            },
        },
    )
    assert dec_res.status_code == 200
    dec_id = dec_res.json()["decision"]["id"]
    assert dec_res.json()["decision"]["details"]["local_address"] == "〒605-0082 京都市東山区新門前通西之町235"

    # Create schedule item with local_address, then PATCH local_address + time_slot (as TRAVEL-2 Spread move does!)
    item_res = admin.post(
        f"/api/trips/{tid}/schedule/items",
        headers=csrf_headers,
        json={
            "title": "Kikunoi Roan",
            "leg_id": leg_id,
            "day_date": "2027-10-14",
            "time_slot": "dinner",
            "start_time": "19:30",
            "category": "food",
            "booking_status": "booked",
            "confirmation_code": "KIK2049",
            "address": "118 Nabeyacho, Kyoto",
            "local_address": "〒604-8013 京都市中京区鍋屋町118",
        },
    )
    assert item_res.status_code == 200
    item_id = item_res.json()["item"]["id"]
    assert item_res.json()["item"]["local_address"] == "〒604-8013 京都市中京区鍋屋町118"

    patched_item = admin.patch(
        f"/api/trips/{tid}/schedule/items/{item_id}",
        headers=csrf_headers,
        json={
            "day_date": "2027-10-15",
            "time_slot": "evening",
            "local_address": "〒604-8013 京都市中京区木屋町通四条上ル鍋屋町118",
        },
    )
    assert patched_item.status_code == 200
    assert patched_item.json()["item"]["day_date"] == "2027-10-15"
    assert patched_item.json()["item"]["time_slot"] == "evening"
    assert patched_item.json()["item"]["local_address"] == "〒604-8013 京都市中京区木屋町通四条上ル鍋屋町118"

    # Apply day_plan_proposal carries local_address
    prop_art = admin.post(
        f"/api/trips/{tid}/artifacts",
        headers=csrf_headers,
        json={
            "template_type": "day_plan_proposal",
            "stage": "schedule",
            "title": "Kyoto Proposal",
            "data": prop_data,
        },
    ).json()["artifact"]
    applied = admin.post(
        f"/api/trips/{tid}/schedule/apply-proposal",
        headers=csrf_headers,
        json={"artifact_id": prop_art["id"], "replace_unbooked": False},
    )
    assert applied.status_code == 200
    assert any(
        it["day_date"] == "2027-10-14" and it["local_address"] == "〒604-8013 京都市中京区鍋屋町118"
        for it in applied.json()["schedule_items"]
    )

    # /api/trips/{tid}/plan includes local_address on stays and schedule items (100% cache-backed for offline /plan)
    plan = admin.get(f"/api/trips/{tid}/plan").json()
    stay_in_plan = next(s for s in plan["decisions"]["accommodations"] if s["id"] == dec_id)
    assert stay_in_plan["details"]["local_address"] == "〒605-0082 京都市東山区新門前通西之町235"
    day2 = next(d for d in plan["days"] if d["day_date"] == "2027-10-15")
    kik_item = next(it for it in day2["items"] if it["id"] == item_id)
    assert kik_item["local_address"] == "〒604-8013 京都市中京区木屋町通四条上ル鍋屋町118"

    # /plan HTML exposes native Show Card dialog & Bifold print button
    plan_html = admin.get(f"/plan/{tid}").text
    assert 'id="plan-show-card-dialog"' in plan_html
    assert 'closedby="any"' in plan_html
    assert 'id="print-bifold-btn"' in plan_html


def test_travel_js_helpers_matrix_spread_and_show_card_in_node() -> None:
    """Exercise TRAVEL-1, TRAVEL-2, and TRAVEL-3 pure JS helpers directly under Node."""
    boards_uri = (STATIC_DIR / "boards.js").as_uri()
    schedule_uri = (STATIC_DIR / "schedule.js").as_uri()
    utils_uri = (STATIC_DIR / "travel_utils.js").as_uri()

    script = f"""
import assert from "node:assert/strict";
const boards = await import({json.dumps(boards_uri)});
const schedule = await import({json.dumps(schedule_uri)});
const utils = await import({json.dumps(utils_uri)});

// ── TRAVEL-1: Consensus, Price/Duration Parsing & Matrix Sort ──────────
const approvalsByOpt = new Map([
  ["flt-ana", [
    {{ user_email: "a@example.com", user_name: "Maya", vote: "yes" }},
    {{ user_email: "b@example.com", user_name: "Devon", vote: "yes" }},
    {{ user_email: "c@example.com", user_name: "Priya", vote: "yes" }},
  ]],
  ["flt-jal", [
    {{ user_email: "a@example.com", user_name: "Maya", vote: "yes" }},
    {{ user_email: "b@example.com", user_name: "Devon", vote: "maybe" }},
  ]],
  ["flt-ac", [
    {{ user_email: "a@example.com", user_name: "Maya", vote: "yes" }},
    {{ user_email: "b@example.com", user_name: "Devon", vote: "yes" }},
    {{ user_email: "c@example.com", user_name: "Priya", vote: "yes" }},
    {{ user_email: "d@example.com", user_name: "Sam", vote: "no" }},
  ]],
]);

const flights = [
  {{ id: "flt-jal", route_label: "JFK → HND", duration: "14h 15m", estimated_price: 1295 }},
  {{ id: "flt-ac", route_label: "EWR → YYZ → HND", duration: "17h 55m", estimated_price: 940 }},
  {{ id: "flt-ana", route_label: "JFK → HND", duration: "14h 10m", estimated_price: 1180 }},
  {{ id: "flt-tbd", route_label: "LAX → HND", duration: "", estimated_price: null }},
];

assert.equal(boards.summarizeOptionVotes(approvalsByOpt.get("flt-ana")).score, 30);
assert.equal(boards.summarizeOptionVotes(approvalsByOpt.get("flt-jal")).score, 12);
assert.equal(boards.summarizeOptionVotes(approvalsByOpt.get("flt-ac")).score, 18);

// Consensus leader must have >=1 Yes and 0 No (flt-ac has a No veto -> excluded even with 3 Yes)
const leader = boards.findConsensusLeader(flights, approvalsByOpt, "flight_transit_matrix");
assert.equal(leader?.id, "flt-ana");

assert.equal(boards.parseDurationMinutes("14h 15m"), 855);
assert.equal(boards.parseDurationMinutes("7h nonstop"), 420);
assert.equal(boards.parseDurationMinutes("45m"), 45);
assert.equal(boards.parseDurationMinutes(""), null);

// Price sort ascending puts cheapest first and missing (null) last (via CORE-2 sortRows)
const byPrice = boards.sortBoardOptions(flights, {{
  tpl: "flight_transit_matrix",
  approvalsByOpt,
  sortKey: "price",
  sortDir: "ascending",
}});
assert.deepEqual(byPrice.map((o) => o.id), ["flt-ac", "flt-ana", "flt-jal", "flt-tbd"]);

// Consensus sort descending ranks flt-ana (30), flt-ac (18), flt-jal (12), flt-tbd (0)
const byConsensus = boards.sortBoardOptions(flights, {{
  tpl: "flight_transit_matrix",
  approvalsByOpt,
  sortKey: "consensus",
  sortDir: "descending",
}});
assert.deepEqual(byConsensus.map((o) => o.id), ["flt-ana", "flt-ac", "flt-jal", "flt-tbd"]);

// Duration metric sort ascending
const byDur = boards.sortBoardOptions(flights, {{
  tpl: "flight_transit_matrix",
  approvalsByOpt,
  sortKey: "metric",
  sortDir: "ascending",
}});
assert.deepEqual(byDur.map((o) => o.id), ["flt-ana", "flt-jal", "flt-ac", "flt-tbd"]);

// Budget range parsing for destination_comparison
assert.equal(
  boards.extractOptionPrice({{ estimated_budget_pp: "$2,400–$3,100" }}, "destination_comparison"),
  2400,
);
for (const tpl of boards.MATRIX_TEMPLATES) {{
  const cols = boards.getMatrixColumnsForTemplate(tpl);
  assert.equal(cols.length, 6, `Expected 6 columns for ${{tpl}}`);
}}

// ── TRAVEL-2: 3x5 Day Spread Slot & Pace Classification ──────────────────
assert.equal(schedule.classifySpreadSlot({{ time_slot: "morning" }}), "morning");
assert.equal(schedule.classifySpreadSlot({{ time_slot: "anytime", start_time: "09:30" }}), "morning");
assert.equal(schedule.classifySpreadSlot({{ time_slot: "anytime", start_time: "14:00" }}), "afternoon");
assert.equal(schedule.classifySpreadSlot({{ time_slot: "anytime", start_time: "19:30", category: "food" }}), "dinner");
assert.equal(schedule.classifySpreadSlot({{ time_slot: "anytime", start_time: "19:30", category: "sight" }}), "evening");
assert.equal(schedule.classifySpreadSlot({{ time_slot: "anytime", category: "coffee" }}), "morning");
assert.equal(schedule.classifySpreadSlot({{ time_slot: "anytime", category: "nightlife" }}), "evening");

assert.equal(schedule.computeDayPace({{ items: [] }}).label, "Open");
assert.equal(schedule.computeDayPace({{ items: [{{ id: "1" }}, {{ id: "2" }}] }}).key, "light");
assert.equal(schedule.computeDayPace({{ items: [{{ id: "1" }}, {{ id: "2" }}, {{ id: "3" }}, {{ id: "4" }}] }}).key, "balanced");
assert.equal(schedule.computeDayPace({{ items: [{{ id: "1" }}, {{ id: "2" }}, {{ id: "3" }}, {{ id: "4" }}, {{ id: "5" }}] }}).key, "packed");

// Overlapping start times escalate pace pill to Conflict (danger)
const conflictPace = schedule.computeDayPace({{
  day_date: "2027-10-14",
  items: [
    {{ id: "a", title: "Museum", start_time: "10:00", end_time: "12:00" }},
    {{ id: "b", title: "Tea", start_time: "11:00", end_time: "12:30" }},
  ],
}});
assert.equal(conflictPace.key, "conflict");
assert.equal(conflictPace.tone, "danger");

// ── TRAVEL-3: Grouped Confirmation Codes & Offline Show Card Models ────
assert.equal(utils.formatGroupedConfirmationCode("KYT84921"), "KYT · 849 · 21");
assert.equal(utils.formatGroupedConfirmationCode("EX992104"), "EX9 · 921 · 04");
assert.equal(utils.formatGroupedConfirmationCode("ANA482"), "ANA · 482");
assert.equal(utils.formatGroupedConfirmationCode("KYT-849"), "KYT · 849");
assert.equal(utils.formatGroupedConfirmationCode("AB12"), "AB12");
assert.equal(utils.formatGroupedConfirmationCode(""), "");

const stayCard = utils.buildShowCardModel(
  "stay",
  {{
    title: "The Shinmonzen",
    summary: "Check-in 15:00",
    confirmation_code: "KYT84921",
    details: {{
      address: "235 Nishinocho, Kyoto",
      local_address: "〒605-0082 京都市東山区新門前通西之町235",
    }},
  }},
  {{ leg: {{ name: "Kyoto", start_date: "2027-10-14", end_date: "2027-10-18", nights: 4 }} }},
);
assert.equal(stayCard.primaryText, "〒605-0082 京都市東山区新門前通西之町235");
assert.equal(stayCard.secondaryText, "235 Nishinocho, Kyoto");
assert.equal(stayCard.refGrouped, "KYT · 849 · 21");

// Domestic trip without local_address falls back cleanly to standard Latin address
const domesticCard = utils.buildShowCardModel("stay", {{
  title: "Hotel Chelsea",
  confirmation_code: "NYC4401",
  details: {{ address: "222 W 23rd St, New York, NY" }},
}});
assert.equal(domesticCard.primaryText, "222 W 23rd St, New York, NY");
assert.equal(domesticCard.secondaryText, "");

// Empty item without address/location/ref returns null
assert.equal(utils.buildShowCardModel("item", {{ title: "Walk around" }}), null);

// Unused appleMapsDirectionsUrl export has been retired
assert.equal("appleMapsDirectionsUrl" in utils, false);

// ── TRAVEL-4: Symmetric Map Filtering (Hide "No" & Scheduled Shortlist) ─
const stayBoard = {{
  id: "art-stays",
  template_type: "stay_comparison",
  data: {{
    options: [
      {{ id: "s1", name: "Hotel Good", lat: 35.01, lng: 135.76 }},
      {{ id: "s2", name: "Hotel Vetoed", lat: 35.02, lng: 135.77 }},
      {{ id: "s3", name: "Hotel Maybe", lat: 35.03, lng: 135.78 }},
    ],
  }},
}};
const stayApprovals = new Map([
  ["s1", [{{ user_email: "a@example.com", vote: "yes" }}]],
  ["s2", [{{ user_email: "b@example.com", vote: "no" }}]],
  ["s3", [{{ user_email: "a@example.com", vote: "maybe" }}]],
]);
const stayFiltered = boards.partitionBoardOptions(stayBoard, {{
  approvalsByOpt: stayApprovals,
  boardHideNo: true,
}});
assert.deepEqual(stayFiltered.visibleOptions.map((o) => o.id), ["s1", "s3"]);
const stayMap = boards.buildMapPointsForArtifact(stayBoard, stayFiltered.visibleOptions);
assert.deepEqual(stayMap.points.map((p) => p.label), ["Hotel Good", "Hotel Maybe"]);

// When every option is vetoed, visibleOptions and map points both drop to 0
const allNoApprovals = new Map([
  ["s1", [{{ user_email: "a@example.com", vote: "no" }}]],
  ["s2", [{{ user_email: "a@example.com", vote: "no" }}]],
  ["s3", [{{ user_email: "a@example.com", vote: "no" }}]],
]);
const stayAllHidden = boards.partitionBoardOptions(stayBoard, {{
  approvalsByOpt: allNoApprovals,
  boardHideNo: true,
}});
assert.equal(stayAllHidden.visibleOptions.length, 0);
assert.equal(boards.buildMapPointsForArtifact(stayBoard, stayAllHidden.visibleOptions).points.length, 0);

// activity_food_shortlist excludes already-scheduled & Ideas Pool places from map pins
const foodBoard = {{
  id: "art-food",
  template_type: "activity_food_shortlist",
  data: {{
    options: [
      {{ id: "f1", name: "Nishiki Market", category: "food", lat: 35.005, lng: 135.764 }},
      {{ id: "f2", name: "Kikunoi Roan", category: "food", lat: 35.003, lng: 135.770 }},
    ],
  }},
}};
const foodPartition = boards.partitionBoardOptions(foodBoard, {{
  scheduleItems: [
    {{ id: "sch-1", title: "Kikunoi Roan", source_artifact_id: "art-food", source_option_id: "f2", day_date: "2027-04-10" }},
  ],
}});
assert.deepEqual(foodPartition.visibleOptions.map((o) => o.id), ["f1"]);
assert.deepEqual(foodPartition.handledShortlist.map((h) => h.opt.id), ["f2"]);
const foodMap = boards.buildMapPointsForArtifact(foodBoard, foodPartition.visibleOptions);
assert.deepEqual(foodMap.points.map((p) => p.label), ["Nishiki Market"]);

// ── Wave 3 Polish: Board Header & Locked Decision Card Actions (<= 3 rule) ─
const noopCallbacks = {{
  openGenerateArtifact: () => {{}},
  openManualOptionDialog: () => {{}},
  sendQuickPrompt: () => {{}},
  deleteArtifact: () => {{}},
  openDecisionDialog: () => {{}},
  deleteDecision: () => {{}},
}};

// 4-action route board (admin/creator): 2 primary (Refine, Option) + 2 overflow (Apply Votes, Delete)
const routeAdmin = boards.buildBoardHeaderActions(
  {{ id: "a1", slug: "routes", title: "Barcelona & Madrid 9-Night Route Options", template_type: "route_options" }},
  {{ canDelete: true, callbacks: noopCallbacks }},
);
assert.deepEqual(routeAdmin.primary.map((a) => [a.label, a.icon, a.variant || "default"]), [
  ["Refine", "robot", "ai"],
  ["Option", "plus", "default"],
]);
assert.deepEqual(
  routeAdmin.overflow.filter((i) => !i.divider).map((i) => [i.label, i.icon, i.tone || "default"]),
  [
    ["Apply Votes", "robot", "accent"],
    ["Delete", "trash", "danger"],
  ],
);

// 3-action board (non-creator member): all 3 directly in primary, ZERO 1-item overflow menu
const routeMember = boards.buildBoardHeaderActions(
  {{ id: "a1", slug: "routes", title: "Routes", template_type: "route_options" }},
  {{ canDelete: false, callbacks: noopCallbacks }},
);
assert.deepEqual(routeMember.primary.map((a) => a.label), ["Refine", "Option", "Apply Votes"]);
assert.equal(routeMember.overflow.length, 0);

// prep_checklist (admin): 3 actions total (Refine, Item, Delete) -> ZERO 1-item overflow menu
const checklistAdmin = boards.buildBoardHeaderActions(
  {{ id: "a2", slug: "prep", title: "Prep", template_type: "prep_checklist" }},
  {{ canDelete: true, callbacks: noopCallbacks }},
);
assert.deepEqual(checklistAdmin.primary.map((a) => [a.label, a.icon]), [
  ["Refine", "robot"],
  ["Item", "plus"],
  ["Delete", "trash"],
]);
assert.equal(checklistAdmin.overflow.length, 0);

// Flight locked decision with attachment + admin (3 total): all 3 inline, ZERO overflow
const flightDec = boards.buildDecisionCardActions(
  {{ id: "d1", title: "UA 672 SFO → BCN", attachment_filename: "barcelona.png" }},
  {{ tripId: "trp1", mapUrl: "", isAdmin: true, callbacks: noopCallbacks }},
);
assert.deepEqual(flightDec.primary.map((a) => [a.label, a.icon, a.variant || "default"]), [
  ["barcelona.png", "download", "default"],
  ["Edit", "edit", "default"],
  ["Unlock", "undo", "danger"],
]);
assert.equal(flightDec.overflow.length, 0);

// Locked decision with no links + admin (2 total): [Edit | Unlock], ZERO overflow
const plainDec = boards.buildDecisionCardActions(
  {{ id: "d2", title: "Spain Route" }},
  {{ tripId: "trp1", mapUrl: "", isAdmin: true, callbacks: noopCallbacks }},
);
assert.deepEqual(plainDec.primary.map((a) => a.label), ["Edit", "Unlock"]);
assert.equal(plainDec.overflow.length, 0);

// Stay locked decision with Maps + Booking + admin (4 total): 2 left links + overflow (Edit, Unlock)
const stayDec = boards.buildDecisionCardActions(
  {{ id: "d3", title: "H10 Casa Mimosa", booking_url: "https://example.com/book" }},
  {{ tripId: "trp1", mapUrl: "https://maps.google.com/?q=H10", isAdmin: true, callbacks: noopCallbacks }},
);
assert.deepEqual(stayDec.primary.map((a) => [a.label, a.icon]), [
  ["Google Maps", "external"],
  ["Booking", "external"],
]);
assert.deepEqual(
  stayDec.overflow.filter((i) => !i.divider).map((i) => [i.label, i.icon, i.tone || "default"]),
  [
    ["Edit", "edit", "default"],
    ["Unlock", "undo", "danger"],
  ],
);

// Non-admin with no links -> 0 actions
const memberEmptyDec = boards.buildDecisionCardActions(
  {{ id: "d4", title: "Spain Route" }},
  {{ tripId: "trp1", mapUrl: "", isAdmin: false, callbacks: noopCallbacks }},
);
assert.equal(memberEmptyDec.primary.length, 0);
assert.equal(memberEmptyDec.overflow.length, 0);
"""
    _run_node_module_test(script)


def test_travel_upgrades_core_primitives_and_mobile_fallbacks_contract() -> None:
    boards_js = (STATIC_DIR / "boards.js").read_text(encoding="utf-8")
    schedule_js = (STATIC_DIR / "schedule.js").read_text(encoding="utf-8")
    plan_js = (STATIC_DIR / "plan.js").read_text(encoding="utf-8")
    plan_html = (STATIC_DIR / "plan.html").read_text(encoding="utf-8")
    plan_css = (STATIC_DIR / "plan.css").read_text(encoding="utf-8")
    styles_css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    index_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")

    # TRAVEL-1 uses CORE-2 sortable table primitives
    assert "wireSortableTable" in boards_js
    assert "sortRows" in boards_js
    assert "tb-sort-btn" in boards_js
    assert "tb-table-wrapper stackable" in boards_js

    # TRAVEL-2 uses scrollsnapchange + IntersectionObserver fallback + touch Quick-Move bar
    assert "onscrollsnapchange" in schedule_js
    assert "IntersectionObserver" in schedule_js
    assert "spread-move-bar" in schedule_js
    assert "spread-deck-scrubber" in styles_css

    # TRAVEL-3 uses CORE-1 print kit + printSection + native <dialog closedby="any"> + openDialog
    assert "printSection" in plan_js
    assert "openDialog" in plan_js
    assert "tb-print-sheet" in plan_js
    assert "tb-print-cols-2-fold" in plan_js
    assert 'id="plan-show-card-dialog"' in plan_html
    assert "@page bifold" in plan_css

    # Dialog inputs for local_address exist in index.html with full autofill suppression
    assert 'id="sched-local-addr-input"' in index_html
    assert 'id="dec-local-addr-input"' in index_html
    assert 'id="dec-addr-input"' in index_html

    # Wave 3: Card Action Footer (.tb-card-actions), .tb-card-drawer & Shared Overflow Menu
    for src in (boards_js, schedule_js):
        assert "createCardActions" in src
        assert "createOverflowButton" in src
        assert "tb-card-drawer" in src
    for dead_tok in ("sched-item-more-popover", "sched-more-popover", "sched-popover-"):
        assert dead_tok not in schedule_js
        assert dead_tok not in styles_css
    assert "--tb-card-pad-t:" in styles_css
    assert "--tb-card-pad-x:" in styles_css
    assert "--tb-card-pad-b:" in styles_css
    assert "--tb-card-radius:" in styles_css
    assert ".board-header-card" in styles_css
    assert ".board-header-body" in styles_css
    assert ".legs-strip-board" in styles_css
    assert ".decision-badges" in styles_css
    assert "board-header-card" in boards_js
    assert "board-header-body" in boards_js
    assert "legs-strip-board" in boards_js
    assert not re.search(r"\.sched-item-card\s*\{[^}]*border-left:", styles_css)
    assert not re.search(r"\.option-card\s*\{[^}]*border-left:", styles_css)
