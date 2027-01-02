"""Quick/Deep decision workflows, generators, pairwise weights, exports, and calibration tests."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

from conftest import client_authed

from app.analytics import (
    build_calibration_summary,
    compute_pairwise_weights,
    evaluate_decision,
    render_decision_markdown,
)
from app.main import STATIC_DIR


def test_manual_mode_legacy_alias_no_template_hydration_and_export(tmp_path: Path) -> None:
    client = client_authed(tmp_path)

    # Starter templates endpoint retired; template_key is ignored without hydrating options/criteria
    assert client.get("/api/templates").status_code == 404
    no_tpl = client.post(
        "/api/decisions",
        json={
            "title": "Blank decision ignoring legacy template_key",
            "mode": "quick",
            "template_key": "keep_or_drop",
        },
    )
    assert no_tpl.status_code == 200
    no_tpl_dec = no_tpl.json()["decision"]
    assert no_tpl_dec["mode"] == "manual"
    assert no_tpl_dec["options"] == []
    assert no_tpl_dec["criteria"] == []
    assert client.delete(f"/api/decisions/{no_tpl_dec['id']}").status_code == 200

    created = client.post(
        "/api/decisions",
        json={
            "title": "Keep weekly committee meeting?",
            "mode": "quick",
            "brain_dump": "It drains two hours every Tuesday and rarely changes outcomes.",
            "options": [
                {"title": "Keep as-is"},
                {"title": "Shrink or pause 30 days"},
                {"title": "Drop cleanly"},
            ],
            "criteria": [
                {"name": "Return on Energy", "weight": 4},
                {"name": "Mental Relief", "weight": 4},
                {"name": "Cost to Re-enter", "weight": 2},
            ],
        },
    )
    assert created.status_code == 200
    dec = created.json()["decision"]
    assert dec["mode"] == "manual"
    assert len(dec["options"]) == 3
    assert len(dec["criteria"]) == 3

    # Long multi-line option (> 250 chars) succeeds cleanly
    long_opt_text = (
        "Transfer to an accredited art school next fall, apply for merit scholarships and need-based aid, "
        "build a focused portfolio this winter, and visit two campuses in person before committing.\n"
        "Keep a backup plan to defer if aid falls short."
    )
    long_res = client.post(f"/api/decisions/{dec['id']}/options", json={"title": long_opt_text})
    assert long_res.status_code == 200
    assert long_res.json()["option"]["title"] == long_opt_text

    # Move to step 2, rate one option strong and set gut check
    client.patch(f"/api/decisions/{dec['id']}", json={"current_step": 2})
    drop_opt = next(o for o in dec["options"] if "Drop" in o["title"])
    keep_opt = next(o for o in dec["options"] if "Keep" in o["title"])
    crit0 = dec["criteria"][0]

    r1 = client.put(
        f"/api/decisions/{dec['id']}/scores",
        json={"option_id": drop_opt["id"], "criterion_id": crit0["id"], "score": 5},
    )
    assert r1.status_code == 200
    r2 = client.put(
        f"/api/decisions/{dec['id']}/scores",
        json={"option_id": keep_opt["id"], "criterion_id": crit0["id"], "score": 1},
    )
    assert r2.status_code == 200
    assert r2.json()["analysis"]["leader_id"] == drop_opt["id"]
    assert r2.json()["analysis"]["closeness"] == "clear_lead"

    gut = client.patch(
        f"/api/decisions/{dec['id']}/options/{drop_opt['id']}",
        json={"gut_reaction": "relief"},
    )
    assert gut.status_code == 200
    assert gut.json()["option"]["gut_reaction"] == "relief"

    # Legacy /promote endpoint retired
    assert client.post(f"/api/decisions/{dec['id']}/promote").status_code == 404

    # Export Markdown brief
    md = client.get(f"/api/export?format=md&decision_id={dec['id']}")
    assert md.status_code == 200
    assert "Keep weekly committee meeting?" in md.text
    assert "- **Mode:** Manual Decision" in md.text
    assert md.headers.get("cache-control") == "no-store"

    # Markdown fallback never emits legacy "Quick Choice" and preserves legacy 10/10/10 DB JSON in exports
    fallback_md = render_decision_markdown(
        {
            "title": "Legacy export check",
            "mode": "unknown_legacy",
            "stress_test": {"ten_days": "Calm", "ten_months": "Steady", "ten_years": "Minor"},
        },
        {"rankings": []},
    )
    assert "Quick Choice" not in fallback_md
    assert "- **Mode:** Manual Decision" in fallback_md
    assert "10 / 10 / 10" in fallback_md

    # Export full JSON
    full_json = client.get("/api/export?format=json")
    assert full_json.status_code == 200
    assert full_json.json()["app"] == "decisions"
    assert len(full_json.json()["data"]["decisions"]) == 1


def test_deep_mode_pairwise_dealbreakers_parked_and_calibration(tmp_path: Path) -> None:
    client = client_authed(tmp_path)

    dec = client.post(
        "/api/decisions",
        json={
            "title": "Renew lease or move closer",
            "mode": "deep",
            "reversibility": "one_way",
            "options": [
                {"title": "Renew current lease", "summary": "Zero moving hassle"},
                {"title": "Move closer to work", "summary": "Shorter daily commute"},
                {"title": "Suburb house", "summary": "More space, longer drive"},
            ],
            "criteria": [
                {"name": "Daily Commute", "weight": 3},
                {"name": "Monthly Cost", "weight": 3, "is_dealbreaker": True},
                {"name": "Quiet & Light", "weight": 3},
            ],
        },
    ).json()["decision"]

    opt_renew, opt_move, opt_suburb = dec["options"]
    c_commute, c_cost, c_quiet = dec["criteria"]

    # Eliminate 3rd option down to 2 finalists
    elim = client.patch(
        f"/api/decisions/{dec['id']}/options/{opt_suburb['id']}",
        json={"status": "eliminated"},
    )
    assert elim.status_code == 200
    assert elim.json()["analysis"]["active_option_count"] == 2
    assert elim.json()["analysis"]["eliminated_option_count"] == 1

    # Pairwise priority check: Commute beats Cost & Quiet; Cost beats Quiet -> 5, 3, 1
    pw = client.post(
        f"/api/decisions/{dec['id']}/criteria/pairwise",
        json={
            "comparisons": [
                {"a": c_commute["id"], "b": c_cost["id"], "winner": c_commute["id"]},
                {"a": c_commute["id"], "b": c_quiet["id"], "winner": c_commute["id"]},
                {"a": c_cost["id"], "b": c_quiet["id"], "winner": c_cost["id"]},
            ]
        },
    )
    assert pw.status_code == 200
    assert pw.json()["decision"]["pairwise_completed_at"] != ""
    weights = pw.json()["weights"]
    assert weights[c_commute["id"]] == 5
    assert weights[c_cost["id"]] == 3
    assert weights[c_quiet["id"]] == 1

    # Score options and flag a dealbreaker failure on opt_move for Monthly Cost
    client.put(
        f"/api/decisions/{dec['id']}/scores",
        json={"option_id": opt_renew["id"], "criterion_id": c_commute["id"], "score": 2},
    )
    client.put(
        f"/api/decisions/{dec['id']}/scores",
        json={"option_id": opt_renew["id"], "criterion_id": c_cost["id"], "score": 4},
    )
    client.put(
        f"/api/decisions/{dec['id']}/scores",
        json={"option_id": opt_move["id"], "criterion_id": c_commute["id"], "score": 5},
    )
    scored = client.put(
        f"/api/decisions/{dec['id']}/scores",
        json={"option_id": opt_move["id"], "criterion_id": c_cost["id"], "score": 1, "dealbreaker_failed": True},
    ).json()
    # Despite high commute score, dealbreaker drops opt_move behind opt_renew
    assert scored["analysis"]["leader_id"] == opt_renew["id"]
    assert any(r["dealbreaker_failed"] for r in scored["analysis"]["rankings"])

    # Park a worry and mark it resolved
    prk = client.post(
        f"/api/decisions/{dec['id']}/parked",
        json={"kind": "worry", "text": "What if rent jumps next year?"},
    )
    assert prk.status_code == 200
    pid = prk.json()["parked_item"]["id"]
    upd_prk = client.patch(f"/api/decisions/{dec['id']}/parked/{pid}", json={"resolved": True})
    assert upd_prk.json()["parked_item"]["resolved"] is True

    # Commit with past revisit date so it appears in Revisit Due
    committed = client.post(
        f"/api/decisions/{dec['id']}/commit",
        json={
            "chosen_option_id": opt_renew["id"],
            "decision_reason": "Keeps housing cost comfortable while avoiding moving disruption.",
            "first_step": "Reply to landlord confirming renewal.",
            "pivot_trigger": "Re-evaluate if commute exceeds 55 minutes regularly.",
            "confidence": 4,
            "revisit_date": "2020-01-01",
        },
    )
    assert committed.status_code == 200
    assert committed.json()["decision"]["status"] == "decided"

    assert client.get("/api/calibration").status_code == 404
    cal_before = client.get("/api/decisions").json()["calibration"]
    assert cal_before["counts"]["revisit_due"] == 1

    # Log 30-second outcome check-in
    out = client.post(
        f"/api/decisions/{dec['id']}/outcomes",
        json={
            "outcome_rating": "glad",
            "worry_happened": "no",
            "takeaway": "Staying saved money and energy.",
        },
    )
    assert out.status_code == 200
    cal_after = out.json()["calibration"]
    assert cal_after["counts"]["revisit_due"] == 0
    assert cal_after["counts"]["reviewed"] == 1
    assert cal_after["metrics"]["glad_rate_pct"] == 100
    assert cal_after["metrics"]["worry_false_alarm_pct"] == 100
    assert "did not happen" in cal_after["insight_line"]


def test_generate_priorities_tailors_and_deduplicates(tmp_path: Path) -> None:
    client = client_authed(tmp_path)
    dec = client.post(
        "/api/decisions",
        json={
            "title": "Should I transfer to art school?",
            "mode": "deep",
            "options": [
                {"title": "Stay at current university and change major"},
                {"title": "Transfer to art school next fall"},
            ],
        },
    ).json()["decision"]
    assert dec["criteria"] == []

    gen1 = client.post(f"/api/decisions/{dec['id']}/criteria/generate", json={"count": 4})
    assert gen1.status_code == 200
    body1 = gen1.json()
    assert len(body1["generated"]) == 4
    assert len(body1["decision"]["criteria"]) == 4

    # Edit a generated priority inline
    first_crit = body1["decision"]["criteria"][0]
    edited = client.patch(
        f"/api/decisions/{dec['id']}/criteria/{first_crit['id']}",
        json={"name": "Studio Time & Creative Energy", "description": "Weekly hours left for making art."},
    )
    assert edited.status_code == 200
    assert edited.json()["criterion"]["name"] == "Studio Time & Creative Energy"

    # Calling generate again avoids duplicating existing names
    gen2 = client.post(f"/api/decisions/{dec['id']}/criteria/generate", json={"count": 3})
    assert gen2.status_code == 200
    names = [c["name"].lower() for c in gen2.json()["decision"]["criteria"]]
    assert len(names) == len(set(names))


def test_generate_options_scores_and_commit_draft(tmp_path: Path) -> None:
    client = client_authed(tmp_path)
    dec = client.post(
        "/api/decisions",
        json={
            "title": "Should I transfer to art school?",
            "mode": "deep",
            "brain_dump": "I love studio work but worry about tuition and leaving friends.",
        },
    ).json()["decision"]
    assert dec["options"] == []

    # Draft starter options
    gen_opts = client.post(f"/api/decisions/{dec['id']}/options/generate", json={"count": 3})
    assert gen_opts.status_code == 200
    opts_body = gen_opts.json()
    assert len(opts_body["generated"]) == 3
    assert len(opts_body["decision"]["options"]) == 3

    # Calling options/generate again avoids duplicating titles
    gen_opts2 = client.post(f"/api/decisions/{dec['id']}/options/generate", json={"count": 2})
    assert gen_opts2.status_code == 200
    titles = [o["title"].lower() for o in gen_opts2.json()["decision"]["options"]]
    assert len(titles) == len(set(titles))

    # Draft priorities, then draft tentative starting scores
    gen_crits = client.post(f"/api/decisions/{dec['id']}/criteria/generate", json={"count": 3})
    assert gen_crits.status_code == 200
    gen_scores = client.post(f"/api/decisions/{dec['id']}/scores/generate")
    assert gen_scores.status_code == 200
    scores_body = gen_scores.json()
    expected_pairs = len(scores_body["decision"]["options"]) * len(scores_body["decision"]["criteria"])
    assert scores_body["applied"] == expected_pairs
    assert len(scores_body["decision"]["scores"]) == expected_pairs

    # Customize one score, add a new priority, then fill only missing scores
    first_opt = scores_body["decision"]["options"][0]["id"]
    first_crit = scores_body["decision"]["criteria"][0]["id"]
    client.put(
        f"/api/decisions/{dec['id']}/scores",
        json={"option_id": first_opt, "criterion_id": first_crit, "score": 5, "note": "User override"},
    )
    new_crit = client.post(
        f"/api/decisions/{dec['id']}/criteria",
        json={"name": "Post-Grad Financial Safety", "weight": 4},
    ).json()["criterion"]
    fill_missing = client.post(f"/api/decisions/{dec['id']}/scores/generate", json={"only_missing": True})
    assert fill_missing.status_code == 200
    fm_body = fill_missing.json()
    assert fm_body["applied"] == len(fm_body["decision"]["options"])
    score_map = {(s["option_id"], s["criterion_id"]): s for s in fm_body["decision"]["scores"]}
    assert score_map[(first_opt, first_crit)]["score"] == 5
    for o in fm_body["decision"]["options"]:
        assert (o["id"], new_crit["id"]) in score_map

    # Draft closing commitment summary
    chosen_id = scores_body["decision"]["options"][0]["id"]
    draft = client.post(f"/api/decisions/{dec['id']}/commit/draft", json={"chosen_option_id": chosen_id})
    assert draft.status_code == 200
    d_body = draft.json()["draft"]
    assert d_body["decision_reason"]
    assert d_body["first_step"]
    assert d_body["pivot_trigger"]


def test_pairwise_weights_handles_ties_and_single_item() -> None:
    assert compute_pairwise_weights(["a"], []) == {"a": 3}
    assert compute_pairwise_weights(["a", "b"], [{"a": "a", "b": "b", "winner": "tie"}]) == {"a": 3, "b": 3}
    res = compute_pairwise_weights(
        ["a", "b", "c"],
        [
            {"a": "a", "b": "b", "winner": "a"},
            {"a": "a", "b": "c", "winner": "a"},
            {"a": "b", "b": "c", "winner": "tie"},
        ],
    )
    assert res["a"] == 5
    assert res["b"] == res["c"] == 1


def test_delete_parked_preserves_pairwise_completed_at_regression(tmp_path: Path) -> None:
    """DECISIONS-1 regression: deleting a parked slip must NEVER reset pairwise_completed_at."""
    client = client_authed(tmp_path)

    dec = client.post(
        "/api/decisions",
        json={
            "title": "Move to Portland or renew lease?",
            "mode": "deep",
            "options": [{"title": "Move to Portland"}, {"title": "Renew Boston lease"}],
            "criteria": [
                {"name": "Outdoor Access", "weight": 3},
                {"name": "Nearby Friends", "weight": 3},
                {"name": "Housing Cost", "weight": 3},
            ],
        },
    ).json()["decision"]
    c1, c2, c3 = dec["criteria"]

    pw = client.post(
        f"/api/decisions/{dec['id']}/criteria/pairwise",
        json={
            "comparisons": [
                {"a": c1["id"], "b": c2["id"], "winner": c1["id"]},
                {"a": c1["id"], "b": c3["id"], "winner": c1["id"]},
                {"a": c2["id"], "b": c3["id"], "winner": c2["id"]},
            ]
        },
    )
    assert pw.status_code == 200
    pw_timestamp = pw.json()["decision"]["pairwise_completed_at"]
    assert pw_timestamp != ""

    p1 = client.post(
        f"/api/decisions/{dec['id']}/parked",
        json={"kind": "worry", "text": "Gray winters might drain energy"},
    ).json()["parked_item"]
    p2 = client.post(
        f"/api/decisions/{dec['id']}/parked",
        json={"kind": "constraint", "text": "$2,400 lease break fee before Aug 31"},
    ).json()["parked_item"]

    # Resolve p1 -> pairwise_completed_at intact
    res_patch = client.patch(f"/api/decisions/{dec['id']}/parked/{p1['id']}", json={"resolved": True})
    assert res_patch.status_code == 200
    assert res_patch.json()["decision"]["pairwise_completed_at"] == pw_timestamp

    # Delete p2 -> pairwise_completed_at MUST remain identical (never wiped to '')
    res_del = client.delete(f"/api/decisions/{dec['id']}/parked/{p2['id']}")
    assert res_del.status_code == 200
    after_del = res_del.json()["decision"]
    assert after_del["pairwise_completed_at"] == pw_timestamp
    assert [p["id"] for p in after_del["parked"]] == [p1["id"]]

    # Deleting a non-existent parked item returns 404 and preserves pairwise_completed_at
    assert client.delete(f"/api/decisions/{dec['id']}/parked/prk_missing").status_code == 404
    reloaded = client.get(f"/api/decisions/{dec['id']}").json()["decision"]
    assert reloaded["pairwise_completed_at"] == pw_timestamp

    # Guided mode: deleting a parked slip after /guided/rank also preserves pairwise_completed_at
    g_dec = client.post(
        "/api/decisions",
        json={
            "title": "Guided park deletion test",
            "mode": "guided",
            "options": [{"title": "Opt A"}, {"title": "Opt B"}],
            "criteria": [{"name": "Speed", "weight": 3}, {"name": "Quality", "weight": 3}],
            "parked": [{"kind": "unknown", "text": "Check vendor turnaround time"}],
        },
    ).json()["decision"]
    gc1, gc2 = g_dec["criteria"]
    gp = g_dec["parked"][0]
    g_rank = client.post(
        f"/api/decisions/{g_dec['id']}/guided/rank",
        json={"answers": [{"a": gc1["id"], "b": gc2["id"], "winner": gc1["id"]}]},
    ).json()["decision"]
    g_pw_ts = g_rank["pairwise_completed_at"]
    assert g_pw_ts != ""

    g_del = client.delete(f"/api/decisions/{g_dec['id']}/parked/{gp['id']}")
    assert g_del.status_code == 200
    assert g_del.json()["decision"]["pairwise_completed_at"] == g_pw_ts
    assert g_del.json()["decision"]["parked"] == []


def test_confidence_buckets_archive_unarchive_and_markdown_export(tmp_path: Path) -> None:
    """DECISIONS-3: confidence_buckets derivation, Archive/Unarchive persistence, and Markdown export."""
    # Empty state returns all 3 deterministic buckets cleanly
    empty_cal = build_calibration_summary([], [], "2026-12-31")
    assert [b["key"] for b in empty_cal["confidence_buckets"]] == ["high", "mid", "low"]
    assert all(b["reviewed"] == 0 and b["glad_rate_pct"] is None for b in empty_cal["confidence_buckets"])

    client = client_authed(tmp_path)

    def _make_committed(
        title: str,
        confidence: int | None,
        outcomes: list[tuple[str, str, str]],
    ) -> dict:
        created = client.post(
            "/api/decisions",
            json={
                "title": title,
                "mode": "guided",
                "options": [{"title": "Option A"}, {"title": "Option B"}],
            },
        ).json()["decision"]
        opt_a = created["options"][0]["id"]
        committed = client.post(
            f"/api/decisions/{created['id']}/commit",
            json={
                "chosen_option_id": opt_a,
                "decision_reason": f"Reason for {title}",
                "first_step": "Take first step",
                "confidence": confidence,
                "revisit_date": "2025-01-01",
            },
        )
        assert committed.status_code == 200
        dec = committed.json()["decision"]
        for rating, worry, takeaway in outcomes:
            out_resp = client.post(
                f"/api/decisions/{dec['id']}/outcomes",
                json={"outcome_rating": rating, "worry_happened": worry, "takeaway": takeaway},
            )
            assert out_resp.status_code == 200
        return dec

    _make_committed("High conf glad", 5, [("glad", "no", "Worked out cleanly")])
    # Multiple check-ins on same decision: only latest ("mixed") counts in buckets
    _make_committed(
        "High conf latest mixed",
        4,
        [("glad", "no", "Early impression"), ("mixed", "partly", "Later nuance")],
    )
    mid_dec = _make_committed("Mid conf archived", 3, [("glad", "no", "Good call")])
    _make_committed("Low conf regret", 2, [("regret", "yes", "Should have waited")])
    # Unrated confidence decision should not crash bucket computation
    _make_committed("No confidence logged", None, [("glad", "no", "Fine")])

    # Archive mid_dec and verify decided_at preserved + filtered cleanly + Markdown keeps Commitment
    orig_decided_at = mid_dec["decided_at"]
    assert orig_decided_at != ""
    archived = client.patch(f"/api/decisions/{mid_dec['id']}", json={"status": "archived"})
    assert archived.status_code == 200
    assert archived.json()["decision"]["status"] == "archived"
    assert archived.json()["decision"]["decided_at"] == orig_decided_at

    archived_list = client.get("/api/decisions?status=archived").json()["decisions"]
    assert [d["id"] for d in archived_list] == [mid_dec["id"]]
    assert archived_list[0]["latest_outcome"]["outcome_rating"] == "glad"

    md_resp = client.get(f"/api/export?format=md&decision_id={mid_dec['id']}")
    assert md_resp.status_code == 200
    assert "## Commitment" in md_resp.text
    assert "Confidence:** 3 / 5" in md_resp.text

    # Verify calibration metrics & confidence buckets (including archived decision!)
    cal = client.get("/api/decisions").json()["calibration"]
    assert cal["counts"]["reviewed"] == 5
    assert cal["counts"]["archived"] == 1
    assert cal["metrics"]["avg_confidence"] == 3.5

    by_key = {b["key"]: b for b in cal["confidence_buckets"]}
    assert by_key["high"]["reviewed"] == 2
    assert by_key["high"]["glad"] == 1
    assert by_key["high"]["mixed"] == 1
    assert by_key["high"]["glad_rate_pct"] == 50

    assert by_key["mid"]["reviewed"] == 1
    assert by_key["mid"]["glad"] == 1
    assert by_key["mid"]["glad_rate_pct"] == 100

    assert by_key["low"]["reviewed"] == 1
    assert by_key["low"]["regret"] == 1
    assert by_key["low"]["glad_rate_pct"] == 0

    # Unarchive back to decided preserves decided_at
    restored = client.patch(f"/api/decisions/{mid_dec['id']}", json={"status": "decided"})
    assert restored.status_code == 200
    assert restored.json()["decision"]["status"] == "decided"
    assert restored.json()["decision"]["decided_at"] == orig_decided_at
    assert restored.json()["decision"]["current_step"] == 6

    # Marking a fresh active decision decided/archived advances current_step to Commit (step 5 in Manual)
    manual_new = client.post("/api/decisions", json={"title": "Grinder upgrade", "mode": "manual"}).json()["decision"]
    assert manual_new["current_step"] == 1
    manual_done = client.patch(f"/api/decisions/{manual_new['id']}", json={"status": "decided"}).json()["decision"]
    assert manual_done["current_step"] == 5

    api_js = (STATIC_DIR / "js" / "api.js").read_text(encoding="utf-8")
    assert 'state.currentDecision.status === "decided" || state.currentDecision.status === "archived"' in api_js
    assert "state.currentDecision.current_step = maxStep;" in api_js


def test_js_sensitivity_breakdown_and_cycle_helpers_via_node() -> None:
    """DECISIONS-2: verify pure JS evaluateWhatIf, findTippingPoint & cycle ordering match Python analytics."""
    node_bin = shutil.which("node")
    assert node_bin is not None, "node is required to test Decisions JS helpers"

    bundle = {
        "options": [
            {"id": "o1", "title": "Join Northstar", "status": "active", "gut_reaction": "relief"},
            {"id": "o2", "title": "Stay at Meridian", "status": "active", "gut_reaction": "neutral"},
            {"id": "o3", "title": "4-day scope", "status": "active", "gut_reaction": ""},
        ],
        "criteria": [
            {"id": "c1", "name": "Growth", "weight": 5, "is_dealbreaker": False},
            {"id": "c2", "name": "Comp", "weight": 4, "is_dealbreaker": True},
            {"id": "c3", "name": "Autonomy", "weight": 4, "is_dealbreaker": False},
            {"id": "c4", "name": "Commute", "weight": 3, "is_dealbreaker": False},
        ],
        "scores": [
            {"option_id": "o1", "criterion_id": "c1", "score": 5, "dealbreaker_failed": False},
            {"option_id": "o1", "criterion_id": "c2", "score": 2, "dealbreaker_failed": False},
            {"option_id": "o1", "criterion_id": "c3", "score": 5, "dealbreaker_failed": False},
            {"option_id": "o1", "criterion_id": "c4", "score": 3, "dealbreaker_failed": False},
            {"option_id": "o2", "criterion_id": "c1", "score": 2, "dealbreaker_failed": False},
            {"option_id": "o2", "criterion_id": "c2", "score": 5, "dealbreaker_failed": False},
            {"option_id": "o2", "criterion_id": "c3", "score": 4, "dealbreaker_failed": False},
            {"option_id": "o2", "criterion_id": "c4", "score": 5, "dealbreaker_failed": False},
            {"option_id": "o3", "criterion_id": "c1", "score": 3, "dealbreaker_failed": False},
            {"option_id": "o3", "criterion_id": "c2", "score": 4, "dealbreaker_failed": False},
            {"option_id": "o3", "criterion_id": "c3", "score": 4, "dealbreaker_failed": False},
            {"option_id": "o3", "criterion_id": "c4", "score": 4, "dealbreaker_failed": False},
        ],
        "parked": [],
    }
    py_analysis = evaluate_decision(bundle)

    mod_url = (STATIC_DIR / "js" / "views" / "sensitivity.js").resolve().as_uri()
    script = f"""
import assert from "node:assert/strict";
import {{
  evaluateWhatIf,
  findTippingPoint,
  detectPreferenceCycles,
  orderCycleChain,
}} from {json.dumps(mod_url)};

const pyAnalysis = {json.dumps(py_analysis)};
const criteria = {json.dumps(bundle["criteria"])};
const savedW = {{ c1: 5, c2: 4, c3: 4, c4: 3 }};

// 1. Exact parity with Python evaluate_decision()
const res = evaluateWhatIf(pyAnalysis.rankings, criteria, savedW);
assert.equal(res.leader.option_id, pyAnalysis.leader_id);
assert.equal(res.runnerUp.option_id, pyAnalysis.runner_up_id);
assert.equal(res.gapPoints, pyAnalysis.gap_points);
assert.equal(res.closeness, pyAnalysis.closeness);
assert.equal(res.keyDriver.criterion_id, pyAnalysis.key_driver.criterion_id);
assert.equal(res.keyDriver.swing_points, pyAnalysis.key_driver.swing_points);

// Sum of per-criterion point contributions equals weighted_score
for (const r of res.rankings) {{
  const sum = Object.values(r.contributions).reduce((acc, item) => acc + item.points, 0);
  assert.ok(Math.abs(Math.round(sum * 10) / 10 - r.weighted_score) <= 0.1);
  assert.equal(r.delta, 0);
}}

// 2. Sensitivity tipping point: raising Comp 4->5 flips #1 to Stay at Meridian
const tip = findTippingPoint(pyAnalysis.rankings, criteria, savedW);
assert.ok(tip !== null);
assert.equal(tip.dist, 1);
assert.equal(tip.newLeaderId, "o2");

const flipped = evaluateWhatIf(pyAnalysis.rankings, criteria, {{ ...savedW, c2: 5 }});
assert.equal(flipped.leader.option_id, "o2");
assert.ok(flipped.rankings.find((r) => r.option_id === "o2").delta > 0);

// 3. Robust lead returns null tipping point
const robustRankings = [
  {{
    option_id: "a",
    title: "Clear Winner",
    weighted_score: 100,
    dealbreaker_failed: false,
    gut_reaction: "",
    per_criterion: {{
      c1: {{ score: 5, normalized: 100, weight: 3 }},
      c2: {{ score: 5, normalized: 100, weight: 3 }},
    }},
  }},
  {{
    option_id: "b",
    title: "Trailing",
    weighted_score: 25,
    dealbreaker_failed: false,
    gut_reaction: "",
    per_criterion: {{
      c1: {{ score: 2, normalized: 25, weight: 3 }},
      c2: {{ score: 2, normalized: 25, weight: 3 }},
    }},
  }},
];
assert.equal(findTippingPoint(robustRankings, criteria.slice(0, 2), {{ c1: 3, c2: 3 }}), null);

// 4. Intransitive cycle detection and directed ordering
const cycAnswers = [
  {{ a: "c1", b: "c2", winner: "c1" }},
  {{ a: "c2", b: "c3", winner: "c2" }},
  {{ a: "c3", b: "c1", winner: "c3" }},
];
const cycles = detectPreferenceCycles(["c1", "c2", "c3"], cycAnswers);
assert.equal(cycles.length, 1);
const chain = orderCycleChain(cycles[0], cycAnswers);
assert.deepEqual(chain, ["c1", "c2", "c3", "c1"]);

// Flipping one edge resolves the loop
const resolved = detectPreferenceCycles(["c1", "c2", "c3"], [
  {{ a: "c1", b: "c2", winner: "c1" }},
  {{ a: "c2", b: "c3", winner: "c2" }},
  {{ a: "c3", b: "c1", winner: "c1" }},
]);
assert.equal(resolved.length, 0);
console.log("OK");
"""
    proc = subprocess.run([node_bin, "--input-type=module", "-e", script], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"Node sensitivity test failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    assert "OK" in proc.stdout


def test_decisions_wave_d_ui_surfaces_and_navigation_contract(tmp_path: Path) -> None:
    """Verify DECISIONS-1..3 shell hooks, cleaned navigation, no share/print/templates, and clickable list cards."""
    client = client_authed(tmp_path)
    st = client.get("/api/suite/settings").json()
    assert st["data_actions"]["print"] is False

    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert 'id="dec-worries-jar-btn"' in html
    assert 'id="worries-jar-dialog"' in html
    assert 'id="worries-jar-slot"' not in html
    assert 'id="outcome-capsule"' in html
    assert 'id="calibration-counts"' in html
    assert 'id="calibration-confidence-card"' in html
    assert 'id="decision-print-sheet"' not in html
    assert 'id="dec-share-btn"' not in html
    assert 'id="dec-print-btn"' not in html
    assert 'id="dec-export-md-btn"' not in html
    assert 'id="templates-grid"' not in html
    assert 'id="nav-switch"' in html
    assert 'id="mobile-bottom-nav"' in html
    assert 'id="step-bar-wrap"' in html
    # Both Worries Jar and All Decisions render as clear bordered secondary buttons
    assert 'id="dec-close-btn" class="btn btn-secondary btn-sm"' in html
    assert 'id="dec-worries-jar-btn"\n                    class="btn btn-secondary btn-sm"' in html
    # New Decision modal is minimal (question + Pace only; no Autofill tab or duplicated Step 1-3 fields)
    assert 'id="new-decision-mode-toggle"' not in html
    assert 'id="new-decision-autofill-pane"' not in html
    assert 'id="new-decision-extract-btn"' not in html
    assert 'id="new-dec-extra"' not in html
    assert 'id="new-dec-pace-seg"' in html

    scoring_js = (STATIC_DIR / "js" / "views" / "scoring.js").read_text(encoding="utf-8")
    assert "tb-stacked-bar" in scoring_js
    assert "tb-stacked-seg" in scoring_js
    assert "tb-delta" in scoring_js
    assert "tb-series-" in scoring_js
    # DECISIONS-1 & DECISIONS-5: no duplicate Step 4 Stress-Tests, no 10/10/10 UI, no dead quickScale/autoDraft
    assert "_saveStressTimer" not in scoring_js
    assert "Stress-Tests" not in scoring_js
    assert "ten_days" not in scoring_js and "ten_months" not in scoring_js and "ten_years" not in scoring_js
    assert "quickScale" not in scoring_js and "autoDraft" not in scoring_js

    # DECISIONS-1: Pre-Commit Safeguards in commit.js places pivField consistently in both Guided & Manual
    commit_js = (STATIC_DIR / "js" / "views" / "commit.js").read_text(encoding="utf-8")
    workbench_js = (STATIC_DIR / "js" / "views" / "workbench.js").read_text(encoding="utf-8")
    assert "export async function flushCommitSafeguards" in commit_js
    assert "flushCommitSafeguards(dec)" in workbench_js
    assert "body.append(pmField, mitField, pivField, infoField);" in commit_js
    assert "safeguardsStack.append(pmField, mitField, pivField, infoField);" in commit_js
    assert "ten_days" not in commit_js

    # DECISIONS-3: uneditable core_question header pin retired cleanly
    assert 'id="dec-pinned-question"' not in html
    assert 'id="dec-brief-btn"' not in html
    assert 'id="dec-brief-popover"' not in html
    assert "dec-pinned-question" not in workbench_js
    assert "dec-brief-btn" not in workbench_js

    # DECISIONS-5: unused state removed
    state_js = (STATIC_DIR / "js" / "state.js").read_text(encoding="utf-8")
    api_js_text = (STATIC_DIR / "js" / "api.js").read_text(encoding="utf-8")
    auth_js_text = (STATIC_DIR / "js" / "auth.js").read_text(encoding="utf-8")
    for dead_key in (
        "worriesJarFilter",
        "autoGenOptionsTried",
        "autoGenPrioritiesTried",
        "autoGenScoresTried",
        "autoGenCommitTried",
    ):
        assert dead_key not in state_js
        assert dead_key not in api_js_text
        assert dead_key not in auth_js_text

    list_js = (STATIC_DIR / "js" / "views" / "list_calibration.js").read_text(encoding="utf-8")
    opt_js = (STATIC_DIR / "js" / "views" / "options_criteria.js").read_text(encoding="utf-8")
    worries_js = (STATIC_DIR / "js" / "views" / "worries_jar.js").read_text(encoding="utf-8")
    assert "decision-title-btn" in list_js
    assert 'openSpan.textContent = "Open"' not in list_js
    assert "Top Worry Didn't Happen" not in list_js
    assert "createCardActions" in list_js
    assert "decision-card-popover" not in list_js
    assert "popovertarget" not in list_js
    assert "createCardActions" in opt_js
    assert "tb-card-drawer" in opt_js
    assert "Stay as-is" not in opt_js
    assert "generateOptionsForDecision" not in opt_js
    assert "openOptionEditDialog" in opt_js
    assert "openCriterionEditDialog" in opt_js
    assert "composer-card" in opt_js
    assert "step-list-card" in opt_js
    assert "createCardActions" in worries_js
    assert "createOverflowButton" not in worries_js
    assert 'id="item-edit-dialog"' in html

    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    assert ".step-list-card" in css
    assert ".composer-card" in css
    assert ".option-note-actions" not in css
    assert ".textarea-add-form" not in css
    assert ".slip-foot" not in css
    assert ".pinned-question" not in css
    assert ".dec-brief-btn" not in css
    assert ".dec-brief-popover" not in css
    assert ".score-seg-3" not in css
    assert ".decision-card-popover" not in css
    assert ".decision-popover-item" not in css
    assert ".decision-row-actions" not in css
    assert ".decision-more-btn" not in css
    assert ".decision-due-foot" not in css
    assert ".item-foot" not in css
    decision_card_rule = re.search(r"\.decision-row-card\s*\{([^}]*)\}", css, re.S)
    assert decision_card_rule is not None
    assert "--tb-card-pad-x:" in decision_card_rule.group(1)
    assert "--tb-card-pad-b:" in decision_card_rule.group(1)
    assert "--tb-card-radius:" in decision_card_rule.group(1)
    assert "flex-direction: column;" in decision_card_rule.group(1)
    assert "gap: 0;" in decision_card_rule.group(1)
    mobile_card_rule = re.search(
        r"@media\s*\(max-width:\s*680px\)\s*\{.*?\.decision-row-card\s*\{([^}]*)\}",
        css,
        re.S,
    )
    assert mobile_card_rule is not None
    assert "--tb-card-pad-x:" in mobile_card_rule.group(1)
    assert "--tb-card-pad-b:" in mobile_card_rule.group(1)
    assert "padding: var(--tb-card-pad-t) var(--tb-card-pad-x) var(--tb-card-pad-b);" in mobile_card_rule.group(1)
    assert ".decision-row-card > .tb-card-actions" in css

    dialogs_js = (STATIC_DIR / "js" / "modals" / "dialogs.js").read_text(encoding="utf-8")
    assert "createQueryEpoch" in dialogs_js
    assert "token.isCurrent()" in dialogs_js
    assert "attachAutofillPane" not in dialogs_js
    assert 'initialFocus: "#new-dec-title"' in dialogs_js


def test_option_refine_create_and_existing_pass(tmp_path: Path) -> None:
    """Verify AI option-refinement routes work on both new and existing options (with fallback)."""
    client = client_authed(tmp_path)
    dec = client.post("/api/decisions", json={"title": "Should I transfer to art school?"}).json()["decision"]
    dec_id = dec["id"]

    # Refine & create new option
    res = client.post(
        f"/api/decisions/{dec_id}/options/refine",
        json={"text": "Take 2 studio classes here next semester before transferring"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["source"] == "fallback"
    assert "Take 2 studio classes" in body["option"]["title"]
    assert len(body["decision"]["options"]) == 1

    # Refine existing manual option
    opt_id = body["option"]["id"]
    res2 = client.post(f"/api/decisions/{dec_id}/options/{opt_id}/refine")
    assert res2.status_code == 200
    assert res2.json()["option"]["id"] == opt_id

    # Missing option returns 404
    assert client.post(f"/api/decisions/{dec_id}/options/opt_missing/refine").status_code == 404

    # Refine & create new priority
    res3 = client.post(
        f"/api/decisions/{dec_id}/criteria/refine",
        json={"text": "Not burning out financially or running up huge debt"},
    )
    assert res3.status_code == 200
    body3 = res3.json()
    assert body3["source"] == "fallback"
    assert "Not burning out" in body3["criterion"]["name"]
    assert len(body3["decision"]["criteria"]) == 1

    # Frontend surfaces wire robot-icon Refine & Add + Refine buttons (quick_compare.js retired)
    opt_js = (STATIC_DIR / "js" / "views" / "options_criteria.js").read_text(encoding="utf-8")
    assert not (STATIC_DIR / "js" / "views" / "quick_compare.js").exists()
    assert "refineAndAddOption" in opt_js and "refineExistingOption" in opt_js
    assert "refineAndAddPriority" in opt_js


def test_decisions_playtest_fixes_x5_x6_x8_and_7_42_to_7_44() -> None:
    """Verify X5/X6/X8 and 7.42-7.44 playtest fixes stay locked against regressions."""
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    advisor_js = (STATIC_DIR / "js" / "advisor.js").read_text(encoding="utf-8")
    events_js = (STATIC_DIR / "js" / "events.js").read_text(encoding="utf-8")
    scoring_js = (STATIC_DIR / "js" / "views" / "scoring.js").read_text(encoding="utf-8")
    list_js = (STATIC_DIR / "js" / "views" / "list_calibration.js").read_text(encoding="utf-8")
    commit_js = (STATIC_DIR / "js" / "views" / "commit.js").read_text(encoding="utf-8")
    dialogs_js = (STATIC_DIR / "js" / "modals" / "dialogs.js").read_text(encoding="utf-8")
    worries_js = (STATIC_DIR / "js" / "views" / "worries_jar.js").read_text(encoding="utf-8")

    # R2-X4: Compact single-row text-only mobile bottom nav (.tb-bnav-label + .is-warn, zero decorative icons) & outlined topbar +
    mobile_nav = re.search(r'<nav id="mobile-bottom-nav"[^>]*>(.*?)</nav>', html, re.S)
    assert mobile_nav is not None
    assert "tb-bnav-label" in mobile_nav.group(1)
    assert "<tb-icon" not in mobile_nav.group(1)
    assert 'id="mobile-badge-due" class="tb-count is-warn"' in mobile_nav.group(1)
    assert 'id="nav-badge-due" class="tb-count is-warn"' in html
    assert "#topbar-new-btn" not in css
    assert ".mobile-nav-btn" not in css
    assert ".mobile-bottom-nav.tb-mobile-bottom-nav" not in css

    # R2 Findings #13, #14, #15: Settings -> Suite visibility guard, mobile step-rail instant auto-scroll,
    # opaque mobile advisor drawer close, Esc closes desktop AI Advisor, and strictly 1 <main> landmark
    assert len(re.findall(r"<main\b", html)) == 1
    assert '<section id="auth-view" class="auth-gate" hidden>' in html
    settings_panel_guard = re.search(
        r"#tb-settings-dialog\s+\.tb-settings-panel:not\(\[hidden\]\)\s*\{([^}]*)\}",
        css,
        re.S,
    )
    assert settings_panel_guard is not None
    assert "display: flex;" in settings_panel_guard.group(1)
    assert "opacity: 1;" in settings_panel_guard.group(1)
    assert "visibility: visible;" in settings_panel_guard.group(1)
    assert "animation: none;" in settings_panel_guard.group(1)
    assert re.search(r"\[role=\"tabpanel\"\]\s*\{[^}]*(?:display:\s*none|opacity:\s*0)", css, re.S) is None
    assert "scrollIntoViewSafe" in (STATIC_DIR / "js" / "views" / "workbench.js").read_text(encoding="utf-8")
    assert 'inline: "center"' in (STATIC_DIR / "js" / "views" / "workbench.js").read_text(encoding="utf-8")
    assert 'e.key === "Escape"' in events_js and "runtime.advisorDrawer?.isOpen()" in events_js
    assert ".workspace-layout.advisor-collapsed > #advisor-pane" in css

    # X6: AI Advisor boot-closed, spelling "AI Advisor", "+ New", thread bar visible, stacked starter cards
    assert 'id="workspace-layout" class="workspace-layout advisor-collapsed"' in html
    assert 'aria-expanded="false"' in html
    assert "AI Adviser" not in html
    assert "AI Adviser" not in advisor_js
    assert "AI Adviser" not in events_js
    assert "<span>AI Advisor</span>" in html
    assert 'id="chat-reset-btn" class="btn btn-ghost btn-sm" title="Start a fresh chat thread"><span>+ New</span></button>' in html
    assert "hideThreadBarWhenSingle: true" not in advisor_js
    assert '<div id="advisor-prompts" class="advisor-prompts"></div>' in html
    assert ".advisor-prompts" not in css

    # 7.42: Dynamic Overview Grid heading & mobile wrapping without clipping
    assert '"Compare All Priorities"' in scoring_js
    assert '"Score One Priority at a Time"' in scoring_js
    mobile_scorer_head = re.search(
        r"@media\s*\(max-width:\s*680px\)\s*\{.*?\.scorer-card-head\s*\{([^}]*)\}",
        css,
        re.S,
    )
    assert mobile_scorer_head is not None
    assert "flex-wrap: wrap;" in mobile_scorer_head.group(1)

    # 7.43: Mobile filter bar wraps cleanly (no clipped Archived pill) & direct active segmented tones
    mobile_filter = re.search(
        r"@media\s*\(max-width:\s*680px\)\s*\{.*?\.list-toolbar\s+\.list-filter-bar\s*\{([^}]*)\}",
        css,
        re.S,
    )
    assert mobile_filter is not None
    assert "flex-wrap: wrap;" in mobile_filter.group(1)
    assert "overflow-x: auto" not in mobile_filter.group(1)
    assert "@supports not (position-anchor: --tb-seg)" not in css

    # 7.44: Singular/plural option count, Esc dismissal on overflow menus, no mixed Commit date formats
    assert 'd.option_count === 1 ? "option" : "options"' in list_js
    assert "closeActionMenu" in events_js
    assert "Revisit date: ${" not in commit_js

    # X8: Redundant success/narration toasts removed; Undo + danger error toasts kept
    assert 'showToast("Already in a fresh chat.")' not in advisor_js
    assert "showToast(`Started" not in dialogs_js
    assert 'showToast("Decision recorded.")' not in commit_js
    assert 'showToast("Check-in saved to Calibration Journal.")' not in events_js
    assert 'showToast("Priority weights updated.")' not in scoring_js
    assert 'showToast("Parked in Worries Jar.")' not in worries_js
    assert "showUndoToast(" in list_js
