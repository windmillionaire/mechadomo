"""Regression tests for Habits playtest fixes (X5, X6, X8, 3.12-3.18)."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_focus_app
from tests.conftest import make_settings
from toolbox_core.sample_workspace import (
    SAMPLE_LAUNCH_KEY_FILENAME,
    clear_sample_caches,
    derive_sample_launch_key,
    sign_sample_launch_ticket,
)

STATIC_DIR = Path(__file__).resolve().parents[1] / "app" / "static"


def _launch_rich_sample_client(tmp_path: Path) -> TestClient:
    clear_sample_caches()
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    (al_dir / ".wake-hub").write_text("managed\n", encoding="utf-8")
    al_file = al_dir / "habits.json"
    al_file.write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["member@example.com"]}),
        encoding="utf-8",
    )
    launch_key = derive_sample_launch_key("test-habits-playtest-token")
    (al_dir / SAMPLE_LAUNCH_KEY_FILENAME).write_text(launch_key + "\n", encoding="utf-8")

    cfg = make_settings(tmp_path, allowlist_file=al_file)
    app = create_focus_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8130", follow_redirects=False)
    ticket = sign_sample_launch_ticket(
        launch_key,
        app_key="habits",
        actor_email="admin@example.com",
        actor_name="Admin",
        role="member",
        scenario="rich",
    )
    resp = client.get(f"/api/auth/sample-launch?ticket={ticket}")
    assert resp.status_code == 303
    return client


def test_day_inspector_field_note_preserves_health_variable_3_17(tmp_path: Path) -> None:
    """HABITS-3.17: Saving only a Field note must preserve Health-sourced Variable evaluation."""
    client = _launch_rich_sample_client(tmp_path)
    dash = client.get("/api/dashboard?window_days=30").json()
    today = dash["today"]
    exps_by_title = {e["title"]: e for e in dash["analytics"]["experiments"]}
    caff = exps_by_title["No caffeine after 1 PM"]
    assert caff["variable_config"]["source"] == "health"

    # Find a Health-sourced day (prefer today if present, else most recent Health row)
    health_rows = [r for r in caff["recent_checkins"] if r["source"] == "health"]
    assert health_rows, "Expected Health-sourced rows on caffeine trial"
    target_row = next((r for r in health_rows if r["date"] == today), health_rows[0])
    target_date = target_row["date"]
    orig_status = target_row["status"]
    orig_display = target_row["display"]

    # Save ONLY a lab-notebook field note via preserve_health=True
    put_resp = client.put(
        f"/api/experiments/{caff['id']}/checkin",
        json={
            "local_date": target_date,
            "status": "health_note",
            "preserve_health": True,
            "note": "Decaf espresso after lunch, zero jitters.",
        },
    )
    assert put_resp.status_code == 200
    assert put_resp.json()["checkin"]["status"] == "health_note"

    dash2 = client.get("/api/dashboard?window_days=30").json()
    caff2 = next(e for e in dash2["analytics"]["experiments"] if e["id"] == caff["id"])
    row2 = next(r for r in caff2["recent_checkins"] if r["date"] == target_date)
    assert row2["source"] == "health"
    assert row2["status"] == orig_status
    assert row2["display"] == orig_display
    assert row2["note"] == "Decaf espresso after lunch, zero jitters."
    if target_date == today:
        assert caff2["today_source"] == "health"
        assert caff2["today_manual_override"] is False

    # CSV export should keep source="health" for health_note rows
    csv_resp = client.get("/api/export?format=csv")
    assert csv_resp.status_code == 200
    assert "Decaf espresso after lunch" in csv_resp.text

    # Clearing the field note deletes the health_note row cleanly while preserving Health data
    clear_resp = client.put(
        f"/api/experiments/{caff['id']}/checkin",
        json={
            "local_date": target_date,
            "status": "health_note",
            "preserve_health": True,
            "note": "",
        },
    )
    assert clear_resp.status_code == 200
    assert clear_resp.json()["checkin"] is None

    dash3 = client.get("/api/dashboard?window_days=30").json()
    caff3 = next(e for e in dash3["analytics"]["experiments"] if e["id"] == caff["id"])
    row3 = next(r for r in caff3["recent_checkins"] if r["date"] == target_date)
    assert row3["source"] == "health"
    assert row3["status"] == orig_status
    assert row3["note"] == ""

    # Explicit manual override still overrides Health as expected
    ov_resp = client.put(
        f"/api/experiments/{caff['id']}/checkin",
        json={
            "local_date": target_date,
            "status": "skipped",
            "note": "Had late cold brew not logged in Health",
        },
    )
    assert ov_resp.status_code == 200
    dash4 = client.get("/api/dashboard?window_days=30").json()
    caff4 = next(e for e in dash4["analytics"]["experiments"] if e["id"] == caff["id"])
    row4 = next(r for r in caff4["recent_checkins"] if r["date"] == target_date)
    assert row4["source"] == "manual"
    assert row4["status"] == "skipped"


def test_graduated_habits_original_trial_vs_last_30d_evidence_3_16(tmp_path: Path) -> None:
    """HABITS-3.16: Graduated habits expose both Original Trial and Last 30d SCED evidence."""
    client = _launch_rich_sample_client(tmp_path)
    dash = client.get("/api/dashboard?window_days=30").json()
    exps_by_title = {e["title"]: e for e in dash["analytics"]["experiments"]}

    daylight = exps_by_title["2 minutes of daylight"]
    assert daylight["status"] == "playbook"
    assert daylight["has_trial_evidence"] is True
    assert "+0.6 hrs" in daylight["evidence_badge"]
    te = daylight["trial_evidence"]
    re = daylight["recent_evidence"]
    assert te is not None and re is not None
    assert te["impact"]["status"] == "positive"
    assert te["shift_display"] == "+0.6 hrs"
    assert te["impact"]["nap_pct"] >= 80
    assert te["series"] is not None
    assert len(te["series"]["points"]) >= 14
    assert re["window_days"] == 30
    assert re["impact"] is not None

    protein = exps_by_title["Morning protein (30g+)"]
    assert protein["status"] == "playbook"
    assert protein["has_trial_evidence"] is True
    p_te = protein["trial_evidence"]
    p_re = protein["recent_evidence"]
    assert p_te is not None and p_re is not None
    assert p_te["impact"]["status"] == "positive"
    assert p_te["impact"]["delta"] >= 0.6
    assert p_te["shift_display"].startswith("+0.7")
    assert p_te["impact"]["nap_pct"] >= 75
    assert p_re["window_days"] == 30
    assert p_re["persisted"] is True


def test_frontend_playtest_contracts_x5_x6_x8_and_3_12_to_3_18() -> None:
    """Verify Habits frontend HTML/CSS/JS contracts for all playtest fixes and toast audit."""
    index_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    styles_css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    dom_js = (STATIC_DIR / "js" / "dom.js").read_text(encoding="utf-8")
    advisor_js = (STATIC_DIR / "js" / "advisor.js").read_text(encoding="utf-8")
    api_js = (STATIC_DIR / "js" / "api.js").read_text(encoding="utf-8")
    experiments_js = (STATIC_DIR / "js" / "views" / "experiments.js").read_text(encoding="utf-8")
    dialogs_js = (STATIC_DIR / "js" / "modals" / "dialogs.js").read_text(encoding="utf-8")
    log_capture_js = (STATIC_DIR / "js" / "views" / "log_capture.js").read_text(encoding="utf-8")

    # R2-X4: Compact single-row text-only .tb-mobile-bottom-nav markup & zero decorative icons / bordered-box override
    assert '<span class="tb-bnav-label">' in index_html
    assert "nav-switch-icon" not in index_html
    assert ".nav-switch-icon" not in styles_css
    assert "tb-count-warm" not in index_html
    assert ".tb-mobile-bottom-nav .nav-switch-btn" not in styles_css
    assert '.classList.toggle("is-warn", expReviewCount > 0)' in app_js
    assert 'btn.setAttribute("aria-current", "page")' in app_js
    assert 'btn.classList.toggle("active", isActive)' in app_js

    # X6: AI Advisor boot-closed, + New button, robot header icon, stacked starter cards
    assert 'id="workspace-layout" class="workspace-layout advisor-collapsed"' in index_html
    assert 'id="toggle-advisor-btn"' in index_html
    assert 'aria-expanded="false"' in index_html
    assert 'id="chat-reset-btn" class="btn btn-ghost btn-sm"><span>+ New</span>' in index_html
    assert 'class="tb-starter-card"' in index_html
    assert "defaultOpen: false" in advisor_js
    assert ".advisor-prompts:not([hidden])" not in styles_css

    # 3.12: Mobile compact <select> filter + full-text Check-In button with check icon (never btn-ai / robot)
    assert 'id="experiments-filter-select"' in index_html
    assert 'id="open-daily-checkin-btn" class="btn btn-secondary btn-sm daily-checkin-btn"' in index_html
    assert '<tb-icon name="check" size="sm"></tb-icon>\n                  <span id="daily-checkin-btn-label">Daily Check-In</span>' in index_html
    assert "#daily-checkin-btn-label {\n      display: none;" not in styles_css
    assert "syncExperimentsFilterUi" in experiments_js

    # 3.13: Sticky mobile topbar respects --tb-sample-banner-h
    assert "top: var(--tb-sample-banner-h, 0px);" in styles_css

    # 3.14: ? / Shift+/ reliably opens shortcuts without / stealing it
    assert 'e.key === "?"' in dom_js
    assert 'e.key === "/" && !e.shiftKey' in dom_js

    # 3.15: Detail segmented tabs prevent right-edge hug/clip
    assert ".detail-mobile-tabs > button" in styles_css

    # 3.16: Original Trial vs Last 30d toggle & comparison strip wired
    assert 'id="detail-evidence-scope-bar"' in index_html
    assert 'id="detail-proven-compare"' in index_html
    assert "renderProvenCompareStrip" in experiments_js
    assert 'evidenceScope: "trial"' in experiments_js

    # 3.17: Day Inspector sends preserve_health: true on field-note-only edits
    assert "preserve_health: true" in dialogs_js

    # 3.18: Empty-state nav sync, Sample Mode push dedupe, and modal transition race guard
    assert "syncNavSliderUi();" in app_js
    assert "[data-tb-push-unconfigured-hint]" in styles_css
    assert "export function openAppDialog(" in dialogs_js
    assert "getAnimations" in dialogs_js
    assert '$("verdict-dialog")?.addEventListener("close"' in dialogs_js

    # X8: Noisy / redundant success toasts removed
    all_js = "\n".join([app_js, advisor_js, api_js, experiments_js, dialogs_js, log_capture_js])
    removed_toasts = [
        "Prompt ready in AI Advisor",
        "Downloaded ${filename}",
        "Daily check-in saved",
        "Reminder saved",
        "Reminder updated",
        "Reminder removed",
        "Moved to Habits",
        'showToast("Reverted to Health reading"',
        'showToast("Reverted outcome to Health"',
        "Removed session",
        'Added tag "${label}"',
        "Updated session",
    ]
    for noisy in removed_toasts:
        assert noisy not in all_js, f"Redundant toast still present: {noisy}"
