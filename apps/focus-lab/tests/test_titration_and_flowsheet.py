"""Tests for FOCUS-2 (Titration Change Log, Dose-Era Preservation, import-health diffs) and FOCUS-3 (Clinical Flowsheet)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import SESSION_COOKIE, make_session_signer
from app.db import FocusDB
from app.main import create_focus_app
from tests.conftest import FakeCoachRunner, login_as, make_settings


def test_titration_auto_log_manual_crud_and_user_isolation(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg, coach_runner=FakeCoachRunner("ok"))
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    # 1. Creating a medication automatically appends a 'started' change record
    create_res = client.post(
        "/api/medications",
        json={
            "name": "Vyvanse",
            "dose": "20mg",
            "med_type": "stimulant",
            "effective_date": "2026-09-15",
            "change_note": "Initial titration",
        },
    )
    assert create_res.status_code == 200
    vyv = create_res.json()["medication"]

    changes = client.get("/api/medication-changes").json()["medication_changes"]
    assert len(changes) == 1
    assert changes[0]["change_type"] == "started"
    assert changes[0]["med_id"] == vyv["id"]
    assert changes[0]["next_dose"] == "20mg"
    assert changes[0]["effective_date"] == "2026-09-15"
    assert changes[0]["note"] == "Initial titration"

    # 2. Editing only notes does NOT create a spurious titration record
    assert client.patch(f"/api/medications/{vyv['id']}", json={"notes": "take with breakfast"}).status_code == 200
    assert len(client.get("/api/medication-changes").json()["medication_changes"]) == 1

    # 3. Updating dose auto-logs 'dose_changed' with prev_dose -> next_dose
    patch_res = client.patch(
        f"/api/medications/{vyv['id']}",
        json={
            "dose": "30mg",
            "effective_date": "2026-09-29",
            "change_note": "Follow-up increase",
        },
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["medication"]["dose"] == "30mg"

    changes2 = client.get("/api/medication-changes").json()["medication_changes"]
    assert len(changes2) == 2
    dose_ch = next(c for c in changes2 if c["change_type"] == "dose_changed")
    assert dose_ch["prev_dose"] == "20mg"
    assert dose_ch["next_dose"] == "30mg"
    assert dose_ch["effective_date"] == "2026-09-29"
    assert dose_ch["note"] == "Follow-up increase"

    # 4. Pausing and resuming auto-logs 'paused' and 'resumed'
    assert (
        client.patch(
            f"/api/medications/{vyv['id']}",
            json={"active": False, "effective_date": "2026-10-03"},
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"/api/medications/{vyv['id']}",
            json={"active": True, "effective_date": "2026-10-05"},
        ).status_code
        == 200
    )
    types = [c["change_type"] for c in client.get("/api/medication-changes").json()["medication_changes"]]
    assert set(types) == {"started", "dose_changed", "paused", "resumed"}

    # 5. Manual POST /api/medication-changes with apply_to_medication=True updates med atomically without duplicating change rows
    before_cnt = len(client.get("/api/medication-changes").json()["medication_changes"])
    manual = client.post(
        "/api/medication-changes",
        json={
            "med_id": vyv["id"],
            "change_type": "dose_changed",
            "next_dose": "40mg",
            "effective_date": "2026-10-10",
            "note": "Manual backdated step",
            "apply_to_medication": True,
        },
    )
    assert manual.status_code == 200
    mbody = manual.json()
    assert mbody["medication"]["dose"] == "40mg"
    assert mbody["medication_change"]["prev_dose"] == "30mg"
    assert mbody["medication_change"]["next_dose"] == "40mg"
    assert len(client.get("/api/medication-changes").json()["medication_changes"]) == before_cnt + 1

    # Reject missing med name cleanly
    assert client.post("/api/medication-changes", json={"change_type": "dose_changed"}).status_code == 400

    # 6. Strict per-user isolation on GET/DELETE /api/medication-changes
    db = FocusDB(cfg.db_path)
    user_b = db.upsert_user(email="son@example.com", name="Son", picture="", role="member")
    signer = make_session_signer(cfg.app_secret_key)
    client_b = TestClient(app)
    client_b.cookies.set(SESSION_COOKIE, signer.sign_session(user_b["id"], user_b["email"], "member"))
    assert client_b.get("/api/medication-changes").json()["medication_changes"] == []
    assert client_b.delete(f"/api/medication-changes/{dose_ch['id']}").status_code == 404

    # Owner can delete their own milestone cleanly
    assert client.delete(f"/api/medication-changes/{mbody['medication_change']['id']}").status_code == 200
    assert client.delete(f"/api/medication-changes/{mbody['medication_change']['id']}").status_code == 404


def test_dose_era_preservation_before_after_analytics_snapshot_and_flowsheet(tmp_path: Path) -> None:
    runner = FakeCoachRunner("Reviewed your titration eras.")
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg, coach_runner=runner)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    # 1. Start on Vyvanse 20mg
    vyv = client.post(
        "/api/medications",
        json={
            "name": "Vyvanse",
            "dose": "20mg",
            "med_type": "stimulant",
            "effective_date": "2026-09-20",
        },
    ).json()["medication"]

    # Seed 4 days on 20mg (lower focus=2/1, wearing_off at +5.0h)
    for idx, d in enumerate(("2026-09-24", "2026-09-25", "2026-09-26", "2026-09-27")):
        assert (
            client.post(
                "/api/pulses",
                json={
                    "local_date": d,
                    "occurred_at": f"{d}T08:00:00+00:00",
                    "time_label": "08:00",
                    "focus": 2 if idx % 2 == 0 else 1,
                    "mood": 2,
                    "energy": 2,
                    "med_events": [{"med_id": vyv["id"], "event": "took_med"}],
                    "tags": ["ate_protein"],
                },
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/pulses",
                json={
                    "local_date": d,
                    "occurred_at": f"{d}T13:00:00+00:00",
                    "time_label": "13:00",
                    "focus": 1,
                    "mood": 2,
                    "med_events": [{"med_id": vyv["id"], "event": "wearing_off"}],
                    "note": f"20mg early wear-off on {d}",
                },
            ).status_code
            == 200
        )

    # 2. Titrate Vyvanse 20mg -> 30mg on 2026-09-29
    assert (
        client.patch(
            f"/api/medications/{vyv['id']}",
            json={"dose": "30mg", "effective_date": "2026-09-29", "change_note": "Prescriber follow-up"},
        ).status_code
        == 200
    )

    # Seed 4 days on 30mg (higher focus=3, only 1 wear-off at +7.5h)
    for idx, d in enumerate(("2026-09-29", "2026-09-30", "2026-10-01", "2026-10-02")):
        assert (
            client.post(
                "/api/pulses",
                json={
                    "local_date": d,
                    "occurred_at": f"{d}T08:00:00+00:00",
                    "time_label": "08:00",
                    "focus": 3,
                    "mood": 3,
                    "energy": 2,
                    "med_events": [{"med_id": vyv["id"], "event": "took_med"}],
                    "tags": ["ate_protein"],
                    "note": f"30mg steady morning on {d}",
                },
            ).status_code
            == 200
        )
        if idx == 0:
            assert (
                client.post(
                    "/api/pulses",
                    json={
                        "local_date": d,
                        "occurred_at": f"{d}T15:30:00+00:00",
                        "time_label": "15:30",
                        "focus": 2,
                        "mood": 2,
                        "med_events": [{"med_id": vyv["id"], "event": "wearing_off"}],
                    },
                ).status_code
                == 200
            )

    # Add a kept habit so flowsheet Zone 2 & Zone 4 have habit data
    hab = client.post(
        "/api/experiments",
        json={
            "title": "Morning protein",
            "rule_text": "Eat protein before noon.",
            "status": "playbook",
            "start_date": "2026-09-24",
        },
    ).json()["experiment"]
    assert client.put(f"/api/experiments/{hab['id']}/checkin", json={"local_date": "2026-09-29", "status": "done"}).status_code == 200

    dash = client.get("/api/dashboard?today=2026-10-05&window_days=30").json()
    analytics = dash["analytics"]

    # Dose-era separation preserved (20mg prior vs 30mg current are NOT conflated!)
    dose_eras = {e["era_label"]: e for e in analytics["med_comparison"]["dose_eras"]}
    assert set(dose_eras.keys()) == {"Vyvanse 30mg", "Vyvanse 20mg"}
    era30 = dose_eras["Vyvanse 30mg"]
    era20 = dose_eras["Vyvanse 20mg"]
    assert era30["is_current"] is True
    assert era20["is_current"] is False
    assert era30["days_taken"] == 4
    assert era20["days_taken"] == 4
    assert era30["focus"] > era20["focus"]
    assert era30["avg_hours_to_drop"] == 7.5
    assert era20["avg_hours_to_drop"] == 5.0
    assert era30["drop_count"] == 1
    assert era20["drop_count"] == 4

    # Overall adherence still grouped under Vyvanse cleanly (8 taken days across both eras)
    by_med = analytics["med_comparison"]["by_medication"]
    assert len(by_med) == 1
    assert by_med[0]["days_taken"] == 8

    # Before vs. After titration comparison computed for both ±7d and ±14d
    titrations = analytics["titration_comparisons"]
    dose_ms = next(t for t in titrations if t["change_type"] == "dose_changed")
    assert dose_ms["title"] == "Vyvanse 20mg → 30mg"
    assert dose_ms["direction"] == "up"
    win7 = dose_ms["windows"]["7"]
    assert win7["before"]["logged_days"] == 4
    assert win7["after"]["logged_days"] == 4
    assert win7["deltas"]["focus"] > 1.0
    assert win7["before"]["drop_entries"] == 4
    assert win7["after"]["drop_entries"] == 1
    assert win7["deltas"]["drop_pct_change"] == -75
    assert win7["deltas"]["avg_hours_to_drop"] == 2.5

    # Export JSON includes medication_changes
    exp_json = client.get("/api/export?format=json").json()
    assert len(exp_json["data"]["medication_changes"]) == 2

    # Advisor workspace focus_snapshot.json & prompt include medication_changes
    th = client.post("/api/advisor/threads", json={"title": "Titration check"}).json()["thread"]
    chat_res = client.post(
        f"/api/advisor/threads/{th['id']}/chat",
        json={"message": "Compare my 20mg vs 30mg weeks", "today": "2026-10-05"},
    )
    assert chat_res.status_code == 200
    assert "Vyvanse 20mg → 30mg" in runner.calls[-1]["prompt"]
    uid = client.get("/api/auth/me").json()["user"]["id"]
    snap_path = cfg.user_workspace_dir(uid) / "focus_snapshot.json"
    snap = json.loads(snap_path.read_text(encoding="utf-8"))
    assert len(snap["medication_changes"]) == 2
    assert len(snap["analytics"]["titration_comparisons"]) == 2

    # FOCUS-3: GET /api/summary/prescriber returns structured flowsheet payload alongside Markdown
    summary = client.get("/api/summary/prescriber?today=2026-10-05&window_days=30").json()
    assert "### Dose-Era Breakdown" in summary["markdown"]
    assert "### Regimen & Titration Changes" in summary["markdown"]
    assert "Vyvanse 20mg → 30mg" in summary["markdown"]
    assert summary["analytics"]["coverage"]["logged_window"] == 8
    assert len(summary["medications"]) == 1
    assert len(summary["medication_changes"]) == 2
    assert summary["facet_config"]["facets"]["focus"]["label"] == "Focus"
    assert isinstance(summary["profile"], dict)
    assert len(summary["recent_notes"]) >= 4
    assert any("30mg steady morning" in rn["note"] for rn in summary["recent_notes"])


def test_import_health_detects_dose_diffs_without_overwriting_or_writing_back(
    tmp_path: Path, monkeypatch
) -> None:
    cfg = replace(
        make_settings(tmp_path),
        health_bridge_url="http://127.0.0.1:8120/internal/context",
        health_bridge_token="shared-health-token-999",
    )
    app = create_focus_app(cfg, coach_runner=FakeCoachRunner("ok"))
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    vyv = client.post(
        "/api/medications",
        json={"name": "Vyvanse", "dose": "20 mg", "med_type": "stimulant"},
    ).json()["medication"]
    lex = client.post(
        "/api/medications",
        json={"name": "Lexapro", "dose": "10mg", "med_type": "antidepressant"},
    ).json()["medication"]

    fetch_calls: list[tuple[str, str]] = []

    def _fake_fetch_one(target: str, *, email: str, **_kw):
        fetch_calls.append((target, email))
        return {
            "app_key": target,
            "configured": True,
            "connected": True,
            "found": True,
            "data": {
                "med_regimen": [
                    # Dose changed (20 mg -> 30 mg) -> should appear in dose_diffs, NOT overwrite!
                    {"name": "Vyvanse", "kind": "medication", "dose": "30 mg", "schedule_slot": "morning", "notes": "Updated"},
                    # Same normalized dose ("10 mg" == "10mg") -> skipped with NO diff
                    {"name": "Lexapro", "kind": "medication", "dose": "10 mg", "schedule_slot": "morning", "notes": ""},
                    # Brand-new supplement -> imported
                    {"name": "Omega-3", "kind": "supplement", "dose": "1000mg", "schedule_slot": "morning", "notes": ""},
                ]
            },
        }

    monkeypatch.setattr(app.state.bridge_hub, "fetch_one", _fake_fetch_one)

    imp = client.post("/api/medications/import-health")
    assert imp.status_code == 200, imp.text
    body = imp.json()

    assert fetch_calls == [("health", "admin@example.com")]
    assert body["imported_count"] == 1
    assert body["imported"][0]["name"] == "Omega-3"
    assert body["skipped_count"] == 2
    assert body["dose_diffs_count"] == 1
    assert len(body["dose_diffs"]) == 1
    diff = body["dose_diffs"][0]
    assert diff["med_id"] == vyv["id"]
    assert diff["med_name"] == "Vyvanse"
    assert diff["current_dose"] == "20 mg"
    assert diff["health_dose"] == "30 mg"
    assert all(d["med_id"] != lex["id"] for d in body["dose_diffs"])

    # Existing Vyvanse dose was NOT overwritten silently
    meds_by_name = {m["name"]: m for m in body["medications"]}
    assert meds_by_name["Vyvanse"]["dose"] == "20 mg"


def test_prescriber_flowsheet_unmedicated_user_graceful(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    for d in ("2026-10-01", "2026-10-02"):
        assert (
            client.post(
                "/api/pulses",
                json={
                    "local_date": d,
                    "time_label": "09:30",
                    "focus": 3,
                    "mood": 3,
                    "energy": 2,
                    "tags": ["moved"],
                    "note": "Morning walk helped",
                },
            ).status_code
            == 200
        )

    res = client.get("/api/summary/prescriber?today=2026-10-05&window_days=14")
    assert res.status_code == 200
    body = res.json()
    assert body["medications"] == []
    assert body["medication_changes"] == []
    assert body["analytics"]["med_comparison"]["dose_eras"] == []
    assert body["analytics"]["post_dose_curve"]["sufficient"] is False
    assert body["analytics"]["time_of_day"]["morning"]["count"] == 2
    assert len(body["recent_notes"]) == 2


def test_focus_shell_contains_day_arc_titration_and_core1_flowsheet_markup(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)

    html = client.get("/").text
    # FOCUS-1 Day-Arc ribbon mounted above Today's entries
    assert 'id="day-arc-card"' in html
    assert html.index('id="day-arc-card"') < html.index('id="timeline-disclosure"')
    # FOCUS-2 Titration milestones, Before/After card, and Health dose-diff prompt container
    assert 'id="titration-milestone-chips"' in html
    assert 'id="titration-compare-card"' in html
    assert 'id="record-med-change-form"' in html
    assert 'id="health-dose-diffs-box"' in html
    assert 'id="med-effective-date"' in html
    # FOCUS-3 Clinical flowsheet wired with CORE-1 print kit & stackable table wrapper
    assert 'id="patterns-prescriber-btn"' in html
    assert 'id="clinical-flowsheet"' in html
    assert "tb-print-sheet" in html
    assert "tb-print-header" in html
    assert "tb-print-cols-2" in html
    assert "tb-table-wrapper stackable" in html
    assert 'id="flowsheet-include-notes-toggle"' in html
    assert 'id="flowsheet-visit-questions"' in html
    # Feedback batch UI contracts:
    # - Patterns medication filter & slim banner present
    assert 'id="patterns-med-select"' in html
    assert 'id="patterns-med-filter-banner"' in html
    # - Prescriber Sheet removes CSV, JSON, and Copy Markdown
    assert 'id="summary-export-csv-btn"' not in html
    assert 'id="summary-export-json-btn"' not in html
    assert 'id="copy-summary-btn"' not in html
    # - Customize removes Doctor Summary card and Add Habit button, adds Daily Check-In reminder button
    assert 'id="setup-doctor-card"' not in html
    assert 'id="open-add-habit-btn"' not in html
    assert 'id="open-checkin-reminder-btn"' in html
    # - Back-to-today context bar sits at top of Log panel (outside collapsed Today's entries)
    assert html.index('id="timeline-context-bar"') < html.index('id="timeline-disclosure"')


def test_patterns_med_filter_scopes_analytics_per_medication(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg, coach_runner=FakeCoachRunner("ok"))
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    med_a = client.post(
        "/api/medications",
        json={"name": "Methylphenidate ER", "dose": "27 mg", "med_type": "stimulant", "effective_date": "2026-10-01"},
    ).json()["medication"]
    med_b = client.post(
        "/api/medications",
        json={"name": "L-Theanine", "dose": "200 mg", "med_type": "supplement", "effective_date": "2026-10-01"},
    ).json()["medication"]

    # Days 1-3: Med A taken at 08:00, wearing off at 14:00 (+6.0h), focus=3, smooth
    for d in ("2026-10-02", "2026-10-03", "2026-10-04"):
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T08:00:00+00:00",
                "time_label": "08:00",
                "focus": 3,
                "mood": 3,
                "energy": 2,
                "med_events": [{"med_id": med_a["id"], "event": "took_med"}],
                "tags": ["smooth"],
            },
        ).status_code == 200
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T14:00:00+00:00",
                "time_label": "14:00",
                "focus": 2,
                "mood": 2,
                "energy": 1,
                "med_events": [{"med_id": med_a["id"], "event": "wearing_off"}],
            },
        ).status_code == 200

    # Days 5-6: Med B ONLY taken at 09:00, focus=1, wired, no wear-off
    for d in ("2026-10-06", "2026-10-07"):
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T09:00:00+00:00",
                "time_label": "09:00",
                "focus": 1,
                "mood": 2,
                "energy": 3,
                "med_events": [{"med_id": med_b["id"], "event": "took_med"}],
                "tags": ["wired"],
            },
        ).status_code == 200

    unfiltered = client.get("/api/dashboard?today=2026-10-08&window_days=14").json()["analytics"]
    assert unfiltered["active_med_filter"] is None
    assert unfiltered["med_comparison"]["multi_med"] is True
    assert len(unfiltered["med_comparison"]["by_medication"]) == 2

    # Filter to Med A
    filt_a = client.get(
        f"/api/dashboard?today=2026-10-08&window_days=14&med_id={med_a['id']}"
    ).json()["analytics"]
    assert filt_a["active_med_filter"]["id"] == med_a["id"]
    assert filt_a["med_comparison"]["med"]["days"] == 3
    assert filt_a["med_comparison"]["no_med"]["days"] == 2
    assert filt_a["med_comparison"]["avg_hours_to_drop"] == 6.0
    assert [t["tag"] for t in filt_a["med_comparison"]["top_feel_tags"]] == ["smooth"]
    # Full medication list remains populated for UI switching
    assert len(filt_a["med_comparison"]["by_medication"]) == 2
    # Time of day & titration milestones scoped only to Med A
    assert filt_a["time_of_day"]["morning"]["count"] == 3
    assert filt_a["time_of_day"]["afternoon"]["count"] == 3
    assert all(tc["med_id"] == med_a["id"] for tc in filt_a["titration_comparisons"])
    # Series med_status / wear-off markers only mark Med A days
    by_date_a = {pt["date"]: pt for pt in filt_a["series"]}
    assert by_date_a["2026-10-02"]["med_status"] == "taken"
    assert by_date_a["2026-10-02"]["has_wear_off"] is True
    assert by_date_a["2026-10-06"]["med_status"] == ""

    # Filter to Med B
    filt_b = client.get(
        f"/api/dashboard?today=2026-10-08&window_days=14&med_id={med_b['id']}"
    ).json()["analytics"]
    assert filt_b["active_med_filter"]["id"] == med_b["id"]
    assert filt_b["med_comparison"]["med"]["days"] == 2
    assert filt_b["med_comparison"]["no_med"]["days"] == 3
    assert filt_b["med_comparison"]["avg_hours_to_drop"] is None
    assert [t["tag"] for t in filt_b["med_comparison"]["top_feel_tags"]] == ["wired"]
    assert filt_b["crash_fingerprint"]["has_signal"] is False
    assert filt_b["time_of_day"]["afternoon"]["count"] == 0


def test_charts_energy_defaults_drop_legends_adherence_and_card_header_css() -> None:
    root = Path(__file__).resolve().parents[3]
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    charts_js = (static_dir / "charts.js").read_text(encoding="utf-8")
    patterns_js = (static_dir / "js" / "views" / "patterns.js").read_text(encoding="utf-8")
    state_js = (static_dir / "js" / "state.js").read_text(encoding="utf-8")
    styles_css = (static_dir / "styles.css").read_text(encoding="utf-8")
    core_css = (root / "packages" / "toolbox-core" / "toolbox_core" / "ui" / "static" / "components.css").read_text(
        encoding="utf-8"
    )

    # Energy plotted by default in Patterns and always included in Prescriber Flowsheet
    assert "showEnergySeries: true" in state_js
    assert "const plotEnergy = !fOn && !mOn && eOn;" not in charts_js
    assert "const plotEnergy = eOn;" in charts_js
    # Patterns trend & post-dose charts use proportional 780px viewBox
    assert charts_js.count("const width = 780;") == 2
    # Wear-off (orange) vs Crash (red) legends separated everywhere
    assert ".swatch-wearoff" in styles_css
    assert '["swatch-wearoff", "Wear-off"]' in charts_js
    assert '["swatch-crash", "Crash"]' in charts_js
    assert '["swatch-wearoff", "Wear-off"]' in patterns_js
    # Adherence strips are non-clickable spans, not buttons
    assert "click any day" not in patterns_js
    assert 'document.createElement("span")' in patterns_js
    # Suite card headers reset <p> margins cleanly without double gaps
    assert ":is(.card-head, .card-header, .tb-card-head, .tb-dialog-head) p" in core_css


