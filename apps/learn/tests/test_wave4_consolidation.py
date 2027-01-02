"""Wave 4 consolidation regression tests for Learn (shared artifact server + LEARN-1..LEARN-6)."""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from conftest import APP_DIR, STATIC_DIR, authed_client, make_settings, read_all_static_js
from fastapi.testclient import TestClient

from app.agent_runner import LearnAgentRunner
from app.artifact_auth import ARTIFACT_TOKEN_MAX_AGE, SESSION_COOKIE, LearnTokenSigner
from app.artifact_server import create_artifact_app
from app.db import Database
from app.main import create_learn_app
from app.prompts import BASE_AGENTS_MD, build_atlas_summary
from app.routes import schemas as learn_schemas
from toolbox_core.artifact_server import ScopedArtifactTokenSigner


def test_shared_artifact_server_migration_preserves_signer_and_routes(tmp_path: Path) -> None:
    """ARTIFACT-SERVER-SHARED: LearnTokenSigner wraps ScopedArtifactTokenSigner & serves /learn/p + /p."""
    settings = make_settings(tmp_path)
    signer = LearnTokenSigner(settings.app_secret_key)
    assert isinstance(signer._artifact, ScopedArtifactTokenSigner)

    # Token signed by LearnTokenSigner verifies identically via ScopedArtifactTokenSigner with Learn params
    direct_signer = ScopedArtifactTokenSigner(
        settings.app_secret_key,
        salt="learn-artifact-v1",
        scope_key="l",
        cookie_name=SESSION_COOKIE,
        max_age_seconds=ARTIFACT_TOKEN_MAX_AGE,
    )
    tok = signer.sign_artifact_scope("usr_42", "lsn_99")
    assert direct_signer.verify_artifact_scope(tok) == ("usr_42", "lsn_99")
    assert signer.verify_artifact_scope(direct_signer.sign_artifact_scope("usr_42", "lsn_99")) == (
        "usr_42",
        "lsn_99",
    )

    lesson_dir = settings.lesson_dir("usr_42", "lsn_99")
    art_dir = lesson_dir / "artifacts" / "orbit-sim"
    art_dir.mkdir(parents=True, exist_ok=True)
    (art_dir / "index.html").write_text("<html><body><main>Orbit</main></body></html>", encoding="utf-8")
    (lesson_dir / "media" / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\nimg")

    art_client = TestClient(create_artifact_app(settings))
    for prefix in ("/learn/p", "/p"):
        html_resp = art_client.get(f"{prefix}/{tok}/artifacts/orbit-sim/index.html")
        assert html_resp.status_code == 200
        assert "Orbit" in html_resp.text
        assert "learn:print" in html_resp.text
        assert "e.source===window.parent" in html_resp.text
        media_resp = art_client.get(f"{prefix}/{tok}/media/pic.png")
        assert media_resp.status_code == 200


def test_learn1_atlas_summary_written_for_guide_and_js_context_scoping(tmp_path: Path) -> None:
    """LEARN-1: Non-lesson AI Guide writes recent lessons + shelf titles to atlas_summary.json & scopes JS context."""
    assert "atlas_summary.json" in BASE_AGENTS_MD

    captured_ws: list[Path] = []

    class _CapturingRunner(LearnAgentRunner):
        async def stream_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
            ws = kwargs.get("workspace_dir")
            if ws is not None:
                captured_ws.append(Path(ws))
            yield {
                "type": "done",
                "clean_text": "Connected your topics.",
                "content": "Connected your topics.",
                "raw_text": "Connected your topics.",
                "proposals": [],
                "malformed_proposals": [],
                "conversation_id": "conv_atlas_1",
                "model": "gemini-helium-medium",
                "auth_mode": "subscription",
                "steps": [],
                "usage": {},
            }

    cfg = make_settings(tmp_path)
    app = create_learn_app(cfg, agent_runner=_CapturingRunner(cfg))
    client = TestClient(app, base_url="http://127.0.0.1:8190")
    assert client.post("/api/auth/dev").status_code == 200

    root = client.post("/api/lessons", json={"topic": "Roman Concrete", "domain_key": "architecture"}).json()["lesson"]
    child = client.post(
        "/api/lessons",
        json={"topic": "Pozzolana Ash", "domain_key": "architecture", "parent_lesson_id": root["id"]},
    ).json()["lesson"]
    saved_book = client.post(
        "/api/shelf",
        json={"kind": "book", "title": "Vitruvius On Architecture", "creator": "Vitruvius"},
    ).json()["item"]
    done_book = client.post(
        "/api/shelf",
        json={"kind": "book", "title": "Finished Book", "creator": "Author"},
    ).json()["item"]
    assert client.patch(f"/api/shelf/{done_book['id']}", json={"status": "done"}).status_code == 200

    # Cap verification via build_atlas_summary
    synthetic = {
        "stats": {"total_lessons": 55},
        "lessons": [
            {
                "id": f"lsn_{i}",
                "title": f"Topic {i}",
                "domain_key": "science",
                "domain_name": "Science",
                "subtitle": f"Sub {i}",
                "status": "reading",
                "parent_lesson_id": None,
            }
            for i in range(55)
        ],
        "shelf": [],
    }
    capped = build_atlas_summary(synthetic)
    assert len(capped["recent_lessons"]) == 40

    # Non-lesson AI Guide turn writes rich atlas_summary.json & documents it in AGENTS.md
    thread = client.post("/api/advisor/threads", json={"title": "Atlas Guide"}).json()["thread"]
    with client.stream(
        "POST",
        "/api/advisor/stream",
        json={"thread_id": thread["id"], "message": "Connect two of my recent Atlas topics"},
    ) as resp:
        assert resp.status_code == 200
        _ = "".join(resp.iter_text())

    assert len(captured_ws) == 1
    ws = captured_ws[0]
    summary = json.loads((ws / "atlas_summary.json").read_text(encoding="utf-8"))
    assert summary["stats"]["total_lessons"] == 2
    by_id = {item["id"]: item for item in summary["recent_lessons"]}
    assert by_id[child["id"]]["title"] == "Pozzolana Ash"
    assert by_id[child["id"]]["parent_trail"] == ["Roman Concrete"]
    assert [item["title"] for item in summary["saved_shelf"]] == [saved_book["title"]]
    agents_md = (ws / "AGENTS.md").read_text(encoding="utf-8")
    assert "atlas_summary.json" in agents_md

    # Verify JS getContextLesson scoping and branch_lesson tab switching
    advisor_js = (STATIC_DIR / "js" / "advisor.js").read_text(encoding="utf-8")
    assert 'switchTab("explore"' in advisor_js

    if shutil.which("node"):
        repo_root = APP_DIR.parents[1]
        nav_uri = (STATIC_DIR / "js" / "nav.js").as_uri()
        state_uri = (STATIC_DIR / "js" / "state.js").as_uri()
        dom_uri = (STATIC_DIR / "js" / "dom.js").as_uri()
        ui_entry_uri = (
            repo_root / "packages" / "toolbox-core" / "toolbox_core" / "ui" / "static" / "ui.js"
        ).as_uri()
        loader_src = (
            "export async function resolve(specifier, context, nextResolve) {"
            f'  if (specifier === "toolbox-ui") return {{ shortCircuit: true, url: {json.dumps(ui_entry_uri)} }};'
            "  return nextResolve(specifier, context);"
            "}"
        )
        loader_url = "data:text/javascript," + loader_src.replace("%", "%25").replace("#", "%23")
        script = f"""
import assert from "node:assert/strict";
import {{ register }} from "node:module";
register({json.dumps(loader_url)});
const fakeDlg = {{ open: false }};
globalThis.document = {{
  getElementById: (id) => (id === "artifact-dialog" ? fakeDlg : null),
  querySelector: () => null,
  querySelectorAll: () => [],
  addEventListener: () => {{}},
  removeEventListener: () => {{}},
}};
globalThis.window = {{
  location: {{ hash: "", pathname: "/", origin: "http://127.0.0.1:8190" }},
  history: {{ pushState() {{}}, replaceState() {{}} }},
  matchMedia: () => ({{ matches: false, addEventListener() {{}}, removeEventListener() {{}} }}),
  addEventListener: () => {{}},
  removeEventListener: () => {{}},
}};
const {{ state }} = await import({json.dumps(state_uri)});
const {{ els }} = await import({json.dumps(dom_uri)});
const {{ getContextLesson }} = await import({json.dumps(nav_uri)});
state.activeLesson = {{ id: "lsn_1", title: "Roman Concrete" }};
state.activeArtifactLesson = {{ id: "lsn_2", title: "Orbit Visual" }};
state.activeTab = "explore";
assert.equal(getContextLesson()?.id, "lsn_1");
state.activeTab = "atlas";
assert.equal(getContextLesson(), null);
state.activeTab = "review";
assert.equal(getContextLesson(), null);
els.artifactDialog.open = true;
assert.equal(getContextLesson()?.id, "lsn_2");
"""
        res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
        assert res.returncode == 0, f"JS getContextLesson test failed:\n{res.stderr}\n{res.stdout}"


def test_learn2_review_tab_retired_and_memory_deep_links_wired(tmp_path: Path) -> None:
    """Learn retires local Review tab and routes due cards & deep-links through Memory."""
    client, _ = authed_client(tmp_path)
    assert client.get("/api/review/queue").status_code == 404
    assert client.get("/api/cards").status_code == 404

    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    sw_extra = (STATIC_DIR / "sw-extra.js").read_text(encoding="utf-8")
    nav_js = (STATIC_DIR / "js" / "nav.js").read_text(encoding="utf-8")
    explore_js = (STATIC_DIR / "js" / "views" / "explore.js").read_text(encoding="utf-8")

    assert 'data-tab="review"' not in html
    assert 'id="panel-review"' not in html
    assert 'id="card-edit-dialog"' not in html
    assert not (STATIC_DIR / "js" / "views" / "review.js").exists()
    assert not (STATIC_DIR / "js" / "modals" / "card_edit.js").exists()
    assert not (STATIC_DIR / "js" / "offline.js").exists()
    assert "/api/review/queue" not in sw_extra
    assert "/api/cards" not in sw_extra
    assert 'params.get("section")' in nav_js
    assert "#tab=review&source=learn" in explore_js


def test_learn3_and_learn4_pruned_routes_schemas_helpers_and_youtube_search_label(tmp_path: Path) -> None:
    """LEARN-3 & LEARN-4: No-op fast_mode cut, legacy DB column inert, dead routes/schemas/helpers pruned."""
    client, settings = authed_client(tmp_path)
    lsn = client.post("/api/lessons", json={"topic": "Entropy", "domain_key": "physics"}).json()["lesson"]

    # Legacy SQLite column fast_mode remains intact & inert (no destructive migration)
    conn = sqlite3.connect(str(settings.db_path))
    cols = {row[1] for row in conn.execute("PRAGMA table_info(user_preferences)").fetchall()}
    conn.close()
    assert "fast_mode" in cols

    # Bootstrap & public-config drop dead models & youtube_enabled & fast_mode
    pub = client.get("/api/public-config").json()
    assert "youtube_enabled" not in pub
    boot = client.get("/api/bootstrap").json()
    assert "models" not in boot
    assert "youtube_enabled" not in boot
    assert "youtube_enabled" not in boot["capabilities"]
    assert "fast_mode" not in boot["preferences"]

    # Pruned routes are gone
    assert client.get("/api/lessons").status_code == 405
    assert client.get("/api/shelf").status_code == 405
    assert client.get(f"/api/lessons/{lsn['id']}/artifacts").status_code == 404
    assert client.post("/api/proposals/apply", json={"action": "add_card", "payload": {}}).status_code == 404

    # scope_type="recent" rejected cleanly
    rec_recent = client.post("/api/recommendations", json={"scope_type": "recent", "scope_key": ""})
    assert rec_recent.status_code == 422

    # Dead Pydantic classes and dead DB helpers are removed
    for dead_schema in (
        "GoogleAuthRequest",
        "AdvisorThreadCreateRequest",
        "AdvisorChatRequest",
        "ProposalApplyRequest",
        "BatchApplyProposalsRequest",
        "DismissProposalsRequest",
        "LessonDeepenRequest",
    ):
        assert not hasattr(learn_schemas, dead_schema), f"{dead_schema} should be pruned"
    assert not hasattr(Database, "get_media_by_id")
    assert not hasattr(Database, "get_latest_recommendations")

    # sw-extra.js no longer lists /api/shelf or /api/lessons
    sw_extra = (STATIC_DIR / "sw-extra.js").read_text(encoding="utf-8")
    assert '"/api/shelf"' not in sw_extra
    assert '"/api/lessons"' not in sw_extra

    # YouTube search fallback label in recommendations.js
    if shutil.which("node"):
        repo_root = APP_DIR.parents[1]
        rec_uri = (STATIC_DIR / "js" / "views" / "recommendations.js").as_uri()
        ui_entry_uri = (
            repo_root / "packages" / "toolbox-core" / "toolbox_core" / "ui" / "static" / "ui.js"
        ).as_uri()
        loader_src = (
            "export async function resolve(specifier, context, nextResolve) {"
            f'  if (specifier === "toolbox-ui") return {{ shortCircuit: true, url: {json.dumps(ui_entry_uri)} }};'
            "  return nextResolve(specifier, context);"
            "}"
        )
        loader_url = "data:text/javascript," + loader_src.replace("%", "%25").replace("#", "%23")
        script = f"""
import assert from "node:assert/strict";
import {{ register }} from "node:module";
register({json.dumps(loader_url)});
globalThis.document = {{ getElementById: () => null, querySelector: () => null, querySelectorAll: () => [], addEventListener: () => {{}}, removeEventListener: () => {{}} }};
globalThis.window = {{ location: {{ hash: "", pathname: "/", origin: "http://127.0.0.1:8190" }}, history: {{ pushState() {{}}, replaceState() {{}} }}, matchMedia: () => ({{ matches: false, addEventListener() {{}}, removeEventListener() {{}} }}), addEventListener: () => {{}}, removeEventListener: () => {{}} }};
const {{ formatRecommendationMetaBits }} = await import({json.dumps(rec_uri)});
assert.deepEqual(
  formatRecommendationMetaBits({{ creator: "Smarthistory", duration: "6:12", verified: true }}, "video"),
  ["Smarthistory", "6:12", "YouTube"],
);
assert.deepEqual(
  formatRecommendationMetaBits({{ creator: "Smarthistory", verified: false }}, "video"),
  ["Smarthistory", "YouTube search"],
);
assert.deepEqual(
  formatRecommendationMetaBits({{ creator: "YouTube search", verified: false }}, "video"),
  ["YouTube search"],
);
"""
        res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
        assert res.returncode == 0, f"JS recommendations meta test failed:\n{res.stderr}\n{res.stdout}"


def test_learn5_and_learn6_direct_atlas_open_saved_cues_and_memory_overlay(tmp_path: Path) -> None:
    """LEARN-5 & LEARN-6: Atlas rows expose visuals directly, #atlas-topic-detail removed, and Memory cues overlay cleanly."""
    client, settings = authed_client(tmp_path)
    user_id = client.get("/api/bootstrap").json()["user"]["id"]
    lsn = client.post("/api/lessons", json={"topic": "Kepler Orbits", "domain_key": "science"}).json()["lesson"]

    # Add an artifact and verify GET /api/atlas surfaces it directly on the lesson row
    art_dir = settings.lesson_dir(user_id, lsn["id"]) / "artifacts" / "kepler-sim"
    art_dir.mkdir(parents=True, exist_ok=True)
    (art_dir / "index.html").write_text("<html><body><h1>Kepler</h1></body></html>", encoding="utf-8")
    (art_dir / "meta.json").write_text(json.dumps({"title": "Kepler Sim", "summary": "Areas law"}), encoding="utf-8")

    # Save a Memory card linked to this lesson & verify overlay on both Atlas and Lesson bundle
    card = client.post(
        "/api/memory/cards",
        json={
            "deck": "Science",
            "front": "What does Kepler's second law state?",
            "back": "Equal areas in equal times.",
            "source_id": lsn["id"],
            "source_ref": {"section_id": lsn["sections"][0]["id"]},
        },
    ).json()["card"]

    atlas = client.get("/api/atlas").json()
    row = next(item for item in atlas["lessons"] if item["id"] == lsn["id"])
    assert row["artifact_count"] == 1
    assert row["artifacts"][0]["slug"] == "kepler-sim"
    assert row["artifact_token"]
    assert row["artifact_origin"] == settings.artifact_origin
    assert row["card_count"] == 1

    bundle = client.get(f"/api/lessons/{lsn['id']}").json()["lesson"]
    assert [c["id"] for c in bundle["cards"]] == [card["id"]]
    assert bundle["cards"][0]["section_id"] == lsn["sections"][0]["id"]

    # Static UI invariants for LEARN-5 & LEARN-6
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    js = read_all_static_js(STATIC_DIR)
    lesson_panels_js = (STATIC_DIR / "js" / "views" / "lesson_panels.js").read_text(encoding="utf-8")

    # LEARN-5: intermediate detail card and synthetic autoAction bounces are gone
    assert "atlas-topic-detail" not in html
    assert "atlas-topic-detail" not in css
    assert "atlasDetailLesson" not in js
    assert "openAtlasTopicDetail" not in js
    assert "autoAction" not in js
    assert "Back to Atlas" in js
    assert "atlas-visual-pill" in js and "atlas-visual-pill" in css

    # LEARN-6: interactive #lesson-cues-badge button, lesson-level Saved Cues disclosure, no blind media[0] attach
    assert '<button\n                    type="button"\n                    id="lesson-cues-badge"' in html
    assert 'id="lesson-saved-cues-panel"' in html
    assert "Open in Memory" in js
    assert "firstMediaId" not in lesson_panels_js
    assert "saved === 0" not in lesson_panels_js


def test_wave4_card_actions_shared_overflow_and_surface_polish() -> None:
    """Wave 4: Canonical .tb-card-actions, .tb-card-drawer, createOverflowButton & openActionMenu in Learn."""
    import re

    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    atlas_js = (STATIC_DIR / "js" / "views" / "atlas.js").read_text(encoding="utf-8")
    explore_js = (STATIC_DIR / "js" / "views" / "explore.js").read_text(encoding="utf-8")
    media_art_js = (STATIC_DIR / "js" / "modals" / "media_artifact.js").read_text(encoding="utf-8")

    # 1. Hand-rolled #artifact-more-popover removed in favor of shared openActionMenu / closeActionMenu
    assert "artifact-more-popover" not in html
    assert "artifact-more-popover" not in css
    assert "artifact-menu-share-btn" not in html
    assert "openActionMenu(" in media_art_js
    assert "closeActionMenu(" in media_art_js

    # 2. Trail cards, Lesson sections, Shelf cards & Atlas topic rows use createCardActions; Trail nodes use createOverflowButton
    assert "createCardActions(" in atlas_js
    assert "createOverflowButton(" in atlas_js
    assert "createCardActions(" in explore_js
    assert "tb-card-drawer trail-recs-panel" in atlas_js
    assert "tb-card-drawer shelf-note-drawer" in atlas_js
    assert "tb-card-drawer focus-expand-drawer" in explore_js
    assert "trail-footer" not in atlas_js and ".trail-footer" not in css
    assert "section-study-bar" not in explore_js and ".section-study-bar" not in css
    assert "focus-expand-box" not in explore_js and ".focus-expand-box" not in css
    assert "shelf-row-actions" not in atlas_js and ".shelf-row-actions" not in css
    assert "shelf-check-btn" not in atlas_js and ".shelf-check-btn" not in css
    assert "General zoom-in" not in explore_js
    assert ".focus-expand-chips" not in css

    # 3. Single-source --tb-card-pad-* / --tb-card-radius, squircle & gap: 0 on card containers; no 3px card fingernail
    for selector in (r"\.lesson-section-card", r"\.trail-card", r"\.shelf-row"):
        pattern = (
            selector
            + r"\s*\{[^}]*--tb-card-pad-t:[^}]*--tb-card-pad-x:[^}]*--tb-card-pad-b:"
            + r"[^}]*--tb-card-radius:[^}]*corner-shape:\s*squircle;[^}]*gap:\s*0;"
        )
        assert re.search(pattern, css, re.DOTALL), f"Missing canonical single-source tokens on {selector}"

    deep_block = re.search(r"\.lesson-section-card\.is-deep\s*\{[^}]*\}", css)
    assert deep_block is not None
    assert "border-left: 3px" not in deep_block.group(0)
    assert "border-inline-start: 2px" not in css
    assert not re.findall(r"[^{]*tb-card-actions[^{]*\{[^}]*margin-block-start\s*:", css)

    # 3b. Only valid toolbox-ui icon names are used across migrated Wave 4 action menus/footers
    valid_icons = {
        "robot", "close", "grid", "sidebar", "plus", "check", "copy", "retry", "trash", "edit",
        "upload", "download", "pin", "bookmark", "chevron-down", "chevron-right", "arrow-left",
        "arrow-right", "external", "info", "alert", "keyboard", "logout", "more", "search",
        "filter", "undo", "settings", "bell", "share", "flask", "memory", "pause", "play",
        "archive", "ban",
    }
    for src in (atlas_js, explore_js, media_art_js):
        for icon_name in re.findall(r'\bicon:\s*"([^"]+)"', src):
            assert icon_name in valid_icons, f"Invalid toolbox-ui icon name: {icon_name!r}"

    # 4. Mobile strips outer .atlas-topics-table border so standalone topic cards have zero double-nested borders
    assert re.search(
        r"@container\s+main-pane\s*\(max-width:\s*640px\)\s*\{[\s\S]*\.atlas-topics-table\s*\{[^}]*border:\s*0;",
        css,
    )

    # 5. Runtime DOM verification of zero unnecessary overflow & drawer placement in Node
    if shutil.which("node"):
        repo_root = APP_DIR.parents[1]
        atlas_uri = (STATIC_DIR / "js" / "views" / "atlas.js").as_uri()
        explore_uri = (STATIC_DIR / "js" / "views" / "explore.js").as_uri()
        state_uri = (STATIC_DIR / "js" / "state.js").as_uri()
        dom_uri = (STATIC_DIR / "js" / "dom.js").as_uri()
        ui_entry_uri = (
            repo_root / "packages" / "toolbox-core" / "toolbox_core" / "ui" / "static" / "ui.js"
        ).as_uri()
        loader_src = (
            "export async function resolve(specifier, context, nextResolve) {"
            f'  if (specifier === "toolbox-ui") return {{ shortCircuit: true, url: {json.dumps(ui_entry_uri)} }};'
            "  return nextResolve(specifier, context);"
            "}"
        )
        loader_url = "data:text/javascript," + loader_src.replace("%", "%25").replace("#", "%23")
        script = f"""
import assert from "node:assert/strict";
import {{ register }} from "node:module";
register({json.dumps(loader_url)});

function makeEl(tagName) {{
  const attrs = new Map();
  const listeners = new Map();
  const childNodes = [];
  let cls = "";
  let textVal = "";
  const el = {{
    nodeType: 1,
    tagName: String(tagName).toUpperCase(),
    childNodes,
    dataset: {{}},
    style: {{ setProperty() {{}} }},
    hidden: false,
    disabled: false,
    value: "",
    get children() {{ return childNodes.filter((c) => c && c.nodeType === 1); }},
    get className() {{ return cls; }},
    set className(v) {{ cls = String(v || ""); }},
    get textContent() {{
      if (!childNodes.length) return textVal;
      return childNodes.map((c) => (typeof c === "string" ? c : c.textContent || "")).join("");
    }},
    set textContent(v) {{
      childNodes.length = 0;
      textVal = String(v ?? "");
    }},
    classList: {{
      add(...names) {{
        const s = new Set(cls.split(/\\s+/).filter(Boolean));
        for (const n of names) if (n) s.add(n);
        cls = Array.from(s).join(" ");
      }},
      remove(...names) {{
        const s = new Set(cls.split(/\\s+/).filter(Boolean));
        for (const n of names) s.delete(n);
        cls = Array.from(s).join(" ");
      }},
      toggle(name, force) {{
        const s = new Set(cls.split(/\\s+/).filter(Boolean));
        const next = force === undefined ? !s.has(name) : Boolean(force);
        if (next) s.add(name);
        else s.delete(name);
        cls = Array.from(s).join(" ");
        return next;
      }},
      contains(name) {{ return cls.split(/\\s+/).includes(name); }},
    }},
    setAttribute(k, v) {{ attrs.set(k, String(v)); }},
    setAttributeNS(_ns, k, v) {{ attrs.set(k, String(v)); }},
    getAttribute(k) {{ return attrs.has(k) ? attrs.get(k) : null; }},
    removeAttribute(k) {{ attrs.delete(k); }},
    hasAttribute(k) {{ return attrs.has(k); }},
    append(...nodes) {{
      for (const n of nodes) {{
        if (n === null || n === undefined) continue;
        if (typeof n === "string") childNodes.push({{ nodeType: 3, textContent: n }});
        else {{ n.parentNode = el; childNodes.push(n); }}
      }}
    }},
    replaceChildren(...nodes) {{
      childNodes.length = 0;
      textVal = "";
      el.append(...nodes);
    }},
    addEventListener(type, fn) {{
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    }},
    removeEventListener() {{}},
    click() {{
      for (const fn of listeners.get("click") || []) fn({{ stopPropagation() {{}}, preventDefault() {{}}, detail: 1 }});
    }},
    dispatchSubmit() {{
      for (const fn of listeners.get("submit") || []) fn({{ stopPropagation() {{}}, preventDefault() {{}} }});
    }},
    querySelector(sel) {{ return el.querySelectorAll(sel)[0] || null; }},
    querySelectorAll(sel) {{
      const out = [];
      const clsMatch = sel.startsWith(".") ? sel.slice(1) : null;
      const walk = (node) => {{
        for (const c of node.children || []) {{
          if ((clsMatch && c.classList.contains(clsMatch)) || (!clsMatch && c.tagName === sel.toUpperCase())) {{
            out.push(c);
          }}
          walk(c);
        }}
      }};
      walk(el);
      return out;
    }},
    scrollTo() {{}},
    focus() {{}},
  }};
  return el;
}}

const byId = new Map();
for (const id of [
  "workspace-main", "panel-atlas", "atlas-search-input", "atlas-topics-list", "shelf-list",
  "atlas-summary-sub", "atlas-shelf-toggle-btn", "atlas-panel-heading", "shelf-add-toggle-btn",
  "shelf-status-filters", "atlas-layout-trails", "atlas-layout-recent", "atlas-status-filters",
  "atlas-domain-filters", "atlas-domain-rec-bar", "atlas-domain-rec-label", "atlas-domain-rec-btn",
  "atlas-domain-rec-panel", "atlas-filter-drawer", "atlas-filter-toggle-btn", "atlas-filter-badge",
  "explore-home", "lesson-loading", "lesson-reader", "back-to-explore-btn", "lesson-breadcrumbs",
  "lesson-domain-badge", "lesson-cues-badge", "lesson-depth-badge", "lesson-status-badge",
  "lesson-shared-badge", "lesson-title", "lesson-subtitle", "lesson-shared-note", "lesson-hook",
  "lesson-media-strip", "lesson-sections", "lesson-saved-cues-panel", "lesson-artifacts-box",
  "lesson-artifacts-list", "lesson-synthesis", "lesson-connections-wrap", "lesson-connections-body",
  "lesson-takeaways-wrap", "lesson-takeaways-list", "lesson-threads-section", "lesson-threads-list",
  "lesson-quiz-panel", "lesson-cards-panel", "lesson-recs-panel", "topbar-share-btn",
  "gen-cards-btn", "finish-lesson-btn", "start-quiz-btn", "lesson-recs-btn",
]) {{
  byId.set(id, makeEl("div"));
}}
byId.get("back-to-explore-btn").append(makeEl("span"));

globalThis.document = {{
  getElementById: (id) => byId.get(id) || null,
  createElement: (tag) => makeEl(tag),
  createElementNS: (_ns, tag) => makeEl(tag),
  createTextNode: (t) => ({{ nodeType: 3, textContent: String(t) }}),
  createDocumentFragment: () => makeEl("fragment"),
  createTreeWalker: () => ({{ nextNode: () => null }}),
  querySelector: () => null,
  querySelectorAll: () => [],
  body: makeEl("body"),
  documentElement: makeEl("html"),
  addEventListener: () => {{}},
  removeEventListener: () => {{}},
}};
globalThis.window = {{
  location: {{ hash: "", pathname: "/", origin: "http://127.0.0.1:8190" }},
  history: {{ pushState() {{}}, replaceState() {{}} }},
  matchMedia: () => ({{ matches: false, addEventListener() {{}}, removeEventListener() {{}} }}),
  addEventListener: () => {{}},
  removeEventListener: () => {{}},
}};
globalThis.requestAnimationFrame = () => 0;
globalThis.CSS = {{ supports: () => false, escape: (s) => String(s) }};

const {{ state }} = await import({json.dumps(state_uri)});
await import({json.dumps(dom_uri)});
const {{ renderAtlasTopicsList, renderShelfList }} = await import({json.dumps(atlas_uri)});
const {{ renderActiveLesson }} = await import({json.dumps(explore_uri)});

// A. Atlas Trail card + Trail node overflow + Standalone topic card
state.atlasLayout = "trails";
state.atlas = {{
  stats: {{ total_lessons: 3, total_cards: 0, shelf_saved: 1, shelf_done: 0 }},
  domains: [{{ domain_key: "art", domain_name: "Art", lesson_count: 3 }}],
  lessons: [
    {{
      id: "lsn_r", root_lesson_id: "lsn_r", parent_lesson_id: null, depth_level: 0,
      title: "Mannerism", domain_key: "art", domain_name: "Art", status: "completed",
      created_at: "2026-01-01", last_opened_at: "2026-01-03", artifacts: [],
    }},
    {{
      id: "lsn_c", root_lesson_id: "lsn_r", parent_lesson_id: "lsn_r", depth_level: 1,
      title: "El Greco", domain_key: "art", domain_name: "Art", status: "reading",
      created_at: "2026-01-02", last_opened_at: "2026-01-04",
      artifacts: [{{ slug: "light-sim", title: "Light Sim" }}],
    }},
    {{
      id: "lsn_s", root_lesson_id: "lsn_s", parent_lesson_id: null, depth_level: 0,
      title: "Entropy", domain_key: "art", domain_name: "Art", status: "reading",
      created_at: "2026-01-01", last_opened_at: "2026-01-02",
      artifacts: [{{ slug: "heat-sim", title: "Heat Sim" }}],
    }},
  ],
  shelf: [
    {{ id: "sh_1", kind: "book", title: "Ways of Seeing", creator: "John Berger", status: "saved", note: "Sharp framing." }},
    {{
      id: "sh_2", kind: "video", title: "El Greco Light", creator: "Smarthistory",
      status: "done", lesson_id: "lsn_r", lesson_title: "Mannerism",
    }},
  ],
}};

renderAtlasTopicsList();
const atlasHost = byId.get("atlas-topics-list");
const trailCard = atlasHost.querySelector(".trail-card");
assert.ok(trailCard, "Expected .trail-card");
const trailKids = trailCard.children;
const trailFooterIdx = trailKids.findIndex((c) => c.classList.contains("tb-card-actions"));
assert.ok(trailFooterIdx >= 0, "Trail card must have .tb-card-actions");
const trailFooter = trailKids[trailFooterIdx];
assert.equal(trailFooter.querySelectorAll(".tb-card-act").length, 2, "Trail card has 2 primary actions");
assert.equal(trailFooter.querySelectorAll(".tb-card-act-more").length, 0, "No overflow for <= 3 actions");
assert.ok(
  trailKids[trailFooterIdx + 1]?.classList.contains("tb-card-drawer"),
  "Trail recs drawer must sit directly below .tb-card-actions",
);

const trailNodes = trailCard.querySelectorAll(".trail-node-row");
assert.equal(trailNodes.length, 2);
assert.ok(trailNodes[1].querySelector(".trail-node-body")?.querySelector(".atlas-visual-pill"), "Visual pill in trail node body");
assert.equal(trailNodes[1].querySelectorAll(".tb-row-more-btn").length, 1, "Trail node uses createOverflowButton");

const singleRow = atlasHost.querySelector(".atlas-topic-row");
assert.ok(singleRow, "Expected standalone .atlas-topic-row");
assert.ok(singleRow.querySelector(".atlas-row-main")?.querySelector(".atlas-visual-pill"), "Visual pill in topic body");
const topicFooter = singleRow.querySelector(".tb-card-actions");
assert.ok(topicFooter, "Topic row has .tb-card-actions");
assert.equal(topicFooter.querySelectorAll(".tb-card-act").length, 2, "Topic row has Share + Delete");
assert.equal(topicFooter.querySelectorAll(".tb-card-act-more").length, 0, "No overflow for 2 actions");

// B. Shelf cards: no giant checkbox, 3-action footer (Read/Watched + Add/Edit note + icon-only danger trash), inline drawer
state.shelfEditingNoteId = "sh_1";
renderShelfList();
const shelfCards = byId.get("shelf-list").querySelectorAll(".shelf-row");
assert.equal(shelfCards.length, 2, "Expected 2 .shelf-row cards");
const shelfCard = shelfCards[0];
assert.equal(shelfCard.querySelectorAll(".shelf-check-btn").length, 0, "Shelf checkbox removed");
const shelfKids = shelfCard.children;
const shelfFooterIdx = shelfKids.findIndex((c) => c.classList.contains("tb-card-actions"));
assert.ok(shelfFooterIdx >= 0, "Shelf card has .tb-card-actions");
const bookActs = shelfKids[shelfFooterIdx].querySelectorAll(".tb-card-act");
assert.equal(bookActs.length, 3, "Shelf card has Read, Edit note, and icon-only Trash");
assert.equal(bookActs[0].textContent.trim(), "Read");
assert.equal(bookActs[0].getAttribute("aria-pressed"), "false");
assert.equal(bookActs[1].textContent.trim(), "Edit note");
assert.ok(bookActs[2].classList.contains("is-icon-only"), "Trash button is icon-only");
assert.ok(bookActs[2].classList.contains("is-danger"), "Trash button is danger variant");
assert.equal(bookActs[2].querySelectorAll("span").length, 0, "Icon-only trash button has no empty span");
assert.equal(shelfKids[shelfFooterIdx].querySelectorAll(".tb-card-act-more").length, 0);
const shelfDrawer = shelfKids[shelfFooterIdx + 1];
assert.ok(shelfDrawer?.classList.contains("tb-card-drawer"), "Shelf note drawer directly below .tb-card-actions");
const shelfTa = shelfDrawer.querySelector("textarea");
assert.equal(shelfTa?.getAttribute("autocomplete"), "off");
assert.equal(shelfTa?.getAttribute("data-1p-ignore"), "true");

const videoCard = shelfCards[1];
const videoActs = videoCard.querySelector(".tb-card-actions").querySelectorAll(".tb-card-act");
assert.equal(videoActs.length, 3, "Video shelf card has Watched, Add note, and icon-only Trash");
assert.equal(videoActs[0].textContent.trim(), "Watched");
assert.equal(videoActs[0].getAttribute("aria-pressed"), "true");
assert.ok(videoActs[0].classList.contains("is-active"));
assert.equal(videoActs[1].textContent.trim(), "Add note");
assert.ok(videoCard.querySelector(".shelf-source-link"), "Compact inline source link rendered");

// C. Lesson section card + .tb-card-actions (3 actions, zero overflow) + .tb-card-drawer toggle
state.memoryEnabled = true;
state.activeLesson = {{
  id: "lsn_1",
  title: "Mannerism",
  domain_name: "Art",
  hook: "Style as artifice.",
  status: "reading",
  sections: [
    {{ id: "sec_1", heading: "Elongation", body_md: "Proportional tension.", expansions: [], threads: [] }},
  ],
  media: [],
  cards: [],
  artifacts: [],
  threads: [],
}};
renderActiveLesson();
const secCard = byId.get("lesson-sections").querySelector(".lesson-section-card");
assert.ok(secCard, "Expected .lesson-section-card");
const secKids = secCard.children;
assert.ok(secKids[0].classList.contains("lesson-section-body"));
assert.ok(secKids[1].classList.contains("tb-card-actions"));
assert.equal(secKids[1].querySelectorAll(".tb-card-act").length, 3, "Expand, Remember, Share");
assert.equal(secKids[1].querySelectorAll(".tb-card-act-more").length, 0, "No overflow for 3 actions");
assert.ok(secKids[2].classList.contains("tb-card-drawer"), "Expand drawer directly below .tb-card-actions");
assert.equal(secKids[2].hidden, true);
assert.equal(secKids[2].querySelectorAll(".tb-chip").length, 0, "General zoom-in chip removed");
const expandBtn = secKids[1].querySelector(".section-expand-btn");
expandBtn.click();
assert.equal(secKids[2].hidden, false, "Clicking Expand reveals .tb-card-drawer");
assert.equal(expandBtn.getAttribute("aria-expanded"), "true");
const focusInput = secKids[2].querySelector("input");
assert.equal(focusInput?.getAttribute("autocomplete"), "off");
assert.equal(focusInput?.getAttribute("data-1p-ignore"), "true");
assert.ok(
  focusInput?.placeholder && focusInput.placeholder.length <= 45,
  "Expand placeholder should be concise (<= 45 chars)",
);

// Submitting empty input triggers general zoom-in POST with {{ focus: "" }}
let expandReq = null;
globalThis.fetch = async (url, init) => {{
  expandReq = {{ url: String(url), method: init?.method || "GET", body: JSON.parse(init?.body || "{{}}") }};
  return {{
    ok: true,
    status: 200,
    headers: {{ get: () => "application/json" }},
    text: async () => JSON.stringify({{
      expansion: {{ id: "exp_1", prompt_focus: "", title: "Zoom-in", body_md: "Deeper view.", threads: [] }},
      reused: false,
    }}),
    json: async () => ({{
      expansion: {{ id: "exp_1", prompt_focus: "", title: "Zoom-in", body_md: "Deeper view.", threads: [] }},
      reused: false,
    }}),
  }};
}};
const focusForm = secKids[2].querySelector("form");
focusForm.dispatchSubmit();
await new Promise((r) => setTimeout(r, 20));
assert.equal(expandReq?.url, "/api/lessons/lsn_1/sections/sec_1/expand");
assert.equal(expandReq?.method, "POST");
assert.deepEqual(expandReq?.body, {{ focus: "" }});
assert.equal(secKids[2].hidden, true, "Drawer closes after general zoom-in completes");
assert.equal(state.activeLesson.sections[0].expansions.length, 1);

// Toggling Read button in Shelf footer PATCHes /api/shelf/:id with status "done"
let shelfPatchReq = null;
globalThis.fetch = async (url, init) => {{
  shelfPatchReq = {{ url: String(url), method: init?.method || "GET", body: JSON.parse(init?.body || "{{}}") }};
  return {{
    ok: true,
    status: 200,
    headers: {{ get: () => "application/json" }},
    text: async () => JSON.stringify({{ item: {{ id: "sh_1", status: "done" }} }}),
    json: async () => ({{ item: {{ id: "sh_1", status: "done" }} }}),
  }};
}};
bookActs[0].click();
await new Promise((r) => setTimeout(r, 20));
assert.equal(shelfPatchReq?.url, "/api/shelf/sh_1");
assert.equal(shelfPatchReq?.method, "PATCH");
assert.deepEqual(shelfPatchReq?.body, {{ status: "done" }});
const updatedBookAct = byId.get("shelf-list").querySelectorAll(".shelf-row")[0].querySelector(".shelf-done-btn");
assert.equal(updatedBookAct?.getAttribute("aria-pressed"), "true");
"""
        res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
        assert res.returncode == 0, f"Wave 4 Learn DOM test failed:\n{res.stderr}\n{res.stdout}"
