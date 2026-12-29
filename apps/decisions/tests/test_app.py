from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.analytics import compute_pairwise_weights
from app.config import Settings
from app.main import create_decisions_app
from app.prompts import extract_proposals_from_response


class FakeCoachRunner:
    def __init__(self, chunks: list[str] | None = None) -> None:
        self.chunks = chunks or []
        self.last_prompt = ""

    def auth_mode_for_role(self, user_role: str) -> str:
        return "subscription" if user_role == "admin" else "api_key"

    async def cancel(self, scope_key: str) -> bool:
        _ = scope_key
        return True

    async def run_turn(
        self,
        *,
        scope_key: str,
        turn_id: str,
        user_id: str,
        user_role: str,
        workspace_dir: Path,
        prompt: str,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
        active_tab: str = "",
    ) -> AsyncIterator[dict[str, Any]]:
        _ = (scope_key, turn_id, user_id, user_role, workspace_dir, effort, active_tab)
        self.last_prompt = prompt
        acc = ""
        for ch in self.chunks:
            acc += ch
            yield {"type": "delta", "content": acc}
        yield {
            "type": "done",
            "content": acc,
            "conversation_id": conversation_id or "conv_fake_001",
            "usage": {"input_tokens": 120, "output_tokens": 80, "total_tokens": 200},
            "steps": [],
            "model": model or "gemini-test",
            "auth_mode": "subscription",
            "duration_seconds": 0.4,
        }


def _make_settings(tmp_path: Path, *, origin: str = "http://127.0.0.1:8170", dev_email: str = "admin@example.com") -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        root_dir=tmp_path,
        data_dir=data_dir,
        app_origin=origin,
        wake_origin="",
        google_oauth_client_id="test-client-id.apps.googleusercontent.com",
        app_secret_key="0" * 64,
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset({"member@example.com"}),
        gemini_api_key="",
        member_default_model="auto",
        member_default_effort="high",
        admin_default_model="auto",
        admin_default_effort="high",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "gemini-admin",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "last-active",
        dev_bypass_email=dev_email,
    )


def _client_authed(tmp_path: Path, coach: Any | None = None) -> TestClient:
    cfg = _make_settings(tmp_path)
    app = create_decisions_app(cfg, coach_runner=coach)
    client = TestClient(app, base_url="http://127.0.0.1:8170")
    resp = client.post("/api/auth/dev")
    assert resp.status_code == 200
    assert resp.json()["authenticated"] is True
    return client


def test_healthz_unauth_boundary_and_csrf_guard(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_decisions_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8170")

    assert client.get("/healthz").json() == {"ok": True, "app": "decisions"}

    pub = client.get("/api/public-config")
    assert pub.status_code == 200
    pub_body = pub.json()
    assert pub_body["app_key"] == "decisions"
    assert "suite" not in pub_body
    assert "user" not in pub_body

    # Strict 401 on all bootstrap / session identity endpoints when unauthenticated
    for path in ("/api/bootstrap", "/api/me", "/api/auth/me"):
        resp = client.get(path)
        assert resp.status_code == 401, f"{path} should return 401 when unauthenticated"

    assert client.get("/api/decisions").status_code == 401

    # Cross-origin POST blocked by CSRF origin guard
    bad = client.post("/api/auth/dev", headers={"Origin": "https://evil.example.com"})
    assert bad.status_code == 403


def test_https_runtime_rejects_dev_bypass(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path, origin="https://decisions.example.com", dev_email="admin@example.com")
    with pytest.raises(RuntimeError, match="DECISIONS_DEV_BYPASS_EMAIL"):
        cfg.validate_runtime()


def test_quick_mode_template_promote_and_export(tmp_path: Path) -> None:
    client = _client_authed(tmp_path)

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
    client = _client_authed(tmp_path)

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
    client.put(f"/api/decisions/{dec['id']}/scores", json={"option_id": opt_renew["id"], "criterion_id": c_commute["id"], "score": 2})
    client.put(f"/api/decisions/{dec['id']}/scores", json={"option_id": opt_renew["id"], "criterion_id": c_cost["id"], "score": 4})
    client.put(f"/api/decisions/{dec['id']}/scores", json={"option_id": opt_move["id"], "criterion_id": c_commute["id"], "score": 5})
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


def test_advisor_zero_leak_streaming_and_proposal_apply(tmp_path: Path) -> None:
    proposal_block = (
        '```decisions-proposal\n'
        '{"action_type": "create_decision", "title": "Structure laptop choice", '
        '"summary": "Creates a Quick decision with 2 options and 2 factors.", '
        '"payload": {"title": "Replace laptop now or wait", "mode": "quick", "reversibility": "two_way", '
        '"options": [{"title": "Buy now"}, {"title": "Wait 6 months"}], '
        '"criteria": [{"name": "Daily friction", "weight": 5}, {"name": "Cost", "weight": 4}], '
        '"parked": [{"kind": "worry", "text": "Price drop later"}]}}\n'
        '```'
    )
    # Chunk intentionally splits the opening fence to test zero-leak holdback
    chunks = [
        "This looks like a classic Two-Way Door. ",
        "I drafted a clean Quick decision below so you can react to it instead of looping.\n\n``",
        "`decisions-pro",
        "posal\n" + proposal_block.split("\n", 1)[1],
    ]
    fake = FakeCoachRunner(chunks=chunks)
    client = _client_authed(tmp_path, coach=fake)

    th = client.post("/api/advisor/threads", json={"title": "Laptop dilemma"}).json()["thread"]

    sse_events: list[dict[str, Any]] = []
    with client.stream(
        "POST",
        f"/api/advisor/threads/{th['id']}/chat",
        json={"message": "I keep looping on whether to replace my noisy laptop now or wait."},
    ) as resp:
        assert resp.status_code == 200
        for line in resp.iter_lines():
            if line.startswith("data:"):
                sse_events.append(json.loads(line[5:].strip()))

    # Verify zero-leak: NO delta event ever exposes raw fence or JSON payload
    deltas = [ev["content"] for ev in sse_events if ev.get("type") == "delta"]
    assert deltas
    for d in deltas:
        assert "decisions-proposal" not in d
        assert '"action_type"' not in d

    done_ev = next(ev for ev in sse_events if ev.get("type") == "done")
    assert len(done_ev["proposals"]) == 1
    prop_id = done_ev["proposals"][0]["id"]

    # Apply the create_decision proposal
    applied = client.post(f"/api/advisor/proposals/{prop_id}/apply")
    assert applied.status_code == 200
    ap_body = applied.json()
    assert ap_body["proposal"]["status"] == "applied"
    new_dec = ap_body["result"]["decision"]
    assert new_dec["title"] == "Replace laptop now or wait"
    assert len(new_dec["options"]) == 2
    assert len(new_dec["criteria"]) == 2
    assert len(new_dec["parked"]) == 1

    # Also test dismiss on a synthetic proposal via extractor unit test
    cleaned, extracted = extract_proposals_from_response("Short reply.\n\n" + proposal_block)
    assert cleaned == "Short reply."
    assert len(extracted) == 1


def test_remaining_proposal_types_dismiss_and_user_isolation(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_decisions_app(cfg)
    client_a = TestClient(app, base_url="http://127.0.0.1:8170")
    assert client_a.post("/api/auth/dev").status_code == 200

    dec = client_a.post(
        "/api/decisions",
        json={
            "title": "Pick project",
            "mode": "deep",
            "options": [{"title": "Project A"}, {"title": "Project B"}],
            "criteria": [{"name": "Impact", "weight": 4}],
        },
    ).json()["decision"]
    opt_a, opt_b = dec["options"]
    crit_0 = dec["criteria"][0]

    # Seed proposals via fake coach targeting this decision
    props = [
        {
            "action_type": "update_frame",
            "title": "Clarify core question",
            "payload": {"decision_id": dec["id"], "core_question": "Which project ships faster?", "good_enough_bar": "Ships in 2 weeks"},
        },
        {
            "action_type": "manage_options",
            "title": "Add Project C and eliminate B",
            "payload": {"decision_id": dec["id"], "add": [{"title": "Project C"}], "eliminate": [opt_b["id"]]},
        },
        {
            "action_type": "manage_criteria",
            "title": "Add Effort factor",
            "payload": {"decision_id": dec["id"], "add": [{"name": "Effort", "weight": 5}]},
        },
        {
            "action_type": "suggest_scores",
            "title": "Draft tentative score",
            "payload": {"decision_id": dec["id"], "scores": [{"option_id": opt_a["id"], "criterion_id": crit_0["id"], "score": 5}]},
        },
        {
            "action_type": "add_parked_thoughts",
            "title": "Park scope worry",
            "payload": {"decision_id": dec["id"], "items": [{"kind": "worry", "text": "Scope creep"}]},
        },
        {
            "action_type": "add_stress_test",
            "title": "Premortem",
            "payload": {"decision_id": dec["id"], "premortem": "Takes 2x longer", "mitigation": "Timebox to 5 days"},
        },
        {
            "action_type": "draft_commitment",
            "title": "Draft commit",
            "payload": {"decision_id": dec["id"], "chosen_option_id": opt_a["id"], "decision_reason": "Clear first step", "revisit_date": "2027-02-01"},
        },
        {
            "action_type": "add_parked_thoughts",
            "title": "Dismissable note",
            "payload": {"decision_id": dec["id"], "items": [{"kind": "worry", "text": "Ignore me"}]},
        },
    ]
    blocks = "\n\n".join(f"```decisions-proposal\n{json.dumps(p)}\n```" for p in props)
    fake = FakeCoachRunner(chunks=["Drafted updates.\n\n" + blocks])
    app_with_coach = create_decisions_app(cfg, coach_runner=fake)
    c1 = TestClient(app_with_coach, base_url="http://127.0.0.1:8170")
    assert c1.post("/api/auth/dev").status_code == 200
    th = c1.post("/api/advisor/threads", json={"title": "Work", "decision_id": dec["id"]}).json()["thread"]

    done_props: list[dict[str, Any]] = []
    with c1.stream("POST", f"/api/advisor/threads/{th['id']}/chat", json={"message": "Help", "decision_id": dec["id"]}) as resp:
        for line in resp.iter_lines():
            if line.startswith("data:"):
                ev = json.loads(line[5:].strip())
                if ev.get("type") == "done":
                    done_props = ev["proposals"]

    assert len(done_props) == 8
    for p in done_props[:-1]:
        r = c1.post(f"/api/advisor/proposals/{p['id']}/apply")
        assert r.status_code == 200, r.text
    dis = c1.post(f"/api/advisor/proposals/{done_props[-1]['id']}/dismiss")
    assert dis.status_code == 200
    assert dis.json()["proposal"]["status"] == "dismissed"

    final_dec = c1.get(f"/api/decisions/{dec['id']}").json()["decision"]
    assert final_dec["core_question"] == "Which project ships faster?"
    assert len(final_dec["options"]) == 3
    assert len(final_dec["criteria"]) == 2
    assert len(final_dec["scores"]) == 1
    assert len(final_dec["parked"]) == 1
    assert final_dec["stress_test"]["premortem"] == "Takes 2x longer"
    assert final_dec["chosen_option_id"] == opt_a["id"]

    # User B (member@example.com) cannot read User A's decision
    cfg_b = _make_settings(tmp_path, dev_email="member@example.com")
    app_b = create_decisions_app(cfg_b)
    c2 = TestClient(app_b, base_url="http://127.0.0.1:8170")
    assert c2.post("/api/auth/dev").status_code == 200
    assert c2.get(f"/api/decisions/{dec['id']}").status_code == 404
    assert c2.get("/api/decisions").json()["decisions"] == []


def test_generate_priorities_tailors_and_deduplicates(tmp_path: Path) -> None:
    client = _client_authed(tmp_path)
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
    client = _client_authed(tmp_path)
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


def test_criterion_rename_in_place_name_scored_and_manage_parked(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    client = TestClient(create_decisions_app(cfg), base_url="http://127.0.0.1:8170")
    assert client.post("/api/auth/dev").status_code == 200
    dec = client.post(
        "/api/decisions",
        json={
            "title": "Pick college",
            "mode": "deep",
            "options": [{"title": "State U"}, {"title": "Art School"}],
            "criteria": [{"name": "Financial Sustainability", "weight": 4}],
            "parked": [
                {"kind": "worry", "text": "Tuition debt"},
                {"kind": "unknown", "text": "Dorm availability"},
                {"kind": "worry", "text": "Typo worry"},
            ],
        },
    ).json()["decision"]
    crit = dec["criteria"][0]
    opt_a, opt_b = dec["options"]
    by_text = {p["text"]: p for p in dec["parked"]}
    p_debt, p_dorm, p_typo = by_text["Tuition debt"], by_text["Dorm availability"], by_text["Typo worry"]
    client.put(
        f"/api/decisions/{dec['id']}/scores",
        json={"option_id": opt_a["id"], "criterion_id": crit["id"], "score": 4},
    )

    props = [
        {
            "action_type": "manage_criteria",
            "title": "Clarify financial priority + add Campus Vibe",
            "payload": {
                "decision_id": dec["id"],
                "add": [{"name": "Campus Vibe", "weight": 3}],
                "update": [
                    {
                        "criterion_id": crit["id"],
                        "name": "Post-College Financial Stability",
                        "description": "Life after college, not tuition.",
                        "weight": 5,
                    }
                ],
            },
        },
        {
            "action_type": "suggest_scores",
            "title": "Score new factor by name",
            "payload": {
                "decision_id": dec["id"],
                "scores": [
                    {"option_id": opt_a["id"], "criterion_name": "campus vibe", "score": 2},
                    {"option_title": "Art School", "criterion_id": crit["id"], "score": 3},
                ],
            },
        },
        {
            "action_type": "manage_parked",
            "title": "Settle worries",
            "payload": {
                "decision_id": dec["id"],
                "resolve": [p_debt["id"]],
                "remove": [p_typo["id"]],
                "update": [{"parked_id": p_dorm["id"], "text": "Dorm waitlist length"}],
                "add": [{"kind": "unknown", "text": "Job placement rates"}],
            },
        },
    ]
    blocks = "\n\n".join(f"```decisions-proposal\n{json.dumps(p)}\n```" for p in props)
    fake = FakeCoachRunner(chunks=["Drafted.\n\n" + blocks])
    c1 = TestClient(create_decisions_app(cfg, coach_runner=fake), base_url="http://127.0.0.1:8170")
    assert c1.post("/api/auth/dev").status_code == 200
    th = c1.post("/api/advisor/threads", json={"title": "Work", "decision_id": dec["id"]}).json()["thread"]
    done_props: list[dict[str, Any]] = []
    with c1.stream("POST", f"/api/advisor/threads/{th['id']}/chat", json={"message": "x", "decision_id": dec["id"]}) as r:
        for line in r.iter_lines():
            if line.startswith("data:"):
                ev = json.loads(line[5:].strip())
                if ev.get("type") == "done":
                    done_props = ev["proposals"]
    prompt = fake.last_prompt
    assert "manage_parked" in prompt
    assert f"id={p_debt['id']}" in prompt
    assert len(done_props) == 3
    for p in done_props:
        res = c1.post(f"/api/advisor/proposals/{p['id']}/apply")
        assert res.status_code == 200, res.text

    final = c1.get(f"/api/decisions/{dec['id']}").json()["decision"]
    crits = {c["id"]: c for c in final["criteria"]}
    assert crits[crit["id"]]["name"] == "Post-College Financial Stability"
    assert crits[crit["id"]]["description"] == "Life after college, not tuition."
    assert crits[crit["id"]]["weight"] == 5
    vibe = next(c for c in final["criteria"] if c["name"] == "Campus Vibe")
    score_keys = {(s["option_id"], s["criterion_id"]) for s in final["scores"]}
    assert (opt_a["id"], crit["id"]) in score_keys  # original score kept after rename
    assert (opt_a["id"], vibe["id"]) in score_keys
    assert (opt_b["id"], crit["id"]) in score_keys

    parked = {p["text"]: p for p in final["parked"]}
    assert parked["Tuition debt"]["resolved"]
    assert "Typo worry" not in parked
    assert "Dorm waitlist length" in parked
    assert "Job placement rates" in parked

    bad = {
        "action_type": "manage_parked",
        "title": "Nothing",
        "payload": {"decision_id": dec["id"], "resolve": ["nope"]},
    }
    fake2 = FakeCoachRunner(chunks=[f"x\n\n```decisions-proposal\n{json.dumps(bad)}\n```"])
    c2 = TestClient(create_decisions_app(cfg, coach_runner=fake2), base_url="http://127.0.0.1:8170")
    assert c2.post("/api/auth/dev").status_code == 200
    with c2.stream("POST", f"/api/advisor/threads/{th['id']}/chat", json={"message": "y", "decision_id": dec["id"]}) as r:
        for line in r.iter_lines():
            if line.startswith("data:") and json.loads(line[5:].strip()).get("type") == "done":
                bad_prop = json.loads(line[5:].strip())["proposals"][0]
    assert c2.post(f"/api/advisor/proposals/{bad_prop['id']}/apply").status_code == 400


# ── Guided mode ──────────────────────────────────────────────────────────────


def _guided_board(client: TestClient) -> dict[str, Any]:
    created = client.post(
        "/api/decisions",
        json={
            "brain_dump": "Should I transfer to art school?",
            "options": [{"title": "Transfer"}, {"title": "Stay"}, {"title": "Take a gap term"}],
            "criteria": [
                {"name": "Creative Growth", "weight": 3},
                {"name": "Financial Safety", "weight": 4},
                {"name": "Friends Nearby", "weight": 3},
            ],
        },
    ).json()["decision"]
    opts = {o["title"]: o["id"] for o in created["options"]}
    crits = {c["name"]: c["id"] for c in created["criteria"]}
    # Transfer wins creativity, Stay wins money; friends track money (no conflict with it).
    grid = {
        ("Transfer", "Creative Growth"): 5,
        ("Stay", "Creative Growth"): 2,
        ("Take a gap term", "Creative Growth"): 3,
        ("Transfer", "Financial Safety"): 2,
        ("Stay", "Financial Safety"): 5,
        ("Take a gap term", "Financial Safety"): 3,
        ("Transfer", "Friends Nearby"): 2,
        ("Stay", "Friends Nearby"): 5,
        ("Take a gap term", "Friends Nearby"): 3,
    }
    for (o, c), sc in grid.items():
        assert client.put(
            f"/api/decisions/{created['id']}/scores",
            json={"option_id": opts[o], "criterion_id": crits[c], "score": sc},
        ).status_code == 200
    return {"id": created["id"], "opts": opts, "crits": crits}


def test_guided_is_default_mode_with_six_steps(tmp_path: Path) -> None:
    client = _client_authed(tmp_path)
    me = client.get("/api/auth/me").json()
    assert me["profile"]["default_mode"] == "guided"
    dec = client.post("/api/decisions", json={"brain_dump": "Move cities?"}).json()["decision"]
    assert dec["mode"] == "guided"
    assert dec["guided"] == {}
    moved = client.patch(f"/api/decisions/{dec['id']}", json={"current_step": 9}).json()["decision"]
    assert moved["current_step"] == 6
    # Guided decisions are never "promoted" into Deep
    assert client.post(f"/api/decisions/{dec['id']}/promote").json()["decision"]["mode"] == "guided"


def test_guided_frame_guide_and_answers_feed_context(tmp_path: Path) -> None:
    client = _client_authed(tmp_path)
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

    from app.guided import ai_context_bundle

    bundle = {"brain_dump": "notes", "guided": {"frame_answers": {"Deadline?": "Friday"}}}
    assert "Deadline? → Friday" in ai_context_bundle(bundle)["brain_dump"]
    assert client.post(f"/api/decisions/{dec['id']}/guide", json={"step": "nope"}).status_code == 400


def test_guided_rank_asks_only_conflicting_pairs_and_applies(tmp_path: Path) -> None:
    client = _client_authed(tmp_path)
    b = _guided_board(client)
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
    client = _client_authed(tmp_path)
    b = _guided_board(client)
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
    from app.guided import apply_check_answer, infer_full_comparisons

    assert apply_check_answer(2, 4, "a") == (4, 2)
    assert apply_check_answer(3, 3, "a") == (4, 3)
    assert apply_check_answer(5, 5, "b") == (4, 5)
    assert apply_check_answer(2, 5, "same") == (4, 4)
    assert apply_check_answer(4, 2, "a") == (4, 2)

    comps = infer_full_comparisons(["x", "y", "z"], [{"a": "x", "b": "y", "winner": "x"}, {"a": "y", "b": "z", "winner": "y"}], {})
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
    from app.guided import check_key, step_fingerprint

    client = _client_authed(tmp_path)
    b = _guided_board(client)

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

    # Rank fingerprint reacts to score changes
    fp_rank_before = step_fingerprint(dec_after, "rank")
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
    client = _client_authed(tmp_path)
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
                    [{"option_id": o["id"], "criterion_id": c["id"], "score": 3, "note": "Starting neutral baseline"} for o in opts for c in crits],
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

    from dataclasses import replace

    class StubGuide:
        usage_model = "gemini-test"

        def rank(self, bundle: dict[str, Any], tensions: list[dict[str, Any]]):
            _ = bundle
            return {"observation": "Tension found.", "questions": [dict(t, prompt="Pick one") for t in tensions]}, "gemini", {}

    cfg = replace(_make_settings(tmp_path), gemini_api_key="fake-key-for-test")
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
    from app.guided import find_priority_tensions

    # 6 criteria where c1..c5 have stronger mutual conflicts than c6, yet c6 still conflicts with c1.
    # Coverage-first selection must include c6 rather than dropping it below the top-5 cutoff.
    bundle = {
        "options": [
            {"id": "o1", "title": "Opt 1", "status": "active"},
            {"id": "o2", "title": "Opt 2", "status": "active"},
        ],
        "criteria": [
            {"id": f"c{i}", "name": f"Crit {i}", "weight": 3} for i in range(1, 7)
        ],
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
    client = _client_authed(tmp_path)
    b = _guided_board(client)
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


def test_toolbox_ui_assets_importmap_and_sw(tmp_path: Path) -> None:
    import re

    cfg = _make_settings(tmp_path)
    app = create_decisions_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8170")

    home = client.get("/")
    assert home.status_code == 200
    html = home.text
    assert "?v=" not in html
    assert '<script type="importmap">' in html
    assert '"toolbox-ui"' in html

    ui_asset_match = re.search(r'/_toolbox/ui/v/[0-9a-f]+/ui\.js', html)
    assert ui_asset_match is not None
    ui_resp = client.get(ui_asset_match.group(0))
    assert ui_resp.status_code == 200
    assert "immutable" in (ui_resp.headers.get("cache-control") or "")

    app_asset_match = re.search(r'/static/v/[0-9a-f]+/app\.js', html)
    assert app_asset_match is not None
    app_resp = client.get(app_asset_match.group(0))
    assert app_resp.status_code == 200
    assert "immutable" in (app_resp.headers.get("cache-control") or "")

    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert sw.headers.get("service-worker-allowed") == "/"
    assert "sw-runtime.js" in sw.text
    assert "decisions" in sw.text


def test_proposal_apply_10s_undo_batch_and_expiry(tmp_path: Path) -> None:
    import time

    create_prop = {
        "title": "Start Laptop Upgrade Decision",
        "action": "create_decision",
        "summary": "Create a new guided decision with two starter options.",
        "payload": {
            "title": "Laptop Upgrade",
            "mode": "quick",
            "options": [{"title": "Keep current laptop"}, {"title": "Buy new M4"}],
            "criteria": [{"name": "Battery Life", "weight": 4}],
        },
    }
    mutate_prop = {
        "title": "Add Refurbished Option",
        "action": "manage_options",
        "summary": "Add a lower-cost middle option.",
        "payload": {"add": [{"title": "Buy certified refurb"}]},
    }
    coach = FakeCoachRunner(
        chunks=[
            "Here are two starter proposals:\n```decisions-proposal\n"
            + json.dumps(create_prop)
            + "\n```\n```decisions-proposal\n"
            + json.dumps(mutate_prop)
            + "\n```"
        ]
    )
    client = _client_authed(tmp_path, coach=coach)

    # First verify create_decision apply + 10s compensating Undo deletes the created decision
    th = client.post("/api/advisor/threads", json={"title": "Undo test"}).json()["thread"]
    sse = client.post(f"/api/advisor/threads/{th['id']}/chat", json={"message": "Help me decide on a laptop"})
    assert sse.status_code == 200
    thread_data = client.get(f"/api/advisor/threads/{th['id']}").json()
    props = thread_data["proposals"]
    assert len(props) == 2
    p_create, p_mutate = props[0], props[1]

    applied = client.post(f"/api/advisor/proposals/{p_create['id']}/apply")
    assert applied.status_code == 200
    applied_body = applied.json()
    assert applied_body["undoable"] is True
    created_dec_id = applied_body["result"]["decision"]["id"]
    assert client.get(f"/api/decisions/{created_dec_id}").status_code == 200

    undone = client.post(f"/api/advisor/proposals/{p_create['id']}/undo")
    assert undone.status_code == 200
    assert undone.json()["proposal"]["status"] == "undone"
    assert client.get(f"/api/decisions/{created_dec_id}").status_code == 404

    # Batch dismiss remaining proposal
    batch_dis = client.post("/api/advisor/proposals/dismiss", json={"proposal_ids": [p_mutate["id"]]})
    assert batch_dis.status_code == 200
    assert batch_dis.json()["count"] == 1

    # Verify bundle-restore Undo on an existing decision + batch-apply
    existing_dec = client.post(
        "/api/decisions",
        json={"title": "Original Title", "mode": "quick", "options": [{"title": "Opt 1"}]},
    ).json()["decision"]

    coach2 = FakeCoachRunner(
        chunks=[
            "Updates:\n```decisions-proposal\n"
            + json.dumps(
                {
                    "title": "Rename Decision",
                    "action": "update_frame",
                    "payload": {"title": "Renamed Title"},
                }
            )
            + "\n```\n```decisions-proposal\n"
            + json.dumps(
                {
                    "title": "Add Option 2",
                    "action": "manage_options",
                    "payload": {"add": [{"title": "Opt 2"}]},
                }
            )
            + "\n```"
        ]
    )
    cfg_short = _make_settings(tmp_path / "short_undo")
    app_short = create_decisions_app(cfg_short, coach_runner=coach2, proposal_undo_window_seconds=10.0)
    c2 = TestClient(app_short, base_url="http://127.0.0.1:8170")
    assert c2.post("/api/auth/dev").status_code == 200
    dec2 = c2.post(
        "/api/decisions",
        json={"title": "Original Title", "mode": "quick", "options": [{"title": "Opt 1"}]},
    ).json()["decision"]
    th2 = c2.post("/api/advisor/threads", json={"title": "Batch test", "decision_id": dec2["id"]}).json()["thread"]
    c2.post(f"/api/advisor/threads/{th2['id']}/chat", json={"message": "Update board", "decision_id": dec2["id"]})
    props2 = c2.get(f"/api/advisor/threads/{th2['id']}").json()["proposals"]
    assert len(props2) == 2

    batch_app = c2.post(
        "/api/advisor/proposals/batch-apply",
        json={"proposal_ids": [props2[0]["id"], props2[1]["id"]]},
    )
    assert batch_app.status_code == 200
    assert batch_app.json()["count"] == 2
    after_batch = c2.get(f"/api/decisions/{dec2['id']}").json()["decision"]
    assert after_batch["title"] == "Renamed Title"
    assert len(after_batch["options"]) == 2

    # Undoing an earlier proposal must never erase a later proposal.
    undo_rename_url = f"/api/advisor/proposals/{props2[0]['id']}/undo"
    assert c2.post(undo_rename_url).status_code == 409
    assert c2.get(f"/api/decisions/{dec2['id']}").json()["decision"] == after_batch

    # Undo the second proposal (restores options back to 1!)
    undo_opt = c2.post(f"/api/advisor/proposals/{props2[1]['id']}/undo")
    assert undo_opt.status_code == 200
    assert len(undo_opt.json()["result"]["decision"]["options"]) == 1

    # An unrelated change from another tab is protected too.
    assert c2.post(f"/api/decisions/{dec2['id']}/options", json={"title": "Manual"}).status_code == 200
    assert c2.post(undo_rename_url).status_code == 409
    current = c2.get(f"/api/decisions/{dec2['id']}").json()["decision"]
    assert [opt["title"] for opt in current["options"]] == ["Opt 1", "Manual"]

    # Verify 409 when undo window expires
    cfg_exp = _make_settings(tmp_path / "exp_undo")
    app_exp = create_decisions_app(cfg_exp, coach_runner=coach2, proposal_undo_window_seconds=0.05)
    c3 = TestClient(app_exp, base_url="http://127.0.0.1:8170")
    assert c3.post("/api/auth/dev").status_code == 200
    dec3 = c3.post("/api/decisions", json={"title": "Exp Test", "mode": "quick"}).json()["decision"]
    th3 = c3.post("/api/advisor/threads", json={"title": "Exp", "decision_id": dec3["id"]}).json()["thread"]
    c3.post(f"/api/advisor/threads/{th3['id']}/chat", json={"message": "Update", "decision_id": dec3["id"]})
    p_exp = c3.get(f"/api/advisor/threads/{th3['id']}").json()["proposals"][0]
    assert c3.post(f"/api/advisor/proposals/{p_exp['id']}/apply").status_code == 200
    time.sleep(0.08)
    expired = c3.post(f"/api/advisor/proposals/{p_exp['id']}/undo")
    assert expired.status_code == 409
    assert existing_dec["id"]


def test_decisions_extract_autofill_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from dataclasses import replace

    cfg = replace(_make_settings(tmp_path), gemini_api_key="test-gemini-key")
    app = create_decisions_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8170")

    # Unauthenticated returns 401
    assert client.post("/api/decisions/extract", json={"text": "Offer A vs B"}).status_code == 401

    assert client.post("/api/auth/dev").status_code == 200

    def fake_extract(**kwargs: Any) -> dict[str, Any]:
        assert "Offer A" in kwargs.get("text", "")
        return {
            "title": "Choose between Job Offer A and Staying",
            "mode": "deep",
            "reversibility": "costly",
            "core_question": "Does the extra scope outweigh the commute?",
            "deadline": "2026-06-15",
            "brain_dump": "Offer A pays 15% more with a 35-minute commute.",
            "options": [{"title": "Accept Offer A"}, {"title": "Stay in current role"}],
            "criteria": [{"name": "Daily Commute", "weight": 5, "is_dealbreaker": False}],
            "parked": [{"kind": "worry", "text": "Will the new manager be supportive?"}],
        }

    monkeypatch.setattr("toolbox_core.gemini_extract.extract_structured_json", fake_extract)

    res = client.post("/api/decisions/extract", json={"text": "Offer A pays 15% more..."})
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    fields = body["fields"]
    assert fields["title"] == "Choose between Job Offer A and Staying"
    assert fields["mode"] == "deep"
    assert fields["reversibility"] == "costly"
    assert len(fields["options"]) == 2
    assert len(fields["criteria"]) == 1
    assert len(fields["parked"]) == 1


def test_decisions_agent_runner_inherits_shared_kernel(tmp_path: Path) -> None:
    from app.agent_runner import DecisionsAgentRunner
    from toolbox_core.agent_runner import ToolboxAgentRunner

    cfg = _make_settings(tmp_path)
    runner = DecisionsAgentRunner(cfg)
    assert isinstance(runner, ToolboxAgentRunner)
    assert runner.enable_feedback is True
    assert runner.write_manifest is True
    assert runner.proposal_fence_tag == "decisions-proposal"


def test_phase6_db_closure_guided_quotas_dev_login_and_cycle_detection(tmp_path: Path) -> None:
    import sqlite3
    from dataclasses import replace

    from app.db import DecisionsDB
    from app.guided import detect_intransitive_cycles, infer_full_comparisons

    # 1. SQLite connections always close when leaving `with db._connect()`
    db = DecisionsDB(tmp_path / "decisions_close.db")
    with db._connect() as conn:
        assert conn.execute("SELECT 1").fetchone()[0] == 1
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")

    # 2. POST /api/auth/dev-login alias works alongside /api/auth/dev
    cfg = replace(_make_settings(tmp_path / "dev_login"), gemini_api_key="test-key")
    app = create_decisions_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8170")
    res_alias = client.post("/api/auth/dev-login")
    assert res_alias.status_code == 200
    assert res_alias.json()["user"]["email"] == cfg.dev_bypass_email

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

    # 4. Quota enforcement (token & USD caps) across ALL 6 Guided/generator endpoints + /api/decisions/extract
    quota_cfg = replace(
        _make_settings(tmp_path / "quota"),
        gemini_api_key="test-key",
        member_monthly_usd_limit=0.05,
        app_monthly_token_limit=10_000,
    )
    q_app = create_decisions_app(quota_cfg)
    q_client = TestClient(q_app, base_url="http://127.0.0.1:8170")
    assert q_client.post("/api/auth/dev-login").status_code == 200
    q_dec = q_client.post("/api/decisions", json={"title": "Quota Test", "mode": "guided"}).json()["decision"]
    q_did = q_dec["id"]
    q_crit = q_client.post(f"/api/decisions/{q_did}/criteria", json={"name": "Impact", "weight": 4}).json()["criterion"]
    q_db = DecisionsDB(quota_cfg.db_path)
    uid = q_db.upsert_user(quota_cfg.dev_bypass_email, "Local Dev", "", "admin")["id"]

    # Exceed member_monthly_usd_limit ($0.06 >= $0.05) -> all 7 AI endpoints return 429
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
    assert q_client.post("/api/decisions/extract", json={"text": "Offer A vs Offer B"}).status_code == 429





