from __future__ import annotations

import json
import re
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_spending_app
from toolbox_core.testing import assert_toolbox_app_contract
from toolbox_core.ui import get_ui_version_hash

APP_DIR = Path(__file__).resolve().parents[1]


def _make_settings(tmp_path: Path, **overrides) -> Settings:
    al_file = overrides.pop("allowlist_file", tmp_path / "allowlist.json")
    if not al_file.exists():
        al_file.write_text(
            json.dumps({"admins": ["alice@example.com"], "members": ["bob@example.com"]}),
            encoding="utf-8",
        )
    return Settings(
        root_dir=tmp_path,
        data_dir=tmp_path / "data",
        spending_origin="http://testserver",
        wake_origin="https://wake.example.com",
        base_domain="example.com",
        google_oauth_client_id="",
        app_secret_key="test-secret-key-for-contract-tests",
        admin_emails=frozenset({"alice@example.com"}),
        member_emails=frozenset({"bob@example.com"}),
        gemini_api_key="test-key",
        member_default_model="gemini-helium-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-high",
        admin_default_effort="high",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "admin_gemini",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "last-active",
        dev_bypass_email="alice@example.com",
        allowlist_file=al_file,
        admin_auth_mode="antigravity",
        **overrides,
    )


def _login(client: TestClient, email: str = "alice@example.com") -> None:
    resp = client.post("/api/auth/dev", json={"email": email})
    assert resp.status_code == 200


def test_spending_toolbox_app_contract() -> None:
    assert_toolbox_app_contract(
        APP_DIR,
        app_key="spending",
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


def test_spending_shared_ui_routes_sw_and_bootstrap_401(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)
    ui_hash = get_ui_version_hash()

    # 1. Index page injects versioned Makita Battery assets & content-hashed app static URLs
    r_index = client.get("/")
    assert r_index.status_code == 200
    html = r_index.text
    assert f"/_toolbox/ui/v/{ui_hash}/tokens.css" in html
    assert f"/_toolbox/ui/v/{ui_hash}/base.css" in html
    assert f"/_toolbox/ui/v/{ui_hash}/components.css" in html
    assert f"/_toolbox/ui/v/{ui_hash}/advisor.css" in html
    assert f'"toolbox-ui":"/_toolbox/ui/v/{ui_hash}/ui.js"' in html
    assert "/static/v/" in html
    assert "?v=" not in html

    # 2. Versioned shared UI chassis assets serve immutable
    r_ui = client.get(f"/_toolbox/ui/v/{ui_hash}/ui.js")
    assert r_ui.status_code == 200
    assert "immutable" in r_ui.headers.get("cache-control", "")

    r_icons = client.get(f"/_toolbox/ui/v/{ui_hash}/icons.svg")
    assert r_icons.status_code == 200
    assert "tb-icon-robot" in r_icons.text

    # 3. Generated /sw.js delegates to versioned sw-runtime.js with Wake-Portal resilience
    r_sw = client.get("/sw.js")
    assert r_sw.status_code == 200
    assert "javascript" in r_sw.headers["content-type"]
    assert r_sw.headers["service-worker-allowed"] == "/"
    assert f"/_toolbox/ui/v/{ui_hash}/sw-runtime.js" in r_sw.text
    assert "/api/bootstrap" in r_sw.text
    assert "/api/overview" in r_sw.text

    r_rt = client.get(f"/_toolbox/ui/v/{ui_hash}/sw-runtime.js")
    assert r_rt.status_code == 200
    assert "530" in r_rt.text
    assert "opaqueredirect" in r_rt.text
    assert "CLEAR_USER_CACHES" in r_rt.text

    # 4. Strict 401 on /api/bootstrap and /api/me when unauthenticated
    for path in ("/api/bootstrap", "/api/me"):
        r_unauth = client.get(path)
        assert r_unauth.status_code == 401
        assert "suite_apps" not in r_unauth.text

    # 5. Authenticated /api/bootstrap returns canonical suite + Plum app metadata
    _login(client, "alice@example.com")
    r_boot = client.get("/api/bootstrap")
    assert r_boot.status_code == 200
    boot = r_boot.json()
    assert boot["authenticated"] is True
    assert boot["user"]["email"] == "alice@example.com"
    assert boot["user"]["id"]
    assert boot["app"]["key"] == "spending"
    assert boot["app"]["accent"]["light"] == "#7d2e5c"
    assert isinstance(boot["suite"]["suite_apps"], list)
    assert boot["capabilities"]["proposals_undo"] is True
    assert boot["ui_version"] == ui_hash
    assert "suite_prefs" in boot
    assert client.get("/api/config").status_code == 404


def test_spending_unified_settings_routes(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client, "alice@example.com")

    res = client.get("/api/suite/settings")
    assert res.status_code == 200
    data = res.json()
    assert data["show_finance_defaults"] is True
    assert data["app"]["key"] == "spending"
    schema_keys = {f["key"] for f in data["app"]["schema"]}
    assert schema_keys == {"llc_label", "opaque_threshold_usd"}
    assert data["app"]["ai_notes"]["supported"] is True
    assert any(dl["label"] == "Rules" for dl in data["app"]["deep_links"])

    html = (APP_DIR / "app" / "static" / "index.html").read_text(encoding="utf-8")
    tabs_nav = re.search(r'<nav class="tabs-bar"[^>]*>(.*?)</nav>', html, re.S)
    assert tabs_nav is not None
    tab_labels = [
        re.sub(
            r"\s+",
            " ",
            re.sub(r"<[^>]+>", "", re.sub(r'<span[^>]*class="[^"]*tb-count[^"]*"[^>]*>.*?</span>\s*</span>', "", m, flags=re.S)),
        ).strip()
        for m in re.findall(r'<button[^>]+role="tab"[^>]*>(.*?)</button>', tabs_nav.group(1), re.S)
    ]
    assert tab_labels == ["Overview", "Transactions", "Import", "Rules"]
    assert any(b["from_app"] == "portfolio" for b in data["bridges"]["consumes"])
    assert any(p["name"] == "spending_context" for p in data["bridges"]["provides"])
    export_urls = {e["url"] for e in data["data_actions"]["exports"]}
    assert "/api/export?format=json" in export_urls
    assert "/api/export?format=csv" in export_urls
    assert "/api/export?format=tax_csv" in export_urls
    assert data["data_actions"]["print"] is True
    assert data["data_actions"]["reset"]["url"] == "/api/data/clear"
    assert data["usage"]["supported"] is True
    assert any(h["filename"] == "custom_parsers.py" for h in data["admin"]["custom_hooks"])

    # Patch app settings + life notes via unified endpoint and verify persistence + legacy removal
    patch_res = client.patch(
        "/api/suite/app-settings",
        json={
            "values": {"llc_label": "Studio LLC", "opaque_threshold_usd": 500},
            "ai_notes": "Target $110k baseline living spend.",
        },
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["values"]["llc_label"] == "Studio LLC"
    assert patch_res.json()["values"]["opaque_threshold_usd"] == 500.0
    assert patch_res.json()["ai_notes"] == "Target $110k baseline living spend."

    suite_after = client.get("/api/suite/settings").json()
    assert suite_after["app"]["values"]["llc_label"] == "Studio LLC"
    assert suite_after["app"]["values"]["opaque_threshold_usd"] == 500.0
    assert suite_after["app"]["ai_notes"]["value"] == "Target $110k baseline living spend."
    assert client.get("/api/settings").status_code == 404
    assert client.patch("/api/settings", json={"llc_label": "X"}).status_code == 404

    # Usage endpoint JSON + CSV
    assert client.get("/api/usage").status_code == 200
    csv_resp = client.get("/api/usage?format=csv")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers.get("content-type", "")


def test_spending_workspace_manifest_generation(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    ws = tmp_path / "ws"
    app.state.runner.prepare_workspace(ws, user_role="admin", active_tab="overview")
    manifest_file = ws / "_toolbox_manifest.json"
    assert manifest_file.is_file()
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    assert manifest["app"]["key"] == "spending"
    action_names = {
        (a["action"] if isinstance(a, dict) else str(a))
        for a in manifest["proposal_actions"]
    }
    for action in (
        "create_category",
        "rename_category",
        "create_rule",
        "recategorize_transactions",
        "flag_one_offs",
        "update_life_notes",
    ):
        assert action in action_names
    raw_txt = manifest_file.read_text(encoding="utf-8")
    assert "test-secret-key" not in raw_txt
    assert "alice@example.com" not in raw_txt


def test_spending_proposals_apply_batch_dismiss_and_10s_undo(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path), proposal_undo_window_seconds=10.0)
    client = TestClient(app)
    _login(client, "alice@example.com")

    user_id = client.get("/api/bootstrap").json()["user"]["id"]
    db = app.state.db
    acc = client.post(
        "/api/accounts",
        json={"name": "Chase Checking", "institution": "Chase", "account_type": "checking", "entity_scope": "personal"},
    ).json()["account"]
    tx = client.post(
        "/api/transactions",
        json={
            "account_id": acc["id"],
            "tx_date": "2026-04-12",
            "merchant_name": "ACME GARDEN SUPPLY",
            "amount_usd": -125.50,
            "flow_kind": "expense",
            "entity_scope": "personal",
        },
    ).json()["transaction"]

    thr = db.get_or_create_active_thread(user_id)
    msg = db.add_chat_message(user_id, thr["id"], role="assistant", content="Proposed updates")

    # 1. create_category + move tx -> apply -> 10s compensating Undo removes category & restores tx
    p_cat = db.create_chat_proposal(
        user_id,
        thr["id"],
        msg["id"],
        action="create_category",
        title="Create Gardening",
        summary="Create Gardening category and move 1 tx",
        payload={"name": "Gardening", "entity_scope": "personal", "color": "#2f855a", "tx_ids": [tx["id"]]},
    )
    r_apply = client.post("/api/advisor/proposals/apply", json={"proposal_id": p_cat["id"]})
    assert r_apply.status_code == 200
    applied_prop = r_apply.json()["proposal"]
    assert applied_prop["status"] == "applied"
    assert applied_prop["meta"]["undoable"] is True
    assert any(c["name"] == "Gardening" for c in db.list_categories(user_id))
    assert db.get_transactions_by_ids(user_id, [tx["id"]])[0]["category_id"] is not None

    r_undo = client.post("/api/advisor/proposals/undo", json={"proposal_id": p_cat["id"]})
    assert r_undo.status_code == 200
    assert r_undo.json()["proposal"]["status"] == "undone"
    assert not any(c["name"] == "Gardening" for c in db.list_categories(user_id))
    assert db.get_transactions_by_ids(user_id, [tx["id"]])[0]["category_id"] is None

    # 2. update_life_notes + flag_one_offs -> batch-apply -> undo both
    p_notes = db.create_chat_proposal(
        user_id,
        thr["id"],
        msg["id"],
        action="update_life_notes",
        title="Append Garden Note",
        summary="Record gardening budget note",
        payload={"mode": "append", "notes": "- Spring garden budget $500"},
    )
    p_flag = db.create_chat_proposal(
        user_id,
        thr["id"],
        msg["id"],
        action="flag_one_offs",
        title="Flag One-off",
        summary="Flag ACME Garden Supply as one-off",
        payload={"tx_ids": [tx["id"]], "is_one_off": True},
    )
    r_batch = client.post(
        "/api/advisor/proposals/batch-apply",
        json={"proposal_ids": [p_notes["id"], p_flag["id"]]},
    )
    assert r_batch.status_code == 200
    assert r_batch.json()["applied_count"] == 2
    assert "Spring garden budget" in db.get_settings(user_id)["life_notes"]
    assert db.get_transactions_by_ids(user_id, [tx["id"]])[0]["is_one_off"] is True

    assert client.post("/api/advisor/proposals/undo", json={"proposal_id": p_notes["id"]}).status_code == 200
    assert "Spring garden budget" not in db.get_settings(user_id)["life_notes"]
    assert client.post("/api/advisor/proposals/undo", json={"proposal_id": p_flag["id"]}).status_code == 200
    assert db.get_transactions_by_ids(user_id, [tx["id"]])[0]["is_one_off"] is False

    # 3. Dismiss batch
    p_dis = db.create_chat_proposal(
        user_id,
        thr["id"],
        msg["id"],
        action="create_rule",
        title="Rule for ACME",
        summary="Create ACME rule",
        payload={"pattern": "ACME GARDEN", "category_slug": "home"},
    )
    r_dis = client.post("/api/advisor/proposals/dismiss", json={"proposal_ids": [p_dis["id"]]})
    assert r_dis.status_code == 200
    assert db.get_chat_proposal(user_id, p_dis["id"])["status"] == "dismissed"


def test_spending_proposal_undo_expired_returns_409(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path), proposal_undo_window_seconds=0.05)
    client = TestClient(app)
    _login(client, "alice@example.com")

    user_id = client.get("/api/bootstrap").json()["user"]["id"]
    db = app.state.db
    thr = db.get_or_create_active_thread(user_id)
    msg = db.add_chat_message(user_id, thr["id"], role="assistant", content="Quick note")
    p_note = db.create_chat_proposal(
        user_id,
        thr["id"],
        msg["id"],
        action="update_life_notes",
        title="Short Window Note",
        summary="Append note",
        payload={"mode": "append", "notes": "- Ephemeral undo window test"},
    )
    assert client.post("/api/advisor/proposals/apply", json={"proposal_id": p_note["id"]}).status_code == 200
    time.sleep(0.08)
    r_expired = client.post("/api/advisor/proposals/undo", json={"proposal_id": p_note["id"]})
    assert r_expired.status_code == 409
