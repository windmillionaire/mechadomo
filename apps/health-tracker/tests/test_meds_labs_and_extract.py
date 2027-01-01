"""Medications, labs, multimodal extraction, and PII gating tests."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

from conftest import FakeRunner, _login, make_settings
from fastapi.testclient import TestClient

from app.main import create_health_app


def test_weekly_med_weekday_checkin_upsert_and_no_autofill(tmp_path: Path) -> None:
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    # Weekly supplement on Friday (e.g. Vitamin D2)
    med = client.post(
        "/api/meds",
        json={
            "name": "Vitamin D2",
            "kind": "supplement",
            "dose": "50,000 IU",
            "schedule_slot": "weekly",
            "schedule_day": "friday",
        },
    ).json()
    assert med["schedule_slot"] == "weekly"
    assert med["schedule_day"] == "friday"

    dash = client.get("/api/dashboard?days=30").json()
    weekly_stacks = [s for s in dash["med_stacks"] if s["slot"] == "weekly"]
    assert len(weekly_stacks) == 1
    assert weekly_stacks[0]["schedule_day"] == "friday"
    assert weekly_stacks[0]["taken_count"] == 0

    log_res = client.post(
        "/api/meds/log-stack",
        json={"schedule_slot": "weekly", "schedule_day": "friday"},
    )
    assert log_res.status_code == 200
    assert len(log_res.json()["events"]) == 1

    doc = client.get("/api/doctor-summary?days=90").json()
    assert "Vitamin D2" in doc["markdown"]
    assert "weekly (Friday)" in doc["markdown"]

    # Daily check-in pills upsert cleanly into a single row per day
    client.post("/api/vitals", json={"vital_type": "checkin", "local_date": "2026-12-24", "energy": 4})
    client.post("/api/vitals", json={"vital_type": "checkin", "local_date": "2026-12-24", "stress": 2})
    checkins = client.get("/api/vitals?vital_type=checkin").json()["vitals"]
    assert len(checkins) == 1
    assert checkins[0]["energy"] == 4
    assert checkins[0]["stress"] == 2

    # Ensure index.html inputs/textareas disable autocomplete & 1Password
    html = client.get("/").text
    assert 'data-1p-ignore="true"' in html
    assert 'autocomplete="off"' in html
    assert 'id="vital-dialog"' not in html


def test_lab_prompt_sanitization_aliases_upsert_and_doctor_summary(tmp_path: Path) -> None:
    from app.parsers import sanitize_parsed_payload, scrub_lab_text
    from app.prompts import build_omni_parse_prompt

    raw_pdf_text = (
        "Name: Sample Patient | DOB: 04/12/1982\n"
        "BASIC METABOLIC PANEL\n"
        "Collected on May 10, 2025 8:15 AM\n"
        "Phone: 555-014-8920\n"
        "Sodium\nNormal range: 136 - 145 mmol/L\n136136 145145\n140\n"
    )
    scrubbed = scrub_lab_text(raw_pdf_text)
    assert "04/12/1982" not in scrubbed
    assert "555-014-8920" not in scrubbed
    assert "Collected on May 10, 2025" in scrubbed

    prompt = build_omni_parse_prompt(
        text="",
        default_date="2025-11-20",
        default_occurred_at="2025-11-20T18:30",
        timezone="America/Chicago",
        units="us",
        active_meds=[],
        has_image=False,
        has_lab_text=True,
        lab_text=scrubbed,
    )
    for key in ("test_date", "panel_name", "biomarker", "value_num", "value_text", "ref_low", "ref_high", "flag"):
        assert key in prompt
    assert "Collected on May 10, 2025" in prompt
    assert "NEVER use the browser/portal print date" in prompt

    # Verify drifted AI key names & formats still sanitize cleanly without dropping values or dates!
    drifted = {
        "entries": [],
        "vitals": [],
        "med_events": [],
        "labs": [
            {
                "name": "Sodium",
                "panel": "Basic Metabolic Panel",
                "date": "May 10, 2025 8:15 AM",
                "value": 140,
                "unit": "mmol/L",
                "reference_range": "136 - 145 mmol/L",
                "flag": "normal",
            },
            {
                "test_name": "Glucose",
                "panel_name": "Basic Metabolic Panel",
                "collection_date": "05/10/2025",
                "value": "104 mg/dL",
                "unit": "mg/dL",
                "reference_range": "70 - 99",
                "flag": "H",
                "notes": "Patient not fasting",
            },
            {
                "biomarker": "Direct Bilirubin",
                "panel_name": "Hepatic Panel",
                "test_date": "Aug 12, 2025",
                "value_text": "<0.2",
                "unit": "mg/dL",
                "reference_range": "0.0 - 0.3",
                "flag": "normal",
            },
            {
                "biomarker": "Total Bilirubin",
                "panel_name": "Hepatic Panel",
                "test_date": "2025-08-12",
                "value_text": "0.6",
                "unit": "mg/dL",
                "reference_range": "<1.1 mg/dL",
                "flag": "normal",
            },
            {
                "biomarker": "eGFR",
                "panel_name": "Basic Metabolic Panel",
                "test_date": "2025-05-10",
                "value_text": "92",
                "unit": "mL/min/1.73 m2",
                "reference_range": ">60",
                "flag": "normal",
            },
            {
                "name": "Rapid Antigen Test",
                "panel": "Diagnostic Assay",
                "date": "Aug 12, 2025",
                "result": "Neg",
                "unit": "",
                "flag": "negative",
            },
        ],
        "summary": "Extracted 6 lab results",
    }
    clean = sanitize_parsed_payload(
        drifted,
        default_date="2025-11-20",
        default_occurred_at="2025-11-20T18:30",
        default_source="ai_screenshot",
    )
    labs = {lb["biomarker"]: lb for lb in clean["labs"]}
    assert len(labs) == 6
    assert labs["Sodium"]["test_date"] == "2025-05-10"
    assert labs["Sodium"]["value_num"] == 140.0
    assert labs["Sodium"]["value_text"] == "140"
    assert labs["Sodium"]["ref_low"] == 136.0 and labs["Sodium"]["ref_high"] == 145.0

    assert labs["Glucose"]["test_date"] == "2025-05-10"
    assert labs["Glucose"]["value_num"] == 104.0
    assert labs["Glucose"]["value_text"] == "104"
    assert labs["Glucose"]["flag"] == "high"

    assert labs["Direct Bilirubin"]["test_date"] == "2025-08-12"
    assert labs["Direct Bilirubin"]["value_num"] is None
    assert labs["Direct Bilirubin"]["value_text"] == "<0.2"

    assert labs["Total Bilirubin"]["value_num"] == 0.6
    assert labs["Total Bilirubin"]["ref_low"] is None and labs["Total Bilirubin"]["ref_high"] == 1.1

    assert labs["eGFR"]["value_num"] == 92.0
    assert labs["eGFR"]["ref_low"] == 60.0 and labs["eGFR"]["ref_high"] is None

    assert labs["Rapid Antigen Test"]["test_date"] == "2025-08-12"
    assert labs["Rapid Antigen Test"]["value_num"] is None
    assert labs["Rapid Antigen Test"]["value_text"] == "Neg"
    assert labs["Rapid Antigen Test"]["flag"] == "normal"

    # End-to-end DB upsert, PATCH /api/labs, and Doctor Summary formatting
    runner = FakeRunner(parse_response=drifted)
    app = create_health_app(make_settings(tmp_path), runner=runner)
    client = TestClient(app)
    _login(client)

    fake_png = b"\x89PNG\r\n\x1a\nfake"
    r1 = client.post(
        "/api/omni-log",
        data={"text": "", "keep_lab_file": "true", "allow_raw_image": "true"},
        files={"file": ("labs.png", fake_png, "image/png")},
    )
    assert r1.status_code == 200
    assert len(r1.json()["created"]["labs"]) == 6

    # Re-uploading the exact same panel updates in place rather than duplicating rows
    r2 = client.post(
        "/api/omni-log",
        data={"text": "", "keep_lab_file": "true", "allow_raw_image": "true"},
        files={"file": ("labs.png", fake_png, "image/png")},
    )
    assert r2.status_code == 200
    all_labs = client.get("/api/labs").json()["labs"]
    assert len(all_labs) == 6

    # PATCH lab works
    glucose_id = next(lb["id"] for lb in all_labs if lb["biomarker"] == "Glucose")
    p_res = client.patch(f"/api/labs/{glucose_id}", json={"notes": "Non-fasting sample"})
    assert p_res.status_code == 200
    assert p_res.json()["notes"] == "Non-fasting sample"

    # Doctor Summary omits labs by default (clinicians already have labs they ordered)
    doc_default = client.get("/api/doctor-summary?days=90").json()
    assert doc_default["labs_mode"] == "none"
    assert doc_default["recent_labs"] == []
    assert doc_default["labs_total_count"] == 6
    assert "Recent Lab Results" not in doc_default["markdown"]

    # Abnormal-only mode includes only flagged biomarkers
    doc_abn = client.get("/api/doctor-summary?days=30&labs_mode=abnormal").json()
    assert doc_abn["days"] == 30
    assert doc_abn["labs_mode"] == "abnormal"
    assert all(lb["flag"] != "normal" for lb in doc_abn["recent_labs"])

    # All-labs mode includes all labs and formats one-sided ranges cleanly
    doc = client.get("/api/doctor-summary?days=90&labs_mode=all").json()
    assert doc["labs_mode"] == "all"
    assert "(ref <1.1)" in doc["markdown"]
    assert "(ref >60)" in doc["markdown"]
    assert "Non-fasting sample" in doc["markdown"]
    assert "Rapid Antigen Test**: Neg" in doc["markdown"]


def test_med_photo_extract_endpoint_and_fallback(tmp_path: Path) -> None:
    from app.extractor import GeminiMedExtractor

    # 1. Mocked successful extraction via injected med_extractor
    class FakeMedExtractor:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        def extract(self, **kwargs: Any) -> dict[str, Any]:
            self.calls.append(kwargs)
            return {
                "extracted": {
                    "name": "Metformin",
                    "kind": "medication",
                    "dose": "500 mg",
                    "schedule_slot": "with_meals",
                    "schedule_day": "",
                    "started_on": "2026-03-01",
                    "notes": "Take 1 tablet twice daily with meals",
                },
                "model": "gemini-helium",
                "usage": {"input_tokens": 110, "output_tokens": 45, "cached_tokens": 0},
            }

    fake_ext = FakeMedExtractor()
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner(), med_extractor=fake_ext)

    # Unauthenticated rejected
    anon = TestClient(app)
    assert anon.post("/api/meds/extract", files={"file": ("bottle.png", b"\x89PNG\r\n", "image/png")}).status_code == 401

    client = TestClient(app)
    _login(client)

    # Empty upload rejected cleanly
    assert client.post("/api/meds/extract").status_code == 400

    # Valid bottle photo upload returns normalized fields & records photo purged
    png_bytes = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    )
    resp = client.post(
        "/api/meds/extract",
        files={"file": ("rx_bottle.png", png_bytes, "image/png")},
        data={"text": "with dinner", "allow_raw_image": "true"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["photo_purged"] is True
    assert body["extracted"]["name"] == "Metformin"
    assert body["extracted"]["dose"] == "500 mg"
    assert body["extracted"]["schedule_slot"] == "with_meals"
    assert len(fake_ext.calls) == 1
    assert fake_ext.calls[0]["mime_type"] == "image/png"
    assert fake_ext.calls[0]["snippet_text"] == "with dinner"

    # 2. Graceful 503 fallback when GEMINI_API_KEY is missing on real GeminiMedExtractor
    from dataclasses import replace

    no_key_cfg = replace(make_settings(tmp_path / "nokey"), gemini_api_key="")
    app_nokey = create_health_app(
        no_key_cfg,
        runner=FakeRunner(),
        med_extractor=GeminiMedExtractor(no_key_cfg),
    )
    c_nokey = TestClient(app_nokey)
    _login(c_nokey)
    r_nokey = c_nokey.post(
        "/api/meds/extract",
        data={"allow_raw_image": "true"},
        files={"file": ("rx.png", png_bytes, "image/png")},
    )
    assert r_nokey.status_code == 503
    assert "GEMINI_API_KEY" in r_nokey.json()["detail"]

    # 3. Also test GeminiMedExtractor.extract with mocked Gemini Helium HTTP response & normalization
    from unittest.mock import MagicMock, patch

    key_cfg = make_settings(tmp_path / "withkey")
    real_ext = GeminiMedExtractor(key_cfg)
    mock_resp = MagicMock()
    mock_resp.ok = True
    mock_resp.json.return_value = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": json.dumps(
                                {
                                    "name": "Vitamin D3",
                                    "kind": "supplement",
                                    "dose": "2000 IU",
                                    "schedule_slot": "morning",
                                    "schedule_day": "monday",
                                    "started_on": "03/15/2026",
                                    "notes": "Take 1 softgel daily",
                                }
                            )
                        }
                    ]
                }
            }
        ],
        "usageMetadata": {"promptTokenCount": 90, "candidatesTokenCount": 30},
    }
    with patch("toolbox_core.gemini_extract.requests.post", return_value=mock_resp) as mock_post:
        out = real_ext.extract(raw_bytes=png_bytes, mime_type="image/png")
    assert mock_post.called
    assert out["extracted"]["name"] == "Vitamin D3"
    assert out["extracted"]["kind"] == "supplement"
    assert out["extracted"]["schedule_slot"] == "morning"
    assert out["extracted"]["schedule_day"] == ""  # cleared because not weekly
    assert out["extracted"]["started_on"] == "2026-03-15"
    assert out["model"] == "gemini-helium"

    # Text-only extraction via POST /api/meds/extract works cleanly too
    r_txt = client.post("/api/meds/extract", data={"text": "Metformin 500mg twice daily with meals"})
    assert r_txt.status_code == 200, r_txt.text
    assert r_txt.json()["photo_purged"] is False
    assert r_txt.json()["extracted"]["name"] == "Metformin"


def test_h5_per_med_event_id_undo_prn_and_recent_events(tmp_path: Path) -> None:
    from toolbox_core.tz import today_in_tz

    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    today = today_in_tz("UTC").isoformat()
    m1 = client.post("/api/meds", json={"name": "Amlodipine", "dose": "5 mg", "schedule_slot": "morning"}).json()
    m2 = client.post("/api/meds", json={"name": "Vitamin D3", "dose": "2000 IU", "schedule_slot": "morning"}).json()
    m_prn = client.post("/api/meds", json={"name": "Ibuprofen", "dose": "200 mg", "schedule_slot": "prn"}).json()

    # Log only m1 via POST /api/med-events (per-med toggle)
    ev1 = client.post(
        "/api/med-events",
        json={
            "regimen_id": m1["id"],
            "med_name": m1["name"],
            "dose": m1["dose"],
            "schedule_slot": "morning",
            "local_date": today,
            "taken_at": f"{today}T08:05",
        },
    ).json()

    # Log 1 PRN dose
    ev_prn = client.post(
        "/api/med-events",
        json={
            "regimen_id": m_prn["id"],
            "med_name": m_prn["name"],
            "dose": m_prn["dose"],
            "schedule_slot": "prn",
            "local_date": today,
            "taken_at": f"{today}T14:20",
        },
    ).json()

    dash = client.get("/api/dashboard?days=30").json()
    morning_stack = next(s for s in dash["med_stacks"] if s["slot"] == "morning")
    assert morning_stack["taken_count"] == 1
    assert morning_stack["total_count"] == 2
    by_id = {m["id"]: m for m in morning_stack["meds"]}
    assert by_id[m1["id"]]["taken"] is True
    assert by_id[m1["id"]]["today_event_id"] == ev1["id"]
    assert by_id[m2["id"]]["taken"] is False
    assert by_id[m2["id"]]["today_event_id"] == ""

    assert len(dash["prn_meds"]) == 1
    prn = dash["prn_meds"][0]
    assert prn["id"] == m_prn["id"]
    assert prn["today_count"] == 1
    assert prn["latest_today_event_id"] == ev_prn["id"]
    assert prn["latest_today_time"] == "14:20"

    # Undo individual med and PRN dose via DELETE /api/med-events/{event_id}
    assert client.delete(f"/api/med-events/{ev1['id']}").status_code == 200
    assert client.delete(f"/api/med-events/{ev_prn['id']}").status_code == 200
    dash2 = client.get("/api/dashboard?days=30").json()
    morning2 = next(s for s in dash2["med_stacks"] if s["slot"] == "morning")
    assert morning2["taken_count"] == 0
    assert all(m["today_event_id"] == "" for m in morning2["meds"])
    assert dash2["prn_meds"][0]["today_count"] == 0
    assert dash2["prn_meds"][0]["latest_today_event_id"] == ""

    # GET /api/meds returns recent_events for 30d adherence pills
    med_res = client.get("/api/meds").json()
    assert "recent_events" in med_res
    assert isinstance(med_res["recent_events"], list)


def test_multimodal_extract_endpoints_labs_interventions_protocols_and_svg_close(tmp_path: Path) -> None:
    from unittest.mock import MagicMock, patch

    from app.extractor import GeminiMedExtractor
    from toolbox_core.testing import audit_close_button_glyphs

    cfg = make_settings(tmp_path)
    app = create_health_app(cfg, runner=FakeRunner(), med_extractor=GeminiMedExtractor(cfg))
    anon = TestClient(app)
    client = TestClient(app)
    _login(client)

    png_bytes = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    )

    def _mock_gemini(payload: dict[str, Any]) -> MagicMock:
        m = MagicMock()
        m.ok = True
        m.status_code = 200
        m.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]
        }
        return m

    # Unauth & empty validation across all 3 new endpoints
    for route in ("/api/labs/extract", "/api/interventions/extract", "/api/protocols/extract"):
        assert anon.post(route, data={"text": "sample"}).status_code == 401
        assert client.post(route).status_code == 400

    # 1. POST /api/labs/extract (multi-biomarker MyChart screenshot -> extracted + items[])
    lab_payload = {
        "test_date": "03/20/2026",
        "panel": "Lipid Panel",
        "items": [
            {
                "biomarker": "LDL Cholesterol",
                "value": "122",
                "unit": "mg/dL",
                "ref_low": "",
                "ref_high": "<100",
                "flag": "H",
                "notes": "Fasting",
            },
            {
                "biomarker": "HDL Cholesterol",
                "value": "58",
                "unit": "mg/dL",
                "ref_low": "40",
                "ref_high": "",
                "flag": "normal",
                "notes": "",
            },
        ],
    }
    with patch("toolbox_core.gemini_extract.requests.post", return_value=_mock_gemini(lab_payload)):
        r_lab = client.post(
            "/api/labs/extract",
            data={"allow_raw_image": "true"},
            files={"file": ("mychart.png", png_bytes, "image/png")},
        )
    assert r_lab.status_code == 200, r_lab.text
    lab_body = r_lab.json()
    assert lab_body["ok"] is True
    assert lab_body["photo_purged"] is True
    assert len(lab_body["items"]) == 2
    assert lab_body["extracted"]["test_date"] == "2026-03-20"
    assert lab_body["extracted"]["panel"] == "Lipid Panel"
    assert lab_body["extracted"]["biomarker"] == "LDL Cholesterol"
    assert lab_body["extracted"]["value"] == "122"
    assert lab_body["extracted"]["ref_low"] is None
    assert lab_body["extracted"]["ref_high"] == 100.0
    assert lab_body["extracted"]["flag"] == "high"
    assert lab_body["items"][1]["biomarker"] == "HDL Cholesterol"
    assert lab_body["items"][1]["ref_low"] == 40.0

    # 2. POST /api/interventions/extract (text + screenshot -> 9 normalized fields; phantom glucose_mg_dl removed)
    from app.extractor import normalize_extracted_intervention

    iv_payload = {
        "title": "Walk 30 min after dinner",
        "rule_text": "Take a brisk 30-minute walk within 30 minutes of finishing dinner.",
        "stage": "testing",
        "target_metric": "bp_systolic",
        "goal_direction": "lower",
        "auto_detect_rule": "walk_30m",
        "outcome_lag_days": 1,
        "trial_days": 21,
        "hypothesis": "Post-prandial walking lowers next-morning blood pressure.",
    }
    with patch("toolbox_core.gemini_extract.requests.post", return_value=_mock_gemini(iv_payload)):
        r_iv = client.post(
            "/api/interventions/extract",
            data={"text": "Doctor suggested walking 30 min after dinner for 3 weeks to lower BP"},
        )
    assert r_iv.status_code == 200, r_iv.text
    iv_body = r_iv.json()
    assert iv_body["ok"] is True
    assert iv_body["photo_purged"] is False
    ex_iv = iv_body["extracted"]
    assert ex_iv["title"] == "Walk 30 min after dinner"
    assert ex_iv["stage"] == "testing"
    assert ex_iv["target_metric"] == "bp_systolic"
    assert ex_iv["goal_direction"] == "lower"
    assert ex_iv["auto_detect_rule"] == "walk_30m"
    assert ex_iv["outcome_lag_days"] == 1
    assert ex_iv["trial_days"] == 21
    assert "blood pressure" in ex_iv["hypothesis"]

    # Legacy/phantom glucose_mg_dl normalizes safely to a populated daily metric
    norm_legacy = normalize_extracted_intervention({"title": "Legacy", "target_metric": "glucose_mg_dl"})
    assert norm_legacy["target_metric"] == "sleep_hours"

    # 3. POST /api/protocols/extract (discharge / PT handout photo -> title, when_to_use, tags, markdown body)
    proto_payload = {
        "title": "Knee PT Mobility Routine",
        "when_to_use": "Before runs or whenever knee stiffness flares up",
        "tags": ["PT", "Knee Recovery", "Mobility"],
        "body": "## Warmup\n- 10 heel slides\n- 2x15 quad sets\n",
    }
    with patch("toolbox_core.gemini_extract.requests.post", return_value=_mock_gemini(proto_payload)):
        r_proto = client.post(
            "/api/protocols/extract",
            data={"allow_raw_image": "true"},
            files={"file": ("pt_sheet.png", png_bytes, "image/png")},
        )
    assert r_proto.status_code == 200, r_proto.text
    p_body = r_proto.json()
    assert p_body["ok"] is True
    assert p_body["photo_purged"] is True
    assert p_body["extracted"]["title"] == "Knee PT Mobility Routine"
    assert p_body["extracted"]["when_to_use"].startswith("Before runs")
    assert p_body["extracted"]["tags"] == ["pt", "knee_recovery", "mobility"]
    assert "## Warmup" in p_body["extracted"]["body"]

    # 4. Canonical close-button SVG audit & zero triple-class leftovers
    from toolbox_core.ui import UI_STATIC_DIR

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    assert audit_close_button_glyphs(static_dir) == []
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    comp_css = (UI_STATIC_DIR / "components.css").read_text(encoding="utf-8")
    assert "btn btn-icon icon-btn" not in html
    assert ".btn-chip-close" in comp_css
    assert ".omni-chip-remove {" not in css
    assert 'id="upload-lab-pdf-btn"' in html


def test_phase6_pii_gating_digital_pdf_scrub_and_ext_rejection(tmp_path: Path) -> None:
    from unittest.mock import MagicMock, patch

    captured_lab_calls: list[dict[str, Any]] = []

    class CapturingExtractor:
        def extract(self, **kwargs: Any) -> dict[str, Any]:
            return {"extracted": {"name": "Metformin"}, "model": "gemini-helium", "usage": {}}

        def extract_lab(self, **kwargs: Any) -> dict[str, Any]:
            captured_lab_calls.append(kwargs)
            return {
                "extracted": {"biomarker": "LDL Cholesterol", "value": "110", "unit": "mg/dL", "flag": "high"},
                "items": [{"biomarker": "LDL Cholesterol", "value": "110", "unit": "mg/dL", "flag": "high"}],
                "model": "gemini-helium",
                "usage": {"input_tokens": 120, "output_tokens": 35, "cached_tokens": 0},
            }

        def extract_intervention(self, **kwargs: Any) -> dict[str, Any]:
            return {"extracted": {"title": "Walk"}, "model": "gemini-helium", "usage": {}}

        def extract_protocol(self, **kwargs: Any) -> dict[str, Any]:
            return {"extracted": {"title": "Guide"}, "model": "gemini-helium", "usage": {}}

    runner = FakeRunner(parse_response={"entries": [], "vitals": [], "med_events": [], "labs": [], "summary": "ok"})
    app = create_health_app(make_settings(tmp_path), runner=runner, med_extractor=CapturingExtractor())
    client = TestClient(app)
    _login(client)

    png_bytes = b"\x89PNG\r\n\x1a\nfake"

    # 1. Raw screenshots rejected without allow_raw_image=true across Omni-Log & all 4 extract endpoints
    for route in (
        "/api/omni-log",
        "/api/meds/extract",
        "/api/labs/extract",
        "/api/interventions/extract",
        "/api/protocols/extract",
    ):
        r_no_consent = client.post(route, files={"file": ("shot.png", png_bytes, "image/png")})
        assert r_no_consent.status_code == 400, f"{route} should reject raw image without consent"
        assert "allow_raw_image" in r_no_consent.json()["detail"]

    # 2. Scanned (image-only) PDF rejected without allow_raw_image=true on both /api/labs/extract & /api/omni-log
    with patch("app.parsers.extract_pdf_text", return_value=""):
        r_scan_lab = client.post(
            "/api/labs/extract",
            files={"file": ("scanned.pdf", b"%PDF-1.4 fake", "application/pdf")},
        )
        assert r_scan_lab.status_code == 400
        assert "allow_raw_image" in r_scan_lab.json()["detail"]

        r_scan_omni = client.post(
            "/api/omni-log",
            files={"file": ("scanned.pdf", b"%PDF-1.4 fake", "application/pdf")},
        )
        assert r_scan_omni.status_code == 400
        assert "allow_raw_image" in r_scan_omni.json()["detail"]

    # 3. Digital lab PDF locally scrubbed -> sends ZERO raw PDF bytes to Gemini and needs NO allow_raw_image!
    from app.parsers import scrub_lab_text

    raw_pdf_text = "Patient SSN 123-45-6789 DOB: 01/15/1980 MRN: AB998877 test@example.com 555-234-5678\nLDL Cholesterol: 110 mg/dL"
    scrubbed = scrub_lab_text(raw_pdf_text)
    with patch("app.parsers.extract_pdf_text", return_value=scrubbed):
        r_dig = client.post(
            "/api/labs/extract",
            files={"file": ("digital_lab.pdf", b"%PDF-1.4 digital", "application/pdf")},
        )
    assert r_dig.status_code == 200, r_dig.text
    assert len(captured_lab_calls) == 1
    assert captured_lab_calls[0]["raw_bytes"] == b""
    assert "123-45-6789" not in captured_lab_calls[0]["snippet_text"]
    assert "[REDACTED-SSN]" in captured_lab_calls[0]["snippet_text"]
    assert "LDL Cholesterol: 110 mg/dL" in captured_lab_calls[0]["snippet_text"]

    # 4. Unsupported extension in Omni-Log rejected with 400 (never coerced to .png)
    r_bad_ext = client.post(
        "/api/omni-log",
        data={"allow_raw_image": "true"},
        files={"file": ("notes.html", b"<h1>not an image</h1>", "text/html")},
    )
    assert r_bad_ext.status_code == 400
    assert "Unsupported file type" in r_bad_ext.json()["detail"]

    # 5. Lab file download headers: private no-store, nosniff, attachment
    uid = app.state.db.upsert_user(email="admin@example.com", name="admin", picture="", role="admin")["id"]
    lab_path = app.state.settings.user_labs_dir(uid) / "panel-2026.pdf"
    lab_path.write_bytes(b"%PDF-1.4 saved")
    dl = client.get("/api/labs/files/panel-2026.pdf")
    assert dl.status_code == 200
    assert dl.headers["cache-control"] == "private, no-store"
    assert dl.headers["x-content-type-options"] == "nosniff"
    assert dl.headers["content-disposition"] == 'attachment; filename="panel-2026.pdf"'

    # 6. CSV export neutralizes spreadsheet formula injection while keeping numbers intact
    client.post(
        "/api/entries",
        json={"entry_type": "meal", "title": "=CMD|' /C calc'!A0", "notes": "+SUM(1,2)", "metrics": {"kcal": 450}},
    )
    csv_res = client.get("/api/export?format=csv")
    assert csv_res.status_code == 200
    assert "'=CMD|' /C calc'!A0" in csv_res.text
    assert "'+SUM(1,2)" in csv_res.text
    assert ",450," in csv_res.text

    # 7. Real GeminiMedExtractor returns token usage and enforces api_key quota even for admins!
    from dataclasses import replace

    quota_cfg = replace(make_settings(tmp_path / "quota"), app_monthly_token_limit=150)
    quota_app = create_health_app(quota_cfg, runner=FakeRunner())
    q_client = TestClient(quota_app)
    _login(q_client, email="admin@example.com")

    mock_resp = MagicMock(ok=True, status_code=200)
    mock_resp.json.return_value = {
        "candidates": [
            {"content": {"parts": [{"text": json.dumps({"name": "Zinc", "kind": "supplement", "dose": "15 mg", "schedule_slot": "morning"})}]}}
        ],
        "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 60, "totalTokenCount": 180},
    }
    with patch("toolbox_core.gemini_extract.requests.post", return_value=mock_resp):
        first = q_client.post("/api/meds/extract", data={"text": "Zinc 15mg morning"})
        assert first.status_code == 200, first.text
        # Usage was recorded (180 tokens >= 150 app_monthly_token_limit) -> next call blocked with 429 even for admin!
        second = q_client.post("/api/meds/extract", data={"text": "Magnesium 200mg bedtime"})
        assert second.status_code == 429


def test_health1_supplement_trial_ledger_dose_history_and_bridge_compat(tmp_path: Path) -> None:
    """HEALTH-1: intended_effect, append-only dose-change ledger, GET /api/meds merge, and /internal/context compatibility."""
    from dataclasses import replace

    cfg = replace(make_settings(tmp_path), internal_context_token="test-bridge-token")
    app = create_health_app(cfg, runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    # 1. Create supplement with intended_effect -> initial dose_history row auto-seeded
    r_create = client.post(
        "/api/meds",
        json={
            "name": "Magnesium Glycinate",
            "kind": "supplement",
            "dose": "200 mg",
            "schedule_slot": "bedtime",
            "started_on": "2026-02-01",
            "intended_effect": "Reduce middle-of-night awakenings and lengthen sleep",
            "notes": "30 min before bed",
        },
    )
    assert r_create.status_code == 200, r_create.text
    med = r_create.json()
    assert med["intended_effect"] == "Reduce middle-of-night awakenings and lengthen sleep"
    assert len(med["dose_history"]) == 1
    assert med["dose_history"][0]["dose"] == "200 mg"
    assert med["dose_history"][0]["effective_on"] == "2026-02-01"

    # 2. Record titration step via POST /api/meds/{med_id}/dose-change
    r_step = client.post(
        f"/api/meds/{med['id']}/dose-change",
        json={
            "dose": "400 mg",
            "effective_on": "2026-02-20",
            "change_reason": "Increased after 3 weeks for deeper sleep",
        },
    )
    assert r_step.status_code == 200, r_step.text
    step_body = r_step.json()
    assert step_body["ok"] is True
    assert step_body["step"]["dose"] == "400 mg"
    updated = step_body["med"]
    assert updated["dose"] == "400 mg"
    assert updated["change_note"] == "Increased after 3 weeks for deeper sleep"
    assert [s["dose"] for s in updated["dose_history"]] == ["200 mg", "400 mg"]
    assert [s["effective_on"] for s in updated["dose_history"]] == ["2026-02-01", "2026-02-20"]

    # 3. PATCH /api/meds/{med_id} with dose change + dose_effective_on appends another titration step
    r_patch = client.patch(
        f"/api/meds/{med['id']}",
        json={
            "dose": "300 mg",
            "dose_effective_on": "2026-03-01",
            "change_note": "Stepped down slightly",
        },
    )
    assert r_patch.status_code == 200, r_patch.text
    patched = r_patch.json()
    assert [s["dose"] for s in patched["dose_history"]] == ["200 mg", "400 mg", "300 mg"]

    # 4. GET /api/meds merges dose_history onto each med row without needing a separate endpoint
    meds_list = client.get("/api/meds").json()["meds"]
    assert len(meds_list) == 1
    assert len(meds_list[0]["dose_history"]) == 3

    # 5. Missing med returns 404 cleanly
    assert (
        client.post(
            "/api/meds/med_missing/dose-change",
            json={"dose": "10 mg", "effective_on": "2026-03-01"},
        ).status_code
        == 404
    )

    # 6. CRITICAL BRIDGE INVARIANT: GET /internal/context stays 100% backward-compatible (intended_effect strictly additive)
    ctx_res = client.get(
        "/internal/context",
        params={"email": "admin@example.com"},
        headers={"X-Internal-Context-Token": cfg.internal_context_token},
    )
    assert ctx_res.status_code == 200
    ctx_meds = ctx_res.json()["data"]["med_regimen"]
    assert len(ctx_meds) == 1
    assert ctx_meds[0] == {
        "name": "Magnesium Glycinate",
        "kind": "supplement",
        "dose": "300 mg",
        "schedule_slot": "bedtime",
        "notes": "30 min before bed",
        "intended_effect": "Reduce middle-of-night awakenings and lengthen sleep",
    }

    # 7. Workspace snapshot exports dose_history in meds_and_labs.json
    from app.routes.deps import export_user_workspace

    uid = app.state.db.get_user_by_email("admin@example.com")["id"]
    ws_dir, _ = export_user_workspace(app.state.db, cfg, uid, tz_name="UTC")
    meds_json = json.loads((ws_dir / "meds_and_labs.json").read_text(encoding="utf-8"))
    assert len(meds_json["regimen"][0]["dose_history"]) == 3
    assert len(meds_json["dose_history"]) == 3


def test_delete_med_dose_history_step_rollback_and_isolation(tmp_path: Path) -> None:
    """DELETE /api/meds/{med_id}/dose-history/{step_id} enforces auth/user/regimen isolation and rolls back regimen state."""
    from dataclasses import replace

    cfg = replace(make_settings(tmp_path), internal_context_token="test-bridge-dose-del")
    app = create_health_app(cfg, runner=FakeRunner())

    anon = TestClient(app)
    assert anon.delete("/api/meds/med_1/dose-history/mdh_1").status_code == 401

    c_admin = TestClient(app)
    c_member = TestClient(app)
    _login(c_admin, "admin@example.com")
    _login(c_member, "member@example.com")

    med = c_admin.post(
        "/api/meds",
        json={
            "name": "Amlodipine",
            "kind": "medication",
            "dose": "5 mg",
            "schedule_slot": "morning",
            "started_on": "2026-02-01",
            "change_note": "Initial 5 mg",
        },
    ).json()
    other_med = c_admin.post(
        "/api/meds",
        json={
            "name": "Vitamin D3",
            "kind": "supplement",
            "dose": "2000 IU",
            "schedule_slot": "morning",
            "started_on": "2026-02-01",
        },
    ).json()

    # Append a mistyped middle step, a valid step, and a mistyped latest step
    s_mid = c_admin.post(
        f"/api/meds/{med['id']}/dose-change",
        json={"dose": "50 mg", "effective_on": "2026-02-10", "change_reason": "Typo 50 mg"},
    ).json()["step"]
    s_real = c_admin.post(
        f"/api/meds/{med['id']}/dose-change",
        json={"dose": "10 mg", "effective_on": "2026-02-20", "change_reason": "Titrated for PM BP"},
    ).json()["step"]
    s_typo_latest = c_admin.post(
        f"/api/meds/{med['id']}/dose-change",
        json={"dose": "100 mg", "effective_on": "2026-03-01", "change_reason": "Accidental extra zero"},
    ).json()["step"]

    # 1. User isolation: member cannot delete admin's dose step
    assert c_member.delete(f"/api/meds/{med['id']}/dose-history/{s_typo_latest['id']}").status_code == 404

    # 2. Regimen isolation: cannot delete med A's step via med B's URL
    assert c_admin.delete(f"/api/meds/{other_med['id']}/dose-history/{s_typo_latest['id']}").status_code == 404

    # 3. Missing med or missing step returns 404
    assert c_admin.delete(f"/api/meds/med_missing/dose-history/{s_typo_latest['id']}").status_code == 404
    assert c_admin.delete(f"/api/meds/{med['id']}/dose-history/mdh_missing").status_code == 404

    # 4. Delete latest mistyped step -> rolls back med_regimen.dose and change_note to prior latest step (10 mg)
    r_del_latest = c_admin.delete(f"/api/meds/{med['id']}/dose-history/{s_typo_latest['id']}")
    assert r_del_latest.status_code == 200, r_del_latest.text
    b_latest = r_del_latest.json()
    assert b_latest["ok"] is True
    assert b_latest["deleted_step"]["id"] == s_typo_latest["id"]
    assert b_latest["med"]["dose"] == "10 mg"
    assert b_latest["med"]["change_note"] == "Titrated for PM BP"
    assert [s["dose"] for s in b_latest["dose_history"]] == ["5 mg", "50 mg", "10 mg"]

    # 5. Delete middle mistyped step -> keeps latest step's dose (10 mg) & change_note intact
    r_del_mid = c_admin.delete(f"/api/meds/{med['id']}/dose-history/{s_mid['id']}")
    assert r_del_mid.status_code == 200, r_del_mid.text
    b_mid = r_del_mid.json()
    assert b_mid["med"]["dose"] == "10 mg"
    assert b_mid["med"]["change_note"] == "Titrated for PM BP"
    assert [s["dose"] for s in b_mid["dose_history"]] == ["5 mg", "10 mg"]

    # 6. Delete 10 mg step -> rolls back to initial 5 mg step
    r_del_real = c_admin.delete(f"/api/meds/{med['id']}/dose-history/{s_real['id']}")
    assert r_del_real.status_code == 200, r_del_real.text
    b_real = r_del_real.json()
    assert b_real["med"]["dose"] == "5 mg"
    assert b_real["med"]["change_note"] == "Initial 5 mg"
    assert len(b_real["dose_history"]) == 1

    # 7. Persisted state in GET /api/meds and /internal/context reflects rolled-back dose
    meds_after = c_admin.get("/api/meds").json()["meds"]
    amlo = next(m for m in meds_after if m["id"] == med["id"])
    assert amlo["dose"] == "5 mg"
    assert len(amlo["dose_history"]) == 1

    ctx_res = c_admin.get(
        "/internal/context",
        params={"email": "admin@example.com"},
        headers={"X-Internal-Context-Token": cfg.internal_context_token},
    )
    assert ctx_res.status_code == 200
    ctx_amlo = next(m for m in ctx_res.json()["data"]["med_regimen"] if m["name"] == "Amlodipine")
    assert ctx_amlo["dose"] == "5 mg"

    # 8. Deleting the sole remaining step via API succeeds cleanly without wiping out med_regimen.dose
    init_step_id = b_real["dose_history"][0]["id"]
    r_del_last = c_admin.delete(f"/api/meds/{med['id']}/dose-history/{init_step_id}")
    assert r_del_last.status_code == 200, r_del_last.text
    assert r_del_last.json()["dose_history"] == []
    assert r_del_last.json()["med"]["dose"] == "5 mg"
