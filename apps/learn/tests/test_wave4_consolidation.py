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


def test_learn2_review_domain_filter_preserves_global_counts_and_filters_reviewed_today(tmp_path: Path) -> None:
    """LEARN-2: /api/review/queue returns global_due_count + domain-filtered reviewed_today; Deck(N) matches domain."""
    client, _ = authed_client(tmp_path)

    p1 = client.post(
        "/api/cards",
        json={"front": "Physics Q1", "back": "Physics A1", "domain_key": "physics", "domain_name": "Physics"},
    ).json()["card"]
    client.post(
        "/api/cards",
        json={"front": "Physics Q2", "back": "Physics A2", "domain_key": "physics", "domain_name": "Physics"},
    )
    client.post(
        "/api/cards",
        json={"front": "Art Q1", "back": "Art A1", "domain_key": "art", "domain_name": "Art"},
    )

    # Review 1 physics card today -> physics has 1 due & 1 reviewed_today; art has 1 due & 0 reviewed_today
    assert client.post("/api/review/grade", json={"card_id": p1["id"], "grade": 3}).status_code == 200

    all_q = client.get("/api/review/queue").json()
    assert all_q["due_count"] == 2
    assert all_q["global_due_count"] == 2
    assert all_q["total_cards"] == 3
    assert all_q["global_total_cards"] == 3
    assert all_q["reviewed_today"] == 1

    art_q = client.get("/api/review/queue?domain_key=art").json()
    assert art_q["due_count"] == 1
    assert art_q["total_cards"] == 1
    assert art_q["global_due_count"] == 2
    assert art_q["global_total_cards"] == 3
    assert art_q["reviewed_today"] == 0

    phys_q = client.get("/api/review/queue?domain_key=physics").json()
    assert phys_q["due_count"] == 1
    assert phys_q["total_cards"] == 2
    assert phys_q["global_due_count"] == 2
    assert phys_q["global_total_cards"] == 3
    assert phys_q["reviewed_today"] == 1

    empty_dom_q = client.get("/api/review/queue?domain_key=history").json()
    assert empty_dom_q["due_count"] == 0
    assert empty_dom_q["total_cards"] == 0
    assert empty_dom_q["global_due_count"] == 2
    assert empty_dom_q["global_total_cards"] == 3
    assert empty_dom_q["reviewed_today"] == 0

    # Verify JS Deck(N) calculation uses domain-filtered card set
    if shutil.which("node"):
        repo_root = APP_DIR.parents[1]
        review_uri = (STATIC_DIR / "js" / "views" / "review.js").as_uri()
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
const {{ getDomainFilteredCards }} = await import({json.dumps(review_uri)});
const allCards = [
  {{ id: "1", domain_key: "physics", suspended: false }},
  {{ id: "2", domain_key: "physics", suspended: true }},
  {{ id: "3", domain_key: "art", suspended: false }},
];
assert.equal(getDomainFilteredCards(allCards, "").length, 3);
assert.equal(getDomainFilteredCards(allCards, "physics").length, 2);
assert.equal(getDomainFilteredCards(allCards, "art").length, 1);
"""
        res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
        assert res.returncode == 0, f"JS review filter test failed:\n{res.stderr}\n{res.stdout}"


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


def test_learn5_and_learn6_direct_atlas_open_saved_cues_and_clear_visual(tmp_path: Path) -> None:
    """LEARN-5 & LEARN-6: Atlas rows expose visuals directly, #atlas-topic-detail removed, and card clear_visual works."""
    client, settings = authed_client(tmp_path)
    user_id = client.get("/api/bootstrap").json()["user"]["id"]
    lsn = client.post("/api/lessons", json={"topic": "Kepler Orbits", "domain_key": "science"}).json()["lesson"]

    # Add an artifact and verify GET /api/atlas surfaces it directly on the lesson row
    art_dir = settings.lesson_dir(user_id, lsn["id"]) / "artifacts" / "kepler-sim"
    art_dir.mkdir(parents=True, exist_ok=True)
    (art_dir / "index.html").write_text("<html><body><h1>Kepler</h1></body></html>", encoding="utf-8")
    (art_dir / "meta.json").write_text(json.dumps({"title": "Kepler Sim", "summary": "Areas law"}), encoding="utf-8")

    atlas = client.get("/api/atlas").json()
    row = next(item for item in atlas["lessons"] if item["id"] == lsn["id"])
    assert row["artifact_count"] == 1
    assert row["artifacts"][0]["slug"] == "kepler-sim"
    assert row["artifact_token"]
    assert row["artifact_origin"] == settings.artifact_origin

    # LEARN-6: PATCH /api/cards/{id} with clear_visual=True clears both media_id and svg_markup
    media_dir = settings.lesson_dir(user_id, lsn["id"]) / "media"
    (media_dir / "diag.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    db = Database(settings.db_path)
    med = db.add_lesson_media(
        user_id,
        lsn["id"],
        source="gemini_image",
        title="Orbit Diagram",
        filename="diag.png",
        mime_type="image/png",
    )
    card = client.post(
        "/api/cards",
        json={
            "front": "What does Kepler's second law state?",
            "back": "Equal areas in equal times.",
            "lesson_id": lsn["id"],
            "media_id": med["id"],
            "svg_markup": '<svg viewBox="0 0 100 50"><circle cx="50" cy="25" r="20"/></svg>',
        },
    ).json()["card"]
    assert card["media_id"] == med["id"]
    assert card["media_url"]
    assert "<circle" in card["svg_markup"]

    # Normal text edit preserves attached visual
    edited_keep = client.patch(
        f"/api/cards/{card['id']}",
        json={"front": "State Kepler's 2nd law."},
    ).json()["card"]
    assert edited_keep["media_id"] == med["id"]
    assert "<circle" in edited_keep["svg_markup"]

    # clear_visual=True removes both media_id and svg_markup cleanly
    edited_clear = client.patch(
        f"/api/cards/{card['id']}",
        json={"front": "State Kepler's 2nd law.", "clear_visual": True},
    ).json()["card"]
    assert edited_clear["media_id"] == ""
    assert edited_clear["media_url"] == ""
    assert edited_clear["svg_markup"] == ""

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

    # LEARN-6: interactive #lesson-cues-badge button, lesson-level Saved Cues disclosure, no blind media[0] attach, remove visual UI
    assert '<button\n                    type="button"\n                    id="lesson-cues-badge"' in html
    assert 'id="lesson-saved-cues-panel"' in html
    assert 'id="card-remove-visual-btn"' in html
    assert "firstMediaId" not in lesson_panels_js
    assert "saved === 0" not in lesson_panels_js
    assert "clear_visual" in js
