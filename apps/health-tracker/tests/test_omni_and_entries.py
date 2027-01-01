"""Omni-Log capture, retry/idempotency, entries, vitals, and sample data tests."""

from __future__ import annotations

import base64
from pathlib import Path

from conftest import FakeRunner, _login, make_settings, read_all_static_js
from fastapi.testclient import TestClient

from app.main import create_health_app


def test_omni_log_local_and_multimodal_screenshot_purge(tmp_path: Path) -> None:
    ai_out = {
        "entries": [
            {
                "entry_type": "activity",
                "title": "Peloton 30-min Ride",
                "tags": ["cycling", "cardio"],
                "metrics": {"duration_min": 30, "active_kcal": 310, "avg_hr": 146},
                "confidence": "high",
            }
        ],
        "vitals": [],
        "med_events": [],
        "labs": [],
        "summary": "Extracted 30-min Peloton ride from screenshot.",
    }
    runner = FakeRunner(parse_response=ai_out)
    settings = make_settings(tmp_path)
    app = create_health_app(settings, runner=runner)
    client = TestClient(app)
    _login(client)

    # 1. Local regex fast-path for pure vitals (no AI needed)
    r_local = client.post("/api/omni-log", data={"text": "BP 126/80 pulse 64, 184.4 lbs, slept 7.4h"})
    assert r_local.status_code == 200
    body = r_local.json()
    assert body["used_ai"] is False
    assert len(body["created"]["vitals"]) == 3

    # 2. Pasted workout screenshot -> uses multimodal worker & auto-purges raw screenshot
    fake_png = b"\x89PNG\r\n\x1a\nfakeimagebytes"
    r_img = client.post(
        "/api/omni-log",
        data={"text": "", "keep_lab_file": "false", "allow_raw_image": "true"},
        files={"file": ("workout.png", fake_png, "image/png")},
    )
    assert r_img.status_code == 200
    img_body = r_img.json()
    assert img_body["used_ai"] is True
    assert img_body["screenshot_purged"] is True
    assert img_body["created"]["entries"][0]["title"] == "Peloton 30-min Ride"

    # 3. Offline queue batch-sync with base64 screenshot
    b64 = base64.b64encode(fake_png).decode("ascii")
    r_sync = client.post(
        "/api/omni-log/batch-sync",
        json={
            "items": [
                {
                    "client_id": "q_1",
                    "text": "morning peloton",
                    "image_data_url": f"data:image/png;base64,{b64}",
                    "image_name": "peloton.png",
                    "allow_raw_image": True,
                }
            ]
        },
    )
    assert r_sync.status_code == 200
    assert r_sync.json()["results"][0]["ok"] is True


def test_clear_sample_data_preserves_real_user_data(tmp_path: Path) -> None:
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    # Real user data created BEFORE seeding sample data
    client.put(
        "/api/profile",
        json={
            "health_notes": "My real personal health note.",
            "doctor_questions": ["My real clinician question?"],
        },
    )
    pre_entry = client.post("/api/entries", json={"entry_type": "meal", "title": "Real Homemade Salmon"}).json()

    # Seed 35-day sample data (must NOT destroy pre-existing real data!)
    seed_res = client.post("/api/sample/seed")
    assert seed_res.status_code == 200

    # Real user data created AFTER seeding sample data
    post_entry = client.post("/api/entries", json={"entry_type": "activity", "title": "Real 5K Morning Run"}).json()
    real_vital = client.post("/api/vitals", json={"vital_type": "weight", "weight_lb": 179.5}).json()
    real_med = client.post(
        "/api/meds",
        json={"name": "Real Omega-3", "kind": "supplement", "dose": "1000 mg", "schedule_slot": "morning"},
    ).json()
    real_lab = client.post(
        "/api/labs",
        json={
            "test_date": "2026-01-10",
            "panel_name": "Lipid Panel",
            "biomarker": "Real ApoB",
            "value_num": 78.0,
            "value_text": "78",
            "unit": "mg/dL",
            "flag": "normal",
        },
    ).json()
    real_int = client.post(
        "/api/interventions",
        json={"title": "Real Stretch Routine", "rule_text": "10 min stretching", "status": "testing"},
    ).json()

    # Clear Sample Data — must delete ONLY sample rows and preserve ALL real user data!
    clr = client.post("/api/sample/clear")
    assert clr.status_code == 200

    entries = client.get("/api/entries?limit=500").json()["entries"]
    entry_ids = {e["id"] for e in entries}
    assert entry_ids == {pre_entry["id"], post_entry["id"]}

    vitals = client.get("/api/vitals?limit=500").json()["vitals"]
    assert {v["id"] for v in vitals} == {real_vital["id"]}

    meds = client.get("/api/meds").json()["meds"]
    assert {m["id"] for m in meds} == {real_med["id"]}

    labs = client.get("/api/labs").json()["labs"]
    assert {lb["id"] for lb in labs} == {real_lab["id"]}

    dash = client.get("/api/dashboard?days=30").json()
    ints = dash["interventions"]
    assert {i["id"] for i in ints} == {real_int["id"]}

    prof = dash["profile"]
    assert prof["sample_seeded"] is False
    assert prof["health_notes"] == "My real personal health note."
    assert prof["doctor_questions"] == ["My real clinician question?"]


def test_edit_entry_preserves_unlisted_metrics(tmp_path: Path) -> None:
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    created = client.post(
        "/api/entries",
        json={
            "entry_type": "meal",
            "title": "Grain Bowl & Latte",
            "metrics": {
                "kcal": 620,
                "protein_g": 38,
                "fiber_g": 12,
                "sodium_mg": 780,
                "sugar_g": 9,
                "caffeine_mg": 120,
                "distance_mi": 2.4,
                "avg_hr": 142,
                "std_drinks": 1.0,
                "severity_1_5": 2,
            },
        },
    ).json()

    # Simulate the Edit Entry modal merge behavior (only kcal updated, all other metrics merged & preserved)
    merged = dict(created["metrics"])
    merged["kcal"] = 650
    updated = client.patch(
        f"/api/entries/{created['id']}",
        json={"title": "Grain Bowl & Iced Latte", "metrics": merged},
    ).json()
    assert updated["metrics"]["kcal"] == 650
    for key in ("fiber_g", "sugar_g", "caffeine_mg", "distance_mi", "avg_hr", "std_drinks", "severity_1_5"):
        assert updated["metrics"][key] == created["metrics"][key]

    # Guard against regression in app.js: Edit Entry submit must merge into state.editingEntryMetrics
    app_js = read_all_static_js()
    assert "state.editingEntryMetrics = { ...entry.metrics };" in app_js
    assert "const metrics = { ...state.editingEntryMetrics };" in app_js


def test_stage2_patch_edits_filters_and_dom_id_integrity(tmp_path: Path) -> None:
    import re

    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    # PATCH vital, med, lab, intervention, and 1-click needs_review approve
    vit = client.post("/api/vitals", json={"vital_type": "bp", "systolic": 134, "diastolic": 86, "local_date": "2026-03-01"}).json()
    vit_upd = client.patch(f"/api/vitals/{vit['id']}", json={"systolic": 124, "diastolic": 79, "pulse": 62}).json()
    assert vit_upd["systolic"] == 124 and vit_upd["diastolic"] == 79 and vit_upd["pulse"] == 62

    med = client.post("/api/meds", json={"name": "Magnesium", "dose": "200 mg", "schedule_slot": "bedtime"}).json()
    med_upd = client.patch(f"/api/meds/{med['id']}", json={"dose": "400 mg", "notes": "Updated dose"}).json()
    assert med_upd["dose"] == "400 mg" and med_upd["notes"] == "Updated dose"

    iv = client.post(
        "/api/interventions",
        json={"title": "Magnesium 400 mg", "rule_text": "Take 400 mg at bedtime", "status": "testing", "regimen_id": med["id"]},
    ).json()
    iv_upd = client.patch(
        f"/api/interventions/{iv['id']}",
        json={"title": "Magnesium 400 mg sleep trial", "rule_text": "Take 400 mg 30m before bed", "outcome_notes": "Feeling steady"},
    ).json()
    assert iv_upd["title"] == "Magnesium 400 mg sleep trial" and iv_upd["outcome_notes"] == "Feeling steady"

    # Retired standalone check-in endpoint returns 404 (HEALTH-3)
    hist_chk = client.post(
        f"/api/interventions/{iv['id']}/checkin",
        json={"local_date": "2026-02-27", "status": "done"},
    )
    assert hist_chk.status_code == 404

    # Timeline search + date filter + 1-click Approve needs_review
    e1 = client.post(
        "/api/entries",
        json={"entry_type": "meal", "title": "Avocado Toast", "local_date": "2026-03-01", "needs_review": True},
    ).json()
    client.post(
        "/api/entries",
        json={"entry_type": "meal", "title": "Grilled Trout", "local_date": "2026-02-15"},
    )
    found = client.get("/api/entries?search=Avocado&start_date=2026-03-01&end_date=2026-03-02").json()["entries"]
    assert [x["id"] for x in found] == [e1["id"]]
    approved = client.patch(f"/api/entries/{e1['id']}", json={"needs_review": False}).json()
    assert approved["needs_review"] is False

    # Verify EVERY $("...") static DOM ID referenced in app.js exists in index.html
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    app_js = read_all_static_js(static_dir)
    html_ids = set(re.findall(r'\bid="([^"]+)"', html))
    js_ids = set(re.findall(r'\$\("([^"]+)"\)', app_js))
    missing_ids = sorted(js_ids - html_ids)
    assert not missing_ids, f"Missing DOM IDs referenced in app.js: {missing_ids}"

    # Regression guards for Metric profile step/max, flushPendingDeletesNow ordering, and Auth Gate shortcut guard
    assert 'id="prof-height" name="height_in" type="number" step="0.1"' in html
    assert 'id="prof-target-weight" name="target_weight_lb" type="number" step="0.1"' in html
    assert 'hInput.max = toMetric ? "243" : "96";' in app_js
    flush_fn_start = app_js.index("async function flushPendingDeletesNow()")
    flush_fn_body = app_js[flush_fn_start : flush_fn_start + 350]
    assert flush_fn_body.index("pendingDeletes.clear();") < flush_fn_body.index("flushPendingUndoCommits(")
    assert 'if ($("app-shell")?.hidden) return;' in app_js
    assert app_js.count('appShell: $("app-shell")') >= 2


def test_bp_omni_log_fast_path_ai_sanitization_and_null_guards(tmp_path: Path) -> None:
    from app.parsers import parse_quick_local, sanitize_parsed_payload
    from app.prompts import build_omni_parse_prompt

    # 1. Deterministic fast-path handles "bp 130/79 and pulse 72" and common phrasings without AI
    for phrase, exp_sys, exp_dia, exp_pulse in (
        ("bp 130/79 and pulse 72", 130, 79, 72),
        ("bp 130/79 and pulse 72 bpm", 130, 79, 72),
        ("BP: 130/79 mmHg, heart rate 68 bpm", 130, 79, 68),
        ("pulse 74 and bp 128/81", 128, 81, 74),
        ("BP 124/78 mmHg", 124, 78, None),
    ):
        res = parse_quick_local(phrase)
        assert res["needs_ai"] is False, phrase
        assert len(res["vitals"]) == 1, phrase
        v = res["vitals"][0]
        assert v["vital_type"] == "bp"
        assert v["systolic"] == exp_sys
        assert v["diastolic"] == exp_dia
        assert v["pulse"] == exp_pulse

    # Compound pure vitals without comma do not steal weight digits as pulse
    combo = parse_quick_local("BP 126/80 184.4 lbs")
    assert combo["needs_ai"] is False
    bp_v = next(v for v in combo["vitals"] if v["vital_type"] == "bp")
    wt_v = next(v for v in combo["vitals"] if v["vital_type"] == "weight")
    assert (bp_v["systolic"], bp_v["diastolic"], bp_v["pulse"]) == (126, 80, None)
    assert wt_v["weight_lb"] == 184.4

    # 2. Non-lab AI prompt explicitly documents flat top-level vital keys (never nested under metrics)
    prompt = build_omni_parse_prompt(
        text="2 cups coffee, bp 130/79 and pulse 72",
        default_date="2026-12-24",
        default_occurred_at="2026-12-24T07:46",
        timezone="America/Chicago",
        units="us",
        active_meds=[],
        has_image=False,
    )
    for token in ('"systolic"', '"diastolic"', '"pulse"', "NEVER nested inside `metrics`", "`sleep_hours`"):
        assert token in prompt

    # 3. Sanitizer handles nested metrics, drifted aliases, combined strings, raw_input recovery, & drops empty vitals
    drifted_ai = {
        "entries": [],
        "vitals": [
            {"vital_type": "bp", "metrics": {"systolic": 130, "diastolic": 79, "pulse": 72}},
            {"vital_type": "blood_pressure", "bp_sys": "128 mmHg", "bp_dia": "80 mmHg", "heart_rate": "66 bpm"},
            {"vital_type": "bp", "value": "132/84", "hr": 70},
            {"vital_type": "bp", "systolic": None, "diastolic": None, "pulse": None},
            {"vital_type": "sleep"},
        ],
        "med_events": [],
        "labs": [],
    }
    cleaned = sanitize_parsed_payload(
        drifted_ai,
        default_date="2026-12-24",
        default_occurred_at="2026-12-24T07:46",
        default_source="ai_text",
        raw_input="2 cups coffee, bp 130/79 and pulse 72",
    )
    assert len(cleaned["vitals"]) == 4  # empty sleep dropped; empty BP recovered from raw_input
    assert [(v["systolic"], v["diastolic"], v["pulse"]) for v in cleaned["vitals"]] == [
        (130, 79, 72),
        (128, 80, 66),
        (132, 84, 70),
        (130, 79, 72),
    ]

    # Hallucinated empty BP vital with NO BP in raw_input is dropped (never stored as null/null!)
    empty_only = sanitize_parsed_payload(
        {"vitals": [{"vital_type": "bp"}]},
        default_date="2026-12-24",
        default_occurred_at="2026-12-24T07:46",
        default_source="ai_text",
        raw_input="feeling a bit tired today",
    )
    assert empty_only["vitals"] == []

    # 4. End-to-end Omni-Log fast-path & AI-path API persistence + client timestamp preservation
    nested_ai_out = {
        "entries": [
            {
                "entry_type": "caffeine",
                "title": "Coffee",
                "tags": ["coffee"],
                "metrics": {"caffeine_mg": 120},
                "confidence": "high",
            }
        ],
        "vitals": [{"vital_type": "bp", "metrics": {"systolic": 130, "diastolic": 79, "heart_rate": 72}}],
        "med_events": [],
        "labs": [],
        "summary": "Logged coffee and BP 130/79 (pulse 72).",
    }
    from toolbox_core.tz import today_in_tz

    recent_day = today_in_tz("UTC").isoformat()
    runner = FakeRunner(parse_response=nested_ai_out)
    app = create_health_app(make_settings(tmp_path), runner=runner)
    client = TestClient(app)
    _login(client)

    # Pure BP + pulse takes deterministic fast-path and keeps client local timestamp
    r_bp = client.post(
        "/api/omni-log",
        data={
            "text": "bp 130/79 and pulse 72",
            "local_date": recent_day,
            "occurred_at": f"{recent_day}T07:46",
        },
    )
    assert r_bp.status_code == 200, r_bp.text
    b_bp = r_bp.json()
    assert b_bp["used_ai"] is False
    assert len(b_bp["created"]["vitals"]) == 1
    v0 = b_bp["created"]["vitals"][0]
    assert v0["vital_type"] == "bp"
    assert v0["systolic"] == 130
    assert v0["diastolic"] == 79
    assert v0["pulse"] == 72
    assert v0["recorded_at"] == f"{recent_day}T07:46"

    # Compound text goes to AI; nested metrics & heart_rate alias still save intact
    r_mix = client.post(
        "/api/omni-log",
        data={
            "text": "coffee, bp 130/79 and pulse 72",
            "local_date": recent_day,
            "occurred_at": f"{recent_day}T08:10",
        },
    )
    assert r_mix.status_code == 200, r_mix.text
    b_mix = r_mix.json()
    assert b_mix["used_ai"] is True
    assert len(b_mix["created"]["vitals"]) == 1
    v1 = b_mix["created"]["vitals"][0]
    assert (v1["systolic"], v1["diastolic"], v1["pulse"]) == (130, 79, 72)

    # Direct POST /api/vitals rejects incomplete BP readings
    r_bad = client.post("/api/vitals", json={"vital_type": "bp"})
    assert r_bad.status_code == 400

    # Dashboard & Doctor Summary work cleanly even if legacy DB rows have null/partial BP values
    uid = app.state.db.upsert_user(email="admin@example.com", name="admin", picture="", role="admin")["id"]
    app.state.db.create_vital(
        uid,
        {"vital_type": "bp", "local_date": recent_day, "recorded_at": f"{recent_day}T07:46", "systolic": None, "diastolic": None},
    )
    app.state.db.create_vital(
        uid,
        {"vital_type": "bp", "local_date": recent_day, "recorded_at": f"{recent_day}T07:47", "systolic": 135, "diastolic": None},
    )
    dash = client.get("/api/dashboard?days=30").json()
    assert dash["kpis"]["bp_sys_7d"] == 130
    assert dash["kpis"]["bp_dia_7d"] == 79
    doc = client.get("/api/doctor-summary?days=90").json()
    assert doc["blood_pressure"]["overall"]["count"] == 2
    assert "130.0/79.0 mmHg" in doc["markdown"]
    assert "None/" not in doc["markdown"]
    assert "/None" not in doc["markdown"]
    assert "null" not in doc["markdown"].lower()

    # Frontend regression guard: app.js uses formatBpReading/formatSleepSummary (never raw null/null mmHg)
    app_js = read_all_static_js()
    assert "function formatBpReading(" in app_js
    assert "function formatSleepSummary(" in app_js
    assert "summary.textContent = formatBpReading(v.systolic, v.diastolic, v.pulse);" in app_js
    assert "summary.textContent = formatSleepSummary(v);" in app_js
    assert "${v.systolic}/${v.diastolic} mmHg" not in app_js


def test_h1_frequent_entries_and_quick_relog_undo(tmp_path: Path) -> None:
    from datetime import date, timedelta

    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    today = date.today()
    # Log 10 distinct repeatable items (varying counts) + a symptom & note (which must be excluded)
    for i in range(3):
        ds = (today - timedelta(days=i)).isoformat()
        client.post(
            "/api/entries",
            json={
                "entry_type": "caffeine",
                "title": "Black coffee",
                "local_date": ds,
                "occurred_at": f"{ds}T07:45",
                "tags": ["coffee"],
                "metrics": {"caffeine_mg": 140},
            },
        )
    for i in range(2):
        ds = (today - timedelta(days=i)).isoformat()
        client.post(
            "/api/entries",
            json={
                "entry_type": "meal",
                "title": "Chicken grain bowl",
                "meal_slot": "lunch",
                "local_date": ds,
                "occurred_at": f"{ds}T12:30",
                "tags": ["high_protein"],
                "metrics": {"kcal": 560, "protein_g": 46, "fiber_g": 11, "sodium_mg": 620},
            },
        )
    for idx in range(8):
        ds = (today - timedelta(days=idx + 1)).isoformat()
        client.post(
            "/api/entries",
            json={
                "entry_type": "activity",
                "title": f"Walk route {idx + 1}",
                "local_date": ds,
                "occurred_at": f"{ds}T18:00",
                "metrics": {"duration_min": 30},
            },
        )
    # Symptoms and notes must NOT pollute frequent quick-repeat chips
    for i in range(4):
        ds = (today - timedelta(days=i)).isoformat()
        client.post(
            "/api/entries",
            json={"entry_type": "symptom", "title": "Mild headache", "local_date": ds, "occurred_at": f"{ds}T16:00"},
        )
        client.post(
            "/api/entries",
            json={"entry_type": "note", "title": "Travel day", "local_date": ds, "occurred_at": f"{ds}T09:00"},
        )

    dash = client.get("/api/dashboard?days=30").json()
    freq = dash["frequent_entries"]
    assert len(freq) == 8
    assert freq[0]["title"] == "Black coffee"
    assert freq[0]["count"] == 3
    assert freq[0]["metrics"]["caffeine_mg"] == 140
    assert freq[1]["title"] == "Chicken grain bowl"
    assert freq[1]["count"] == 2
    assert freq[1]["meal_slot"] == "lunch"
    assert freq[1]["metrics"]["protein_g"] == 46
    assert all(item["entry_type"] not in {"symptom", "note"} for item in freq)

    # 1-tap Log Again posts directly to POST /api/entries and supports Undo via DELETE
    tpl = freq[1]
    relog = client.post(
        "/api/entries",
        json={
            "entry_type": tpl["entry_type"],
            "title": tpl["title"],
            "meal_slot": tpl["meal_slot"],
            "tags": tpl["tags"],
            "metrics": tpl["metrics"],
            "local_date": today.isoformat(),
            "occurred_at": f"{today.isoformat()}T13:05",
        },
    )
    assert relog.status_code == 200
    relog_id = relog.json()["id"]
    assert client.delete(f"/api/entries/{relog_id}").status_code == 200


def test_retry_and_cross_account_omni_sync(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)
    uid = client.get("/api/bootstrap").json()["user"]["id"]
    item = {"client_id": "original", "text": "BP 121/79", "occurred_at": "2026-01-05T12:02"}
    first = client.post("/api/omni-log", data=item).json()
    batch = "/api/omni-log/batch-sync"
    stale = client.post(batch, json={"items": [item]}, headers={"X-Toolbox-Queue-Owner": "other"})
    assert stale.status_code == 401

    def retry(client_id: str):
        with TestClient(app, cookies=client.cookies) as tab:
            response = tab.post(
                batch, json={"items": [{**item, "client_id": client_id}]},
                headers={"X-Toolbox-Queue-Owner": uid},
            )
            assert response.status_code == 200
            return response.json()["results"][0]

    saved = retry("original")
    assert saved["batch_id"] == first["batch_id"]
    assert saved["created"] == first["created"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.map(retry, ["concurrent", "concurrent"])
    assert a["ok"] and b["ok"] and a["created"] == b["created"]
    assert a["batch_id"] == b["batch_id"] != first["batch_id"]
    with app.state.db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM vitals").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM omni_receipts").fetchone()[0] == 2
    assert app.state.db.get_omni_receipt("other", "original") is None


def test_health_retry_rolls_back_before_receipt(tmp_path: Path, monkeypatch) -> None:
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)
    body = {"items": [{"client_id": "failed", "text": "BP 121/79, 182 lbs"}]}

    def fail(*args):
        raise RuntimeError("simulated failure before commit")

    with monkeypatch.context() as patch:
        patch.setattr(app.state.db, "save_omni_receipt", fail)
        assert not client.post("/api/omni-log/batch-sync", json=body).json()["results"][0]["ok"]
    with app.state.db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM vitals").fetchone()[0] == 0
    assert client.post("/api/omni-log/batch-sync", json=body).json()["results"][0]["ok"]


def test_health_sample_profile_restores_only_seeded_values(tmp_path: Path) -> None:
    client = TestClient(create_health_app(make_settings(tmp_path), runner=FakeRunner()))
    _login(client)
    initial = client.get("/api/dashboard?days=30").json()["profile"]
    for edits in ({}, {"age": 44, "target_weight_lb": 152}):
        if edits:
            client.put("/api/profile", json={"height_in": 70})
        assert client.post("/api/sample/seed").status_code == 200
        assert client.get("/api/dashboard?days=30").json()["profile"]["age"] == 41
        if edits:
            assert client.put("/api/profile", json=edits).status_code == 200
        assert client.post("/api/sample/clear").status_code == 200
        profile = client.get("/api/dashboard?days=30").json()["profile"]
        expected = initial if not edits else {**initial, **edits, "height_in": 70}
        for key in ("sample_seeded", "age", "sex", "height_in", "target_weight_lb", "doctor_questions"):
            assert profile[key] == expected[key]


def test_polish_health1_and_2_vitals_bedtime_checkin_edit_and_entry_fiber(tmp_path: Path) -> None:
    """POLISH-HEALTH-1, POLISH-HEALTH-2 & HEALTH-5: sleep bedtime/wake_time edit+clear, checkin retirement + lossless export, and entry fiber_g edit."""
    from toolbox_core.tz import today_in_tz

    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)
    today_s = today_in_tz("UTC").isoformat()

    # 1. Sleep vital bedtime & wake_time persisted, updated, and clearable via PATCH /api/vitals/{id}
    sleep_v = client.post(
        "/api/vitals",
        json={
            "vital_type": "sleep",
            "local_date": today_s,
            "recorded_at": f"{today_s}T07:00",
            "sleep_hours": 7.25,
            "sleep_quality": 4,
            "bedtime": "22:45",
            "wake_time": "06:15",
            "awakenings": 1,
        },
    ).json()
    assert sleep_v["bedtime"] == "22:45"
    assert sleep_v["wake_time"] == "06:15"

    patched_sleep = client.patch(
        f"/api/vitals/{sleep_v['id']}",
        json={"bedtime": "23:10", "wake_time": "06:40", "awakenings": None},
    )
    assert patched_sleep.status_code == 200, patched_sleep.text
    ps = patched_sleep.json()
    assert ps["bedtime"] == "23:10"
    assert ps["wake_time"] == "06:40"
    assert ps["awakenings"] is None
    assert ps["sleep_hours"] == 7.25  # omitted field preserved

    cleared_times = client.patch(f"/api/vitals/{sleep_v['id']}", json={"bedtime": "", "wake_time": ""})
    assert cleared_times.status_code == 200
    assert cleared_times.json()["bedtime"] == ""
    assert cleared_times.json()["wake_time"] == ""

    # 2. HEALTH-5: vital_type='checkin' rejected on POST /api/vitals & parser, while legacy rows stay readable in /api/export
    bad_chk = client.post(
        "/api/vitals",
        json={
            "vital_type": "checkin",
            "local_date": today_s,
            "recorded_at": f"{today_s}T20:30",
        },
    )
    assert bad_chk.status_code == 400

    # Simulate legacy pre-decoupling checkin row in SQLite and verify /api/export preserves energy/mood/stress
    uid = app.state.db.upsert_user(email="admin@example.com", name="admin", picture="", role="admin")["id"]
    app.state.db.create_vital(
        uid,
        {
            "vital_type": "checkin",
            "local_date": today_s,
            "recorded_at": f"{today_s}T20:30",
            "energy": 4,
            "mood": 5,
            "stress": 2,
            "notes": "Legacy pre-decoupling rating",
        },
    )
    exp = client.get("/api/export?format=json").json()
    legacy_chk = next(v for v in exp["data"]["vitals"] if v["vital_type"] == "checkin")
    assert legacy_chk["energy"] == 4 and legacy_chk["mood"] == 5 and legacy_chk["stress"] == 2

    # BP PATCH still guards against clearing systolic/diastolic to null
    bp_v = client.post(
        "/api/vitals",
        json={"vital_type": "bp", "local_date": today_s, "systolic": 124, "diastolic": 78, "pulse": 65},
    ).json()
    assert client.patch(f"/api/vitals/{bp_v['id']}", json={"systolic": None}).status_code == 400
    bp_no_pulse = client.patch(f"/api/vitals/{bp_v['id']}", json={"pulse": None})
    assert bp_no_pulse.status_code == 200
    assert bp_no_pulse.json()["pulse"] is None

    # 3. Entry fiber_g updates cleanly via PATCH /api/entries/{id} and feeds today_fiber_g guardrail KPI
    meal = client.post(
        "/api/entries",
        json={
            "entry_type": "meal",
            "title": "Lentil bowl",
            "local_date": today_s,
            "occurred_at": f"{today_s}T12:30",
            "metrics": {"kcal": 520, "protein_g": 28, "sodium_mg": 480},
        },
    ).json()
    meal_upd = client.patch(
        f"/api/entries/{meal['id']}",
        json={"metrics": {"kcal": 520, "protein_g": 28, "fiber_g": 15.5, "sodium_mg": 480}},
    )
    assert meal_upd.status_code == 200
    assert meal_upd.json()["metrics"]["fiber_g"] == 15.5

    dash = client.get("/api/dashboard?days=14").json()
    assert dash["kpis"]["today_fiber_g"] == 15.5
