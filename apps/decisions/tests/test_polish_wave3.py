"""Wave 3 Polish tests for Decisions (POLISH-DECISIONS-1..4)."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from conftest import client_authed, guided_board, make_settings
from fastapi.testclient import TestClient

from app.guided import find_decisive_calls, find_priority_tensions, step_fingerprint
from app.main import STATIC_DIR, create_decisions_app
from app.push_reminders import (
    dispatch_all_due_revisit_pushes,
    dispatch_due_revisit_pushes_for_user,
    is_in_quiet_hours,
    is_revisit_ready,
)
from toolbox_core.push import PushClientError
from toolbox_core.shares import ShareClientError


class _FakePushClient:
    def __init__(self, *, configured: bool = True, fail_send: bool = False) -> None:
        self.configured = configured
        self.fail_send = fail_send
        self.synced: list[dict[str, Any]] = []
        self.deleted: list[str] = []
        self.sent: list[dict[str, Any]] = []
        self.expired_sub_ids: set[str] = set()

    def sync_subscription(self, **kwargs: Any) -> dict[str, Any]:
        self.synced.append(dict(kwargs))
        return {"ok": True, "sub_id": kwargs["sub"]["sub_id"]}

    def delete_subscription(self, *, sub_id: str, **_kwargs: Any) -> None:
        self.deleted.append(sub_id)

    def list_active_sub_ids(self, **_kwargs: Any) -> set[str] | None:
        return None

    def send_test(self, **kwargs: Any) -> dict[str, Any]:
        if self.fail_send:
            raise PushClientError("Worker temporarily unreachable.", status_code=502)
        self.sent.append(dict(kwargs))
        results = [
            {"sub_id": sid, "ok": False, "expired": True}
            for sid in sorted(self.expired_sub_ids)
        ]
        return {"ok": True, "sent": 1, "total": 1, "results": results}


class _FakeShareClient:
    def __init__(self, *, configured: bool = True) -> None:
        self.configured = configured
        self.public_origin = "https://public.example.com"
        self.published: dict[str, dict[str, Any]] = {}
        self.deleted: list[str] = []

    def publish_share(self, slug: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.configured:
            raise ShareClientError("Public sharing is not configured.", status_code=503)
        self.published[slug] = dict(payload)
        suffix = f"-{payload['title_slug']}" if payload.get("title_slug") else ""
        return {"ok": True, "slug": slug, "public_url": f"{self.public_origin}/s/{slug}{suffix}"}

    def delete_share(self, slug: str) -> bool:
        self.deleted.append(slug)
        self.published.pop(slug, None)
        return True


def _make_client_with_stubs(
    tmp_path: Path,
    *,
    email: str = "admin@example.com",
    push_client: Any = None,
    share_client: Any = None,
) -> tuple[TestClient, Any]:
    cfg = make_settings(tmp_path, dev_email=email)
    app = create_decisions_app(
        cfg,
        push_client=push_client,
        share_client=share_client,
        revisit_check_interval_seconds=0,
    )
    client = TestClient(app, base_url="http://127.0.0.1:8170")
    resp = client.post("/api/auth/dev")
    assert resp.status_code == 200
    return client, app


# ── POLISH-DECISIONS-1: Soft-Eliminate / Restore + gut_note ──────────────────


def test_polish_decisions_1_soft_eliminate_restore_cleanliness_and_gut_note(tmp_path: Path) -> None:
    client = client_authed(tmp_path)
    b = guided_board(client)
    dec_id = b["id"]
    opt_transfer = b["opts"]["Transfer"]
    opt_stay = b["opts"]["Stay"]
    opt_gap = b["opts"]["Take a gap term"]
    c_creative = b["crits"]["Creative Growth"]
    c_money = b["crits"]["Financial Safety"]

    # Complete pairwise ranking first so we can verify pairwise_completed_at survives option soft-eliminate/restore
    pw = client.post(
        f"/api/decisions/{dec_id}/criteria/pairwise",
        json={
            "comparisons": [
                {"a": c_creative, "b": c_money, "winner": c_creative},
            ]
        },
    )
    assert pw.status_code == 200
    pw_ts = pw.json()["decision"]["pairwise_completed_at"]
    assert pw_ts != ""

    # Pre-set chosen_option_id to opt_gap on active decision to verify elimination clears stale choice
    assert client.patch(f"/api/decisions/{dec_id}", json={"chosen_option_id": opt_gap}).status_code == 200

    # Invalid option status rejected with 400
    assert (
        client.patch(f"/api/decisions/{dec_id}/options/{opt_gap}", json={"status": "bogus"}).status_code
        == 400
    )

    # Soft-eliminate via dedicated action endpoint
    elim = client.post(f"/api/decisions/{dec_id}/options/{opt_gap}/eliminate")
    assert elim.status_code == 200
    elim_body = elim.json()
    assert elim_body["option"]["status"] == "eliminated"
    assert elim_body["decision"]["pairwise_completed_at"] == pw_ts
    assert elim_body["decision"]["chosen_option_id"] == ""
    assert elim_body["analysis"]["active_option_count"] == 2
    assert elim_body["analysis"]["eliminated_option_count"] == 1
    assert all(r["option_id"] != opt_gap for r in elim_body["analysis"]["rankings"])
    # Scores of eliminated option stay in DB while coverage stays clean at 100% over active options
    assert elim_body["analysis"]["coverage_pct"] == 100
    assert any(s["option_id"] == opt_gap for s in elim_body["decision"]["scores"])

    # Eliminated option cannot be committed or head-to-head checked while ruled out
    bad_commit = client.post(f"/api/decisions/{dec_id}/commit", json={"chosen_option_id": opt_gap})
    assert bad_commit.status_code == 400
    bad_check = client.post(
        f"/api/decisions/{dec_id}/guided/check",
        json={"option_a": opt_gap, "option_b": opt_stay, "criterion_id": c_creative, "answer": "a"},
    )
    assert bad_check.status_code == 400

    # Guided tensions & decisive calls ignore eliminated options cleanly
    tensions = find_priority_tensions(elim_body["decision"])
    assert all(t["favors_a_title"] != "Take a gap term" and t["favors_b_title"] != "Take a gap term" for t in tensions)
    calls = find_decisive_calls(elim_body["decision"])
    assert all(c["option_a"] != opt_gap and c["option_b"] != opt_gap for c in calls)

    # Restore via dedicated endpoint brings back rankings & preserved scores without breaking pairwise_completed_at
    rest = client.post(f"/api/decisions/{dec_id}/options/{opt_gap}/restore")
    assert rest.status_code == 200
    rest_body = rest.json()
    assert rest_body["option"]["status"] == "active"
    assert rest_body["decision"]["pairwise_completed_at"] == pw_ts
    assert rest_body["analysis"]["active_option_count"] == 3
    assert rest_body["analysis"]["eliminated_option_count"] == 0
    restored_rank = next(r for r in rest_body["analysis"]["rankings"] if r["option_id"] == opt_gap)
    assert restored_rank["weighted_score"] is not None

    # Save gut_reaction and gut_note on Gut-Check Card
    gut_res = client.patch(
        f"/api/decisions/{dec_id}/options/{opt_transfer}",
        json={"gut_reaction": "relief", "gut_note": "Immediate lightness when imagining studio classes"},
    )
    assert gut_res.status_code == 200
    assert gut_res.json()["option"]["gut_reaction"] == "relief"
    assert gut_res.json()["option"]["gut_note"] == "Immediate lightness when imagining studio classes"

    # Markdown export includes gut_note cleanly
    md = client.get(f"/api/export?format=md&decision_id={dec_id}")
    assert md.status_code == 200
    assert "Immediate lightness when imagining studio classes" in md.text

    # Frontend surfaces wire .option-item.eliminated, eliminate/restore endpoints, and gut_note in renderGutCheckCard
    opt_js = (STATIC_DIR / "js" / "views" / "options_criteria.js").read_text(encoding="utf-8")
    quick_js = (STATIC_DIR / "js" / "views" / "quick_compare.js").read_text(encoding="utf-8")
    scoring_js = (STATIC_DIR / "js" / "views" / "scoring.js").read_text(encoding="utf-8")
    assert "/eliminate" in opt_js and "/restore" in opt_js and "eliminated" in opt_js
    assert "/eliminate" in quick_js and "/restore" in quick_js and "eliminated" in quick_js
    assert "gut_note" in scoring_js and "gut-note-input" in scoring_js
    assert "gutCheckEpoch" in scoring_js and "gutOptEpochs" in scoring_js
    api_js = (STATIC_DIR / "js" / "api.js").read_text(encoding="utf-8")
    assert "runtime.gutNoteTimers" in api_js and "runtime.gutCheckEpoch" in api_js


# ── POLISH-DECISIONS-2: Guided Step 1 Disclosure Parity ──────────────────────


def test_polish_decisions_2_guided_step1_disclosure_parity(tmp_path: Path) -> None:
    client = client_authed(tmp_path)
    dec = client.post(
        "/api/decisions",
        json={
            "title": "Switch apartment?",
            "mode": "guided",
            "good_enough_bar": "Quiet bedroom and under $2,200/mo",
            "out_of_scope": "Buying a home next decade",
        },
    ).json()["decision"]
    assert dec["good_enough_bar"] == "Quiet bedroom and under $2,200/mo"
    assert dec["out_of_scope"] == "Buying a home next decade"

    fp_before = step_fingerprint(dec, "frame")
    patched = client.patch(
        f"/api/decisions/{dec['id']}",
        json={
            "good_enough_bar": "Short walk to transit and quiet sleep",
            "out_of_scope": "Furnishing upgrades",
        },
    ).json()["decision"]
    assert patched["good_enough_bar"] == "Short walk to transit and quiet sleep"
    assert patched["out_of_scope"] == "Furnishing upgrades"
    assert step_fingerprint(patched, "frame") != fp_before

    guided_steps_js = (STATIC_DIR / "js" / "views" / "guided_steps.js").read_text(encoding="utf-8")
    guided_core_js = (STATIC_DIR / "js" / "views" / "guided_core.js").read_text(encoding="utf-8")
    assert 'extra.className = "tb-disclosure"' in guided_steps_js
    assert "good_enough_bar" in guided_steps_js
    assert "out_of_scope" in guided_steps_js
    assert "good_enough_bar" in guided_core_js
    assert "out_of_scope" in guided_core_js
    assert "guidedFieldTimers" in guided_core_js


# ── POLISH-DECISIONS-3: Opt-in Revisit-Due Web Push Reminder ─────────────────


def test_polish_decisions_3_push_unconfigured_degrades_cleanly(tmp_path: Path) -> None:
    stub = _FakePushClient(configured=False)
    client, app = _make_client_with_stubs(tmp_path, push_client=stub)

    boot = client.get("/api/bootstrap").json()
    assert boot["capabilities"]["push_configured"] is False

    ps = client.get("/api/push/settings").json()
    assert ps["supported"] is True
    assert ps["configured"] is False
    assert ps["slots"][0]["id"] == "revisit"
    assert ps["slots"][0]["enabled"] is False

    summary = dispatch_all_due_revisit_pushes(app.state.db, stub, app.state.suite_prefs_db)
    assert summary == {"checked_users": 0, "sent": 0, "marked": 0}


def test_polish_decisions_3_opt_in_revisit_push_dispatch_and_idempotency(tmp_path: Path) -> None:
    # Pure clock helpers: quiet hours & slot-time gating
    assert is_in_quiet_hours(23 * 60, "22:00", "07:00") is True
    assert is_in_quiet_hours(6 * 60 + 30, "22:00", "07:00") is True
    assert is_in_quiet_hours(9 * 60, "22:00", "07:00") is False
    assert is_in_quiet_hours(14 * 60, "13:00", "15:00") is True
    assert is_in_quiet_hours(16 * 60, "13:00", "15:00") is False
    assert is_revisit_ready("2026-06-01", "2026-06-01", 8 * 60, "09:00") is False
    assert is_revisit_ready("2026-06-01", "2026-06-01", 9 * 60, "09:00") is True
    assert is_revisit_ready("2026-05-31", "2026-06-01", 7 * 60, "09:00") is True
    assert is_revisit_ready("2026-06-02", "2026-06-01", 12 * 60, "09:00") is False

    push_stub = _FakePushClient(configured=True)
    client, app = _make_client_with_stubs(tmp_path, push_client=push_stub)

    boot = client.get("/api/bootstrap").json()
    assert boot["capabilities"]["push_configured"] is True

    # Pin UTC timezone and quiet hours (22:00-07:00) in Suite Settings
    assert (
        client.patch(
            "/api/suite/settings",
            json={
                "timezone_mode": "pinned",
                "timezone": "UTC",
                "quiet_hours_start": "22:00",
                "quiet_hours_end": "07:00",
            },
        ).status_code
        == 200
    )

    # Create and commit a decision with revisit_date = 2026-06-01
    created = client.post(
        "/api/decisions",
        json={"title": "Take the sabbatical?", "options": [{"title": "Yes"}, {"title": "No"}]},
    ).json()["decision"]
    opt_yes = created["options"][0]["id"]
    assert (
        client.post(
            f"/api/decisions/{created['id']}/commit",
            json={
                "chosen_option_id": opt_yes,
                "decision_reason": "Time to recharge",
                "revisit_date": "2026-06-01",
            },
        ).status_code
        == 200
    )

    # Subscribe device — reminders synced to Worker KV must be empty (no daily cron spam!)
    sub_resp = client.post(
        "/api/push/subscribe",
        json={
            "endpoint": "https://fcm.googleapis.com/fcm/send/dec-sub-1",
            "p256dh": "B" * 87,
            "auth": "A" * 22,
            "device_label": "Linux Browser",
        },
    )
    assert sub_resp.status_code == 200
    app.state.push_dispatcher.flush(timeout=5.0)
    assert push_stub.synced
    assert push_stub.synced[-1]["reminders"] == []

    # Opt-in default: revisit slot is OFF, so even on 2026-06-01 10:00 nothing is sent
    user_row = app.state.db.list_users_with_push_subscriptions()[0]
    res_off = dispatch_due_revisit_pushes_for_user(
        app.state.db,
        push_stub,
        app.state.suite_prefs_db,
        user_row,
        now_utc=datetime(2026, 6, 1, 10, 0, tzinfo=UTC),
    )
    assert res_off["sent"] == 0 and res_off["skipped_reason"] == "slot_disabled"
    assert push_stub.sent == []

    # Enable opt-in revisit reminder at 09:00
    pref_resp = client.put(
        "/api/push/preferences",
        json={"enabled": True, "revisit_enabled": True, "revisit_time": "09:00"},
    )
    assert pref_resp.status_code == 200
    app.state.push_dispatcher.flush(timeout=5.0)
    # Clear any send triggered by current real wall clock if 2026-06-01 <= real today
    push_stub.sent.clear()
    with app.state.db._connect() as conn:
        conn.execute("DELETE FROM revisit_push_log")

    # Quiet hours (02:00 UTC) -> skipped
    res_quiet = dispatch_due_revisit_pushes_for_user(
        app.state.db,
        push_stub,
        app.state.suite_prefs_db,
        user_row,
        now_utc=datetime(2026, 6, 1, 2, 0, tzinfo=UTC),
    )
    assert res_quiet["sent"] == 0 and res_quiet["skipped_reason"] == "quiet_hours"

    # Before slot time (08:30 UTC on revisit_date) -> skipped
    res_early = dispatch_due_revisit_pushes_for_user(
        app.state.db,
        push_stub,
        app.state.suite_prefs_db,
        user_row,
        now_utc=datetime(2026, 6, 1, 8, 30, tzinfo=UTC),
    )
    assert res_early["sent"] == 0 and res_early["skipped_reason"] == "none_due"

    # Transient Worker failure does NOT mark decision as notified
    push_stub.fail_send = True
    res_err = dispatch_due_revisit_pushes_for_user(
        app.state.db,
        push_stub,
        app.state.suite_prefs_db,
        user_row,
        now_utc=datetime(2026, 6, 1, 9, 5, tzinfo=UTC),
    )
    assert res_err["sent"] == 0 and res_err["skipped_reason"] == "send_error"
    assert app.state.db.list_revisit_push_log(user_row["id"]) == []

    # Recovery: sends ONE calm ping and records idempotency entry
    push_stub.fail_send = False
    res_ok = dispatch_due_revisit_pushes_for_user(
        app.state.db,
        push_stub,
        app.state.suite_prefs_db,
        user_row,
        now_utc=datetime(2026, 6, 1, 9, 10, tzinfo=UTC),
    )
    assert res_ok["sent"] == 1 and res_ok["marked"] == 1
    assert len(push_stub.sent) == 1
    assert "Take the sabbatical?" in push_stub.sent[0]["body"]
    assert push_stub.sent[0]["url"] == f"/#tab=journal&checkin={created['id']}"
    assert push_stub.sent[0]["tag"] == f"decisions-revisit-{created['id']}"

    # Subsequent checks on the same day AND next day NEVER spam!
    for check_dt in (
        datetime(2026, 6, 1, 14, 0, tzinfo=UTC),
        datetime(2026, 6, 2, 10, 0, tzinfo=UTC),
    ):
        res_dup = dispatch_due_revisit_pushes_for_user(
            app.state.db,
            push_stub,
            app.state.suite_prefs_db,
            user_row,
            now_utc=check_dt,
        )
        assert res_dup["sent"] == 0 and res_dup["skipped_reason"] == "none_due"
    assert len(push_stub.sent) == 1

    # Reopening and committing with a NEW revisit_date allows one ping on the new date
    assert client.post(f"/api/decisions/{created['id']}/reopen").status_code == 200
    assert (
        client.post(
            f"/api/decisions/{created['id']}/commit",
            json={"chosen_option_id": opt_yes, "revisit_date": "2026-09-01"},
        ).status_code
        == 200
    )
    app.state.push_dispatcher.flush(timeout=5.0)
    push_stub.sent.clear()
    with app.state.db._connect() as conn:
        conn.execute("DELETE FROM revisit_push_log WHERE revisit_date = '2026-09-01'")

    res_new_date = dispatch_all_due_revisit_pushes(
        app.state.db,
        push_stub,
        app.state.suite_prefs_db,
        now_utc=datetime(2026, 9, 1, 9, 30, tzinfo=UTC),
    )
    assert res_new_date["sent"] == 1 and res_new_date["marked"] == 1

    # Test push endpoint uses Decisions test payload builder
    test_res = client.post("/api/push/test", json={})
    assert test_res.status_code == 200 and test_res.json()["ok"] is True

    # Unsubscribe cleans up device
    del_sub = client.delete(
        "/api/push/subscribe",
        params={"endpoint": "https://fcm.googleapis.com/fcm/send/dec-sub-1"},
    )
    assert del_sub.status_code == 200
    assert del_sub.json()["subscriptions_count"] == 0

    # Frontend auth.js wires push.js lifecycle helpers
    auth_js = (STATIC_DIR / "js" / "auth.js").read_text(encoding="utf-8")
    assert "syncPushSubscriptionOnLoad" in auth_js
    assert "disablePushOnThisDevice" in auth_js


def test_polish_decisions_3_multi_due_consolidation_reviewed_skip_and_expired_prune(tmp_path: Path) -> None:
    push_stub = _FakePushClient(configured=True)
    cfg = make_settings(tmp_path)
    app = create_decisions_app(cfg, push_client=push_stub, revisit_check_interval_seconds=60.0)
    with TestClient(app, base_url="http://127.0.0.1:8170") as client:
        assert client.post("/api/auth/dev").status_code == 200
        assert (
            client.patch("/api/suite/settings", json={"timezone_mode": "pinned", "timezone": "UTC"}).status_code
            == 200
        )
        sub_res = client.post(
            "/api/push/subscribe",
            json={
                "endpoint": "https://fcm.googleapis.com/fcm/send/dec-multi-1",
                "p256dh": "B" * 87,
                "auth": "A" * 22,
                "device_label": "Android PWA",
            },
        )
        assert sub_res.status_code == 200
        sub_id = sub_res.json()["sub_id"]
        assert (
            client.put("/api/push/preferences", json={"enabled": True, "revisit_enabled": True, "revisit_time": "09:00"}).status_code
            == 200
        )

        # Create 3 decisions due on/before 2026-07-01: 2 unreviewed + 1 already reviewed
        ids: list[str] = []
        for title in ("First due choice", "Second due choice", "Already reviewed choice"):
            dec = client.post(
                "/api/decisions",
                json={"title": title, "options": [{"title": "Opt A"}, {"title": "Opt B"}]},
            ).json()["decision"]
            assert (
                client.post(
                    f"/api/decisions/{dec['id']}/commit",
                    json={"chosen_option_id": dec["options"][0]["id"], "revisit_date": "2026-07-01"},
                ).status_code
                == 200
            )
            ids.append(dec["id"])

        # Log an outcome on the 3rd decision so it must NEVER trigger a push
        assert (
            client.post(
                f"/api/decisions/{ids[2]}/outcomes",
                json={"outcome_rating": "glad", "worry_happened": "no", "takeaway": "All good"},
            ).status_code
            == 200
        )
        app.state.push_dispatcher.flush(timeout=5.0)
        push_stub.sent.clear()
        with app.state.db._connect() as conn:
            conn.execute("DELETE FROM revisit_push_log")

        # Mark sub_id as expired in Worker response to verify automatic pruning
        push_stub.expired_sub_ids.add(sub_id)
        summary = dispatch_all_due_revisit_pushes(
            app.state.db,
            push_stub,
            app.state.suite_prefs_db,
            now_utc=datetime(2026, 7, 1, 10, 0, tzinfo=UTC),
        )
        # Consolidates the 2 unreviewed due decisions into ONE ping and ignores the reviewed 3rd
        assert summary == {"checked_users": 1, "sent": 1, "marked": 2}
        assert len(push_stub.sent) == 1
        assert "(+1 more)" in push_stub.sent[0]["body"]
        assert push_stub.sent[0]["url"] == "/#tab=journal"
        # Expired subscription was pruned automatically
        assert app.state.db.list_push_subscriptions("admin@example.com") == []


def test_polish_decisions_3_concurrent_revisit_dispatch_is_serialized(tmp_path: Path) -> None:
    """Overlapping periodic loop + event-driven checks must never double-send a revisit push."""
    first_send_entered = threading.Event()
    allow_send_finish = threading.Event()
    second_started = threading.Event()

    class _SlowPushClient(_FakePushClient):
        def __init__(self, *, configured: bool = True) -> None:
            super().__init__(configured=configured)
            self.gate_send = False

        def send_test(self, **kwargs: Any) -> dict[str, Any]:
            if self.gate_send:
                first_send_entered.set()
                allow_send_finish.wait(timeout=5.0)
            return super().send_test(**kwargs)

    push_stub = _SlowPushClient(configured=True)
    client, app = _make_client_with_stubs(tmp_path, push_client=push_stub)
    assert (
        client.patch("/api/suite/settings", json={"timezone_mode": "pinned", "timezone": "UTC"}).status_code == 200
    )
    assert (
        client.post(
            "/api/push/subscribe",
            json={
                "endpoint": "https://fcm.googleapis.com/fcm/send/dec-race-1",
                "p256dh": "B" * 87,
                "auth": "A" * 22,
                "device_label": "Desktop Browser",
            },
        ).status_code
        == 200
    )
    assert (
        client.put(
            "/api/push/preferences",
            json={"enabled": True, "revisit_enabled": True, "revisit_time": "09:00"},
        ).status_code
        == 200
    )
    dec = client.post(
        "/api/decisions",
        json={"title": "Concurrent push check", "options": [{"title": "A"}, {"title": "B"}]},
    ).json()["decision"]
    assert (
        client.post(
            f"/api/decisions/{dec['id']}/commit",
            json={"chosen_option_id": dec["options"][0]["id"], "revisit_date": "2026-08-01"},
        ).status_code
        == 200
    )
    app.state.push_dispatcher.flush(timeout=5.0)
    push_stub.sent.clear()
    with app.state.db._connect() as conn:
        conn.execute("DELETE FROM revisit_push_log")

    user_row = app.state.db.list_users_with_push_subscriptions()[0]
    check_time = datetime(2026, 8, 1, 10, 0, tzinfo=UTC)
    push_stub.gate_send = True

    def _run_second() -> dict[str, int]:
        second_started.set()
        return dispatch_all_due_revisit_pushes(
            app.state.db,
            push_stub,
            app.state.suite_prefs_db,
            now_utc=check_time,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut1 = pool.submit(
            dispatch_due_revisit_pushes_for_user,
            app.state.db,
            push_stub,
            app.state.suite_prefs_db,
            user_row,
            now_utc=check_time,
        )
        assert first_send_entered.wait(timeout=5.0)
        fut2 = pool.submit(_run_second)
        assert second_started.wait(timeout=5.0)
        # While fut1 holds the per-user dispatch lock inside send_test, fut2 must block rather than double-send
        assert not fut2.done()
        allow_send_finish.set()
        res1 = fut1.result(timeout=5.0)
        res2 = fut2.result(timeout=5.0)

    assert res1["sent"] == 1 and res1["marked"] == 1
    assert res2["sent"] == 0 and res2["marked"] == 0
    assert len(push_stub.sent) == 1


# ── POLISH-DECISIONS-4: Read-only Shared Decision Brief ──────────────────────


def test_polish_decisions_4_share_unconfigured_degrades_cleanly(tmp_path: Path) -> None:
    # Default real WorkerShareClient with empty share env vars degrades cleanly to 503
    client, _app = _make_client_with_stubs(tmp_path, share_client=None)

    assert client.get("/api/bootstrap").json()["capabilities"]["share_enabled"] is False
    st = client.get("/api/shares/settings").json()
    assert st["supported"] is True and st["configured"] is False

    dec = client.post("/api/decisions", json={"title": "Unconfigured share test"}).json()["decision"]
    pub = client.post("/api/shares", json={"item_type": "decision", "item_id": dec["id"]})
    assert pub.status_code == 503


def test_polish_decisions_4_share_brief_privacy_ownership_and_delete_cascade(tmp_path: Path) -> None:
    share_stub = _FakeShareClient(configured=True)
    client, app = _make_client_with_stubs(tmp_path, share_client=share_stub)

    # Set suite share_name
    assert client.patch("/api/suite/settings", json={"share_name": "Sam"}).status_code == 200
    assert client.get("/api/bootstrap").json()["capabilities"]["share_enabled"] is True

    # Create rich decision with options, pros/cons, criteria/scores, ruled-out option, worries, and commitment
    dec = client.post(
        "/api/decisions",
        json={
            "title": "Where to live next year?",
            "mode": "deep",
            "reversibility": "costly",
            "core_question": "Does a closer commute outweigh the extra rent?",
            "brain_dump": "SECRET_PRIVATE_BRAIN_DUMP_DO_NOT_LEAK",
            "good_enough_bar": "Quiet apartment under 30 min commute",
            "out_of_scope": "Buying property",
            "options": [
                {
                    "title": "Downtown loft",
                    "summary": "10 min walk to office",
                    "pros": ["Walkable neighborhood"],
                    "cons": ["Higher monthly rent"],
                },
                {
                    "title": "Renew current lease",
                    "summary": "Zero moving cost",
                    "pros": ["Lower rent"],
                    "cons": ["45 min commute"],
                },
                {"title": "Far suburb house", "summary": "Long highway drive"},
            ],
            "criteria": [
                {"name": "Daily Commute", "weight": 5},
                {"name": "Monthly Cost", "weight": 4, "is_dealbreaker": True},
            ],
            "parked": [{"kind": "worry", "text": "Moving weekend logistics"}],
        },
    ).json()["decision"]
    dec_id = dec["id"]
    opt_loft, opt_renew, opt_suburb = dec["options"]
    c_commute, c_cost = dec["criteria"]

    client.post(f"/api/decisions/{dec_id}/options/{opt_suburb['id']}/eliminate")
    client.put(
        f"/api/decisions/{dec_id}/scores",
        json={"option_id": opt_loft["id"], "criterion_id": c_commute["id"], "score": 5},
    )
    client.put(
        f"/api/decisions/{dec_id}/scores",
        json={"option_id": opt_loft["id"], "criterion_id": c_cost["id"], "score": 3},
    )
    client.put(
        f"/api/decisions/{dec_id}/scores",
        json={"option_id": opt_renew["id"], "criterion_id": c_commute["id"], "score": 2},
    )
    client.put(
        f"/api/decisions/{dec_id}/scores",
        json={"option_id": opt_renew["id"], "criterion_id": c_cost["id"], "score": 5},
    )
    client.patch(
        f"/api/decisions/{dec_id}/options/{opt_loft['id']}",
        json={"gut_reaction": "relief", "gut_note": "Excited to walk to work"},
    )
    client.patch(
        f"/api/decisions/{dec_id}",
        json={"stress_test": {"premortem": "Street noise at night", "mitigation": "Tour unit after 9pm"}},
    )
    client.post(
        f"/api/decisions/{dec_id}/commit",
        json={
            "chosen_option_id": opt_loft["id"],
            "decision_reason": "Reclaims 7 hours of commute every week.",
            "first_step": "Schedule evening noise tour.",
            "pivot_trigger": "Reconsider if renewal jumps > 10%.",
            "confidence": 4,
            "revisit_date": "2026-10-01",
        },
    )

    # Preview route returns curated defaults
    prev = client.get(f"/api/shares/item/decision/{dec_id}")
    assert prev.status_code == 200
    prev_body = prev.json()
    assert prev_body["configured"] is True
    assert prev_body["share_name"] == "Sam"
    assert prev_body["preview"]["title"] == "Where to live next year?"
    assert prev_body["preview"]["rating"] == "Confidence 4/5"
    assert prev_body["preview"]["notes"] == "Reclaims 7 hours of commute every week."

    # Publish share brief
    pub = client.post(
        "/api/shares",
        json={
            "item_type": "decision",
            "item_id": dec_id,
            "include_rating": True,
            "personal_note": "Let's walk through the pros/cons tonight.",
            "include_byline": True,
            "expires_in_days": 30,
        },
    )
    assert pub.status_code == 200
    slug = pub.json()["share"]["slug"]
    card = share_stub.published[slug]

    assert card["kind"] == "item"
    assert card["badge"] == "Decided Brief"
    assert card["title"] == "Where to live next year?"
    assert card["subtitle"] == "Does a closer commute outweigh the extra rent?"
    assert card["rating"] == "Confidence 4/5"
    assert card["shared_by"] == "Sam"
    assert card["personal_note"] == "Let's walk through the pros/cons tonight."
    assert card["accent"]["light"] == "#0e6478"

    facts_by_label = {f["label"]: f["value"] for f in card["facts"]}
    assert "Decided" in facts_by_label["Status"]
    assert "Downtown loft" in facts_by_label["Choice"]
    assert "Daily Commute (5/5)" in facts_by_label["Priorities"]
    assert "Monthly Cost (4/5 · Must-Have)" in facts_by_label["Priorities"]

    desc = card["description"]
    assert "Downtown loft [Chosen]" in desc
    assert "Walkable neighborhood" in desc
    assert "Higher monthly rent" in desc
    assert "Ruled out: Far suburb house" in desc
    assert "Street noise at night" in desc
    assert "Moving weekend logistics" in desc
    assert "Reclaims 7 hours of commute every week." in desc

    # Strict PII / private field scrubbing
    serialized = str(card)
    assert "admin@example.com" not in serialized
    assert dec_id not in serialized
    assert "SECRET_PRIVATE_BRAIN_DUMP_DO_NOT_LEAK" not in serialized

    # Settings -> This App lists active share
    st = client.get("/api/suite/settings").json()
    assert st["shares"]["shares_count"] == 1

    # Per-user ownership: member cannot view or share admin's decision
    member_cfg = make_settings(tmp_path, dev_email="member@example.com")
    member_app = create_decisions_app(member_cfg, share_client=share_stub, revisit_check_interval_seconds=0)
    member_client = TestClient(member_app, base_url="http://127.0.0.1:8170")
    assert member_client.post("/api/auth/dev").status_code == 200
    assert member_client.get(f"/api/shares/item/decision/{dec_id}").status_code == 404
    assert member_client.post("/api/shares", json={"item_type": "decision", "item_id": dec_id}).status_code == 404

    # Deleting the decision cascades revocation to Worker KV + clears local public_shares
    assert client.delete(f"/api/decisions/{dec_id}").status_code == 200
    assert slug in share_stub.deleted
    assert client.get("/api/suite/settings").json()["shares"]["shares_count"] == 0

    # Frontend surfaces wire #dec-share-btn and openShareModal
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    events_js = (STATIC_DIR / "js" / "events.js").read_text(encoding="utf-8")
    commit_js = (STATIC_DIR / "js" / "views" / "commit.js").read_text(encoding="utf-8")
    assert 'id="dec-share-btn"' in html
    assert "openShareModal" in events_js
    assert "openShareModal" in commit_js
