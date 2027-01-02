"""Guided mode steps, tension selection, cycle detection, DB closure, and usage quota tests."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from conftest import client_authed, guided_board, make_settings
from fastapi.testclient import TestClient

from app.db import DecisionsDB
from app.guided import (
    ai_context_bundle,
    apply_check_answer,
    check_key,
    detect_intransitive_cycles,
    find_priority_tensions,
    infer_full_comparisons,
    step_fingerprint,
)
from app.main import create_decisions_app


def test_guided_is_default_mode_with_six_steps(tmp_path: Path) -> None:
    from app.main import STATIC_DIR

    client = client_authed(tmp_path)
    me = client.get("/api/bootstrap").json()
    assert me["profile"]["default_mode"] == "guided"
    dec = client.post("/api/decisions", json={"brain_dump": "Move cities?"}).json()["decision"]
    assert dec["mode"] == "guided"
    assert dec["guided"] == {"max_step_reached": 1}
    moved = client.patch(f"/api/decisions/{dec['id']}", json={"current_step": 9}).json()["decision"]
    assert moved["current_step"] == 6
    assert moved["guided"]["max_step_reached"] == 6
    # Stepping back preserves max_step_reached so previously seen steps remain accessible
    back = client.patch(f"/api/decisions/{dec['id']}", json={"current_step": 2}).json()["decision"]
    assert back["current_step"] == 2
    assert back["guided"]["max_step_reached"] == 6
    # Legacy /promote endpoint is retired (Quick/Deep merged into Manual)
    assert client.post(f"/api/decisions/{dec['id']}/promote").status_code == 404

    # Frontend step gating & explicit robot-icon AI triggers
    guided_steps_js = (STATIC_DIR / "js" / "views" / "guided_steps.js").read_text(encoding="utf-8")
    guided_core_js = (STATIC_DIR / "js" / "views" / "guided_core.js").read_text(encoding="utf-8")
    workbench_js = (STATIC_DIR / "js" / "views" / "workbench.js").read_text(encoding="utf-8")
    options_js = (STATIC_DIR / "js" / "views" / "options_criteria.js").read_text(encoding="utf-8")
    commit_js = (STATIC_DIR / "js" / "views" / "commit.js").read_text(encoding="utf-8")
    assert "ensureGuide(" not in guided_steps_js
    assert "ensureGuide(" not in guided_core_js
    assert "willNextStepTriggerAi" in workbench_js
    assert "getNextStepGate" in workbench_js
    assert "syncStepFooter" in workbench_js
    assert "isDecisionBusy" in guided_core_js
    assert "checkQuestionsComplete" in guided_core_js
    assert 'tbIcon("robot"' in workbench_js
    assert "btn.disabled = true" in workbench_js
    assert 'label: "Clarify"' in options_js
    assert 'icon: "robot"' in options_js
    assert 'variant: "ai"' in options_js
    assert "autoGenCommitTried" not in commit_js


def test_guided_frame_guide_and_answers_feed_context(tmp_path: Path) -> None:
    client = client_authed(tmp_path)
    dec = client.post("/api/decisions", json={"brain_dump": "Move cities?"}).json()["decision"]
    resp = client.post(f"/api/decisions/{dec['id']}/guide", json={"step": "frame"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "fallback"
    assert body["guide"]["questions"]
    # Cached on second call
    again = client.post(f"/api/decisions/{dec['id']}/guide", json={"step": "frame"}).json()
    assert again["source"] == "cache"

    q = body["guide"]["questions"][0]["question"]
    saved = client.post(f"/api/decisions/{dec['id']}/guided/frame", json={"answers": {q: "This week"}}).json()
    assert saved["decision"]["guided"]["frame_answers"] == {q: "This week"}
    cleared = client.post(f"/api/decisions/{dec['id']}/guided/frame", json={"answers": {q: ""}}).json()
    assert cleared["decision"]["guided"]["frame_answers"] == {}

    bundle = {"brain_dump": "notes", "guided": {"frame_answers": {"Deadline?": "Friday"}}}
    assert "Deadline? → Friday" in ai_context_bundle(bundle)["brain_dump"]
    assert client.post(f"/api/decisions/{dec['id']}/guide", json={"step": "nope"}).status_code == 400


def test_guided_rank_asks_only_conflicting_pairs_and_applies(tmp_path: Path) -> None:
    client = client_authed(tmp_path)
    b = guided_board(client)
    body = client.post(f"/api/decisions/{b['id']}/guide", json={"step": "rank"}).json()
    qs = body["guide"]["questions"]
    pairs = {frozenset((q["a_id"], q["b_id"])) for q in qs}
    cg, fs, fn = b["crits"]["Creative Growth"], b["crits"]["Financial Safety"], b["crits"]["Friends Nearby"]
    assert frozenset((cg, fs)) in pairs
    assert frozenset((cg, fn)) in pairs
    assert frozenset((fs, fn)) not in pairs  # they agree, so no forced choice
    assert body["decision"]["guided"]["rank_base_weights"][fs] == 4

    answers = [{"a": q["a_id"], "b": q["b_id"], "winner": cg} for q in qs]
    ranked = client.post(f"/api/decisions/{b['id']}/guided/rank", json={"answers": answers}).json()
    weights = {c["name"]: c["weight"] for c in ranked["decision"]["criteria"]}
    assert weights["Creative Growth"] == 5
    assert weights["Financial Safety"] > weights["Friends Nearby"]  # inferred from starting weights
    assert min(weights.values()) >= 2
    assert ranked["decision"]["pairwise_completed_at"]
    assert len(ranked["decision"]["guided"]["rank_answers"]) == len(qs)


def test_guided_check_adjusts_decisive_ratings(tmp_path: Path) -> None:
    client = client_authed(tmp_path)
    b = guided_board(client)
    body = client.post(f"/api/decisions/{b['id']}/guide", json={"step": "check"}).json()
    qs = body["guide"]["questions"]
    assert qs and len(qs) <= 3
    q = qs[0]
    flip = "b" if q["assumed"] == "a" else "a"
    resp = client.post(
        f"/api/decisions/{b['id']}/guided/check",
        json={"option_a": q["option_a"], "option_b": q["option_b"], "criterion_id": q["criterion_id"], "answer": flip},
    )
    assert resp.status_code == 200
    dec = resp.json()["decision"]
    sc = {(s["option_id"], s["criterion_id"]): s["score"] for s in dec["scores"]}
    sa, sb = sc[(q["option_a"], q["criterion_id"])], sc[(q["option_b"], q["criterion_id"])]
    assert (sa > sb) if flip == "a" else (sb > sa)
    assert len(dec["guided"]["check_answered"]) == 1
    # Answered call is not asked again
    again = client.post(f"/api/decisions/{b['id']}/guide", json={"step": "check", "refresh": True}).json()
    keys = {(x["option_a"], x["option_b"], x["criterion_id"]) for x in again["guide"]["questions"]}
    assert (q["option_a"], q["option_b"], q["criterion_id"]) not in keys


def test_guided_pure_helpers() -> None:
    assert apply_check_answer(2, 4, "a") == (4, 2)
    assert apply_check_answer(3, 3, "a") == (4, 3)
    assert apply_check_answer(5, 5, "b") == (4, 5)
    assert apply_check_answer(2, 5, "same") == (4, 4)
    assert apply_check_answer(4, 2, "a") == (4, 2)

    comps = infer_full_comparisons(
        ["x", "y", "z"], [{"a": "x", "b": "y", "winner": "x"}, {"a": "y", "b": "z", "winner": "y"}], {}
    )
    by_pair = {(c["a"], c["b"]): c["winner"] for c in comps}
    assert by_pair[("x", "z")] == "x"  # transitivity
    comps2 = infer_full_comparisons(["x", "y"], [], {"x": 2, "y": 4})
    assert comps2 == [{"a": "x", "b": "y", "winner": "y"}]

    # Cyclic preferences (x > y > z > x) should fall back to base weights/tie rather than list order
    cyc = infer_full_comparisons(
        ["x", "y", "z", "w"],
        [
            {"a": "x", "b": "y", "winner": "x"},
            {"a": "y", "b": "z", "winner": "y"},
            {"a": "z", "b": "x", "winner": "z"},
            {"a": "y", "b": "w", "winner": "y"},
        ],
        {"x": 3, "z": 3, "w": 3},
    )
    by_cyc = {(c["a"], c["b"]): c["winner"] for c in cyc}
    assert by_cyc[("x", "w")] == "x"  # x reaches w, w does not reach x
    # y vs w was explicit; check an unasked pair inside a 4-cycle falls back symmetrically
    cyc4 = infer_full_comparisons(
        ["a", "b", "c", "d"],
        [
            {"a": "a", "b": "b", "winner": "a"},
            {"a": "b", "b": "c", "winner": "b"},
            {"a": "c", "b": "d", "winner": "c"},
            {"a": "d", "b": "a", "winner": "d"},
        ],
        {"a": 3, "b": 3, "c": 3, "d": 3},
    )
    by_cyc4 = {(c["a"], c["b"]): c["winner"] for c in cyc4}
    assert by_cyc4[("a", "c")] == "tie"
    assert by_cyc4[("b", "d")] == "tie"


def test_guided_fingerprint_atomic_storage_and_check_answer_id(tmp_path: Path) -> None:
    client = client_authed(tmp_path)
    b = guided_board(client)

    # Frame guide stays cached even after answering Step 1 chips (doesn't wipe Step 1 questions!)
    r1 = client.post(f"/api/decisions/{b['id']}/guide", json={"step": "frame"}).json()
    assert r1["source"] == "fallback"
    q = r1["guide"]["questions"][0]["question"]
    client.post(f"/api/decisions/{b['id']}/guided/frame", json={"answers": {q: "This month"}})
    r2 = client.post(f"/api/decisions/{b['id']}/guide", json={"step": "frame"}).json()
    assert r2["source"] == "cache"

    # Concurrent/sequential step notes do not overwrite each other
    client.post(f"/api/decisions/{b['id']}/guide", json={"step": "options"})
    dec_after = client.get(f"/api/decisions/{b['id']}").json()["decision"]
    assert "frame" in dec_after["guided"]["notes"]
    assert "options" in dec_after["guided"]["notes"]

    # Rank fingerprint reacts to score changes, and Priorities fingerprint reacts to open parked worries
    fp_pri_before = step_fingerprint(dec_after, "priorities")
    client.post(
        f"/api/decisions/{b['id']}/parked",
        json={"kind": "worry", "text": "Long-term career income in art"},
    )
    dec_parked = client.get(f"/api/decisions/{b['id']}").json()["decision"]
    assert step_fingerprint(dec_parked, "priorities") != fp_pri_before

    fp_rank_before = step_fingerprint(dec_parked, "rank")
    client.put(
        f"/api/decisions/{b['id']}/scores",
        json={"option_id": b["opts"]["Transfer"], "criterion_id": b["crits"]["Financial Safety"], "score": 4},
    )
    dec_scored = client.get(f"/api/decisions/{b['id']}").json()["decision"]
    assert step_fingerprint(dec_scored, "rank") != fp_rank_before

    # Guided check persists the exact winning option_id (or "same"), not positional "a"/"b"
    chk = client.post(f"/api/decisions/{b['id']}/guide", json={"step": "check"}).json()["guide"]["questions"][0]
    key = check_key(chk["option_a"], chk["option_b"], chk["criterion_id"])
    res = client.post(
        f"/api/decisions/{b['id']}/guided/check",
        json={
            "option_a": chk["option_a"],
            "option_b": chk["option_b"],
            "criterion_id": chk["criterion_id"],
            "answer": "b",
        },
    ).json()["decision"]
    assert res["guided"]["check_answers"][key] == chk["option_b"]


def test_guided_single_call_drafts_options_and_priorities_when_empty(tmp_path: Path) -> None:
    client = client_authed(tmp_path)
    dec = client.post("/api/decisions", json={"title": "Should I transfer to art school?"}).json()["decision"]
    assert dec["options"] == []
    assert dec["criteria"] == []

    # Empty Step 2: ONE guide call drafts options + observation (no separate suggestions card)
    r_opt = client.post(f"/api/decisions/{dec['id']}/guide", json={"step": "options"}).json()
    assert len(r_opt["decision"]["options"]) == 4
    assert r_opt["guide"]["observation"]
    assert r_opt["guide"]["suggestions"] == []
    # Immediate re-call hits cache without duplicating options
    r_opt_cached = client.post(f"/api/decisions/{dec['id']}/guide", json={"step": "options"}).json()
    assert r_opt_cached["source"] == "cache"
    assert len(r_opt_cached["decision"]["options"]) == 4
    # Explicit "Spot what's missing" (refresh=True) reviews the populated board instead of re-drafting
    r_opt_spot = client.post(f"/api/decisions/{dec['id']}/guide", json={"step": "options", "refresh": True}).json()
    assert len(r_opt_spot["decision"]["options"]) == 4
    assert isinstance(r_opt_spot["guide"]["suggestions"], list)

    # Empty Step 3: ONE guide call drafts priorities + observation
    r_crit = client.post(f"/api/decisions/{dec['id']}/guide", json={"step": "priorities"}).json()
    assert len(r_crit["decision"]["criteria"]) >= 4
    assert r_crit["guide"]["observation"]
    assert r_crit["guide"]["suggestions"] == []
    r_crit_cached = client.post(f"/api/decisions/{dec['id']}/guide", json={"step": "priorities"}).json()
    assert r_crit_cached["source"] == "cache"
    assert len(r_crit_cached["decision"]["criteria"]) == len(r_crit["decision"]["criteria"])


def test_guided_rank_never_persists_fallback_scores_when_api_key_set(tmp_path: Path) -> None:
    class FailingThenGoodScorer:
        usage_model = "gemini-test"

        def __init__(self) -> None:
            self.calls = 0

        def generate_scores(self, bundle: dict[str, Any], *, only_missing: bool = False):
            _ = only_missing
            self.calls += 1
            opts = bundle["options"]
            crits = bundle["criteria"]
            if self.calls == 1:
                # Simulate transient failure returning fallback 3s
                return (
                    [
                        {
                            "option_id": o["id"],
                            "criterion_id": c["id"],
                            "score": 3,
                            "note": "Starting neutral baseline",
                        }
                        for o in opts
                        for c in crits
                    ],
                    "fallback",
                    {},
                )
            # Second call succeeds with real opposing scores
            return (
                [
                    {"option_id": opts[0]["id"], "criterion_id": crits[0]["id"], "score": 5, "note": "Strong"},
                    {"option_id": opts[1]["id"], "criterion_id": crits[0]["id"], "score": 1, "note": "Weak"},
                    {"option_id": opts[0]["id"], "criterion_id": crits[1]["id"], "score": 1, "note": "Weak"},
                    {"option_id": opts[1]["id"], "criterion_id": crits[1]["id"], "score": 5, "note": "Strong"},
                ],
                "gemini",
                {"input_tokens": 10, "output_tokens": 10, "total_tokens": 20},
            )

    class StubGuide:
        usage_model = "gemini-test"

        def rank(self, bundle: dict[str, Any], tensions: list[dict[str, Any]]):
            _ = bundle
            return (
                {"observation": "Tension found.", "questions": [dict(t, prompt="Pick one") for t in tensions]},
                "gemini",
                {},
            )

    cfg = replace(make_settings(tmp_path), gemini_api_key="fake-key-for-test")
    scorer = FailingThenGoodScorer()
    app = create_decisions_app(cfg, priorities_generator=scorer, guided_advisor=StubGuide())
    client = TestClient(app, base_url="http://127.0.0.1:8170")
    assert client.post("/api/auth/dev").status_code == 200

    dec = client.post(
        "/api/decisions",
        json={
            "title": "Choice",
            "options": [{"title": "Opt A"}, {"title": "Opt B"}],
            "criteria": [{"name": "Crit 1"}, {"name": "Crit 2"}],
        },
    ).json()["decision"]

    # First attempt fails cleanly with 503 and does NOT persist placeholder 3s
    fail = client.post(f"/api/decisions/{dec['id']}/guide", json={"step": "rank"})
    assert fail.status_code == 503
    assert client.get(f"/api/decisions/{dec['id']}").json()["decision"]["scores"] == []

    # Retry succeeds and finds the priority tension!
    ok = client.post(f"/api/decisions/{dec['id']}/guide", json={"step": "rank"})
    assert ok.status_code == 200
    assert len(ok.json()["guide"]["questions"]) == 1


def test_find_priority_tensions_covers_all_conflicting_priorities_and_clarify_endpoint(tmp_path: Path) -> None:
    # 6 criteria where c1..c5 have stronger mutual conflicts than c6, yet c6 still conflicts with c1.
    # Coverage-first selection must include c6 rather than dropping it below the top-5 cutoff.
    bundle = {
        "options": [
            {"id": "o1", "title": "Opt 1", "status": "active"},
            {"id": "o2", "title": "Opt 2", "status": "active"},
        ],
        "criteria": [{"id": f"c{i}", "name": f"Crit {i}", "weight": 3} for i in range(1, 7)],
        "scores": [
            # Strong swings (5 vs 1) on c1..c5
            {"option_id": "o1", "criterion_id": "c1", "score": 5},
            {"option_id": "o2", "criterion_id": "c1", "score": 1},
            {"option_id": "o1", "criterion_id": "c2", "score": 1},
            {"option_id": "o2", "criterion_id": "c2", "score": 5},
            {"option_id": "o1", "criterion_id": "c3", "score": 1},
            {"option_id": "o2", "criterion_id": "c3", "score": 5},
            {"option_id": "o1", "criterion_id": "c4", "score": 1},
            {"option_id": "o2", "criterion_id": "c4", "score": 5},
            {"option_id": "o1", "criterion_id": "c5", "score": 5},
            {"option_id": "o2", "criterion_id": "c5", "score": 1},
            # Modest swing (2 vs 4) on c6 — still conflicts with c1 & c5
            {"option_id": "o1", "criterion_id": "c6", "score": 2},
            {"option_id": "o2", "criterion_id": "c6", "score": 4},
        ],
    }
    selected = find_priority_tensions(bundle, limit=5)
    covered = {t["a_id"] for t in selected} | {t["b_id"] for t in selected}
    assert covered == {"c1", "c2", "c3", "c4", "c5", "c6"}

    # Clarify endpoint + clear_scores flag on criterion PATCH
    client = client_authed(tmp_path)
    b = guided_board(client)
    cid = b["crits"]["Creative Growth"]
    clar = client.post(f"/api/decisions/{b['id']}/criteria/{cid}/clarify")
    assert clar.status_code == 200
    assert clar.json()["clarify"]["questions"]
    patched = client.patch(
        f"/api/decisions/{b['id']}/criteria/{cid}",
        json={"description": "Focused studio time", "clear_scores": True},
    )
    assert patched.status_code == 200
    remaining = [s for s in patched.json()["decision"]["scores"] if s["criterion_id"] == cid]
    assert remaining == []


def test_phase6_db_closure_guided_quotas_dev_login_and_cycle_detection(tmp_path: Path) -> None:
    # 1. SQLite connections always close when leaving `with db._connect()`
    db = DecisionsDB(tmp_path / "decisions_close.db")
    with db._connect() as conn:
        assert conn.execute("SELECT 1").fetchone()[0] == 1
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")

    # 2. Canonical POST /api/auth/dev works locally (legacy /api/auth/dev-login removed)
    cfg = replace(make_settings(tmp_path / "dev_login"), gemini_api_key="test-key")
    app = create_decisions_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8170")
    assert client.post("/api/auth/dev-login").status_code == 404
    res_dev = client.post("/api/auth/dev")
    assert res_dev.status_code == 200
    assert res_dev.json()["user"]["email"] == cfg.dev_bypass_email

    # 3. Cyclic pairwise preference detection in infer_full_comparisons AND /guided/rank
    cyc_answers = [
        {"a": "x", "b": "y", "winner": "x"},
        {"a": "y", "b": "z", "winner": "y"},
        {"a": "z", "b": "x", "winner": "z"},
    ]
    cycles = detect_intransitive_cycles(["x", "y", "z"], cyc_answers)
    assert len(cycles) == 1
    assert set(cycles[0]) == {"x", "y", "z"}
    comps = infer_full_comparisons(["x", "y", "z"], cyc_answers, {"x": 3, "y": 3, "z": 3})
    assert all(c.get("intransitive_cycle") is True for c in comps)
    assert all(c.get("intransitive_cycles") for c in comps)

    dec = client.post("/api/decisions", json={"title": "Cycle Test", "mode": "guided"}).json()["decision"]
    did = dec["id"]
    c1 = client.post(f"/api/decisions/{did}/criteria", json={"name": "Speed", "weight": 3}).json()["criterion"]
    c2 = client.post(f"/api/decisions/{did}/criteria", json={"name": "Cost", "weight": 3}).json()["criterion"]
    c3 = client.post(f"/api/decisions/{did}/criteria", json={"name": "Quality", "weight": 3}).json()["criterion"]
    rank_res = client.post(
        f"/api/decisions/{did}/guided/rank",
        json={
            "answers": [
                {"a": c1["id"], "b": c2["id"], "winner": c1["id"]},
                {"a": c2["id"], "b": c3["id"], "winner": c2["id"]},
                {"a": c3["id"], "b": c1["id"], "winner": c3["id"]},
            ]
        },
    )
    assert rank_res.status_code == 200
    rank_body = rank_res.json()
    assert rank_body["has_intransitive_cycle"] is True
    assert len(rank_body["intransitive_cycles"]) == 1
    assert set(rank_body["intransitive_cycles"][0]) == {c1["id"], c2["id"], c3["id"]}

    # 4. Quota enforcement (token & USD caps) across ALL 6 Guided/generator endpoints
    quota_cfg = replace(
        make_settings(tmp_path / "quota"),
        gemini_api_key="test-key",
        member_monthly_usd_limit=0.05,
        app_monthly_token_limit=10_000,
    )
    q_app = create_decisions_app(quota_cfg)
    q_client = TestClient(q_app, base_url="http://127.0.0.1:8170")
    assert q_client.post("/api/auth/dev").status_code == 200
    q_dec = q_client.post("/api/decisions", json={"title": "Quota Test", "mode": "guided"}).json()["decision"]
    q_did = q_dec["id"]
    q_crit = q_client.post(f"/api/decisions/{q_did}/criteria", json={"name": "Impact", "weight": 4}).json()["criterion"]
    q_db = DecisionsDB(quota_cfg.db_path)
    uid = q_db.upsert_user(quota_cfg.dev_bypass_email, "Local Dev", "", "admin")["id"]

    # Exceed member_monthly_usd_limit ($0.06 >= $0.05) -> all 6 AI endpoints return 429
    q_db.record_usage(
        uid,
        workflow="guide_frame",
        model="gemini-4-neon",
        auth_mode="api_key",
        usage={"input_tokens": 500, "output_tokens": 500, "est_usd": 0.06},
    )
    assert q_client.post(f"/api/decisions/{q_did}/options/generate", json={"count": 3}).status_code == 429
    assert q_client.post(f"/api/decisions/{q_did}/criteria/{q_crit['id']}/clarify").status_code == 429
    assert q_client.post(f"/api/decisions/{q_did}/criteria/generate", json={"count": 3}).status_code == 429
    assert q_client.post(f"/api/decisions/{q_did}/scores/generate", json={"only_missing": True}).status_code == 429
    assert q_client.post(f"/api/decisions/{q_did}/commit/draft", json={}).status_code == 429
    assert q_client.post(f"/api/decisions/{q_did}/guide", json={"step": "frame"}).status_code == 429
    assert q_client.post("/api/decisions/extract", json={"text": "Offer A vs Offer B"}).status_code == 405


def test_guided_decide_single_call_drafts_summary_and_safeguards(tmp_path: Path) -> None:
    """Step 6 decide combines blind spots, commit summary, and safeguards in ONE call without clobbering edits."""
    from app.main import STATIC_DIR

    client = client_authed(tmp_path)
    b = guided_board(client)
    did = b["id"]

    # Pre-fill one stress-test field so we verify decide never overwrites user edits
    client.patch(f"/api/decisions/{did}", json={"stress_test": {"premortem": "My custom premortem"}})

    res = client.post(f"/api/decisions/{did}/guide", json={"step": "decide"})
    assert res.status_code == 200
    body = res.json()
    guide = body["guide"]
    assert guide["decision_reason"]
    assert guide["first_step"]
    assert guide["pivot_trigger"]
    assert guide["premortem"]
    assert guide["mitigation"]
    assert guide["info_check"]

    stress = body["decision"]["stress_test"]
    assert stress["premortem"] == "My custom premortem"
    assert stress["mitigation"] == guide["mitigation"]
    assert stress["info_check"] == guide["info_check"]

    commit_js = (STATIC_DIR / "js" / "views" / "commit.js").read_text(encoding="utf-8")
    workbench_js = (STATIC_DIR / "js" / "views" / "workbench.js").read_text(encoding="utf-8")
    events_js = (STATIC_DIR / "js" / "events.js").read_text(encoding="utf-8")
    index_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert "Pre-Commit Safeguards" in commit_js
    assert 'dec.mode === "guided" && !isDecideLoading' in commit_js
    assert "Log Outcome Check-In" not in commit_js
    assert "Re-draft Summary" not in commit_js
    assert 'commitSpan.textContent = "Commit"' in commit_js
    assert "tb-autogrow commit-reason-input" in commit_js
    assert "tb-autogrow commit-line-input" in commit_js
    assert "draftCommitForDecision" not in workbench_js
    assert 'id="step-decided-actions"' in index_html
    assert 'id="step-reopen-btn"' in index_html
    assert 'id="step-done-btn"' in index_html
    assert "step-reopen-btn" in events_js
    assert "step-done-btn" in events_js
