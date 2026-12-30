from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_focus_app
from tests.conftest import FakeCoachRunner, login_as, make_settings


def test_dismissible_tag_suggestions_and_recent_activities(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    for d in ("2026-12-22", "2026-12-23", "2026-12-24"):
        assert (
            client.post(
                "/api/pulses",
                json={
                    "local_date": d,
                    "time_label": "10:00",
                    "focus": 3,
                    "activity": "library",
                    "note": "had cold brew before class",
                },
            ).status_code
            == 200
        )

    dash1 = client.get("/api/dashboard?today=2026-12-24").json()
    assert "library" in [a.lower() for a in dash1["recent_activities"]]
    sug_slugs_1 = {s["slug"] for s in dash1["tag_suggestions"]}
    assert "library" in sug_slugs_1
    assert "cold_brew" in sug_slugs_1

    # Dismiss 'cold_brew' -> disappears from /api/dashboard and /api/tags
    assert client.post("/api/tags/suggestions/cold_brew/dismiss").status_code == 200
    dash2 = client.get("/api/dashboard?today=2026-12-24").json()
    assert "cold_brew" not in {s["slug"] for s in dash2["tag_suggestions"]}
    tags2 = client.get("/api/tags").json()
    assert "cold_brew" not in {s["slug"] for s in tags2["suggestions"]}
    assert "cold_brew" in tags2["dismissed_suggestions"]

    # Undismiss -> reappears cleanly (Undo flow)
    assert client.delete("/api/tags/suggestions/cold_brew/dismiss").status_code == 200
    tags3 = client.get("/api/tags").json()
    assert "cold_brew" in {s["slug"] for s in tags3["suggestions"]}


def test_export_json_and_csv_strict_user_isolation(tmp_path: Path) -> None:
    import csv
    import io

    from app.config import SESSION_COOKIE, make_session_signer
    from app.db import FocusDB

    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)

    # Unauthenticated blocked
    anon = TestClient(app)
    assert anon.get("/api/export").status_code == 401

    # User A logs private data
    client_a = TestClient(app)
    login_as(client_a, cfg, "admin@example.com")
    client_a.patch("/api/profile", json={"notes": "User A secret clinical note"})
    client_a.post("/api/medications", json={"name": "Vyvanse", "dose": "30mg"})
    client_a.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-24",
            "time_label": "10:15",
            "focus": 3,
            "mood": 2,
            "tags": ["ate_protein"],
            "activity": "coding",
            "note": "Private A pulse",
        },
    )

    # JSON export
    res_json = client_a.get("/api/export?format=json")
    assert res_json.status_code == 200
    assert res_json.headers.get("cache-control") == "no-store"
    assert res_json.headers.get("x-content-type-options") == "nosniff"
    assert "attachment; filename=\"focus-export-" in res_json.headers.get("content-disposition", "")
    body = res_json.json()
    assert body["schema_version"] == 1
    assert body["app"] == "focus"
    assert body["user"]["email"] == "admin@example.com"
    assert body["data"]["profile"]["notes"] == "User A secret clinical note"
    assert len(body["data"]["pulses"]) == 1
    assert body["data"]["pulses"][0]["note"] == "Private A pulse"
    assert len(body["data"]["medications"]) == 1

    # CSV export
    res_csv = client_a.get("/api/export?format=csv")
    assert res_csv.status_code == 200
    assert res_csv.headers.get("cache-control") == "no-store"
    assert ".csv\"" in res_csv.headers.get("content-disposition", "")
    rows = list(csv.DictReader(io.StringIO(res_csv.text)))
    assert len(rows) == 1
    assert rows[0]["activity"] == "coding"
    assert rows[0]["note"] == "Private A pulse"
    assert rows[0]["tags"] == "ate_protein"

    # Invalid format rejected cleanly
    assert client_a.get("/api/export?format=xml").status_code == 400

    # User B export contains ZERO of User A's data
    db = FocusDB(cfg.db_path)
    user_b = db.upsert_user(email="son@example.com", name="Son", picture="", role="member")
    signer = make_session_signer(cfg.app_secret_key)
    client_b = TestClient(app)
    client_b.cookies.set(SESSION_COOKIE, signer.sign_session(user_b["id"], user_b["email"], "member"))
    body_b = client_b.get("/api/export?format=json").json()
    assert body_b["user"]["email"] == "son@example.com"
    assert body_b["data"]["pulses"] == []
    assert body_b["data"]["medications"] == []
    assert body_b["data"]["profile"]["notes"] == ""
    assert "Private A pulse" not in client_b.get("/api/export?format=csv").text


def test_patterns_returns_more_than_8_activity_and_context_signals(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    # Seed 10 distinct activities (each logged 2+ times) and 10 distinct tags
    # (each present on 4+ logged days and absent on 4+ logged days) within 30d window
    activities = [f"activity_{i}" for i in range(10)]
    tags = [f"custom_tag_{i}" for i in range(10)]

    # 14 logged days: days 0..9 each carry 4 tags (sliding window so each tag has 4 days with, 10 without)
    # and two activities (sliding window so each activity has 2 pulses)
    for idx in range(14):
        day = f"2026-12-{11 + idx:02d}"
        if idx < 10:
            t_quad = [tags[(idx + k) % 10] for k in range(4)]
            a1 = activities[idx]
            a2 = activities[(idx + 1) % 10]
            assert (
                client.post(
                    "/api/pulses",
                    json={
                        "local_date": day,
                        "time_label": "09:00",
                        "focus": 3 if idx % 2 == 0 else 2,
                        "mood": 3 if idx % 2 == 0 else 2,
                        "energy": 2,
                        "tags": t_quad,
                        "activity": a1,
                    },
                ).status_code
                == 200
            )
            assert (
                client.post(
                    "/api/pulses",
                    json={
                        "local_date": day,
                        "time_label": "14:00",
                        "focus": 2,
                        "mood": 2,
                        "energy": 2,
                        "activity": a2,
                    },
                ).status_code
                == 200
            )
        else:
            # Extra baseline days without those tags so every tag has >=4 days without
            assert (
                client.post(
                    "/api/pulses",
                    json={
                        "local_date": day,
                        "time_label": "11:00",
                        "focus": 1,
                        "mood": 1,
                        "energy": 1,
                    },
                ).status_code
                == 200
            )

    dash = client.get("/api/dashboard?today=2026-12-24&window_days=30").json()
    analytics = dash["analytics"]
    assert len(analytics["activity_signals"]) == 10
    assert len(analytics["context_signals"]) == 10


def test_series_adherence_crash_flags_and_pulses_range_query(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    lex = client.post(
        "/api/medications",
        json={"name": "Lexapro", "dose": "10mg", "med_type": "antidepressant"},
    ).json()["medication"]
    vyv = client.post(
        "/api/medications",
        json={"name": "Vyvanse", "dose": "20mg", "med_type": "stimulant"},
    ).json()["medication"]

    # Day 1: both taken + crash on Vyvanse
    assert client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-22",
            "occurred_at": "2026-12-22T08:00:00+00:00",
            "time_label": "08:00",
            "focus": 3,
            "mood": 2,
            "med_events": [
                {"med_id": lex["id"], "event": "took_med"},
                {"med_id": vyv["id"], "event": "took_med"},
            ],
        },
    ).status_code == 200
    assert client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-22",
            "occurred_at": "2026-12-22T15:00:00+00:00",
            "time_label": "15:00",
            "mood": 1,
            "med_events": [{"med_id": vyv["id"], "event": "crash"}],
        },
    ).status_code == 200

    # Day 2: Lexapro taken, Vyvanse skipped
    assert client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-23",
            "occurred_at": "2026-12-23T09:00:00+00:00",
            "time_label": "09:00",
            "focus": 2,
            "mood": 3,
            "med_events": [
                {"med_id": lex["id"], "event": "took_med"},
                {"med_id": vyv["id"], "event": "no_med"},
            ],
        },
    ).status_code == 200

    # Day 3: Lexapro taken, Vyvanse taken + wearing_off
    assert client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-24",
            "occurred_at": "2026-12-24T08:30:00+00:00",
            "time_label": "08:30",
            "focus": 3,
            "mood": 3,
            "med_events": [
                {"med_id": lex["id"], "event": "took_med"},
                {"med_id": vyv["id"], "event": "took_med"},
            ],
        },
    ).status_code == 200
    assert client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-24",
            "occurred_at": "2026-12-24T15:00:00+00:00",
            "time_label": "15:00",
            "med_events": [{"med_id": vyv["id"], "event": "wearing_off"}],
        },
    ).status_code == 200

    dash = client.get("/api/dashboard?today=2026-12-24&window_days=14").json()
    series_by_date = {pt["date"]: pt for pt in dash["analytics"]["series"]}

    d22 = series_by_date["2026-12-22"]
    assert "Lexapro 10mg" in d22["med_names_taken"]
    assert "Vyvanse 20mg" in d22["med_names_taken"]
    assert d22["has_crash"] is True
    assert d22["crash_count"] == 1

    d23 = series_by_date["2026-12-23"]
    assert d23["med_names_taken"] == ["Lexapro 10mg"]
    assert d23["skipped_med_names"] == ["Vyvanse 20mg"]
    assert d23["has_crash"] is False
    assert d23["has_wear_off"] is False

    d24 = series_by_date["2026-12-24"]
    assert d24["has_crash"] is False
    assert d24["has_wear_off"] is True

    by_med = {m["med_name"]: m for m in dash["analytics"]["med_comparison"]["by_medication"]}
    assert by_med["Lexapro 10mg"]["adherence_pct"] == round(100 * 3 / 14)
    assert by_med["Vyvanse 20mg"]["adherence_pct"] == round(100 * 2 / 14)

    # F3: GET /api/pulses?days=...&today=... returns multi-day entries
    pulses_res = client.get("/api/pulses?days=14&today=2026-12-24").json()
    assert len(pulses_res["pulses"]) == 5


def test_custom_facets_mapped_discontinuous_reset_summary_and_isolation(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    # 1. Default facets shape
    f0 = client.get("/api/facets").json()["facet_config"]
    assert f0["facets"]["focus"]["label"] == "Focus"
    assert f0["facets"]["focus"]["options"] == {"1": "Low", "2": "Okay", "3": "High"}
    assert f0["show_meds"] is None
    assert f0["history"] == []

    # 2. Seed historical pulses
    p1 = client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-20",
            "occurred_at": "2026-12-20T09:00:00+00:00",
            "time_label": "09:00",
            "focus": 1,
            "mood": 3,
            "energy": 2,
            "tags": ["moved"],
        },
    ).json()["pulse"]
    p2 = client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-21",
            "occurred_at": "2026-12-21T10:00:00+00:00",
            "time_label": "10:00",
            "focus": 3,
            "mood": 2,
            "energy": 1,
            "tags": ["moved"],
        },
    ).json()["pulse"]

    # 3. Mapped update with historical value_maps remapping (focus: 1->2, 3->1)
    mapped_res = client.patch(
        "/api/facets",
        json={
            "facets": {
                "focus": {
                    "label": "Locked in",
                    "options": {"1": "Scattered", "2": "Mid", "3": "Locked"},
                    "enabled": True,
                }
            },
            "continuity": "mapped",
            "value_maps": {"focus": {"1": 2, "3": 1}},
            "show_meds": False,
        },
    )
    assert mapped_res.status_code == 200
    f1 = mapped_res.json()["facet_config"]
    assert f1["facets"]["focus"]["label"] == "Locked in"
    assert f1["facets"]["focus"]["options"]["3"] == "Locked"
    assert f1["facets"]["focus"]["effective_from"] == ""
    assert f1["show_meds"] is False
    assert len(f1["history"]) == 1

    # Verify old pulses were remapped atomically (p1: 1->2, p2: 3->1)
    pulses_after_map = {
        p["id"]: p
        for p in client.get("/api/pulses?days=14&today=2026-12-24").json()["pulses"]
    }
    assert pulses_after_map[p1["id"]]["focus"] == 2
    assert pulses_after_map[p2["id"]]["focus"] == 1

    # 4. Discontinuous change on mood sets effective_from on mood only
    disc_res = client.patch(
        "/api/facets",
        json={
            "facets": {
                "mood": {
                    "label": "Stress",
                    "options": {"1": "Calm", "2": "Tense", "3": "Stressed"},
                    "enabled": True,
                }
            },
            "continuity": "discontinuous",
        },
    )
    assert disc_res.status_code == 200
    f2 = disc_res.json()["facet_config"]
    assert f2["facets"]["mood"]["label"] == "Stress"
    assert f2["facets"]["mood"]["effective_from"] != ""
    assert f2["facets"]["focus"]["effective_from"] == ""
    assert len(f2["history"]) == 2

    # Pre-break pulses keep raw mood in DB, but analytics excludes them from mood series/aggregates
    dash_before_new = client.get("/api/dashboard?today=2026-12-24&window_days=14").json()
    series_by_date = {pt["date"]: pt for pt in dash_before_new["analytics"]["series"]}
    assert series_by_date["2026-12-20"]["focus"] == 2.0
    assert series_by_date["2026-12-20"]["mood"] is None
    assert series_by_date["2026-12-21"]["focus"] == 1.0
    assert series_by_date["2026-12-21"]["mood"] is None

    # Adding a new pulse AFTER the effective_from cutoff appears in analytics
    assert client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-24",
            "occurred_at": "2099-01-01T12:00:00+00:00",
            "time_label": "12:00",
            "focus": 3,
            "mood": 2,
            "energy": 3,
        },
    ).status_code == 200
    dash_after_new = client.get("/api/dashboard?today=2026-12-24&window_days=14").json()
    s24 = next(pt for pt in dash_after_new["analytics"]["series"] if pt["date"] == "2026-12-24")
    assert s24["mood"] == 2.0
    assert s24["focus"] == 3.0

    # 5. Adding a medication automatically resets explicit show_meds=False back to auto (None)
    assert client.post(
        "/api/medications",
        json={"name": "Concerta", "dose": "18mg", "med_type": "stimulant"},
    ).status_code == 200
    assert client.get("/api/facets").json()["facet_config"]["show_meds"] is None

    # 6. Export includes facet_config; prescriber summary uses custom labels & Habits (not Playbook)
    exp_habit = client.post(
        "/api/experiments",
        json={
            "title": "Morning stretch",
            "rule_text": "Stretch 5 minutes after waking up.",
            "status": "playbook",
            "start_date": "2026-12-24",
        },
    )
    assert exp_habit.status_code == 200
    assert exp_habit.json()["experiment"]["status"] == "playbook"

    export_data = client.get("/api/export?format=json").json()
    assert export_data["data"]["facet_config"]["facets"]["focus"]["label"] == "Locked in"
    assert export_data["data"]["facet_config"]["facets"]["mood"]["label"] == "Stress"

    summary_md = client.get("/api/summary/prescriber?window_days=30&today=2026-12-24").json()["markdown"]
    assert "Locked in" in summary_md
    assert "Stress" in summary_md
    assert "## Habits & Experiments" in summary_md
    assert "Playbook" not in summary_md

    # 7. Strict per-user isolation BEFORE resetting admin's custom facets
    from app.config import SESSION_COOKIE, make_session_signer
    from app.db import FocusDB

    db = FocusDB(cfg.db_path)
    user_b = db.upsert_user(email="son@example.com", name="Son", picture="", role="member")
    signer = make_session_signer(cfg.app_secret_key)
    client_son = TestClient(app)
    client_son.cookies.set(SESSION_COOKIE, signer.sign_session(user_b["id"], user_b["email"], "member"))
    son_facets = client_son.get("/api/facets").json()["facet_config"]
    assert son_facets["facets"]["focus"]["label"] == "Focus"
    assert son_facets["facets"]["mood"]["label"] == "Mood"
    assert son_facets["history"] == []

    # 8. Reset restores defaults without losing pulses
    reset_res = client.post("/api/facets/reset")
    assert reset_res.status_code == 200
    f_reset = reset_res.json()["facet_config"]
    assert f_reset["facets"]["focus"]["label"] == "Focus"
    assert f_reset["facets"]["mood"]["label"] == "Mood"
    assert len(client.get("/api/pulses?days=14&today=2026-12-24").json()["pulses"]) == 3


def test_phase6_db_connection_closure_csv_sanitization_and_usd_quota(tmp_path: Path) -> None:
    import sqlite3
    from dataclasses import replace

    import pytest

    from app.config import SESSION_COOKIE, make_session_signer
    from app.db import FocusDB

    # 1. SQLite connection context manager closes every connection on exit (no FD leak)
    db = FocusDB(tmp_path / "conn_close.db")
    with db._connect() as conn:
        assert conn.execute("SELECT 1").fetchone()[0] == 1
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")

    # 2. CSV export neutralizes formula injection while preserving numbers
    cfg = make_settings(tmp_path / "csv_test")
    app = create_focus_app(cfg, coach_runner=FakeCoachRunner("ok"))
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")
    assert (
        client.post(
            "/api/pulses",
            json={
                "local_date": "2026-12-24",
                "focus": 3,
                "activity": "=HYPERLINK(\"http://evil\",\"click\")",
                "note": "+cmd|' /C calc'!A0",
            },
        ).status_code
        == 200
    )
    csv_res = client.get("/api/export?format=csv")
    assert csv_res.status_code == 200
    assert "'=HYPERLINK" in csv_res.text
    assert "'+cmd|' /C calc'!A0" in csv_res.text
    assert ",3," in csv_res.text

    # 3. Member and app USD monthly limits are enforced (429) alongside token limits
    usd_cfg = replace(
        make_settings(tmp_path / "usd_limit"),
        member_monthly_usd_limit=0.05,
        app_monthly_usd_limit=0.10,
    )
    usd_app = create_focus_app(usd_cfg, coach_runner=FakeCoachRunner("ok"))
    usd_db = FocusDB(usd_cfg.db_path)
    son = usd_db.upsert_user(email="son@example.com", name="Son", picture="", role="member")
    signer = make_session_signer(usd_cfg.app_secret_key)
    son_client = TestClient(usd_app)
    son_client.cookies.set(SESSION_COOKIE, signer.sign_session(son["id"], son["email"], "member"))

    # Record $0.06 spend for son -> exceeds member_monthly_usd_limit ($0.05)
    usd_db.record_usage(
        son["id"],
        workflow="advisor_chat",
        model="gemini-4-neon",
        auth_mode="api_key",
        usage={"input_tokens": 10_000, "output_tokens": 10_000, "est_usd": 0.06},
    )
    th = son_client.post("/api/advisor/threads", json={"title": "Quota"}).json()["thread"]
    blocked = son_client.post(f"/api/advisor/threads/{th['id']}/chat", json={"message": "hi", "today": "2026-12-24"})
    assert blocked.status_code == 429
    assert "spend" in blocked.json()["detail"].lower()

    # Also test app_monthly_usd_limit with a second member when total app spend >= $0.10
    usd_cfg2 = replace(
        make_settings(tmp_path / "app_usd_limit"),
        member_emails=frozenset({"son@example.com", "daughter@example.com"}),
        member_monthly_usd_limit=0.0,
        app_monthly_usd_limit=0.08,
    )
    usd_app2 = create_focus_app(usd_cfg2, coach_runner=FakeCoachRunner("ok"))
    usd_db2 = FocusDB(usd_cfg2.db_path)
    u1 = usd_db2.upsert_user(email="son@example.com", name="Son", picture="", role="member")
    u2 = usd_db2.upsert_user(email="daughter@example.com", name="Daughter", picture="", role="member")
    usd_db2.record_usage(
        u1["id"],
        workflow="advisor_chat",
        model="gemini-4-neon",
        auth_mode="api_key",
        usage={"input_tokens": 20_000, "output_tokens": 20_000, "est_usd": 0.09},
    )
    signer2 = make_session_signer(usd_cfg2.app_secret_key)
    u2_client = TestClient(usd_app2)
    u2_client.cookies.set(SESSION_COOKIE, signer2.sign_session(u2["id"], u2["email"], "member"))
    th2 = u2_client.post("/api/advisor/threads", json={"title": "App Cap"}).json()["thread"]
    blocked_app = u2_client.post(f"/api/advisor/threads/{th2['id']}/chat", json={"message": "hi", "today": "2026-12-24"})
    assert blocked_app.status_code == 429
    assert "app" in blocked_app.json()["detail"].lower()


def test_focus_suite_settings_push_mark_done_and_health_med_import(tmp_path: Path, monkeypatch) -> None:
    from dataclasses import replace

    class FakeFocusPushClient:
        def __init__(self) -> None:
            self.configured = True
            self.synced: list[dict] = []
            self.deleted: list[str] = []
            self.marked_done: list[dict] = []
            self.test_calls: list[dict] = []

        def sync_subscription(self, **kwargs):
            self.synced.append(kwargs)
            return {"ok": True}

        def delete_subscription(self, *, sub_id: str, **_kwargs):
            self.deleted.append(sub_id)

        def list_active_sub_ids(self, **_kwargs):
            return None

        def mark_done_safe(self, *, user_id: str = "", slot: str = "", local_date: str = "", **_kwargs):
            self.marked_done.append({"user_id": user_id, "slot": slot, "local_date": local_date})
            return True

        def send_test(self, **kwargs):
            self.test_calls.append(kwargs)
            return {"ok": True, "sent": 1, "total": 1, "results": []}

    # 1. Unconfigured health bridge returns 503 on import-health & hides bridge button
    cfg_plain = make_settings(tmp_path / "plain")
    app_plain = create_focus_app(cfg_plain, coach_runner=FakeCoachRunner("ok"))
    c_plain = TestClient(app_plain)
    login_as(c_plain, cfg_plain, "admin@example.com")
    assert c_plain.get("/api/dashboard?today=2026-12-24").json()["health_bridge_configured"] is False
    assert c_plain.post("/api/medications/import-health").status_code == 503

    # 2. Configured push + health bridge + suite settings
    cfg = replace(
        make_settings(tmp_path / "full"),
        push_worker_url="https://focus.example.com",
        push_api_token="focus-push-token-1234",
        vapid_public_key="BTestFocusVapidPublicKeyValue0123456789abcdefghijklmnopqrstuvwxyz",
        health_bridge_url="http://127.0.0.1:8120/internal/context",
        health_bridge_token="shared-health-token-999",
    )
    fake_push = FakeFocusPushClient()
    runner = FakeCoachRunner("Focus note reply")
    app = create_focus_app(cfg, coach_runner=runner, push_client=fake_push)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    # Service worker enables shared Web Push runtime targeting /#tab=log
    sw_text = client.get("/sw.js").text
    assert '"enablePush": true' in sw_text or "enablePush: true" in sw_text
    assert "/#tab=log" in sw_text

    # GET /api/suite/settings exposes Push slots, Focus Notes, health_context bridge, exports, deep links
    st = client.get("/api/suite/settings", headers={"X-Timezone": "America/Los_Angeles"})
    assert st.status_code == 200, st.text
    st_body = st.json()
    assert st_body["push"]["supported"] is True
    assert st_body["push"]["configured"] is True
    slot_ids = [s["id"] for s in st_body["push"]["slots"]]
    assert slot_ids == ["evening", "morning"]
    assert st_body["push"]["slots"][0]["enabled"] is True
    assert st_body["push"]["slots"][1]["enabled"] is False
    assert st_body["app"]["ai_notes"]["label"] == "Focus Notes"
    assert any(b["from_app"] == "health" and b["configured"] for b in st_body["bridges"]["consumes"])

    # PATCH /api/suite/app-settings saves Focus Notes
    notes_res = client.patch("/api/suite/app-settings", json={"ai_notes": "Deep work before noon."})
    assert notes_res.status_code == 200
    assert client.get("/api/profile").json()["profile"]["notes"] == "Deep work before noon."

    # Subscribe push device (keyed by lowercase email), then PATCH /api/suite/settings -> resyncs TZ + quiet hours
    sub = client.post(
        "/api/push/subscribe",
        headers={"X-Timezone": "America/Los_Angeles"},
        json={
            "endpoint": "https://fcm.googleapis.com/fcm/send/focus-device-1",
            "p256dh": "BTestFocusP256dhKey123456",
            "auth": "TestFocusAuth123",
            "device_label": "Android PWA",
        },
    )
    assert sub.status_code == 200
    assert len(fake_push.synced) == 1
    assert fake_push.synced[0]["user_id"] == "admin@example.com"

    suite_patch = client.patch(
        "/api/suite/settings",
        json={
            "timezone_mode": "pinned",
            "timezone": "America/Chicago",
            "quiet_hours_start": "23:00",
            "quiet_hours_end": "07:00",
            "suite_ai_notes": "Keep recommendations under 3 bullets.",
        },
    )
    assert suite_patch.status_code == 200
    assert len(fake_push.synced) == 2
    assert fake_push.synced[-1]["timezone"] == "America/Chicago"
    assert fake_push.synced[-1]["quiet_hours_start"] == "23:00"
    assert fake_push.synced[-1]["quiet_hours_end"] == "07:00"

    # Logging a daily check-in fires mark_done for evening (and morning on took_med)
    assert (
        client.post(
            "/api/pulses",
            json={"local_date": "2026-12-24", "focus": 3, "med_event": "took_med"},
        ).status_code
        == 200
    )
    app.state.push_dispatcher.flush(timeout=3.0)
    marked_slots = {(m["user_id"], m["slot"], m["local_date"]) for m in fake_push.marked_done}
    assert ("admin@example.com", "evening", "2026-12-24") in marked_slots
    assert ("admin@example.com", "morning", "2026-12-24") in marked_slots

    # Advisor prompt inherits suite_ai_notes
    th = client.post("/api/advisor/threads", json={"title": "Suite Notes"}).json()["thread"]
    assert client.post(f"/api/advisor/threads/{th['id']}/chat", json={"message": "Review my week"}).status_code == 200
    assert "Keep recommendations under 3 bullets." in runner.calls[-1]["prompt"]

    # Non-destructive POST /api/medications/import-health imports new items and skips existing ones
    client.post("/api/medications", json={"name": "Vyvanse", "dose": "30 mg", "med_type": "stimulant"})
    monkeypatch.setattr(
        app.state.bridge_hub,
        "fetch_one",
        lambda target, *, email, **_kw: {
            "app_key": target,
            "configured": True,
            "connected": True,
            "found": True,
            "data": {
                "med_regimen": [
                    {"name": "Vyvanse", "kind": "medication", "dose": "20 mg", "schedule_slot": "morning", "notes": "Old"},
                    {"name": "Magnesium Glycinate", "kind": "supplement", "dose": "400 mg", "schedule_slot": "bedtime", "notes": "Sleep"},
                ]
            },
        },
    )
    imp = client.post("/api/medications/import-health")
    assert imp.status_code == 200, imp.text
    imp_body = imp.json()
    assert imp_body["imported_count"] == 1
    assert imp_body["skipped_count"] == 1
    assert imp_body["imported"][0]["name"] == "Magnesium Glycinate"
    assert imp_body["imported"][0]["med_type"] == "supplement"
    # Existing Vyvanse dose was NOT overwritten
    meds = {m["name"]: m for m in imp_body["medications"]}
    assert meds["Vyvanse"]["dose"] == "30 mg"
    assert meds["Magnesium Glycinate"]["dose"] == "400 mg"
