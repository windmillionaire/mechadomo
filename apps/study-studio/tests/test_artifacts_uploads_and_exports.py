"""Artifact isolation, symlink safety, uploads, pinning, full-text search, and export tests."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from conftest import (
    CSRF_HEADERS,
    FakeAgentRunner,
    Image,
    auth_cookie,
    make_jpeg,
    make_settings,
)
from fastapi.testclient import TestClient

import toolbox_core.tz as tz_mod
from app.artifact_auth import ArtifactTokenSigner
from app.artifact_server import create_artifact_app
from app.db import Database, current_month_prefix
from app.main import create_studio_app
from app.practice_tests import finalize_generated_test, finalize_graded_test
from toolbox_core.artifact_server import ScopedArtifactTokenSigner


def test_uploads_streaming_turn_artifacts_and_preview_isolation(tmp_path: Path, monkeypatch) -> None:
    import app.routes.uploads as study_uploads_route

    settings = make_settings(tmp_path, member_limit=2000)
    runner = FakeAgentRunner()
    studio_client = TestClient(create_studio_app(settings, runner=runner))
    artifact_client = TestClient(create_artifact_app(settings))

    db = Database(settings.db_path)
    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    cookies = auth_cookie(settings, son)

    topic_id = studio_client.post(
        "/api/topics",
        json={"title": "Exam 2"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    ).json()["topic"]["id"]

    bad = studio_client.post(
        f"/api/topics/{topic_id}/uploads",
        files=[("files", ("bad.exe", b"mz", "application/octet-stream"))],
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    assert bad.status_code == 400

    # Oversized multipart upload returns 413 cleanly (both upfront Content-Length and streaming body cap)
    oversized = studio_client.post(
        f"/api/topics/{topic_id}/uploads",
        headers={
            **CSRF_HEADERS,
            "Content-Type": "multipart/form-data; boundary=----tbcap",
            "Content-Length": str(100 * 1024 * 1024),
        },
        content=b"",
        cookies=cookies,
    )
    assert oversized.status_code == 413
    with monkeypatch.context() as mp:
        mp.setattr(study_uploads_route, "MAX_UPLOAD_BYTES", 64)
        oversized_stream = studio_client.post(
            f"/api/topics/{topic_id}/uploads",
            files=[("files", ("too-big.txt", b"x" * 256, "text/plain"))],
            cookies=cookies,
            headers=CSRF_HEADERS,
        )
        assert oversized_stream.status_code == 413

    big_jpg = make_jpeg(3200, 1800)
    up = studio_client.post(
        f"/api/topics/{topic_id}/uploads",
        files=[("files", ("../../Exam Page 1.jpg", big_jpg, "image/jpeg"))],
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    assert up.status_code == 200
    uploaded_name = up.json()["uploads"][0]["filename"]
    assert "/" not in uploaded_name and ".." not in uploaded_name

    saved_path = settings.users_dir / son["id"] / "topics" / topic_id / "uploads" / uploaded_name
    if Image is not None:
        with Image.open(saved_path) as im:
            assert max(im.size) <= 2400
    else:
        assert saved_path.is_file() and saved_path.stat().st_size > 0

    turn_resp = studio_client.post(
        f"/api/topics/{topic_id}/turns",
        json={"prompt": "Review this test with me", "attachments": [uploaded_name]},
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    assert turn_resp.status_code == 200
    body = turn_resp.text
    assert "event: done" in body
    assert "Exam Review" in body
    assert len(runner.calls) == 1
    assert f"uploads/{uploaded_name}" in runner.calls[0]["prompt"]
    assert runner.calls[0]["user_role"] == "member"

    detail = studio_client.get(f"/api/topics/{topic_id}", cookies=cookies).json()
    assert detail["topic"]["agy_conversation_id"] == "conv-123"
    assert len(detail["artifacts"]) == 1
    art_path = detail["artifacts"][0]["path"]
    token = detail["artifact_token"]

    preview = artifact_client.get(f"/p/{token}/{art_path}")
    assert preview.status_code == 200
    assert "<h1>Exam Review</h1>" in preview.text
    assert "study-studio:print" in preview.text
    assert preview.headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors https://study.example.com" in preview.headers["content-security-policy"]

    img_preview = artifact_client.get(f"/p/{token}/uploads/{uploaded_name}")
    assert img_preview.status_code == 200

    assert artifact_client.get(f"/p/{token}/AGENTS.md").status_code == 403
    assert artifact_client.get(f"/p/{token}/artifacts/../../AGENTS.md").status_code in {400, 403, 404}
    assert artifact_client.get(f"/p/invalid-token/{art_path}").status_code == 403

    assert settings.activity_touch_path.exists()

    r2 = studio_client.post(
        f"/api/topics/{topic_id}/turns",
        json={"prompt": "Follow up", "artifact_context": "Preset: Asymptote (1/x^2), quiz score 2/3"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    assert r2.status_code == 200
    assert "[Current study tool state: Preset: Asymptote (1/x^2), quiz score 2/3]" in runner.calls[1]["prompt"]
    r3 = studio_client.post(
        f"/api/topics/{topic_id}/turns",
        json={"prompt": "Over budget"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    assert r3.status_code == 429


def test_delete_artifact_and_practice_test_ownership_and_path_safety(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    app = create_studio_app(settings, runner=FakeAgentRunner())
    client = TestClient(app)
    db = Database(settings.db_path)

    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    daughter = db.upsert_user(email="daughter@example.com", name="Daughter", role="member")
    son_cookies = auth_cookie(settings, son)
    daughter_cookies = auth_cookie(settings, daughter)

    topic_id = client.post(
        "/api/topics",
        json={"title": "Linear Algebra"},
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    ).json()["topic"]["id"]
    topic_dir = settings.users_dir / son["id"] / "topics" / topic_id
    art_dir = topic_dir / "artifacts"

    # Seed directory artifact, single-file HTML artifact, and practice test
    guide_dir = art_dir / "eigen-guide"
    guide_dir.mkdir(parents=True, exist_ok=True)
    (guide_dir / "index.html").write_text("<h1>Eigenvalues</h1>", encoding="utf-8")
    (guide_dir / "meta.json").write_text(json.dumps({"title": "Eigen Guide", "kind": "study-guide"}), encoding="utf-8")
    (art_dir / "cheatsheet.html").write_text("<h1>Sheet</h1>", encoding="utf-8")

    pt_dir = art_dir / "practice-test-1"
    pt_dir.mkdir(parents=True, exist_ok=True)
    (pt_dir / "index.html").write_text("<h1>Test 1</h1>", encoding="utf-8")
    (pt_dir / "meta.json").write_text(json.dumps({"title": "Practice Test 1", "kind": "practice-test"}), encoding="utf-8")

    # Cross-origin CSRF rejected
    assert (
        client.delete(
            f"/api/topics/{topic_id}/artifacts/eigen-guide",
            cookies=son_cookies,
            headers={"Origin": "https://evil.example.com"},
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/api/topics/{topic_id}/artifacts/eigen-guide",
            cookies=son_cookies,
            headers={"Sec-Fetch-Site": "cross-site"},
        ).status_code
        == 403
    )

    # Other user cannot delete artifacts or practice tests
    assert (
        client.delete(
            f"/api/topics/{topic_id}/artifacts/eigen-guide",
            cookies=daughter_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/topics/{topic_id}/artifacts/practice-test-1",
            cookies=daughter_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 404
    )

    # Legacy duplicate practice-tests delete route is removed (STUDY-6)
    assert (
        client.delete(
            f"/api/topics/{topic_id}/practice-tests/practice-test-1",
            cookies=son_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 404
    )

    # Invalid slugs / path traversal rejected
    assert (
        client.delete(
            f"/api/topics/{topic_id}/artifacts/.hidden",
            cookies=son_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 400
    )
    assert (
        client.delete(
            f"/api/topics/{topic_id}/artifacts/foo..bar",
            cookies=son_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 400
    )

    # Owner deletes directory artifact, single HTML artifact, and practice test via unified /artifacts/{slug}
    del_guide = client.delete(
        f"/api/topics/{topic_id}/artifacts/eigen-guide",
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    )
    assert del_guide.status_code == 200
    assert not guide_dir.exists()
    assert {a["slug"] for a in del_guide.json()["artifacts"]} == {"cheatsheet", "practice-test-1"}

    del_sheet = client.delete(
        f"/api/topics/{topic_id}/artifacts/cheatsheet",
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    )
    assert del_sheet.status_code == 200
    assert not (art_dir / "cheatsheet.html").exists()

    del_pt = client.delete(
        f"/api/topics/{topic_id}/artifacts/practice-test-1",
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    )
    assert del_pt.status_code == 200
    assert not pt_dir.exists()
    assert del_pt.json()["artifacts"] == []

    # Deleting again returns 404
    assert (
        client.delete(
            f"/api/topics/{topic_id}/artifacts/practice-test-1",
            cookies=son_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 404
    )


def test_topic_markdown_export_user_export_and_usage_month_csv(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    app = create_studio_app(settings, runner=FakeAgentRunner())
    client = TestClient(app)
    db = Database(settings.db_path)

    admin = db.upsert_user(email="admin@example.com", name="Admin", role="admin")
    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    daughter = db.upsert_user(email="daughter@example.com", name="Daughter", role="member")

    son_topic = client.post(
        "/api/topics",
        json={"title": "Organic Chem", "description": "Chapters 4-6 mechanisms", "level": "college"},
        cookies=auth_cookie(settings, son),
        headers=CSRF_HEADERS,
    ).json()["topic"]
    daughter_topic = client.post(
        "/api/topics",
        json={"title": "World History"},
        cookies=auth_cookie(settings, daughter),
        headers=CSRF_HEADERS,
    ).json()["topic"]

    # Stream one turn so transcript & usage exist
    turn_res = client.post(
        f"/api/topics/{son_topic['id']}/turns",
        json={"prompt": "Explain SN1 vs SN2 reactions"},
        cookies=auth_cookie(settings, son),
        headers=CSRF_HEADERS,
    )
    assert turn_res.status_code == 200
    assert '"model":' in turn_res.text

    # Unauthenticated blocked
    assert client.get(f"/api/topics/{son_topic['id']}/export").status_code == 401
    assert client.get("/api/export").status_code == 401
    assert client.get("/api/usage?format=csv").status_code == 401

    # Legacy orphaned usage aliases & export route are removed (STUDY-6)
    for dead_path in ("/api/usage/export", "/api/usage/summary", "/api/admin/usage"):
        assert client.get(dead_path, cookies=auth_cookie(settings, admin)).status_code == 404

    # Cross-user isolation on topic export
    assert (
        client.get(
            f"/api/topics/{son_topic['id']}/export",
            cookies=auth_cookie(settings, daughter),
        ).status_code
        == 404
    )

    # Markdown transcript export
    md_res = client.get(
        f"/api/topics/{son_topic['id']}/export?format=md",
        cookies=auth_cookie(settings, son),
    )
    assert md_res.status_code == 200
    assert "text/markdown" in md_res.headers["content-type"]
    assert md_res.headers["cache-control"] == "no-store"
    assert 'attachment; filename="study-organic-chem-' in md_res.headers["content-disposition"]
    assert "# Organic Chem" in md_res.text
    assert "Chapters 4-6 mechanisms" in md_res.text
    assert "Explain SN1 vs SN2 reactions" in md_res.text
    assert "Problem 2" in md_res.text

    # User-scoped JSON export contains only caller's topics
    export_res = client.get("/api/export?format=json", cookies=auth_cookie(settings, son))
    assert export_res.status_code == 200
    assert export_res.headers["cache-control"] == "no-store"
    env = export_res.json()
    assert env["schema_version"] == 1
    assert env["app"] == "study"
    assert env["user"]["email"] == "son@example.com"
    exported_ids = [t["id"] for t in env["data"]["topics"]]
    assert son_topic["id"] in exported_ids
    assert daughter_topic["id"] not in exported_ids

    # Admin usage month selector & canonical CSV export via /api/usage?format=csv
    month = current_month_prefix()
    assert client.get("/api/usage?format=csv", cookies=auth_cookie(settings, son)).status_code == 403
    assert client.get("/api/usage?month=bad", cookies=auth_cookie(settings, admin)).status_code == 400
    assert client.get("/api/usage?format=csv&month=bad", cookies=auth_cookie(settings, admin)).status_code == 400

    summary = client.get(f"/api/usage?month={month}", cookies=auth_cookie(settings, admin)).json()
    assert summary["month"] == month
    assert summary["supported"] is True
    assert summary["app"] is not None
    assert any(row["email"] == "son@example.com" for row in summary["app"]["by_user"])

    csv_res = client.get(f"/api/usage?format=csv&month={month}", cookies=auth_cookie(settings, admin))
    assert csv_res.status_code == 200
    assert "text/csv" in csv_res.headers["content-type"]
    assert f'filename="study-usage-{month}.csv"' in csv_res.headers["content-disposition"]
    assert "month,email,total_tokens,cost_usd,calls" in csv_res.text
    assert f"{month},son@example.com," in csv_res.text


def test_st5_pin_turns_export_pinned_and_isolation(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    client = TestClient(create_studio_app(settings, runner=FakeAgentRunner()))
    db = Database(settings.db_path)

    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    daughter = db.upsert_user(email="daughter@example.com", name="Daughter", role="member")
    son_cookies = auth_cookie(settings, son)
    daughter_cookies = auth_cookie(settings, daughter)

    topic_id = client.post(
        "/api/topics",
        json={"title": "Probability"},
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    ).json()["topic"]["id"]

    # Create 2 turns
    assert (
        client.post(
            f"/api/topics/{topic_id}/turns",
            json={"prompt": "State Bayes theorem"},
            cookies=son_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/topics/{topic_id}/turns",
            json={"prompt": "Explain variance"},
            cookies=son_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )

    turns = client.get(f"/api/topics/{topic_id}", cookies=son_cookies).json()["turns"]
    assert len(turns) == 2
    assert all(t["is_pinned"] is False for t in turns)
    t1_id, t2_id = turns[0]["id"], turns[1]["id"]

    # CSRF & cross-user isolation checks
    assert (
        client.patch(
            f"/api/topics/{topic_id}/turns/{t1_id}",
            json={"is_pinned": True},
            cookies=son_cookies,
            headers={"Origin": "https://evil.example.com"},
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/topics/{topic_id}/turns/{t1_id}",
            json={"is_pinned": True},
            cookies=daughter_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/topics/{topic_id}/turns/nonexistent",
            json={"is_pinned": True},
            cookies=son_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 404
    )

    # Pin turn 1
    pinned_res = client.patch(
        f"/api/topics/{topic_id}/turns/{t1_id}",
        json={"is_pinned": True},
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    )
    assert pinned_res.status_code == 200
    assert pinned_res.json()["turn"]["is_pinned"] is True

    # Export pinned_only=1 markdown includes turn 1 and omits turn 2
    pinned_md = client.get(
        f"/api/topics/{topic_id}/export?format=md&pinned_only=1",
        cookies=son_cookies,
    )
    assert pinned_md.status_code == 200
    assert "-pinned-" in pinned_md.headers["content-disposition"]
    assert "Pinned Cheat Sheet" in pinned_md.text
    assert "State Bayes theorem" in pinned_md.text
    assert "Explain variance" not in pinned_md.text

    # Export pinned_only=1 JSON includes only pinned turn
    pinned_json = client.get(
        f"/api/topics/{topic_id}/export?format=json&pinned_only=1",
        cookies=son_cookies,
    )
    assert pinned_json.status_code == 200
    pj = pinned_json.json()
    assert pj["pinned_only"] is True
    assert [t["id"] for t in pj["data"]["turns"]] == [t1_id]

    # Cross-user export blocked
    assert (
        client.get(
            f"/api/topics/{topic_id}/export?format=md&pinned_only=1",
            cookies=daughter_cookies,
        ).status_code
        == 404
    )

    # Unpin turn 1
    unpin_res = client.patch(
        f"/api/topics/{topic_id}/turns/{t1_id}",
        json={"is_pinned": False},
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    )
    assert unpin_res.status_code == 200
    assert unpin_res.json()["turn"]["is_pinned"] is False
    assert t2_id != t1_id


def test_st6_full_text_search_and_st7_upload_download_isolation(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    client = TestClient(create_studio_app(settings, runner=FakeAgentRunner()))
    db = Database(settings.db_path)

    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    daughter = db.upsert_user(email="daughter@example.com", name="Daughter", role="member")
    son_cookies = auth_cookie(settings, son)
    daughter_cookies = auth_cookie(settings, daughter)

    son_topic = client.post(
        "/api/topics",
        json={"title": "Exam 2 Review", "description": "Linear algebra eigenvectors"},
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    ).json()["topic"]
    daughter_topic = client.post(
        "/api/topics",
        json={"title": "Daughter Private Notes", "description": "Secret Bayes proof"},
        cookies=daughter_cookies,
        headers=CSRF_HEADERS,
    ).json()["topic"]

    # Add turns and uploads for both users
    assert (
        client.post(
            f"/api/topics/{son_topic['id']}/turns",
            json={"prompt": "Walk through Bayes_theorem 100% step by step"},
            cookies=son_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/topics/{daughter_topic['id']}/turns",
            json={"prompt": "Private Bayes derivation for daughter"},
            cookies=daughter_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )

    up_son = client.post(
        f"/api/topics/{son_topic['id']}/uploads",
        files=[("files", ("lab3_bayes_notes.txt", b"Bayes lab content", "text/plain"))],
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    )
    assert up_son.status_code == 200
    son_upload = up_son.json()["uploads"][0]

    # Unauthenticated search blocked
    assert client.get("/api/search?q=Bayes").status_code == 401

    # Short query (<2 chars) returns empty safely
    short_res = client.get("/api/search?q=B", cookies=son_cookies)
    assert short_res.status_code == 200
    assert short_res.json() == {"query": "B", "topics": [], "turns": [], "uploads": []}

    # Search finds son's turn and upload, never leaks daughter's topic or turn
    res = client.get("/api/search?q=Bayes", cookies=son_cookies)
    assert res.status_code == 200
    data = res.json()
    assert data["topics"] == []
    assert len(data["turns"]) == 1
    assert data["turns"][0]["topic_id"] == son_topic["id"]
    assert "Bayes" in data["turns"][0]["snippet"]
    assert len(data["uploads"]) == 1
    assert data["uploads"][0]["filename"] == son_upload["filename"]
    assert all(t["topic_id"] != daughter_topic["id"] for t in data["turns"])

    # LIKE wildcards (% and _) are escaped literally
    pct_res = client.get("/api/search?q=100%25", cookies=son_cookies)
    assert pct_res.status_code == 200
    assert len(pct_res.json()["turns"]) == 1
    underscore_miss = client.get("/api/search?q=BayesXtheorem", cookies=son_cookies)
    assert underscore_miss.status_code == 200
    assert underscore_miss.json()["turns"] == []

    # Topic description search works
    desc_res = client.get("/api/search?q=eigenvectors", cookies=son_cookies).json()
    assert len(desc_res["topics"]) == 1
    assert desc_res["topics"][0]["id"] == son_topic["id"]

    # St7: Authenticated same-origin upload download & cross-user 404 isolation
    dl_ok = client.get(
        f"/api/topics/{son_topic['id']}/uploads/{son_upload['id']}/download",
        cookies=son_cookies,
    )
    assert dl_ok.status_code == 200
    assert dl_ok.content == b"Bayes lab content"
    assert "attachment;" in dl_ok.headers["content-disposition"]
    assert dl_ok.headers["cache-control"] == "no-store"
    assert dl_ok.headers["x-content-type-options"] == "nosniff"

    assert (
        client.get(
            f"/api/topics/{son_topic['id']}/uploads/{son_upload['id']}/download",
            cookies=daughter_cookies,
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/topics/{son_topic['id']}/uploads/{son_upload['id']}/download",
        ).status_code
        == 401
    )


def test_export_filenames_honor_client_timezone(tmp_path: Path, monkeypatch) -> None:
    """At 01:30 UTC Dec 25, America/Los_Angeles export filenames use Dec 24."""
    fixed_utc = datetime(2026, 12, 25, 1, 30, 0, tzinfo=UTC)
    monkeypatch.setattr(
        tz_mod,
        "now_in_tz",
        lambda tz_name: fixed_utc.astimezone(ZoneInfo(tz_mod.validate_tz(tz_name) or "UTC")),
    )

    settings = make_settings(tmp_path)
    app = create_studio_app(settings, runner=FakeAgentRunner())
    client = TestClient(app)
    db = Database(settings.db_path)
    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    cookies = auth_cookie(settings, son)
    cookies["toolbox_tz"] = "America/Los_Angeles"
    client.cookies.update(cookies)

    exp = client.get("/api/export?format=json")
    assert exp.status_code == 200
    assert "study-export-2026-12-24.json" in exp.headers.get("Content-Disposition", "")


def test_artifact_server_symlink_escape_practice_test_json_and_csp(tmp_path: Path) -> None:
    https_settings = make_settings(tmp_path, study_origin="https://study.example.com")
    signer = ArtifactTokenSigner(https_settings.app_secret_key)
    assert isinstance(signer, ScopedArtifactTokenSigner)
    token = signer.sign_artifact_scope("usr_1", "top_1")
    topic_root = https_settings.users_dir / "usr_1" / "topics" / "top_1"
    (topic_root / "artifacts").mkdir(parents=True, exist_ok=True)
    (topic_root / "uploads").mkdir(parents=True, exist_ok=True)
    (topic_root / "AGENTS.md").write_text("internal instructions", encoding="utf-8")
    (topic_root / "_study_state.json").write_text('{"open_mistakes":[]}', encoding="utf-8")
    (topic_root / "uploads" / "work.jpg").write_bytes(make_jpeg(64, 64))

    # Secret file outside topic workspace
    outside_secret = tmp_path / "host-secret.txt"
    outside_secret.write_text("TOP_SECRET_HOST_DATA", encoding="utf-8")

    # Directory whose index.html is a symlink escaping outside topic_root
    escape_dir = topic_root / "artifacts" / "escape-dir"
    escape_dir.mkdir(parents=True, exist_ok=True)
    (escape_dir / "index.html").symlink_to(outside_secret)

    # Directory whose index.html symlinks to AGENTS.md outside artifacts/
    agents_dir = topic_root / "artifacts" / "agents-escape"
    agents_dir.mkdir(parents=True, exist_ok=True)
    (agents_dir / "index.html").symlink_to(topic_root / "AGENTS.md")

    # Practice test directory with answer-key JSON files
    pt_dir = topic_root / "artifacts" / "practice-test-1"
    pt_dir.mkdir(parents=True, exist_ok=True)
    (pt_dir / "test.json").write_text(
        json.dumps(
            {
                "title": "Practice Test 1",
                "questions": [
                    {
                        "id": "q1",
                        "type": "short_answer",
                        "points": 10,
                        "prompt": "What is 2+2?",
                        "answer_key": "SECRET_ANSWER_4",
                        "rubric": "SECRET_RUBRIC",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (pt_dir / "submission.json").write_text(json.dumps({"answers": {}}), encoding="utf-8")
    (pt_dir / "index.html").write_text("<html><body>placeholder</body></html>", encoding="utf-8")

    art_client = TestClient(create_artifact_app(https_settings))

    # Directory-index symlink escapes MUST return 403
    assert art_client.get(f"/p/{token}/artifacts/escape-dir").status_code == 403
    assert art_client.get(f"/p/{token}/artifacts/escape-dir/index.html").status_code == 403
    assert art_client.get(f"/p/{token}/artifacts/agents-escape").status_code == 403

    # Practice-test index.html (ungraded) hides answer keys and serves hardened HTTPS CSP
    ok = art_client.get(f"/p/{token}/artifacts/practice-test-1")
    assert ok.status_code == 200
    assert "SECRET_ANSWER_4" not in ok.text
    csp = ok.headers["content-security-policy"]
    assert "form-action 'none'" in csp
    assert "base-uri 'self'" in csp
    assert "frame-ancestors https://study.example.com;" in csp
    assert "127.0.0.1:8080" not in csp
    assert "localhost:8080" not in csp

    # Practice-test internal JSON files and root workspace metadata MUST NOT be served directly (403)
    assert art_client.get(f"/p/{token}/_study_state.json").status_code == 403
    (pt_dir / "results.json").write_text(json.dumps({"percent": 100}), encoding="utf-8")
    for blocked_name in ("test.json", "submission.json", "results.json"):
        blocked = art_client.get(f"/p/{token}/artifacts/practice-test-1/{blocked_name}")
        assert blocked.status_code == 403
        assert "SECRET_ANSWER_4" not in blocked.text

    # Embedded image wrapper (?embed=true) renders responsive HTML via toolbox_core.artifact_server
    embed_img = art_client.get(f"/p/{token}/uploads/work.jpg?embed=1")
    assert embed_img.status_code == 200
    assert "text/html" in embed_img.headers["content-type"]
    assert '<img src="work.jpg"' in embed_img.text

    # HTTP mode includes local dev ancestors
    http_settings = make_settings(tmp_path / "http", study_origin="http://127.0.0.1:8080")
    http_signer = ArtifactTokenSigner(http_settings.app_secret_key)
    http_tok = http_signer.sign_artifact_scope("usr_1", "top_1")
    http_art = http_settings.users_dir / "usr_1" / "topics" / "top_1" / "artifacts" / "demo"
    http_art.mkdir(parents=True, exist_ok=True)
    (http_art / "index.html").write_text("<h1>Demo</h1>", encoding="utf-8")
    http_resp = TestClient(create_artifact_app(http_settings)).get(f"/p/{http_tok}/artifacts/demo")
    assert http_resp.status_code == 200
    http_csp = http_resp.headers["content-security-policy"]
    assert "http://127.0.0.1:8080" in http_csp
    assert "http://localhost:8080" in http_csp


def test_study5_exports_include_mistake_notes_and_topic_notes(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    client = TestClient(create_studio_app(settings, runner=FakeAgentRunner()))
    db = Database(settings.db_path)

    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    cookies = auth_cookie(settings, son)

    topic_id = client.post(
        "/api/topics",
        json={"title": "AP Calculus Unit 4", "description": "Optimization & implicit diff"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    ).json()["topic"]["id"]

    # Add per-topic Tutor Rules & Rubric notes
    assert (
        client.put(
            f"/api/topics/{topic_id}/notes",
            json={"notes": "Always justify extrema with second derivative test."},
            cookies=cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )

    # Create two turns and pin only turn 1
    assert (
        client.post(
            f"/api/topics/{topic_id}/turns",
            json={"prompt": "Summarize Product Rule"},
            cookies=cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/topics/{topic_id}/turns",
            json={"prompt": "Extra unpinned drill"},
            cookies=cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )
    turns = client.get(f"/api/topics/{topic_id}", cookies=cookies).json()["turns"]
    assert (
        client.patch(
            f"/api/topics/{topic_id}/turns/{turns[0]['id']}",
            json={"is_pinned": True},
            cookies=cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )

    # Seed a graded practice test with one open mistake and one cleared mistake
    topic_dir = settings.users_dir / son["id"] / "topics" / topic_id
    pt_dir = topic_dir / "artifacts" / "practice-test-1"
    pt_dir.mkdir(parents=True, exist_ok=True)
    (pt_dir / "test.json").write_text(
        json.dumps({
            "title": "Practice Test 1: Derivatives",
            "questions": [
                {"id": "q1", "type": "short_answer", "points": 10, "topic_tag": "Implicit Diff", "prompt": "Find dy/dx"},
                {"id": "q2", "type": "short_answer", "points": 10, "topic_tag": "Chain Rule", "prompt": "Find d/dx sin(x^2)"},
            ],
        }),
        encoding="utf-8",
    )
    finalize_generated_test(topic_dir, "practice-test-1", 1)
    (pt_dir / "results.json").write_text(
        json.dumps({
            "summary": "Review implicit sign tracking.",
            "focus_areas": ["Implicit Diff"],
            "questions": [
                {"id": "q1", "earned_points": 5, "max_points": 10, "status": "partial", "feedback": "Sign flip"},
                {"id": "q2", "earned_points": 0, "max_points": 10, "status": "incorrect", "feedback": "Missed 2x"},
            ],
        }),
        encoding="utf-8",
    )
    finalize_graded_test(topic_dir, "practice-test-1")

    db.upsert_mistake_note(
        topic_id,
        "practice-test-1",
        "q1",
        cause="slip",
        prevention_note="Isolate dy/dx terms before moving constants across equals.",
        status="open",
    )
    db.upsert_mistake_note(
        topic_id,
        "practice-test-1",
        "q2",
        cause="concept",
        prevention_note="Multiply by inner derivative.",
        status="cleared",
    )

    # Pinned Study Sheet Markdown export includes pinned turn, topic_notes, and ONLY open Error Log rules
    pinned_md = client.get(f"/api/topics/{topic_id}/export?format=md&pinned_only=1", cookies=cookies)
    assert pinned_md.status_code == 200
    assert "## Tutor Rules & Rubric" in pinned_md.text
    assert "Always justify extrema with second derivative test." in pinned_md.text
    assert "## Error Log — Next-Time Rules" in pinned_md.text
    assert "Isolate dy/dx terms before moving constants across equals." in pinned_md.text
    assert "Multiply by inner derivative." not in pinned_md.text
    assert "Summarize Product Rule" in pinned_md.text
    assert "Extra unpinned drill" not in pinned_md.text

    # Pinned Study Sheet JSON export includes topic_notes and ONLY open mistake_notes
    pinned_json = client.get(f"/api/topics/{topic_id}/export?format=json&pinned_only=1", cookies=cookies).json()
    assert pinned_json["data"]["topic_notes"] == "Always justify extrema with second derivative test."
    assert len(pinned_json["data"]["mistake_notes"]) == 1
    assert pinned_json["data"]["mistake_notes"][0]["question_id"] == "q1"
    assert pinned_json["data"]["mistake_notes"][0]["prevention_note"] == (
        "Isolate dy/dx terms before moving constants across equals."
    )

    # Full topic export (MD & JSON) includes BOTH open and cleared mistakes plus topic_notes
    full_md = client.get(f"/api/topics/{topic_id}/export?format=md", cookies=cookies)
    assert full_md.status_code == 200
    assert "## Error Log" in full_md.text
    assert "Isolate dy/dx terms" in full_md.text
    assert "Multiply by inner derivative." in full_md.text

    full_json = client.get(f"/api/topics/{topic_id}/export?format=json", cookies=cookies).json()
    assert full_json["data"]["topic_notes"] == "Always justify extrema with second derivative test."
    assert len(full_json["data"]["mistake_notes"]) == 2

    # Account-level /api/export includes topic_notes & mistake_notes for every topic
    account_export = client.get("/api/export?format=json", cookies=cookies).json()
    exported_topic = next(t for t in account_export["data"]["topics"] if t["id"] == topic_id)
    assert exported_topic["topic_notes"] == "Always justify extrema with second derivative test."
    assert len(exported_topic["mistake_notes"]) == 2
