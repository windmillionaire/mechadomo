"""Topic CRUD, study levels, auto-titling, prompt building, usage limits, and extraction tests."""

from __future__ import annotations

import dataclasses
import json
import os
import sqlite3
from pathlib import Path
from typing import Any

from conftest import (
    CSRF_HEADERS,
    CumulativeAgentRunner,
    FakeAgentRunner,
    PracticeTestAgentRunner,
    auth_cookie,
    make_jpeg,
    make_settings,
)
from fastapi.testclient import TestClient

import toolbox_core.gemini_extract as gextract
from app.db import Database, estimate_turn_cost_usd
from app.main import create_studio_app, infer_topic_title
from app.prompts import build_turn_prompt


def test_user_isolation_and_admin_usage(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    app = create_studio_app(settings, runner=FakeAgentRunner())
    client = TestClient(app)

    db = Database(settings.db_path)
    admin = db.upsert_user(email="admin@example.com", name="Admin", role="admin")
    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    daughter = db.upsert_user(email="daughter@example.com", name="Daughter", role="member")

    t_res = client.post(
        "/api/topics",
        json={"title": "Physics"},
        cookies=auth_cookie(settings, son),
        headers=CSRF_HEADERS,
    )
    topic_id = t_res.json()["topic"]["id"]

    assert client.get(f"/api/topics/{topic_id}", cookies=auth_cookie(settings, daughter)).status_code == 404
    assert (
        client.delete(
            f"/api/topics/{topic_id}",
            cookies=auth_cookie(settings, daughter),
            headers=CSRF_HEADERS,
        ).status_code
        == 404
    )

    son_usage = client.get("/api/usage", cookies=auth_cookie(settings, son))
    assert son_usage.status_code == 200
    assert son_usage.json()["app"] is None
    assert client.get("/api/usage?format=csv", cookies=auth_cookie(settings, son)).status_code == 403
    usage_res = client.get("/api/usage", cookies=auth_cookie(settings, admin))
    assert usage_res.status_code == 200
    assert len(usage_res.json()["app"]["by_user"]) == 3


def test_build_turn_prompt() -> None:
    assert build_turn_prompt("hi", []) == "hi"
    out = build_turn_prompt("review", ["p1.jpg", "notes.pdf"])
    assert "uploads/p1.jpg" in out and "uploads/notes.pdf" in out and out.endswith("review")


def test_build_turn_prompt_with_artifact_context() -> None:
    assert build_turn_prompt("hi", [], "   ") == "hi"
    only_ctx = build_turn_prompt("why does this fail?", [], "Tab: Jump\n  x = 2.01")
    assert only_ctx == "[Current study tool state: Tab: Jump x = 2.01]\n\nwhy does this fail?"
    both = build_turn_prompt("check", ["exam.jpg"], "x" * 700)
    assert "uploads/exam.jpg" in both
    assert f"[Current study tool state: {'x' * 600}]" in both
    assert both.endswith("check")
    with_topic = build_turn_prompt(
        "Help me research this topic",
        [],
        topic_title="New Deal",
        topic_description="Focus on WPA and FDIC",
    )
    assert "[Topic: New Deal — Notes: Focus on WPA and FDIC]" in with_topic
    assert with_topic.endswith("Help me research this topic")


def test_cumulative_usage_delta_and_cost_estimation(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    app = create_studio_app(settings, runner=CumulativeAgentRunner())
    client = TestClient(app)

    db = Database(settings.db_path)
    admin = db.upsert_user(email="admin@example.com", name="Admin", role="admin")
    son = db.upsert_user(email="son@example.com", name="Son", role="member")

    t_res = client.post(
        "/api/topics",
        json={"title": "History", "model": "gemini-4-neon-high"},
        cookies=auth_cookie(settings, son),
        headers=CSRF_HEADERS,
    )
    topic_id = t_res.json()["topic"]["id"]

    for msg in ("turn 1", "turn 2", "turn 3"):
        r = client.post(
            f"/api/topics/{topic_id}/turns",
            json={"prompt": msg},
            cookies=auth_cookie(settings, son),
            headers=CSRF_HEADERS,
        )
        assert r.status_code == 200

    turns = db.list_turns(topic_id)
    assert [t["input_tokens"] for t in turns] == [40_000, 4_000, 4_000]
    assert [t["output_tokens"] for t in turns] == [20_000, 1_000, 1_000]
    assert [t["cache_read_tokens"] for t in turns] == [40_000, 35_000, 35_000]

    usage = client.get("/api/usage", cookies=auth_cookie(settings, admin)).json()["app"]["by_user"]
    son_row = next(u for u in usage if u["email"] == "son@example.com")
    assert son_row["calls"] == 3
    assert son_row["total_tokens"] == 70_000
    # 48k*3 + 22k*15 + 110k*0.15 = 0.144 + 0.330 + 0.0165 = 0.4905 -> 0.49
    assert son_row["cost_usd"] == 0.49

    assert round(estimate_turn_cost_usd("gemini-helium-high", 1_000_000, 1_000_000, 1_000_000), 3) == 9.075
    assert round(estimate_turn_cost_usd("gemini-4-hydrogen-high", 1_000_000, 1_000_000, 1_000_000), 3) == 9.075
    assert round(estimate_turn_cost_usd("gemini-4-carbon-high", 1_000_000, 1_000_000, 1_000_000), 2) == 24.20


def test_topic_levels_memory_mid_conversation_update_and_migration(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)

    # Create a legacy DB without level/default_level columns to verify safe migration
    with sqlite3.connect(settings.db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE users (
                id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL DEFAULT '',
                role TEXT NOT NULL, picture TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
            );
            CREATE TABLE topics (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL, title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '', agy_conversation_id TEXT NOT NULL DEFAULT '',
                model TEXT NOT NULL DEFAULT '', effort TEXT NOT NULL DEFAULT 'high',
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE turns (
                id TEXT PRIMARY KEY, topic_id TEXT NOT NULL, user_prompt TEXT NOT NULL,
                attachments_json TEXT NOT NULL DEFAULT '[]', response_md TEXT NOT NULL DEFAULT '',
                steps_json TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL DEFAULT 'RUNNING',
                error TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '',
                effort TEXT NOT NULL DEFAULT '', input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0, thinking_tokens INTEGER NOT NULL DEFAULT 0,
                cache_read_tokens INTEGER NOT NULL DEFAULT 0, duration_seconds REAL NOT NULL DEFAULT 0.0,
                created_at TEXT NOT NULL
            );
            """
        )

    runner = PracticeTestAgentRunner()
    client = TestClient(create_studio_app(settings, runner=runner))

    db = Database(settings.db_path)
    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    cookies = auth_cookie(settings, son)

    # Initial default level is college and available_levels lists all 5 presets
    me = client.get("/api/me", cookies=cookies).json()
    assert me["default_level"] == "college"
    assert [lvl["id"] for lvl in me["available_levels"]] == [
        "elementary", "middle", "high_school", "college", "graduate"
    ]

    # Creating a topic at high_school remembers that level for the user
    t1 = client.post(
        "/api/topics",
        json={"title": "Algebra II", "level": "high_school"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    ).json()["topic"]
    assert t1["level"] == "high_school"
    assert client.get("/api/me", cookies=cookies).json()["default_level"] == "high_school"

    agents_md = (settings.users_dir / son["id"] / "topics" / t1["id"] / "AGENTS.md").read_text(encoding="utf-8")
    assert "Target level: High School" in agents_md

    # First turn includes topic level; patching mid-conversation to elementary notifies on next turn
    r1 = client.post(
        f"/api/topics/{t1['id']}/turns",
        json={"prompt": "Explain factoring"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    assert r1.status_code == 200
    assert "Level: High School" in runner.calls[0]["prompt"]

    patched = client.patch(
        f"/api/topics/{t1['id']}",
        json={"level": "elementary"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    ).json()["topic"]
    assert patched["level"] == "elementary"
    assert client.get("/api/me", cookies=cookies).json()["default_level"] == "elementary"

    r2 = client.post(
        f"/api/topics/{t1['id']}/turns",
        json={"prompt": "Try simpler"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    assert r2.status_code == 200
    assert "[Target level updated to: Elementary" in runner.calls[1]["prompt"]

    # Practice test prompt reflects updated level
    gen = client.post(
        f"/api/topics/{t1['id']}/tests/generate",
        json={"question_count": 4, "difficulty": "exam"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    assert gen.status_code == 200
    assert "Target student level: Elementary" in runner.calls[2]["prompt"]

    # Creating another topic without specifying level inherits remembered 'elementary'
    t2 = client.post(
        "/api/topics",
        json={"title": "Fractions"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    ).json()["topic"]
    assert t2["level"] == "elementary"


def test_auto_workflow_models_and_live_allowlist_usd_limits(tmp_path: Path) -> None:
    allow_file = tmp_path / "study.json"
    allow_file.write_text(
        json.dumps({
            "admins": ["admin@example.com"],
            "members": ["student@example.com"],
            "limits": {"member_monthly_usd_limit": 0.02, "app_monthly_usd_limit": 0.05},
            "model_defaults": {"member_chat": "gemini-helium-medium"},
        }),
        encoding="utf-8",
    )
    settings = dataclasses.replace(
        make_settings(tmp_path),
        allowlist_file=allow_file,
        admin_default_model="auto",
        member_default_model="auto",
    )

    class _ModelTrackingRunner(FakeAgentRunner):
        def __init__(self) -> None:
            super().__init__()
            self.seen_models: list[str] = []

        async def run_turn(self, **kwargs: Any):
            self.seen_models.append(kwargs.get("model", ""))
            yield {"type": "init", "conversation_id": "c-auto", "model": kwargs.get("model", "")}
            yield {"type": "delta", "text": "Done"}
            yield {
                "type": "result",
                "conversation_id": "c-auto",
                "status": "SUCCESS",
                "response": "Done",
                "error": "",
                "usage": {"input_tokens": 5000, "output_tokens": 3000, "thinking_tokens": 0, "cache_read_tokens": 0},
                "duration_seconds": 0.2,
            }

    runner = _ModelTrackingRunner()
    client = TestClient(create_studio_app(settings, runner=runner))
    db = Database(settings.db_path)
    admin = db.upsert_user(email="admin@example.com", name="Admin", role="admin")
    student = db.upsert_user(email="student@example.com", name="Student", role="member")

    # Admin topic defaults to "" (Auto)
    a_topic = client.post(
        "/api/topics",
        json={"title": "Calc"},
        cookies=auth_cookie(settings, admin),
        headers=CSRF_HEADERS,
    ).json()["topic"]
    assert a_topic["model"] == ""
    assert (
        client.post(
            f"/api/topics/{a_topic['id']}/turns",
            json={"prompt": "Hint please"},
            cookies=auth_cookie(settings, admin),
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )
    assert runner.seen_models[-1] == "gemini-4-neon-medium"

    assert (
        client.post(
            f"/api/topics/{a_topic['id']}/tests/generate",
            json={"question_count": 5},
            cookies=auth_cookie(settings, admin),
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )
    assert runner.seen_models[-1] == "gemini-4-neon-high"

    # Student Auto chat uses live Wake Hub override (gemini-helium-medium) and enforces USD cap
    s_topic = client.post(
        "/api/topics",
        json={"title": "Bio"},
        cookies=auth_cookie(settings, student),
        headers=CSRF_HEADERS,
    ).json()["topic"]
    assert (
        client.post(
            f"/api/topics/{s_topic['id']}/turns",
            json={"prompt": "Explain mitosis"},
            cookies=auth_cookie(settings, student),
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )
    assert runner.seen_models[-1] == "gemini-helium-medium"

    blocked = client.post(
        f"/api/topics/{s_topic['id']}/turns",
        json={"prompt": "Another turn"},
        cookies=auth_cookie(settings, student),
        headers=CSRF_HEADERS,
    )
    assert blocked.status_code == 429
    assert any(tok in blocked.json()["detail"].lower() for tok in ("spend", "budget", "limit"))

    # Raising USD limit in synced allowlist file immediately unblocks
    allow_file.write_text(
        json.dumps({
            "admins": ["admin@example.com"],
            "members": ["student@example.com"],
            "limits": {"member_monthly_usd_limit": 5.0},
        }),
        encoding="utf-8",
    )
    st = allow_file.stat()
    os.utime(allow_file, ns=(st.st_atime_ns + 5_000_000, st.st_mtime_ns + 5_000_000))
    assert (
        client.post(
            f"/api/topics/{s_topic['id']}/turns",
            json={"prompt": "Unblocked turn"},
            cookies=auth_cookie(settings, student),
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )
    assert runner.seen_models[-1] == "gemini-helium-high"


def test_auto_topic_title_inference_and_stage3_smoke(tmp_path: Path) -> None:
    assert infer_topic_title("Can you please explain Integration by Parts for Exam 2?") == "Integration by Parts for Exam 2"
    assert infer_topic_title("# Linear Algebra Eigenvalues\nHere are my notes from week 4") == "Linear Algebra Eigenvalues"
    assert infer_topic_title("", ["Organic_Chem_Midterm_2.pdf"]) == "Organic Chem Midterm 2"
    assert infer_topic_title("", ["pasted-image-12345.png"]) == "Study Session"

    settings = make_settings(tmp_path)
    app = create_studio_app(settings, runner=FakeAgentRunner())
    client = TestClient(app)
    db = Database(settings.db_path)

    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    cookies = auth_cookie(settings, son)

    # Auto-create topic from prompt without explicit title
    t1 = client.post(
        "/api/topics",
        json={"prompt": "Help me review Taylor series convergence tests."},
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    assert t1.status_code == 200
    assert t1.json()["topic"]["title"] == "Taylor series convergence tests"

    # Auto-create topic from uploaded filename when prompt is blank
    t2 = client.post(
        "/api/topics",
        json={"filenames": ["physics_ch4_kinematics.pdf"]},
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    assert t2.status_code == 200
    assert t2.json()["topic"]["title"] == "Physics Ch4 Kinematics"

    # Shared UI chassis, content-hashed assets & UI smoke check
    idx = client.get("/")
    assert idx.status_code == 200
    assert "/_toolbox/ui/v/" in idx.text
    assert "/static/v/" in idx.text
    assert "/styles.css" in idx.text
    assert "/app.js" in idx.text
    assert "?v=" not in idx.text
    assert 'href="/manifest.json"' in idx.text
    assert "/icon.svg" in idx.text
    assert 'href="/static/icon.svg"' not in idx.text
    assert '<header class="topbar no-print">' in idx.text
    assert 'id="shortcuts-dialog"' in idx.text
    assert '<tb-suite-menu id="suite-menu">' in idx.text
    assert '<tb-toast-host id="toast-host">' in idx.text
    assert 'id="user-badge"' not in idx.text
    assert 'id="logout-btn"' not in idx.text
    assert 'id="shortcuts-btn"' not in idx.text
    assert 'id="shortcuts-popover"' not in idx.text
    assert '<tb-icon name="robot"' in idx.text
    assert "btn-ai" in idx.text
    assert 'id="composer" class="composer no-print" autocomplete="off">' in idx.text
    assert 'id="attachment-quick-actions"' in idx.text
    assert 'id="overview-review-section"' in idx.text
    assert 'id="overview-test-mastery"' in idx.text
    assert 'id="new-artifact-popover"' in idx.text

    # GET /api/topics exposes Topics Hub card metadata (pinned, tests, mastery, open mistakes)
    listed = client.get("/api/topics", cookies=cookies).json()["topics"]
    assert len(listed) == 2
    for item in listed:
        assert "pinned_count" in item
        assert "open_mistakes_count" in item
        assert "practice_test_count" in item
        assert "graded_test_count" in item
        assert "practice_test_avg" in item
        assert "artifact_count" in item
    assert 'data-create-tool="formula-sheet"' in idx.text
    assert 'data-create-tool="flashcards"' not in idx.text
    assert "Spaced-repetition" not in idx.text
    assert "Deep topic research" not in idx.text
    assert "Research workbench" not in idx.text
    assert 'id="open-study-sheet-btn"' in idx.text
    assert 'id="pinned-turns-popover"' not in idx.text
    assert 'id="effort-select"' not in idx.text
    assert 'id="model-select"' not in idx.text
    assert 'id="topic-tune-dialog"' not in idx.text
    assert 'id="mobile-effort-select"' not in idx.text
    assert 'id="level-select"' in idx.text
    assert 'id="tutor-mode-switch"' in idx.text
    assert 'id="selection-ask-popover"' in idx.text
    assert 'id="search-results-panel"' in idx.text
    assert 'id="artifact-attach-btn"' in idx.text
    assert 'id="artifact-download-btn"' in idx.text
    assert 'data-autofill-mode="autofill"' in idx.text


def test_topic_extract_endpoint_json_and_multipart(tmp_path: Path, monkeypatch) -> None:
    settings = make_settings(tmp_path)
    client = TestClient(create_studio_app(settings, runner=FakeAgentRunner()))
    db = Database(settings.db_path)
    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    cookies = auth_cookie(settings, son)

    # Unauthenticated -> 401; cross-origin CSRF -> 403
    assert client.post("/api/topics/extract", json={"text": "AP Calc BC syllabus"}).status_code == 401
    assert (
        client.post(
            "/api/topics/extract",
            json={"text": "AP Calc BC syllabus"},
            cookies=cookies,
            headers={"Origin": "https://evil.example.com"},
        ).status_code
        == 403
    )

    captured: list[dict[str, Any]] = []

    def _fake_extract(**kwargs: Any) -> dict[str, Any]:
        captured.append(kwargs)
        return {
            "title": "AP Calculus BC — Series & Polar Curves",
            "level": "HIGH_SCHOOL",
            "description": "Taylor series, convergence tests, parametric and polar calculus.",
        }

    monkeypatch.setattr(gextract, "extract_structured_json", _fake_extract)

    res_json = client.post(
        "/api/topics/extract",
        json={"text": "AP Calculus BC Unit 10: Taylor Series and Polar Curves"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    assert res_json.status_code == 200
    payload = res_json.json()
    assert payload["ok"] is True
    assert payload["fields"]["title"] == "AP Calculus BC — Series & Polar Curves"
    assert payload["fields"]["level"] == "high_school"
    assert "Taylor series" in payload["fields"]["description"]

    res_mp = client.post(
        "/api/topics/extract",
        data={"text": "Organic Chem syllabus photo"},
        files={"file": ("syllabus.jpg", make_jpeg(64, 64), "image/jpeg")},
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    assert res_mp.status_code == 200
    assert res_mp.json()["ok"] is True
    assert captured[-1]["filename"] == "syllabus.jpg"
    assert captured[-1]["media_bytes"]


def test_topic_extract_and_admin_api_key_usage_budget_parity(tmp_path: Path, monkeypatch) -> None:
    settings = dataclasses.replace(
        make_settings(tmp_path, admin_auth_mode="api_key"),
        app_monthly_token_limit=600,
        member_monthly_token_limit=300,
    )
    app = create_studio_app(settings, runner=FakeAgentRunner())
    client = TestClient(app)
    db = app.state.db
    admin = db.upsert_user(email="admin@example.com", name="Admin", role="admin")
    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    admin_cookies = auth_cookie(settings, admin)
    son_cookies = auth_cookie(settings, son)

    calls: list[dict[str, Any]] = []

    def _fake_extract_with_usage(**kwargs: Any) -> tuple[dict[str, Any], dict[str, int]]:
        calls.append(kwargs)
        return (
            {"title": "Linear Algebra", "level": "college", "description": "Eigenvalues"},
            {"input_tokens": 250, "output_tokens": 100, "cached_tokens": 0, "total_tokens": 350},
        )

    monkeypatch.setattr(gextract, "extract_structured_json_with_usage", _fake_extract_with_usage)

    # Pruned dead DB usage helpers stay deleted (STUDY-6)
    assert not hasattr(db, "get_monthly_api_usage")
    assert not hasattr(db, "app_monthly_member_usage")
    assert not hasattr(db, "list_usage_months")

    # 1. Member extracts once (350 tokens recorded in api_usage) -> exceeds member_monthly_token_limit (300) on 2nd call
    r1 = client.post("/api/topics/extract", json={"text": "Linear Algebra notes"}, cookies=son_cookies)
    assert r1.status_code == 200
    assert db.get_monthly_usage(son["id"])["total_tokens"] == 350

    r2 = client.post("/api/topics/extract", json={"text": "More notes"}, cookies=son_cookies)
    assert r2.status_code == 429
    assert len(calls) == 1

    # 2. Admin is NOT subject to member limit (350 < app_monthly_token_limit 600), so 1st admin extract succeeds
    a1 = client.post("/api/topics/extract", json={"text": "Admin notes"}, cookies=admin_cookies)
    assert a1.status_code == 200
    assert len(calls) == 2
    assert db.get_monthly_usage(None, include_admin_turns=True)["total_tokens"] == 700

    # 3. Now total app usage (700 >= 600) blocks admin on BOTH /api/topics/extract AND api_key mode /turns!
    a2 = client.post("/api/topics/extract", json={"text": "Admin blocked"}, cookies=admin_cookies)
    assert a2.status_code == 429
    assert len(calls) == 2

    topic_id = client.post(
        "/api/topics",
        json={"title": "Admin Topic"},
        cookies=admin_cookies,
    ).json()["topic"]["id"]
    a_turn = client.post(
        f"/api/topics/{topic_id}/turns",
        json={"prompt": "Blocked by app_monthly_token_limit"},
        cookies=admin_cookies,
    )
    assert a_turn.status_code == 429


def test_study4_suite_ai_tier_overrides_legacy_topic_model(tmp_path: Path) -> None:
    settings = dataclasses.replace(
        make_settings(tmp_path),
        admin_default_model="auto",
        member_default_model="auto",
    )
    runner = FakeAgentRunner()
    client = TestClient(create_studio_app(settings, runner=runner))
    db = Database(settings.db_path)
    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    cookies = auth_cookie(settings, son)

    # Legacy topic with a previously stored model override
    topic_id = client.post(
        "/api/topics",
        json={"title": "Legacy Topic", "model": "gemini-4-neon-low"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    ).json()["topic"]["id"]

    # Setting Suite AI Tier to "fast" overrides legacy topic.model
    assert (
        client.patch(
            "/api/suite/settings",
            json={"ai_tier": "fast"},
            cookies=cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/topics/{topic_id}/turns",
            json={"prompt": "Quick check"},
            cookies=cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )
    assert runner.calls[-1]["model"] == "gemini-helium-low"

    # Setting Suite AI Tier to "deep" overrides legacy topic.model to heavy default
    assert (
        client.patch(
            "/api/suite/settings",
            json={"ai_tier": "deep"},
            cookies=cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/topics/{topic_id}/turns",
            json={"prompt": "Deep proof"},
            cookies=cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )
    assert runner.calls[-1]["model"] == settings.effective_model_defaults()["member_heavy"]
