"""Core Learn workflow tests: SVG sanitization, FSRS, lessons, quizzes, cards, recs, and Atlas."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from conftest import authed_client

from app.fsrs import preview_intervals, schedule_review
from app.learn_ai import sanitize_svg


def test_svg_sanitizer_strips_scripts_and_external_urls() -> None:
    dirty = (
        '<svg viewBox="0 0 200 100" onload="alert(1)">'
        "<script>alert(1)</script>"
        "<foreignObject><div>nope</div></foreignObject>"
        '<rect x="10" y="10" width="80" height="40" fill="var(--accent)" onclick="evil()"/>'
        '<path d="M0 0 L10 10" stroke="url(https://evil.example/x)"/>'
        "</svg>"
    )
    cleaned = sanitize_svg(dirty)
    assert "<svg" in cleaned
    assert "<rect" in cleaned
    assert "<script" not in cleaned
    assert "foreignObject" not in cleaned
    assert "onload" not in cleaned
    assert "onclick" not in cleaned
    assert "evil.example" not in cleaned


def test_learn_svg_sanitizer_camelcase_doctype_and_fragment_urls() -> None:
    # Reject <!DOCTYPE and <!ENTITY before XML parsing
    assert sanitize_svg('<!DOCTYPE svg [<!ENTITY x "boom">]><svg><text>&x;</text></svg>') == ""
    assert sanitize_svg('<!ENTITY x "boom"><svg><rect x="0" y="0" width="10" height="10"/></svg>') == ""

    # Preserve camelCase tags + local url(#id), strip protocol-relative and external url(...)
    rich_svg = (
        '<svg viewBox="0 0 300 120">'
        "<defs>"
        '<linearGradient id="g1"><stop offset="0%" stop-color="#111"/><stop offset="100%" stop-color="#999"/></linearGradient>'
        '<radialGradient id="g2"><stop offset="0%" stop-color="#222"/></radialGradient>'
        '<clipPath id="c1"><rect x="0" y="0" width="100" height="50"/></clipPath>'
        "</defs>"
        '<rect x="5" y="5" width="90" height="40" fill="url(#g1)" clip-path="url(#c1)"/>'
        '<circle cx="20" cy="20" r="10" fill="url(//evil.example/leak.svg#x)"/>'
        '<text x="10" y="20"><textPath>Curved</textPath></text>'
        "</svg>"
    )
    cleaned = sanitize_svg(rich_svg)
    assert "<linearGradient" in cleaned and "</linearGradient>" in cleaned
    assert "<radialGradient" in cleaned and "</radialGradient>" in cleaned
    assert "<clipPath" in cleaned and "</clipPath>" in cleaned
    assert "<textPath>" in cleaned and "</textPath>" in cleaned
    assert 'fill="url(#g1)"' in cleaned
    assert 'clip-path="url(#c1)"' in cleaned
    assert "evil.example" not in cleaned


def test_fsrs_scheduler_progresses_intervals_and_handles_lapses() -> None:
    first_good = schedule_review(None, 3)
    assert first_good["state"] == "review"
    assert first_good["reps"] == 1
    assert first_good["interval_days"] >= 1.0

    second_easy = schedule_review(first_good, 4)
    assert second_easy["interval_days"] >= first_good["interval_days"]
    assert second_easy["reps"] == 2

    forgot = schedule_review(second_easy, 1)
    assert forgot["state"] == "relearning"
    assert forgot["lapses"] == 1
    assert forgot["interval_days"] < 1.0

    previews = preview_intervals(first_good)
    assert set(previews.keys()) == {"1", "2", "3", "4"}


def test_end_to_end_discovery_rabbit_holes_quiz_cards_and_atlas(tmp_path: Path) -> None:
    client, _ = authed_client(tmp_path)

    # 1. Domains & preferences
    doms = client.get("/api/domains?count=6").json()
    assert len(doms["featured"]) == 6
    assert len(doms["all"]) >= 16

    pref = client.patch("/api/preferences", json={"fast_mode": True, "pinned_domains": ["art"]}).json()
    assert pref["preferences"]["fast_mode"] is True
    assert pref["preferences"]["pinned_domains"] == ["art"]

    # 2. Deal topics in Art
    deal = client.post("/api/domains/art/deal", json={"count": 4}).json()
    assert deal["domain"]["key"] == "art"
    assert len(deal["topics"]) >= 3

    # 3. Create root lesson
    root_res = client.post(
        "/api/lessons",
        json={"topic": "Mannerism", "domain_key": "art", "domain_name": "Art & Visual Culture"},
    )
    assert root_res.status_code == 200
    root_lsn = root_res.json()["lesson"]
    assert root_lsn["title"] == "Mannerism"
    assert len(root_lsn["sections"]) >= 2
    assert root_lsn["artifact_token"]

    first_sec = root_lsn["sections"][0]

    # 4. Single-level inline "Expand on this" expansion
    exp_res = client.post(
        f"/api/lessons/{root_lsn['id']}/sections/{first_sec['id']}/expand",
        json={"focus": "Why elongate necks?"},
    )
    assert exp_res.status_code == 200
    assert exp_res.json()["reused"] is False
    assert exp_res.json()["expansion"]["section_id"] == first_sec["id"]

    # Second expand on the same section reuses the single existing expansion
    exp_repeat = client.post(
        f"/api/lessons/{root_lsn['id']}/sections/{first_sec['id']}/expand",
        json={},
    )
    assert exp_repeat.status_code == 200
    assert exp_repeat.json()["reused"] is True
    assert exp_repeat.json()["expansion"]["id"] == exp_res.json()["expansion"]["id"]

    # 5. "+ More in depth" deepening
    deep_res = client.post(f"/api/lessons/{root_lsn['id']}/deepen", json={})
    assert deep_res.status_code == 200
    deep_lsn = deep_res.json()["lesson"]
    assert deep_lsn["depth_mode"] == "deep"
    assert len(deep_lsn["sections"]) > len(root_lsn["sections"])

    # 6. Gear 2 child lesson with breadcrumbs + deduplicating repeat opens
    child_res = client.post(
        "/api/lessons",
        json={
            "topic": "El Greco",
            "domain_key": "art",
            "parent_lesson_id": root_lsn["id"],
            "parent_section_id": first_sec["id"],
        },
    )
    assert child_res.status_code == 200
    assert child_res.json()["reused"] is False
    child_lsn = child_res.json()["lesson"]
    assert child_lsn["parent_lesson_id"] == root_lsn["id"]
    assert child_lsn["depth_level"] == 1
    assert [b["id"] for b in child_lsn["breadcrumbs"]] == [root_lsn["id"]]

    # Clicking the same topic again reuses the existing lesson instead of creating a duplicate
    repeat_res = client.post(
        "/api/lessons",
        json={
            "topic": "el greco",
            "domain_key": "art",
            "parent_lesson_id": root_lsn["id"],
        },
    )
    assert repeat_res.status_code == 200
    assert repeat_res.json()["reused"] is True
    assert repeat_res.json()["lesson"]["id"] == child_lsn["id"]

    # Batch card generation at end of lesson
    gen_cards = client.post(f"/api/lessons/{root_lsn['id']}/cards/generate")
    assert gen_cards.status_code == 200
    assert len(gen_cards.json()["cards"]) >= 2

    # 7. Quick quiz generation & submission (with skipped optional short answer)
    quiz_res = client.post(f"/api/lessons/{root_lsn['id']}/quiz")
    assert quiz_res.status_code == 200
    quiz = quiz_res.json()["quiz"]
    assert len(quiz["questions"]) >= 2
    mc_q = next(q for q in quiz["questions"] if q["type"] == "mc")
    short_q = next(q for q in quiz["questions"] if q["type"] == "short")
    submit_res = client.post(
        f"/api/quizzes/{quiz['id']}/submit",
        json={"answers": {mc_q["id"]: mc_q["correct_index"], short_q["id"]: ""}},
    )
    assert submit_res.status_code == 200
    graded = submit_res.json()["quiz"]
    assert graded["status"] == "completed"
    assert graded["score"] == 1
    assert graded["answers"][short_q["id"]]["verdict"] == "skipped"

    # 8. Card draft, save, due queue, and idempotent offline review sync
    draft_res = client.post(
        "/api/cards/draft",
        json={
            "lesson_id": root_lsn["id"],
            "source_heading": first_sec["heading"],
            "source_text": first_sec["body_md"],
        },
    )
    assert draft_res.status_code == 200
    draft = draft_res.json()["draft"]
    assert draft["front"] and draft["back"]

    card_res = client.post(
        "/api/cards",
        json={
            "front": draft["front"],
            "back": draft["back"],
            "hint": draft["hint"],
            "lesson_id": root_lsn["id"],
            "section_id": first_sec["id"],
        },
    )
    assert card_res.status_code == 200
    card = card_res.json()["card"]
    assert card["lesson_title"] == "Mannerism"

    q_before = client.get("/api/review/queue").json()
    assert q_before["due_count"] == 1

    grade1 = client.post(
        "/api/review/grade",
        json={"card_id": card["id"], "grade": 3, "elapsed_ms": 1800, "client_review_id": "offline-sync-1"},
    ).json()
    assert grade1["duplicate"] is False
    assert grade1["card"]["reps"] == 1

    # Duplicate offline replay must be idempotent
    grade_dup = client.post(
        "/api/review/grade",
        json={"card_id": card["id"], "grade": 3, "elapsed_ms": 1800, "client_review_id": "offline-sync-1"},
    ).json()
    assert grade_dup["duplicate"] is True
    assert grade_dup["card"]["reps"] == 1

    # 9. Recommendations & Reading/Watch Shelf
    recs_res = client.post(
        "/api/recommendations",
        json={"scope_type": "lesson", "scope_key": root_lsn["id"]},
    )
    assert recs_res.status_code == 200
    batch = recs_res.json()["recommendations"]
    assert len(batch["books"]) >= 1
    assert len(batch["videos"]) >= 1
    # Zero-key fallback must never invent fake watch?v= links
    assert all("watch?v=" not in v["url"] for v in batch["videos"])

    book0 = batch["books"][0]
    shelf_add = client.post(
        "/api/shelf",
        json={
            "kind": "book",
            "title": book0["title"],
            "creator": book0["creator"],
            "why": book0["why"],
            "url": book0["url"],
            "lesson_id": root_lsn["id"],
        },
    )
    assert shelf_add.status_code == 200
    shelf_item = shelf_add.json()["item"]
    assert shelf_item["status"] == "saved"

    shelf_done = client.patch(f"/api/shelf/{shelf_item['id']}", json={"status": "done"}).json()
    assert shelf_done["item"]["status"] == "done"

    # 10. Atlas summary & JSON export
    atlas = client.get("/api/atlas").json()
    assert atlas["stats"]["total_lessons"] == 2
    assert atlas["stats"]["total_cards"] == 1
    assert atlas["stats"]["shelf_done"] == 1

    export = client.get("/api/export").json()
    assert export["app"] == "learn"
    assert len(export["lessons"]) == 2
    assert len(export["cards"]) == 1


def test_recommendations_verified_books_and_youtube_mocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _ = authed_client(tmp_path, youtube_api_key="fake-yt-key")
    lsn = client.post("/api/lessons", json={"topic": "Mannerism", "domain_key": "art"}).json()["lesson"]

    import app.recommendations as rec_mod

    def fake_gemini(settings: Any, *, response_schema: dict[str, Any], **kwargs: Any):
        if "books" in response_schema.get("properties", {}):
            return (
                {
                    "books": [
                        {
                            "title": "Mannerism",
                            "author": "John Shearman",
                            "angle": "Definitive classic",
                            "why": "The foundational scholarly account of style and artifice.",
                        }
                    ],
                    "youtube_queries": ["Mannerism Smarthistory"],
                    "youtube_fallback_picks": [],
                },
                {"input_tokens": 100, "output_tokens": 80, "total_tokens": 180},
                "gemini-4-neon",
            )
        return (
            {"picks": [{"video_id": "abc123XYZ99", "why": "Sharp close-reading of Parmigianino."}]},
            {"input_tokens": 50, "output_tokens": 40, "total_tokens": 90},
            "gemini-helium",
        )

    monkeypatch.setattr(rec_mod, "call_gemini_json", fake_gemini)
    monkeypatch.setattr(
        rec_mod,
        "verify_book_open_library",
        lambda title, author, **kw: {
            "verified": True,
            "url": "https://openlibrary.org/works/OL12345W",
            "thumbnail_url": "https://covers.openlibrary.org/b/id/999-M.jpg",
            "year": "1967",
            "matched_title": "Mannerism",
            "matched_author": "John Shearman",
        },
    )
    monkeypatch.setattr(
        rec_mod,
        "_search_youtube_candidates",
        lambda key, queries, **kw: [
            {
                "video_id": "abc123XYZ99",
                "title": "Parmigianino, Madonna of the Long Neck",
                "channel": "Smarthistory",
                "duration": "6:12",
                "duration_sec": 372,
                "view_count": 150000,
                "thumbnail_url": "https://i.ytimg.com/vi/abc123XYZ99/mqdefault.jpg",
                "url": "https://www.youtube.com/watch?v=abc123XYZ99",
            }
        ],
    )

    resp = client.post(
        "/api/recommendations",
        json={"scope_type": "lesson", "scope_key": lsn["id"]},
    )
    assert resp.status_code == 200
    batch = resp.json()["recommendations"]
    assert batch["books"][0]["verified"] is True
    assert batch["books"][0]["url"].startswith("https://www.google.com/search?q=")
    assert "Mannerism" in batch["books"][0]["url"]
    assert batch["videos"][0]["verified"] is True
    assert batch["videos"][0]["url"] == "https://www.youtube.com/watch?v=abc123XYZ99"


def test_learn1_focused_expansions_dedup_limit_and_section_cards(tmp_path: Path) -> None:
    """LEARN-1: Up to 3 distinct focused expansions per section, empty/duplicate dedup, and section-anchored cards."""
    client, _ = authed_client(tmp_path)
    lsn = client.post("/api/lessons", json={"topic": "Flying Buttress", "domain_key": "architecture"}).json()["lesson"]
    sec = lsn["sections"][0]

    # 1. Empty-focus general expansion creates one and deduplicates repeats
    g1 = client.post(f"/api/lessons/{lsn['id']}/sections/{sec['id']}/expand", json={})
    assert g1.status_code == 200 and g1.json()["reused"] is False
    g2 = client.post(f"/api/lessons/{lsn['id']}/sections/{sec['id']}/expand", json={"focus": "   "})
    assert g2.status_code == 200 and g2.json()["reused"] is True
    assert g2.json()["expansion"]["id"] == g1.json()["expansion"]["id"]

    # 2. Up to 3 distinct non-empty focused questions allowed; duplicate question reuses existing
    f1 = client.post(
        f"/api/lessons/{lsn['id']}/sections/{sec['id']}/expand",
        json={"focus": "Why add stone pinnacles?"},
    )
    assert f1.status_code == 200 and f1.json()["reused"] is False
    assert f1.json()["expansion"]["prompt_focus"] == "Why add stone pinnacles?"

    f1_dup = client.post(
        f"/api/lessons/{lsn['id']}/sections/{sec['id']}/expand",
        json={"focus": "  why   add stone pinnacles? "},
    )
    assert f1_dup.status_code == 200 and f1_dup.json()["reused"] is True
    assert f1_dup.json()["expansion"]["id"] == f1.json()["expansion"]["id"]

    f2 = client.post(
        f"/api/lessons/{lsn['id']}/sections/{sec['id']}/expand",
        json={"focus": "How did masons judge the angle?"},
    )
    f3 = client.post(
        f"/api/lessons/{lsn['id']}/sections/{sec['id']}/expand",
        json={"focus": "What failed at Beauvais?"},
    )
    assert f2.status_code == 200 and f2.json()["reused"] is False
    assert f3.status_code == 200 and f3.json()["reused"] is False

    # 4th distinct focused question is rejected cleanly
    f4 = client.post(
        f"/api/lessons/{lsn['id']}/sections/{sec['id']}/expand",
        json={"focus": "One too many questions"},
    )
    assert f4.status_code == 400

    # 3. Section-anchored card with sanitized SVG is surfaced on bundle["cards"]
    card_res = client.post(
        "/api/cards",
        json={
            "front": "What forces does a flying buttress decouple?",
            "back": "Vertical load and outward lateral vault thrust.",
            "hint": "Springline kick",
            "lesson_id": lsn["id"],
            "section_id": sec["id"],
            "svg_markup": '<svg viewBox="0 0 100 50"><rect x="0" y="0" width="50" height="20"/><script>alert(1)</script></svg>',
        },
    )
    assert card_res.status_code == 200
    card = card_res.json()["card"]
    assert card["section_id"] == sec["id"]
    assert "<rect" in card["svg_markup"] and "<script" not in card["svg_markup"]

    bundle = client.get(f"/api/lessons/{lsn['id']}").json()["lesson"]
    assert len(bundle["sections"][0]["expansions"]) == 4  # 1 general + 3 focused
    assert [c["id"] for c in bundle["cards"]] == [card["id"]]
    assert bundle["cards"][0]["section_id"] == sec["id"]


def test_learn2_atlas_folgezettel_lineage_recs_and_js_tree_builder(tmp_path: Path) -> None:
    """LEARN-2: Atlas returns full lineage, trail/domain recommendations hydrate, and JS Folgezettel builder is cycle-safe."""
    import json
    import shutil
    import subprocess

    client, _ = authed_client(tmp_path)

    root = client.post("/api/lessons", json={"topic": "The Jacquard Loom", "domain_key": "tech"}).json()["lesson"]
    child_a = client.post(
        "/api/lessons",
        json={"topic": "Punched Cards", "domain_key": "tech", "parent_lesson_id": root["id"]},
    ).json()["lesson"]
    grandchild = client.post(
        "/api/lessons",
        json={"topic": "Ada Lovelace Note G", "domain_key": "math", "parent_lesson_id": child_a["id"]},
    ).json()["lesson"]
    child_b = client.post(
        "/api/lessons",
        json={"topic": "Boolean Relays", "domain_key": "math", "parent_lesson_id": root["id"]},
    ).json()["lesson"]
    single = client.post("/api/lessons", json={"topic": "The Maillard Reaction", "domain_key": "food"}).json()["lesson"]

    # Dormant trail & domain recommendation scopes
    trail_rec = client.post(
        "/api/recommendations",
        json={"scope_type": "trail", "scope_key": root["id"]},
    )
    assert trail_rec.status_code == 200
    assert trail_rec.json()["recommendations"]["scope_type"] == "trail"
    assert trail_rec.json()["recommendations"]["scope_key"] == root["id"]

    dom_rec = client.post(
        "/api/recommendations",
        json={"scope_type": "domain", "scope_key": "math"},
    )
    assert dom_rec.status_code == 200
    assert dom_rec.json()["recommendations"]["scope_type"] == "domain"
    assert dom_rec.json()["recommendations"]["scope_key"] == "math"

    atlas = client.get("/api/atlas").json()
    by_id = {item["id"]: item for item in atlas["lessons"]}
    assert by_id[root["id"]]["root_lesson_id"] == root["id"]
    assert by_id[root["id"]]["depth_level"] == 0
    assert by_id[grandchild["id"]]["root_lesson_id"] == root["id"]
    assert by_id[grandchild["id"]]["parent_lesson_id"] == child_a["id"]
    assert by_id[grandchild["id"]]["depth_level"] == 2
    assert by_id[child_b["id"]]["depth_level"] == 1
    assert by_id[single["id"]]["root_lesson_id"] == single["id"]

    rec_scopes = {(r["scope_type"], r["scope_key"]) for r in atlas["recent_recommendations"]}
    assert ("trail", root["id"]) in rec_scopes
    assert ("domain", "math") in rec_scopes

    # Verify JS buildFolgezettelTrails numbering, deepest-leaf chain count, orphan & cycle safety in Node
    if shutil.which("node"):
        repo_root = Path(__file__).resolve().parents[3]
        atlas_js_uri = (Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "views" / "atlas.js").as_uri()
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

globalThis.document = {{
  getElementById: () => null,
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

const {{ buildFolgezettelTrails }} = await import({json.dumps(atlas_js_uri)});
const lessons = [
  {{ id: "r1", root_lesson_id: "r1", parent_lesson_id: null, depth_level: 0, title: "Jacquard Loom", created_at: "2026-01-01T00:00:00Z", last_opened_at: "2026-01-05T00:00:00Z" }},
  {{ id: "c1", root_lesson_id: "r1", parent_lesson_id: "r1", depth_level: 1, title: "Punched Cards", created_at: "2026-01-02T00:00:00Z", last_opened_at: "2026-01-06T00:00:00Z" }},
  {{ id: "g1", root_lesson_id: "r1", parent_lesson_id: "c1", depth_level: 2, title: "Ada Note G", created_at: "2026-01-03T00:00:00Z", last_opened_at: "2026-01-07T00:00:00Z" }},
  {{ id: "c2", root_lesson_id: "r1", parent_lesson_id: "r1", depth_level: 1, title: "Boolean Relays", created_at: "2026-01-04T00:00:00Z", last_opened_at: "2026-01-04T00:00:00Z" }},
  {{ id: "s1", root_lesson_id: "s1", parent_lesson_id: null, depth_level: 0, title: "Maillard", created_at: "2026-01-01T00:00:00Z", last_opened_at: "2026-01-01T00:00:00Z" }},
  // Orphaned siblings whose deleted root_lesson_id is "del_root" stay grouped
  {{ id: "orp1", root_lesson_id: "del_root", parent_lesson_id: "del_root", depth_level: 1, title: "Orphan A", created_at: "2026-01-01T00:00:00Z", last_opened_at: "2026-01-03T00:00:00Z" }},
  {{ id: "orp2", root_lesson_id: "del_root", parent_lesson_id: "del_root", depth_level: 1, title: "Orphan B", created_at: "2026-01-02T00:00:00Z", last_opened_at: "2026-01-03T00:00:00Z" }},
  // Cycle safety check: a <-> b should not infinite-loop
  {{ id: "cyc1", root_lesson_id: "cyc1", parent_lesson_id: "cyc2", depth_level: 1, title: "Cycle A", created_at: "2026-01-01T00:00:00Z", last_opened_at: "2026-01-02T00:00:00Z" }},
  {{ id: "cyc2", root_lesson_id: "cyc1", parent_lesson_id: "cyc1", depth_level: 2, title: "Cycle B", created_at: "2026-01-01T01:00:00Z", last_opened_at: "2026-01-02T00:00:00Z" }},
];
const {{ trails, singles }} = buildFolgezettelTrails(lessons);
assert.equal(singles.length, 1);
assert.equal(singles[0].id, "s1");
const mainTrail = trails.find((t) => t.rootId === "r1");
assert.ok(mainTrail);
assert.deepEqual(
  mainTrail.nodes.map((n) => [n.lesson.id, n.folio, n.treeDepth]),
  [["r1", "1", 0], ["c1", "1a", 1], ["g1", "1a1", 2], ["c2", "1b", 1]],
);
assert.equal(mainTrail.shareLeaf.id, "g1");
assert.equal(mainTrail.shareChainCount, 3);
const orpTrail = trails.find((t) => t.rootId === "del_root");
assert.ok(orpTrail && orpTrail.nodes.length === 2);
const cycTrail = trails.find((t) => t.nodes.some((n) => n.lesson.id === "cyc1"));
assert.ok(cycTrail && cycTrail.nodes.length === 2);
"""
        res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
        assert res.returncode == 0, f"JS Folgezettel tree test failed:\n{res.stderr}\n{res.stdout}"


def test_learn3_fsrs_insights_leech_pause_and_atomic_grade_undo(tmp_path: Path) -> None:
    """LEARN-3: 7-day forecast, leech detection, pause/resume, atomic 1-step Undo & conflict guards."""
    from datetime import UTC, datetime, timedelta

    from fastapi.testclient import TestClient

    from app.artifact_auth import LearnTokenSigner
    from app.db import Database

    client, settings = authed_client(tmp_path)
    db = Database(settings.db_path)
    user = client.get("/api/auth/me").json()["user"]
    now = datetime.now(UTC)

    # Create 4 cards: due card, leech card (lapses=3), mature card (interval=30d due in 2d), paused card
    c_due = client.post(
        "/api/cards",
        json={"front": "What is Noether's theorem?", "back": "Symmetry implies conservation.", "domain_key": "physics"},
    ).json()["card"]
    c_leech = client.post(
        "/api/cards",
        json={"front": "What is the Triffin Dilemma?", "back": "Reserve currency liquidity tension.", "domain_key": "economics"},
    ).json()["card"]
    c_mature = client.post(
        "/api/cards",
        json={"front": "Roman concrete crystal?", "back": "Al-tobermorite.", "domain_key": "architecture"},
    ).json()["card"]
    c_paused = client.post(
        "/api/cards",
        json={"front": "Iwakura Mission year?", "back": "1871.", "domain_key": "history"},
    ).json()["card"]

    in_2d = (now + timedelta(days=2)).isoformat().replace("+00:00", "Z")
    with db.connect() as conn:
        conn.execute(
            """UPDATE flashcards
               SET state = 'relearning', stability = 1.4, difficulty = 8.2, reps = 6, lapses = 3, interval_days = 1.0
               WHERE id = ?""",
            (c_leech["id"],),
        )
        conn.execute(
            """UPDATE flashcards
               SET state = 'review', stability = 30.0, difficulty = 4.5, reps = 5, lapses = 0, interval_days = 30.0, due_at = ?
               WHERE id = ?""",
            (in_2d, c_mature["id"]),
        )

    # Pause c_paused via PATCH /api/cards/{id}
    p_res = client.patch(f"/api/cards/{c_paused['id']}", json={"suspended": True})
    assert p_res.status_code == 200 and p_res.json()["card"]["suspended"] is True

    # Verify card serialization exposes CORE-3 leitner_box & is_leech
    cards_by_id = {c["id"]: c for c in client.get("/api/cards").json()["cards"]}
    assert cards_by_id[c_leech["id"]]["is_leech"] is True
    assert cards_by_id[c_leech["id"]]["leitner_box"] == 2
    assert cards_by_id[c_mature["id"]]["is_leech"] is False
    assert cards_by_id[c_mature["id"]]["leitner_box"] == 4

    # Grade c_due (Good) with client_review_id -> captures prev_state_json snapshot
    before_due = dict(cards_by_id[c_due["id"]])
    grade_res = client.post(
        "/api/review/grade",
        json={"card_id": c_due["id"], "grade": 3, "elapsed_ms": 1200, "client_review_id": "cli-undo-1"},
    )
    assert grade_res.status_code == 200
    g_body = grade_res.json()
    assert g_body["duplicate"] is False
    assert g_body["review_id"].startswith("rev_")
    assert g_body["card"]["reps"] == 1
    assert g_body["card"]["state"] == "review"

    # Idempotent duplicate replay preserves review_id
    dup_res = client.post(
        "/api/review/grade",
        json={"card_id": c_due["id"], "grade": 3, "elapsed_ms": 1200, "client_review_id": "cli-undo-1"},
    ).json()
    assert dup_res["duplicate"] is True
    assert dup_res["review_id"] == g_body["review_id"]

    # Check GET /api/review/insights with explicit timezone header
    ins_res = client.get(
        "/api/review/insights",
        headers={"X-Timezone": "America/Los_Angeles"},
    )
    assert ins_res.status_code == 200
    ins = ins_res.json()
    assert ins["tz"] == "America/Los_Angeles"
    assert len(ins["forecast"]) == 7
    assert ins["forecast"][0]["day_label"] == "Today"
    assert ins["counts"]["total"] == 4
    assert ins["counts"]["active"] == 3
    assert ins["counts"]["paused"] == 1
    assert ins["counts"]["needs_care"] == 1
    assert ins["counts"]["mature"] == 1
    assert sum(ins["leitner_boxes"].values()) == 3
    assert ins["recall_30d"]["total"] == 1
    assert ins["recall_30d"]["recalled"] == 1
    assert ins["recall_30d"]["rate_pct"] == 100
    assert ins["median_stability_days"] > 0

    # Domain-filtered insights only include physics
    phys_ins = client.get("/api/review/insights?domain_key=physics").json()
    assert phys_ins["counts"]["total"] == 1
    assert phys_ins["counts"]["paused"] == 0

    # Cross-user undo isolation: another user cannot undo admin's review
    other = db.upsert_user(email="member@example.com", name="Other", role="member")
    signer = LearnTokenSigner(settings.app_secret_key)
    other_client = TestClient(client.app, base_url="http://127.0.0.1:8190")
    other_client.cookies.set(signer.cookie_name, signer.sign({"uid": other["id"], "email": "member@example.com"}))
    assert other_client.post("/api/review/undo", json={"review_id": g_body["review_id"]}).status_code == 404

    # Atomic 1-step Undo restores exact pre-review FSRS tuple and removes review_log row
    undo_res = client.post("/api/review/undo", json={"review_id": g_body["review_id"]})
    assert undo_res.status_code == 200
    u_card = undo_res.json()["card"]
    assert u_card["state"] == before_due["state"] == "new"
    assert u_card["reps"] == 0
    assert u_card["lapses"] == 0
    assert u_card["stability"] == 0.0
    assert u_card["difficulty"] == 0.0
    assert u_card["interval_days"] == 0.0
    assert u_card["due_at"] == before_due["due_at"]
    assert u_card["last_reviewed_at"] == ""
    assert "interval_previews" in u_card

    # Undoing again returns 404 since log row was deleted
    assert client.post("/api/review/undo", json={"review_id": g_body["review_id"]}).status_code == 404

    # Stale undo guard: grading twice then trying to undo the FIRST review returns 409
    r1 = client.post("/api/review/grade", json={"card_id": c_due["id"], "grade": 1}).json()
    r2 = client.post("/api/review/grade", json={"card_id": c_due["id"], "grade": 3}).json()
    assert client.post("/api/review/undo", json={"review_id": r1["review_id"]}).status_code == 409
    # Latest review can still be undone cleanly (omitting review_id undoes latest)
    u2 = client.post("/api/review/undo", json={})
    assert u2.status_code == 200 and u2.json()["undone_review_id"] == r2["review_id"]

    # Legacy log row with empty prev_state_json returns 409 (never overwrites card with blanks)
    with db.connect() as conn:
        conn.execute(
            """INSERT INTO review_logs (id, card_id, user_id, grade, prev_state_json, reviewed_at, created_at)
               VALUES ('rev_legacy_empty', ?, ?, 3, '', ?, ?)""",
            (c_mature["id"], user["id"], now.isoformat().replace("+00:00", "Z"), now.isoformat().replace("+00:00", "Z")),
        )
    assert client.post("/api/review/undo", json={"review_id": "rev_legacy_empty"}).status_code == 409

    # Resume paused card -> returns to active deck & queue
    res_unpause = client.patch(f"/api/cards/{c_paused['id']}", json={"suspended": False})
    assert res_unpause.status_code == 200 and res_unpause.json()["card"]["suspended"] is False
    ins_after = client.get("/api/review/insights").json()
    assert ins_after["counts"]["paused"] == 0
    assert ins_after["counts"]["active"] == 4


def test_polish_learn1_commonplace_shelf_metadata_notes_and_url_safety(tmp_path: Path) -> None:
    """POLISH-LEARN-1: Shelf thumbnails, meta_json, editable notes, manual add, lesson links & URL validation."""
    import json
    import shutil
    import subprocess

    from fastapi.testclient import TestClient

    from app.artifact_auth import LearnTokenSigner
    from app.db import Database

    client, settings = authed_client(tmp_path)
    lsn = client.post("/api/lessons", json={"topic": "Ways of Seeing", "domain_key": "art"}).json()["lesson"]

    # Whitespace-only title is rejected cleanly
    assert client.post("/api/shelf", json={"kind": "book", "title": "   "}).status_code == 400

    # Valid external cover + metadata + note + lesson_id
    book_res = client.post(
        "/api/shelf",
        json={
            "kind": "book",
            "title": "Ways of Seeing",
            "creator": "John Berger",
            "why": "Sharp framing critique.",
            "url": "https://example.com/ways-of-seeing",
            "thumbnail_url": "https://covers.openlibrary.org/b/id/12345-M.jpg",
            "meta": {"year": "1972", "angle": "Definitive classic"},
            "domain_key": "art",
            "domain_name": "Art & Visual Culture",
            "lesson_id": lsn["id"],
            "note": "Re-read chapter 1 on oil painting and ownership.",
        },
    )
    assert book_res.status_code == 200
    book = book_res.json()["item"]
    assert book["thumbnail_url"] == "https://covers.openlibrary.org/b/id/12345-M.jpg"
    assert book["meta"] == {"year": "1972", "angle": "Definitive classic"}
    assert book["lesson_id"] == lsn["id"]
    assert book["lesson_title"] == "Ways of Seeing"
    assert book["note"] == "Re-read chapter 1 on oil painting and ownership."

    # Same-origin relative thumbnail_url is preserved; unsafe url/thumbnail schemes are stripped
    rel_res = client.post(
        "/api/shelf",
        json={
            "kind": "video",
            "title": "Perspective Lecture",
            "creator": "Smarthistory",
            "url": "javascript:alert(1)",
            "thumbnail_url": f"/api/lessons/{lsn['id']}/media/med_1",
            "meta": {"duration": "14:20", "angle": "Visual breakdown"},
        },
    )
    assert rel_res.status_code == 200
    rel_item = rel_res.json()["item"]
    assert rel_item["url"] == ""
    assert rel_item["thumbnail_url"] == f"/api/lessons/{lsn['id']}/media/med_1"
    assert rel_item["meta"] == {"duration": "14:20", "angle": "Visual breakdown"}

    bad_thumb_res = client.post(
        "/api/shelf",
        json={
            "kind": "book",
            "title": "Unsafe Thumb Test",
            "url": "//evil.example/book",
            "thumbnail_url": "//evil.example/cover.png",
        },
    )
    assert bad_thumb_res.status_code == 200
    assert bad_thumb_res.json()["item"]["url"] == ""
    assert bad_thumb_res.json()["item"]["thumbnail_url"] == ""

    # PATCH note preserves status; PATCH status preserves note; empty string clears note
    p1 = client.patch(f"/api/shelf/{book['id']}", json={"note": "Updated commonplace reflection."})
    assert p1.status_code == 200
    assert p1.json()["item"]["note"] == "Updated commonplace reflection."
    assert p1.json()["item"]["status"] == "saved"

    p2 = client.patch(f"/api/shelf/{book['id']}", json={"status": "done"})
    assert p2.status_code == 200
    assert p2.json()["item"]["status"] == "done"
    assert p2.json()["item"]["note"] == "Updated commonplace reflection."

    p3 = client.patch(f"/api/shelf/{book['id']}", json={"note": ""})
    assert p3.status_code == 200
    assert p3.json()["item"]["note"] == ""
    assert p3.json()["item"]["status"] == "done"

    # Cross-user lesson_id cannot link to another user's lesson
    db = Database(settings.db_path)
    other = db.upsert_user(email="member@example.com", name="Other", role="member")
    signer = LearnTokenSigner(settings.app_secret_key)
    other_client = TestClient(client.app, base_url="http://127.0.0.1:8190")
    other_client.cookies.set(signer.cookie_name, signer.sign({"uid": other["id"], "email": "member@example.com"}))
    cross = other_client.post(
        "/api/shelf",
        json={"kind": "book", "title": "Cross Link Test", "lesson_id": lsn["id"]},
    ).json()["item"]
    assert cross["lesson_id"] is None

    # Verify JS formatShelfMetaParts helper in Node
    if shutil.which("node"):
        repo_root = Path(__file__).resolve().parents[3]
        atlas_js_uri = (Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "views" / "atlas.js").as_uri()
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
const {{ formatShelfMetaParts }} = await import({json.dumps(atlas_js_uri)});
assert.deepEqual(
  formatShelfMetaParts({{ meta: {{ year: " 1972 ", duration: "", angle: "Classic" }} }}),
  {{ year: "1972", duration: "", angle: "Classic" }},
);
assert.deepEqual(formatShelfMetaParts({{ meta: null }}), {{ year: "", duration: "", angle: "" }});
"""
        res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
        assert res.returncode == 0, f"JS shelf meta test failed:\n{res.stderr}\n{res.stdout}"


def test_polish_learn3_section_anchored_media_and_print_wiring(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POLISH-LEARN-3: data_actions.print=True, section-anchored media placement & artifact print bridge."""
    import json
    import shutil
    import subprocess

    import app.learn_ai as learn_ai_mod

    client, _ = authed_client(tmp_path)

    # 1. Settings data_actions.print is enabled
    settings_res = client.get("/api/suite/settings")
    assert settings_res.status_code == 200
    assert settings_res.json()["data_actions"]["print"] is True

    # 2. Section-anchored media persists section_id and falls back to "" for unknown section_id
    monkeypatch.setattr(
        learn_ai_mod,
        "generate_static_illustration",
        lambda *_a, **_kw: (b"\x89PNG\r\n\x1a\nfake", "image/png", "Section diagram", {}, "gemini-nano-banana-3"),
    )
    lsn = client.post("/api/lessons", json={"topic": "Arch Bridges", "domain_key": "architecture"}).json()["lesson"]
    sec0 = lsn["sections"][0]

    anchored = client.post(
        f"/api/lessons/{lsn['id']}/media/generate",
        json={"section_id": sec0["id"], "style": "diagram", "prompt_hint": "Thrust line"},
    )
    assert anchored.status_code == 200
    assert anchored.json()["media"]["section_id"] == sec0["id"]

    orphan = client.post(
        f"/api/lessons/{lsn['id']}/media/generate",
        json={"section_id": "sec_nonexistent", "style": "drawing"},
    )
    assert orphan.status_code == 200
    assert orphan.json()["media"]["section_id"] == ""

    # 3. Verify JS partitionLessonMedia (explore.js) and triggerArtifactPrint (media_artifact.js) in Node
    if shutil.which("node"):
        repo_root = Path(__file__).resolve().parents[3]
        explore_uri = (Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "views" / "explore.js").as_uri()
        media_art_uri = (
            Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "modals" / "media_artifact.js"
        ).as_uri()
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

const {{ partitionLessonMedia }} = await import({json.dumps(explore_uri)});
const sections = [{{ id: "sec_a" }}, {{ id: "sec_b" }}];
const media = [
  {{ id: "m1", section_id: "" }},
  {{ id: "m2", section_id: "sec_b" }},
  {{ id: "m3", section_id: "sec_deleted" }},
  {{ id: "m4", section_id: "sec_b" }},
];
const {{ topMedia, bySection }} = partitionLessonMedia(media, sections);
assert.deepEqual(topMedia.map((m) => m.id), ["m1", "m3"]);
assert.deepEqual((bySection.get("sec_b") || []).map((m) => m.id), ["m2", "m4"]);
assert.equal(bySection.has("sec_a"), false);

const {{ triggerArtifactPrint }} = await import({json.dumps(media_art_uri)});
const posted = [];
const opaqueFrame = {{
  getAttribute: (name) => (name === "sandbox" ? "allow-scripts allow-forms allow-modals" : null),
  contentWindow: {{ postMessage: (msg, origin) => posted.push([msg, origin]) }},
}};
assert.equal(triggerArtifactPrint(opaqueFrame), true);
assert.deepEqual(posted, [[{{ type: "learn:print" }}, "*"]]);
assert.equal(triggerArtifactPrint({{ contentWindow: null }}), false);
"""
        res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
        assert res.returncode == 0, f"JS media/print test failed:\n{res.stderr}\n{res.stdout}"
