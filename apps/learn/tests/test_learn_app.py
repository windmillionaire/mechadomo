"""Comprehensive unit & API tests for Learn (lessons, rabbit holes, FSRS, quiz, recs, shelf, artifacts)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.artifact_server import create_artifact_app
from app.auth import TokenSigner
from app.config import Settings
from app.fsrs import preview_intervals, schedule_review
from app.learn_ai import sanitize_svg
from app.main import create_learn_app


def _make_settings(tmp_path: Path, *, youtube_api_key: str = "") -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        root_dir=tmp_path,
        data_dir=data_dir,
        app_origin="http://127.0.0.1:8190",
        artifact_origin="http://127.0.0.1:8191",
        wake_origin="",
        google_oauth_client_id="",
        app_secret_key="0" * 64,
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset({"member@example.com"}),
        gemini_api_key="",
        youtube_api_key=youtube_api_key,
        fast_model="gemini-helium",
        lesson_model="gemini-helium",
        image_model="gemini-2.5-flash-image",
        member_default_model="auto",
        member_default_effort="high",
        admin_default_model="auto",
        admin_default_effort="high",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "admin-gemini",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "last-active",
        dev_bypass_email="admin@example.com",
    )


def _authed_client(tmp_path: Path, *, youtube_api_key: str = "") -> tuple[TestClient, Settings]:
    settings = _make_settings(tmp_path, youtube_api_key=youtube_api_key)
    app = create_learn_app(settings)
    client = TestClient(app, base_url="http://127.0.0.1:8190")
    resp = client.post("/api/auth/dev")
    assert resp.status_code == 200
    return client, settings


def test_svg_sanitizer_strips_scripts_and_external_urls() -> None:
    dirty = (
        '<svg viewBox="0 0 200 100" onload="alert(1)">'
        "<script>alert(1)</script>"
        '<foreignObject><div>nope</div></foreignObject>'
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


def test_auth_boundary_and_healthz(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_learn_app(settings)
    client = TestClient(app, base_url="http://127.0.0.1:8190")

    assert client.get("/healthz").json() == {"ok": True}

    me_anon = client.get("/api/auth/me").json()
    assert me_anon["authenticated"] is False
    assert "suite" not in me_anon

    assert client.get("/api/domains").status_code == 401

    login = client.post("/api/auth/dev")
    assert login.status_code == 200
    me_authed = client.get("/api/auth/me").json()
    assert me_authed["authenticated"] is True
    assert me_authed["user"]["email"] == "admin@example.com"
    assert "suite" in me_authed

    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/auth/me").json()["authenticated"] is False


def test_end_to_end_discovery_rabbit_holes_quiz_cards_and_atlas(tmp_path: Path) -> None:
    client, _ = _authed_client(tmp_path)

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
    client, _ = _authed_client(tmp_path, youtube_api_key="fake-yt-key")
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


def test_isolated_artifact_server_path_prefix_and_security(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    signer = TokenSigner(settings.app_secret_key)
    lesson_dir = settings.lesson_dir("usr_1", "lsn_1")
    art_dir = lesson_dir / "artifacts" / "mannerism-explorer"
    art_dir.mkdir(parents=True, exist_ok=True)
    (art_dir / "index.html").write_text("<html><body><h1>Mannerism</h1></body></html>", encoding="utf-8")
    (lesson_dir / "secret.txt").write_text("do not serve", encoding="utf-8")

    token = signer.sign_artifact_scope("usr_1", "lsn_1")
    art_client = TestClient(create_artifact_app(settings))

    assert art_client.get("/healthz").json() == {"ok": True}

    # Serves on shared /learn/p/{token}/... path prefix
    ok = art_client.get(f"/learn/p/{token}/artifacts/mannerism-explorer/index.html")
    assert ok.status_code == 200
    assert "Mannerism" in ok.text
    assert "learn:print" in ok.text
    assert ok.headers["x-content-type-options"] == "nosniff"
    assert ok.headers["referrer-policy"] == "no-referrer"
    assert "frame-ancestors http://127.0.0.1:8190" in ok.headers["content-security-policy"]

    # Rejects bad token and non-artifact files
    assert art_client.get("/learn/p/bad-token/artifacts/mannerism-explorer/index.html").status_code == 403
    assert art_client.get(f"/learn/p/{token}/secret.txt").status_code == 403
    assert art_client.get(f"/learn/p/{token}/artifacts/../../secret.txt").status_code in {400, 403, 404}


def test_proposals_apply_card_and_shelf(tmp_path: Path) -> None:
    client, _ = _authed_client(tmp_path)
    lsn = client.post("/api/lessons", json={"topic": "Noether's Theorem", "domain_key": "science"}).json()["lesson"]

    res1 = client.post(
        "/api/proposals/apply",
        json={
            "action": "add_card",
            "lesson_id": lsn["id"],
            "payload": {"front": "What does Noether's theorem link?", "back": "Continuous symmetries and conservation laws."},
        },
    )
    assert res1.status_code == 200
    assert res1.json()["card"]["lesson_id"] == lsn["id"]

    res2 = client.post(
        "/api/proposals/apply",
        json={
            "action": "save_shelf_item",
            "lesson_id": lsn["id"],
            "payload": {"kind": "book", "title": "Symmetry and the Beautiful Universe", "creator": "Leon Lederman"},
        },
    )
    assert res2.status_code == 200
    assert res2.json()["item"]["kind"] == "book"


def test_css_hidden_rule_and_cache_bust_parity() -> None:
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    assert "[hidden]" in css and "display: none !important;" in css

    html = (static_dir / "index.html").read_text(encoding="utf-8")
    js = (static_dir / "app.js").read_text(encoding="utf-8")
    sw = (static_dir / "sw.js").read_text(encoding="utf-8")
    assert "styles.css?v=17" in html and "styles.css?v=17" in sw
    assert "app.js?v=16" in html and "app.js?v=16" in sw
    assert "markdown.js?v=10" in js and "markdown.js?v=10" in sw
    assert "offline_queue.js?v=10" in js and "offline_queue.js?v=10" in sw
    assert "katex.min.css" in html and "katex.min.js" in html
    assert 'id="share-dialog"' in html and ">+ New</button>" in html
    md_js = (static_dir / "markdown.js").read_text(encoding="utf-8")
    assert "renderMathNode" in md_js and "renderInlineMarkdown" in md_js

    # Ensure UI stays plain/anodyne with zero model names, gimmicky phrasing, or misaligned Unicode arrows
    combined_ui = (html + "\n" + js).lower()
    for banned in ("falling into", "snack-sized", "rabbit hole", "rabbit-hole", "helium", "neon"):
        assert banned not in combined_ui, f"Unexpected UI copy {banned!r} found in static HTML/JS"
    for glyph in ("✓", "→", "←", "↳", "↗"):
        assert glyph not in js and glyph not in html, f"Found unaligned Unicode glyph {glyph!r} in static UI"


def test_cross_user_sharing_copy_on_open_trail_and_artifacts(tmp_path: Path) -> None:
    import json as _json
    from dataclasses import replace

    from app.db import Database

    base_settings = _make_settings(tmp_path)
    settings = replace(
        base_settings,
        member_emails=frozenset({"member@example.com", "kid2@example.com"}),
    )
    app = create_learn_app(settings)
    signer = TokenSigner(settings.app_secret_key)
    db = Database(settings.db_path)

    owner_client = TestClient(app, base_url="http://127.0.0.1:8190")
    assert owner_client.post("/api/auth/dev").status_code == 200
    owner_user = owner_client.get("/api/auth/me").json()["user"]

    def _client_for(email: str, name: str) -> TestClient:
        u = db.upsert_user(email=email, name=name, role="member")
        c = TestClient(app, base_url="http://127.0.0.1:8190")
        c.cookies.set(signer.cookie_name, signer.sign({"uid": u["id"], "email": email}))
        return c

    # Owner creates a 2-lesson trail with an expansion, media file, and interactive visual
    root = owner_client.post(
        "/api/lessons",
        json={"topic": "Border Gateway Protocol", "domain_key": "tech"},
    ).json()["lesson"]
    child = owner_client.post(
        "/api/lessons",
        json={"topic": "CIDR and IP Subnetting", "domain_key": "math", "parent_lesson_id": root["id"]},
    ).json()["lesson"]
    first_sec = child["sections"][0]
    assert owner_client.post(
        f"/api/lessons/{child['id']}/sections/{first_sec['id']}/expand",
        json={},
    ).status_code == 200
    assert owner_client.patch(f"/api/lessons/{child['id']}", json={"status": "completed"}).status_code == 200

    # Place a media file + interactive visual in owner's child lesson workspace
    child_dir = settings.lesson_dir(owner_user["id"], child["id"])
    (child_dir / "media" / "diagram.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    db.add_lesson_media(
        owner_user["id"],
        child["id"],
        source="generated",
        title="Subnet bit diagram",
        caption="32-bit prefix split",
        filename="diagram.png",
        mime_type="image/png",
    )
    art_dir = child_dir / "artifacts" / "cidr-explorer"
    art_dir.mkdir(parents=True, exist_ok=True)
    (art_dir / "meta.json").write_text(
        _json.dumps({"title": "CIDR Explorer", "summary": "Interactive bit slicer"}),
        encoding="utf-8",
    )
    (art_dir / "index.html").write_text("<html><body><h1>CIDR Explorer</h1></body></html>", encoding="utf-8")

    # Recipients list includes allowlisted members even before first login
    recips = owner_client.get("/api/share/recipients").json()["recipients"]
    assert {r["email"] for r in recips} == {"member@example.com", "kid2@example.com"}

    # Create share targeted to member@example.com + visual + default include_trail=True
    share_res = owner_client.post(
        f"/api/lessons/{child['id']}/share",
        json={
            "recipient_emails": ["member@example.com"],
            "note": "Try tab 3!",
            "include_trail": True,
            "target_artifact_slug": "cidr-explorer",
        },
    )
    assert share_res.status_code == 200
    share = share_res.json()["share"]
    assert share["trail_count"] == 2
    assert share["target_artifact_slug"] == "cidr-explorer"
    assert share["target_artifact_title"] == "CIDR Explorer"
    assert f"#share={share['id']}" in share["share_url"]

    # Member sees it in inbox and opens (copy-on-open)
    kid1 = _client_for("member@example.com", "Kid One")
    inbox = kid1.get("/api/shares/inbox").json()["shares"]
    assert len(inbox) == 1
    assert inbox[0]["id"] == share["id"]
    assert inbox[0]["note"] == "Try tab 3!"

    opened = kid1.post(f"/api/shares/{share['id']}/open")
    assert opened.status_code == 200
    body = opened.json()
    assert body["reused"] is False
    assert body["is_owner"] is False
    assert body["target_artifact_slug"] == "cidr-explorer"
    cloned = body["lesson"]
    assert cloned["id"] != child["id"]
    assert cloned["title"] == "CIDR and IP Subnetting"
    assert cloned["status"] == "reading"  # Fresh personal progress, not owner's completed state
    assert cloned["shared_note"] == "Try tab 3!"
    assert cloned["shared_by_name"]
    assert len(cloned["breadcrumbs"]) == 1
    assert cloned["breadcrumbs"][0]["title"] == "Border Gateway Protocol"
    assert len(cloned["sections"][0]["expansions"]) == 1
    assert len(cloned["media"]) == 1
    assert len(cloned["artifacts"]) == 1 and cloned["artifacts"][0]["slug"] == "cidr-explorer"

    # Cloned interactive visual serves via isolated artifact server under kid1's own token
    art_client = TestClient(create_artifact_app(settings))
    art_resp = art_client.get(f"/learn/p/{cloned['artifact_token']}/artifacts/cidr-explorer/index.html")
    assert art_resp.status_code == 200
    assert "CIDR Explorer" in art_resp.text

    # Cloned media file serves under kid1's account
    med_resp = kid1.get(cloned["media"][0]["url"])
    assert med_resp.status_code == 200

    # Inbox cleared after opening, and re-opening same share reuses kid1's copy
    assert kid1.get("/api/shares/inbox").json()["shares"] == []
    reopened = kid1.post(f"/api/shares/{share['id']}/open").json()
    assert reopened["reused"] is True
    assert reopened["lesson"]["id"] == cloned["id"]

    # Any other allowlisted user (even not explicitly named) can also open the share link
    kid2 = _client_for("kid2@example.com", "Kid Two")
    opened2 = kid2.post(f"/api/shares/{share['id']}/open").json()
    assert opened2["reused"] is False
    assert opened2["lesson"]["id"] not in {child["id"], cloned["id"]}
    assert len(opened2["lesson"]["breadcrumbs"]) == 1

    # Owner opening their own link gets their original lesson without cloning
    self_open = owner_client.post(f"/api/shares/{share['id']}/open").json()
    assert self_open["is_owner"] is True
    assert self_open["reused"] is True
    assert self_open["lesson"]["id"] == child["id"]

    # Deleting owner's original lesson leaves kid1's cloned copy & visual intact
    assert owner_client.delete(f"/api/lessons/{child['id']}").status_code == 200
    still_there = kid1.get(f"/api/lessons/{cloned['id']}")
    assert still_there.status_code == 200
    assert still_there.json()["lesson"]["artifacts"][0]["slug"] == "cidr-explorer"

    # Dismissing an inbox share hides it without opening
    share2 = owner_client.post(
        f"/api/lessons/{root['id']}/share",
        json={"recipient_emails": ["member@example.com"], "note": "Optional read"},
    ).json()["share"]
    assert len(kid1.get("/api/shares/inbox").json()["shares"]) == 1
    assert kid1.post(f"/api/shares/{share2['id']}/dismiss").status_code == 200
    assert kid1.get("/api/shares/inbox").json()["shares"] == []


