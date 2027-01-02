from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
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


def test_portfolio_full_20_point_toolbox_contract() -> None:
    assert_toolbox_app_contract(
        APP_DIR,
        app_key="portfolio",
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
        "js/views/review_dossier.js",
        "js/views/whatif.js",
    ):
        assert mod_path in sw.text, f"Expected /sw.js to precache {mod_path}"

    # Strict 401 unauthenticated on /api/bootstrap and /api/me
    assert client.get("/api/bootstrap").status_code == 401
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/auth/me").status_code == 404

    # Public config served solely at /api/public-config (no /api/config alias)
    all_route_paths: list[str] = []
    for r in app.router.routes:
        if getattr(r, "path", None):
            all_route_paths.append(str(r.path))
        elif getattr(r, "original_router", None) is not None:
            all_route_paths.extend(str(sr.path) for sr in r.original_router.routes if getattr(sr, "path", None))
    assert all_route_paths.count("/api/public-config") == 1
    assert "/api/config" not in all_route_paths
    pub_cfg = client.get("/api/public-config")
    assert pub_cfg.status_code == 200
    assert client.get("/api/config").status_code == 404
    pub_data = pub_cfg.json()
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
    assert "suite_prefs" in boot_data


def test_portfolio_unified_settings_and_finance_defaults(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_portfolio_app(cfg)
    client = TestClient(app)
    _login(client)

    res = client.get("/api/suite/settings")
    assert res.status_code == 200
    data = res.json()
    assert data["show_finance_defaults"] is True
    assert data["app"]["key"] == "portfolio"
    assert data["app"]["ai_notes"]["supported"] is True
    assert any(dl["tab"] == "targets" and dl["label"] == "Targets" for dl in data["app"]["deep_links"])
    assert any(p["name"] == "portfolio_context" for p in data["bridges"]["provides"])
    assert data["usage"]["supported"] is True
    export_urls = {e["url"] for e in data["data_actions"]["exports"]}
    assert "/api/export?format=json" in export_urls
    assert "/api/export?format=csv" in export_urls
    assert "/api/reminders/calendar.ics" not in export_urls
    assert client.get("/api/reminders/calendar.ics").status_code == 404

    html = (APP_DIR / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert "download-ics-link" not in html
    assert ".ics" not in html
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
    assert tab_labels == ["Overview", "Holdings", "Targets", "To-Do", "What-If"]
    assert data["data_actions"]["print"] is True
    assert data["data_actions"]["reset"]["url"] == "/api/portfolio/clear"
    assert data["admin"] is not None
    assert any(h["filename"] == "custom_broker_parsers.py" for h in data["admin"]["custom_hooks"])

    # IPS notes edit via /api/suite/app-settings persists into policy_settings
    patch_notes = client.patch(
        "/api/suite/app-settings",
        json={"ai_notes": "Stay 80/20 with 5yr bond tent."},
    )
    assert patch_notes.status_code == 200
    assert patch_notes.json()["ai_notes"] == "Stay 80/20 with 5yr bond tent."
    ov = client.get("/api/portfolio/overview").json()
    assert ov["policy"]["ips_notes"] == "Stay 80/20 with 5yr bond tent."

    # Suite finance_defaults propagate into policy overview when sync is enabled
    patch_suite = client.patch(
        "/api/suite/settings",
        json={
            "timezone_mode": "pinned",
            "timezone": "America/New_York",
            "finance_defaults": {"ltcg_rate_pct": 18.8, "stcg_rate_pct": 35.0},
        },
    )
    assert patch_suite.status_code == 200
    ov2 = client.get("/api/portfolio/overview").json()
    assert ov2["policy"]["default_ltcg_rate_pct"] == 18.8
    assert ov2["policy"]["default_stcg_rate_pct"] == 35.0
    assert ov2["policy"]["tax_rates_source"] == "suite"

    # Manual policy override sticks and turns off sync until re-enabled
    ov_override = client.patch("/api/policy", json={"default_ltcg_rate_pct": 23.8}).json()
    assert ov_override["policy"]["default_ltcg_rate_pct"] == 23.8
    assert ov_override["policy"]["tax_rates_source"] == "policy"

    # Re-enabling sync applies Suite defaults cleanly
    ov_resync = client.patch("/api/policy", json={"sync_suite_tax_rates": True}).json()
    assert ov_resync["policy"]["default_ltcg_rate_pct"] == 18.8
    assert ov_resync["policy"]["tax_rates_source"] == "suite"

    # Admin usage JSON + CSV export
    assert client.get("/api/usage").status_code == 200
    csv_resp = client.get("/api/usage?format=csv")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers.get("content-type", "")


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
    apply_res = client.post("/api/advisor/proposals/apply", json={"proposal_id": p_policy["id"]})
    assert apply_res.status_code == 200
    apply_data = apply_res.json()
    assert apply_data["ok"] is True
    assert apply_data["undoable"] is True
    assert apply_data["proposal"]["status"] == "applied"
    assert apply_data["proposal"]["meta"].get("undo_expires_at")
    assert db.get_policy(user["id"])["drift_abs_threshold_pct"] == 2.0

    undo_res = client.post("/api/advisor/proposals/undo", json={"proposal_id": p_policy["id"]})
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
        "/api/advisor/proposals/batch-apply",
        json={"proposal_ids": [p_trade["id"], p_wif["id"]]},
    )
    assert batch.status_code == 200
    assert len(batch.json()["applied"]) == 2
    assert len(db.list_rebalance_plans(user["id"])) == 1
    assert len(db.list_whatif_scenarios(user["id"])) == 1

    # Undo both batch-applied items cleanly
    assert client.post("/api/advisor/proposals/undo", json={"proposal_id": p_trade["id"]}).status_code == 200
    assert db.list_rebalance_plans(user["id"]) == []
    assert client.post("/api/advisor/proposals/undo", json={"proposal_id": p_wif["id"]}).status_code == 200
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
    applied_exp = client.post("/api/advisor/proposals/apply", json={"proposal_id": p_exp["id"]}).json()["proposal"]
    applied_exp["applied_at"] = "2020-01-01T00:00:00Z"
    applied_exp["meta"]["undo_expires_at"] = "2020-01-01T00:00:10Z"
    db.update_chat_proposal_envelope(user["id"], p_exp["id"], applied_exp)
    expired_res = client.post("/api/advisor/proposals/undo", json={"proposal_id": p_exp["id"]})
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
    dis_res = client.post("/api/advisor/proposals/dismiss", json={"proposal_ids": [p_dis["id"]]})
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


@pytest.mark.skipif(not shutil.which("node"), reason="Node is required to test Portfolio charts.js runtime")
def test_portfolio_charts_tooltip_listeners_do_not_leak() -> None:
    charts_uri = (APP_DIR / "app" / "static" / "charts.js").as_uri()
    ui_entry_uri = (
        APP_DIR.parents[1] / "packages" / "toolbox-core" / "toolbox_core" / "ui" / "static" / "ui.js"
    ).as_uri()
    loader_src = (
        f'export async function resolve(specifier, context, nextResolve) {{'
        f'  if (specifier === "toolbox-ui") return {{ shortCircuit: true, url: {json.dumps(ui_entry_uri)} }};'
        f'  return nextResolve(specifier, context);'
        f'}}'
    )
    loader_url = "data:text/javascript," + loader_src.replace("%", "%25").replace("#", "%23")

    script = f"""
import assert from "node:assert/strict";
import {{ register }} from "node:module";

register({json.dumps(loader_url)});

function makeEl(tag = "div") {{
  const attrs = new Map();
  const listeners = new Map();
  const el = {{
    tagName: tag.toUpperCase(),
    className: "",
    textContent: "",
    hidden: false,
    dataset: {{}},
    children: [],
    parentNode: null,
    _rootConnected: false,
    get isConnected() {{
      if (this._rootConnected) return true;
      return Boolean(this.parentNode?.isConnected);
    }},
    style: {{ setProperty() {{}}, removeProperty() {{}} }},
    classList: {{
      _set: new Set(),
      add(c) {{ this._set.add(c); }},
      remove(c) {{ this._set.delete(c); }},
      contains(c) {{ return this._set.has(c); }},
    }},
    setAttribute(k, v) {{ attrs.set(k, String(v)); }},
    setAttributeNS(_ns, k, v) {{ attrs.set(k, String(v)); }},
    getAttribute(k) {{ return attrs.get(k) ?? null; }},
    hasAttribute(k) {{ return attrs.has(k); }},
    removeAttribute(k) {{ attrs.delete(k); }},
    append(...nodes) {{
      for (const n of nodes) {{
        if (n && typeof n === "object") n.parentNode = el;
        el.children.push(n);
      }}
    }},
    replaceChildren(...nodes) {{
      for (const old of el.children) {{
        if (old && typeof old === "object") old.parentNode = null;
      }}
      el.children = [];
      el.append(...nodes);
    }},
    contains(node) {{
      if (!node) return false;
      if (node === el) return true;
      return el.children.some((c) => typeof c === "object" && c && c.contains?.(node));
    }},
    addEventListener(type, fn, opts) {{
      if (opts?.signal?.aborted) return;
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
      if (opts?.signal) {{
        opts.signal.addEventListener("abort", () => listeners.get(type)?.delete(fn), {{ once: true }});
      }}
    }},
    removeEventListener(type, fn) {{
      listeners.get(type)?.delete(fn);
    }},
    getBoundingClientRect: () => ({{ left: 0, top: 0, width: 400, height: 200, bottom: 200 }}),
  }};
  return el;
}}

const docListeners = new Map();
const countDocListeners = () =>
  (docListeners.get("keydown")?.size || 0) + (docListeners.get("pointerdown")?.size || 0);

globalThis.document = {{
  createElement: (tag) => makeEl(tag),
  createElementNS: (_ns, tag) => makeEl(tag),
  createTextNode: (t) => String(t),
  addEventListener(type, fn, opts) {{
    if (opts?.signal?.aborted) return;
    if (!docListeners.has(type)) docListeners.set(type, new Set());
    docListeners.get(type).add(fn);
    if (opts?.signal) {{
      opts.signal.addEventListener("abort", () => docListeners.get(type)?.delete(fn), {{ once: true }});
    }}
  }},
  removeEventListener(type, fn) {{
    docListeners.get(type)?.delete(fn);
  }},
  dispatchEvent(ev) {{
    for (const fn of [...(docListeners.get(ev.type) || [])]) fn(ev);
  }},
}};
globalThis.window = {{ setTimeout, clearTimeout }};

const {{
  renderAllocationBars,
  renderDonutChart,
  renderTaxBucketsBar,
  renderTimelineChart,
  renderTreasuryCurveChart,
}} = await import({json.dumps(charts_uri)});

const host = makeEl("div");
host._rootConnected = true;

const allocData = [
  {{ id: "b1", name: "US Equities", actual_pct: 60, target_pct: 60, actual_usd: 60000, drift_pct: 0, drift_usd: 0, status: "on_target", is_leaf: true }},
];
const taxData = [
  {{ key: "taxable", label: "Taxable", value_usd: 50000, pct: 50 }},
  {{ key: "tax_free", label: "Roth", value_usd: 50000, pct: 50 }},
];
const timelineData = [
  {{ date: "2026-01-01", total_value_usd: 95000 }},
  {{ date: "2026-02-01", total_value_usd: 100000 }},
];
const curveData = {{
  available: true,
  as_of_date: "2026-02-01",
  nominal_par_yields_pct: {{ "2Y": 4.2, "10Y": 4.5 }},
  tips_real_yields_pct: {{ "10Y": 2.1 }},
  breakeven_inflation_pct: {{ "10Y": 2.4 }},
}};

// 1. Repeated renders on a persistent connected container never accumulate document listeners
for (let i = 0; i < 5; i += 1) {{
  renderAllocationBars(host, allocData);
  assert.equal(countDocListeners(), 2);
}}
for (let i = 0; i < 5; i += 1) {{
  renderDonutChart(host, allocData, 60000);
  assert.equal(countDocListeners(), 2);
}}
for (let i = 0; i < 5; i += 1) {{
  renderTaxBucketsBar(host, taxData);
  assert.equal(countDocListeners(), 2);
}}
for (let i = 0; i < 5; i += 1) {{
  renderTimelineChart(host, timelineData);
  assert.equal(countDocListeners(), 2);
}}
for (let i = 0; i < 5; i += 1) {{
  renderTreasuryCurveChart(host, curveData);
  assert.equal(countDocListeners(), 2);
}}

// 2. Empty-state renders clean up prior AbortController listeners completely
renderAllocationBars(host, []);
assert.equal(countDocListeners(), 0);

renderTimelineChart(host, timelineData);
assert.equal(countDocListeners(), 2);
renderTimelineChart(host, []);
assert.equal(countDocListeners(), 0);

renderTreasuryCurveChart(host, curveData);
assert.equal(countDocListeners(), 2);
renderTreasuryCurveChart(host, {{ available: false }});
assert.equal(countDocListeners(), 0);

// 3. External container.replaceChildren() (detaching tip while host stays connected) self-cleans via !tip.isConnected
renderAllocationBars(host, allocData);
assert.equal(countDocListeners(), 2);
host.replaceChildren();
assert.equal(host.isConnected, true);
document.dispatchEvent({{ type: "keydown", key: "Escape" }});
assert.equal(countDocListeners(), 0);

// 4. Empty portfolio allocation bars render neutral "—" drift (no green pill-ok, no -55.0% drift)
renderAllocationBars(
  host,
  [{{ id: "b1", name: "US Equities", actual_pct: 0, target_pct: 55, actual_usd: 0, drift_pct: 0, drift_usd: 0, status: "empty", is_leaf: true }}],
  {{ isEmpty: true }},
);
const emptyText = [];
const walkNode = (n) => {{
  if (!n || typeof n !== "object") return;
  if (n.textContent) emptyText.push(n.textContent);
  if (n.className && n.className.includes("alloc-drift-pill")) {{
    assert.ok(!n.className.includes("pill-ok"), `Expected neutral pill, got ${{n.className}}`);
  }}
  for (const ch of n.children || []) walkNode(ch);
}};
walkNode(host);
assert.ok(emptyText.includes("—"), `Expected neutral dash in ${{emptyText.join(" | ")}}`);
assert.ok(!emptyText.some((t) => t.includes("-55.0%")), `Unexpected -55.0% in ${{emptyText.join(" | ")}}`);
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"Portfolio charts.js leak test failed:\n{res.stderr}\n{res.stdout}"


def test_portfolio_wave_b_ui_and_core_primitives_wiring() -> None:
    html = (APP_DIR / "app" / "static" / "index.html").read_text(encoding="utf-8")
    css = (APP_DIR / "app" / "static" / "styles.css").read_text(encoding="utf-8")
    rebalance_js = (APP_DIR / "app" / "static" / "js" / "views" / "rebalance.js").read_text(encoding="utf-8")
    overview_js = (APP_DIR / "app" / "static" / "js" / "views" / "overview.js").read_text(encoding="utf-8")
    review_js = (APP_DIR / "app" / "static" / "js" / "views" / "review_dossier.js").read_text(encoding="utf-8")

    # PORTFOLIO-1, PORTFOLIO-2, PORTFOLIO-3 HTML anchors
    for anchor in (
        'id="rebalance-worksheet-details"',
        'id="rebalance-worksheet-form"',
        'id="ws-stage-btn"',
        'id="trd-est-tax"',
        'id="overview-xray-card"',
        'id="xray-lens-fees"',
        'id="xray-lens-stocks"',
        'id="xray-lens-sectors"',
        'id="cls-expense-ratio"',
        'id="overview-review-ribbon"',
        'id="targets-review-ledger"',
        'id="review-checkup-dialog"',
        'id="review-signoff-form"',
        'id="print-ips-dossier"',
        "tb-print-sheet tb-print-only",
    ):
        assert anchor in html, f"Expected {anchor} in index.html"

    # CORE-1 / CORE-2 / CORE-4 adoption
    assert "wireCopyButtons" in rebalance_js and "tb-copy-chip" in rebalance_js and "tb-delta" in rebalance_js
    assert "token.isCurrent()" in rebalance_js and "signal: token.signal" in rebalance_js
    assert "_wsEpoch.isCurrent(" not in rebalance_js
    assert "wireSortableTable" in overview_js and "tb-sort-btn" in overview_js and "tb-stacked-bar" in overview_js
    assert "printSection" in review_js and "#print-ips-dossier" in review_js
    assert "@layer app" in css


def test_polish_wave_1_ui_wiring_and_autofill_hygiene() -> None:
    html = (APP_DIR / "app" / "static" / "index.html").read_text(encoding="utf-8")
    holdings_js = (APP_DIR / "app" / "static" / "js" / "views" / "holdings.js").read_text(encoding="utf-8")
    modals_js = (APP_DIR / "app" / "static" / "js" / "modals" / "holdings_modals.js").read_text(encoding="utf-8")
    whatif_js = (APP_DIR / "app" / "static" / "js" / "views" / "whatif.js").read_text(encoding="utf-8")
    overview_js = (APP_DIR / "app" / "static" / "js" / "views" / "overview.js").read_text(encoding="utf-8")

    # POLISH-PORTFOLIO-1: overview passes totalAccounts into dual-series timeline chart
    assert "totalAccounts:" in overview_js

    # POLISH-PORTFOLIO-2: notes inputs exist in HTML with autofill suppression & <=30 char placeholders
    for input_id in ("acc-notes", "hld-notes", "wif-notes"):
        m = re.search(rf'<input\b[^>]*\bid="{input_id}"[^>]*>', html)
        assert m is not None, f"Missing input #{input_id} in index.html"
        tag = m.group(0)
        for attr in (
            'autocomplete="off"',
            'data-1p-ignore="true"',
            'data-lpignore="true"',
            'data-bwignore="true"',
            'data-form-type="other"',
        ):
            assert attr in tag, f"Expected {attr} on #{input_id}"
        ph = re.search(r'placeholder="([^"]*)"', tag)
        assert ph is not None and len(ph.group(1)) <= 30, f"Placeholder too long on #{input_id}: {ph}"

    assert "account-note" in holdings_js and "holding-note" in holdings_js
    assert 'hld-notes' in modals_js
    assert 'wif-notes' in whatif_js and "/api/whatif/scenarios/${sc.id}" in whatif_js and "promptAction" in whatif_js

    # POLISH-PORTFOLIO-3: Consolidated Holdings uses CORE-2 sortable headers & openSnapshotsDialog surfaces reconciled badges
    assert "wireSortableTable" in holdings_js and "sortRows" in holdings_js
    assert "tb-sort-btn" in holdings_js and 'command: "--sort"' in holdings_js
    assert "consolidated-holdings-table" in holdings_js
    assert "s.reconciled" in modals_js and "Unreconciled" in modals_js and "Reconciled" in modals_js


@pytest.mark.skipif(not shutil.which("node"), reason="Node is required to test Portfolio charts.js & sortRows runtime")
def test_portfolio_timeline_dual_series_and_consolidated_sort_runtime() -> None:
    charts_uri = (APP_DIR / "app" / "static" / "charts.js").as_uri()
    ui_entry_uri = (
        APP_DIR.parents[1] / "packages" / "toolbox-core" / "toolbox_core" / "ui" / "static" / "ui.js"
    ).as_uri()
    loader_src = (
        f'export async function resolve(specifier, context, nextResolve) {{'
        f'  if (specifier === "toolbox-ui") return {{ shortCircuit: true, url: {json.dumps(ui_entry_uri)} }};'
        f'  return nextResolve(specifier, context);'
        f'}}'
    )
    loader_url = "data:text/javascript," + loader_src.replace("%", "%25").replace("#", "%23")

    script = f"""
import assert from "node:assert/strict";
import {{ register }} from "node:module";

register({json.dumps(loader_url)});

function makeEl(tag = "div") {{
  const attrs = new Map();
  const listeners = new Map();
  const el = {{
    tagName: tag.toUpperCase(),
    className: "",
    textContent: "",
    hidden: false,
    dataset: {{}},
    children: [],
    parentNode: null,
    _rootConnected: false,
    get isConnected() {{
      if (this._rootConnected) return true;
      return Boolean(this.parentNode?.isConnected);
    }},
    style: {{ setProperty() {{}}, removeProperty() {{}} }},
    classList: {{
      _set: new Set(),
      add(c) {{ this._set.add(c); }},
      remove(c) {{ this._set.delete(c); }},
      contains(c) {{ return this._set.has(c); }},
    }},
    setAttribute(k, v) {{ attrs.set(k, String(v)); }},
    setAttributeNS(_ns, k, v) {{ attrs.set(k, String(v)); }},
    getAttribute(k) {{ return attrs.get(k) ?? null; }},
    hasAttribute(k) {{ return attrs.has(k); }},
    removeAttribute(k) {{ attrs.delete(k); }},
    append(...nodes) {{
      for (const n of nodes) {{
        if (n && typeof n === "object") n.parentNode = el;
        el.children.push(n);
      }}
    }},
    replaceChildren(...nodes) {{
      for (const old of el.children) {{
        if (old && typeof old === "object") old.parentNode = null;
      }}
      el.children = [];
      el.append(...nodes);
    }},
    contains(node) {{
      if (!node) return false;
      if (node === el) return true;
      return el.children.some((c) => typeof c === "object" && c && c.contains?.(node));
    }},
    addEventListener(type, fn, opts) {{
      if (opts?.signal?.aborted) return;
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
      if (opts?.signal) {{
        opts.signal.addEventListener("abort", () => listeners.get(type)?.delete(fn), {{ once: true }});
      }}
    }},
    removeEventListener(type, fn) {{
      listeners.get(type)?.delete(fn);
    }},
    dispatch(type, ev = {{}}) {{
      for (const fn of [...(listeners.get(type) || [])]) fn({{ type, preventDefault() {{}}, ...ev }});
    }},
    getBoundingClientRect: () => ({{ left: 20, top: 20, width: 40, height: 140, bottom: 160 }}),
  }};
  return el;
}}

function walk(node, pred, acc = []) {{
  if (!node || typeof node !== "object") return acc;
  if (pred(node)) acc.push(node);
  for (const ch of node.children || []) walk(ch, pred, acc);
  return acc;
}}

const docListeners = new Map();
globalThis.document = {{
  createElement: (tag) => makeEl(tag),
  createElementNS: (_ns, tag) => makeEl(tag),
  createTextNode: (t) => String(t),
  addEventListener(type, fn, opts) {{
    if (opts?.signal?.aborted) return;
    if (!docListeners.has(type)) docListeners.set(type, new Set());
    docListeners.get(type).add(fn);
    if (opts?.signal) {{
      opts.signal.addEventListener("abort", () => docListeners.get(type)?.delete(fn), {{ once: true }});
    }}
  }},
  removeEventListener(type, fn) {{ docListeners.get(type)?.delete(fn); }},
  dispatchEvent(ev) {{
    for (const fn of [...(docListeners.get(ev.type) || [])]) fn(ev);
  }},
}};
globalThis.window = {{ setTimeout, clearTimeout }};

const {{ renderTimelineChart }} = await import({json.dumps(charts_uri)});
const {{ sortRows }} = await import({json.dumps(ui_entry_uri)});

const host = makeEl("div");
host._rootConnected = true;

// 1. Dual-series Core vs. Legacy timeline with partial-account snapshot
const dualTimeline = [
  {{
    date: "2025-10-01",
    total_value_usd: 150000,
    core_value_usd: 50000,
    legacy_value_usd: 100000,
    legacy_pct: 66.67,
    accounts_included: 1,
  }},
  {{
    date: "2025-12-31",
    total_value_usd: 450000,
    core_value_usd: 150000,
    legacy_value_usd: 300000,
    legacy_pct: 66.67,
    accounts_included: 3,
  }},
  {{
    date: "2026-06-01",
    total_value_usd: 480000,
    core_value_usd: 200000,
    legacy_value_usd: 280000,
    legacy_pct: 58.33,
    accounts_included: 3,
  }},
];
renderTimelineChart(host, dualTimeline, {{ totalAccounts: 3 }});

assert.equal(walk(host, (n) => n.getAttribute("class") === "timeline-area-core").length, 1);
assert.equal(walk(host, (n) => n.getAttribute("class") === "timeline-area-legacy").length, 1);
assert.equal(walk(host, (n) => n.getAttribute("class") === "timeline-line-core").length, 1);
assert.equal(walk(host, (n) => n.getAttribute("class") === "timeline-line-legacy").length, 1);
assert.equal(walk(host, (n) => n.getAttribute("class") === "timeline-partial-ring").length, 1);

const pts = walk(host, (n) => (n.getAttribute("class") || "").includes("timeline-point"));
assert.equal(pts.length, 3);
const tip = walk(host, (n) => n.className === "chart-tooltip")[0];
assert.ok(tip && tip.hidden === true);

// Touch tap on partial-account point pins tooltip with Core, Legacy & accounts_included
pts[0].dispatch("pointerdown", {{ pointerType: "touch" }});
pts[0].dispatch("click");
assert.equal(tip.hidden, false);
const tip0Text = tip.children.map((c) => c.textContent).join(" | ");
assert.ok(tip0Text.includes("Partial Snapshot"), tip0Text);
assert.ok(tip0Text.includes("Core: $50,000"), tip0Text);
assert.ok(tip0Text.includes("Legacy: $100,000"), tip0Text);
assert.ok(tip0Text.includes("1 of 3 accounts (partial)"), tip0Text);

// Tap on point 2 shows coverage transition note instead of misleading jump
pts[1].dispatch("click");
const tip1Text = tip.children.map((c) => c.textContent).join(" | ");
assert.ok(tip1Text.includes("account count changed"), tip1Text);
assert.ok(tip1Text.includes("3 of 3 accounts"), tip1Text);
assert.ok(tip1Text.includes("was 1"), tip1Text);

// Escape dismisses tooltip cleanly
document.dispatchEvent({{ type: "keydown", key: "Escape" }});
assert.equal(tip.hidden, true);

// Legend includes Core, Legacy (stacked), Partial accounts, and latest coverage pill
const legendText = walk(host, (n) => n.className.includes("timeline-legend"))[0];
assert.ok(legendText);
const allLegendStrings = [];
const collectText = (n) => {{
  if (typeof n === "string") allLegendStrings.push(n);
  else if (n && typeof n === "object") {{
    if (n.textContent) allLegendStrings.push(n.textContent);
    for (const c of n.children || []) collectText(c);
  }}
}};
collectText(legendText);
const joinedLegend = allLegendStrings.join(" ");
assert.ok(joinedLegend.includes("Core"), joinedLegend);
assert.ok(joinedLegend.includes("Legacy (stacked)"), joinedLegend);
assert.ok(joinedLegend.includes("Partial accounts"), joinedLegend);
assert.ok(joinedLegend.includes("3/3 accounts"), joinedLegend);

// 2. Single-point dual-series timeline renders cleanly without throwing
renderTimelineChart(host, [dualTimeline[0]], {{ totalAccounts: 3 }});
assert.equal(walk(host, (n) => n.getAttribute("class") === "timeline-area-core").length, 1);
assert.equal(walk(host, (n) => n.getAttribute("class") === "timeline-area-legacy").length, 1);

// 3. sortRows keeps missing consolidated basis/gain values at bottom regardless of direction
const sampleRows = [
  {{ ticker: "VXUS", gain: null }},
  {{ ticker: "VTI", gain: 12000 }},
  {{ ticker: "QQQ", gain: -4000 }},
];
const asc = sortRows(sampleRows, {{ getValue: (r) => r.gain, type: "number", direction: "ascending" }});
assert.deepEqual(asc.map((r) => r.ticker), ["QQQ", "VTI", "VXUS"]);
const desc = sortRows(sampleRows, {{ getValue: (r) => r.gain, type: "number", direction: "descending" }});
assert.deepEqual(desc.map((r) => r.ticker), ["VTI", "QQQ", "VXUS"]);
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"Polish Wave 1 runtime test failed:\n{res.stderr}\n{res.stdout}"


def test_wave1_consolidation_ui_contracts() -> None:
    """PORTFOLIO-1..5: Verify Wave 1 UI consolidations, single screenshot path, valuation-bar on What-If, and duplicate button removal."""
    html = (APP_DIR / "app" / "static" / "index.html").read_text(encoding="utf-8")
    app_js = (APP_DIR / "app" / "static" / "app.js").read_text(encoding="utf-8")
    auth_js = (APP_DIR / "app" / "static" / "js" / "auth.js").read_text(encoding="utf-8")
    advisor_js = (APP_DIR / "app" / "static" / "js" / "advisor.js").read_text(encoding="utf-8")
    imports_js = (APP_DIR / "app" / "static" / "js" / "views" / "imports.js").read_text(encoding="utf-8")
    targets_js = (APP_DIR / "app" / "static" / "js" / "views" / "targets.js").read_text(encoding="utf-8")
    whatif_js = (APP_DIR / "app" / "static" / "js" / "views" / "whatif.js").read_text(encoding="utf-8")
    overview_js = (APP_DIR / "app" / "static" / "js" / "views" / "overview.js").read_text(encoding="utf-8")
    tax_income_js = (APP_DIR / "app" / "static" / "js" / "views" / "tax_income.js").read_text(encoding="utf-8")

    # PORTFOLIO-1: #pol-whatif-basis removed from UI; whatif.js derives basis from legacy_handling_mode & filters trim holdings
    assert "pol-whatif-basis" not in html
    assert "pol-whatif-basis" not in targets_js
    assert "whatif_basis" not in whatif_js
    assert "legacy_handling_mode" in whatif_js
    assert 'rebalance_policy !== "attrition_only"' in whatif_js

    # PORTFOLIO-2: Single screenshot pipeline inside #holdings-import-card; redundant picker removed; Ctrl/Cmd+V preserved
    assert "quick-paste-shot-btn" not in html
    assert "quick-paste-shot-input" not in html
    assert "quick-paste-shot-btn" not in imports_js
    assert "/api/holdings/extract-screenshot" not in imports_js
    assert "extractClipboardImage" in imports_js and "/api/imports/upload" in imports_js
    assert "no raw image saved" in html.lower()

    # PORTFOLIO-3: Quick prompt What-If gated/adapted and selected_plan_id passed into proposal apply bodies
    assert 'id="quick-prompt-whatif"' in html
    assert "syncAdvisorQuickPrompts" in advisor_js and "syncAdvisorQuickPrompts" in app_js
    assert "getApplyBody" in advisor_js and "selected_plan_id" in advisor_js

    # PORTFOLIO-4: #valuation-bar hidden only on Targets; renderAllFromOverview invalidates/re-runs What-If; promote sends pricing_mode; live-delta & Core-basis caption
    assert 'valBar.hidden = valid === "targets"' in auth_js
    assert "state.whatifResult = null;" in app_js and "runWhatIfAnalysis(false)" in app_js
    assert "pricing_mode: state.pricingMode" in whatif_js
    assert "Estimated Live Net Worth" in overview_js and "liveDeltaSub" in overview_js
    assert "asset-location-basis-caption" in tax_income_js and "Manageable Core basis" in tax_income_js

    # PORTFOLIO-5: Duplicate Export/Print/Reset/Mark-Reviewed buttons removed from cards; Open Checkup Sheet preserved
    assert 'href="/api/export?format=csv"' not in html
    assert 'href="/api/export?format=json"' not in html
    assert "print-overview-btn" not in html and "print-overview-btn" not in auth_js
    assert "reset-all-data-btn" not in html and "reset-all-data-btn" not in auth_js and "reset-all-data-btn" not in app_js
    assert "mark-reviewed-btn" not in html and "mark-reviewed-btn" not in targets_js
    assert 'id="open-checkup-from-targets-btn"' in html


def test_wave5_card_actions_and_overflow_menu_contracts() -> None:
    """Wave 5: Verify shared .tb-card-actions & overflow menu adoption and visual hygiene."""
    holdings_js = (APP_DIR / "app" / "static" / "js" / "views" / "holdings.js").read_text(encoding="utf-8")
    rebalance_js = (APP_DIR / "app" / "static" / "js" / "views" / "rebalance.js").read_text(encoding="utf-8")
    whatif_js = (APP_DIR / "app" / "static" / "js" / "views" / "whatif.js").read_text(encoding="utf-8")
    css = (APP_DIR / "app" / "static" / "styles.css").read_text(encoding="utf-8")

    # Shared action_menu primitives wired across holdings, rebalance checklist, and saved what-if rows
    assert "createOverflowButton" in holdings_js and "createCardActions" in holdings_js
    assert "createCardActions" in rebalance_js and "tb-copy-chip" in rebalance_js
    assert "createCardActions" in whatif_js

    # Zero 3px/4px screen card/callout accent border stripes
    assert "border-left: 4px solid" not in css
    assert "border-inline-start: 3px solid var(--accent)" not in css


def test_playtest_wave_fixes_and_advisor_contracts(tmp_path: Path) -> None:
    """Verify X6, 5.27, 5.28, 5.30, 5.31, 5.32, 5.33/X9, and X8 playtest fixes."""
    html = (APP_DIR / "app" / "static" / "index.html").read_text(encoding="utf-8")
    css = (APP_DIR / "app" / "static" / "styles.css").read_text(encoding="utf-8")
    advisor_js = (APP_DIR / "app" / "static" / "js" / "advisor.js").read_text(encoding="utf-8")
    holdings_js = (APP_DIR / "app" / "static" / "js" / "views" / "holdings.js").read_text(encoding="utf-8")
    overview_js = (APP_DIR / "app" / "static" / "js" / "views" / "overview.js").read_text(encoding="utf-8")
    tax_income_js = (APP_DIR / "app" / "static" / "js" / "views" / "tax_income.js").read_text(encoding="utf-8")
    charts_js = (APP_DIR / "app" / "static" / "charts.js").read_text(encoding="utf-8")

    # X6: Advisor boots closed, robot header icon, "+ New" button, stacked starter cards, no horizontal prompt override
    assert 'id="workspace-layout" class="workspace-layout advisor-collapsed"' in html
    assert 'aria-expanded="false"' in html
    assert '<tb-icon name="robot" class="robot-icon"></tb-icon>' in html
    assert ">+ New</button>" in html
    assert "+ New Thread" not in html
    assert 'id="advisor-prompts" class="advisor-prompts"' in html
    assert "tb-starter-card" in html
    assert "starterPromptsEl:" in advisor_js
    assert "defaultOpen: false" in advisor_js
    assert ".advisor-prompts {" not in css

    # 5.27: Compact mobile + Account button exposed in Holdings toolbar
    assert 'id="holdings-mobile-add-account-btn"' in html
    assert ".holdings-mobile-actions" in css

    # 5.28: Empty-state neutral "No Holdings" drift status & neutral "—" allocation bar drift
    assert '"No Holdings"' in overview_js
    assert "isEmpty: !hasAllocationBase" in overview_js
    assert 'b.status === "empty"' in charts_js

    # 5.30: Status pills protected against mid-word clipping on narrow viewports
    assert ".guardrail-card .pill" in css
    assert "flex-shrink: 0;" in css and "overflow: visible;" in css

    # 5.31: Grid-2 stacks cleanly when Tax-Bucket Placement expands to Location Matrix
    assert ".grid-2:has(> .card-span-full)" in css
    assert "grid-2-stacked" in css and "grid-2-stacked" in tax_income_js

    # 5.32: Wider Proxy Tickers track in Targets & non-truncating account badge in Consolidated Holdings
    assert "grid-column: 4 / 6;" in css
    assert "max-inline-size: 98px;" not in css

    # 5.33 / Round 2 #10: Snapshot History menu item uses "history" icon via shared createOverflowButton (never "trash" or "archive")
    snap_menu = re.search(r'label:\s*"Snapshot History"[^}]+', holdings_js)
    assert snap_menu is not None
    assert 'icon: "history"' in snap_menu.group(0)
    assert '"trash"' not in snap_menu.group(0)
    assert "createOverflowButton(" in holdings_js

    # Round 2 #11: What-If .form-grid alignment, single-line sleeve pills, Mobile + Account aria-label
    assert 'id="holdings-mobile-add-account-btn"' in html
    assert 'aria-label="Add Account"' in html
    assert re.search(r"\.form-grid\s*\{[^}]*align-items:\s*end;", css)
    assert re.search(r"\.whatif-form-grid\s+select\s*\{[^}]*white-space:\s*nowrap;", css)
    lt_block = re.search(r"(?m)^\s*\.lookthrough-btn\s*\{([^}]*)\}", css)
    assert lt_block is not None
    assert "white-space: nowrap;" in lt_block.group(1)
    assert "white-space: normal;" not in lt_block.group(1)

    # X6 backend: _hydrate_message_row surfaces stored model on messages & bootstrap exposes semantic default_model
    cfg = _make_settings(tmp_path)
    app = create_portfolio_app(cfg)
    client = TestClient(app)
    _login(client)
    boot = client.get("/api/bootstrap").json()
    assert boot.get("default_model") in {"Fast", "Balanced", "Deep", "Extra Deep", "Auto"}

    db = app.state.db
    user = db.get_user_by_email("alice@example.com")
    assert user is not None
    thread = db.get_or_create_default_thread(user["id"])
    db.append_message(
        user["id"],
        thread["id"],
        role="assistant",
        content="Test reply.",
        model="gemini-4-neon-medium",
        auto_title=False,
    )
    msgs_res = client.get(f"/api/advisor/threads/{thread['id']}/messages")
    assert msgs_res.status_code == 200
    msgs = msgs_res.json()["messages"]
    assert msgs[-1]["model"] == "gemini-4-neon-medium"

