from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_health_app


class FakeRunner:
    def __init__(self, *, parse_response: dict[str, Any] | None = None, advisor_text: str = "") -> None:
        self.parse_response = parse_response
        self.advisor_text = advisor_text
        self.parse_calls: list[dict[str, Any]] = []
        self.turn_calls: list[dict[str, Any]] = []

    def auth_mode_for_role(self, user_role: str) -> str:
        return "subscription" if user_role == "admin" else "api_key"

    async def cancel(self, scope_key: str) -> bool:
        return True

    async def run_omni_parse(self, **kwargs: Any) -> dict[str, Any]:
        self.parse_calls.append(kwargs)
        if self.parse_response is None:
            return {"ok": False, "error": "fake disabled", "usage": {}}
        return {
            "ok": True,
            "parsed": self.parse_response,
            "usage": {"input_tokens": 120, "output_tokens": 80, "cached_tokens": 0},
            "model": "gemini-helium-low",
            "auth_mode": "subscription",
        }

    async def run_turn(self, **kwargs: Any):
        self.turn_calls.append(kwargs)
        yield {"type": "step", "step": {"index": 1, "tool": "run_command", "detail": "python stats", "duration": 0.4, "state": "DONE"}}
        yield {"type": "delta", "content": self.advisor_text}
        yield {
            "type": "done",
            "content": self.advisor_text,
            "conversation_id": "conv_fake_1",
            "usage": {"input_tokens": 500, "output_tokens": 200, "cached_tokens": 0},
            "steps": [{"index": 1, "tool": "run_command", "detail": "python stats", "duration": 0.4, "state": "DONE"}],
            "model": "gemini-4-neon-medium",
            "auth_mode": "subscription",
            "duration_seconds": 1.2,
        }


def make_settings(tmp_path: Path, allowlist_path: Path | None = None) -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        root_dir=tmp_path,
        data_dir=data_dir,
        health_origin="http://127.0.0.1:8120",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="fake-client",
        app_secret_key="test-secret-key-very-long-123456",
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset({"member@example.com"}),
        gemini_api_key="fake-key",
        member_default_model="gemini-helium-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-high",
        admin_default_effort="high",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "admin-gemini",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "last-active",
        dev_bypass_email="admin@example.com",
        allowlist_file=allowlist_path,
    )


def _login(client: TestClient, email: str = "admin@example.com") -> None:
    r = client.post("/api/auth/dev-login", json={"email": email})
    assert r.status_code == 200, r.text


def test_healthz_and_pwa_shell(tmp_path: Path) -> None:
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    assert client.get("/healthz").json() == {"ok": True}
    assert client.get("/manifest.json").status_code == 200
    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert sw.headers.get("service-worker-allowed") == "/"
    assert client.get("/").status_code == 200


def test_per_user_isolation_and_live_allowlist(tmp_path: Path) -> None:
    allow_file = tmp_path / "allowlist.json"
    allow_file.write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["member@example.com"]}),
        encoding="utf-8",
    )
    app = create_health_app(make_settings(tmp_path, allowlist_path=allow_file), runner=FakeRunner())
    c_admin = TestClient(app)
    c_member = TestClient(app)

    _login(c_admin, "admin@example.com")
    _login(c_member, "member@example.com")

    created = c_admin.post("/api/entries", json={"entry_type": "meal", "title": "Admin French Dip"}).json()
    assert created["title"] == "Admin French Dip"

    # Member must not see or delete Admin's entry
    assert c_member.get("/api/entries").json()["entries"] == []
    assert c_member.delete(f"/api/entries/{created['id']}").status_code == 404

    # Remove member from live allowlist -> immediate 403
    allow_file.write_text(json.dumps({"admins": ["admin@example.com"], "members": []}), encoding="utf-8")
    assert c_member.get("/api/entries").status_code == 403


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


def test_sample_data_correlations_regression_watch_and_doctor_summary(tmp_path: Path) -> None:
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    seed = client.post("/api/sample/seed")
    assert seed.status_code == 200

    dash = client.get("/api/dashboard?days=30").json()
    assert dash["kpis"]["playbook_count"] == 1
    assert dash["kpis"]["testing_count"] == 1
    assert len(dash["correlations"]) >= 2
    # Sample data intentionally includes a slipping Playbook habit ("No caffeine after 1:00 PM")
    assert len(dash["regression_alerts"]) >= 1
    assert dash["regression_alerts"][0]["title"] == "No caffeine after 1:00 PM"

    # Graduate the active testing experiment ("30-min brisk walk after dinner") into Playbook
    testing_int = next(i for i in dash["interventions"] if i["status"] == "testing")
    grad = client.post(
        f"/api/interventions/{testing_int['id']}/graduate",
        json={"proven_effect_summary": "-4.8 mmHg next-morning systolic BP"},
    )
    assert grad.status_code == 200
    assert grad.json()["intervention"]["status"] == "playbook"

    # 1-tap check-in on graduated habit
    chk = client.post(
        f"/api/interventions/{testing_int['id']}/checkin",
        json={"status": "done"},
    )
    assert chk.status_code == 200

    # Urgent BP banner test
    client.post(
        "/api/vitals",
        json={"vital_type": "bp", "systolic": 184, "diastolic": 122, "pulse": 88},
    )
    dash2 = client.get("/api/dashboard?days=30").json()
    assert dash2["urgent_bp"] is not None
    assert dash2["urgent_bp"]["systolic"] == 184

    # 90-Day Doctor Summary
    doc = client.get("/api/doctor-summary?days=90").json()
    assert doc["blood_pressure"]["overall"]["count"] > 20
    assert doc["blood_pressure"]["urgent_ge_180_120_count"] == 1
    assert "Amlodipine" in doc["markdown"]
    assert "Questions for My Clinician" in doc["markdown"]


def test_advisor_streaming_and_one_click_proposal_apply(tmp_path: Path) -> None:
    advisor_reply = (
        "Based on your logs, cutting late dinners looks promising.\n\n"
        "```health-proposal\n"
        '{"action":"start_experiment","title":"Try finishing dinner before 7:30 PM",'
        '"summary":"14-day sleep experiment",'
        '"payload":{"title":"Dinner before 7:30 PM","rule_text":"Finish dinner by 7:30 PM",'
        '"target_metric":"sleep_hours","target_direction":"higher",'
        '"auto_detect_rule":"dinner_before_1930","duration_days":14}}\n'
        "```\n"
        "```health-proposal\n"
        '{"action":"add_doctor_question","title":"Ask about ApoB lab",'
        '"summary":"Follow up on LDL 128 mg/dL",'
        '"payload":{"question":"Should we check ApoB alongside my next lipid panel?"}}\n'
        "```"
    )
    runner = FakeRunner(advisor_text=advisor_reply)
    app = create_health_app(make_settings(tmp_path), runner=runner)
    client = TestClient(app)
    _login(client)

    th = client.post("/api/advisor/threads", json={"title": "Sleep chat"}).json()
    resp = client.post(f"/api/advisor/threads/{th['id']}/chat", json={"message": "How can I sleep better?"})
    assert resp.status_code == 200
    assert "data:" in resp.text

    detail = client.get(f"/api/advisor/threads/{th['id']}").json()
    assert len(detail["proposals"]) == 2
    assert "health-proposal" not in detail["messages"][-1]["content"]

    # Apply both 1-click proposals
    for p in detail["proposals"]:
        ap = client.post(f"/api/advisor/proposals/{p['id']}/apply")
        assert ap.status_code == 200
        assert ap.json()["proposal"]["status"] == "applied"

    # Verify both took effect
    ints = client.get("/api/interventions").json()["interventions"]
    assert any(i["title"] == "Dinner before 7:30 PM" for i in ints)
    prof = client.get("/api/profile").json()
    assert any("ApoB" in q for q in prof["doctor_questions"])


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

    # Doctor Summary formats one-sided ranges cleanly
    doc = client.get("/api/doctor-summary?days=90").json()
    assert "(ref <1.1)" in doc["markdown"]
    assert "(ref >60)" in doc["markdown"]
    assert "Non-fasting sample" in doc["markdown"]
    assert "Rapid Antigen Test**: Neg" in doc["markdown"]


def test_suite_switcher_allowlist_and_auth_me(tmp_path: Path) -> None:
    from dataclasses import replace

    from app.config import derive_suite_app_url, get_suite_apps_for_user

    assert derive_suite_app_url("https://wake.example.com", "health") == "https://health.example.com"
    assert derive_suite_app_url("https://wake.example.com:8443/", "focus") == "https://focus.example.com:8443"
    assert derive_suite_app_url("", "health", base_domain="example.org") == "https://health.example.org"
    assert derive_suite_app_url("", "health") == "http://127.0.0.1:8120"
    assert derive_suite_app_url("https://wake.example.com", "BAD KEY!") == ""

    allow_dir = tmp_path / "allowlists"
    allow_dir.mkdir()
    (allow_dir / "health.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["member@example.com"]}),
        encoding="utf-8",
    )
    (allow_dir / "focus.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": []}),
        encoding="utf-8",
    )
    (allow_dir / "study.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["member@example.com"]}),
        encoding="utf-8",
    )
    (allow_dir / "travel.json").write_text(
        json.dumps({"admins": ["someone-else@example.com"], "members": []}),
        encoding="utf-8",
    )
    (allow_dir / ".hidden.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": []}),
        encoding="utf-8",
    )
    (allow_dir / "broken.json").write_text("{not valid json", encoding="utf-8")

    admin_suite = get_suite_apps_for_user(
        email="admin@example.com",
        allowlist_file=allow_dir / "health.json",
        wake_origin="https://wake.example.com",
        current_app_key="health",
    )
    assert [a["key"] for a in admin_suite["suite_apps"]] == ["study", "health", "focus"]
    assert admin_suite["is_admin"] is True
    assert admin_suite["wake_origin"] == "https://wake.example.com"
    assert next(a for a in admin_suite["suite_apps"] if a["key"] == "health")["current"] is True
    assert next(a for a in admin_suite["suite_apps"] if a["key"] == "focus")["current"] is False

    # Domain mode without Wake Hub (wake_origin="" + base_domain="example.com") still links sibling apps cleanly
    no_wake_suite = get_suite_apps_for_user(
        email="admin@example.com",
        allowlist_file=allow_dir / "health.json",
        wake_origin="",
        base_domain="example.com",
        current_app_key="health",
    )
    assert no_wake_suite["wake_origin"] == ""
    assert [a["url"] for a in no_wake_suite["suite_apps"]] == [
        "https://study.example.com",
        "https://health.example.com",
        "https://focus.example.com",
    ]

    member_suite = get_suite_apps_for_user(
        email="member@example.com",
        allowlist_file=allow_dir / "health.json",
        wake_origin="https://wake.example.com",
        current_app_key="health",
    )
    assert [a["key"] for a in member_suite["suite_apps"]] == ["study", "health"]
    assert member_suite["is_admin"] is False

    # HTTP /api/auth/me & /api/bootstrap: unauthenticated MUST return strict 401; authenticated MUST expose authorized suite
    app = create_health_app(make_settings(tmp_path, allowlist_path=allow_dir / "health.json"), runner=FakeRunner())
    anon_client = TestClient(app)
    for auth_path in ("/api/auth/me", "/api/bootstrap", "/api/me"):
        assert anon_client.get(auth_path).status_code == 401

    member_client = TestClient(app)
    _login(member_client, "member@example.com")
    mem_me = member_client.get("/api/auth/me").json()
    assert mem_me["authenticated"] is True
    assert [a["key"] for a in mem_me["suite"]["suite_apps"]] == ["study", "health"]
    assert mem_me["suite"]["is_admin"] is False
    assert mem_me["suite"]["wake_origin"] == "https://wake.example.com"

    # Domain + wake_mode="none" via /api/auth/me: empty wake_origin, valid domain URLs
    cfg_no_wake = replace(
        make_settings(tmp_path / "nowake", allowlist_path=allow_dir / "health.json"),
        wake_origin="",
        base_domain="example.org",
    )
    app_no_wake = create_health_app(cfg_no_wake, runner=FakeRunner())
    nw_client = TestClient(app_no_wake)
    _login(nw_client, "member@example.com")
    nw_me = nw_client.get("/api/auth/me").json()
    assert nw_me["suite"]["wake_origin"] == ""
    assert [a["url"] for a in nw_me["suite"]["suite_apps"]] == [
        "https://study.example.org",
        "https://health.example.org",
    ]


def test_streaming_proposal_sanitizer_and_zero_leak_sse(tmp_path: Path) -> None:
    from app.prompts import StreamingProposalSanitizer

    # 1. Unit tests: incremental chunk & cumulative snapshot zero-flicker + non-proposal preservation
    inc = StreamingProposalSanitizer("health-proposal")
    sample_stream = [
        "Great progress! ",
        "```py",
        "thon\nprint(1)\n```\n",
        "Try this next:\n",
        "`",
        "``",
        "health-p",
        "roposal\n",
        '{"action":"start_experiment","title":"Earlier dinner","summary":"Before 7:30 PM","payload":{}}\n',
        "```",
        "\nLet me know!",
    ]
    out_chunks: list[str] = []
    prop_events: list[dict[str, Any]] = []
    for piece in sample_stream:
        delta, pev = inc.feed_chunk(piece)
        out_chunks.append(delta)
        if pev:
            prop_events.append(pev)
        # Never expose partial opening fence or raw proposal JSON in incremental deltas
        assert "health-proposal" not in delta
        assert "start_experiment" not in delta
    out_chunks.append(inc.flush_chunk())
    full_safe = "".join(out_chunks)
    assert "```python\nprint(1)\n```" in full_safe
    assert "Great progress!" in full_safe
    assert "Let me know!" in full_safe
    assert "health-proposal" not in full_safe
    assert any("Earlier dinner" in (ev.get("titles") or []) for ev in prop_events)

    # Cumulative snapshot mode
    snap = StreamingProposalSanitizer("health-proposal")
    s1, p1 = snap.feed_snapshot("Hello `")
    assert s1 == "Hello "
    assert p1 is None
    s2, p2 = snap.feed_snapshot("Hello ```health-p")
    assert s2 == "Hello "
    assert p2 is not None and p2["building"] is True
    s3, p3 = snap.feed_snapshot('Hello ```health-proposal\n{"title":"Cut late coffee","action":"start_experiment"}')
    assert s3 == "Hello "
    assert p3 is not None and p3["titles"] == ["Cut late coffee"]

    # False-positive partial prefix (```health-plan) flips building back to False cleanly
    snap_fp = StreamingProposalSanitizer("health-proposal")
    _, fp1 = snap_fp.feed_snapshot("Note ```health-p")
    assert fp1 is not None and fp1["building"] is True
    fp_text, fp2 = snap_fp.feed_snapshot("Note ```health-plan\nwalk daily\n```")
    assert "```health-plan" in fp_text
    assert fp2 is not None and fp2["building"] is False and fp2["count"] == 0

    # Verify collapsed desktop grid uses single minmax(0, 1fr) track (never 0px 0px collapse bug) via shared chassis
    from toolbox_core.ui import UI_STATIC_DIR

    advisor_css = (UI_STATIC_DIR / "advisor.css").read_text(encoding="utf-8")
    assert ".workspace-layout.advisor-collapsed {\n    grid-template-columns: minmax(0, 1fr);\n  }" in advisor_css
    index_html = (Path(__file__).resolve().parents[1] / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert "<!-- TOOLBOX_UI_HEAD -->" in index_html

    # 2. Integration SSE zero-leak on BOTH Advisor Chat AND Weekly Review
    class ChunkedFakeRunner(FakeRunner):
        async def run_turn(self, **kwargs: Any):
            self.turn_calls.append(kwargs)
            parts = [
                "Sleep looks better on walk days.\n\n",
                "`",
                "``health-pro",
                "posal\n",
                '{"action":"start_experiment","title":"Evening 20m walk","summary":"Walk after dinner",',
                '"payload":{"title":"Evening 20m walk","rule_text":"Walk 20 min","target_metric":"sleep_hours","target_direction":"higher","duration_days":14}}\n',
                "```",
            ]
            acc = ""
            for p in parts:
                acc += p
                yield {"type": "delta", "content": acc}
            yield {
                "type": "done",
                "content": acc,
                "conversation_id": "conv_chunked_1",
                "usage": {"input_tokens": 100, "output_tokens": 50, "cached_tokens": 0},
                "steps": [],
                "model": "gemini-4-neon-medium",
                "auth_mode": "subscription",
                "duration_seconds": 0.9,
            }

    app = create_health_app(make_settings(tmp_path), runner=ChunkedFakeRunner())
    client = TestClient(app)
    _login(client)

    def _parse_sse(raw_text: str) -> list[dict[str, Any]]:
        events = []
        for frame in raw_text.split("\n\n"):
            frame = frame.strip()
            if frame.startswith("data:"):
                events.append(json.loads(frame[5:].strip()))
        return events

    # Advisor chat SSE
    th = client.post("/api/advisor/threads", json={"title": "Zero leak test"}).json()
    chat_resp = client.post(f"/api/advisor/threads/{th['id']}/chat", json={"message": "Sleep tips?"})
    assert chat_resp.status_code == 200
    chat_events = _parse_sse(chat_resp.text)
    chat_deltas = [e for e in chat_events if e.get("type") == "delta"]
    assert chat_deltas
    for d in chat_deltas:
        assert "health-proposal" not in d["content"]
        assert "start_experiment" not in d["content"]
        assert not d["content"].endswith("`")
    chat_building = [e for e in chat_events if e.get("type") == "proposal_building"]
    assert any("Evening 20m walk" in (e.get("titles") or []) for e in chat_building)
    chat_done = next(e for e in chat_events if e.get("type") == "done")
    assert len(chat_done["proposals"]) == 1
    assert "health-proposal" not in chat_done["message"]["content"]

    # Weekly review SSE
    rev_resp = client.post("/api/weekly-reviews/generate")
    assert rev_resp.status_code == 200
    rev_events = _parse_sse(rev_resp.text)
    rev_deltas = [e for e in rev_events if e.get("type") == "delta"]
    assert rev_deltas
    for d in rev_deltas:
        assert "health-proposal" not in d["content"]
        assert "start_experiment" not in d["content"]
        assert not d["content"].endswith("`")
    assert any(e.get("type") == "proposal_building" for e in rev_events)
    rev_done = next(e for e in rev_events if e.get("type") == "done")
    assert "health-proposal" not in rev_done["review"]["content"]
    assert len(rev_done["proposals"]) == 1
    assert rev_done["proposal_thread_id"]
    rev_thread = client.get(f"/api/advisor/threads/{rev_done['proposal_thread_id']}").json()
    assert len(rev_thread["proposals"]) == 1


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

    ints = client.get("/api/interventions").json()["interventions"]
    assert {i["id"] for i in ints} == {real_int["id"]}

    prof = client.get("/api/profile").json()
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
    app_js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "state.editingEntryMetrics = { ...(entry.metrics || {}) };" in app_js
    assert "const metrics = { ...(state.editingEntryMetrics || {}) };" in app_js


def test_export_json_and_csv_per_user_isolation(tmp_path: Path) -> None:
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    anon = TestClient(app)
    assert anon.get("/api/export").status_code == 401
    assert anon.get("/api/export?format=csv").status_code == 401

    c_admin = TestClient(app)
    c_member = TestClient(app)
    _login(c_admin, "admin@example.com")
    _login(c_member, "member@example.com")

    c_admin.post("/api/entries", json={"entry_type": "meal", "title": "Admin Salmon Bowl", "local_date": "2026-02-01"})
    c_admin.post("/api/vitals", json={"vital_type": "weight", "weight_lb": 181.2, "local_date": "2026-02-01"})
    c_admin.post("/api/meds", json={"name": "Admin Magnesium", "dose": "400 mg", "schedule_slot": "bedtime"})
    c_admin.post(
        "/api/labs",
        json={"test_date": "2026-02-01", "biomarker": "Admin ApoB", "value_num": 76, "value_text": "76", "unit": "mg/dL"},
    )
    c_member.post("/api/entries", json={"entry_type": "meal", "title": "Member Secret Meal", "local_date": "2026-02-01"})
    c_member.post("/api/vitals", json={"vital_type": "weight", "weight_lb": 140.0, "local_date": "2026-02-01"})

    # JSON export
    r_json = c_admin.get("/api/export?format=json")
    assert r_json.status_code == 200
    assert r_json.headers.get("cache-control") == "no-store"
    assert r_json.headers.get("x-content-type-options") == "nosniff"
    assert 'attachment; filename="health-export-' in (r_json.headers.get("content-disposition") or "")
    body = r_json.json()
    assert body["schema_version"] == 1
    assert body["app"] == "health"
    assert body["exported_at"].endswith("Z")
    assert body["user"]["email"] == "admin@example.com"
    assert [e["title"] for e in body["data"]["entries"]] == ["Admin Salmon Bowl"]
    assert [v["weight_lb"] for v in body["data"]["vitals"]] == [181.2]
    assert [m["name"] for m in body["data"]["meds"]] == ["Admin Magnesium"]
    assert [lb["biomarker"] for lb in body["data"]["labs"]] == ["Admin ApoB"]
    assert "Member Secret Meal" not in r_json.text

    # CSV export
    r_csv = c_admin.get("/api/export?format=csv")
    assert r_csv.status_code == 200
    assert "text/csv" in (r_csv.headers.get("content-type") or "")
    assert r_csv.headers.get("cache-control") == "no-store"
    assert 'attachment; filename="health-export-' in (r_csv.headers.get("content-disposition") or "")
    assert "record_kind,id,local_date,timestamp,type,title" in r_csv.text
    assert "Admin Salmon Bowl" in r_csv.text
    assert "181.2" in r_csv.text
    assert "Member Secret Meal" not in r_csv.text

    # Invalid format rejected
    assert c_admin.get("/api/export?format=xml").status_code == 400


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
        json={"title": "Walk 20m", "rule_text": "Walk 20m daily", "status": "testing"},
    ).json()
    iv_upd = client.patch(
        f"/api/interventions/{iv['id']}",
        json={"title": "Walk 30m", "rule_text": "Walk 30m after dinner", "outcome_notes": "Feeling steady"},
    ).json()
    assert iv_upd["title"] == "Walk 30m" and iv_upd["outcome_notes"] == "Feeling steady"

    # Historical habit dot check-in backfill
    hist_chk = client.post(
        f"/api/interventions/{iv['id']}/checkin",
        json={"local_date": "2026-02-27", "status": "done"},
    )
    assert hist_chk.status_code == 200 and hist_chk.json()["checkin"]["local_date"] == "2026-02-27"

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
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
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


def test_stage3_static_cache_multifile_and_interactive_charts(tmp_path: Path) -> None:
    from toolbox_core.ui import UI_STATIC_DIR

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    charts_js = (static_dir / "charts.js").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    shared_components_css = (UI_STATIC_DIR / "components.css").read_text(encoding="utf-8")

    # Zero manual ?v= strings; content-hashed /static/v/ and /_toolbox/ui/v/ via dynamic index + /sw.js
    assert "<!-- TOOLBOX_UI_HEAD -->" in html
    assert "?v=" not in html
    assert "?v=" not in app_js
    assert not (static_dir / "sw.js").exists()
    assert not (static_dir / "markdown.js").exists()
    assert 'from "./charts.js"' in app_js
    assert 'from "./offline_queue.js"' in app_js

    client = TestClient(create_health_app(make_settings(tmp_path), runner=FakeRunner()))
    rendered_html = client.get("/").text
    assert "/_toolbox/ui/v/" in rendered_html
    assert "/static/v/" in rendered_html
    sw_js = client.get("/sw.js").text
    assert "sw-runtime.js" in sw_js
    for asset in (
        "styles.css",
        "offline_queue.js",
        "charts.js",
        "app.js",
        '"/static/icon-192.png"',
        '"/static/badge-96.png"',
    ):
        assert asset in sw_js

    # Dedicated Settings tab puts Push Reminders at top (before Profile) and hides in print
    assert 'id="tab-settings"' in html
    assert 'id="panel-settings"' in html
    settings_html = html[html.index('id="panel-settings"') :]
    assert settings_html.index('id="push-card"') < settings_html.index('id="profile-form"')
    assert "#panel-settings" in css
    assert '"settings"' in app_js
    # Chromium text-box-trim anonymous-flex-item guard for text-only buttons in shared chassis
    assert ".btn:not(.btn-icon)" in shared_components_css
    assert "align-content: center;" in shared_components_css

    # Canonical single-row topbar (left robot AI toggle + right <tb-suite-menu>), timeframe in Trends tab
    assert 'id="shortcuts-dialog"' in html
    assert 'id="suite-advisor-btn"' not in html
    topbar_html = html[html.index('<header class="topbar') : html.index("</header>")]
    assert "brand-mark" not in topbar_html
    assert 'id="toggle-advisor-btn"' in topbar_html
    assert "<tb-suite-menu" in topbar_html
    assert 'id="user-pill"' not in topbar_html
    assert 'id="logout-btn"' not in topbar_html
    assert 'id="days-select"' not in topbar_html
    trends_html = html[html.index('id="panel-trends"') : html.index('id="panel-meds"')]
    assert 'id="days-select"' in trends_html

    # Multi-file Omni-Log, canonical [ Autofill | Manual ] modal toggles, glucose option, inline marker legend
    assert 'id="omni-file-input" accept="image/*,.pdf" multiple' in html
    for toggle_id in ('id="mf-mode-toggle"', 'id="lf-mode-toggle"', 'id="if-mode-toggle"', 'id="pf-mode-toggle"'):
        assert toggle_id in html
    assert 'id="med-quickfill-box"' not in html
    assert 'id="if-quickfill-box"' not in html
    assert 'value="glucose_mg_dl"' in html
    assert 'id="trends-marker-legend"' in html

    # Interactive touch/keyboard chart tooltips (no <title>-only hover, pixel-clamped bounds)
    assert "chart-tooltip" in charts_js
    assert "chart-hit-col" in charts_js
    assert 'svgEl("title"' not in charts_js
    assert "stage.clientWidth" in charts_js and "tooltip.offsetWidth" in charts_js
    assert "translateX(-50%)" not in css[css.index(".chart-tooltip") : css.index(".chart-tooltip") + 450]
    assert ".tb-autofilled" in shared_components_css
    assert "htmlTableToMarkdown" in app_js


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
    runner = FakeRunner(parse_response=nested_ai_out)
    app = create_health_app(make_settings(tmp_path), runner=runner)
    client = TestClient(app)
    _login(client)

    # Pure BP + pulse takes deterministic fast-path and keeps client local timestamp
    r_bp = client.post(
        "/api/omni-log",
        data={
            "text": "bp 130/79 and pulse 72",
            "local_date": "2026-12-24",
            "occurred_at": "2026-12-24T07:46",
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
    assert v0["recorded_at"] == "2026-12-24T07:46"

    # Compound text goes to AI; nested metrics & heart_rate alias still save intact
    r_mix = client.post(
        "/api/omni-log",
        data={
            "text": "coffee, bp 130/79 and pulse 72",
            "local_date": "2026-12-24",
            "occurred_at": "2026-12-24T08:10",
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
        {"vital_type": "bp", "local_date": "2026-12-24", "recorded_at": "2026-12-24T07:46", "systolic": None, "diastolic": None},
    )
    app.state.db.create_vital(
        uid,
        {"vital_type": "bp", "local_date": "2026-12-24", "recorded_at": "2026-12-24T07:47", "systolic": 135, "diastolic": None},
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
    app_js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "function formatBpReading(" in app_js
    assert "function formatSleepSummary(" in app_js
    assert "summary.textContent = formatBpReading(v.systolic, v.diastolic, v.pulse);" in app_js
    assert "summary.textContent = formatSleepSummary(v);" in app_js
    assert "${v.systolic}/${v.diastolic} mmHg" not in app_js


def test_main_pane_tabs_bar_flex_shrink_guard() -> None:
    import re

    from toolbox_core.ui import UI_STATIC_DIR

    styles_css = (Path(__file__).resolve().parents[1] / "app" / "static" / "styles.css").read_text(encoding="utf-8")
    comp_css = (UI_STATIC_DIR / "components.css").read_text(encoding="utf-8")
    advisor_css = (UI_STATIC_DIR / "advisor.css").read_text(encoding="utf-8")

    # D5-A: single sticky .tabs-bar-wrap (no double-sticky .tabs-bar) + flex-shrink guard in shared chassis
    wrap_match = re.search(r"(?m)^\s*\.tabs-bar-wrap,\s*\.tb-tabs-wrap\s*\{([^}]*)\}", comp_css)
    assert wrap_match, ".tabs-bar-wrap rule missing in shared components.css"
    for decl in ("position: sticky;", "top: 0;", "flex-shrink: 0;"):
        assert decl in wrap_match.group(1), f"Missing {decl!r} in .tabs-bar-wrap"

    tabs_match = re.search(r"(?m)^\s*\.tabs-bar,\s*\.tb-tabs\s*\{([^}]*)\}", comp_css)
    assert tabs_match, ".tabs-bar rule missing in shared components.css"
    tabs_block = tabs_match.group(1)
    assert "position: sticky;" not in tabs_block
    for decl in ("flex-shrink: 0;", "overflow-x: auto;", "scroll-snap-type: inline proximity;"):
        assert decl in tabs_block, f"Missing {decl!r} in .tabs-bar"

    tab_btn_match = re.search(r'(?m)\.tabs-bar \[role="tab"\][^{]*\{([^}]*)\}', comp_css)
    assert tab_btn_match, '.tabs-bar [role="tab"] rule missing in shared components.css'
    assert "flex: none;" in tab_btn_match.group(1)

    main_children_match = re.search(r"(?m)^\s*\.workspace-main > \*,\s*\.main-pane > \*\s*\{([^}]*)\}", advisor_css)
    assert main_children_match, ".workspace-main > *, .main-pane > * rule missing in shared advisor.css"
    assert "flex-shrink: 0;" in main_children_match.group(1)

    banner_match = re.search(r"(?m)^\s*\.alert-banner,\s*\.sample-banner\s*\{([^}]*)\}", styles_css)
    assert banner_match, ".alert-banner, .sample-banner rule missing in styles.css"
    assert "flex-shrink: 0;" in banner_match.group(1)


def test_timeline_editorial_badges_muted_tags_and_sleep_pluralization() -> None:
    import re
    import subprocess

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    styles_css = (static_dir / "styles.css").read_text(encoding="utf-8")

    # Unified editorial badge helpers & muted dot-separated tags in renderTimeline
    assert "const TIMELINE_TYPE_LABELS = Object.freeze({" in app_js
    assert 'createTimelineTypeBadge(e.entry_type, "entry")' in app_js
    assert 'createTimelineTypeBadge(v.vital_type, "vital")' in app_js
    assert "formatTimelineTags(e.tags, e.entry_type)" in app_js

    rt_start = app_js.index("function renderTimeline()")
    rt_end = app_js.index("function renderPlaybookTab(")
    rt_body = app_js[rt_start:rt_end]
    assert "vital_type.toUpperCase()" not in rt_body
    assert "pill-ok" not in rt_body
    assert "tag-chip" not in rt_body
    assert 'tagsEl.className = "timeline-tags"' in rt_body
    assert 'cleanTags.join(" · ")' in rt_body

    # CSS contract for uniform compact editorial badges & muted tags
    badge_match = re.search(r"(?m)^\s*\.tl-type-badge\s*\{([^}]*)\}", styles_css)
    assert badge_match, ".tl-type-badge rule missing in styles.css"
    badge_block = badge_match.group(1)
    for decl in (
        "border-radius: 6px;",
        "background: var(--surface-2);",
        "border: 1px solid var(--border);",
        "min-height: auto;",
    ):
        assert decl in badge_block, f"Missing {decl!r} in .tl-type-badge"
    assert ".tl-type-dot {" in styles_css
    assert ".timeline-tags {" in styles_css

    # Execute actual JS helpers in Node to verify Title Case mapping, tag dedupe, and singular/plural wakeups
    helper_start = app_js.index("const TIMELINE_TYPE_LABELS")
    helper_end = app_js.index("async function copyTextSafe(")
    helper_src = app_js[helper_start:helper_end]
    node_check = (
        helper_src
        + "\n"
        + """
const assert = require("node:assert/strict");
assert.equal(formatTimelineTypeLabel("bp"), "BP");
assert.equal(formatTimelineTypeLabel("sleep"), "Sleep");
assert.equal(formatTimelineTypeLabel("weight"), "Weight");
assert.equal(formatTimelineTypeLabel("checkin"), "Check-in");
assert.equal(formatTimelineTypeLabel("meal"), "Meal");
assert.equal(formatTimelineTypeLabel("activity"), "Activity");
assert.equal(formatTimelineTypeLabel("caffeine"), "Caffeine");
assert.equal(formatTimelineTypeLabel("alcohol"), "Alcohol");
assert.equal(formatTimelineTypeLabel("symptom"), "Symptom");
assert.equal(formatTimelineTypeLabel("water"), "Water");
assert.equal(formatTimelineTypeLabel("note"), "Note");
assert.equal(formatTimelineTypeLabel("stretching"), "Stretching");
assert.deepEqual(formatTimelineTags(["walking", "cardio"], "activity"), ["walking", "cardio"]);
assert.deepEqual(formatTimelineTags(["coffee", "caffeine"], "caffeine"), ["coffee"]);
assert.deepEqual(formatTimelineTags(["high_sodium", "High Sodium", "meal"], "meal"), ["high sodium"]);
assert.equal(formatSleepSummary({ sleep_hours: 6, awakenings: 1 }), "6 hrs · 1 wakeup");
assert.equal(formatSleepSummary({ sleep_hours: 7.5, awakenings: 2 }), "7.5 hrs · 2 wakeups");
assert.equal(formatSleepSummary({ sleep_hours: 1, awakenings: 0 }), "1 hr");
"""
    )
    res = subprocess.run(["node", "-e", node_check], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"Node helper check failed: {res.stderr}"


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


def test_h2_clinical_bp_aha_stage_delta_and_am_pm_series(tmp_path: Path) -> None:
    from datetime import timedelta

    from app.analytics import classify_bp_aha
    from app.tz import today_in_tz

    assert classify_bp_aha(None, 78) is None
    assert classify_bp_aha(116, 74) == {"stage": "Normal", "tone": "ok"}
    assert classify_bp_aha(124, 76) == {"stage": "Elevated", "tone": "warn"}
    assert classify_bp_aha(134, 78) == {"stage": "Stage 1", "tone": "warn"}
    assert classify_bp_aha(122, 84) == {"stage": "Stage 1", "tone": "warn"}
    assert classify_bp_aha(144, 86) == {"stage": "Stage 2", "tone": "danger"}
    assert classify_bp_aha(128, 92) == {"stage": "Stage 2", "tone": "danger"}
    assert classify_bp_aha(182, 110) == {"stage": "Crisis", "tone": "danger"}

    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    today = today_in_tz("UTC")
    # Prior weeks (days 10-20 ago): higher BP (~138/88)
    for d_ago in range(10, 20):
        ds = (today - timedelta(days=d_ago)).isoformat()
        client.post(
            "/api/vitals",
            json={"vital_type": "bp", "local_date": ds, "recorded_at": f"{ds}T07:30", "time_of_day": "am", "systolic": 136, "diastolic": 86},
        )
        client.post(
            "/api/vitals",
            json={"vital_type": "bp", "local_date": ds, "recorded_at": f"{ds}T19:30", "time_of_day": "pm", "systolic": 140, "diastolic": 90},
        )
    # Recent 7 days: improved BP (AM 120/76, PM 126/78 -> daily avg 123/77 -> Elevated)
    for d_ago in range(0, 5):
        ds = (today - timedelta(days=d_ago)).isoformat()
        client.post(
            "/api/vitals",
            json={"vital_type": "bp", "local_date": ds, "recorded_at": f"{ds}T07:30", "time_of_day": "am", "systolic": 120, "diastolic": 76},
        )
        client.post(
            "/api/vitals",
            json={"vital_type": "bp", "local_date": ds, "recorded_at": f"{ds}T20:00", "time_of_day": "pm", "systolic": 126, "diastolic": 78},
        )

    dash = client.get("/api/dashboard?days=30").json()
    kpis = dash["kpis"]
    assert kpis["bp_sys_7d"] == 123
    assert kpis["bp_dia_7d"] == 77
    assert kpis["bp_aha_stage"] == "Elevated"
    assert kpis["bp_aha_tone"] == "warn"
    assert kpis["bp_sys_30d"] > kpis["bp_sys_7d"]
    assert kpis["bp_sys_delta_7d_vs_30d"] == kpis["bp_sys_7d"] - kpis["bp_sys_30d"]
    assert kpis["bp_sys_delta_7d_vs_30d"] < 0
    assert kpis["bp_dia_delta_7d_vs_30d"] == kpis["bp_dia_7d"] - kpis["bp_dia_30d"]

    today_pt = dash["series"][-1]
    assert today_pt["bp_sys_am"] == 120.0
    assert today_pt["bp_dia_am"] == 76.0
    assert today_pt["bp_sys_pm"] == 126.0
    assert today_pt["bp_dia_pm"] == 78.0


def test_h4_daily_guardrails_kpi_fields(tmp_path: Path) -> None:
    from app.tz import today_in_tz

    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    today = today_in_tz("UTC").isoformat()
    client.post(
        "/api/entries",
        json={
            "entry_type": "meal",
            "title": "Ramen & Gyoza",
            "local_date": today,
            "occurred_at": f"{today}T12:30",
            "tags": ["high_sodium"],
            "metrics": {"kcal": 860, "protein_g": 42, "fiber_g": 14, "sodium_mg": 2450},
        },
    )
    client.post(
        "/api/entries",
        json={
            "entry_type": "caffeine",
            "title": "Afternoon Cold Brew",
            "local_date": today,
            "occurred_at": f"{today}T14:45",
            "metrics": {"caffeine_mg": 180},
        },
    )
    client.post(
        "/api/entries",
        json={
            "entry_type": "alcohol",
            "title": "Pinot Noir",
            "local_date": today,
            "occurred_at": f"{today}T20:00",
            "metrics": {"std_drinks": 1.5, "kcal": 190},
        },
    )

    dash = client.get("/api/dashboard?days=30").json()
    kpis = dash["kpis"]
    assert kpis["today_fiber_g"] == 14.0
    assert kpis["today_std_drinks"] == 1.5
    assert kpis["today_late_caffeine_13"] is True
    assert kpis["today_high_sodium"] is True
    assert kpis["today_sodium_mg"] == 2450
    assert kpis["today_caffeine_mg"] == 180


def test_h5_per_med_event_id_undo_prn_and_recent_events(tmp_path: Path) -> None:
    from app.tz import today_in_tz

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


def test_h1_to_h7_static_contract_and_ui_wiring() -> None:
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    charts_js = (static_dir / "charts.js").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")

    for dom_id in (
        'id="frequent-chips-wrap"',
        'id="frequent-chips"',
        'id="daily-guardrails"',
        'id="bp-chart-mode"',
        'id="sleep-chart-mode"',
        'id="chart-checkin"',
        'id="labs-latest-toggle"',
    ):
        assert dom_id in html, f"Missing {dom_id} in index.html"

    # Charts module exports renderMiniSparkline and guards touch focus
    assert "export function renderMiniSparkline(" in charts_js
    assert 'if (lastPointerType === "touch") return;' in charts_js
    assert "renderMiniSparkline" in app_js

    # Zero native popup regressions & zero font: inherit on inputs (iOS anti-zoom via shared base.css)
    from toolbox_core.testing import audit_ios_antizoom_css
    from toolbox_core.ui import UI_STATIC_DIR

    for bad in ("window.confirm(", "window.prompt(", "window.alert("):
        assert bad not in app_js
    assert audit_ios_antizoom_css(static_dir) == []
    base_css = (UI_STATIC_DIR / "base.css").read_text(encoding="utf-8")
    input_rule = base_css[base_css.index("/* Universal iOS Safari Anti-Zoom Guard") : base_css.index("@media (pointer: fine)")]
    assert "font: inherit;" not in input_rule
    assert "font-family: inherit;" in input_rule

    # Modern Web Guidance <progress> separate vendor pseudo-elements (never grouped)
    assert ".busy-progress-bar::-webkit-progress-value" in css
    assert ".busy-progress-bar::-moz-progress-bar" in css
    assert "::-webkit-progress-value,\n.busy-progress-bar::-moz-progress-bar" not in css
    # Guardrail bars use shared compositor-only scaleX .tb-progress-fill
    assert ".guardrail-progress-fill" in css
    assert "tb-progress-fill" in app_js


def test_meds_and_checkin_editorial_polish() -> None:
    import re
    import subprocess

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")

    # Medications card in index.html (inline 1-5 Energy/Mood/Stress block removed — Energy tracked in Evening Check-In)
    assert 'id="meds-checkin-card"' in html
    assert "<h3>Medications</h3>" in html
    for field in ("energy", "mood", "stress"):
        assert f'data-checkin-field="{field}"' not in html
    assert "<h3>Daily Energy (1–5)</h3>" in html

    # renderMedStacks uses compact .tl-type-badge schedule badges, single-line 1-med rows,
    # rectangular toggle chips, and zero giant oval status pills or redundant "Every Friday" copy
    ms_start = app_js.index("function renderMedStacks(")
    ms_end = app_js.index("function prevIsoDateStr(")
    ms_body = app_js[ms_start:ms_end]
    assert "createMedScheduleBadge(" in ms_body
    assert "med-stack-single" in ms_body
    assert "med-prn-row" in ms_body
    assert "pill pill-ok" not in ms_body
    assert "pill pill-warn" not in ms_body
    assert "Every " not in ms_body
    assert "Done this week" not in ms_body

    # CSS contract: rectangular 6px chips, 6px check-in buttons, 44px coarse targets, dot status colors
    chip_match = re.search(r"(?m)^\s*\.med-chip\s*\{([^}]*)\}", css)
    assert chip_match, ".med-chip rule missing in styles.css"
    chip_block = chip_match.group(1)
    assert "border-radius: 6px;" in chip_block
    assert "border-radius: 999px;" not in chip_block
    assert "padding: 0.25rem 0.6rem;" in chip_block
    assert "font-size: 0.82rem;" in chip_block

    rating_match = re.search(r"(?m)^\s*\.rating-pills button\s*\{([^}]*)\}", css)
    assert rating_match, ".rating-pills button rule missing in styles.css"
    assert "border-radius: 6px;" in rating_match.group(1)
    assert "border-radius: 50%;" not in rating_match.group(1)

    assert '.tl-type-badge[data-med-status="taken"] .tl-type-dot' in css
    assert '.tl-type-badge[data-med-status="due"] .tl-type-dot' in css
    assert re.search(r"\.med-chip,\s*\.med-action-btn\s*\{\s*min-block-size:\s*44px;\s*\}", css)

    # Execute actual JS helpers in Node to verify clean non-redundant labels & status text
    helper_start = app_js.index("const MED_SCHEDULE_LABELS")
    helper_end = app_js.index("async function copyTextSafe(")
    helper_src = app_js[helper_start:helper_end]
    node_check = (
        helper_src
        + "\n"
        + """
const assert = require("node:assert/strict");
assert.equal(formatMedScheduleLabel("morning"), "Morning");
assert.equal(formatMedScheduleLabel("evening"), "Evening");
assert.equal(formatMedScheduleLabel("bedtime"), "Bedtime");
assert.equal(formatMedScheduleLabel("with_meals"), "With Meals");
assert.equal(formatMedScheduleLabel("weekly", "friday"), "Weekly · Fri");
assert.equal(formatMedScheduleLabel("weekly", "Monday"), "Weekly · Mon");
assert.equal(formatMedScheduleLabel("prn"), "As Needed");

assert.equal(getMedScheduleStatus({ total_count: 1, taken_count: 1, due_today: true }), "taken");
assert.equal(getMedScheduleStatus({ total_count: 1, taken_count: 0, due_today: true }), "due");
assert.equal(getMedScheduleStatus({ total_count: 1, taken_count: 0, due_today: false, overdue: true }), "due");
assert.equal(getMedScheduleStatus({ total_count: 1, taken_count: 0, due_today: false, overdue: false }), "upcoming");

assert.equal(formatMedSingleStatus({ slot: "morning", total_count: 1, taken_count: 1, due_today: true }).text, "Taken");
assert.equal(formatMedSingleStatus({ slot: "weekly", total_count: 1, taken_count: 0, due_today: false, overdue: false }).text, "");
assert.equal(formatMedSingleStatus({ slot: "weekly", total_count: 1, taken_count: 0, due_today: true, overdue: false }).text, "Due today");
assert.equal(formatMedSingleStatus({ slot: "weekly", total_count: 1, taken_count: 0, due_today: false, overdue: true }).text, "Overdue");

assert.deepEqual(formatMedStackProgress({ slot: "morning", total_count: 2, taken_count: 1, due_today: true }), { text: "1 of 2 taken", tone: "muted" });
assert.deepEqual(formatMedStackProgress({ slot: "morning", total_count: 2, taken_count: 2, due_today: true }), { text: "2 of 2 taken", tone: "ok" });
assert.deepEqual(formatMedStackProgress({ slot: "weekly", total_count: 2, taken_count: 0, due_today: true }), { text: "0 of 2 taken · Due today", tone: "warm" });
"""
    )
    res = subprocess.run(["node", "-e", node_check], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"Node med helper check failed: {res.stderr}"


def test_editorial_badge_pill_system_and_lab_actions_nowrap() -> None:
    import re
    import subprocess

    from toolbox_core.ui import UI_STATIC_DIR

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    comp_css = (UI_STATIC_DIR / "components.css").read_text(encoding="utf-8")
    tokens_css = (UI_STATIC_DIR / "tokens.css").read_text(encoding="utf-8")

    # 1. Type A / B compact 6px editorial badges (via shared toolbox-ui chassis)
    assert "padding-block: 0.42rem;" not in css
    pill_match = re.search(r"(?m)\.badge,\s*\.tb-badge,\s*\.pill\s*\{([^}]*)\}", comp_css)
    assert pill_match, ".pill rule missing in shared components.css"
    pill_block = pill_match.group(1)
    for decl in (
        "border-radius: var(--radius-xs);",
        "font-size: 0.75rem;",
        "font-weight: 600;",
        "line-height: 1.2;",
        "padding: 0.2rem 0.5rem;",
        "white-space: nowrap;",
    ):
        assert decl in pill_block, f"Missing {decl!r} in shared .pill"
    assert "border-radius: 999px;" not in pill_block
    assert "--radius-xs: 6px;" in tokens_css
    assert "color-mix(in oklab, var(--ok) 12%, var(--surface))" in tokens_css
    assert "color-mix(in oklab, var(--warm) 12%, var(--surface))" in tokens_css
    assert "color-mix(in oklab, var(--danger) 12%, var(--surface))" in tokens_css

    for cls in (".pill-ok", ".pill-warn", ".pill-danger", ".pill-accent"):
        assert cls in comp_css, f"{cls} missing in shared components.css"

    # Interactive chips use crisp 6px radius (not 999px)
    for sel in (".step-chip", ".frequent-chip"):
        m = re.search(rf"(?m)^\s*{re.escape(sel)}\s*\{{([^}}]*)\}}", css)
        assert m, f"{sel} missing in styles.css"
        assert "border-radius: 6px;" in m.group(1), f"{sel} must use border-radius: 6px"
        assert "border-radius: 999px;" not in m.group(1), f"{sel} must not use 999px"

    # Type C optically dead-center numeric counter in shared components.css
    count_match = re.search(r"(?m)\.tb-count,\s*\.tab-badge,\s*\.count-pill\s*\{([^}]*)\}", comp_css)
    assert count_match, ".tb-count / .tab-badge rule missing in shared components.css"
    for decl in ("display: inline-grid;", "place-items: center;", "border-radius: 999px;"):
        assert decl in count_match.group(1)

    # Optical trim rules inside @supports (text-box: trim-both cap alphabetic)
    assert "padding-block: 0.28rem;" in comp_css
    assert ".pill:has(*) > span:not(.truncate)" in comp_css
    assert ".tl-type-label" in css

    # 2. Labs table action cell never wraps vertically
    assert 'tdAct.className = "lab-actions";' in app_js
    assert 'actWrap.className = "lab-actions-group";' in app_js
    act_group = re.search(r"(?m)^\s*\.lab-actions-group\s*\{([^}]*)\}", css)
    assert act_group, ".lab-actions-group missing in styles.css"
    for decl in (
        "display: flex;",
        "align-items: center;",
        "justify-content: flex-end;",
        "gap: 0.35rem;",
        "flex-wrap: nowrap;",
        "white-space: nowrap;",
    ):
        assert decl in act_group.group(1), f"Missing {decl!r} in .lab-actions-group"

    # 3. Lab flag Title Case formatting & tone mapping via Node
    helper_start = app_js.index("const LAB_FLAG_LABELS")
    helper_end = app_js.index("async function copyTextSafe(")
    helper_src = app_js[helper_start:helper_end]
    node_check = (
        helper_src
        + "\n"
        + """
const assert = require("node:assert/strict");
assert.equal(formatLabFlagLabel("normal"), "Normal");
assert.equal(formatLabFlagLabel(""), "Normal");
assert.equal(formatLabFlagLabel("high"), "High");
assert.equal(formatLabFlagLabel("low"), "Low");
assert.equal(formatLabFlagLabel("critical"), "Critical");
assert.equal(formatLabFlagLabel("borderline"), "Borderline");
assert.equal(formatLabFlagLabel("abnormal"), "Abnormal");
assert.equal(getLabFlagToneClass("normal"), "pill-ok");
assert.equal(getLabFlagToneClass("high"), "pill-warn");
assert.equal(getLabFlagToneClass("low"), "pill-warn");
assert.equal(getLabFlagToneClass("borderline"), "pill-warn");
assert.equal(getLabFlagToneClass("abnormal"), "pill-danger");
assert.equal(getLabFlagToneClass("critical"), "pill-danger");
assert.equal(formatStatusLabel("paused"), "Paused");
assert.equal(formatStatusLabel("archived"), "Archived");
assert.equal(formatStatusLabel("playbook"), "Habit");
"""
    )
    res = subprocess.run(["node", "-e", node_check], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"Node badge helper check failed: {res.stderr}"


def test_sodium_guardrail_high_sodium_day_fix(tmp_path: Path) -> None:
    from datetime import date, timedelta

    from app.analytics import build_daily_series

    ref = date(2026, 12, 24)
    d_under = ref.isoformat()
    d_over = (ref - timedelta(days=1)).isoformat()
    d_unquant = (ref - timedelta(days=2)).isoformat()

    entries = [
        # 1,203mg total with one high_sodium-tagged sandwich -> MUST NOT be high_sodium_day!
        {
            "entry_type": "meal",
            "local_date": d_under,
            "occurred_at": f"{d_under}T08:15",
            "title": "Oatmeal & berries",
            "tags": ["whole_foods"],
            "metrics": {"kcal": 320, "sodium_mg": 153},
        },
        {
            "entry_type": "meal",
            "local_date": d_under,
            "occurred_at": f"{d_under}T12:30",
            "title": "Turkey & cheese sandwich",
            "tags": ["high_sodium", "lunch"],
            "metrics": {"kcal": 580, "sodium_mg": 1050},
        },
        # 2,400mg total -> MUST be high_sodium_day
        {
            "entry_type": "meal",
            "local_date": d_over,
            "occurred_at": f"{d_over}T19:00",
            "title": "Ramen bowl",
            "tags": ["high_sodium"],
            "metrics": {"kcal": 900, "sodium_mg": 2400},
        },
        # 0mg logged + high_sodium tag -> MUST still flag high_sodium_day
        {
            "entry_type": "meal",
            "local_date": d_unquant,
            "occurred_at": f"{d_unquant}T13:00",
            "title": "Salty takeout (unquantified)",
            "tags": ["high_sodium"],
            "metrics": {"kcal": 700},
        },
    ]

    series = {r["date"]: r for r in build_daily_series(entries, [], [], days=5, end_date=ref)}
    assert series[d_under]["sodium_mg"] == 1203
    assert series[d_under]["has_high_sodium_meal"] is True
    assert series[d_under]["high_sodium_day"] is False

    assert series[d_over]["sodium_mg"] == 2400
    assert series[d_over]["has_high_sodium_meal"] is True
    assert series[d_over]["high_sodium_day"] is True

    assert series[d_unquant]["sodium_mg"] == 0
    assert series[d_unquant]["has_high_sodium_meal"] is True
    assert series[d_unquant]["high_sodium_day"] is True

    # End-to-end API KPI check
    from app.tz import today_in_tz

    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)
    today_s = today_in_tz("UTC").isoformat()
    client.post(
        "/api/entries",
        json={
            "entry_type": "meal",
            "title": "Turkey & cheese sandwich",
            "local_date": today_s,
            "occurred_at": f"{today_s}T12:20",
            "tags": ["high_sodium"],
            "metrics": {"kcal": 540, "protein_g": 34, "sodium_mg": 1203},
        },
    )
    kpis = client.get("/api/dashboard?days=14").json()["kpis"]
    assert kpis["today_sodium_mg"] == 1203
    assert kpis["today_high_sodium"] is False
    assert kpis["today_has_high_sodium_meal"] is True
    assert kpis["today_high_sodium_meal_count"] == 1

    # Second high_sodium-tagged snack still under 1,725mg increments real count without flagging high_sodium_day
    client.post(
        "/api/entries",
        json={
            "entry_type": "meal",
            "title": "Salted pretzels",
            "local_date": today_s,
            "occurred_at": f"{today_s}T15:30",
            "tags": ["high_sodium"],
            "metrics": {"kcal": 180, "sodium_mg": 380},
        },
    )
    kpis2 = client.get("/api/dashboard?days=14").json()["kpis"]
    assert kpis2["today_sodium_mg"] == 1583
    assert kpis2["today_high_sodium"] is False
    assert kpis2["today_high_sodium_meal_count"] == 2

    # Frontend regression guard: never trigger danger/Over limit solely from high_sodium tag when sod < 2300
    app_js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "sod >= 2300 || highSod" not in app_js
    assert "today_has_high_sodium_meal" in app_js
    assert "today_high_sodium_meal_count" in app_js


def test_habits_on_track_pre_start_masking_and_positive_rules() -> None:
    from datetime import date, timedelta

    from app.analytics import build_daily_series, evaluate_interventions

    ref = date(2026, 12, 24)
    today_s = ref.isoformat()
    yest_s = (ref - timedelta(days=1)).isoformat()
    two_ago_s = (ref - timedelta(days=2)).isoformat()

    entries = [
        # Logs on past 2 days + today (no alcohol, walked 30m today)
        {
            "entry_type": "meal",
            "local_date": two_ago_s,
            "occurred_at": f"{two_ago_s}T12:00",
            "title": "Lunch",
            "tags": [],
            "metrics": {"kcal": 500, "sodium_mg": 600},
        },
        {
            "entry_type": "meal",
            "local_date": yest_s,
            "occurred_at": f"{yest_s}T12:00",
            "title": "Lunch",
            "tags": [],
            "metrics": {"kcal": 500, "sodium_mg": 600},
        },
        {
            "entry_type": "meal",
            "local_date": today_s,
            "occurred_at": f"{today_s}T12:00",
            "title": "Turkey sandwich",
            "tags": ["high_sodium"],
            "metrics": {"kcal": 540, "sodium_mg": 1203},
        },
        {
            "entry_type": "activity",
            "local_date": today_s,
            "occurred_at": f"{today_s}T07:30",
            "title": "Morning brisk walk",
            "tags": ["walking"],
            "metrics": {"duration_min": 30},
        },
    ]
    series = build_daily_series(entries, [], [], days=14, end_date=ref)

    # 1. Brand-new Day 1 absence rule (no_alcohol) -> today is on_track, pre-start days are pre_start, 7d is 0/0!
    iv_day1 = {
        "id": "int_day1",
        "title": "No alcohol + 10-min brain dump",
        "rule_text": "Skip alcohol and write 10-min pre-bed brain dump",
        "status": "testing",
        "target_metric": "sleep_hours",
        "target_direction": "higher",
        "auto_detect_rule": "no_alcohol",
        "outcome_lag_days": 1,
        "start_date": today_s,
        "planned_end_date": (ref + timedelta(days=14)).isoformat(),
        "baseline_days": 14,
    }
    # 2. Multi-day absence rule started 2 days ago -> past days finalize as done, today is on_track -> 7d is 2/2
    iv_multi = {
        "id": "int_multi",
        "title": "No alcohol (multi-day)",
        "rule_text": "Alcohol-free evenings",
        "status": "playbook",
        "target_metric": "sleep_hours",
        "target_direction": "higher",
        "auto_detect_rule": "no_alcohol",
        "outcome_lag_days": 1,
        "start_date": two_ago_s,
        "planned_end_date": (ref + timedelta(days=12)).isoformat(),
        "baseline_days": 14,
    }
    # 3. Positive threshold rule (walk_30m) started today -> immediately auto-marks done once 30m walk logged!
    iv_walk = {
        "id": "int_walk",
        "title": "30-min walk",
        "rule_text": "Walk 30 minutes daily",
        "status": "testing",
        "target_metric": "bp_systolic",
        "target_direction": "lower",
        "auto_detect_rule": "walk_30m",
        "outcome_lag_days": 1,
        "start_date": today_s,
        "planned_end_date": (ref + timedelta(days=14)).isoformat(),
        "baseline_days": 14,
    }

    ev_list, _ = evaluate_interventions([iv_day1, iv_multi, iv_walk], [], series, today=ref)
    by_id = {x["id"]: x for x in ev_list}

    d1 = by_id["int_day1"]
    assert d1["today_status"] == "on_track"
    assert d1["today_source"] == "auto"
    assert d1["adherence_7d_done"] == 0
    assert d1["adherence_7d_total"] == 0
    assert [dot["status"] for dot in d1["recent_dots"]] == [
        "pre_start",
        "pre_start",
        "pre_start",
        "pre_start",
        "pre_start",
        "pre_start",
        "on_track",
    ]

    # Manual "done" check-in overrides today's on_track -> 1/1
    ev_override, _ = evaluate_interventions(
        [iv_day1],
        [{"intervention_id": "int_day1", "local_date": today_s, "status": "done", "source": "manual"}],
        series,
        today=ref,
    )
    assert ev_override[0]["today_status"] == "done"
    assert ev_override[0]["today_source"] == "manual"
    assert ev_override[0]["adherence_7d_done"] == 1
    assert ev_override[0]["adherence_7d_total"] == 1

    # Past days finalize as "done" while today stays "on_track" and streak stays intact at 2
    dm = by_id["int_multi"]
    assert dm["today_status"] == "on_track"
    assert dm["adherence_7d_done"] == 2
    assert dm["adherence_7d_total"] == 2
    assert dm["streak_days"] == 2
    assert dm["recent_dots"][-3]["status"] == "done"
    assert dm["recent_dots"][-2]["status"] == "done"
    assert dm["recent_dots"][-1]["status"] == "on_track"

    # Positive rule auto-marks done immediately today
    dw = by_id["int_walk"]
    assert dw["today_status"] == "done"
    assert dw["today_source"] == "auto"
    assert dw["adherence_7d_done"] == 1
    assert dw["adherence_7d_total"] == 1

    # Frontend guard: clicking an auto-missed past dot overrides to 'done' (not no-op 'clear')
    app_js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(encoding="utf-8")
    dots_fn = app_js[app_js.index("function buildDots7d(") : app_js.index("function buildTodayStatusBadge(")]
    assert 'd.source === "auto"' in dots_fn
    assert '? "done"' in dots_fn


def test_outcome_lag_days_pairing_and_inference(tmp_path: Path) -> None:
    from datetime import date, timedelta

    from app.analytics import build_daily_series, evaluate_interventions
    from app.db import infer_outcome_lag_days

    assert infer_outcome_lag_days(target_metric="sleep_hours", auto_detect_rule="no_alcohol") == 1
    assert infer_outcome_lag_days(target_metric="sleep_quality", title="Pre-bed 10-min brain dump") == 1
    assert infer_outcome_lag_days(target_metric="bp_systolic", auto_detect_rule="sodium_under_2300") == 1
    assert infer_outcome_lag_days(target_metric="energy", title="Morning sunlight walk") == 0

    # Construct 12 days ending 2026-12-24; experiment starts 2026-12-20 (baseline_days=5 -> Dec 15..19).
    # With outcome_lag_days=1:
    # - Baseline habit days Dec 15..19 pair with outcomes on Dec 16..20 (all 6.0h -> baseline_avg = 6.0).
    #   Crucially, Dec 20 morning sleep (6.0h, from night of Dec 19) is in BASELINE, NOT during!
    # - During habit days Dec 20..23 pair with outcomes on Dec 21..24 (all 7.5h -> during_avg = 7.5, delta = +1.5).
    ref = date(2026, 12, 24)
    start_s = "2026-12-20"
    vitals = []
    for offset in range(11, -1, -1):
        ds = (ref - timedelta(days=offset)).isoformat()
        hrs = 6.0 if ds <= start_s else 7.5
        vitals.append({"vital_type": "sleep", "local_date": ds, "recorded_at": f"{ds}T07:00", "sleep_hours": hrs})
    series = build_daily_series([], vitals, [], days=14, end_date=ref)

    iv = {
        "id": "int_lag",
        "title": "No alcohol before bed",
        "rule_text": "No alcohol",
        "status": "testing",
        "target_metric": "sleep_hours",
        "target_direction": "higher",
        "auto_detect_rule": "",
        "outcome_lag_days": 1,
        "start_date": start_s,
        "planned_end_date": "2027-01-03",
        "baseline_days": 5,
    }
    ev_list, _ = evaluate_interventions([iv], [], series, today=ref)
    ev = ev_list[0]
    assert ev["outcome_lag_days"] == 1
    assert ev["baseline_avg"] == 6.0
    assert ev["baseline_n"] == 5
    assert ev["during_avg"] == 7.5
    assert ev["during_n"] == 4
    assert ev["delta"] == 1.5
    assert ev["improving"] is True

    # Same-day (lag=0) would have pulled Dec 20's 6.0h into during_avg (averaging 6.0 + 4*7.5 = 7.2)
    iv_same = {**iv, "id": "int_same", "outcome_lag_days": 0}
    ev_same = evaluate_interventions([iv_same], [], series, today=ref)[0][0]
    assert ev_same["during_avg"] == 7.2

    # API auto-infers outcome_lag_days=1 when omitted on sleep evening habit
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)
    created = client.post(
        "/api/interventions",
        json={
            "title": "No alcohol + brain dump",
            "rule_text": "No alcohol and 10-min pre-bed brain dump",
            "status": "testing",
            "target_metric": "sleep_hours",
            "auto_detect_rule": "no_alcohol",
        },
    ).json()
    assert created["outcome_lag_days"] == 1


def test_ideas_backlog_and_protocols_crud_proposals_and_legacy_migration(tmp_path: Path) -> None:
    import sqlite3

    from app.db import Database
    from app.prompts import build_advisor_prompt

    # 1. Backwards-compatible migration from a legacy DB lacking outcome_lag_days & protocols table
    legacy_db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(legacy_db_path)
    conn.executescript(
        """
        CREATE TABLE users (
            id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL DEFAULT '',
            picture TEXT NOT NULL DEFAULT '', role TEXT NOT NULL DEFAULT 'member',
            created_at TEXT NOT NULL, last_login_at TEXT NOT NULL
        );
        CREATE TABLE interventions (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL, title TEXT NOT NULL, rule_text TEXT NOT NULL,
            hypothesis TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'testing',
            target_metric TEXT NOT NULL DEFAULT 'sleep_hours', target_direction TEXT NOT NULL DEFAULT 'higher',
            auto_detect_rule TEXT NOT NULL DEFAULT '', start_date TEXT NOT NULL,
            planned_end_date TEXT NOT NULL DEFAULT '', graduated_at TEXT NOT NULL DEFAULT '',
            archived_at TEXT NOT NULL DEFAULT '', baseline_days INTEGER NOT NULL DEFAULT 14,
            proven_effect_summary TEXT NOT NULL DEFAULT '', outcome_notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        INSERT INTO users VALUES ('usr_legacy', 'legacy@example.com', 'Legacy', '', 'admin', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
        INSERT INTO interventions (id, user_id, title, rule_text, status, start_date, created_at, updated_at)
        VALUES ('int_old', 'usr_legacy', 'Old Walk', 'Walk 20m', 'testing', '2026-01-01', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
        """
    )
    conn.commit()
    conn.close()

    migrated = Database(legacy_db_path)
    old_iv = migrated.get_intervention("usr_legacy", "int_old")
    assert old_iv is not None and old_iv["outcome_lag_days"] == 0
    assert migrated.list_protocols("usr_legacy") == []
    p_mig = migrated.create_protocol("usr_legacy", {"title": "Migrated Protocol", "body_md": "Step 1"})
    assert p_mig["title"] == "Migrated Protocol"

    # 2. Full API flow: Ideas / Up Next, Start 14-Day Trial, Protocols CRUD, Proposals, Export & Workspace
    advisor_reply = (
        "Here is a 2:30 AM wake-up toolkit and a future experiment idea to queue up.\n\n"
        "```health-proposal\n"
        '{"action":"save_experiment_idea","title":"Queue idea: Morning bright light 15m",'
        '"summary":"Test morning outdoor light once current sleep trial wraps.",'
        '"payload":{"title":"Morning bright light 15 min","rule_text":"Get 15 min outdoor light within 30 min of waking",'
        '"hypothesis":"Anchors circadian rhythm to prevent 2:30 AM wakeups.","target_metric":"sleep_quality",'
        '"target_direction":"higher","outcome_lag_days":1,"duration_days":14}}\n'
        "```\n"
        "```health-proposal\n"
        '{"action":"save_protocol","title":"Save 2:30 AM Circuit Breaker Protocol",'
        '"summary":"CBT-I stimulus control checklist for middle-of-the-night awakenings.",'
        '"payload":{"title":"2:30 AM Circuit Breaker Protocol (CBT-I)",'
        '"when_to_use":"Wide awake >20 min in the middle of the night",'
        '"body_md":"1. **Do not check the clock.**\\n2. Leave bed after ~20 min to a dim chair.\\n3. Read a dull paper book until drowsy.",'
        '"tags":["sleep","cbti","middle_of_night"]}}\n'
        "```"
    )
    runner = FakeRunner(advisor_text=advisor_reply)
    cfg = make_settings(tmp_path)
    app = create_health_app(cfg, runner=runner)
    client = TestClient(app)
    other = TestClient(app)
    _login(client, "admin@example.com")
    _login(other, "member@example.com")

    # Chat creates both save_experiment_idea and save_protocol proposals
    th = client.post("/api/advisor/threads", json={"title": "2:30 AM wakeups"}).json()
    chat_r = client.post(f"/api/advisor/threads/{th['id']}/chat", json={"message": "What do I do when I wake at 2:30 AM?"})
    assert chat_r.status_code == 200
    detail = client.get(f"/api/advisor/threads/{th['id']}").json()
    assert [p["action"] for p in detail["proposals"]] == ["save_experiment_idea", "save_protocol"]

    for pr in detail["proposals"]:
        ap = client.post(f"/api/advisor/proposals/{pr['id']}/apply")
        assert ap.status_code == 200, ap.text
        assert ap.json()["proposal"]["status"] == "applied"

    dash = client.get("/api/dashboard?days=30").json()
    ideas = [i for i in dash["interventions"] if i["status"] == "idea"]
    assert len(ideas) == 1
    idea = ideas[0]
    assert idea["title"] == "Morning bright light 15 min"
    assert idea["days_active"] == 0
    assert idea["recent_dots"] == []
    assert idea["regression_alert"] is None
    assert dash["kpis"]["ideas_count"] == 1

    # Start 14-Day Trial transition on the saved idea
    started = client.patch(
        f"/api/interventions/{idea['id']}",
        json={"status": "testing", "start_date": "2026-12-24", "planned_end_date": "2027-01-07"},
    )
    assert started.status_code == 200
    assert started.json()["status"] == "testing"

    # Promoting an older Idea -> Testing via Edit modal (PATCH status='testing' without start_date) resets start_date to today!
    from datetime import timedelta

    from app.tz import today_in_tz

    today_utc = today_in_tz("UTC")
    old_start = (today_utc - timedelta(days=30)).isoformat()
    old_end = (today_utc - timedelta(days=9)).isoformat()  # 21-day planned length
    stale_idea = client.post(
        "/api/interventions",
        json={
            "title": "Stale Backlog Idea",
            "rule_text": "Test fresh start date on promotion",
            "status": "idea",
            "start_date": old_start,
            "planned_end_date": old_end,
        },
    ).json()
    promoted = client.patch(f"/api/interventions/{stale_idea['id']}", json={"status": "testing"}).json()
    today_iso = today_utc.isoformat()
    assert promoted["status"] == "testing"
    assert promoted["start_date"] == today_iso
    assert promoted["planned_end_date"] == (today_utc + timedelta(days=21)).isoformat()
    dash_promoted = client.get("/api/dashboard?days=30").json()
    eval_promoted = next(i for i in dash_promoted["interventions"] if i["id"] == stale_idea["id"])
    assert eval_promoted["days_active"] == 1
    assert eval_promoted["planned_days"] == 21
    # Clean up stale_idea so downstream counts stay exact
    assert client.delete(f"/api/interventions/{stale_idea['id']}").status_code == 200

    # Protocols CRUD + per-user isolation
    protos = client.get("/api/protocols").json()["protocols"]
    assert len(protos) == 1
    proto = protos[0]
    assert proto["title"] == "2:30 AM Circuit Breaker Protocol (CBT-I)"
    assert proto["tags"] == ["sleep", "cbti", "middle_of_night"]
    assert proto["source"] == "advisor"
    assert len(dash["protocols"]) == 1

    # Member cannot read or delete admin's protocol
    assert other.get("/api/protocols").json()["protocols"] == []
    assert other.delete(f"/api/protocols/{proto['id']}").status_code == 404

    # PATCH & manual POST protocol
    upd_p = client.patch(
        f"/api/protocols/{proto['id']}",
        json={"when_to_use": "Awake >20 min at 2–4 AM", "tags": ["sleep", "cbti"]},
    )
    assert upd_p.status_code == 200
    assert upd_p.json()["when_to_use"] == "Awake >20 min at 2–4 AM"
    assert upd_p.json()["tags"] == ["sleep", "cbti"]

    manual_p = client.post(
        "/api/protocols",
        json={"title": "Travel Recovery Checklist", "when_to_use": "Flight days", "body_md": "- Hydrate\n- Walk 20m"},
    )
    assert manual_p.status_code == 200
    assert client.delete(f"/api/protocols/{manual_p.json()['id']}").status_code == 200

    # Export JSON includes protocols
    exp = client.get("/api/export?format=json").json()
    assert len(exp["data"]["protocols"]) == 1
    assert exp["data"]["protocols"][0]["id"] == proto["id"]

    # Create a new idea so Advisor snapshot & workspace export contain BOTH ideas and protocols
    client.post(
        "/api/interventions",
        json={"title": "Magnesium 30m earlier", "rule_text": "Take Mg at 9:30 PM", "status": "idea"},
    )
    chat2 = client.post(f"/api/advisor/threads/{th['id']}/chat", json={"message": "Check my saved ideas & protocols"})
    assert chat2.status_code == 200
    ws_dir = runner.turn_calls[-1]["workspace_dir"]
    proto_ws = json.loads((ws_dir / "protocols.json").read_text(encoding="utf-8"))
    assert len(proto_ws) == 1 and proto_ws[0]["title"] == "2:30 AM Circuit Breaker Protocol (CBT-I)"

    dash_now = client.get("/api/dashboard?days=30").json()
    prompt_txt = build_advisor_prompt(
        user_message="Review my backlog",
        profile=dash_now["profile"],
        dashboard=dash_now,
        is_followup=False,
    )
    assert "### Saved Experiment Ideas (Up Next)" in prompt_txt
    assert "Magnesium 30m earlier" in prompt_txt
    assert "### Saved Protocols & Reference Guides" in prompt_txt
    assert "2:30 AM Circuit Breaker Protocol (CBT-I)" in prompt_txt
    assert "/workspace/protocols.json" in prompt_txt
    assert "save_experiment_idea" in prompt_txt
    assert "save_protocol" in prompt_txt


def test_timezone_header_auto_and_pin_semantics(tmp_path: Path, monkeypatch) -> None:
    """At 01:30 UTC on Dec 25, America/Los_Angeles is still Dec 24 while Asia/Tokyo is Dec 25."""
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    import app.tz as tz_mod

    fixed_utc = datetime(2026, 12, 25, 1, 30, 0, tzinfo=UTC)
    monkeypatch.setattr(
        tz_mod,
        "now_in_tz",
        lambda tz_name: fixed_utc.astimezone(ZoneInfo(tz_mod.validate_tz(tz_name) or "UTC")),
    )

    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    # New profile defaults to Auto ("") — not Chicago
    prof = client.get("/api/profile", headers={"X-Timezone": "America/Los_Angeles"}).json()
    assert prof["timezone"] == ""
    assert prof["effective_timezone"] == "America/Los_Angeles"

    # Log a meal on Thu Dec 24 and start a no_alcohol experiment on Dec 24
    client.post(
        "/api/entries",
        headers={"X-Timezone": "America/Los_Angeles"},
        json={"entry_type": "meal", "title": "Salmon bowl", "occurred_at": "2026-12-24T12:30"},
    )
    iv = client.post(
        "/api/interventions",
        headers={"X-Timezone": "America/Los_Angeles"},
        json={
            "title": "Alcohol-free nights",
            "rule_text": "No alcohol",
            "status": "testing",
            "auto_detect_rule": "no_alcohol",
        },
    ).json()
    assert iv["start_date"] == "2026-12-24"

    # Pacific client at 5:30 PM PST still sees Thu Dec 24 as Today ("on_track", NOT rolled to Dec 25!)
    dash_la = client.get("/api/dashboard?days=30", headers={"X-Timezone": "America/Los_Angeles"}).json()
    assert dash_la["today"] == "2026-12-24"
    assert dash_la["effective_timezone"] == "America/Los_Angeles"
    ev_la = next(i for i in dash_la["interventions"] if i["id"] == iv["id"])
    assert ev_la["today_status"] == "on_track"
    assert ev_la["recent_dots"][-1]["date"] == "2026-12-24"

    # Traveling to Tokyo (10:30 AM JST on Dec 25): dashboard follows device header automatically
    dash_tyo = client.get("/api/dashboard?days=30", headers={"X-Timezone": "Asia/Tokyo"}).json()
    assert dash_tyo["today"] == "2026-12-25"
    assert dash_tyo["effective_timezone"] == "Asia/Tokyo"
    ev_tyo = next(i for i in dash_tyo["interventions"] if i["id"] == iv["id"])
    assert ev_tyo["recent_dots"][-2]["date"] == "2026-12-24"
    assert ev_tyo["recent_dots"][-2]["status"] == "done"
    assert ev_tyo["recent_dots"][-1]["date"] == "2026-12-25"

    # Explicit pin overrides X-Timezone; invalid timezone rejected with 400
    bad = client.put("/api/profile", json={"timezone": "Mars/Olympus"})
    assert bad.status_code == 400
    pinned = client.put(
        "/api/profile",
        headers={"X-Timezone": "Asia/Tokyo"},
        json={"timezone": "America/Los_Angeles"},
    ).json()
    assert pinned["timezone"] == "America/Los_Angeles"
    assert pinned["effective_timezone"] == "America/Los_Angeles"
    dash_pinned = client.get("/api/dashboard?days=30", headers={"X-Timezone": "Asia/Tokyo"}).json()
    assert dash_pinned["today"] == "2026-12-24"

    # Clearing pin returns to Auto; cookie fallback works for export downloads
    client.put("/api/profile", json={"timezone": ""})
    exp = client.get("/api/export?format=json", cookies={"toolbox_tz": "America/Los_Angeles"})
    assert exp.status_code == 200
    assert "health-export-2026-12-24.json" in exp.headers.get("Content-Disposition", "")

    # Invalid X-Timezone header degrades safely without 500
    safe = client.get("/api/dashboard?days=30", headers={"X-Timezone": "../etc/passwd"})
    assert safe.status_code == 200
    assert safe.json()["effective_timezone"] == "UTC"


class FakePushClient:
    def __init__(self, *, configured: bool = True) -> None:
        self.configured = configured
        self.synced: list[dict[str, Any]] = []
        self.deleted: list[str] = []
        self.marked_done: list[dict[str, Any]] = []
        self.daily_summaries: list[dict[str, Any]] = []
        self.active_sub_ids: set[str] | None = None
        self.test_calls: list[dict[str, Any]] = []
        self.test_response: dict[str, Any] = {"ok": True, "sent": 1, "total": 1, "results": []}

    def sync_subscription(self, **kwargs: Any) -> dict[str, Any]:
        self.synced.append(kwargs)
        sub = kwargs.get("sub") or {}
        if self.active_sub_ids is not None and sub.get("sub_id"):
            self.active_sub_ids.add(str(sub["sub_id"]))
        return {"ok": True}

    def delete_subscription(self, *, sub_id: str) -> None:
        self.deleted.append(sub_id)
        if self.active_sub_ids is not None:
            self.active_sub_ids.discard(sub_id)

    def list_active_sub_ids(self, *, user_id: str) -> set[str] | None:
        return set(self.active_sub_ids) if self.active_sub_ids is not None else None

    def mark_done_safe(self, *, user_id: str, slot: str, local_date: str) -> bool:
        self.marked_done.append({"user_id": user_id, "slot": slot, "local_date": local_date})
        return True

    def update_daily_summary_safe(
        self,
        *,
        user_id: str,
        slot: str,
        local_date: str,
        body: str,
        title: str = "",
    ) -> bool:
        self.daily_summaries.append(
            {"user_id": user_id, "slot": slot, "local_date": local_date, "title": title, "body": body}
        )
        return True

    def send_test(
        self,
        *,
        user_id: str,
        sub_id: str = "",
        title: str | None = None,
        body: str | None = None,
    ) -> dict[str, Any]:
        self.test_calls.append({"user_id": user_id, "sub_id": sub_id, "title": title, "body": body})
        return self.test_response


def test_daily_checkin_log_proposal_nudges_and_mark_done(tmp_path: Path, monkeypatch) -> None:
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    import app.tz as tz_mod

    # 8:15 PM Pacific on 2026-12-24 -> evening mode
    fixed_utc = datetime(2026, 12, 25, 4, 15, tzinfo=UTC)
    monkeypatch.setattr(
        tz_mod,
        "now_in_tz",
        lambda tz_name: fixed_utc.astimezone(ZoneInfo(tz_mod.validate_tz(tz_name) or "UTC")),
    )

    checkin_greeting = (
        "Nice work logging your morning walk! A couple quick wrap-up questions for tonight:\n"
        "1. Did you take an evening BP reading?\n"
        "2. What did you have for dinner and how were energy/mood/stress?"
    )
    checkin_reply = (
        "Got it — here's your 1-click Evening Check-In card:\n\n"
        "```health-proposal\n"
        + json.dumps(
            {
                "action": "log_checkin_items",
                "title": "Save Evening Check-In",
                "summary": "Log PM BP 122/78, dinner, bedtime meds, habit check-off, and ratings.",
                "payload": {
                    "local_date": "2026-12-24",
                    "entries": [
                        {
                            "entry_type": "meal",
                            "title": "Grilled salmon & broccoli",
                            "meal_slot": "dinner",
                            "occurred_at": "2026-12-24T18:45",
                            "tags": ["high_protein", "vegetables"],
                            "metrics": {"kcal": 620, "protein_g": 45, "fiber_g": 8, "sodium_mg": 520},
                        }
                    ],
                    "vitals": [
                        {
                            "vital_type": "bp",
                            "systolic": 122,
                            "diastolic": 78,
                            "pulse": 64,
                            "time_of_day": "pm",
                        }
                    ],
                    "checkin": {"energy": 4, "mood": 5, "stress": 2, "notes": "Felt steady"},
                    "med_stacks": ["bedtime"],
                    "intervention_checkins": [
                        {"title": "30-min evening walk", "status": "done", "notes": "Walked after dinner"}
                    ],
                },
            }
        )
        + "\n```\n\n"
        "```health-proposal\n"
        + json.dumps(
            {
                "action": "set_nudge",
                "title": "Add BP timing reminder",
                "summary": "Note pre/post coffee for BP readings this week.",
                "payload": {"text": "Note if BP was pre-coffee", "prefill": "BP ", "days": 7},
            }
        )
        + "\n```"
    )

    class CheckinRunner(FakeRunner):
        async def run_turn(self, **kwargs: Any):
            self.turn_calls.append(kwargs)
            reply = checkin_greeting if len(self.turn_calls) == 1 else checkin_reply
            yield {"type": "delta", "content": reply}
            yield {
                "type": "done",
                "content": reply,
                "conversation_id": "conv_chk_1",
                "usage": {"input_tokens": 200, "output_tokens": 100, "cached_tokens": 0},
                "steps": [],
                "model": "gemini-4-neon-medium",
                "auth_mode": "subscription",
                "duration_seconds": 0.9,
            }

    runner = CheckinRunner()
    fake_push = FakePushClient(configured=True)
    app = create_health_app(make_settings(tmp_path), runner=runner, push_client=fake_push)
    client = TestClient(app)
    _login(client)
    hdrs = {"X-Timezone": "America/Los_Angeles"}

    # Seed sample data (gives 14-day routine baseline!) + add bedtime med & habit
    assert client.post("/api/sample/seed", headers=hdrs).status_code == 200
    client.post(
        "/api/interventions",
        headers=hdrs,
        json={
            "title": "30-min evening walk",
            "rule_text": "Walk 30 min",
            "status": "testing",
            "target_metric": "bp_systolic",
            "target_direction": "lower",
        },
    )

    # Dashboard at 8:15 PM surfaces evening check-in nudge + routine baseline
    dash = client.get("/api/dashboard?days=30", headers=hdrs).json()
    assert dash["evening_checkin"]["is_evening"] is True
    assert dash["evening_checkin"]["completed"] is False
    nudge_ids = [n["id"] for n in dash["nudges"]]
    assert "evening_checkin" in nudge_ids
    assert dash["routine_baseline"]["bp_days"] >= 3

    # 1. Start Daily Check-In -> streams greeting and creates daily_checkin thread
    res1 = client.post("/api/advisor/daily-checkin", headers=hdrs, json={})
    assert res1.status_code == 200
    events1 = [
        json.loads(line[6:]) for line in res1.text.splitlines() if line.startswith("data: ")
    ]
    assert any(e.get("type") == "done" for e in events1)
    assert len(runner.turn_calls) == 1
    checkin_prompt = runner.turn_calls[0]["prompt"]
    assert "My 14-Day Usual Logging Rhythm" in checkin_prompt
    assert "Today's Rundown" in checkin_prompt
    assert "Today's Energy" in checkin_prompt
    assert "not** ask for Mood or Stress" in checkin_prompt
    assert "subjective_checkin" not in nudge_ids
    thread_id = next(e["thread"]["id"] for e in events1 if e.get("type") == "thread")

    # 2. Second click on same day reuses existing check-in thread without new LLM turn
    res2 = client.post("/api/advisor/daily-checkin", headers=hdrs, json={})
    events2 = [
        json.loads(line[6:]) for line in res2.text.splitlines() if line.startswith("data: ")
    ]
    assert any(e.get("type") == "reused" for e in events2)
    assert len(runner.turn_calls) == 1

    # 3. User replies in check-in thread -> advisor emits log_checkin_items + set_nudge proposals
    res3 = client.post(
        f"/api/advisor/threads/{thread_id}/chat",
        headers=hdrs,
        json={"message": "BP 122/78, salmon & broccoli at 6:45, bedtime meds, energy 4 mood 5 stress 2"},
    )
    assert res3.status_code == 200
    detail = client.get(f"/api/advisor/threads/{thread_id}", headers=hdrs).json()
    props = {p["action"]: p for p in detail["proposals"]}
    assert "log_checkin_items" in props
    assert "set_nudge" in props

    # 4. Apply log_checkin_items -> logs meal, PM BP, checkin, bedtime med, habit & marks evening done
    ap = client.post(f"/api/advisor/proposals/{props['log_checkin_items']['id']}/apply", headers=hdrs)
    assert ap.status_code == 200, ap.text
    logged = ap.json()["result"]["logged"]
    assert len(logged["entries"]) == 1
    assert logged["entries"][0]["title"] == "Grilled salmon & broccoli"
    assert len(logged["vitals"]) == 1
    assert logged["vitals"][0]["systolic"] == 122
    assert logged["checkin"]["mood"] == 5
    assert len(logged["med_stack_events"]) >= 1
    assert len(logged["intervention_checkins"]) == 1

    # Apply set_nudge -> shows up in dashboard nudges and can be deleted via DELETE /api/nudges/{id}
    ap_nudge = client.post(f"/api/advisor/proposals/{props['set_nudge']['id']}/apply", headers=hdrs)
    assert ap_nudge.status_code == 200
    nudge_id = ap_nudge.json()["result"]["nudge"]["id"]

    dash_after = client.get("/api/dashboard?days=30", headers=hdrs).json()
    assert dash_after["evening_checkin"]["completed"] is True
    assert any(n.get("nudge_note_id") == nudge_id for n in dash_after["nudges"])
    assert "evening_checkin" not in [n["id"] for n in dash_after["nudges"]]

    del_resp = client.delete(f"/api/nudges/{nudge_id}", headers=hdrs)
    assert del_resp.status_code == 200
    dash_clean = client.get("/api/dashboard?days=30", headers=hdrs).json()
    assert not any(n.get("nudge_note_id") == nudge_id for n in dash_clean["nudges"])


def test_push_endpoints_and_keygen(tmp_path: Path) -> None:
    from dataclasses import replace

    from app.push_keygen import generate_push_credentials

    creds = generate_push_credentials()
    assert len(creds["PUSH_API_TOKEN"]) == 64
    assert len(creds["VAPID_PUBLIC_KEY"]) >= 80
    assert len(creds["VAPID_PRIVATE_KEY"]) >= 40

    base_cfg = replace(
        make_settings(tmp_path),
        push_worker_url="https://health.example.com",
        push_api_token=creds["PUSH_API_TOKEN"],
        vapid_public_key=creds["VAPID_PUBLIC_KEY"],
    )
    fake_push = FakePushClient(configured=True)
    app = create_health_app(base_cfg, runner=FakeRunner(), push_client=fake_push)
    client = TestClient(app)
    _login(client)
    hdrs = {"X-Timezone": "America/Los_Angeles"}

    cfg_resp = client.get("/api/push/settings", headers=hdrs).json()
    assert cfg_resp["configured"] is True
    assert cfg_resp["vapid_public_key"] == creds["VAPID_PUBLIC_KEY"]
    assert cfg_resp["subscriptions_count"] == 0

    # Subscribe a device -> stored in SQLite and synced to Worker
    sub_resp = client.post(
        "/api/push/subscribe",
        headers=hdrs,
        json={
            "endpoint": "https://fcm.googleapis.com/fcm/send/device-token-abc",
            "p256dh": "BTestP256dhKeyValue1234567890",
            "auth": "TestAuthSecret123",
            "device_label": "Android PWA",
        },
    )
    assert sub_resp.status_code == 200
    sub_id = sub_resp.json()["sub_id"]
    assert sub_resp.json()["synced"] is True
    assert len(fake_push.synced) == 1

    # Update reminder preferences -> re-syncs subscribed device
    pref_resp = client.put(
        "/api/push/preferences",
        headers=hdrs,
        json={
            "evening_enabled": True,
            "evening_time": "21:00",
            "morning_enabled": True,
            "morning_time": "08:00",
            "skip_if_done": True,
        },
    )
    assert pref_resp.status_code == 200
    assert pref_resp.json()["synced_count"] == 1
    assert pref_resp.json()["preferences"]["evening_time"] == "21:00"
    assert pref_resp.json()["preferences"]["morning_enabled"] is True

    # Send test notification -> includes live daily rundown + energy prompt
    test_resp = client.post("/api/push/test", headers=hdrs, json={})
    assert test_resp.status_code == 200
    assert test_resp.json()["sent"] == 1
    assert len(fake_push.test_calls) == 1
    assert "energy" in str(fake_push.test_calls[0]["body"] or "").lower()

    # Reconcile KV-pruned expired subscription on GET /api/push/settings
    fake_push.active_sub_ids = set()
    reconciled = client.get("/api/push/settings", headers=hdrs).json()
    assert reconciled["pruned_expired"] == 1
    assert reconciled["subscriptions_count"] == 0

    # Re-subscribe & unsubscribe cleanly
    sub2 = client.post(
        "/api/push/subscribe",
        headers=hdrs,
        json={
            "endpoint": "https://fcm.googleapis.com/fcm/send/device-token-fresh",
            "p256dh": "BTestP256dhKeyValue1234567890",
            "auth": "TestAuthSecret123",
            "device_label": "Android PWA",
        },
    )
    assert sub2.status_code == 200
    sub_id = sub2.json()["sub_id"]
    unsub = client.delete(f"/api/push/subscribe?sub_id={sub_id}", headers=hdrs)
    assert unsub.status_code == 200
    assert unsub.json()["removed"] == 1
    assert sub_id in fake_push.deleted


def test_android_web_share_target_manifest_sw_and_fallback(tmp_path: Path) -> None:
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)

    # 1. Manifest declares image-only Web Share Target (no text/url params so Android doesn't register text/plain)
    m_resp = client.get("/manifest.json")
    assert m_resp.status_code == 200
    assert m_resp.headers.get("cache-control") == "no-cache"
    manifest = m_resp.json()
    st = manifest.get("share_target")
    assert isinstance(st, dict)
    assert st["action"] == "/share-target"
    assert st["method"] == "POST"
    assert st["enctype"] == "multipart/form-data"
    params = st["params"]
    assert "title" not in params and "text" not in params and "url" not in params
    assert len(params["files"]) == 1
    file_spec = params["files"][0]
    assert file_spec["name"] == "images"
    assert "image/*" in file_spec["accept"]
    assert ".png" in file_spec["accept"]
    assert ".jpg" in file_spec["accept"]
    assert ".pdf" not in file_spec["accept"]
    assert "application/pdf" not in file_spec["accept"]

    # 2. Fallback /share-target routes redirect cleanly (303) instead of 405/404
    post_fb = client.post("/share-target", follow_redirects=False)
    assert post_fb.status_code == 303
    assert post_fb.headers["location"] == "/?share_error=sw_not_ready#tab=today"

    get_fb = client.get("/share-target", follow_redirects=False)
    assert get_fb.status_code == 303
    assert get_fb.headers["location"] == "/#tab=today"

    # 3. Service Worker intercepts POST /share-target, stamps share time, guards CSRF, and cleans cache on logout
    from toolbox_core.ui import UI_STATIC_DIR

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    sw_js = client.get("/sw.js").text
    sw_runtime = (UI_STATIC_DIR / "sw-runtime.js").read_text(encoding="utf-8")
    oq_js = (static_dir / "offline_queue.js").read_text(encoding="utf-8")
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    html = (static_dir / "index.html").read_text(encoding="utf-8")

    assert 'const SHARE_CACHE = "health-tracker-share-v1"' in sw_js
    assert "extraKeepCaches = [SHARE_CACHE]" in sw_js
    assert "cfg.extraKeepCaches" in sw_runtime
    assert "caches.delete(SHARE_CACHE)" in sw_js
    assert 'req.method === "POST" && url.pathname === "/share-target"' in sw_js
    assert "isCrossSiteShareAttempt" in sw_js
    assert 'request.mode !== "navigate"' in sw_js
    assert 'secFetchSite === "cross-site"' in sw_js
    assert "shared_at_ms" in sw_js and "local_date" in sw_js and "occurred_at" in sw_js

    # 4. Frontend share pickup, share-time timestamp preservation, offline fallback, and auth-gate note
    assert 'export const SHARE_CACHE_NAME = "health-tracker-share-v1"' in oq_js
    assert "export async function listPendingShares" in oq_js
    assert "export async function loadPendingShare" in oq_js
    assert "export async function deletePendingShare" in oq_js
    assert "export async function clearPendingShares" in oq_js
    assert "async function drainPendingShares" in app_js
    assert "isInstalledPwaMode()" in app_js
    assert 'id="auth-share-note"' in html
    assert "drainPendingShares({ mode: \"offline\" })" in app_js
    assert "drainPendingShares({ mode: \"online\" })" in app_js


def test_push_keygen_cli_write_env_and_secret_safety(tmp_path: Path, capsys) -> None:
    import stat

    from app.push_keygen import main as keygen_main

    # 1. Default invocation without flags warns and refuses to print secrets
    rc_default = keygen_main([])
    captured_default = capsys.readouterr()
    assert rc_default == 2
    assert "VAPID_PRIVATE_KEY=" not in captured_default.out
    assert "PUSH_API_TOKEN=" not in captured_default.out
    assert "--write-env" in captured_default.err

    # 2. --write-env writes 0600 file and prints ONLY VAPID_PUBLIC_KEY + confirmation (never private key or token!)
    env_file = tmp_path / "push-secrets.env"
    rc_write = keygen_main(["--write-env", str(env_file)])
    captured_write = capsys.readouterr()
    assert rc_write == 0
    assert env_file.is_file()
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600

    kv = {}
    for line in env_file.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            kv[k.strip()] = v.strip()
    assert set(kv.keys()) == {"VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY", "PUSH_API_TOKEN"}
    assert len(kv["PUSH_API_TOKEN"]) == 64
    assert kv["VAPID_PUBLIC_KEY"] in captured_write.out
    assert str(env_file) in captured_write.out
    assert kv["VAPID_PRIVATE_KEY"] not in captured_write.out
    assert kv["VAPID_PRIVATE_KEY"] not in captured_write.err
    assert kv["PUSH_API_TOKEN"] not in captured_write.out
    assert kv["PUSH_API_TOKEN"] not in captured_write.err

    # 3. Re-running --write-env preserves unrelated lines in an existing file and keeps 0600
    env_file.write_text("# Keep comment\nEXISTING_VAR=hello\n" + env_file.read_text(encoding="utf-8"), encoding="utf-8")
    assert keygen_main(["--write-env", str(env_file)]) == 0
    _ = capsys.readouterr()
    updated_text = env_file.read_text(encoding="utf-8")
    assert "# Keep comment" in updated_text
    assert "EXISTING_VAR=hello" in updated_text
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600

    # 4. --print-secrets prints full credentials with stderr warning
    rc_print = keygen_main(["--print-secrets"])
    captured_print = capsys.readouterr()
    assert rc_print == 0
    assert "VAPID_PUBLIC_KEY=" in captured_print.out
    assert "VAPID_PRIVATE_KEY=" in captured_print.out
    assert "PUSH_API_TOKEN=" in captured_print.out
    assert "Warning:" in captured_print.err


def test_origin_csrf_middleware_blocks_cross_origin_mutations(tmp_path: Path) -> None:
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    # Cross-origin mutating requests are rejected with 403
    bad_origin = client.post(
        "/api/entries",
        json={"entry_type": "meal", "title": "Evil Meal"},
        headers={"Origin": "https://evil.example"},
    )
    assert bad_origin.status_code == 403

    bad_null = client.post(
        "/api/entries",
        json={"entry_type": "meal", "title": "Null Origin Meal"},
        headers={"Origin": "null"},
    )
    assert bad_null.status_code == 403

    bad_referer = client.delete(
        "/api/entries/ent_missing",
        headers={"Referer": "https://evil.example/page"},
    )
    assert bad_referer.status_code == 403

    # Matching configured origin succeeds and includes standard security headers
    ok = client.post(
        "/api/entries",
        json={"entry_type": "meal", "title": "Allowed Meal"},
        headers={"Origin": "http://127.0.0.1:8120"},
    )
    assert ok.status_code == 200
    assert ok.headers.get("x-content-type-options") == "nosniff"
    assert ok.headers.get("referrer-policy") == "same-origin"


def test_custom_prompt_override_and_sandbox_isolation(tmp_path: Path, monkeypatch) -> None:
    from app.agent_runner import DockerAgyRunner

    settings = make_settings(tmp_path)
    (settings.data_dir / "custom_prompt.md").write_text(
        "Always emphasize Zone 2 cardio and potassium intake.",
        encoding="utf-8",
    )
    runner = FakeRunner(advisor_text="All set.")
    app = create_health_app(settings, runner=runner)
    client = TestClient(app)
    _login(client)

    th = client.post("/api/advisor/threads", json={"title": "Custom prompt test"}).json()
    resp = client.post(
        f"/api/advisor/threads/{th['id']}/chat",
        json={"message": "What should I focus on?", "active_tab": "trends"},
    )
    assert resp.status_code == 200
    assert runner.turn_calls
    assert "Always emphasize Zone 2 cardio and potassium intake." in runner.turn_calls[-1]["prompt"]
    assert runner.turn_calls[-1]["active_tab"] == "trends"

    # Verify DockerAgyRunner isolates admin OAuth dir and applies sandbox resource overrides
    src_admin = settings.admin_gemini_dir
    (src_admin / "antigravity-cli").mkdir(parents=True)
    (src_admin / "antigravity-cli" / "antigravity-oauth-token-unified").write_text("tok", encoding="utf-8")
    (src_admin / "conversation_summaries.db").write_text("do-not-copy", encoding="utf-8")

    monkeypatch.setenv("TOOLBOX_SANDBOX_MEMORY", "3g")
    real_runner = DockerAgyRunner(settings)
    ws = settings.user_workspace_dir("usr_1")
    cmd, env_file, auth_mode = real_runner._build_docker_cmd(
        container_name="app-run-health-test",
        user_id="usr_1",
        user_role="admin",
        workspace_dir=ws,
        prompt="hi",
        model="gemini-4-neon-medium",
        effort="medium",
    )
    assert env_file is None
    assert auth_mode == "subscription"
    assert "wake-hub.keep-awake=true" in cmd
    assert "--memory=3g" in cmd
    iso_dir = settings.users_dir / "usr_1" / "gemini-state" / "admin"
    assert f"{iso_dir}:/home/student/.gemini" in cmd
    assert f"{src_admin}:/home/student/.gemini" not in cmd
    assert (iso_dir / "antigravity-cli" / "antigravity-oauth-token-unified").is_file()
    assert not (iso_dir / "conversation_summaries.db").exists()


def test_evening_push_rundown_formatter_and_sw_self_heal(tmp_path: Path) -> None:
    from app.analytics import build_evening_push_rundown
    from app.prompts import build_daily_checkin_prompt
    from toolbox_core.ui import UI_STATIC_DIR

    prompt_no_energy = build_daily_checkin_prompt(
        profile={"goals_text": "Stay steady", "health_notes": ""},
        dashboard={
            "today": "2026-12-26",
            "kpis": {},
            "today_summary": {"meal_count": 2, "kcal_est": 1400, "energy": None},
            "routine_baseline": {"window_days": 14, "logged_days": 5},
        },
        current_time_str="20:30",
    )
    assert "Today's Rundown" in prompt_no_energy
    assert "Always ask for today's Energy level (1–5)" in prompt_no_energy
    assert "not** ask for Mood or Stress" in prompt_no_energy

    empty_msg = build_evening_push_rundown({"today_summary": {}, "routine_baseline": {}})
    assert "Nothing logged yet today." in empty_msg
    assert "energy" in empty_msg.lower()
    assert len(empty_msg) <= 250

    busy_msg = build_evening_push_rundown(
        {
            "today_summary": {
                "meal_count": 2,
                "kcal_est": 1340,
                "active_min": 35,
                "bp_systolic": 124.0,
                "bp_diastolic": 79.0,
                "sleep_hours": 7.4,
                "weight_lb": 200.2,
                "has_dinner": False,
                "energy": None,
                "due_med_stacks": [{"slot": "evening", "label": "Evening Medications", "remaining": 1}],
            },
            "routine_baseline": {"bp_pm_days": 5},
        }
    )
    assert "2 meals (~1,340 kcal)" in busy_msg
    assert "35m active" in busy_msg
    assert "BP 124/79" in busy_msg
    assert "7.4h sleep" in busy_msg
    assert "energy (1–5)" in busy_msg.lower()
    assert len(busy_msg) <= 250

    done_energy_msg = build_evening_push_rundown(
        {
            "today_summary": {
                "meal_count": 3,
                "kcal_est": 1900,
                "has_dinner": True,
                "energy": 4,
            },
            "routine_baseline": {},
        }
    )
    assert "How was your energy" not in done_energy_msg
    assert "3 meals" in done_energy_msg

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    sw_js = TestClient(create_health_app(make_settings(tmp_path), runner=FakeRunner())).get("/sw.js").text
    sw_runtime = (UI_STATIC_DIR / "sw-runtime.js").read_text(encoding="utf-8")
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    assert 'addEventListener("pushsubscriptionchange"' in sw_runtime
    assert "onPushSubscriptionChange" in sw_js
    assert "subscribeFreshPushEndpoint" in app_js
    assert "subIdForEndpoint" in app_js


def test_omni_log_clean_chips_and_busy_feedback_contract() -> None:
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")

    # Visible 'Gentle Nudges' and 'Quick Repeat' headings removed while retaining accessible group labels
    assert "Gentle Nudges" not in html
    assert "Quick Repeat" not in html
    assert "frequent-chips-label" not in html
    assert ".frequent-chips-label" not in css
    assert 'id="omni-nudges" class="omni-nudges h-scroll-fade" role="group" aria-label="Gentle daily reminders"' in html
    assert 'id="frequent-chips" class="frequent-chips h-scroll-fade" role="group" aria-label="Frequent quick-repeat entries"' in html

    # Busy feedback markup: topbar activity bar, Omni-Log progress bar, busy pill + elapsed timer, submit button spinner
    for dom_id in (
        'id="app-busy-bar"',
        'id="omni-card"',
        'id="omni-progress"',
        'id="omni-feedback-slot"',
        'id="omni-busy-pill"',
        'id="omni-busy-text"',
        'id="omni-busy-elapsed"',
        'id="omni-submit-label"',
    ):
        assert dom_id in html, f"Missing {dom_id} in index.html"

    # Modern Web Guidance <progress> spinner + slim bar CSS contracts
    assert "progress.loading-spinner:indeterminate" in css
    assert "@supports (background-clip: border-area)" in css
    assert "@supports not (background-clip: border-area)" in css
    assert ".busy-progress-bar::-webkit-progress-value" in css
    assert ".busy-progress-bar::-moz-progress-bar" in css
    assert ".busy-progress-bar:dir(rtl)" in css
    assert "--_used-spinner-duration: 6s;" in css
    assert "--progress-bar-indeterminate-animation-duration: 10s;" in css
    assert "forced-color-adjust: none;" in css

    # JS wiring: re-entry guard, Omni-Log busy lifecycle, global busy bar, button & chip busy helpers
    for sym in (
        "function setOmniBusy(",
        "function updateOmniBusy(",
        "function setOmniStatus(",
        "function beginAppBusy(",
        "function endAppBusy(",
        "function setButtonBusy(",
        "function setChipBusy(",
        "if (_omniBusy) return;",
    ):
        assert sym in app_js, f"Missing {sym} in app.js"

    # Offline queue sync feedback uses a calm auto-dismissing toast rather than persistent Omni-Log text
    assert 'showToast(`Synced ${synced} queued log${synced > 1 ? "s" : ""}`, { tone: "ok", durationMs: 4000 })' in app_js
    assert 'Synced ${synced} queued log${synced > 1 ? "s" : ""}!' not in app_js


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

    # 2. POST /api/interventions/extract (text + screenshot -> 9 normalized fields)
    iv_payload = {
        "title": "Walk 30 min after dinner",
        "rule_text": "Take a brisk 30-minute walk within 30 minutes of finishing dinner.",
        "stage": "testing",
        "target_metric": "glucose_mg_dl",
        "goal_direction": "lower",
        "auto_detect_rule": "walk_30m",
        "outcome_lag_days": 0,
        "trial_days": 21,
        "hypothesis": "Post-prandial walking blunts evening glucose spikes.",
    }
    with patch("toolbox_core.gemini_extract.requests.post", return_value=_mock_gemini(iv_payload)):
        r_iv = client.post(
            "/api/interventions/extract",
            data={"text": "Doctor suggested walking 30 min after dinner for 3 weeks to lower glucose"},
        )
    assert r_iv.status_code == 200, r_iv.text
    iv_body = r_iv.json()
    assert iv_body["ok"] is True
    assert iv_body["photo_purged"] is False
    ex_iv = iv_body["extracted"]
    assert ex_iv["title"] == "Walk 30 min after dinner"
    assert ex_iv["stage"] == "testing"
    assert ex_iv["target_metric"] == "glucose_mg_dl"
    assert ex_iv["goal_direction"] == "lower"
    assert ex_iv["auto_detect_rule"] == "walk_30m"
    assert ex_iv["outcome_lag_days"] == 0
    assert ex_iv["trial_days"] == 21
    assert "glucose" in ex_iv["hypothesis"]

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
    with patch("app.main.extract_pdf_text", return_value=""):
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
    with patch("app.main.extract_pdf_text", return_value=scrubbed):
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


def test_phase6_sleep_lag1_and_welch_t_significance_guard(tmp_path: Path) -> None:
    from app.analytics import compute_correlations

    # Build 20-day series where day i afternoon caffeine reduces day i+1 morning sleep (lag=1)
    # and does NOT affect day i morning sleep!
    series: list[dict[str, Any]] = []
    for i in range(20):
        prev_caf = (i - 1) >= 0 and ((i - 1) % 2 == 0)
        today_caf = i % 2 == 0
        series.append(
            {
                "date": f"2026-03-{i + 1:02d}",
                "has_any_log": True,
                "late_caffeine_13": today_caf,
                "had_alcohol": False,
                "active_min": 0,
                "high_sodium_day": False,
                "late_dinner": False,
                "sleep_hours": 6.0 if prev_caf else 8.0,
                "bp_systolic": None,
                "energy": None,
            }
        )
    corrs = {c["id"]: c for c in compute_correlations(series)}
    assert "late_caffeine_sleep" in corrs
    c_caf = corrs["late_caffeine_sleep"]
    assert c_caf["lag_days"] == 1
    assert c_caf["delta"] == -2.0
    assert c_caf["confidence"] == "strong"

    # Noisy high-variance groups (n>=8 each, small difference) must NOT be labeled "strong"
    noisy_series: list[dict[str, Any]] = []
    yes_outcomes = [3.0, 11.0, 4.0, 10.0, 3.5, 10.5, 4.5, 9.5, 5.0]
    no_outcomes = [3.5, 11.5, 4.5, 10.5, 4.0, 11.0, 5.0, 10.0, 5.5]
    yi = ni = 0
    for i in range(19):
        prev_caf = (i - 1) >= 0 and ((i - 1) % 2 == 0)
        if i == 0:
            sh = 7.0
        elif prev_caf:
            sh = yes_outcomes[yi]
            yi += 1
        else:
            sh = no_outcomes[ni]
            ni += 1
        noisy_series.append(
            {
                "date": f"2026-04-{i + 1:02d}",
                "has_any_log": True,
                "late_caffeine_13": i % 2 == 0,
                "had_alcohol": False,
                "active_min": 0,
                "high_sodium_day": False,
                "late_dinner": False,
                "sleep_hours": sh,
                "bp_systolic": None,
                "energy": None,
            }
        )
    noisy_corrs = {c["id"]: c for c in compute_correlations(noisy_series)}
    assert "late_caffeine_sleep" in noisy_corrs
    assert noisy_corrs["late_caffeine_sleep"]["confidence"] != "strong"

    # Seeded sample data aligns morning sleep with previous-day behaviors (lag=1)
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)
    assert client.post("/api/sample/seed").status_code == 200
    dash = client.get("/api/dashboard?days=35").json()
    sample_corrs = {c["id"]: c for c in dash["correlations"]}
    assert sample_corrs["late_caffeine_sleep"]["lag_days"] == 1
    assert sample_corrs["late_caffeine_sleep"]["delta"] < -0.5
    assert sample_corrs["alcohol_sleep"]["lag_days"] == 1
    assert sample_corrs["alcohol_sleep"]["delta"] < -0.3
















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
    initial = client.get("/api/profile").json()
    for edits in ({}, {"age": 44, "target_weight_lb": 152}):
        if edits:
            client.put("/api/profile", json={"height_in": 70})
        assert client.post("/api/sample/seed").status_code == 200
        assert client.get("/api/profile").json()["age"] == 41
        if edits:
            assert client.put("/api/profile", json=edits).status_code == 200
        assert client.post("/api/sample/clear").status_code == 200
        profile = client.get("/api/profile").json()
        expected = initial if not edits else {**initial, **edits, "height_in": 70}
        for key in ("sample_seeded", "age", "sex", "height_in", "target_weight_lb", "doctor_questions"):
            assert profile[key] == expected[key]
