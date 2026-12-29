from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_focus_app
from tests.conftest import FakeCoachRunner, login_as, make_settings


def test_daily_pulses_med_comparison_mood_watch_and_prescriber_summary(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    # Seed 6 days: 3 med days (high focus, flat/heavy mood, crash/flat tags) & 3 no-med days
    days_data = [
        ("2026-12-18", 3, 1, 3, "taken", ["flat", "crash"], ["caffeine"]),
        ("2026-12-19", 3, 1, 2, "taken", ["flat"], ["ate_protein"]),
        ("2026-12-20", 3, 2, 2, "taken", ["smooth"], ["ate_protein", "got_outside"]),
        ("2026-12-21", 1, 1, 1, "none", [], ["bad_sleep"]),
        ("2026-12-22", 1, 1, 1, "none", [], ["bad_sleep"]),
        ("2026-12-23", 2, 1, 2, "none", [], ["got_outside"]),
    ]
    for d, focus, mood, energy, med_status, feel_tags, ctx_tags in days_data:
        r = client.put(
            f"/api/daily/{d}",
            json={
                "focus": focus,
                "mood": mood,
                "energy": energy,
                "med_status": med_status,
                "med_time_slot": "morning" if med_status == "taken" else "",
                "med_feel_tags": feel_tags,
                "context_tags": ctx_tags,
                "note": f"Note for {d}",
            },
        )
        assert r.status_code == 200

    # Log timestamped anytime pulses (including activity, no_med, server timestamping & idempotency)
    p1 = client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-24",
            "occurred_at": "2026-12-24T09:00:00+00:00",
            "time_label": "09:00",
            "med_event": "took_med",
            "focus": 3,
            "activity": "studying",
            "client_id": "dup_test_1",
        },
    )
    assert p1.status_code == 200
    assert p1.json()["pulse"]["activity"] == "studying"
    p1_dup = client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-24",
            "occurred_at": "2026-12-24T09:00:00+00:00",
            "time_label": "09:00",
            "med_event": "took_med",
            "focus": 3,
            "activity": "studying",
            "client_id": "dup_test_1",
        },
    )
    assert p1_dup.status_code == 200
    assert p1_dup.json()["pulse"]["id"] == p1.json()["pulse"]["id"]

    p2 = client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-24",
            "occurred_at": "2026-12-24T15:30:00+00:00",
            "time_label": "15:30",
            "mood": 1,
            "med_event": "crash",
            "tags": ["flat", "no_appetite"],
            "activity": "studying",
            "note": "hit an afternoon wall",
        },
    )
    assert p2.status_code == 200

    # Verify server assigns occurred_at automatically when omitted
    p3 = client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-17",
            "time_label": "11:00",
            "med_event": "no_med",
            "focus": 2,
            "mood": 2,
        },
    )
    assert p3.status_code == 200
    assert p3.json()["pulse"]["occurred_at"]

    # Empty pulse rejected cleanly
    assert client.post("/api/pulses", json={"local_date": "2026-12-24"}).status_code == 400

    dash = client.get("/api/dashboard?today=2026-12-24&window_days=30").json()
    analytics = dash["analytics"]
    assert analytics["coverage"]["logged_7"] == 7
    assert analytics["med_comparison"]["sufficient"] is True
    assert analytics["med_comparison"]["med"]["focus"] == 3.0
    assert analytics["med_comparison"]["no_med"]["focus"] < 2.0
    assert analytics["med_comparison"]["avg_hours_to_drop"] == 6.5
    assert analytics["time_of_day"]["morning"]["count"] == 2
    assert analytics["time_of_day"]["afternoon"]["count"] == 1
    assert analytics["activity_signals"][0]["activity"] == "studying"
    assert analytics["activity_signals"][0]["count"] == 2
    assert analytics["coverage"]["crash_pulses_window"] >= 1
    assert analytics["mood_watch"]["active"] is True

    summary = client.get("/api/summary/prescriber?today=2026-12-24&window_days=30").json()
    assert "Medication vs. No-Medication Days" in summary["markdown"]
    assert "6.5 hrs" in summary["markdown"]
    assert summary["mood_watch"]["active"] is True


def test_prescriber_summary_includes_active_medications_and_profile_notes(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    m_active = client.post(
        "/api/medications",
        json={"name": "Vyvanse", "dose": "30mg", "med_type": "stimulant", "notes": "morning with breakfast"},
    ).json()["medication"]
    m_paused = client.post(
        "/api/medications",
        json={"name": "Adderall IR", "dose": "5mg", "med_type": "stimulant"},
    ).json()["medication"]
    assert client.patch(f"/api/medications/{m_paused['id']}", json={"active": False}).status_code == 200
    assert m_active["active"] == 1

    notes_text = "Watching afternoon mood dips on heavy class days; sleeping 7h avg."
    assert client.patch("/api/profile", json={"notes": notes_text}).status_code == 200

    summary = client.get("/api/summary/prescriber?today=2026-12-24&window_days=90").json()
    md = summary["markdown"]
    assert "Vyvanse 30mg (morning with breakfast)" in md
    assert "Adderall IR" not in md
    assert "## Background & Context Notes" in md
    assert notes_text in md


def test_patch_pulse_edit_backdate_and_isolation(tmp_path: Path) -> None:
    from app.config import SESSION_COOKIE, make_session_signer
    from app.db import FocusDB

    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client_a = TestClient(app)
    login_as(client_a, cfg, "admin@example.com")

    med = client_a.post(
        "/api/medications",
        json={"name": "Vyvanse", "dose": "20mg", "med_type": "stimulant"},
    ).json()["medication"]

    created = client_a.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-24",
            "time_label": "09:15",
            "focus": 2,
            "mood": 2,
            "activity": "reading",
            "note": "initial typo",
        },
    ).json()["pulse"]

    # Edit facets, backdate date/time, attach med & tags
    patched = client_a.patch(
        f"/api/pulses/{created['id']}",
        json={
            "local_date": "2026-12-23",
            "time_label": "08:30",
            "focus": 3,
            "mood": None,
            "med_event": "took_med",
            "med_id": med["id"],
            "tags": ["ate_protein", "smooth"],
            "activity": "studying",
            "note": "corrected note",
        },
    )
    assert patched.status_code == 200
    p = patched.json()["pulse"]
    assert p["local_date"] == "2026-12-23"
    assert p["time_label"] == "08:30"
    assert p["focus"] == 3
    assert p["mood"] is None
    assert p["med_event"] == "took_med"
    assert p["med_name"] == "Vyvanse 20mg"
    assert p["tags"] == ["ate_protein", "smooth"]
    assert p["activity"] == "studying"
    assert p["note"] == "corrected note"

    # Clearing all facets/fields rejected cleanly with 400
    bad = client_a.patch(
        f"/api/pulses/{created['id']}",
        json={
            "focus": None,
            "mood": None,
            "energy": None,
            "med_event": "",
            "tags": [],
            "activity": "",
            "note": "",
        },
    )
    assert bad.status_code == 400

    # Strict per-user isolation: User B cannot patch User A's pulse
    db = FocusDB(cfg.db_path)
    user_b = db.upsert_user(email="son@example.com", name="Son", picture="", role="member")
    signer = make_session_signer(cfg.app_secret_key)
    client_b = TestClient(app)
    client_b.cookies.set(SESSION_COOKIE, signer.sign_session(user_b["id"], user_b["email"], "member"))
    assert client_b.patch(f"/api/pulses/{created['id']}", json={"note": "hacked"}).status_code == 404


def test_multi_med_types_pulses_patch_and_legacy_compat(tmp_path: Path) -> None:
    import sqlite3

    from app.config import SESSION_COOKIE, make_session_signer
    from app.db import FocusDB

    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    # 1. Expanded med types + legacy aliases accepted cleanly
    lex = client.post(
        "/api/medications",
        json={"name": "Lexapro", "dose": "10mg", "med_type": "antidepressant", "notes": "daily AM"},
    ).json()["medication"]
    vyv = client.post(
        "/api/medications",
        json={"name": "Vyvanse", "dose": "30mg", "med_type": "stimulant", "notes": "school days"},
    ).json()["medication"]
    hyd = client.post(
        "/api/medications",
        json={"name": "Hydroxyzine", "dose": "25mg", "med_type": "anxiety_sleep"},
    ).json()["medication"]
    legacy_other = client.post(
        "/api/medications",
        json={"name": "Magnesium", "dose": "200mg", "med_type": "other"},
    ).json()["medication"]
    assert lex["med_type"] == "antidepressant"
    assert vyv["med_type"] == "stimulant"
    assert hyd["med_type"] == "anxiety_sleep"
    assert legacy_other["med_type"] == "other"

    # 2. Multi-med POST valid even when focus/mood/energy/note are blank;
    #    deduplicates by med_id, auto-hydrates med_name & med_type, mirrors stimulant to legacy columns
    p_multi = client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-24",
            "time_label": "08:15",
            "med_events": [
                {"med_id": lex["id"], "event": "took_med"},
                {"med_id": vyv["id"], "event": "took_med"},
                {"med_id": vyv["id"], "event": "no_med"},  # overwrites duplicate med_id
            ],
        },
    )
    assert p_multi.status_code == 200
    pm = p_multi.json()["pulse"]
    assert len(pm["med_events"]) == 2
    assert pm["med_events"][0] == {
        "med_id": lex["id"],
        "med_name": "Lexapro 10mg",
        "med_type": "antidepressant",
        "event": "took_med",
    }
    assert pm["med_events"][1] == {
        "med_id": vyv["id"],
        "med_name": "Vyvanse 30mg",
        "med_type": "stimulant",
        "event": "no_med",
    }
    # Legacy mirror prefers stimulant event
    assert pm["med_event"] == "no_med"
    assert pm["med_id"] == vyv["id"]
    assert pm["med_name"] == "Vyvanse 30mg"

    # 3. Non-stimulant-only multi-med pulse mirrors first event
    p_daily = client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-24",
            "time_label": "21:00",
            "med_events": [
                {"med_id": lex["id"], "event": "took_med"},
                {"med_id": hyd["id"], "event": "no_med"},
            ],
        },
    ).json()["pulse"]
    assert p_daily["med_event"] == "took_med"
    assert p_daily["med_id"] == lex["id"]
    assert p_daily["med_name"] == "Lexapro 10mg"

    # 4. Legacy-only POST populates med_events_json cleanly
    p_legacy_post = client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-23",
            "time_label": "09:00",
            "med_event": "took_med",
            "med_id": vyv["id"],
        },
    ).json()["pulse"]
    assert p_legacy_post["med_events"] == [
        {
            "med_id": vyv["id"],
            "med_name": "Vyvanse 30mg",
            "med_type": "stimulant",
            "event": "took_med",
        }
    ]

    # 5. Pre-migration legacy DB row (empty med_events_json, legacy med_event set) synthesizes med_events on read
    uid = client.get("/api/auth/me").json()["user"]["id"]
    with sqlite3.connect(cfg.db_path) as conn:
        conn.execute(
            """
            INSERT INTO moment_pulses (
                id, user_id, local_date, occurred_at, time_label,
                med_event, med_id, med_name, med_events_json, tags_json, created_at
            ) VALUES (?, ?, '2026-12-22', '2026-12-22T15:00:00+00:00', '15:00',
                      'wearing_off', ?, 'Vyvanse 30mg', '[]', '[]', '2026-12-22T15:00:00+00:00')
            """,
            ("pls_legacy_row", uid, vyv["id"]),
        )
    pulses_dec22 = client.get("/api/pulses?local_date=2026-12-22").json()["pulses"]
    assert len(pulses_dec22) == 1
    assert pulses_dec22[0]["med_events"] == [
        {
            "med_id": vyv["id"],
            "med_name": "Vyvanse 30mg",
            "med_type": "",
            "event": "wearing_off",
        }
    ]

    # 6. PATCH pulse updates med_events and allows clearing med_events when other facets remain
    patched = client.patch(
        f"/api/pulses/{pm['id']}",
        json={
            "focus": 3,
            "med_events": [
                {"med_id": lex["id"], "event": "took_med"},
                {"med_id": vyv["id"], "event": "took_med"},
            ],
        },
    )
    assert patched.status_code == 200
    pp = patched.json()["pulse"]
    assert pp["focus"] == 3
    assert pp["med_event"] == "took_med"
    assert pp["med_name"] == "Vyvanse 30mg"
    assert len(pp["med_events"]) == 2

    cleared_meds = client.patch(f"/api/pulses/{pm['id']}", json={"med_events": []})
    assert cleared_meds.status_code == 200
    cm = cleared_meds.json()["pulse"]
    assert cm["med_events"] == []
    assert cm["med_event"] == ""
    assert cm["med_id"] == ""
    assert cm["med_name"] == ""

    # Clearing final remaining facet rejected cleanly
    assert client.patch(f"/api/pulses/{pm['id']}", json={"focus": None, "med_events": []}).status_code == 400

    # 7. Offline sync persists multi-med med_events
    sync_res = client.post(
        "/api/offline/sync",
        json={
            "items": [
                {
                    "kind": "pulse",
                    "client_id": "off_multimed_1",
                    "payload": {
                        "local_date": "2026-12-21",
                        "time_label": "08:00",
                        "med_events": [
                            {"med_id": lex["id"], "event": "took_med"},
                            {"med_id": vyv["id"], "event": "no_med"},
                        ],
                    },
                }
            ]
        },
    )
    assert sync_res.status_code == 200
    assert sync_res.json()["synced"] == ["off_multimed_1"]
    synced_pulses = client.get("/api/pulses?local_date=2026-12-21").json()["pulses"]
    assert len(synced_pulses) == 1
    assert len(synced_pulses[0]["med_events"]) == 2

    # 8. Strict user isolation: User B cannot hydrate User A's med_id
    db = FocusDB(cfg.db_path)
    user_b = db.upsert_user(email="son@example.com", name="Son", picture="", role="member")
    signer = make_session_signer(cfg.app_secret_key)
    client_b = TestClient(app)
    client_b.cookies.set(SESSION_COOKIE, signer.sign_session(user_b["id"], user_b["email"], "member"))
    p_b = client_b.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-24",
            "focus": 2,
            "med_events": [{"med_id": vyv["id"], "event": "took_med"}],
        },
    ).json()["pulse"]
    assert p_b["med_events"][0]["med_id"] == ""
    assert p_b["med_events"][0]["med_name"] == ""


def test_multi_med_analytics_combinations_prescriber_summary_and_export(tmp_path: Path) -> None:
    import csv
    import io

    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    lex = client.post(
        "/api/medications",
        json={"name": "Lexapro", "dose": "10mg", "med_type": "antidepressant", "notes": "daily morning"},
    ).json()["medication"]
    vyv = client.post(
        "/api/medications",
        json={"name": "Vyvanse", "dose": "30mg", "med_type": "stimulant", "notes": "as needed"},
    ).json()["medication"]

    # Days 1-2: Lexapro + Vyvanse (with wearing_off 6.5h later and 1 crash)
    for idx, d in enumerate(("2026-12-19", "2026-12-20")):
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T08:30:00+00:00",
                "time_label": "08:30",
                "focus": 3,
                "mood": 3,
                "energy": 2,
                "med_events": [
                    {"med_id": lex["id"], "event": "took_med"},
                    {"med_id": vyv["id"], "event": "took_med"},
                ],
            },
        ).status_code == 200
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T15:00:00+00:00",
                "time_label": "15:00",
                "focus": 3,
                "mood": 3,
                "energy": 2,
                "med_events": [
                    {"med_id": vyv["id"], "event": "wearing_off"},
                ],
            },
        ).status_code == 200
        if idx == 0:
            assert client.post(
                "/api/pulses",
                json={
                    "local_date": d,
                    "occurred_at": f"{d}T17:00:00+00:00",
                    "time_label": "17:00",
                    "med_events": [{"med_id": vyv["id"], "event": "crash"}],
                },
            ).status_code == 200

    # Days 3-4: Lexapro only (skipped Vyvanse)
    for d in ("2026-12-21", "2026-12-22"):
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T09:00:00+00:00",
                "time_label": "09:00",
                "focus": 2,
                "mood": 3,
                "energy": 2,
                "med_events": [
                    {"med_id": lex["id"], "event": "took_med"},
                    {"med_id": vyv["id"], "event": "no_med"},
                ],
            },
        ).status_code == 200

    # Days 5-8: Neither med (4 no-med days so med vs no-med & Lexapro splits satisfy n >= 4)
    for d in ("2026-12-15", "2026-12-16", "2026-12-23", "2026-12-24"):
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T10:00:00+00:00",
                "time_label": "10:00",
                "focus": 1,
                "mood": 1,
                "energy": 1,
                "med_events": [
                    {"med_id": lex["id"], "event": "no_med"},
                    {"med_id": vyv["id"], "event": "no_med"},
                ],
            },
        ).status_code == 200

    dash = client.get("/api/dashboard?today=2026-12-24&window_days=30").json()
    mc = dash["analytics"]["med_comparison"]
    assert mc["multi_med"] is True
    assert mc["sufficient"] is True
    assert mc["med"]["days"] == 4
    assert mc["no_med"]["days"] == 4
    assert mc["avg_hours_to_drop"] == 6.5

    by_med = {m["med_name"]: m for m in mc["by_medication"]}
    assert set(by_med.keys()) == {"Lexapro 10mg", "Vyvanse 30mg"}

    lex_stat = by_med["Lexapro 10mg"]
    assert lex_stat["days_taken"] == 4
    assert lex_stat["days_skipped"] == 4
    assert lex_stat["sufficient"] is True
    assert lex_stat["with"]["mood"] == 3.0
    assert lex_stat["without"]["mood"] == 1.0

    vyv_stat = by_med["Vyvanse 30mg"]
    assert vyv_stat["days_taken"] == 2
    assert vyv_stat["days_skipped"] == 6
    assert vyv_stat["sufficient"] is False
    assert vyv_stat["wearing_off_count"] == 2
    assert vyv_stat["crash_count"] == 1
    assert vyv_stat["avg_hours_to_drop"] == 6.5
    assert vyv_stat["with"]["focus"] == 3.0
    assert vyv_stat["without"]["focus"] == 1.33

    combos = {c["label"]: c for c in mc["combinations"]}
    assert set(combos.keys()) == {"Lexapro 10mg + Vyvanse 30mg", "Lexapro 10mg only", "No meds"}
    assert combos["Lexapro 10mg + Vyvanse 30mg"]["days"] == 2
    assert combos["Lexapro 10mg + Vyvanse 30mg"]["focus"] == 3.0
    assert combos["Lexapro 10mg only"]["days"] == 2
    assert combos["Lexapro 10mg only"]["focus"] == 2.0
    assert combos["Lexapro 10mg only"]["mood"] == 3.0
    assert combos["No meds"]["days"] == 4
    assert combos["No meds"]["focus"] == 1.0

    # Doctor Summary includes per-med counts, wear-off/crash, and Daily Medication Combinations
    summary = client.get("/api/summary/prescriber?today=2026-12-24&window_days=30").json()
    md = summary["markdown"]
    assert "Lexapro 10mg (daily morning) [Antidepressant]" in md
    assert "Vyvanse 30mg (as needed) [Stimulant]" in md
    assert "taken 2d, skipped 6d, 2 wearing-off, 1 crash" in md
    assert "taken 4d, skipped 4d" in md
    assert "### Daily Medication Combinations" in md
    assert "Lexapro 10mg + Vyvanse 30mg (2d)" in md
    assert "Lexapro 10mg only (2d)" in md

    # Export JSON & CSV include med_events cleanly
    exp_json = client.get("/api/export?format=json").json()
    assert any(len(p.get("med_events") or []) == 2 for p in exp_json["data"]["pulses"])

    exp_csv = client.get("/api/export?format=csv")
    assert exp_csv.status_code == 200
    rows = list(csv.DictReader(io.StringIO(exp_csv.text)))
    assert "med_events" in rows[0]
    assert any("Lexapro 10mg:took_med" in r["med_events"] and "Vyvanse 30mg:no_med" in r["med_events"] for r in rows)


def test_post_dose_curve_crash_fingerprint_and_prescriber_summary(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    vyv = client.post(
        "/api/medications",
        json={"name": "Vyvanse", "dose": "30mg", "med_type": "stimulant"},
    ).json()["medication"]
    lex = client.post(
        "/api/medications",
        json={"name": "Lexapro", "dose": "10mg", "med_type": "antidepressant"},
    ).json()["medication"]

    # 2 crash days: took at 08:00, peaked at 10:30 (+2.5h), crashed at 14:30 (+6.5h) with skipped_meal & caffeine
    for d in ("2026-12-20", "2026-12-21"):
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T08:00:00+00:00",
                "time_label": "08:00",
                "focus": 2,
                "mood": 2,
                "energy": 2,
                "med_events": [
                    {"med_id": lex["id"], "event": "took_med"},
                    {"med_id": vyv["id"], "event": "took_med"},
                ],
                "tags": ["caffeine"],
            },
        ).status_code == 200
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T10:30:00+00:00",
                "time_label": "10:30",
                "focus": 3,
                "mood": 3,
                "energy": 2,
            },
        ).status_code == 200
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T14:30:00+00:00",
                "time_label": "14:30",
                "focus": 1,
                "mood": 1,
                "energy": 1,
                "med_events": [{"med_id": vyv["id"], "event": "crash"}],
                "tags": ["skipped_meal"],
            },
        ).status_code == 200

    # 2 smooth med days (baseline without crash, without skipped_meal or caffeine)
    for d in ("2026-12-22", "2026-12-23"):
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T08:00:00+00:00",
                "time_label": "08:00",
                "focus": 2,
                "mood": 3,
                "energy": 2,
                "med_events": [
                    {"med_id": lex["id"], "event": "took_med"},
                    {"med_id": vyv["id"], "event": "took_med"},
                ],
                "tags": ["ate_protein"],
            },
        ).status_code == 200
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T11:00:00+00:00",
                "time_label": "11:00",
                "focus": 3,
                "mood": 3,
                "energy": 2,
            },
        ).status_code == 200
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T15:00:00+00:00",
                "time_label": "15:00",
                "focus": 2,
                "mood": 2,
                "energy": 2,
            },
        ).status_code == 200

    dash = client.get("/api/dashboard?today=2026-12-24&window_days=30").json()
    pdc = dash["analytics"]["post_dose_curve"]
    assert pdc["sufficient"] is True
    assert pdc["total_entries"] == 12
    assert pdc["peak_focus_window"] == "2–4h"
    buckets_by_key = {b["key"]: b for b in pdc["buckets"]}
    assert buckets_by_key["0_2"]["count"] == 4
    assert buckets_by_key["2_4"]["focus"] == 3.0
    assert buckets_by_key["6_8"]["count"] == 4
    assert buckets_by_key["6_8"]["crash_count"] == 2
    assert buckets_by_key["6_8"]["drop_count"] == 2
    assert buckets_by_key["6_8"]["focus"] == 1.5

    cfp = dash["analytics"]["crash_fingerprint"]
    assert cfp["has_signal"] is True
    assert cfp["crash_pulses"] == 2
    assert cfp["drop_pulses"] == 2
    assert cfp["crash_days"] == 2
    assert cfp["typical_post_dose_window"] == "6–8h"
    assert cfp["typical_clock_window"] == "2–4 PM"
    assert cfp["avg_hours_to_drop"] == 6.5
    top_tag_slugs = {t["tag"]: t for t in cfp["top_tags"]}
    assert "skipped_meal" in top_tag_slugs
    assert top_tag_slugs["skipped_meal"]["crash_pct"] == 100
    assert top_tag_slugs["skipped_meal"]["baseline_pct"] == 0
    assert "caffeine" in top_tag_slugs
    assert "6–8h post-dose" in cfp["summary"]

    summary = client.get("/api/summary/prescriber?today=2026-12-24&window_days=30").json()
    md = summary["markdown"]
    assert "**Post-dose response curve:**" in md
    assert "**Crash / wear-off fingerprint:**" in md
    assert "6–8h post-dose" in md


def test_timezone_awareness_and_travel_day_post_dose(tmp_path: Path, monkeypatch) -> None:
    """Focus Lab follows X-Timezone by default, preserves pulse tz, and computes cross-tz post-dose lag by UTC instant."""
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    import toolbox_core.tz as tz_mod

    fixed_utc = datetime(2026, 12, 25, 1, 30, 0, tzinfo=UTC)
    monkeypatch.setattr(
        tz_mod,
        "now_in_tz",
        lambda tz_name: fixed_utc.astimezone(ZoneInfo(tz_mod.validate_tz(tz_name) or "UTC")),
    )

    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg, coach_runner=FakeCoachRunner("ok"))
    client = TestClient(app)
    assert client.post("/api/auth/dev-login", json={"email": "admin@example.com"}).status_code == 200

    # New profile defaults to Auto ("") — NOT Chicago — and resolves X-Timezone
    prof = client.get("/api/profile", headers={"X-Timezone": "America/Los_Angeles"}).json()["profile"]
    assert prof["timezone"] == ""
    assert prof["effective_timezone"] == "America/Los_Angeles"

    # Dashboard without ?today= falls back to client's local date (Dec 24 PST, not Dec 25 UTC)
    dash = client.get("/api/dashboard", headers={"X-Timezone": "America/Los_Angeles"}).json()
    assert dash["today"] == "2026-12-24"
    assert dash["effective_timezone"] == "America/Los_Angeles"

    # Travel day: take stimulant at 08:00 PST (16:00Z), fly east, log crash at 17:00 EST (22:00Z)
    # True physical elapsed time = 6.0h (NOT 17:00 - 08:00 = 9.0h!)
    p1 = client.post(
        "/api/pulses",
        headers={"X-Timezone": "America/Los_Angeles"},
        json={
            "local_date": "2026-12-24",
            "time_label": "08:00",
            "occurred_at": "2026-12-24T16:00:00Z",
            "focus": 3,
            "med_event": "took_med",
        },
    )
    assert p1.status_code == 200
    assert p1.json()["pulse"]["tz"] == "America/Los_Angeles"

    p2 = client.post(
        "/api/pulses",
        headers={"X-Timezone": "America/New_York"},
        json={
            "local_date": "2026-12-24",
            "time_label": "17:00",
            "occurred_at": "2026-12-24T22:00:00Z",
            "focus": 1,
            "med_event": "crash",
            "note": "Post-flight dip",
        },
    )
    assert p2.status_code == 200
    assert p2.json()["pulse"]["tz"] == "America/New_York"

    # Editing note without changing time must preserve exact occurred_at instant!
    upd = client.patch(
        f"/api/pulses/{p2.json()['pulse']['id']}",
        headers={"X-Timezone": "America/Los_Angeles"},
        json={"note": "Post-flight dip updated"},
    )
    assert upd.status_code == 200
    assert upd.json()["pulse"]["occurred_at"] == "2026-12-24T22:00:00Z"

    # Pulse with missing time_label uses tz to determine local hour (2026-12-25T01:30Z = 17:30 PST -> evening, NOT morning!)
    p3 = client.post(
        "/api/pulses",
        headers={"X-Timezone": "America/Los_Angeles"},
        json={
            "local_date": "2026-12-24",
            "time_label": "",
            "occurred_at": "2026-12-25T01:30:00Z",
            "mood": 2,
        },
    )
    assert p3.status_code == 200

    dash2 = client.get("/api/dashboard", headers={"X-Timezone": "America/Los_Angeles"}).json()
    analytics = dash2["analytics"]
    assert analytics["med_comparison"]["avg_hours_to_drop"] == 6.0
    assert analytics["time_of_day"]["evening"]["count"] == 2  # 17:00 EST + 17:30 PST

    # Export filename honors toolbox_tz cookie
    client.cookies.set("toolbox_tz", "America/Los_Angeles")
    exp = client.get("/api/export?format=csv")
    assert exp.status_code == 200
    assert "focus-export-2026-12-24.csv" in exp.headers.get("Content-Disposition", "")
    assert "America/New_York" in exp.text

    # Invalid profile timezone rejected
    assert client.patch("/api/profile", json={"timezone": "Not/A_Zone"}).status_code == 400
