"""Practice test generation, photo submission, grading retry, retakes, and mastery tests."""

from __future__ import annotations

import json
from pathlib import Path

from conftest import (
    CSRF_HEADERS,
    PracticeTestAgentRunner,
    auth_cookie,
    make_jpeg,
    make_settings,
)
from fastapi.testclient import TestClient

from app.artifact_server import create_artifact_app
from app.db import Database
from app.main import create_studio_app
from app.practice_tests import render_practice_test_html
from app.uploads import discover_artifacts


def test_practice_test_generate_submit_with_photo_grade_and_retry(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    runner = PracticeTestAgentRunner()
    studio_client = TestClient(create_studio_app(settings, runner=runner))
    artifact_client = TestClient(create_artifact_app(settings))

    db = Database(settings.db_path)
    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    cookies = auth_cookie(settings, son)

    topic_id = studio_client.post(
        "/api/topics",
        json={"title": "Calculus II", "description": "Integration techniques"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    ).json()["topic"]["id"]

    # 1. Generate Practice Test #1
    gen1 = studio_client.post(
        f"/api/topics/{topic_id}/tests/generate",
        json={"question_count": 5, "difficulty": "exam", "question_mix": "mixed"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    assert gen1.status_code == 200
    assert "event: done" in gen1.text
    assert '"open_artifact_path": "artifacts/practice-test-1/index.html"' in gen1.text

    detail1 = studio_client.get(f"/api/topics/{topic_id}", cookies=cookies).json()
    assert detail1["topic"]["agy_conversation_id"] == "conv-pt-1"
    assert len(detail1["artifacts"]) == 1
    pt1 = detail1["artifacts"][0]
    assert pt1["kind"] == "practice-test"
    assert pt1["test_meta"]["status"] == "ready"
    assert pt1["test_meta"]["question_count"] == 2
    assert pt1["test_meta"]["total_points"] == 30

    # Verify rendered HTML hides answer keys & rubrics before grading
    token = detail1["artifact_token"]
    html1 = artifact_client.get(f"/p/{token}/{pt1['path']}")
    assert html1.status_code == 200
    assert "SECRET_RUBRIC_Q1" not in html1.text
    assert "SECRET_KEY_Q2" not in html1.text

    # 2. Upload a handwritten-work photo and submit Practice Test #1
    up = studio_client.post(
        f"/api/topics/{topic_id}/uploads",
        files=[("files", ("q2-work.jpg", make_jpeg(800, 600), "image/jpeg"))],
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    photo_name = up.json()["uploads"][0]["filename"]

    # Simulate a failed grading run first to verify retry resilience
    runner.fail_next_write = True
    sub_fail = studio_client.post(
        f"/api/topics/{topic_id}/tests/practice-test-1/submit",
        json={
            "answers": {
                "q1": {"choice": "A", "text": "", "photos": []},
                "q2": {"choice": "", "text": "See photo", "photos": [photo_name, "nonexistent.jpg"]},
            }
        },
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    assert sub_fail.status_code == 200
    detail_failed = studio_client.get(f"/api/topics/{topic_id}", cookies=cookies).json()
    assert detail_failed["artifacts"][0]["test_meta"]["status"] == "grading_failed"

    # Retry grading using saved submission (re-attaches valid photo, drops nonexistent.jpg)
    sub_ok = studio_client.post(
        f"/api/topics/{topic_id}/tests/practice-test-1/submit",
        json={"retry": True},
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    assert sub_ok.status_code == 200
    assert f"uploads/{photo_name}" in runner.calls[-1]["prompt"]
    assert "nonexistent.jpg" not in runner.calls[-1]["prompt"]
    assert runner.calls[-1]["conversation_id"] == "conv-pt-1"

    detail_graded = studio_client.get(f"/api/topics/{topic_id}", cookies=cookies).json()
    pt1_graded = detail_graded["artifacts"][0]
    assert pt1_graded["test_meta"]["status"] == "graded"
    assert pt1_graded["test_meta"]["percent"] == 80
    assert pt1_graded["test_meta"]["earned_points"] == 24
    assert pt1_graded["test_meta"]["total_points"] == 30

    # Graded HTML now includes results & worked solutions
    html_graded = artifact_client.get(f"/p/{detail_graded['artifact_token']}/{pt1_graded['path']}")
    assert html_graded.status_code == 200
    assert "Good setup in your photo" in html_graded.text
    assert "SECRET_RUBRIC_Q1" in html_graded.text

    # 3. Generate Practice Test #2 — should reference prior test #1 and custom focus
    gen2 = studio_client.post(
        f"/api/topics/{topic_id}/tests/generate",
        json={"question_count": 4, "difficulty": "challenge", "focus": "partial fractions"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    assert gen2.status_code == 200
    assert '"open_artifact_path": "artifacts/practice-test-2/index.html"' in gen2.text
    assert "artifacts/practice-test-1/test.json" in runner.calls[-1]["prompt"]
    assert "partial fractions" in runner.calls[-1]["prompt"]

    # 4. Failed generation cleans up empty test directory
    runner.fail_next_write = True
    gen3_fail = studio_client.post(
        f"/api/topics/{topic_id}/tests/generate",
        json={"question_count": 5},
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    assert gen3_fail.status_code == 200
    assert not (settings.users_dir / son["id"] / "topics" / topic_id / "artifacts" / "practice-test-3").exists()

    # 5. Validation & concurrency guards
    assert (
        studio_client.post(
            f"/api/topics/{topic_id}/tests/not-a-test/submit",
            json={"answers": {}},
            cookies=cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 400
    )
    assert (
        studio_client.post(
            f"/api/topics/{topic_id}/tests/practice-test-99/submit",
            json={"answers": {}},
            cookies=cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 404
    )

    runner.running = True
    assert (
        studio_client.post(
            f"/api/topics/{topic_id}/tests/generate",
            json={"question_count": 5},
            cookies=cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 409
    )
    assert (
        studio_client.post(
            f"/api/topics/{topic_id}/tests/practice-test-1/submit",
            json={"answers": {}},
            cookies=cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 409
    )


def test_st1_retake_missed_and_all_zero_token_and_ownership(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    runner = PracticeTestAgentRunner()
    studio_client = TestClient(create_studio_app(settings, runner=runner))
    artifact_client = TestClient(create_artifact_app(settings))
    db = Database(settings.db_path)

    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    daughter = db.upsert_user(email="daughter@example.com", name="Daughter", role="member")
    son_cookies = auth_cookie(settings, son)
    daughter_cookies = auth_cookie(settings, daughter)

    topic_id = studio_client.post(
        "/api/topics",
        json={"title": "Calculus II"},
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    ).json()["topic"]["id"]

    # Generate Practice Test #1 (q1 u-sub, q2 partial fractions)
    assert (
        studio_client.post(
            f"/api/topics/{topic_id}/tests/generate",
            json={"question_count": 5},
            cookies=son_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )

    # Retake missed before grading -> 400
    ungraded = studio_client.post(
        f"/api/topics/{topic_id}/tests/practice-test-1/retake",
        json={"mode": "missed"},
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    )
    assert ungraded.status_code == 400

    # Submit & grade Test #1 (q1 correct, q2 partial)
    assert (
        studio_client.post(
            f"/api/topics/{topic_id}/tests/practice-test-1/submit",
            json={
                "answers": {
                    "q1": {"choice": "A", "text": "", "photos": []},
                    "q2": {"choice": "", "text": "attempt", "photos": []},
                }
            },
            cookies=son_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )

    calls_before_retake = len(runner.calls)

    # CSRF & ownership isolation checks
    assert (
        studio_client.post(
            f"/api/topics/{topic_id}/tests/practice-test-1/retake",
            json={"mode": "missed"},
            cookies=son_cookies,
            headers={"Origin": "https://evil.example.com"},
        ).status_code
        == 403
    )
    assert (
        studio_client.post(
            f"/api/topics/{topic_id}/tests/practice-test-1/retake",
            json={"mode": "missed"},
            cookies=son_cookies,
            headers={"Sec-Fetch-Site": "cross-site"},
        ).status_code
        == 403
    )
    assert (
        studio_client.post(
            f"/api/topics/{topic_id}/tests/practice-test-1/retake",
            json={"mode": "missed"},
            cookies=daughter_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 404
    )
    assert (
        studio_client.post(
            f"/api/topics/{topic_id}/tests/not-valid/retake",
            json={"mode": "missed"},
            cookies=son_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 400
    )
    assert (
        studio_client.post(
            f"/api/topics/{topic_id}/tests/practice-test-1/retake",
            json={"mode": "bogus"},
            cookies=son_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 400
    )

    # Instant zero-token retake of missed questions
    retake_res = studio_client.post(
        f"/api/topics/{topic_id}/tests/practice-test-1/retake",
        json={"mode": "missed"},
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    )
    assert retake_res.status_code == 200
    assert len(runner.calls) == calls_before_retake  # zero LLM calls / zero tokens!
    payload = retake_res.json()
    assert payload["slug"] == "practice-test-2"
    assert payload["path"] == "artifacts/practice-test-2/index.html"
    assert payload["question_count"] == 1
    assert payload["mode"] == "missed"
    assert payload["source_slug"] == "practice-test-1"

    # Original graded test #1 remains untouched, and new test #2 only contains q2 (partial fractions)
    t2_json = json.loads(
        (settings.users_dir / son["id"] / "topics" / topic_id / "artifacts" / "practice-test-2" / "test.json").read_text(
            encoding="utf-8"
        )
    )
    assert len(t2_json["questions"]) == 1
    assert t2_json["questions"][0]["topic_tag"] == "partial fractions"
    assert t2_json["questions"][0]["id"] == "q1"

    # Rendered ready HTML hides answer keys & includes St2 Exam Mode controls
    t2_html = artifact_client.get(f"/p/{payload['artifact_token']}/{payload['path']}")
    assert t2_html.status_code == 200
    assert "SECRET_KEY_Q2" not in t2_html.text
    assert "SECRET_RUBRIC_Q2" not in t2_html.text
    assert "exam-timer" in t2_html.text
    assert "question-navigator" in t2_html.text
    assert "Flag" in t2_html.text
    assert "Hint" in t2_html.text

    # Retake all copies all 2 questions cleanly
    retake_all = studio_client.post(
        f"/api/topics/{topic_id}/tests/practice-test-1/retake",
        json={"mode": "all"},
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    )
    assert retake_all.status_code == 200
    assert retake_all.json()["slug"] == "practice-test-3"
    assert retake_all.json()["question_count"] == 2
    assert len(runner.calls) == calls_before_retake

    # 100% perfect score test cannot retake missed -> 400
    perfect_dir = settings.users_dir / son["id"] / "topics" / topic_id / "artifacts" / "practice-test-4"
    perfect_dir.mkdir(parents=True, exist_ok=True)
    (perfect_dir / "test.json").write_text(
        json.dumps({
            "title": "Practice Test 4",
            "estimated_minutes": 10,
            "questions": [{"id": "q1", "type": "short_answer", "points": 10, "prompt": "2+2?", "answer_key": "4"}],
        }),
        encoding="utf-8",
    )
    (perfect_dir / "results.json").write_text(
        json.dumps({
            "earned_points": 10,
            "total_points": 10,
            "percent": 100,
            "questions": [{"id": "q1", "earned_points": 10, "max_points": 10, "status": "correct"}],
        }),
        encoding="utf-8",
    )
    perfect_retake = studio_client.post(
        f"/api/topics/{topic_id}/tests/practice-test-4/retake",
        json={"mode": "missed"},
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    )
    assert perfect_retake.status_code == 400


def test_st2_exam_mode_html_smoke_ready_and_graded(tmp_path: Path) -> None:
    del tmp_path
    sample_test = {
        "title": "Practice Test 1: Integration",
        "instructions": "Work neatly.",
        "estimated_minutes": 20,
        "total_points": 30,
        "questions": [
            {
                "id": "q1",
                "type": "multiple_choice",
                "points": 10,
                "topic_tag": "u-sub",
                "prompt": "Q1",
                "choices": [{"id": "A", "text": "Opt A"}],
                "answer_key": "A",
                "rubric": "R1",
            },
            {
                "id": "q2",
                "type": "free_response",
                "points": 20,
                "topic_tag": "parts",
                "prompt": "Q2",
                "choices": [],
                "answer_key": "K2",
                "rubric": "R2",
            },
        ],
    }
    sample_results = {
        "earned_points": 10,
        "total_points": 30,
        "percent": 33,
        "summary": "Review integration by parts.",
        "strengths": ["u-sub"],
        "focus_areas": ["parts"],
        "questions": [
            {"id": "q1", "earned_points": 10, "max_points": 10, "status": "correct", "feedback": "Good", "solution": "Sol 1"},
            {"id": "q2", "earned_points": 0, "max_points": 20, "status": "incorrect", "feedback": "Try u=x", "solution": "Sol 2"},
        ],
    }

    ready_html = render_practice_test_html(
        slug="practice-test-1",
        test_number=1,
        status="ready",
        test_data=sample_test,
    )
    assert "exam-timer" in ready_html
    assert "timer-toggle-btn" in ready_html
    assert "timer-reset-btn" in ready_html
    assert "question-navigator" in ready_html
    assert "flag-btn" in ready_html
    assert "hint-btn" in ready_html
    assert "study-studio:prompt" in ready_html

    graded_html = render_practice_test_html(
        slug="practice-test-1",
        test_number=1,
        status="graded",
        test_data=sample_test,
        submission={"answers": {"q1": {"choice": "A", "text": "", "photos": []}, "q2": {"choice": "", "text": "", "photos": []}}},
        results=sample_results,
    )
    assert "study-studio:retake-test" in graded_html
    assert "Retake Missed" in graded_html
    assert "missed-only-toggle" in graded_html
    assert "Missed only" in graded_html
    assert "border-radius: 6px;" in graded_html
    assert "border-radius: 999px;" not in graded_html
    assert "text-box: trim-both cap alphabetic;" in graded_html
    assert "Grading Interrupted" in graded_html


def test_st4_mastery_trend_meta_and_legacy_fallback(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    runner = PracticeTestAgentRunner()
    client = TestClient(create_studio_app(settings, runner=runner))
    db = Database(settings.db_path)

    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    cookies = auth_cookie(settings, son)

    topic_id = client.post(
        "/api/topics",
        json={"title": "Calc"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    ).json()["topic"]["id"]
    topic_dir = settings.users_dir / son["id"] / "topics" / topic_id

    # Generate & grade Test #1 via API -> fresh meta.json includes focus_areas & missed_tags
    assert (
        client.post(
            f"/api/topics/{topic_id}/tests/generate",
            json={"question_count": 5},
            cookies=cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/topics/{topic_id}/tests/practice-test-1/submit",
            json={
                "answers": {
                    "q1": {"choice": "A", "text": "", "photos": []},
                    "q2": {"choice": "", "text": "x", "photos": []},
                }
            },
            cookies=cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )

    # Create a legacy graded test #2 whose meta.json does NOT have focus_areas or missed_tags
    legacy_dir = topic_dir / "artifacts" / "practice-test-2"
    legacy_dir.mkdir(parents=True, exist_ok=True)
    (legacy_dir / "index.html").write_text("<h1>Legacy Test</h1>", encoding="utf-8")
    (legacy_dir / "meta.json").write_text(
        json.dumps({
            "title": "Practice Test 2: Legacy",
            "summary": "Score: 60% · Graded",
            "kind": "practice-test",
            "test_meta": {
                "slug": "practice-test-2",
                "test_number": 2,
                "status": "graded",
                "question_count": 2,
                "total_points": 20,
                "earned_points": 12,
                "percent": 60,
            },
        }),
        encoding="utf-8",
    )
    (legacy_dir / "test.json").write_text(
        json.dumps({
            "title": "Practice Test 2: Legacy",
            "questions": [
                {"id": "q1", "type": "short_answer", "points": 10, "topic_tag": "Chain Rule", "prompt": "P1"},
                {"id": "q2", "type": "short_answer", "points": 10, "topic_tag": "chain rule", "prompt": "P2"},
            ],
        }),
        encoding="utf-8",
    )
    (legacy_dir / "results.json").write_text(
        json.dumps({
            "earned_points": 12,
            "total_points": 20,
            "percent": 60,
            "focus_areas": ["Chain Rule"],
            "questions": [
                {"id": "q1", "earned_points": 6, "max_points": 10, "status": "partial"},
                {"id": "q2", "earned_points": 6, "max_points": 10, "status": "incorrect"},
            ],
        }),
        encoding="utf-8",
    )

    arts = {a["slug"]: a for a in discover_artifacts(topic_dir)}
    tm1 = arts["practice-test-1"]["test_meta"]
    assert tm1["focus_areas"] == ["partial fractions"]
    assert tm1["missed_tags"] == {"partial fractions": 1}
    assert tm1["missed_count"] == 1

    tm2 = arts["practice-test-2"]["test_meta"]
    assert tm2["focus_areas"] == ["Chain Rule"]
    assert tm2["missed_tags"] == {"Chain Rule": 2}
    assert tm2["missed_count"] == 2
