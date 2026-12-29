"""Quick/Deep decision workflows, generators, pairwise weights, exports, and calibration tests."""

from __future__ import annotations

from pathlib import Path

from conftest import client_authed

from app.analytics import compute_pairwise_weights


def test_quick_mode_template_promote_and_export(tmp_path: Path) -> None:
    client = client_authed(tmp_path)

    tpls = client.get("/api/templates")
    assert tpls.status_code == 200
    assert len(tpls.json()["templates"]) >= 6

    created = client.post(
        "/api/decisions",
        json={
            "title": "Keep weekly committee meeting?",
            "mode": "quick",
            "template_key": "keep_or_drop",
            "brain_dump": "It drains two hours every Tuesday and rarely changes outcomes.",
        },
    )
    assert created.status_code == 200
    dec = created.json()["decision"]
    assert dec["mode"] == "quick"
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

    # Promote quick -> deep (maps step 2 -> step 4)
    promoted = client.post(f"/api/decisions/{dec['id']}/promote")
    assert promoted.status_code == 200
    assert promoted.json()["decision"]["mode"] == "deep"
    assert promoted.json()["decision"]["current_step"] == 4

    # Export Markdown brief
    md = client.get(f"/api/export?format=md&decision_id={dec['id']}")
    assert md.status_code == 200
    assert "Keep weekly committee meeting?" in md.text
    assert md.headers.get("cache-control") == "no-store"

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

    cal_before = client.get("/api/calibration").json()["calibration"]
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
