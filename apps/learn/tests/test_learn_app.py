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
        image_model="gemini-nano-banana-3",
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

    for ep in ("/api/bootstrap", "/api/me", "/api/auth/me"):
        anon = client.get(ep)
        assert anon.status_code == 401
        assert "suite" not in anon.text

    pub = client.get("/api/public-config").json()
    assert pub["dev_bypass_enabled"] is True
    assert "suite" not in pub and "user" not in pub

    assert client.get("/api/domains").status_code == 401

    login = client.post("/api/auth/dev")
    assert login.status_code == 200
    me_authed = client.get("/api/auth/me").json()
    assert me_authed["authenticated"] is True
    assert me_authed["user"]["email"] == "admin@example.com"
    assert "suite" in me_authed

    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/auth/me").status_code == 401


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
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    js = (static_dir / "app.js").read_text(encoding="utf-8")

    # Shared UI chassis & zero manual ?v=N cache busting
    assert "@layer app" in css
    assert "<!-- TOOLBOX_UI_HEAD -->" in html
    assert "?v=" not in html and "?v=" not in js
    assert 'from "toolbox-ui"' in js
    assert not (static_dir / "sw.js").exists()
    assert not (static_dir / "markdown.js").exists()
    assert not (static_dir / "offline_queue.js").exists()

    assert 'viewBox="0 0 12 12"' not in html and "M2.5 2.5l7 7" not in js
    assert 'id="card-mode-toggle"' in html and 'id="card-autofill-pane"' in html
    assert 'id="card-autofill-dropzone"' in html and 'id="card-autofill-submit"' in html
    assert "tb-segmented" in html and "attachAutofillPane" in js
    assert "makeUiIcon(" in js and "runCardAutofill" in js
    assert "katex.min.css" in html and "katex.min.js" in html
    assert 'id="share-dialog"' in html and 'id="topbar-new-btn"' in html and 'id="shortcuts-dialog"' in html
    assert 'id="scroll-jump-controls"' in html and 'id="scroll-top-btn"' in html and 'id="scroll-bottom-btn"' in html
    assert "closeOpenQuizIfAny" in js and "scroll-jump-controls" in css
    assert "recs-group-head" in js and "recs-group-head" in css
    assert "recs-details" in js and "recs-details" in css
    assert "toggleOrLoadLessonRecs" in js
    assert 'id="illustration-dialog"' in html and 'id="illustration-style-chips"' in html
    assert 'id="illustration-section-select"' in html and 'id="illustration-prompt-input"' in html
    assert 'id="illustration-replace-check"' in html and 'id="lightbox-delete-btn"' in html and 'id="lightbox-replace-btn"' in html
    assert "openIllustrationDialog" in js and "remove_illustration" in js and "generate_illustration" in js
    assert "renderMathNode" in js and "renderInlineMarkdown" in js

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

    # Targeted share restricts access to listed recipients; non-recipient kid2 is denied
    kid2 = _client_for("kid2@example.com", "Kid Two")
    assert kid2.post(f"/api/shares/{share['id']}/open").status_code == 404

    # Open household share link (empty recipient_emails) allows any allowlisted household user
    open_share = owner_client.post(
        f"/api/lessons/{child['id']}/share",
        json={"recipient_emails": [], "note": "Open family link", "include_trail": True},
    ).json()["share"]
    opened2 = kid2.post(f"/api/shares/{open_share['id']}/open").json()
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


def test_illustration_nano_banana_3_replace_delete_and_guide_proposals(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import base64 as _b64
    import json as _json
    from dataclasses import replace

    import app.learn_ai as learn_ai_mod
    import app.main as main_mod
    from app.config import load_settings
    from app.prompts import write_workspace_context

    # Verify default LEARN_IMAGE_MODEL resolves to Nano Banana 3
    monkeypatch.delenv("LEARN_IMAGE_MODEL", raising=False)
    default_cfg = load_settings(tmp_path)
    assert default_cfg.image_model == "gemini-nano-banana-3"

    # Verify generate_static_illustration calls gemini-nano-banana-3 with custom prompt/style & no unsupported sampling params
    captured_http: dict[str, Any] = {}

    class _FakeResp:
        status_code = 200

        def json(self) -> dict[str, Any]:
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "Cartoon of profiling blind spots"},
                                {
                                    "inlineData": {
                                        "mimeType": "image/png",
                                        "data": _b64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode("ascii"),
                                    }
                                },
                            ]
                        }
                    }
                ],
                "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 120, "totalTokenCount": 170},
            }

    def _fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: int) -> _FakeResp:
        captured_http["url"] = url
        captured_http["payload"] = json
        return _FakeResp()

    monkeypatch.setattr(learn_ai_mod.requests, "post", _fake_post)
    cfg_with_key = replace(_make_settings(tmp_path), gemini_api_key="test-key-not-real")
    img_bytes, mime, cap, usage, model_used = learn_ai_mod.generate_static_illustration(
        cfg_with_key,
        lesson_bundle={"title": "Forensic Toxicology", "domain_name": "Science", "hook": "Detecting arsenic."},
        section={"heading": "The Marsh Test", "body_md": "Hydrogen gas converts arsenic into a mirror."},
        prompt_hint="Make it a funny New Yorker cartoon",
        style="drawing",
    )
    assert img_bytes == b"\x89PNG\r\n\x1a\nfake"
    assert mime == "image/png"
    assert cap == "Cartoon of profiling blind spots"
    assert model_used == "gemini-nano-banana-3"
    assert captured_http["url"].endswith("/gemini-nano-banana-3:generateContent")
    sent_text = captured_http["payload"]["contents"][0]["parts"][0]["text"]
    assert "funny New Yorker cartoon" in sent_text
    assert "drawing" in sent_text.lower()
    gen_cfg = captured_http["payload"]["generationConfig"]
    for forbidden in ("temperature", "topP", "topK", "seed"):
        assert forbidden not in gen_cfg

    # End-to-end API tests: generate, replace, delete, workspace context & Guide proposals
    calls: list[dict[str, Any]] = []

    def _stub_generate(
        settings: Settings,
        *,
        lesson_bundle: dict[str, Any],
        section: dict[str, Any] | None = None,
        prompt_hint: str = "",
        style: str = "diagram",
    ) -> tuple[bytes, str, str, dict[str, int], str]:
        calls.append({"model": settings.image_model, "style": style, "prompt_hint": prompt_hint, "section": section})
        idx = len(calls)
        return (
            f"\x89PNG\r\n\x1a\nimg-{idx}".encode(),
            "image/png",
            f"{style}: {prompt_hint or lesson_bundle['title']}",
            {"prompt_tokens": 10, "output_tokens": 20, "total_tokens": 30},
            settings.image_model,
        )

    monkeypatch.setattr(main_mod, "generate_static_illustration", _stub_generate)

    client, settings = _authed_client(tmp_path)
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    lsn = client.post("/api/lessons", json={"topic": "Forensic Toxicology", "domain_key": "science"}).json()["lesson"]
    first_sec = lsn["sections"][0]

    # 1. Generate via promptable modal endpoint
    gen1 = client.post(
        f"/api/lessons/{lsn['id']}/media/generate",
        json={"style": "drawing", "section_id": first_sec["id"], "prompt_hint": "Funny lab cartoon"},
    )
    assert gen1.status_code == 200
    m1 = gen1.json()["media"]
    assert calls[-1]["model"] == "gemini-nano-banana-3"
    assert calls[-1]["style"] == "drawing"
    assert calls[-1]["prompt_hint"] == "Funny lab cartoon"
    assert client.get(m1["url"]).status_code == 200

    # Verify workspace context exposes current media & section IDs to AI Guide
    bundle = client.get(f"/api/lessons/{lsn['id']}").json()["lesson"]
    ws_dir = settings.lesson_dir(user_id, lsn["id"])
    write_workspace_context(ws_dir, data_dir=settings.data_dir, lesson_bundle=bundle)
    ctx = _json.loads((ws_dir / "lesson_context.json").read_text(encoding="utf-8"))
    assert len(ctx["media"]) == 1 and ctx["media"][0]["id"] == m1["id"]
    assert ctx["sections"][0]["id"] == first_sec["id"]

    # 2. Replace existing illustration via modal endpoint (preserves slot, removes old file/row)
    gen2 = client.post(
        f"/api/lessons/{lsn['id']}/media/generate",
        json={"style": "painting", "prompt_hint": "Dramatic oil painting", "replace_media_id": m1["id"]},
    )
    assert gen2.status_code == 200
    body2 = gen2.json()
    m2 = body2["media"]
    assert m2["id"] != m1["id"]
    assert body2["replaced_media_id"] == m1["id"]
    assert len(body2["all_media"]) == 1 and body2["all_media"][0]["id"] == m2["id"]
    assert client.get(m1["url"]).status_code == 404
    assert client.get(m2["url"]).status_code == 200

    # 3. Guide proposal: replace illustration in place
    prop_rep = client.post(
        "/api/proposals/apply",
        json={
            "action": "generate_illustration",
            "lesson_id": lsn["id"],
            "payload": {
                "prompt": "Photorealistic Victorian apothecary shelf",
                "style": "photorealistic",
                "replace_media_id": m2["id"],
            },
        },
    )
    assert prop_rep.status_code == 200
    m3 = prop_rep.json()["media"]
    assert prop_rep.json()["replaced_media_id"] == m2["id"]
    assert len(prop_rep.json()["all_media"]) == 1 and prop_rep.json()["all_media"][0]["id"] == m3["id"]
    assert client.get(m2["url"]).status_code == 404
    assert client.get(m3["url"]).status_code == 200

    # 4. Guide proposal: remove illustration
    prop_rem = client.post(
        "/api/proposals/apply",
        json={
            "action": "remove_illustration",
            "lesson_id": lsn["id"],
            "payload": {"media_id": m3["id"]},
        },
    )
    assert prop_rem.status_code == 200
    assert prop_rem.json()["removed_media_id"] == m3["id"]
    assert prop_rem.json()["all_media"] == []
    assert client.get(m3["url"]).status_code == 404

    # 5. Direct Lightbox DELETE removes media & detaches flashcards referencing it
    m4 = client.post(f"/api/lessons/{lsn['id']}/media/generate", json={"style": "diagram"}).json()["media"]
    card = client.post(
        "/api/cards",
        json={"front": "Q", "back": "A", "lesson_id": lsn["id"], "media_id": m4["id"]},
    ).json()["card"]
    assert card["media_id"] == m4["id"]
    del_resp = client.delete(f"/api/lessons/{lsn['id']}/media/{m4['id']}")
    assert del_resp.status_code == 200
    assert del_resp.json()["all_media"] == []
    assert client.get(m4["url"]).status_code == 404
    cards = client.get("/api/cards").json()["cards"]
    assert next(c for c in cards if c["id"] == card["id"])["media_id"] == ""


def test_admin_subscription_routing_for_lessons_and_deepen_with_member_api_split(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sqlite3
    from dataclasses import replace

    import app.learn_ai as learn_ai_mod
    from app.db import Database

    agy_calls: list[dict[str, Any]] = []
    rest_calls: list[dict[str, Any]] = []
    fail_next_agy = {"flag": False}

    def _fake_agy(
        settings: Settings,
        *,
        user_id: str,
        model: str,
        system_instruction: str,
        user_prompt: str,
        response_schema: dict[str, Any],
        tier: str = "medium",
        timeout: int = 150,
    ) -> tuple[dict[str, Any] | None, dict[str, int], str]:
        agy_calls.append({"user_id": user_id, "model": model, "tier": tier, "schema": response_schema})
        if fail_next_agy["flag"]:
            fail_next_agy["flag"] = False
            return None, {}, f"{model}-{tier}"
        if response_schema is learn_ai_mod.DEEPEN_SCHEMA:
            return (
                {
                    "sections": [
                        {
                            "heading": "Subscription Deep Section",
                            "body_md": "Deep rigorous detail generated on subscription.",
                            "svg_markup": "",
                            "svg_caption": "",
                            "threads": [],
                        }
                    ],
                    "extra_takeaways": ["Key deep nuance"],
                    "extra_threads": [],
                },
                {"input_tokens": 12000, "output_tokens": 1500, "cached_tokens": 0, "total_tokens": 13500},
                "gemini-helium-medium",
            )
        return (
            {
                "title": "Baroque Chiaroscuro",
                "subtitle": "Light and shadow as drama",
                "domain_key": "art",
                "domain_name": "Art & Design",
                "hook": "Caravaggio carved figures out of darkness.",
                "sections": [
                    {
                        "heading": "Tenebrism",
                        "body_md": "Radical contrast focused the viewer's eye.",
                        "svg_markup": "",
                        "svg_caption": "",
                        "threads": [],
                    }
                ],
                "connections": "Echoes in film noir lighting.",
                "key_takeaways": ["Shadow creates three-dimensional volume."],
                "threads": [],
                "wikimedia_queries": [],
            },
            {"input_tokens": 12500, "output_tokens": 2200, "cached_tokens": 0, "total_tokens": 14700},
            "gemini-helium-medium",
        )

    def _fake_rest(
        settings: Settings,
        *,
        model: str,
        system_instruction: str,
        user_prompt: str,
        response_schema: dict[str, Any],
        thinking_level: str = "",
        temperature: float = 0.7,
        timeout: int = 75,
    ) -> tuple[dict[str, Any] | None, dict[str, int], str]:
        rest_calls.append({"model": model, "schema": response_schema})
        if response_schema is learn_ai_mod.DEEPEN_SCHEMA:
            return (
                {
                    "sections": [
                        {
                            "heading": "API Deep Section",
                            "body_md": "Deep detail generated via paid API.",
                            "svg_markup": "",
                            "svg_caption": "",
                            "threads": [],
                        }
                    ],
                    "extra_takeaways": [],
                    "extra_threads": [],
                },
                {"input_tokens": 900, "output_tokens": 800, "cached_tokens": 0, "total_tokens": 1700},
                model,
            )
        if response_schema is learn_ai_mod.QUIZ_SCHEMA:
            return (
                {
                    "questions": [
                        {
                            "id": "q1",
                            "type": "mc",
                            "prompt": "What defines tenebrism?",
                            "options": ["Sharp dark/light contrast", "Pastel tones", "Pointillism", "Flat gold leaf"],
                            "correct_index": 0,
                            "explanation": "Tenebrism uses dramatic contrast.",
                            "card_front": "Define tenebrism.",
                            "card_back": "Dramatic illumination emerging from deep shadow.",
                        }
                    ]
                },
                {"input_tokens": 600, "output_tokens": 300, "cached_tokens": 0, "total_tokens": 900},
                model,
            )
        return (
            {
                "title": "API Lesson",
                "subtitle": "Generated over REST API",
                "domain_key": "art",
                "domain_name": "Art & Design",
                "hook": "Generated via GEMINI_API_KEY.",
                "sections": [
                    {
                        "heading": "Core Concept",
                        "body_md": "Core REST API content.",
                        "svg_markup": "",
                        "svg_caption": "",
                        "threads": [],
                    }
                ],
                "connections": "Connects broadly.",
                "key_takeaways": ["Key idea."],
                "threads": [],
                "wikimedia_queries": [],
            },
            {"input_tokens": 1500, "output_tokens": 1800, "cached_tokens": 0, "total_tokens": 3300},
            model,
        )

    monkeypatch.setattr(learn_ai_mod, "call_agy_json", _fake_agy)
    monkeypatch.setattr(learn_ai_mod, "call_gemini_json", _fake_rest)

    # Admin with ADMIN_AUTH_MODE=antigravity uses subscription for lessons & deepen, API for quizzes
    admin_settings = replace(
        _make_settings(tmp_path),
        admin_auth_mode="antigravity",
        gemini_api_key="test-key-not-real",
    )
    app = create_learn_app(admin_settings)
    admin_client = TestClient(app, base_url="http://127.0.0.1:8190")
    assert admin_client.post("/api/auth/dev").status_code == 200

    lsn_resp = admin_client.post("/api/lessons", json={"topic": "Baroque Chiaroscuro", "domain_key": "art"})
    assert lsn_resp.status_code == 200
    lsn = lsn_resp.json()["lesson"]
    assert lsn["title"] == "Baroque Chiaroscuro"
    assert len(agy_calls) == 1 and len(rest_calls) == 0

    deep_resp = admin_client.post(f"/api/lessons/{lsn['id']}/deepen", json={})
    assert deep_resp.status_code == 200
    assert any(s["heading"] == "Subscription Deep Section" for s in deep_resp.json()["lesson"]["sections"])
    assert len(agy_calls) == 2 and len(rest_calls) == 0

    # Quiz stays on direct REST API even for admin
    quiz_resp = admin_client.post(f"/api/lessons/{lsn['id']}/quiz")
    assert quiz_resp.status_code == 200
    assert len(agy_calls) == 2 and len(rest_calls) == 1

    # Admin lesson seamlessly falls back to REST API if agy fails
    fail_next_agy["flag"] = True
    fb_resp = admin_client.post("/api/lessons", json={"topic": "Fallback Test Topic", "domain_key": "art"})
    assert fb_resp.status_code == 200
    assert fb_resp.json()["lesson"]["title"] == "API Lesson"
    assert len(agy_calls) == 3 and len(rest_calls) == 2

    # Member session ALWAYS uses direct REST API (never touches agy)
    db = Database(admin_settings.db_path)
    member = db.upsert_user(email="member@example.com", name="Kid Member", picture="", role="member")
    signer = TokenSigner(admin_settings.app_secret_key)
    member_cookie = signer.sign_session(member["id"], "member@example.com", "member")
    member_client = TestClient(app, base_url="http://127.0.0.1:8190")
    member_client.cookies.set("learn_session", member_cookie)

    mem_lsn = member_client.post("/api/lessons", json={"topic": "Kid Topic", "domain_key": "art"})
    assert mem_lsn.status_code == 200
    assert len(agy_calls) == 3 and len(rest_calls) == 3

    mem_deep = member_client.post(f"/api/lessons/{mem_lsn.json()['lesson']['id']}/deepen", json={})
    assert mem_deep.status_code == 200
    assert len(agy_calls) == 3 and len(rest_calls) == 4

    # Verify usage_events auth_mode & est_usd accounting
    conn = sqlite3.connect(str(admin_settings.db_path))
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT workflow, auth_mode, est_usd FROM usage_events ORDER BY rowid ASC"
    ).fetchall()
    conn.close()
    summary = [(r["workflow"], r["auth_mode"], float(r["est_usd"])) for r in rows]
    assert summary[0] == ("lesson_generate", "subscription", 0.0)
    assert summary[1] == ("lesson_deepen", "subscription", 0.0)
    assert summary[2][0] == "quiz_generate" and summary[2][1] == "api_key"
    assert summary[3][0] == "lesson_generate" and summary[3][1] == "api_key"
    assert summary[4][0] == "lesson_generate" and summary[4][1] == "api_key"
    assert summary[5][0] == "lesson_deepen" and summary[5][1] == "api_key"


def test_agent_runner_parses_agy_stream_json_and_effort_flags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    import json as _json
    from dataclasses import replace

    import app.agent_runner as runner_mod
    from app.agent_runner import DockerAgyRunner

    cfg = replace(
        _make_settings(tmp_path),
        admin_auth_mode="antigravity",
        gemini_api_key="test-key-not-real",
    )
    runner = DockerAgyRunner(cfg)
    ws = tmp_path / "ws"
    ws.mkdir(parents=True, exist_ok=True)

    # Admin subscription tiered model should NOT pass redundant --effort
    cmd_admin, env_admin, mode_admin = runner._build_docker_cmd(
        container_name="test-admin",
        user_id="usr_1",
        user_role="admin",
        scope_id="thr_1",
        workspace_dir=ws,
        prompt="Hello",
        model="gemini-helium-medium",
        effort="medium",
    )
    assert mode_admin == "subscription"
    assert env_admin is None
    assert "--model" in cmd_admin and cmd_admin[cmd_admin.index("--model") + 1] == "gemini-helium-medium"
    assert "--effort" not in cmd_admin

    # Member API-key helium tiered model passes matching --effort tier
    cmd_mem, env_mem, mode_mem = runner._build_docker_cmd(
        container_name="test-mem",
        user_id="usr_2",
        user_role="member",
        scope_id="thr_2",
        workspace_dir=ws,
        prompt="Hello",
        model="gemini-helium-medium",
        effort="high",
    )
    try:
        assert mode_mem == "api_key"
        assert env_mem is not None and env_mem.is_file()
        assert "--effort" in cmd_mem and cmd_mem[cmd_mem.index("--effort") + 1] == "medium"
    finally:
        if env_mem and env_mem.exists():
            env_mem.unlink()

    # Verify modern agy stream-json parsing (event: init / step_update / result)
    stream_lines = [
        _json.dumps({"event": "init", "conversation_id": "conv_abc", "init": {"model": "gemini-helium-medium"}}),
        _json.dumps(
            {
                "event": "step_update",
                "step_update": {
                    "step_index": 1,
                    "step_type": "tool",
                    "tool_name": "write_file",
                    "state": "DONE",
                    "tool_info": {"parameters": {"Path": "artifacts/demo/index.html"}},
                },
            }
        ),
        _json.dumps(
            {
                "event": "step_update",
                "step_update": {
                    "step_index": 2,
                    "step_type": "agent_response",
                    "text_delta": "Built your interactive visual.\n",
                },
            }
        ),
        _json.dumps(
            {
                "event": "result",
                "result": {
                    "conversation_id": "conv_abc",
                    "status": "SUCCESS",
                    "response": "Built your interactive visual.",
                    "usage": {
                        "input_tokens": 5000,
                        "output_tokens": 800,
                        "cache_read_tokens": 200,
                        "total_tokens": 5800,
                    },
                },
            }
        ),
    ]

    class _FakeStream:
        def __init__(self, lines: list[bytes]) -> None:
            self._lines = list(lines)

        async def readline(self) -> bytes:
            return self._lines.pop(0) if self._lines else b""

        async def read(self, _n: int = -1) -> bytes:
            return b""

    class _FakeProc:
        returncode = 0

        def __init__(self) -> None:
            self.stdout = _FakeStream([(ln + "\n").encode("utf-8") for ln in stream_lines])
            self.stderr = _FakeStream([])

        async def wait(self) -> int:
            return 0

    async def _fake_exec(*_args: Any, **_kwargs: Any) -> _FakeProc:
        return _FakeProc()

    monkeypatch.setattr(runner_mod.asyncio, "create_subprocess_exec", _fake_exec)

    async def _collect() -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        async for ev in runner.stream_turn(
            user_id="usr_1",
            user_role="admin",
            scope_id="thr_1",
            workspace_dir=ws,
            prompt="Build visual",
            model="gemini-helium-medium",
            effort="medium",
        ):
            out.append(ev)
        return out

    events = asyncio.run(_collect())
    tool_events = [e for e in events if e["type"] in {"tool_end", "step"}]
    delta_events = [e for e in events if e["type"] in {"text_delta", "delta"}]
    done_events = [e for e in events if e["type"] == "done"]

    assert runner.enable_feedback is True
    assert len(tool_events) == 1
    tool_summary = tool_events[0].get("summary") or tool_events[0].get("step", {}).get("label", "")
    assert "write_file" in tool_summary
    assert "artifacts/demo/index.html" in tool_summary
    assert "".join(e["text"] for e in delta_events).strip() == "Built your interactive visual."
    assert len(done_events) == 1
    done = done_events[0]
    assert done["conversation_id"] == "conv_abc"
    assert done["model"] == "gemini-helium-medium"
    assert done["auth_mode"] == "subscription"
    assert done["usage"]["total_tokens"] == 5800
    assert done["usage"]["cached_tokens"] == 200


def test_card_draft_json_and_multimodal_autofill(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dataclasses import replace

    import app.learn_ai as learn_ai_mod
    from toolbox_core.gemini_extract import ExtractionError

    settings = replace(_make_settings(tmp_path), gemini_api_key="test-key-not-real")
    app = create_learn_app(settings)
    client = TestClient(app, base_url="http://127.0.0.1:8190")
    assert client.post("/api/auth/dev").status_code == 200

    # Create a lesson before monkeypatching call_gemini_json so only card drafting is captured
    lsn = client.post("/api/lessons", json={"topic": "Mannerism", "domain_key": "art"}).json()["lesson"]

    # 1. Existing JSON mode (lesson-section callers) remains unchanged
    json_calls: list[dict[str, Any]] = []

    def _fake_call_gemini_json(
        _settings: Settings,
        *,
        model: str,
        system_instruction: str,
        user_prompt: str,
        response_schema: dict[str, Any],
        **kwargs: Any,
    ) -> tuple[dict[str, Any], dict[str, int], str]:
        json_calls.append({"model": model, "prompt": user_prompt, "schema": response_schema})
        return (
            {
                "front": "What distinguishes Mannerist proportion from High Renaissance balance?",
                "back": "Deliberate elongation and artificial poise replace harmonious naturalism.",
                "hint": "Parmigianino",
            },
            {"input_tokens": 80, "output_tokens": 40, "total_tokens": 120},
            model,
        )

    monkeypatch.setattr(learn_ai_mod, "call_gemini_json", _fake_call_gemini_json)

    json_resp = client.post(
        "/api/cards/draft",
        json={
            "lesson_id": lsn["id"],
            "source_heading": "Elongation",
            "source_text": "Mannerist painters stretched limbs and twisted postures beyond classical harmony.",
        },
    )
    assert json_resp.status_code == 200
    json_body = json_resp.json()
    assert json_body["model_used"] == "gemini-helium"
    assert json_body["draft"]["front"].startswith("What distinguishes Mannerist")
    assert json_body["draft"]["back"].startswith("Deliberate elongation")
    assert json_body["draft"]["hint"] == "Parmigianino"
    assert len(json_calls) == 1

    # 2. Multipart text-only extraction via toolbox_core.gemini_extract.extract_structured_json
    extract_calls: list[dict[str, Any]] = []

    def _fake_extract_structured_json(**kwargs: Any) -> dict[str, Any]:
        extract_calls.append(kwargs)
        if kwargs.get("media_bytes"):
            return {
                "front": "What does the Rosetta Stone's trilingual decree record?",
                "back": "A 196 BCE priestly decree affirming Ptolemy V's royal cult in hieroglyphs, Demotic, and Greek.",
                "hint": "Memphis decree",
            }
        return {
            "front": "Why did Bretton Woods peg currencies to the US dollar?",
            "back": "The dollar was convertible to gold at $35/oz, anchoring postwar exchange rates without rigid gold transport.",
            "hint": "1944 gold-exchange standard",
        }

    monkeypatch.setattr(learn_ai_mod, "extract_structured_json", _fake_extract_structured_json)

    text_resp = client.post(
        "/api/cards/draft",
        data={"text": "In 1944, 44 nations pegged currencies to the gold-backed US dollar at Bretton Woods."},
    )
    assert text_resp.status_code == 200
    text_body = text_resp.json()
    assert text_body["model_used"] == "gemini-helium"
    assert "Bretton Woods" in text_body["draft"]["front"]
    assert "$35/oz" in text_body["draft"]["back"]
    assert text_body["draft"]["hint"] == "1944 gold-exchange standard"
    assert extract_calls[-1]["media_bytes"] is None
    assert extract_calls[-1]["model"] == "gemini-helium"
    assert "1944" in extract_calls[-1]["text"]

    # 3. Multipart image + text extraction
    fake_png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRfake-plaque-bytes"
    media_resp = client.post(
        "/api/cards/draft",
        data={"text": "Museum plaque from British Museum"},
        files={"file": ("rosetta-plaque.png", fake_png, "image/png")},
    )
    assert media_resp.status_code == 200
    media_body = media_resp.json()
    assert "Rosetta Stone" in media_body["draft"]["front"]
    assert "Ptolemy V" in media_body["draft"]["back"]
    assert media_body["draft"]["hint"] == "Memphis decree"
    assert extract_calls[-1]["media_bytes"] == fake_png
    assert extract_calls[-1]["mime_type"] == "image/png"
    assert extract_calls[-1]["filename"] == "rosetta-plaque.png"
    assert "Museum plaque" in extract_calls[-1]["text"]

    # 3b. Multipart image-only extraction (no text field)
    img_only_resp = client.post(
        "/api/cards/draft",
        files={"file": ("diagram.png", fake_png, "image/png")},
    )
    assert img_only_resp.status_code == 200
    assert "Rosetta Stone" in img_only_resp.json()["draft"]["front"]
    assert extract_calls[-1]["media_bytes"] == fake_png
    assert extract_calls[-1]["text"] == ""

    # 4. Empty multipart input returns 400 (whitespace text, and 0-byte upload)
    empty_resp = client.post("/api/cards/draft", data={"text": "   "})
    assert empty_resp.status_code == 400

    empty_file_resp = client.post(
        "/api/cards/draft",
        files={"file": ("empty.png", b"", "image/png")},
    )
    assert empty_file_resp.status_code == 400

    # 5. ExtractionError status_code and detail propagate cleanly as HTTPException
    def _raise_rate_limit(**_kwargs: Any) -> dict[str, Any]:
        raise ExtractionError("Gemini rate limit exceeded.", status_code=429)

    monkeypatch.setattr(learn_ai_mod, "extract_structured_json", _raise_rate_limit)
    err_429 = client.post("/api/cards/draft", data={"text": "Noether's theorem"})
    assert err_429.status_code == 429
    assert err_429.json()["detail"] == "Gemini rate limit exceeded."

    def _raise_too_large(**_kwargs: Any) -> dict[str, Any]:
        raise ExtractionError("File is too large for extraction (12 MiB max).", status_code=413)

    monkeypatch.setattr(learn_ai_mod, "extract_structured_json", _raise_too_large)
    err_413 = client.post(
        "/api/cards/draft",
        files={"file": ("huge.pdf", b"%PDF-1.4...", "application/pdf")},
    )
    assert err_413.status_code == 413
    assert "12 MiB" in err_413.json()["detail"]


def test_learn_artifact_symlink_escape_and_https_csp(tmp_path: Path) -> None:
    from dataclasses import replace

    https_settings = replace(_make_settings(tmp_path), app_origin="https://learn.example.com")
    signer = TokenSigner(https_settings.app_secret_key)
    lesson_dir = https_settings.lesson_dir("usr_1", "lsn_1")

    outside = tmp_path / "host-secret.txt"
    outside.write_text("SECRET_OUTSIDE", encoding="utf-8")

    # Directory whose index.html symlinks outside the lesson workspace
    escape_dir = lesson_dir / "artifacts" / "escape-visual"
    escape_dir.mkdir(parents=True, exist_ok=True)
    (escape_dir / "index.html").symlink_to(outside)

    # Normal artifact verifies hardened HTTPS CSP (no localhost frame-ancestors)
    ok_dir = lesson_dir / "artifacts" / "good-visual"
    ok_dir.mkdir(parents=True, exist_ok=True)
    (ok_dir / "index.html").write_text("<html><body><h1>Safe</h1></body></html>", encoding="utf-8")

    tok = signer.sign_artifact_scope("usr_1", "lsn_1")
    art_client = TestClient(create_artifact_app(https_settings))

    assert art_client.get(f"/learn/p/{tok}/artifacts/escape-visual").status_code == 403
    assert art_client.get(f"/learn/p/{tok}/artifacts/escape-visual/index.html").status_code == 403

    ok = art_client.get(f"/learn/p/{tok}/artifacts/good-visual")
    assert ok.status_code == 200
    csp = ok.headers["content-security-policy"]
    assert "form-action 'none'" in csp
    assert "base-uri 'self'" in csp
    assert "frame-ancestors https://learn.example.com;" in csp
    assert "127.0.0.1:8190" not in csp
    assert "localhost:8190" not in csp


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


def test_learn_share_skips_nested_symlinks_and_supports_revocation(tmp_path: Path) -> None:
    from dataclasses import replace

    from app.db import Database

    settings = replace(
        _make_settings(tmp_path),
        member_emails=frozenset({"member@example.com", "kid2@example.com"}),
    )
    app = create_learn_app(settings)
    signer = TokenSigner(settings.app_secret_key)
    db = Database(settings.db_path)

    owner_client = TestClient(app, base_url="http://127.0.0.1:8190")
    assert owner_client.post("/api/auth/dev").status_code == 200
    owner_user = owner_client.get("/api/auth/me").json()["user"]

    member = db.upsert_user(email="member@example.com", name="Member", role="member")
    member_client = TestClient(app, base_url="http://127.0.0.1:8190")
    member_client.cookies.set(signer.cookie_name, signer.sign({"uid": member["id"], "email": "member@example.com"}))

    lsn = owner_client.post("/api/lessons", json={"topic": "Symlink Safety", "domain_key": "tech"}).json()["lesson"]
    lsn_dir = settings.lesson_dir(owner_user["id"], lsn["id"])
    nested_dir = lsn_dir / "artifacts" / "demo-art" / "assets"
    nested_dir.mkdir(parents=True, exist_ok=True)
    (lsn_dir / "artifacts" / "demo-art" / "index.html").write_text("<h1>Demo</h1>", encoding="utf-8")
    (nested_dir / "safe.txt").write_text("safe-content", encoding="utf-8")

    host_secret = tmp_path / "outside-host.txt"
    host_secret.write_text("DO_NOT_COPY", encoding="utf-8")
    (nested_dir / "leak.txt").symlink_to(host_secret)

    # 1. Share copy skips nested symlink while copying safe nested files
    share = owner_client.post(
        f"/api/lessons/{lsn['id']}/share",
        json={"recipient_emails": ["member@example.com"], "note": "Check demo"},
    ).json()["share"]
    opened = member_client.post(f"/api/shares/{share['id']}/open")
    assert opened.status_code == 200
    cloned_id = opened.json()["lesson"]["id"]
    cloned_assets = settings.lesson_dir(member["id"], cloned_id) / "artifacts" / "demo-art" / "assets"
    assert (cloned_assets / "safe.txt").read_text(encoding="utf-8") == "safe-content"
    assert not (cloned_assets / "leak.txt").exists()

    # 2. Share revocation deletes the share, removes inbox entry, blocks future opens, preserves prior clones
    share_to_revoke = owner_client.post(
        f"/api/lessons/{lsn['id']}/share",
        json={"recipient_emails": ["member@example.com"], "note": "Will revoke"},
    ).json()["share"]
    assert len(member_client.get("/api/shares/inbox").json()["shares"]) == 1

    # Non-owner cannot revoke
    assert member_client.delete(f"/api/lessons/{lsn['id']}/shares/{share_to_revoke['id']}").status_code == 404
    # Owner revokes successfully
    rev = owner_client.delete(f"/api/lessons/{lsn['id']}/shares/{share_to_revoke['id']}")
    assert rev.status_code == 200
    assert rev.json() == {"ok": True}
    assert member_client.get("/api/shares/inbox").json()["shares"] == []
    assert member_client.post(f"/api/shares/{share_to_revoke['id']}/open").status_code == 404
    # Previously cloned lesson still exists
    assert member_client.get(f"/api/lessons/{cloned_id}").status_code == 200





