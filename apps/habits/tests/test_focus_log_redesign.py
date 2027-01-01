"""Tests for Habits Daily Check-In AI tagging, local fallback, and UI layout contracts."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.extractor import match_checkin_tags_locally, normalize_extracted_checkin_tags
from app.main import create_focus_app
from tests.conftest import login_as, make_settings, make_user_client
from toolbox_core.gemini_extract import ExtractionError


class _FakeCheckinExtractor:
    def __init__(self, payload: dict[str, Any] | None = None, *, error: Exception | None = None) -> None:
        self.payload = payload or {}
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def extract_checkin_tags(
        self,
        *,
        text: str,
        existing_tags: list[dict[str, Any]],
    ) -> dict[str, Any]:
        self.calls.append({"text": text, "existing_tags": existing_tags})
        if self.error is not None:
            raise self.error
        return {
            "extracted": normalize_extracted_checkin_tags(self.payload, existing_tags),
            "model": "fake-helium",
        }


def test_daily_checkin_ai_matching_creates_tags_and_feeds_analytics(tmp_path: Path) -> None:
    fake_ext = _FakeCheckinExtractor(
        {
            "matched_slugs": ["bad_sleep", "ate_protein", "nonexistent_slug"],
            "new_tags": [
                {"label": "Exam week", "category": "context"},
                {"label": "Rough sleep", "category": "context"},  # existing -> folded into matched
                {"label": "Dry mouth", "category": "feel"},
                {"label": "Third ignored", "category": "context"},  # capped at 2
            ],
            "summary": "Matched 2 tags and added Exam week, Dry mouth.",
        }
    )
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg, extractor=fake_ext)
    anon = TestClient(app)
    assert anon.post("/api/daily-checkin", json={"text": "rough sleep"}).status_code == 401

    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    # Reject whitespace-only note
    assert client.post("/api/daily-checkin", json={"text": "   "}).status_code == 400

    res = client.post(
        "/api/daily-checkin",
        json={
            "local_date": "2026-12-24",
            "text": "Slept badly, ate eggs before school, stressed about exam week and had dry mouth.",
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is True
    assert body["used_ai"] is True
    assert len(fake_ext.calls) == 1

    # Existing matched slugs kept (unknown dropped); new tags created up to cap of 2
    saved_tags = body["daily_log"]["context_tags"]
    assert "bad_sleep" in saved_tags
    assert "ate_protein" in saved_tags
    assert "exam_week" in saved_tags
    assert "dry_mouth" in saved_tags
    assert "nonexistent_slug" not in saved_tags
    assert "third_ignored" not in saved_tags
    assert body["daily_log"]["med_feel_tags"] == ["dry_mouth"]

    created_slugs = {t["slug"] for t in body["created_tags"]}
    assert created_slugs == {"exam_week", "dry_mouth"}

    # Dashboard returns today_log with the saved check-in and newly created user_tags
    dash = client.get("/api/dashboard?today=2026-12-24").json()
    assert dash["today_log"]["note"].startswith("Slept badly")
    assert set(dash["today_log"]["context_tags"]) == set(saved_tags)
    user_tag_slugs = {t["slug"] for t in dash["user_tags"]}
    assert {"exam_week", "dry_mouth"}.issubset(user_tag_slugs)

    # Partial PUT /api/daily/{local_date} preserves existing note & ratings when editing chips
    client.put("/api/daily/2026-12-24", json={"focus": 3, "mood": 2})
    upd = client.put(
        "/api/daily/2026-12-24",
        json={"context_tags": ["bad_sleep", "exam_week"]},
    )
    assert upd.status_code == 200
    assert upd.json()["daily_log"]["focus"] == 3
    assert upd.json()["daily_log"]["mood"] == 2
    assert upd.json()["daily_log"]["note"].startswith("Slept badly")
    assert upd.json()["daily_log"]["context_tags"] == ["bad_sleep", "exam_week"]

    # Strict per-user isolation: User B does not see User A's check-in or created tags
    client_b, _ = make_user_client(app, cfg, email="son@example.com", name="Son")
    dash_b = client_b.get("/api/dashboard?today=2026-12-24").json()
    assert dash_b["today_log"] is None
    assert "exam_week" not in {t["slug"] for t in dash_b["user_tags"]}


def test_daily_checkin_local_fallback_when_ai_unavailable(tmp_path: Path) -> None:
    fake_ext = _FakeCheckinExtractor(
        error=ExtractionError("GEMINI_API_KEY not configured", status_code=503)
    )
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg, extractor=fake_ext)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    res = client.post(
        "/api/daily-checkin",
        json={
            "local_date": "2026-12-24",
            "text": "Had eggs and coffee this morning, went for a walk outside after class.",
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is True
    assert body["used_ai"] is False
    assert body["fallback_reason"]
    matched = set(body["daily_log"]["context_tags"])
    assert {"ate_protein", "caffeine", "moved", "got_outside"}.issubset(matched)

    # Direct unit test of local matcher + neutral Habits check-in prompt (no legacy Focus/ADHD copy)
    from app.extractor import _build_checkin_tags_prompt

    prompt_text = _build_checkin_tags_prompt([{"slug": "bad_sleep", "label": "Rough sleep", "category": "context"}])
    assert "focus/adhd" not in prompt_text.lower()
    assert "adhd" not in prompt_text.lower()

    local = match_checkin_tags_locally(
        "Barely slept and scrolled tiktok too long",
        [
            {"slug": "bad_sleep", "label": "Rough sleep", "category": "context"},
            {"slug": "phone_spiral", "label": "Screen spiral", "category": "context"},
            {"slug": "ate_protein", "label": "Ate protein", "category": "context"},
        ],
    )
    assert set(local["matched_slugs"]) == {"bad_sleep", "phone_spiral"}


def test_streamlined_log_ui_width_day_arc_and_experiments_badge_contract(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)

    html = client.get("/").text
    # 1. Decisions-style topbar slider (Experiments | Habits) + Guided Design Wizard + Daily Check-In
    assert 'id="nav-switch"' in html
    assert 'data-nav="experiments"' in html
    assert 'data-nav="habits"' in html
    assert 'id="panel-experiments"' in html
    assert 'id="panel-detail"' in html
    assert 'id="panel-habits"' in html
    assert 'id="design-exp-dialog"' in html
    assert 'id="open-daily-checkin-btn"' in html

    # 2. Retired clinical / 5-tab blocks removed from Habits shell
    assert 'id="meds-card"' not in html
    assert 'id="day-arc-card"' not in html
    assert 'id="panel-doctor"' not in html
    assert 'id="panel-setup"' not in html
    assert 'id="med-dialog"' not in html

    # 3. Daily Check-In modal with AI auto-tagging + inline tag add
    assert 'id="daily-checkin-dialog"' in html
    assert 'id="daily-checkin-note"' in html
    assert 'id="checkin-new-tag-input"' in html

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    # Desktop width matches Decisions (calc(860px + 2.5rem), no narrow 720px cap)
    assert "max-inline-size: calc(860px + 2.5rem);" in css
    assert "max-inline-size: 720px;" not in css

    charts_js = (static_dir / "charts.js").read_text(encoding="utf-8")
    assert "renderScaleTrendChart" in charts_js
    assert "renderContinuousChart" in charts_js
    assert "overlapDates" in charts_js

    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    assert "needsTodayCheckin" in app_js
