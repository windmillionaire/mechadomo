"""Unit tests for the 19-point Personal Toolbox contract suite (`toolbox_core.testing`)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

from toolbox_core.app_routes import register_shell_routes
from toolbox_core.auth import install_origin_csrf_middleware
from toolbox_core.config import BaseToolboxSettings
from toolbox_core.testing import (
    assert_toolbox_app_contract,
    assert_ux_and_autofill_hygiene,
    audit_advisor_chassis_contract,
    audit_auth_and_csrf_contract,
    audit_cache_bust_versions,
    audit_chrome_glyphs,
    audit_dom_id_parity,
    audit_feedback_and_proposals,
    audit_ios_antizoom_css,
    audit_js_api_routes,
    audit_js_syntax,
    audit_multipart_uploads_contract,
    audit_no_manual_theme_toggles,
    audit_public_repo_hygiene,
    audit_pwa_contract,
    audit_runtime_security_contract,
    audit_shared_ui_chassis,
    audit_sqlite_chassis_contract,
    audit_toolbox_ui_js_usage,
)


def _write_full_contract_app(root: Path, *, with_chassis: bool = True) -> Path:
    app_py = root / "app"
    static = app_py / "static"
    static.mkdir(parents=True)

    (app_py / "__init__.py").write_text("", encoding="utf-8")
    (app_py / "main.py").write_text(
        """from fastapi import FastAPI
from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.app_routes import register_settings_routes
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.ui import mount_toolbox_ui, sw_response, toolbox_ui_head_tags

app = FastAPI()
mount_toolbox_ui(app)
register_settings_routes(app, settings=None, get_current_user=None)
registry = ProposalRegistry(app_key="demo", fence_tag="demo-proposal")
""",
        encoding="utf-8",
    )
    (app_py / "prompts.py").write_text(
        """SYSTEM_PROMPT = '''
Emit ```demo-proposal
{"action": "add_item", "title": "Add starter item", "summary": "Adds an item", "payload": {}}
```
'''
""",
        encoding="utf-8",
    )

    head_link = (
        '  <link rel="stylesheet" href="/_toolbox/ui/v/abc123456789/tokens.css">\n'
        if with_chassis
        else '  <link rel="stylesheet" href="/static/styles.css?v=3">\n'
    )
    script_tag = (
        '  <script type="module" src="/static/app.js"></script>\n'
        if with_chassis
        else '  <script type="module" src="/static/app.js?v=3"></script>\n'
    )

    (static / "index.html").write_text(
        f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <meta name="color-scheme" content="light dark">
  <title>Demo App</title>
{head_link}{script_tag}</head>
<body>
  <div id="google-signin-slot"></div>
  <nav id="suite-nav" aria-label="Suite">
    <a href="/home" class="suite-link"><tb-icon name="external"></tb-icon><span>Home</span></a>
  </nav>
  <form id="auth-form" data-auth-form="true">
    <input id="auth-email" type="email">
  </form>
  <form id="note-form" autocomplete="off">
    <input id="note-input" type="text" autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other">
    <textarea id="note-body" autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other"></textarea>
    <button type="submit" id="save-btn" class="btn btn-primary"><span>Save</span></button>
  </form>
  <button type="button" id="close-btn" class="btn-icon" aria-label="Close"><tb-icon name="close"></tb-icon></button>
  <button type="button" id="math-btn">2 × 3</button>
  <p>Route: CA → NYC</p>
  <tb-settings-modal id="settings-modal"></tb-settings-modal>
</body>
</html>
""",
        encoding="utf-8",
    )

    css_body = """@layer app {
  :where(input:not([type="checkbox"]):not([type="radio"]):not([type="range"]), select, textarea) {
    font-family: inherit;
    line-height: inherit;
    font-size: max(1rem, 1em);
  }
  @media (pointer: fine) {
    :where(input:not([type="checkbox"]):not([type="radio"]):not([type="range"]), select, textarea) {
      font-size: 0.9375rem;
    }
  }
  #google-signin-slot iframe {
    color-scheme: light;
    background: transparent;
  }
}
"""
    (static / "styles.css").write_text(css_body, encoding="utf-8")

    (static / "app.js").write_text(
        """const darkMedia = window.matchMedia("(prefers-color-scheme: dark)");
function disableAutofill(el) {
  el.setAttribute("autocomplete", "off");
  el.setAttribute("data-1p-ignore", "true");
  el.setAttribute("data-lpignore", "true");
  el.setAttribute("data-bwignore", "true");
  el.setAttribute("data-form-type", "other");
  return el;
}
function renderSignIn() {
  const theme = darkMedia.matches ? "filled_black" : "outline";
  return [document.getElementById("google-signin-slot"), theme];
}
darkMedia.addEventListener("change", renderSignIn);
function createRow() {
  const inp = disableAutofill(document.createElement("input"));
  inp.type = "text";
  document.getElementById("note-form").append(inp);
}
export { createRow };
""",
        encoding="utf-8",
    )

    (static / "manifest.json").write_text(
        json.dumps({"name": "Demo App", "short_name": "Demo", "start_url": "/", "display": "standalone"}),
        encoding="utf-8",
    )

    (static / "sw.js").write_text(
        """self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (url.pathname.startsWith("/_toolbox/push/")) return;
  event.respondWith(
    fetch(event.request, { redirect: "manual" }).then((resp) => {
      if (resp.type === "opaqueredirect" || resp.status === 530) {
        return caches.match(event.request);
      }
      return resp;
    })
  );
});
""",
        encoding="utf-8",
    )

    (root / ".env.example").write_text(
        "DEMO_ORIGIN=http://127.0.0.1:8210\n"
        "ADMIN_EMAILS=admin@example.com\n"
        "APP_SECRET_KEY=replace-with-64-hex-chars\n"
        "GEMINI_API_KEY=\n",
        encoding="utf-8",
    )
    return root


def test_full_13_point_contract_passes_on_compliant_app(tmp_path: Path) -> None:
    app_root = _write_full_contract_app(tmp_path / "good-app", with_chassis=True)
    assert_ux_and_autofill_hygiene(app_root)
    assert_toolbox_app_contract(
        app_root,
        app_key="demo",
        strict_ui_chassis=True,
        require_advisor=True,
        require_pwa=True,
        require_feedback=True,
        allow_manual_v=False,
        check_js_syntax=True,
    )


def test_contract_point_3_manual_theme_toggles(tmp_path: Path) -> None:
    app_root = _write_full_contract_app(tmp_path / "theme-toggle")
    static = app_root / "app" / "static"

    # Comments mentioning data-theme must NOT false-positive
    (static / "styles.css").write_text(
        (static / "styles.css").read_text(encoding="utf-8") + "\n/* Never use data-theme */\n",
        encoding="utf-8",
    )
    assert audit_no_manual_theme_toggles(static) == []

    # Active CSS [data-theme="dark"] caught
    (static / "styles.css").write_text(
        (static / "styles.css").read_text(encoding="utf-8") + '\n[data-theme="dark"] { color: white; }\n',
        encoding="utf-8",
    )
    assert audit_no_manual_theme_toggles(static)
    with pytest.raises(AssertionError, match="manual theme"):
        assert_toolbox_app_contract(app_root, app_key="demo")

    # localStorage theme key caught in JS
    app_root2 = _write_full_contract_app(tmp_path / "theme-ls")
    js = app_root2 / "app" / "static" / "app.js"
    js.write_text(js.read_text(encoding="utf-8") + '\nlocalStorage.setItem("app.theme", "dark");\n', encoding="utf-8")
    assert audit_no_manual_theme_toggles(app_root2 / "app" / "static")


def test_contract_point_4_chrome_glyphs_arrows_sparkles_and_prose_safe(tmp_path: Path) -> None:
    app_root = _write_full_contract_app(tmp_path / "chrome-glyphs")
    static = app_root / "app" / "static"
    assert audit_chrome_glyphs(static) == []

    # Sparkles, stars, edge arrows in buttons/nav, and <tb-icon name="sparkles"> caught
    idx = static / "index.html"
    idx.write_text(
        idx.read_text(encoding="utf-8").replace(
            "</body>",
            """  <button type="button" id="ai-sparkle">✨ Suggest</button>
  <button type="button" id="star-btn">★ Pin</button>
  <button type="button" id="back-btn">← Back</button>
  <button type="button" id="prose-arrow-btn">CA → NYC</button>
  <nav><a href="/wake">Wake Hub ↗</a></nav>
  <tb-icon name="sparkles"></tb-icon>
</body>""",
        ),
        encoding="utf-8",
    )
    js = static / "app.js"
    js.write_text(
        js.read_text(encoding="utf-8") + '\nconst badIcon = tbIcon("sparkles");\n',
        encoding="utf-8",
    )
    violations = audit_chrome_glyphs(static)
    assert any("ai-sparkle" in v for v in violations)
    assert any("star-btn" in v for v in violations)
    assert any("back-btn" in v for v in violations)
    assert any("Wake Hub" in v or "\u2197" in v for v in violations)
    assert any("sparkles" in v for v in violations)
    # Prose arrow "CA → NYC" must NOT be flagged!
    assert not any("prose-arrow-btn" in v for v in violations)


def test_contract_point_7_ios_antizoom_guard(tmp_path: Path) -> None:
    app_root = _write_full_contract_app(tmp_path / "ios-zoom")
    static = app_root / "app" / "static"
    assert audit_ios_antizoom_css(static) == []

    # Unconditional <1rem on input outside @media (pointer: fine) caught
    css = static / "styles.css"
    css.write_text(
        css.read_text(encoding="utf-8") + "\n.filter input { font-size: 0.875rem; }\n",
        encoding="utf-8",
    )
    v = audit_ios_antizoom_css(static)
    assert len(v) == 1 and "0.875rem" in v[0]
    with pytest.raises(AssertionError, match="auto-zoom"):
        assert_toolbox_app_contract(app_root, app_key="demo", strict_ui_chassis=True)

    # font: inherit on textarea outside @media (pointer: fine) caught
    app_root2 = _write_full_contract_app(tmp_path / "ios-inherit")
    css2 = app_root2 / "app" / "static" / "styles.css"
    css2.write_text(
        css2.read_text(encoding="utf-8") + "\ntextarea { font: inherit; }\n",
        encoding="utf-8",
    )
    assert any("font: inherit" in item for item in audit_ios_antizoom_css(app_root2 / "app" / "static"))


def test_contract_point_8_cache_bust_consistency_and_forbid_manual_v(tmp_path: Path) -> None:
    # Consistent manual ?v=3 passes when allow_manual_v=True, fails when allow_manual_v=False
    app_root = _write_full_contract_app(tmp_path / "manual-v", with_chassis=False)
    static = app_root / "app" / "static"
    assert audit_cache_bust_versions(static, allow_manual_v=True) == []
    assert audit_cache_bust_versions(static, allow_manual_v=False)

    # Mismatched ?v=3 vs ?v=4 fails even when allow_manual_v=True
    idx = static / "index.html"
    idx.write_text(idx.read_text(encoding="utf-8").replace("app.js?v=3", "app.js?v=4"), encoding="utf-8")
    v = audit_cache_bust_versions(static, allow_manual_v=True)
    assert v and "Inconsistent ?v=" in v[0]


def test_contract_point_9_shared_ui_chassis_and_layer(tmp_path: Path) -> None:
    app_root = _write_full_contract_app(tmp_path / "no-chassis", with_chassis=False)
    (app_root / "app" / "main.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n", encoding="utf-8")
    (app_root / "app" / "static" / "styles.css").write_text(
        "#google-signin-slot iframe { color-scheme: light; background: transparent; }\n",
        encoding="utf-8",
    )
    v = audit_shared_ui_chassis(app_root)
    assert len(v) >= 2
    assert any("/_toolbox/ui/v/" in item for item in v)
    assert any("@layer" in item for item in v)


def test_contract_point_10_pwa_wake_portal_and_manifest(tmp_path: Path) -> None:
    app_root = _write_full_contract_app(tmp_path / "bad-pwa")
    static = app_root / "app" / "static"
    # Strip sw_response from main.py and replace sw.js with stripped Wake-blind SW
    (app_root / "app" / "main.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n", encoding="utf-8")
    (static / "sw.js").write_text(
        'self.addEventListener("fetch", (e) => { if (new URL(e.request.url).pathname.startsWith("/_toolbox/")) return; });\n',
        encoding="utf-8",
    )
    (static / "manifest.json").unlink()

    v = audit_pwa_contract(app_root)
    assert any("manifest.json" in item for item in v)
    assert any("/_toolbox/push/" in item for item in v)
    assert any("530" in item for item in v)
    assert any("opaqueredirect" in item for item in v)


def test_contract_point_11_feedback_and_proposal_title(tmp_path: Path) -> None:
    app_root = _write_full_contract_app(tmp_path / "no-feedback")
    (app_root / "app" / "main.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n", encoding="utf-8")
    (app_root / "app" / "prompts.py").write_text(
        'PROMPT = """```demo-proposal\n{"action": "save", "summary": "x", "payload": {}}\n```"""\n',
        encoding="utf-8",
    )
    v = audit_feedback_and_proposals(app_root, require_feedback=True, require_advisor=True)
    assert any("toolbox-feedback" in item for item in v)
    assert any("'title'" in item for item in v)


def test_contract_point_12_public_repo_hygiene(tmp_path: Path) -> None:
    app_root = _write_full_contract_app(tmp_path / "leaky")
    assert audit_public_repo_hygiene(app_root) == []

    # Ignored .env and data/ files are never flagged
    (app_root / ".env").write_text("ADMIN_EMAILS=realperson@personaldomain.org\n", encoding="utf-8")
    (app_root / "data").mkdir()
    (app_root / "data" / "notes.txt").write_text("realperson@personaldomain.org\n", encoding="utf-8")
    assert audit_public_repo_hygiene(app_root) == []

    # Tracked file with personal email and API key prefix caught
    (app_root / "app" / "leaky.py").write_text(
        'OWNER = "alice@mycompany-private.io"\n'
        'KEY = "AIzaSyD1234567890abcdef1234567890abcdef12"\n',
        encoding="utf-8",
    )
    v = audit_public_repo_hygiene(app_root)
    assert any("mycompany-private.io" in item for item in v)
    assert any("API key" in item for item in v)


def test_contract_point_13_js_syntax(tmp_path: Path) -> None:
    if not shutil.which("node"):
        pytest.skip("node not installed")
    app_root = _write_full_contract_app(tmp_path / "bad-js")
    static = app_root / "app" / "static"
    assert audit_js_syntax(static) == []

    (static / "broken.js").write_text("function oops( { return 1; }\n", encoding="utf-8")
    v = audit_js_syntax(static)
    assert len(v) == 1 and "broken.js" in v[0]
    with pytest.raises(AssertionError, match="broken.js"):
        assert_toolbox_app_contract(app_root, app_key="demo", check_js_syntax=True)


def test_recursive_static_audits_and_cross_module_dom_ids(tmp_path: Path) -> None:
    app_root = _write_full_contract_app(tmp_path / "split-app", with_chassis=True)
    js_sub = app_root / "app" / "static" / "js"
    js_sub.mkdir()
    (js_sub / "dom.js").write_text(
        "export const $ = (id) => document.getElementById(id);\n",
        encoding="utf-8",
    )
    (js_sub / "view.js").write_text(
        'import { $ } from "./dom.js";\n'
        'export function broken() {\n'
        '  alert("nope");\n'
        '  return $("nonexistent-dom-id");\n'
        '}\n',
        encoding="utf-8",
    )
    dom_v = audit_dom_id_parity(app_root / "app" / "static")
    assert dom_v and "nonexistent-dom-id" in dom_v[0]
    with pytest.raises(AssertionError, match="js/view.js"):
        assert_toolbox_app_contract(app_root, app_key="demo", strict_ui_chassis=True)


def test_contract_point_14_js_api_route_cross_check_with_routers(tmp_path: Path) -> None:
    app_root = _write_full_contract_app(tmp_path / "api-routes", with_chassis=True)
    routes_dir = app_root / "app" / "routes"
    routes_dir.mkdir()
    (routes_dir / "__init__.py").write_text("", encoding="utf-8")
    (routes_dir / "items.py").write_text(
        "from fastapi import APIRouter\n"
        'router = APIRouter(prefix="/api/items")\n'
        '@router.get("")\n'
        "def list_items(): return []\n"
        '@router.delete("/{item_id}")\n'
        "def delete_item(item_id: int): return {'ok': True}\n",
        encoding="utf-8",
    )
    (app_root / "app" / "main.py").write_text(
        (app_root / "app" / "main.py").read_text(encoding="utf-8")
        + "\nfrom toolbox_core.app_routes import register_auth_routes\n"
        + "register_auth_routes(app)\n",
        encoding="utf-8",
    )
    js_sub = app_root / "app" / "static" / "js"
    js_sub.mkdir()
    (js_sub / "api.js").write_text(
        'export async function okCalls(id, qs) {\n'
        '  await fetch("/api/items");\n'
        '  await fetch(`/api/items/${encodeURIComponent(id)}`);\n'
        '  await fetch(`/api/items${qs}`);\n'
        '  await fetch("/api/auth/logout", { method: "POST" });\n'
        '  const isAuth = "/api/auth/";\n'
        '  return isAuth;\n'
        '}\n',
        encoding="utf-8",
    )
    assert audit_js_api_routes(app_root) == []

    # Add a typo route in a nested module — caught immediately!
    (js_sub / "api.js").write_text(
        (js_sub / "api.js").read_text(encoding="utf-8")
        + '\nexport const bad = () => fetch("/api/iteems/typo");\n',
        encoding="utf-8",
    )
    v = audit_js_api_routes(app_root)
    assert len(v) == 1 and "js/api.js" in v[0] and "/api/iteems/typo" in v[0]
    with pytest.raises(AssertionError, match="/api/iteems/typo"):
        assert_toolbox_app_contract(app_root, app_key="demo", strict_ui_chassis=True)


def test_audit_toolbox_ui_js_usage_catches_advisor_api_mismatches(tmp_path: Path) -> None:
    app_root = _write_full_contract_app(tmp_path / "ui-usage", with_chassis=True)
    static = app_root / "app" / "static"
    js_sub = static / "js"
    js_sub.mkdir()

    # Valid usage + commented mentions pass cleanly
    (js_sub / "advisor.js").write_text(
        """// Never call _chatAutoScroll?.maybeScroll() or { visibleText, pendingTitle }
export function good(autoScroll, activityEl, raw) {
  autoScroll?.scrollToBottom(true);
  renderLiveActivity(activityEl, { text: "Thinking...", startedAt: 0, active: true });
  const { text: visibleText, buildingProposal } = sanitizeStreamingProposals(raw, "demo-proposal", { isFinal: false });
  return [visibleText, buildingProposal];
}
""",
        encoding="utf-8",
    )
    assert audit_toolbox_ui_js_usage(static) == []

    # Broken usage matching Radar's live crash patterns -> all 3 categories caught
    (js_sub / "advisor.js").write_text(
        """export function broken(autoScroll, activityEl, ev, raw) {
  autoScroll?.maybeScroll();
  renderLiveActivity(activityEl, "Scouting...");
  renderLiveActivity(activityEl, ev.message || "Working...");
  const { visibleText, pendingTitle } = sanitizeStreamingProposals(raw, "demo-proposal");
  return [visibleText, pendingTitle];
}
""",
        encoding="utf-8",
    )
    violations = audit_toolbox_ui_js_usage(static)
    assert len(violations) == 4
    assert any("maybeScroll" in v for v in violations)
    assert sum("renderLiveActivity" in v for v in violations) == 2
    assert any("visibleText/pendingTitle" in v for v in violations)
    with pytest.raises(AssertionError, match="maybeScroll"):
        assert_toolbox_app_contract(app_root, app_key="demo", check_js_syntax=False)


def test_contract_point_14_parses_auth_and_advisor_aliases_and_prefixes(tmp_path: Path) -> None:
    # 1. Custom auth aliases + custom advisor prefix + legacy_prefixes (including module constant)
    app_root = _write_full_contract_app(tmp_path / "aliases-app", with_chassis=True)
    (app_root / "app" / "main.py").write_text(
        """from fastapi import FastAPI
from toolbox_core.app_routes import register_advisor_routes, register_auth_routes

LEGACY_CHAT_PREFIXES = ("/api/chat",)
app = FastAPI()
register_auth_routes(
    app,
    public_config_aliases=("/api/config",),
    dev_login_aliases=("/api/auth/dev-login",),
)
register_advisor_routes(
    app,
    prefix="/api/tutor",
    legacy_prefixes=LEGACY_CHAT_PREFIXES,
)
""",
        encoding="utf-8",
    )
    js_sub = app_root / "app" / "static" / "js"
    js_sub.mkdir()
    (js_sub / "client.js").write_text(
        """export async function calls(tid, pid) {
  await fetch("/api/config");
  await fetch("/api/auth/dev-login", { method: "POST" });
  await fetch(`/api/tutor/threads/${tid}`);
  await fetch(`/api/tutor/threads/${tid}/chat`, { method: "POST" });
  await fetch(`/api/tutor/threads/${tid}/messages`, { method: "POST" });
  await fetch(`/api/tutor/threads/${tid}/cancel`, { method: "POST" });
  await fetch(`/api/tutor/proposals/${pid}/apply`, { method: "POST" });
  await fetch(`/api/tutor/proposals/${pid}/dismiss`, { method: "POST" });
  await fetch(`/api/chat/stream`, { method: "POST" });
  await fetch(`/api/chat/proposals/${pid}/undo`, { method: "POST" });
}
""",
        encoding="utf-8",
    )
    assert audit_js_api_routes(app_root) == []

    # Default /api/advisor/stream is NOT mounted when prefix="/api/tutor" -> caught!
    (js_sub / "client.js").write_text(
        (js_sub / "client.js").read_text(encoding="utf-8")
        + '\nexport const wrong = () => fetch("/api/advisor/stream");\n',
        encoding="utf-8",
    )
    violations = audit_js_api_routes(app_root)
    assert len(violations) == 1 and "/api/advisor/stream" in violations[0]

    # 2. Without public_config_aliases / dev_login_aliases (and include_dev_login=False), aliases are flagged
    app_root2 = _write_full_contract_app(tmp_path / "strict-auth-app", with_chassis=True)
    (app_root2 / "app" / "main.py").write_text(
        """from fastapi import FastAPI
from toolbox_core.app_routes import register_auth_routes

app = FastAPI()
register_auth_routes(app, include_dev_login=False)
""",
        encoding="utf-8",
    )
    js_sub2 = app_root2 / "app" / "static" / "js"
    js_sub2.mkdir()
    (js_sub2 / "auth.js").write_text(
        """export async function badCalls() {
  await fetch("/api/config");
  await fetch("/api/auth/dev", { method: "POST" });
  await fetch("/api/auth/dev-login", { method: "POST" });
}
""",
        encoding="utf-8",
    )
    v2 = audit_js_api_routes(app_root2)
    assert any("/api/config" in item for item in v2)
    assert any("/api/auth/dev" in item and "/api/auth/dev-login" not in item for item in v2)
    assert any("/api/auth/dev-login" in item for item in v2)


def _write_full_19_point_app(root: Path) -> Path:
    app_root = _write_full_contract_app(root, with_chassis=True)
    app_py = app_root / "app"
    static = app_py / "static"
    routes = app_py / "routes"
    routes.mkdir(exist_ok=True)
    (routes / "__init__.py").write_text("", encoding="utf-8")
    (routes / "items.py").write_text(
        """from fastapi import APIRouter, Request
from toolbox_core.uploads import parse_multipart_or_json

router = APIRouter(prefix="/api/items")


@router.post("/upload")
async def upload_item(request: Request) -> dict[str, int]:
    form = await parse_multipart_or_json(request)
    return {"files": len(form.files)}
""",
        encoding="utf-8",
    )
    (app_py / "db.py").write_text(
        """\"\"\"SQLite store. Never sets PRAGMA journal_mode or ad-hoc PRAGMA table_info(\"\"\"
from pathlib import Path
from toolbox_core.sqlite import Migration, SQLiteDatabase, ensure_columns, run_migrations

SCHEMA_SQL = "CREATE TABLE IF NOT EXISTS items (id INTEGER PRIMARY KEY, text TEXT NOT NULL);"


class DemoDB(SQLiteDatabase):
    def __init__(self, db_path: Path) -> None:
        super().__init__(db_path)
        run_migrations(
            self,
            (Migration(1, "init", lambda conn: ensure_columns(conn, "items", ())),),
            baseline_sql=SCHEMA_SQL,
        )
""",
        encoding="utf-8",
    )
    (app_py / "config.py").write_text(
        """from dataclasses import dataclass
from toolbox_core.config import validate_https_runtime


@dataclass
class Settings:
    app_secret_key: str = "a" * 64
    secure_cookies: bool = False
    dev_bypass_email: str = ""

    def validate_runtime(self) -> None:
        validate_https_runtime(self.app_secret_key, self.secure_cookies, self.dev_bypass_email)
""",
        encoding="utf-8",
    )
    (app_py / "main.py").write_text(
        """from fastapi import FastAPI, Request
from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.app_routes import (
    register_advisor_routes,
    register_auth_routes,
    register_settings_routes,
    register_shell_routes,
)
from toolbox_core.auth import install_origin_csrf_middleware, is_dev_bypass_allowed
from toolbox_core.proposals import ProposalRegistry

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
install_origin_csrf_middleware(app, get_allowed_origins=("http://127.0.0.1:8210",))
register_shell_routes(app, settings=None, static_dir=".")
register_auth_routes(app, settings=None, signer=None, get_current_user=None)
register_settings_routes(app, settings=None, get_current_user=None)
register_advisor_routes(app, settings=None, get_current_user=None, runner=None, proposal_registry=None)
registry = ProposalRegistry(app_key="demo", fence_tag="demo-proposal")


def public_extra(cfg, request: Request) -> dict[str, object]:
    allowed = is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=request)
    return {"dev_bypass_email": cfg.dev_bypass_email if allowed else ""}
""",
        encoding="utf-8",
    )
    js_dir = static / "js"
    js_dir.mkdir(exist_ok=True)
    (js_dir / "advisor.js").write_text(
        """import { createAdvisorController } from "toolbox-ui";

export function mountAdvisor() {
  return createAdvisorController({ fenceTag: "demo-proposal" });
}
""",
        encoding="utf-8",
    )
    return app_root


def test_full_19_point_contract_passes_on_compliant_app(tmp_path: Path) -> None:
    app_root = _write_full_19_point_app(tmp_path / "good-19")
    assert_toolbox_app_contract(
        app_root,
        app_key="demo",
        strict_ui_chassis=True,
        require_advisor=True,
        require_pwa=True,
        require_feedback=True,
        allow_manual_v=False,
        check_js_syntax=True,
        strict_auth_csrf=True,
        strict_sqlite_chassis=True,
        strict_advisor_chassis=True,
        strict_multipart_uploads=True,
        strict_runtime_security=True,
    )


def test_contract_point_15_auth_and_csrf_violations(tmp_path: Path) -> None:
    app_root = _write_full_19_point_app(tmp_path / "p15-ok")
    assert audit_auth_and_csrf_contract(app_root) == []

    # Missing install_origin_csrf_middleware & register_auth_routes, router.routes hack,
    # bare delete_cookie, custom auth routes, and unguarded dev_bypass_email checks
    bad_root = _write_full_19_point_app(tmp_path / "p15-bad")
    (bad_root / "app" / "main.py").write_text(
        """from fastapi import APIRouter, FastAPI, Request, Response
from toolbox_core.auth import is_dev_bypass_allowed

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.router.routes[:] = [r for r in app.router.routes]
auth_router = APIRouter(prefix="/api/auth")


@app.post("/api/auth/google")
def custom_google() -> dict[str, bool]:
    return {"ok": True}


@auth_router.post("/dev-login")
def custom_dev(cfg, response: Response) -> dict[str, bool]:
    if not cfg.dev_bypass_email:
        response.delete_cookie("demo_session")
    return {"ok": is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies)}


def bad_none_request(cfg) -> bool:
    return is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=None)
""",
        encoding="utf-8",
    )
    violations = audit_auth_and_csrf_contract(bad_root)
    assert any("install_origin_csrf_middleware" in v for v in violations)
    assert any("register_auth_routes" in v for v in violations)
    assert any("router.routes" in v for v in violations)
    assert any("delete_cookie" in v for v in violations)
    assert any("/api/auth/google" in v for v in violations)
    assert any("/api/auth/dev-login" in v for v in violations)
    assert sum("without request=" in v for v in violations) == 2
    assert any("without guarding" in v for v in violations)
    with pytest.raises(AssertionError, match="router.routes"):
        assert_toolbox_app_contract(bad_root, app_key="demo", strict_auth_csrf=True, check_js_syntax=False)


def test_contract_point_16_sqlite_chassis_violations(tmp_path: Path) -> None:
    app_root = _write_full_19_point_app(tmp_path / "p16-ok")
    assert audit_sqlite_chassis_contract(app_root) == []

    bad_root = _write_full_19_point_app(tmp_path / "p16-bad")
    (bad_root / "app" / "db.py").write_text(
        """import sqlite3
from sqlite3 import connect as raw_connect

SCHEMA_SQL = "PRAGMA journal_mode = WAL; CREATE TABLE items (id INTEGER);"


def init(path: str) -> None:
    conn = sqlite3.connect(path)
    conn2 = raw_connect(path)
    conn.execute("PRAGMA table_info(items)")
    conn2.close()
    conn.close()
""",
        encoding="utf-8",
    )
    violations = audit_sqlite_chassis_contract(bad_root)
    assert sum("sqlite3.connect()" in v for v in violations) == 2
    assert any("PRAGMA journal_mode" in v for v in violations)
    assert any("PRAGMA table_info(" in v for v in violations)
    with pytest.raises(AssertionError, match="sqlite3.connect"):
        assert_toolbox_app_contract(bad_root, app_key="demo", strict_sqlite_chassis=True, check_js_syntax=False)


def test_contract_point_17_advisor_chassis_violations(tmp_path: Path) -> None:
    app_root = _write_full_19_point_app(tmp_path / "p17-ok")
    assert audit_advisor_chassis_contract(app_root) == []

    bad_root = _write_full_19_point_app(tmp_path / "p17-bad")
    (bad_root / "app" / "main.py").write_text(
        (bad_root / "app" / "main.py").read_text(encoding="utf-8").replace("register_advisor_routes", "noop_advisor"),
        encoding="utf-8",
    )
    (bad_root / "app" / "static" / "js" / "advisor.js").write_text(
        "// import { createAdvisorController } from 'toolbox-ui'; createAdvisorController({});\nexport const x = 1;\n",
        encoding="utf-8",
    )
    violations = audit_advisor_chassis_contract(bad_root)
    assert any("register_advisor_routes" in v for v in violations)
    assert any("createAdvisorController" in v for v in violations)
    with pytest.raises(AssertionError, match="createAdvisorController"):
        assert_toolbox_app_contract(
            bad_root,
            app_key="demo",
            strict_advisor_chassis=True,
            check_js_syntax=False,
        )


def test_contract_point_18_multipart_uploads_violations(tmp_path: Path) -> None:
    app_root = _write_full_19_point_app(tmp_path / "p18-ok")
    # Bounded chunked read in routes is allowed
    (app_root / "app" / "routes" / "chunked.py").write_text(
        """async def read_chunk(upload) -> bytes:
    return await upload.read(65536)
""",
        encoding="utf-8",
    )
    assert audit_multipart_uploads_contract(app_root) == []

    bad_root = _write_full_19_point_app(tmp_path / "p18-bad")
    (bad_root / "app" / "routes" / "uploads.py").write_text(
        """from email.parser import BytesParser


async def bad_route(request, upload):
    raw = await request.body()
    part = await upload.read()
    neg = await upload.read(-1)
    return BytesParser(), raw, part, neg
""",
        encoding="utf-8",
    )
    violations = audit_multipart_uploads_contract(bad_root)
    assert any("BytesParser" in v for v in violations)
    assert any("await *.body()" in v for v in violations)
    assert sum("await *.read()" in v for v in violations) == 2
    with pytest.raises(AssertionError, match="BytesParser"):
        assert_toolbox_app_contract(
            bad_root,
            app_key="demo",
            strict_multipart_uploads=True,
            check_js_syntax=False,
        )


def test_contract_point_19_runtime_security_static_and_live_asgi(tmp_path: Path) -> None:
    app_root = _write_full_19_point_app(tmp_path / "p19-static")
    assert audit_runtime_security_contract(app_root) == []

    # Static check catches missing openapi_url/docs_url/redoc_url=None and missing shell/CSRF wiring
    bad_static = _write_full_19_point_app(tmp_path / "p19-bad-static")
    (bad_static / "app" / "main.py").write_text(
        'from fastapi import FastAPI\napp = FastAPI(docs_url=None)\n',
        encoding="utf-8",
    )
    sv = audit_runtime_security_contract(bad_static)
    assert any("openapi_url=None" in v and "redoc_url=None" in v for v in sv)
    assert any("register_shell_routes" in v for v in sv)
    assert any("install_origin_csrf_middleware" in v for v in sv)

    # Live ASGI check passes on a properly wired FastAPI shell app (both app= and client=)
    live_root = _write_full_19_point_app(tmp_path / "p19-live")
    static_dir = live_root / "app" / "static"
    (static_dir / "index.html").write_text(
        """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Live Demo</title>
  <!-- toolbox:ui-head -->
  <link rel="stylesheet" href="/static/styles.css">
  <script type="module" src="/static/app.js"></script>
</head>
<body>
  <div id="google-signin-slot"></div>
  <form id="note-form" autocomplete="off">
    <input id="note-input" type="text" autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other">
  </form>
  <tb-settings-modal id="settings-modal"></tb-settings-modal>
</body>
</html>
""",
        encoding="utf-8",
    )
    cfg = BaseToolboxSettings(
        app_key="demo",
        app_name="Live Demo",
        tagline="Live check",
        origin="http://127.0.0.1:8210",
        port=8210,
        app_secret_key="a" * 64,
        google_oauth_client_id="",
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset(),
        allowlist_file=None,
        wake_origin="",
        base_domain="",
        dev_bypass_email="",
        data_dir=tmp_path / "live-data",
        db_path=tmp_path / "live-data" / "demo.db",
        activity_file=tmp_path / "live-data" / ".last-active",
    )
    good_app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    install_origin_csrf_middleware(good_app, get_allowed_origins=(cfg.origin,))
    register_shell_routes(good_app, settings=cfg, static_dir=static_dir, include_advisor=True)

    assert audit_runtime_security_contract(live_root, app=good_app) == []
    with TestClient(good_app) as live_client:
        assert audit_runtime_security_contract(live_root, client=live_client) == []
        assert_toolbox_app_contract(
            live_root,
            app_key="demo",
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
            client=live_client,
        )

    # Live ASGI check catches script-src 'unsafe-inline', missing sha256 hash, and enabled /openapi.json / /docs / /redoc
    bad_live_app = FastAPI()

    @bad_live_app.get("/")
    def bad_home() -> HTMLResponse:
        return HTMLResponse(
            '<html><head><script type="importmap">{"imports":{}}</script></head><body></body></html>',
            headers={"Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'"},
        )

    live_v = audit_runtime_security_contract(live_root, app=bad_live_app)
    assert any("openapi_url=None" in v for v in live_v)
    assert any("'unsafe-inline'" in v for v in live_v)
    assert any("'sha256-...'" in v for v in live_v)
    assert any("/openapi.json" in v for v in live_v)
    assert any("/docs" in v for v in live_v)
    assert any("/redoc" in v for v in live_v)
