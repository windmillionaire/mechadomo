"""Unit and API integration tests for HEALTH-1, HEALTH-2, and HEALTH-3 audit upgrades."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

from conftest import FakeRunner, _login, make_settings
from fastapi.testclient import TestClient

from app.analytics import build_doctor_summary, compute_med_response
from app.main import create_health_app

# ---------------------------------------------------------------------------
# HEALTH-1: 5-Tab Settings Deep Links & Complete Medication-Trial Lifecycle
# ---------------------------------------------------------------------------


def test_health1_settings_deep_links_remove_dead_playbook_and_expose_meds_labs(tmp_path: Path) -> None:
    """register_settings_routes exposes Meds, Labs, Profile deep links and drops dead Playbook."""
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    res = client.get("/api/suite/settings")
    assert res.status_code == 200, res.text
    body = res.json()
    deep_links = body.get("app", {}).get("deep_links") or []
    tabs = [dl.get("tab") for dl in deep_links]
    assert "playbook" not in tabs
    assert "meds" in tabs
    assert "labs" in tabs
    assert "settings" in tabs


def test_health1_medication_trial_full_lifecycle_preserves_regimen_and_biomarker(tmp_path: Path) -> None:
    """Linked med trials support Welch signal display, Extend, Edit preserving links, Graduate, Archive + Stop, Delete."""
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    # Create bedtime supplement
    med = client.post(
        "/api/meds",
        json={
            "name": "Magnesium Glycinate",
            "kind": "supplement",
            "dose": "400 mg",
            "schedule_slot": "bedtime",
            "started_on": "2026-03-01",
            "intended_effect": "Fewer night awakenings",
        },
    ).json()

    # Seed baseline and adherent sleep data so Welch t + signal_confidence are computed
    start = date(2026, 3, 1)
    for d_off in range(-14, 0):
        ds = (start + timedelta(days=d_off)).isoformat()
        client.post(
            "/api/vitals",
            json={"vital_type": "sleep", "sleep_hours": 6.4, "awakenings": 2, "local_date": ds},
        )
    for d_off in range(0, 14):
        ds = (start + timedelta(days=d_off)).isoformat()
        client.post(
            "/api/med-events",
            json={
                "regimen_id": med["id"],
                "med_name": med["name"],
                "dose": "400 mg",
                "schedule_slot": "bedtime",
                "local_date": ds,
                "taken_at": f"{ds}T22:00",
                "status": "taken",
            },
        )
        next_ds = (start + timedelta(days=d_off + 1)).isoformat()
        client.post(
            "/api/vitals",
            json={"vital_type": "sleep", "sleep_hours": 7.6, "awakenings": 0, "local_date": next_ds},
        )

    # Create linked trial
    iv = client.post(
        "/api/interventions",
        json={
            "title": "Magnesium Glycinate 400 mg",
            "rule_text": "Take Magnesium Glycinate 400 mg (Bedtime)",
            "hypothesis": "Fewer night awakenings",
            "status": "testing",
            "target_metric": "awakenings",
            "target_direction": "lower",
            "outcome_lag_days": 1,
            "start_date": "2026-03-01",
            "planned_end_date": "2026-03-15",
            "duration_days": 14,
            "regimen_id": med["id"],
            "target_biomarker": "",
        },
    ).json()
    assert iv["regimen_id"] == med["id"]

    # 1. Extend +14d via PATCH preserves regimen_id
    ext = client.patch(
        f"/api/interventions/{iv['id']}",
        json={"planned_end_date": "2026-03-29"},
    ).json()
    assert ext["planned_end_date"] == "2026-03-29"
    assert ext["regimen_id"] == med["id"]

    # 2. Edit trial preserving regimen_id & target_biomarker
    edited = client.patch(
        f"/api/interventions/{iv['id']}",
        json={
            "title": "Magnesium Glycinate 400 mg (Bedtime)",
            "regimen_id": med["id"],
            "target_biomarker": "Vitamin D, 25-OH",
        },
    ).json()
    assert edited["regimen_id"] == med["id"]
    assert edited["target_biomarker"] == "Vitamin D, 25-OH"

    # 3. Reset biomarker and check dashboard exposes signal_confidence + welch_t
    client.patch(f"/api/interventions/{iv['id']}", json={"target_biomarker": ""})
    dash = client.get("/api/dashboard?days=30").json()
    ev_iv = next(x for x in dash["interventions"] if x["id"] == iv["id"])
    assert "signal_confidence" in ev_iv
    assert "welch_t" in ev_iv

    # 4. Graduate to Proven
    grad = client.post(
        f"/api/interventions/{iv['id']}/graduate",
        json={"proven_effect_summary": "-2.0 wakeups/nt at 400 mg", "outcome_notes": "Clearly helpful"},
    )
    assert grad.status_code == 200, grad.text
    g_body = grad.json()
    assert g_body["ok"] is True
    g_iv = g_body["intervention"]
    assert g_iv["status"] == "playbook"
    assert g_iv["proven_effect_summary"] == "-2.0 wakeups/nt at 400 mg"
    assert g_iv["regimen_id"] == med["id"]

    # 5. Archive trial + optionally stop medication
    arch = client.patch(
        f"/api/interventions/{iv['id']}",
        json={"status": "archived", "outcome_notes": "Switching formulation"},
    )
    assert arch.status_code == 200
    assert arch.json()["status"] == "archived"
    assert arch.json()["outcome_notes"] == "Switching formulation"
    stopped = client.patch(
        f"/api/meds/{med['id']}",
        json={"active": False, "ended_on": "2026-03-30"},
    )
    assert stopped.status_code == 200
    assert stopped.json()["active"] is False

    # 6. Delete trial cleanly
    assert client.delete(f"/api/interventions/{iv['id']}").status_code == 200


# ---------------------------------------------------------------------------
# HEALTH-2: Objective Titration, Dose-Era Matrix & Post-Dose Timing Analytics
# ---------------------------------------------------------------------------


def test_health2_daytime_titration_dose_eras_spanning_labs_and_cross_midnight_bp() -> None:
    """Daytime med computes ±7d/±14d BP/symptom deltas, dose eras, spanning labs, and 0-16h post-dose buckets."""
    today = date(2026, 3, 25)
    med = {
        "id": "med_bp_1",
        "name": "Lisinopril",
        "kind": "medication",
        "dose": "20 mg",
        "schedule_slot": "morning",
        "active": True,
        "started_on": "2026-02-15",
        "ended_on": "",
        "intended_effect": "Lower systolic blood pressure",
        "notes": "",
        "dose_history": [
            {"id": "dh1", "dose": "10 mg", "effective_on": "2026-02-15", "change_reason": "Initial dose"},
            {"id": "dh2", "dose": "20 mg", "effective_on": "2026-03-11", "change_reason": "Titrated up for PM BP"},
        ],
    }

    med_events: list[dict] = []
    vitals: list[dict] = []
    entries: list[dict] = []

    # Pre-start era (Feb 1 – Feb 14): elevated BP ~142/90
    for off in range(14):
        ds = (date(2026, 2, 1) + timedelta(days=off)).isoformat()
        vitals.append(
            {"vital_type": "bp", "systolic": 142, "diastolic": 90, "pulse": 74, "local_date": ds, "recorded_at": f"{ds}T08:00"}
        )

    # Era 1: 10 mg (Feb 15 – Mar 10): AM BP ~134/85, PM BP ~136/86, 4 headache symptoms
    for off in range(24):
        ds = (date(2026, 2, 15) + timedelta(days=off)).isoformat()
        med_events.append(
            {
                "regimen_id": "med_bp_1",
                "dose": "10 mg",
                "local_date": ds,
                "taken_at": f"{ds}T07:30",
                "status": "taken",
            }
        )
        vitals.append(
            {"vital_type": "bp", "systolic": 134, "diastolic": 85, "pulse": 72, "local_date": ds, "recorded_at": f"{ds}T09:00"}
        )
        vitals.append(
            {"vital_type": "bp", "systolic": 136, "diastolic": 86, "pulse": 73, "local_date": ds, "recorded_at": f"{ds}T20:30"}
        )
        if off % 6 == 0:
            entries.append(
                {"entry_type": "symptom", "title": "Mild headache", "local_date": ds, "occurred_at": f"{ds}T16:00"}
            )

    # Era 2: 20 mg (Mar 11 – Mar 24, 14 days): AM BP ~122/78, PM BP ~124/79, fewer symptoms,
    # plus bucket coverage across 0–2h (08:30), 2–6h (11:30), 6–12h (16:00), and 12h+ Trough (20:30)
    for off in range(14):
        ds = (date(2026, 3, 11) + timedelta(days=off)).isoformat()
        med_events.append(
            {
                "regimen_id": "med_bp_1",
                "dose": "20 mg",
                "local_date": ds,
                "taken_at": f"{ds}T07:30",
                "status": "taken",
            }
        )
        vitals.append(
            {"vital_type": "bp", "systolic": 122, "diastolic": 78, "pulse": 68, "local_date": ds, "recorded_at": f"{ds}T08:30"}
        )
        if off < 4:
            vitals.append(
                {"vital_type": "bp", "systolic": 119, "diastolic": 76, "pulse": 67, "local_date": ds, "recorded_at": f"{ds}T11:30"}
            )
            vitals.append(
                {"vital_type": "bp", "systolic": 121, "diastolic": 77, "pulse": 68, "local_date": ds, "recorded_at": f"{ds}T16:00"}
            )
        vitals.append(
            {"vital_type": "bp", "systolic": 124, "diastolic": 79, "pulse": 69, "local_date": ds, "recorded_at": f"{ds}T20:30"}
        )

    # Cross-midnight check: dose at 21:00 on Mar 24 -> BP at 01:30 on Mar 25 (+4.5h -> 2_6h) and >16h ignored
    med_events.append(
        {"regimen_id": "med_bp_1", "dose": "20 mg", "local_date": "2026-03-24", "taken_at": "2026-03-24T21:00", "status": "taken"}
    )
    vitals.append(
        {
            "vital_type": "bp",
            "systolic": 118,
            "diastolic": 75,
            "pulse": 64,
            "local_date": "2026-03-25",
            "recorded_at": "2026-03-25T01:30",
        }
    )

    labs = [
        {"biomarker": "Potassium", "test_date": "2026-02-20", "value_num": 4.1, "value_text": "4.1", "unit": "mmol/L", "flag": "normal"},
        {"biomarker": "Potassium", "test_date": "2026-03-22", "value_num": 4.4, "value_text": "4.4", "unit": "mmol/L", "flag": "normal"},
    ]

    res = compute_med_response(med=med, med_events=med_events, vitals=vitals, entries=entries, labs=labs, today=today)

    # 1. Titration steps sorted newest first; step 2026-03-11 shows strong drop in ±14d and ±7d
    assert res["default_step_date"] == "2026-03-11"
    step = res["titration_steps"][0]
    assert step["prev_dose"] == "10 mg"
    assert step["new_dose"] == "20 mg"
    w14 = step["windows"]["14"]
    am_sys = next(m for m in w14["metrics"] if m["key"] == "bp_sys_am")
    assert am_sys["n_pre"] >= 10 and am_sys["n_post"] >= 10
    assert am_sys["small_sample"] is False
    assert am_sys["delta"] < -10
    assert am_sys["tone"] == "pos"
    assert len(step["labs_spanning"]) == 1
    assert step["labs_spanning"][0]["biomarker"] == "Potassium"
    assert step["labs_spanning"][0]["delta"] == 0.3

    # 2. Dose-Era Comparison Matrix contains Pre-start / Off, 10 mg (Prior), and 20 mg (Current)
    era_labels = [e["label"] for e in res["dose_eras"]]
    assert "Pre-start / Off" in era_labels
    assert "10 mg (Prior)" in era_labels
    assert "20 mg (Current)" in era_labels
    e_pre = next(e for e in res["dose_eras"] if e["key"] == "__pre__")
    e_cur = next(e for e in res["dose_eras"] if e["is_current"])
    assert e_pre["am_bp"]["avg_sys"] > e_cur["am_bp"]["avg_sys"]
    assert any(c["key"] == "am_bp" for c in res["era_columns"])

    # 3. Objective Daytime Post-Dose Timing Profile covers all 4 buckets and cross-midnight pairing
    timing = res["post_dose_timing"]
    assert timing["mode"] == "daytime_bp_symptom"
    assert timing["visible"] is True
    by_k = {b["key"]: b for b in timing["buckets"]}
    assert by_k["0_2h"]["bp_n"] >= 14
    assert by_k["2_6h"]["bp_n"] >= 5  # 4 daytime + 1 cross-midnight (+4.5h)
    assert by_k["6_12h"]["n"] >= 4
    assert by_k["12h_plus"]["bp_n"] >= 14
    # Strictly objective: zero subjective focus/mood/energy keys anywhere
    assert "focus" not in str(res).lower()
    assert "energy" not in str(res).lower()


def test_health2_bedtime_sleep_timing_buckets_cross_midnight_and_small_sample_guards() -> None:
    """Bedtime med pairs dosing clock buckets (including 00:30 cross-midnight) to +1d sleep/HRV & guards n<4."""
    today = date(2026, 3, 20)
    med = {
        "id": "med_mag",
        "name": "Magnesium Glycinate",
        "kind": "supplement",
        "dose": "400 mg",
        "schedule_slot": "bedtime",
        "active": True,
        "started_on": "2026-03-01",
        "ended_on": "",
        "intended_effect": "Improve sleep continuity and HRV",
        "notes": "",
        "dose_history": [{"id": "dh1", "dose": "400 mg", "effective_on": "2026-03-01", "change_reason": "Start"}],
    }

    med_events: list[dict] = []
    vitals: list[dict] = []
    entries: list[dict] = []

    # 2 nights <9:30 PM -> great sleep (7.8h, 0 wakeups, HRV 62)
    for d in ("2026-03-01", "2026-03-02"):
        med_events.append({"regimen_id": "med_mag", "dose": "400 mg", "local_date": d, "taken_at": f"{d}T21:00", "status": "taken"})
        nd = (date.fromisoformat(d) + timedelta(days=1)).isoformat()
        vitals.append({"vital_type": "sleep", "sleep_hours": 7.8, "awakenings": 0, "hrv_ms": 62.0, "local_date": nd})

    # 2 nights 9:30–11 PM -> good sleep (7.4h, 1 wakeup, HRV 58)
    for d in ("2026-03-03", "2026-03-04"):
        med_events.append({"regimen_id": "med_mag", "dose": "400 mg", "local_date": d, "taken_at": f"{d}T22:15", "status": "taken"})
        nd = (date.fromisoformat(d) + timedelta(days=1)).isoformat()
        vitals.append({"vital_type": "sleep", "sleep_hours": 7.4, "awakenings": 1, "hrv_ms": 58.0, "local_date": nd})

    # 1 night cross-midnight 00:30 on Mar 6 -> belongs to Mar 5 night -> paired with Mar 6 morning sleep
    med_events.append({"regimen_id": "med_mag", "dose": "400 mg", "local_date": "2026-03-06", "taken_at": "2026-03-06T00:30", "status": "taken"})
    vitals.append({"vital_type": "sleep", "sleep_hours": 6.5, "awakenings": 2, "hrv_ms": 48.0, "local_date": "2026-03-06"})

    # 1 missed night on Mar 7 (user logged a meal that day so has_any_log=True, no dose logged) -> Mar 8 morning sleep
    entries.append({"entry_type": "meal", "title": "Dinner", "local_date": "2026-03-07"})
    vitals.append({"vital_type": "sleep", "sleep_hours": 6.0, "awakenings": 3, "hrv_ms": 44.0, "local_date": "2026-03-08"})

    # Only 2 pre-start sleep nights -> must trigger n<4 small_sample neutral guard!
    for d in ("2026-02-27", "2026-02-28"):
        vitals.append({"vital_type": "sleep", "sleep_hours": 6.1, "awakenings": 2, "hrv_ms": 45.0, "local_date": d})

    res = compute_med_response(med=med, med_events=med_events, vitals=vitals, entries=entries, labs=[], today=today)
    assert res["sleep_lag_days"] == 1

    # Small sample guard on before/after step (n_pre == 2 < 4 -> flat tone)
    step = res["titration_steps"][0]
    sl_m = next(m for m in step["windows"]["7"]["metrics"] if m["key"] == "sleep_hours")
    assert sl_m["n_pre"] < 4
    assert sl_m["small_sample"] is True
    assert sl_m["tone"] == "flat"

    # Bedtime buckets populated with cross-midnight attribution
    timing = res["post_dose_timing"]
    assert timing["mode"] == "bedtime_sleep"
    assert timing["visible"] is True
    assert timing["total_pairs"] == 6
    by_k = {b["key"]: b for b in timing["buckets"]}
    assert by_k["before_2130"]["n"] == 2 and by_k["before_2130"]["sleep_hours"] == 7.8
    assert by_k["2130_2300"]["n"] == 2 and by_k["2130_2300"]["sleep_hours"] == 7.4
    assert by_k["after_2300"]["n"] == 1 and by_k["after_2300"]["sleep_hours"] == 6.5
    assert by_k["missed"]["n"] == 1 and by_k["missed"]["awakenings"] == 3.0

    # Sparse med with <4 paired observations hides timing chart cleanly
    sparse_res = compute_med_response(
        med=med,
        med_events=med_events[:2],
        vitals=vitals[:2],
        entries=[],
        labs=[],
        today=today,
    )
    assert sparse_res["post_dose_timing"]["visible"] is False
    assert sparse_res["post_dose_timing"]["total_pairs"] < 4


def test_health2_api_med_response_auth_and_isolation(tmp_path: Path) -> None:
    """GET /api/meds/{med_id}/response enforces auth, 404 for missing med, and per-user isolation."""
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    anon = TestClient(app)
    assert anon.get("/api/meds/med_123/response").status_code == 401

    c_admin = TestClient(app)
    c_member = TestClient(app)
    _login(c_admin, "admin@example.com")
    _login(c_member, "member@example.com")

    med = c_admin.post(
        "/api/meds",
        json={"name": "Amlodipine", "kind": "medication", "dose": "5 mg", "schedule_slot": "morning", "started_on": "2026-03-01"},
    ).json()

    r_ok = c_admin.get(f"/api/meds/{med['id']}/response")
    assert r_ok.status_code == 200, r_ok.text
    body = r_ok.json()
    assert body["med"]["id"] == med["id"]
    assert "titration_steps" in body
    assert "dose_eras" in body
    assert "post_dose_timing" in body

    # Missing med -> 404; member reading admin's med -> 404
    assert c_admin.get("/api/meds/med_does_not_exist/response").status_code == 404
    assert c_member.get(f"/api/meds/{med['id']}/response").status_code == 404


# ---------------------------------------------------------------------------
# HEALTH-3: Printable Powsner-Tufte Clinical Flowsheet Payload & Lane Pruning
# ---------------------------------------------------------------------------


def test_health3_doctor_summary_flowsheet_payload_and_empty_lane_pruning(tmp_path: Path) -> None:
    """build_doctor_summary returns synchronized flowsheet points, med bitmaps, milestones, labs, and lane flags."""
    ref = date(2026, 3, 25)

    # 1. Sparse dataset (BP only) -> auto-prunes sleep, weight, meds, labs_or_symptoms lanes
    sparse_doc = build_doctor_summary(
        profile={"target_bp_sys": 120, "target_bp_dia": 80, "target_sleep_hours": 7.5},
        entries=[],
        vitals=[{"vital_type": "bp", "systolic": 128, "diastolic": 82, "local_date": "2026-03-20", "recorded_at": "2026-03-20T08:00"}],
        meds=[],
        med_events=[],
        labs=[],
        interventions=[],
        checkins=[],
        days=30,
        today=ref,
    )
    sf = sparse_doc["flowsheet"]
    assert sf["lanes"] == {
        "bp": True,
        "sleep": False,
        "weight": False,
        "meds": False,
        "labs_or_symptoms": False,
    }
    assert len(sf["points"]) == 30
    assert sf["med_rails"] == []
    assert sf["milestones"] == []
    assert sf["lab_markers"] == []

    # 2. Rich API round-trip via GET /api/doctor-summary?days=90&labs=all
    cfg = replace(make_settings(tmp_path), internal_context_token="bridge-tok-h3")
    app = create_health_app(cfg, runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    from toolbox_core.tz import today_in_tz

    today_s = today_in_tz("UTC")
    d_start = (today_s - timedelta(days=20)).isoformat()
    d_step = (today_s - timedelta(days=10)).isoformat()
    d_stop = (today_s - timedelta(days=5)).isoformat()
    d_recent = (today_s - timedelta(days=2)).isoformat()

    m_active = client.post(
        "/api/meds",
        json={"name": "Losartan", "kind": "medication", "dose": "25 mg", "schedule_slot": "morning", "started_on": d_start},
    ).json()
    client.post(
        f"/api/meds/{m_active['id']}/dose-change",
        json={"dose": "50 mg", "effective_on": d_step, "change_reason": "BP titration"},
    )
    m_stopped = client.post(
        "/api/meds",
        json={
            "name": "Old Supp",
            "kind": "supplement",
            "dose": "100 mg",
            "schedule_slot": "evening",
            "started_on": d_start,
            "active": False,
            "ended_on": d_stop,
        },
    ).json()

    client.post(
        "/api/med-events",
        json={"regimen_id": m_active["id"], "med_name": "Losartan", "dose": "50 mg", "local_date": d_recent, "taken_at": f"{d_recent}T08:00", "status": "taken"},
    )
    client.post(
        "/api/vitals",
        json={"vital_type": "bp", "systolic": 124, "diastolic": 79, "local_date": d_recent, "recorded_at": f"{d_recent}T08:15"},
    )
    client.post(
        "/api/vitals",
        json={"vital_type": "sleep", "sleep_hours": 7.6, "local_date": d_recent},
    )
    client.post(
        "/api/vitals",
        json={"vital_type": "weight", "weight_lb": 176.4, "local_date": d_recent},
    )
    client.post(
        "/api/entries",
        json={"entry_type": "symptom", "title": "Dizziness", "local_date": d_recent, "occurred_at": f"{d_recent}T11:00"},
    )
    # Prior lab + recent flagged lab -> marker should prioritize flagged biomarker
    client.post(
        "/api/labs",
        json={"test_date": (today_s - timedelta(days=120)).isoformat(), "biomarker": "LDL Cholesterol", "value_num": 145, "value_text": "145", "unit": "mg/dL", "flag": "high"},
    )
    client.post(
        "/api/labs",
        json={"test_date": d_recent, "biomarker": "LDL Cholesterol", "value_num": 128, "value_text": "128", "unit": "mg/dL", "flag": "high"},
    )
    client.post(
        "/api/labs",
        json={"test_date": d_recent, "biomarker": "Sodium", "value_num": 140, "value_text": "140", "unit": "mmol/L", "flag": "normal"},
    )

    doc_res = client.get("/api/doctor-summary?days=30&labs=all", headers={"X-Timezone": "UTC"})
    assert doc_res.status_code == 200, doc_res.text
    doc = doc_res.json()
    fl = doc["flowsheet"]
    assert fl["lanes"] == {
        "bp": True,
        "sleep": True,
        "weight": True,
        "meds": True,
        "labs_or_symptoms": True,
    }

    # Active + recently stopped meds appear in med_rails with aligned daily bitmaps
    rail_ids = {r["id"] for r in fl["med_rails"]}
    assert m_active["id"] in rail_ids
    assert m_stopped["id"] in rail_ids
    act_rail = next(r for r in fl["med_rails"] if r["id"] == m_active["id"])
    assert len(act_rail["taken_bitmap"]) == len(fl["dates"])
    idx_recent = fl["dates"].index(d_recent)
    assert act_rail["taken_bitmap"][idx_recent] == 1
    assert act_rail["taken_bitmap"][0] == -1  # before d_start

    # Titration milestone captured
    assert any(ms["kind"] == "dose_change" and ms["date"] == d_step for ms in fl["milestones"])
    assert any(ms["kind"] == "stop" and ms["date"] == d_stop for ms in fl["milestones"])

    # Lab marker prioritizes flagged LDL Cholesterol first
    assert len(fl["lab_markers"]) == 1
    lm = fl["lab_markers"][0]
    assert lm["date"] == d_recent
    assert lm["flagged"] is True
    assert lm["items"][0]["biomarker"] == "LDL Cholesterol"
    assert lm["items"][0]["delta"] == -17.0

    # /internal/context remains backward-compatible (active meds only, no leaked stopped med)
    ctx = client.get(
        "/internal/context",
        params={"email": "admin@example.com"},
        headers={"X-Internal-Context-Token": cfg.internal_context_token},
    )
    assert ctx.status_code == 200
    ctx_meds = ctx.json()["data"]["med_regimen"]
    assert [m["name"] for m in ctx_meds] == ["Losartan"]
