from __future__ import annotations

import json
import re
from pathlib import Path

from conftest import make_settings
from fastapi.testclient import TestClient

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
    settings = make_settings(
        tmp_path,
        internal_context_token="bridge-secret-123",
        allowlist_file=al_dir / "giving.json",
    )
    return TestClient(create_giving_app(settings))


def test_giving_full_19_point_toolbox_contract() -> None:
    assert_toolbox_app_contract(
        APP_DIR,
        app_key="giving",
        strict_ui_chassis=True,
        require_advisor=True,
        require_pwa=True,
        require_feedback=True,
        allow_manual_v=False,
        strict_auth_csrf=True,
        strict_sqlite_chassis=True,
        strict_advisor_chassis=True,
        strict_multipart_uploads=True,
        strict_runtime_security=True,
        strict_settings_contract=True,
    )


def test_giving_ui_chassis_routes_sw_and_bootstrap_401(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # Strict 401 on canonical /api/bootstrap and /api/me when unauthenticated
    for path in ("/api/bootstrap", "/api/me"):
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
    assert client.post("/api/auth/dev").status_code == 200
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
    assert client.post("/api/auth/dev").status_code == 200
    thr = client.post("/api/advisor/threads", json={"title": "Undo Check"}).json()
    assert thr["id"] == thr["thread"]["id"]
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

    ap = client.post("/api/advisor/proposals/apply", json={"proposal_id": pid})
    assert ap.status_code == 200
    ap_data = ap.json()
    assert ap_data["ok"] is True
    assert ap_data["undoable"] is True
    assert ap_data["proposal"]["meta"]["undo_expires_at"]
    assert any(o["name"] == "Clean Water Action Fund" for o in client.get("/api/orgs").json())

    undone = client.post("/api/advisor/proposals/undo", json={"proposal_id": pid})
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
    ap2 = client.post("/api/advisor/proposals/apply", json={"proposal_id": pid2})
    assert ap2.status_code == 200
    assert client.get("/api/overview").json()["settings"]["annual_giving_target_usd"] == 25000.0

    undo2 = client.post("/api/advisor/proposals/undo", json={"proposal_id": pid2})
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


def test_giving_advisor_sse_stream_non_phantom_404_and_usage(tmp_path: Path) -> None:
    from collections.abc import AsyncIterator
    from typing import Any

    client = _make_client(tmp_path)
    assert client.post("/api/auth/dev").status_code == 200
    db = client.app.state.db
    user = db.get_user_by_email("alice@example.com")
    assert user is not None

    # Non-existent thread returns 404 without inserting a phantom row
    assert client.get("/api/advisor/threads/thr_missing").status_code == 404
    assert client.get("/api/advisor/threads/thr_missing/messages").status_code == 404
    assert db.list_threads(user["id"]) == []

    seen: dict[str, Any] = {}

    async def _fake_stream_turn(**kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        seen.update(kwargs)
        yield {"type": "text_delta", "text": "Your giving allocation is concentrated in global health."}
        yield {
            "type": "done",
            "clean_text": "Your giving allocation is concentrated in global health.",
            "proposals": [
                {
                    "id": "prop_give_sse_1",
                    "action": "add_candidate_org",
                    "title": "Add GiveDirectly",
                    "summary": "Direct cash transfers",
                    "payload": {"name": "GiveDirectly", "status": "candidate"},
                }
            ],
            "conversation_id": "conv_give_1",
            "model": "gemini-helium-medium",
            "auth_mode": "api_key",
            "steps": [],
            "usage": {"input_tokens": 200, "output_tokens": 100, "cached_tokens": 0},
        }

    client.app.state.runner.stream_turn = _fake_stream_turn
    empty_threads = client.get("/api/advisor/threads").json()
    assert isinstance(empty_threads, list)
    assert empty_threads == []

    thr = client.post("/api/advisor/threads", json={"title": "New Giving Audit"}).json()
    assert thr["ok"] is True
    assert thr["id"]
    assert thr["thread"]["id"] == thr["id"]

    listed_threads = client.get("/api/advisor/threads").json()
    assert isinstance(listed_threads, list)
    assert [t["id"] for t in listed_threads] == [thr["id"]]

    with client.stream(
        "POST",
        "/api/advisor/stream",
        json={"thread_id": thr["id"], "message": "Audit my grants", "timeframe": "12m", "client_context": {"active_tab": "overview"}},
    ) as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())

    assert "event: done" in body
    assert "prop_give_sse_1" in body
    assert seen["active_tab"] == "overview"
    assert (Path(seen["workspace_dir"]) / "giving_state.json").is_file()
    assert (Path(seen["workspace_dir"]) / "organizations_990.json").is_file()

    reloaded = client.get(f"/api/advisor/threads/{thr['id']}").json()["thread"]
    assert reloaded["conversation_id"] == "conv_give_1"
    asst = next(m for m in reloaded["messages"] if m["role"] == "assistant")
    assert asst["proposals"][0]["id"] == "prop_give_sse_1"
    assert asst["proposals"][0]["action"] == "add_candidate_org"
    assert db.get_monthly_usage(user["id"])["total_tokens"] == 300

    applied = client.post("/api/advisor/proposals/apply", json={"proposal_id": "prop_give_sse_1"})
    assert applied.status_code == 200
    assert applied.json()["ok"] is True
    assert any(o["name"] == "GiveDirectly" for o in client.get("/api/orgs").json())

    undone = client.post("/api/advisor/proposals/undo", json={"proposal_id": "prop_give_sse_1"})
    assert undone.status_code == 200
    assert undone.json()["ok"] is True
    assert all(o["name"] != "GiveDirectly" for o in client.get("/api/orgs").json())


def test_giving_unified_settings_and_finance_defaults(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    assert client.get("/api/config").status_code == 404
    assert client.post("/api/auth/dev").status_code == 200

    res = client.get("/api/suite/settings")
    assert res.status_code == 200
    data = res.json()
    schema_keys = [f["key"] for f in data["app"]["schema"]]
    assert schema_keys == ["daf_provider", "review_cadence_months", "sync_suite_tax_rates"]
    assert data["app"]["deep_links"][0]["label"] == "Thesis"
    assert any(b["name"] == "portfolio_context" for b in data["bridges"]["consumes"])
    assert any(b["name"] == "giving_context" for b in data["bridges"]["provides"])
    assert any(h["filename"] == "custom_parsers.py" for h in data["admin"]["custom_hooks"])

    # Update Suite Finance Defaults, workspace app settings, Thesis targets, and Thesis Notes
    patched_suite = client.patch(
        "/api/suite/settings",
        json={
            "finance_defaults": {
                "marginal_tax_rate_pct": 45.2,
                "ltcg_rate_pct": 28.5,
            }
        },
    )
    assert patched_suite.status_code == 200
    patched_app = client.patch(
        "/api/suite/app-settings",
        json={
            "values": {
                "daf_provider": "Fidelity Charitable",
                "review_cadence_months": 6,
            },
            "ai_notes": "Prioritize cost-effective global health grants.",
        },
    )
    assert patched_app.status_code == 200
    patched_thesis = client.patch(
        "/api/settings",
        json={"target_pct_of_portfolio": 2.5, "annual_giving_target_usd": 30000.0},
    )
    assert patched_thesis.status_code == 200
    ov = client.get("/api/overview").json()
    assert ov["settings"]["daf_provider"] == "Fidelity Charitable"
    assert ov["settings"]["review_cadence_months"] == 6
    assert ov["settings"]["target_pct_of_portfolio"] == 2.5
    assert ov["settings"]["annual_giving_target_usd"] == 30000.0
    assert ov["settings"]["thesis_notes"] == "Prioritize cost-effective global health grants."
    assert ov["settings"]["marginal_fed_state_rate_pct"] == 45.2
    assert ov["settings"]["ltcg_rate_pct"] == 28.5
    assert ov["settings"]["tax_rates_source"] == "suite"

    # Manual rate override breaks sync cleanly; explicit re-sync restores Suite defaults
    ov_custom = client.patch("/api/settings", json={"marginal_fed_state_rate_pct": 39.0}).json()
    assert ov_custom["marginal_fed_state_rate_pct"] == 39.0
    assert ov_custom["sync_suite_tax_rates"] is False
    assert ov_custom["tax_rates_source"] == "settings"

    ov_resynced = client.patch("/api/settings", json={"sync_suite_tax_rates": True}).json()
    assert ov_resynced["marginal_fed_state_rate_pct"] == 45.2
    assert ov_resynced["sync_suite_tax_rates"] is True
    assert ov_resynced["tax_rates_source"] == "suite"

    # Portfolio context endpoint & usage endpoint
    assert client.get("/api/portfolio-context").status_code == 200
    usage = client.get("/api/usage").json()
    assert usage["supported"] is True
    assert usage["app"] is not None
    assert isinstance(usage["app"]["by_user"], list)
