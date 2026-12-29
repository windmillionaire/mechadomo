from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_giving_app
from toolbox_core.testing import assert_toolbox_app_contract

APP_DIR = Path(__file__).resolve().parents[1]


def _make_client(tmp_path: Path) -> TestClient:
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    (al_dir / "giving.json").write_text(
        json.dumps({"admins": ["alice@example.com"], "members": []}),
        encoding="utf-8",
    )
    settings = Settings(
        root_dir=tmp_path,
        data_dir=tmp_path / "data",
        giving_origin="http://127.0.0.1:8150",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="",
        app_secret_key="test-secret-key-giving-0123456789abcdef",
        admin_emails=frozenset({"alice@example.com"}),
        member_emails=frozenset(),
        gemini_api_key="",
        member_default_model="gemini-helium-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-medium",
        admin_default_effort="medium",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "gemini-admin",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "run" / "last-active",
        dev_bypass_email="alice@example.com",
        internal_context_token="bridge-secret-123",
        allowlist_file=al_dir / "giving.json",
    )
    return TestClient(create_giving_app(settings))


def test_giving_full_13_point_toolbox_contract() -> None:
    assert_toolbox_app_contract(
        APP_DIR,
        app_key="giving",
        strict_ui_chassis=True,
        require_advisor=True,
        require_pwa=True,
        require_feedback=True,
        allow_manual_v=False,
    )


def test_giving_ui_chassis_routes_sw_and_bootstrap_401(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # Strict 401 on canonical /api/bootstrap and aliases when unauthenticated
    for path in ("/api/bootstrap", "/api/me", "/api/auth/me"):
        resp = client.get(path)
        assert resp.status_code == 401, f"{path} returned {resp.status_code}"

    # Root HTML injects Makita Battery head tags, importmap, and content-hashed app assets (zero ?v=N)
    home = client.get("/")
    assert home.status_code == 200
    html = home.text
    assert "/_toolbox/ui/v/" in html
    assert '"toolbox-ui"' in html
    assert "/static/v/" in html
    assert "?v=" not in html

    # Shared versioned UI assets serve cleanly with immutable cache headers
    ui_match = re.search(r"(/_toolbox/ui/v/[a-zA-Z0-9_-]+/)", html)
    assert ui_match is not None
    ui_prefix = ui_match.group(1)
    for asset in ("tokens.css", "ui.js", "advisor.css", "icons.svg"):
        res = client.get(f"{ui_prefix}{asset}")
        assert res.status_code == 200, f"Missing shared UI asset {asset}"
        assert "immutable" in res.headers.get("cache-control", "")

    # Generated /sw.js serves Makita Battery runtime + Giving offline routes
    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert "javascript" in sw.headers.get("content-type", "")
    assert "sw-runtime.js" in sw.text
    assert "/orgs/" in sw.text
    assert "/api/orgs/" in sw.text

    # Authenticated /api/bootstrap returns canonical envelope + app extras
    assert client.post("/api/auth/dev-login").status_code == 200
    boot = client.get("/api/bootstrap")
    assert boot.status_code == 200
    payload = boot.json()
    assert payload["authenticated"] is True
    assert payload["user"]["email"] == "alice@example.com"
    assert payload["app"]["key"] == "giving"
    assert isinstance(payload["suite"]["suite_apps"], list)
    assert "settings" in payload


def test_giving_proposal_apply_batch_and_10s_compensating_undo(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    assert client.post("/api/auth/dev-login").status_code == 200
    thr = client.post("/api/advisor/threads", json={"title": "Undo Check"}).json()
    db = client.app.state.db

    # 1. Apply add_candidate_org -> undo deletes the newly added org
    saved_msg = db.add_advisor_message(
        thr["id"],
        role="assistant",
        content="Proposing a candidate charity.",
        proposals=[
            {
                "action": "add_candidate_org",
                "title": "Add Clean Water Action Fund",
                "summary": "High-leverage safe water charity",
                "payload": {
                    "name": "Clean Water Action Fund",
                    "ein": "910000244",
                    "cause_slug": "global_health",
                    "status": "candidate",
                },
            }
        ],
    )
    pid = saved_msg["proposals"][0]["id"]

    ap = client.post(f"/api/advisor/proposals/{pid}/apply")
    assert ap.status_code == 200
    ap_data = ap.json()
    assert ap_data["ok"] is True
    assert ap_data["undoable"] is True
    assert ap_data["proposal"]["meta"]["undo_expires_at"]
    assert any(o["name"] == "Clean Water Action Fund" for o in client.get("/api/orgs").json())

    undone = client.post(f"/api/advisor/proposals/{pid}/undo")
    assert undone.status_code == 200
    assert undone.json()["ok"] is True
    assert undone.json()["proposal"]["status"] == "undone"
    assert not any(o["name"] == "Clean Water Action Fund" for o in client.get("/api/orgs").json())

    # 2. Apply update_giving_thesis -> undo restores previous thesis & annual target
    orig_settings = client.get("/api/overview").json()["settings"]
    saved_msg2 = db.add_advisor_message(
        thr["id"],
        role="assistant",
        content="Updating policy.",
        proposals=[
            {
                "action": "update_giving_thesis",
                "title": "Update Annual Giving Target",
                "summary": "Raise target to $25,000",
                "payload": {
                    "annual_giving_target_usd": 25000.0,
                    "thesis_notes": "Focus on top cost-effective global health charities.",
                },
            }
        ],
    )
    pid2 = saved_msg2["proposals"][0]["id"]
    ap2 = client.post(f"/api/advisor/proposals/{pid2}/apply")
    assert ap2.status_code == 200
    assert client.get("/api/overview").json()["settings"]["annual_giving_target_usd"] == 25000.0

    undo2 = client.post(f"/api/advisor/proposals/{pid2}/undo")
    assert undo2.status_code == 200
    restored = client.get("/api/overview").json()["settings"]
    assert restored["annual_giving_target_usd"] == orig_settings["annual_giving_target_usd"]
    assert restored["thesis_notes"] == orig_settings["thesis_notes"]

    # 3. Batch apply & batch dismiss
    saved_msg3 = db.add_advisor_message(
        thr["id"],
        role="assistant",
        content="Multiple proposals.",
        proposals=[
            {
                "action": "add_candidate_org",
                "title": "Add Evidence Lab",
                "summary": "Candidate 1",
                "payload": {"name": "Evidence Action Lab", "status": "candidate"},
            },
            {
                "action": "add_candidate_org",
                "title": "Add Climate Grid",
                "summary": "Candidate 2",
                "payload": {"name": "Climate Grid Initiative", "status": "candidate"},
            },
            {
                "action": "add_candidate_org",
                "title": "Add Dismissed Org",
                "summary": "Candidate 3",
                "payload": {"name": "Should Not Be Added", "status": "candidate"},
            },
        ],
    )
    p_ids = [p["id"] for p in saved_msg3["proposals"]]
    batch = client.post("/api/advisor/proposals/batch-apply", json={"proposal_ids": p_ids[:2]})
    assert batch.status_code == 200
    assert batch.json()["count"] == 2

    dismiss = client.post("/api/advisor/proposals/dismiss", json={"proposal_ids": [p_ids[2]]})
    assert dismiss.status_code == 200
    assert dismiss.json()["count"] == 1
    org_names = {o["name"] for o in client.get("/api/orgs").json()}
    assert "Evidence Action Lab" in org_names
    assert "Climate Grid Initiative" in org_names
    assert "Should Not Be Added" not in org_names
