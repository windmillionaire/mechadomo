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
