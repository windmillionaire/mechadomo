"""Unit tests for ``register_settings_routes``, bootstrap ``suite_prefs``, advisor tier/notes wiring, and Point 20 contract."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.app_routes import (
    register_advisor_routes,
    register_auth_routes,
    register_settings_routes,
    register_shell_routes,
)
from toolbox_core.auth import TokenSigner
from toolbox_core.config import BaseToolboxSettings
from toolbox_core.overrides import load_custom_prompt
from toolbox_core.preferences import SuitePrefsDB
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.push import PushReminderSlot, PushStoreMixin, build_push_schema_sql, register_push_routes
from toolbox_core.sqlite import SQLiteDatabase
from toolbox_core.testing import (
    assert_toolbox_app_contract,
    audit_dom_id_parity,
    audit_js_api_routes,
    audit_settings_and_copy_contract,
)


def _make_settings(
    tmp_path: Path,
    *,
    app_key: str = "spending",
    app_name: str = "Spending Tracker",
    wake_origin: str = "https://wake.example.com",
) -> BaseToolboxSettings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return BaseToolboxSettings(
        app_key=app_key,
        app_name=app_name,
        tagline="Tag",
        origin=f"https://{app_key}.example.com",
        port=8110,
        app_secret_key="a-strong-secret-key-for-settings-routes-tests",
        google_oauth_client_id="client-id",
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset({"member@example.com"}),
        allowlist_file=None,
        wake_origin=wake_origin,
        base_domain="example.com",
        dev_bypass_email="",
        data_dir=data_dir,
        db_path=data_dir / f"{app_key}.db",
        activity_file=data_dir / "last-active",
        member_monthly_token_limit=500_000,
        member_monthly_usd_limit=5.0,
        app_monthly_token_limit=2_000_000,
        app_monthly_usd_limit=25.0,
        internal_context_token="bridge-tok",
        suite_prefs_db=tmp_path / "suite_prefs.db",
    )


def _header_user_dep(request: Request) -> dict[str, Any]:
    email = (request.headers.get("x-test-user") or "").strip().lower()
    if not email:
        raise HTTPException(status_code=401, detail="Sign in required.")
    role = (request.headers.get("x-test-role") or "member").strip().lower()
    return {"email": email, "name": email.split("@")[0], "role": role, "is_admin": role == "admin"}


def test_settings_routes_admin_vs_member_security_and_crud(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path, app_key="spending", app_name="Spending Tracker")
    prefs_db = SuitePrefsDB(tmp_path / "suite_prefs.db")
    (cfg.data_dir / "custom_bank_parser.py").write_text("# parser\n", encoding="utf-8")

    prefs_changed_events: list[tuple[str, dict[str, Any]]] = []
    app = FastAPI()

    app_schema = [
        {
            "key": "llc_label",
            "label": "Business / LLC label",
            "type": "text",
            "placeholder": "LLC",
            "max_length": 40,
            "default": "LLC",
        },
        {
            "key": "opaque_threshold_usd",
            "label": "Opaque threshold (USD)",
            "type": "number",
            "min": 0,
            "max": 10000,
            "default": 250,
        },
        {
            "key": "auto_tag",
            "label": "Auto-tag recurring",
            "type": "switch",
            "default": True,
        },
        {
            "key": "digest_time",
            "label": "Digest time",
            "type": "time",
            "default": "09:00",
        },
        {
            "key": "sort_order",
            "label": "Sort order",
            "type": "select",
            "options": [{"value": "date", "label": "Date"}, {"value": "amount", "label": "Amount"}],
            "default": "date",
        },
    ]

    def _usage_builder(user: dict[str, Any], month: str) -> dict[str, Any]:
        return {
            "me": {"total_tokens": 12000, "cost_usd": 0.18},
            "app": {
                "total_tokens": 45000,
                "cost_usd": 0.65,
                "by_user": [
                    {"email": "admin@example.com", "total_tokens": 33000, "cost_usd": 0.47, "calls": 9},
                    {"email": "=CMD('evil')", "total_tokens": 12000, "cost_usd": 0.18, "calls": 4},
                ],
            },
        }

    register_settings_routes(
        app,
        settings=cfg,
        get_current_user=_header_user_dep,
        suite_prefs_db=prefs_db,
        app_schema=app_schema,
        deep_links=[{"label": "Rules & Categories", "description": "Manage rules", "tab": "settings"}],
        usage_builder=_usage_builder,
        data_actions={
            "exports": [{"label": "Export JSON", "url": "/api/export?format=json", "format": "json"}],
            "print": True,
            "sample": None,
            "reset": None,
        },
        on_suite_prefs_changed=lambda u, p: prefs_changed_events.append((u["email"], dict(p))),
    )
    client = TestClient(app)

    # 1. Unauthenticated -> strict 401 across all endpoints
    assert client.get("/api/suite/settings").status_code == 401
    assert client.patch("/api/suite/settings", json={"units": "metric"}).status_code == 401
    assert client.patch("/api/suite/app-settings", json={"values": {}}).status_code == 401
    assert client.put("/api/suite/admin/custom-prompt", json={"content": "hi"}).status_code == 401
    assert client.get("/api/usage").status_code == 401

    member_h = {"x-test-user": "member@example.com", "x-test-role": "member"}
    admin_h = {"x-test-user": "admin@example.com", "x-test-role": "admin"}

    # 2. Member GET /api/suite/settings: admin & usage.app MUST be null
    m_resp = client.get("/api/suite/settings", headers=member_h)
    assert m_resp.status_code == 200
    assert m_resp.headers["cache-control"] == "no-store"
    m_data = m_resp.json()
    assert m_data["admin"] is None
    assert m_data["usage"]["supported"] is True
    assert m_data["usage"]["app"] is None
    assert m_data["usage"]["me"]["total_tokens"] == 12000
    assert m_data["usage"]["me"]["token_limit"] == 500_000
    assert m_data["show_finance_defaults"] is True
    assert m_data["app"]["key"] == "spending"
    assert m_data["app"]["values"]["llc_label"] == "LLC"
    assert m_data["app"]["values"]["opaque_threshold_usd"] == 250
    assert m_data["app"]["ai_notes"]["supported"] is True
    assert "custom_hooks" not in m_data["app"]
    assert m_data["push"] == {"supported": False}

    # 3. Member forbidden from admin prompt and CSV usage export
    assert (
        client.put("/api/suite/admin/custom-prompt", headers=member_h, json={"content": "hack"}).status_code
        == 403
    )
    assert client.get("/api/usage?format=csv", headers=member_h).status_code == 403
    m_usage = client.get("/api/usage?month=2026-12", headers=member_h)
    assert m_usage.status_code == 200
    assert m_usage.json()["app"] is None

    # 4. Admin GET /api/suite/settings sees admin block, custom hooks, and usage.app
    a_resp = client.get("/api/suite/settings", headers=admin_h)
    assert a_resp.status_code == 200
    a_data = a_resp.json()
    assert a_data["admin"]["wake_admin_url"] == "https://wake.example.com/admin"
    assert a_data["admin"]["wake_feedback_url"] == "https://wake.example.com/feedback"
    assert a_data["admin"]["custom_prompt"]["exists"] is False
    assert a_data["admin"]["custom_prompt"]["editable"] is True
    assert any(h["filename"] == "custom_bank_parser.py" for h in a_data["app"]["custom_hooks"])
    assert any(h["filename"] == "custom_bank_parser.py" for h in a_data["admin"]["custom_hooks"])
    assert a_data["app"]["custom_hooks"] == a_data["admin"]["custom_hooks"]
    assert a_data["usage"]["app"]["total_tokens"] == 45000
    assert len(a_data["usage"]["app"]["by_user"]) == 2

    # 5. Admin PUT /api/suite/admin/custom-prompt writes atomically & invalidates cache
    p_too_long = client.put(
        "/api/suite/admin/custom-prompt",
        headers=admin_h,
        json={"content": "x" * 8001},
    )
    assert p_too_long.status_code == 400

    p_ok = client.put(
        "/api/suite/admin/custom-prompt",
        headers=admin_h,
        json={"content": "Always show net cashflow first."},
    )
    assert p_ok.status_code == 200
    assert p_ok.json() == {"ok": True, "exists": True}
    assert load_custom_prompt(cfg.data_dir) == "Always show net cashflow first."

    # Clearing content deletes file cleanly
    p_clear = client.put(
        "/api/suite/admin/custom-prompt",
        headers=admin_h,
        json={"content": "   "},
    )
    assert p_clear.status_code == 200
    assert p_clear.json() == {"ok": True, "exists": False}
    assert load_custom_prompt(cfg.data_dir) == ""

    # 6. Admin CSV export sanitizes spreadsheet formulas
    csv_resp = client.get("/api/usage?month=2026-12&format=csv", headers=admin_h)
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    assert "'=CMD('evil')" in csv_resp.text
    assert client.get("/api/usage?month=invalid", headers=admin_h).status_code == 400

    # 7. PATCH /api/suite/settings validates & fires callback
    bad_patch = client.patch("/api/suite/settings", headers=member_h, json={"units": "bad"})
    assert bad_patch.status_code == 400

    good_patch = client.patch(
        "/api/suite/settings",
        headers=member_h,
        json={"units": "metric", "finance_defaults": {"filing_status": "single", "marginal_tax_rate_pct": 32}},
    )
    assert good_patch.status_code == 200
    assert good_patch.json()["suite_prefs"]["units"] == "metric"
    assert good_patch.json()["suite_prefs"]["finance_defaults"]["filing_status"] == "single"
    assert len(prefs_changed_events) == 1
    assert prefs_changed_events[0][0] == "member@example.com"

    # 8. PATCH /api/suite/app-settings validates schema & persists to suite_app_overrides
    assert (
        client.patch(
            "/api/suite/app-settings",
            headers=member_h,
            json={"values": {"unknown_key": 1}},
        ).status_code
        == 400
    )
    assert (
        client.patch(
            "/api/suite/app-settings",
            headers=member_h,
            json={"values": {"opaque_threshold_usd": 999999}},
        ).status_code
        == 400
    )
    assert (
        client.patch(
            "/api/suite/app-settings",
            headers=member_h,
            json={"values": {"sort_order": "invalid"}},
        ).status_code
        == 400
    )
    ok_app = client.patch(
        "/api/suite/app-settings",
        headers=member_h,
        json={
            "values": {"llc_label": "Studio LLC", "opaque_threshold_usd": 400, "auto_tag": False},
            "ai_notes": "Focus on discretionary spend.",
        },
    )
    assert ok_app.status_code == 200
    assert ok_app.json()["values"]["llc_label"] == "Studio LLC"
    assert ok_app.json()["values"]["opaque_threshold_usd"] == 400
    assert ok_app.json()["values"]["auto_tag"] is False
    assert ok_app.json()["ai_notes"] == "Focus on discretionary spend."


def test_bootstrap_suite_prefs_and_push_auto_resync_and_advisor_wiring(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path, app_key="habits", app_name="Habits")
    prefs_db = SuitePrefsDB(tmp_path / "suite_prefs.db")
    prefs_db.update_prefs(
        "admin@example.com",
        {
            "timezone_mode": "pinned",
            "timezone": "America/Los_Angeles",
            "units": "metric",
            "ai_tier": "fast",
            "suite_ai_notes": "Always use bullet points.",
        },
    )

    class _PushDB(PushStoreMixin, SQLiteDatabase):
        push_owner_col = "user_email"

        def __init__(self, p: Path) -> None:
            super().__init__(p)
            with self._connect() as conn:
                conn.executescript(build_push_schema_sql(self.push_owner_col))

    class _SpyPush:
        configured = True

        def __init__(self) -> None:
            self.synced: list[dict[str, Any]] = []

        def sync_subscription(self, **kwargs: Any) -> dict[str, Any]:
            self.synced.append(kwargs)
            return {"ok": True}

    class _SpyRunner(ToolboxAgentRunner):
        def __init__(self) -> None:
            super().__init__(app_key="habits", data_dir=cfg.data_dir)
            self.calls: list[dict[str, Any]] = []

        async def stream_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
            self.calls.append(dict(kwargs))
            yield {"type": "done", "clean_text": "ok", "proposals": [], "model": kwargs.get("model", "")}

    app = FastAPI()
    signer = TokenSigner(cfg.app_secret_key, cookie_name="focus_sess", salt="focus-v1")
    spy_push = _SpyPush()
    push_db = _PushDB(tmp_path / "habits.db")
    spy_runner = _SpyRunner()

    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=_header_user_dep,
        suite_prefs_db=prefs_db,
    )
    register_push_routes(
        app,
        settings=cfg,
        get_current_user=_header_user_dep,
        push_client=spy_push,
        store=push_db,
        slots=(
            PushReminderSlot(
                id="evening",
                label="Evening Check-In",
                default_enabled=True,
                default_time="@suite.evening",
                title="Focus Check-In",
                body="Log focus.",
                url="/#tab=log",
            ),
        ),
        resolve_tz=lambda _req, _u: "America/Los_Angeles",
        suite_prefs_db=prefs_db,
    )
    register_settings_routes(
        app,
        settings=cfg,
        get_current_user=_header_user_dep,
        suite_prefs_db=prefs_db,
    )
    register_advisor_routes(
        app,
        settings=cfg,
        get_current_user=_header_user_dep,
        runner=spy_runner,
        proposal_registry=ProposalRegistry(app_key="habits", fence_tag="habits-proposal"),
        suite_prefs_db=prefs_db,
    )

    client = TestClient(app)
    hdrs = {"x-test-user": "admin@example.com", "x-test-role": "admin"}

    # 1. Bootstrap includes live suite_prefs
    boot = client.get("/api/bootstrap", headers=hdrs).json()
    assert boot["suite_prefs"]["timezone_mode"] == "pinned"
    assert boot["suite_prefs"]["timezone"] == "America/Los_Angeles"
    assert boot["suite_prefs"]["ai_tier"] == "fast"

    # 2. Push subscribe + PATCH /api/suite/settings quiet hours automatically resyncs push
    client.post(
        "/api/push/subscribe",
        headers=hdrs,
        json={"endpoint": "https://fcm.googleapis.com/fcm/send/f1", "p256dh": "k", "auth": "a"},
    )
    assert len(spy_push.synced) == 1
    client.patch(
        "/api/suite/settings",
        headers=hdrs,
        json={"quiet_hours_start": "23:00", "quiet_hours_end": "07:00"},
    )
    assert len(spy_push.synced) == 2
    assert spy_push.synced[-1]["quiet_hours_start"] == "23:00"
    assert spy_push.synced[-1]["quiet_hours_end"] == "07:00"

    # 3. Advisor stream auto-reads ai_tier ('fast' -> 'gemini-helium-low') and suite_ai_notes
    stream_resp = client.post("/api/advisor/stream", headers=hdrs, json={"message": "Help me focus"})
    assert stream_resp.status_code == 200
    assert len(spy_runner.calls) == 1
    assert spy_runner.calls[0]["model"] == "gemini-helium-low"
    assert spy_runner.calls[0]["user_suite_notes"] == "Always use bullet points."


def test_register_shell_routes_forwards_enable_push(tmp_path: Path) -> None:
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<!doctype html><html><head><!-- TOOLBOX_UI_HEAD --></head><body></body></html>", encoding="utf-8")
    (static_dir / "manifest.json").write_text('{"name":"Demo","start_url":"/"}', encoding="utf-8")
    cfg = _make_settings(tmp_path, app_key="habits", app_name="Habits")
    app = FastAPI()
    register_shell_routes(
        app,
        settings=cfg,
        static_dir=static_dir,
        enable_push=True,
        push_default_url="/#tab=log",
    )
    client = TestClient(app)
    sw_resp = client.get("/sw.js")
    assert sw_resp.status_code == 200
    assert "self.__TOOLBOX_SW__" in sw_resp.text
    assert '"enablePush": true' in sw_resp.text
    assert '"pushDefaultUrl": "/#tab=log"' in sw_resp.text
    assert '"pushDefaultTitle": "Habits"' in sw_resp.text


def test_point20_settings_and_copy_contract_and_route_auditor(tmp_path: Path) -> None:
    root = tmp_path / "good-settings-app"
    app_py = root / "app"
    static = app_py / "static"
    static.mkdir(parents=True)

    (app_py / "__init__.py").write_text("", encoding="utf-8")
    (app_py / "main.py").write_text(
        """from fastapi import FastAPI
from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.app_routes import register_settings_routes
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.push import register_push_routes
from toolbox_core.ui import mount_toolbox_ui, sw_response

DEFAULT_MODEL = "gemini-4-neon-high"
ADMIN_MODELS = (
    ("gemini-4-neon-medium", "Balanced"),
    ("gemini-4-neon-high", "Deep"),
)
MEMBER_MODELS = (
    ("gemini-helium-low", "Fast"),
    ("gemini-helium-high", "Balanced"),
)

app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
mount_toolbox_ui(app)
registry = ProposalRegistry(app_key="demo", fence_tag="demo-proposal")

@app.get("/api/public-config")
def pub_cfg():
    return {}

@app.get("/api/admin/config")
def admin_cfg():
    return {}

def wire(cfg, get_user, push_client, store, slots):
    register_settings_routes(
        app,
        settings=cfg,
        get_current_user=get_user,
    )
    register_push_routes(
        app,
        settings=cfg,
        get_current_user=get_user,
        push_client=push_client,
        store=store,
        slots=slots,
        resolve_tz=lambda _r, _u: "UTC",
    )
""",
        encoding="utf-8",
    )
    (static / "index.html").write_text(
        """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <link rel="stylesheet" href="/_toolbox/ui/v/abc123/tokens.css">
  <script type="module" src="/static/app.js"></script>
</head>
<body>
  <tb-suite-menu id="suite-menu"></tb-suite-menu>
  <tb-settings-modal id="settings-modal"></tb-settings-modal>
  <div id="google-signin-slot"></div>
  <select id="model-sel"><option value="gemini-4-neon-high">Deep</option></select>
</body>
</html>
""",
        encoding="utf-8",
    )
    (static / "styles.css").write_text(
        """@layer app {
  #google-signin-slot iframe { color-scheme: light; background: transparent; }
}
""",
        encoding="utf-8",
    )
    (static / "app.js").write_text(
        """// Backend uses helium / neon under the hood (comments ignored)
function runDecisionHeliumPrefill() {}
const darkMedia = window.matchMedia("(prefers-color-scheme: dark)");
darkMedia.addEventListener("change", () => (darkMedia.matches ? "filled_black" : "outline"));
document.getElementById("suite-settings-btn");
document.getElementById("tb-settings-dialog");
fetch("/api/suite/settings");
fetch("/api/suite/app-settings");
fetch("/api/suite/admin/custom-prompt");
fetch("/api/usage");
fetch("/api/push/settings");
fetch("/api/push/subscribe");
fetch("/api/push/preferences");
fetch("/api/push/test");
export { runDecisionHeliumPrefill };
""",
        encoding="utf-8",
    )
    (static / "manifest.json").write_text(
        json.dumps({"name": "Demo App", "short_name": "Demo", "start_url": "/"}),
        encoding="utf-8",
    )
    (static / "sw.js").write_text(
        'self.addEventListener("fetch", (e) => { if (new URL(e.request.url).pathname.startsWith("/_toolbox/push/")) return; });\n',
        encoding="utf-8",
    )

    # Compliant app passes Point 20, DOM ID parity, JS route audit, and full contract
    assert audit_settings_and_copy_contract(root) == []
    assert audit_dom_id_parity(static) == []
    assert audit_js_api_routes(root) == []
    assert_toolbox_app_contract(
        root,
        app_key="demo",
        strict_ui_chassis=True,
        require_advisor=True,
        require_pwa=True,
        require_feedback=True,
        allow_manual_v=False,
        strict_settings_contract=True,
    )

    # Now inject violations and assert each one is caught!
    (app_py / "bad.py").write_text(
        """from fastapi import APIRouter
router = APIRouter(prefix="/api/demo")

ADMIN_MODELS = (("gemini-4-neon-high", "Gemini 4 Neon (High)"),)

@router.get("/config")
def legacy_cfg():
    return {}
""",
        encoding="utf-8",
    )
    (static / "index.html").write_text(
        "<!doctype html><html><body><p>Powered by Fast Helium</p></body></html>",
        encoding="utf-8",
    )
    (static / "manifest.json").write_text(
        json.dumps({"name": "Neon Demo", "start_url": "/"}),
        encoding="utf-8",
    )
    (static / "app.js").write_text(
        'const msg = "Screening duplicates with Helium...";\n',
        encoding="utf-8",
    )

    v = audit_settings_and_copy_contract(root)
    joined = "\n".join(v)
    assert "/api/demo/config" in joined
    assert "ADMIN_MODELS" in joined
    assert "Fast Helium" in joined or "Helium" in joined
    assert "manifest.json" in joined
    assert "JS UI string" in joined
    assert "unified settings modal wiring" in joined


def test_near_cap_sample_scenario_injects_synthetic_monthly_cap(tmp_path: Path) -> None:
    """X7: near_cap sample workspaces render an 85% monthly cap even when host limits are unset."""
    from dataclasses import replace

    settings = replace(
        _make_settings(tmp_path),
        member_monthly_token_limit=0,
        member_monthly_usd_limit=0.0,
    )
    prefs = SuitePrefsDB(tmp_path / "suite_prefs.db")
    app = FastAPI()

    current_user_box: dict[str, Any] = {
        "email": "sample+admin@example.com",
        "role": "member",
        "is_sample_workspace": True,
        "sample_scenario": "near_cap",
    }

    def fake_user() -> dict[str, Any]:
        return dict(current_user_box)

    register_settings_routes(
        app,
        settings=settings,
        get_current_user=fake_user,
        suite_prefs_db=prefs,
        usage_builder=lambda _u, _m: {
            "supported": True,
            "me": {"total_tokens": 1_700_000, "cost_usd": 4.25},
        },
    )
    client = TestClient(app)

    resp = client.get("/api/usage")
    assert resp.status_code == 200
    body = resp.json()
    assert body["me"]["usd_limit"] == 5.0
    assert body["me"]["token_limit"] == 2_000_000
    assert body["limits"]["member_monthly_usd_limit"] == 5.0
    assert body["limits"]["member_monthly_token_limit"] == 2_000_000

    # Non-near_cap scenario leaves limits unset (0)
    current_user_box["sample_scenario"] = "rich"
    rich_body = client.get("/api/usage").json()
    assert rich_body["me"]["usd_limit"] == 0.0
    assert rich_body["me"]["token_limit"] == 0
