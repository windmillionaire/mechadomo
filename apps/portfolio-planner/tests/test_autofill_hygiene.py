from __future__ import annotations

import json
import re
from pathlib import Path

from conftest import APP_DIR, login, make_settings
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_portfolio_app
from toolbox_core.testing import assert_toolbox_app_contract


def _make_settings(tmp_path: Path) -> Settings:
    return make_settings(
        tmp_path,
        root_dir=APP_DIR,
        wake_origin="https://hub.example.test",
        app_secret_key="test-secret-portfolio-contract",
        admin_gemini_dir=tmp_path / "admin-gemini",
        activity_file=tmp_path / "last_activity",
    )


def _login(client: TestClient, email: str = "alice@example.com") -> None:
    login(client, email)


def test_portfolio_full_13_point_toolbox_contract() -> None:
    assert_toolbox_app_contract(
        APP_DIR,
        app_key="portfolio",
        strict_ui_chassis=True,
        require_advisor=True,
        require_pwa=True,
        require_feedback=True,
        allow_manual_v=False,
    )


def test_shared_ui_chassis_pwa_and_bootstrap_401(tmp_path: Path) -> None:
    app = create_portfolio_app(_make_settings(tmp_path))
    client = TestClient(app)

    # Index serves versioned /_toolbox/ui/v/<hash>/ + importmap + content-hashed /static/v/<hash>/
    idx = client.get("/")
    assert idx.status_code == 200
    assert "/_toolbox/ui/v/" in idx.text
    assert 'type="importmap"' in idx.text
    assert '"toolbox-ui"' in idx.text
    assert "/static/v/" in idx.text
    assert "?v=" not in idx.text

    # Verify versioned shared UI asset serves with immutable cache header
    m_ui = re.search(r"/_toolbox/ui/v/[a-f0-9]+/tokens\.css", idx.text)
    assert m_ui is not None
    ui_asset = client.get(m_ui.group(0))
    assert ui_asset.status_code == 200
    assert "immutable" in ui_asset.headers.get("cache-control", "")

    # Verify versioned app static asset serves cleanly
    m_app = re.search(r"/static/v/[a-f0-9]+/styles\.css", idx.text)
    assert m_app is not None
    app_asset = client.get(m_app.group(0))
    assert app_asset.status_code == 200
    assert "@layer app" in app_asset.text

    # Verify PWA manifest.json & sw.js (Wake-Portal aware runtime)
    man = client.get("/manifest.json")
    assert man.status_code == 200
    manifest_json = man.json()
    assert manifest_json["background_color"] == "#f8f7f4"
    assert manifest_json["theme_color"] == "#1e663b"
    assert manifest_json["start_url"] == "/"

    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert "sw-runtime.js" in sw.text
    assert "portfolio" in sw.text
    assert sw.headers.get("service-worker-allowed") == "/"
    for mod_path in (
        "app.js",
        "charts.js",
        "js/state.js",
        "js/dom.js",
        "js/api.js",
        "js/auth.js",
        "js/advisor.js",
        "js/quick_paste.js",
        "js/modals/holdings_modals.js",
        "js/views/overview.js",
        "js/views/tax_income.js",
        "js/views/imports.js",
        "js/views/holdings.js",
        "js/views/targets.js",
        "js/views/rebalance.js",
        "js/views/whatif.js",
    ):
        assert mod_path in sw.text, f"Expected /sw.js to precache {mod_path}"

    # Strict 401 unauthenticated on /api/bootstrap, /api/me, and /api/auth/me
    assert client.get("/api/bootstrap").status_code == 401
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/auth/me").status_code == 401

    # Public config parity across /api/public-config and /api/config (deduplicated single route)
    all_route_paths: list[str] = []
    for r in app.router.routes:
        if getattr(r, "path", None):
            all_route_paths.append(str(r.path))
        elif getattr(r, "original_router", None) is not None:
            all_route_paths.extend(str(sr.path) for sr in r.original_router.routes if getattr(sr, "path", None))
    assert all_route_paths.count("/api/public-config") == 1
    pub_cfg = client.get("/api/public-config")
    leg_cfg = client.get("/api/config")
    assert pub_cfg.status_code == 200
    assert leg_cfg.status_code == 200
    pub_data = pub_cfg.json()
    assert pub_data == leg_cfg.json()
    for field in (
        "app_key",
        "app_name",
        "tagline",
        "google_oauth_client_id",
        "wake_origin",
        "dev_bypass_enabled",
        "dev_bypass_active",
        "dev_bypass_email",
        "sentry_frontend_dsn",
        "sentry_environment",
        "sentry_release",
    ):
        assert field in pub_data, f"Missing {field} in /api/public-config"
    assert pub_data["app_key"] == "portfolio"
    assert pub_data["wake_origin"] == "https://hub.example.test"
    assert pub_data["dev_bypass_enabled"] is True
    assert pub_data["dev_bypass_email"] == "alice@example.com"

    # Authenticated /api/bootstrap & /api/me return canonical payload + portfolio extras
    _login(client)
    boot = client.get("/api/bootstrap")
    assert boot.status_code == 200
    boot_data = boot.json()
    assert boot_data["authenticated"] is True
    assert boot_data["app"]["key"] == "portfolio"
    assert boot_data["user"]["email"] == "alice@example.com"
    assert "suite" in boot_data
    assert boot_data["capabilities"]["advisor"] is True
    assert boot_data["capabilities"]["pwa"] is True
    assert boot_data["capabilities"]["feedback"] is True
    assert boot_data["market_data_provider"]


def test_proposal_apply_batch_and_10s_compensating_undo(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_portfolio_app(cfg)
    client = TestClient(app)
    _login(client)

    db = app.state.db
    user = db.get_user_by_email("alice@example.com")
    assert user is not None

    original_policy = db.get_policy(user["id"])
    thread = db.get_or_create_default_thread(user["id"])
    msg = db.add_chat_message(user["id"], thread["id"], role="assistant", content="Proposed changes.")

    # 1. Single apply + 10s compensating Undo on update_policy
    p_policy = db.create_chat_proposal(
        user["id"],
        thread_id=thread["id"],
        message_id=msg["id"],
        action="update_policy",
        title="Tighten drift band",
        summary="Set absolute drift threshold to 2.0%.",
        payload={"drift_abs_threshold_pct": 2.0, "ips_notes": "Tight band test"},
    )
    apply_res = client.post(f"/api/chat/proposals/{p_policy['id']}/apply")
    assert apply_res.status_code == 200
    apply_data = apply_res.json()
    assert apply_data["ok"] is True
    assert apply_data["undoable"] is True
    assert apply_data["proposal"]["status"] == "applied"
    assert apply_data["proposal"]["meta"].get("undo_expires_at")
    assert db.get_policy(user["id"])["drift_abs_threshold_pct"] == 2.0

    undo_res = client.post(f"/api/chat/proposals/{p_policy['id']}/undo")
    assert undo_res.status_code == 200
    assert undo_res.json()["proposal"]["status"] == "undone"
    assert db.get_policy(user["id"])["drift_abs_threshold_pct"] == original_policy["drift_abs_threshold_pct"]
    assert db.get_policy(user["id"])["ips_notes"] == original_policy["ips_notes"]

    # 2. Batch apply + Undo on add_rebalance_action, plus batch dismiss
    p_trade = db.create_chat_proposal(
        user["id"],
        thread_id=thread["id"],
        message_id=msg["id"],
        action="add_rebalance_action",
        title="Buy VXUS",
        summary="Add $2,500 VXUS buy.",
        payload={"action": "buy", "ticker": "VXUS", "amount_usd": 2500.0},
    )
    p_wif = db.create_chat_proposal(
        user["id"],
        thread_id=thread["id"],
        message_id=msg["id"],
        action="create_whatif",
        title="Save NVDA flyer",
        summary="Save 1.5% NVDA flyer.",
        payload={"name": "NVDA 1.5%", "ticker": "NVDA", "sizing_value": 1.5},
    )
    batch = client.post(
        "/api/chat/proposals/batch-apply",
        json={"proposal_ids": [p_trade["id"], p_wif["id"]]},
    )
    assert batch.status_code == 200
    assert len(batch.json()["applied"]) == 2
    assert len(db.list_rebalance_plans(user["id"])) == 1
    assert len(db.list_whatif_scenarios(user["id"])) == 1

    # Undo both batch-applied items cleanly
    assert client.post(f"/api/chat/proposals/{p_trade['id']}/undo").status_code == 200
    assert db.list_rebalance_plans(user["id"]) == []
    assert client.post(f"/api/chat/proposals/{p_wif['id']}/undo").status_code == 200
    assert db.list_whatif_scenarios(user["id"]) == []

    # 3. Expired undo window returns 409
    p_exp = db.create_chat_proposal(
        user["id"],
        thread_id=thread["id"],
        message_id=msg["id"],
        action="update_policy",
        title="Update notes",
        summary="Set IPS notes.",
        payload={"ips_notes": "Locked in"},
    )
    applied_exp = client.post(f"/api/chat/proposals/{p_exp['id']}/apply").json()["proposal"]
    applied_exp["applied_at"] = "2020-01-01T00:00:00Z"
    applied_exp["meta"]["undo_expires_at"] = "2020-01-01T00:00:10Z"
    db.update_chat_proposal_envelope(user["id"], p_exp["id"], applied_exp)
    expired_res = client.post(f"/api/chat/proposals/{p_exp['id']}/undo")
    assert expired_res.status_code == 409

    # 4. Batch dismiss
    p_dis = db.create_chat_proposal(
        user["id"],
        thread_id=thread["id"],
        message_id=msg["id"],
        action="update_policy",
        title="Dismiss me",
        summary="Skip.",
        payload={"ips_notes": "Skip"},
    )
    dis_res = client.post("/api/chat/proposals/dismiss", json={"proposal_ids": [p_dis["id"]]})
    assert dis_res.status_code == 200
    assert dis_res.json()["count"] == 1
    assert db.get_chat_proposal(user["id"], p_dis["id"])["status"] == "dismissed"

    # 5. Workspace manifest generation is secret-free
    ws_dir = cfg.user_workspace_dir(user["id"]) / "advisor"
    app.state.runner.prepare_workspace(ws_dir, user_role="admin", active_tab="overview")
    manifest_path = ws_dir / "_toolbox_manifest.json"
    assert manifest_path.is_file()
    ws_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert ws_manifest["app"]["key"] == "portfolio"
    action_names = {a["action"] for a in ws_manifest["proposal_actions"]}
    assert "update_targets" in action_names
    assert "test-secret" not in manifest_path.read_text(encoding="utf-8")
