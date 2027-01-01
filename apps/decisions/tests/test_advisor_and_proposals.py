"""AI Adviser zero-leak SSE streaming, canonical proposals, 10s Undo, and user isolation tests."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from conftest import FakeCoachRunner, client_authed, make_settings
from fastapi.testclient import TestClient

from app.main import create_decisions_app
from app.prompts import extract_proposals_from_response


def test_advisor_zero_leak_streaming_and_proposal_apply(tmp_path: Path) -> None:
    proposal_block = (
        "```decisions-proposal\n"
        '{"action_type": "create_decision", "title": "Structure laptop choice", '
        '"summary": "Creates a Quick decision with 2 options and 2 factors.", '
        '"payload": {"title": "Replace laptop now or wait", "mode": "quick", "reversibility": "two_way", '
        '"options": [{"title": "Buy now"}, {"title": "Wait 6 months"}], '
        '"criteria": [{"name": "Daily friction", "weight": 5}, {"name": "Cost", "weight": 4}], '
        '"parked": [{"kind": "worry", "text": "Price drop later"}]}}\n'
        "```"
    )
    # Chunk intentionally splits the opening fence to test zero-leak holdback
    chunks = [
        "This looks like a classic Two-Way Door. ",
        "I drafted a clean Quick decision below so you can react to it instead of looping.\n\n``",
        "`decisions-pro",
        "posal\n" + proposal_block.split("\n", 1)[1],
    ]
    fake = FakeCoachRunner(chunks=chunks)
    client = client_authed(tmp_path, coach=fake)

    th = client.post("/api/advisor/threads", json={"title": "Laptop dilemma"}).json()["thread"]

    sse_events: list[dict[str, Any]] = []
    with client.stream(
        "POST",
        "/api/advisor/stream",
        json={"thread_id": th["id"], "message": "I keep looping on whether to replace my noisy laptop now or wait."},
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
    applied = client.post("/api/advisor/proposals/apply", json={"proposal_id": prop_id})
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
    cfg = make_settings(tmp_path)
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
            "payload": {
                "decision_id": dec["id"],
                "core_question": "Which project ships faster?",
                "good_enough_bar": "Ships in 2 weeks",
            },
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
            "payload": {
                "decision_id": dec["id"],
                "scores": [{"option_id": opt_a["id"], "criterion_id": crit_0["id"], "score": 5}],
            },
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
            "payload": {
                "decision_id": dec["id"],
                "chosen_option_id": opt_a["id"],
                "decision_reason": "Clear first step",
                "revisit_date": "2027-02-01",
            },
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
    with c1.stream(
        "POST",
        "/api/advisor/stream",
        json={"thread_id": th["id"], "message": "Help", "decision_id": dec["id"]},
    ) as resp:
        for line in resp.iter_lines():
            if line.startswith("data:"):
                ev = json.loads(line[5:].strip())
                if ev.get("type") == "done":
                    done_props = ev["proposals"]

    assert len(done_props) == 8
    for p in done_props[:-1]:
        r = c1.post("/api/advisor/proposals/apply", json={"proposal_id": p["id"]})
        assert r.status_code == 200, r.text
    dis = c1.post("/api/advisor/proposals/dismiss", json={"proposal_id": done_props[-1]["id"]})
    assert dis.status_code == 200
    assert dis.json()["dismissed"][0]["status"] == "dismissed"

    final_dec = c1.get(f"/api/decisions/{dec['id']}").json()["decision"]
    # DECISIONS-3: legacy update_frame core_question consolidates onto title and clears core_question
    assert final_dec["title"] == "Which project ships faster?"
    assert final_dec["core_question"] == ""
    assert len(final_dec["options"]) == 3
    assert len(final_dec["criteria"]) == 2
    assert len(final_dec["scores"]) == 1
    assert len(final_dec["parked"]) == 1
    assert final_dec["stress_test"]["premortem"] == "Takes 2x longer"
    assert final_dec["chosen_option_id"] == opt_a["id"]

    # Direct title edit via PATCH clears any pre-existing legacy DB core_question
    seeded_legacy = c1.post(
        "/api/decisions",
        json={"title": "Old title", "core_question": "Legacy uneditable subtitle"},
    ).json()["decision"]
    assert seeded_legacy["core_question"] == "Legacy uneditable subtitle"
    renamed_legacy = c1.patch(
        f"/api/decisions/{seeded_legacy['id']}",
        json={"title": "New clear title"},
    ).json()["decision"]
    assert renamed_legacy["title"] == "New clear title"
    assert renamed_legacy["core_question"] == ""

    # User B (member@example.com) cannot read User A's decision
    cfg_b = make_settings(tmp_path, dev_email="member@example.com")
    app_b = create_decisions_app(cfg_b)
    c2 = TestClient(app_b, base_url="http://127.0.0.1:8170")
    assert c2.post("/api/auth/dev").status_code == 200
    assert c2.get(f"/api/decisions/{dec['id']}").status_code == 404
    assert c2.get("/api/decisions").json()["decisions"] == []


def test_advisor_prompt_modes_and_create_decision_core_question_consolidation(tmp_path: Path) -> None:
    """DECISIONS-3 & DECISIONS-5: prompt documents Guided(6)/Manual(5), manage_parked only, and folds core_question."""
    from app.prompts import build_advisor_prompt

    manual_prompt = build_advisor_prompt(
        user_message="Help me compare these options.",
        active_decision={
            "id": "dec_m1",
            "title": "Keep or replace sedan?",
            "mode": "manual",
            "status": "active",
            "current_step": 4,
            "reversibility": "costly",
            "options": [],
            "criteria": [],
            "parked": [],
        },
        active_analysis=None,
        calibration={"today": "2027-01-01", "counts": {"active": 1, "decided": 0, "revisit_due": 0, "reviewed": 0}},
        all_decisions=[],
    )
    assert "Manual mode (5 steps)" in manual_prompt
    assert '"guided"' in manual_prompt and '"manual"' in manual_prompt
    assert "Quick decision" not in manual_prompt
    assert "add_parked_thoughts" not in manual_prompt
    assert "manage_parked" in manual_prompt
    assert '"core_question"' not in manual_prompt

    guided_prompt = build_advisor_prompt(
        user_message="Help me rank.",
        active_decision={
            "id": "dec_g1",
            "title": "Transfer schools?",
            "mode": "guided",
            "status": "active",
            "current_step": 4,
            "reversibility": "costly",
            "options": [],
            "criteria": [],
            "parked": [],
        },
        active_analysis=None,
        calibration={"today": "2027-01-01", "counts": {"active": 1, "decided": 0, "revisit_due": 0, "reviewed": 0}},
        all_decisions=[],
    )
    assert "Guided mode (6 steps)" in guided_prompt

    # create_decision with both title and distinct core_question folds core_question into brain_dump
    prop_block = (
        "```decisions-proposal\n"
        + json.dumps(
            {
                "title": "Create laptop decision",
                "action": "create_decision",
                "summary": "Creates a Guided decision.",
                "payload": {
                    "title": "Replace laptop now or wait?",
                    "mode": "guided",
                    "core_question": "Does battery lag justify spending $1,200 this month?",
                    "brain_dump": "Current battery lasts 2 hours.",
                },
            }
        )
        + "\n```"
    )
    client = client_authed(tmp_path, coach=FakeCoachRunner(chunks=["Drafted.\n\n" + prop_block]))
    th = client.post("/api/advisor/threads", json={"title": "Laptop"}).json()["thread"]
    prop_id = ""
    with client.stream("POST", "/api/advisor/stream", json={"thread_id": th["id"], "message": "Laptop?"}) as r:
        for line in r.iter_lines():
            if line.startswith("data:"):
                ev = json.loads(line[5:].strip())
                if ev.get("type") == "done":
                    prop_id = ev["proposals"][0]["id"]
    applied = client.post("/api/advisor/proposals/apply", json={"proposal_id": prop_id})
    assert applied.status_code == 200
    created = applied.json()["result"]["decision"]
    assert created["title"] == "Replace laptop now or wait?"
    assert created["core_question"] == ""
    assert "Does battery lag justify spending $1,200 this month?" in created["brain_dump"]
    assert "Current battery lasts 2 hours." in created["brain_dump"]


def test_criterion_rename_in_place_name_scored_and_manage_parked(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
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
    with c1.stream(
        "POST", "/api/advisor/stream", json={"thread_id": th["id"], "message": "x", "decision_id": dec["id"]}
    ) as r:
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
        res = c1.post("/api/advisor/proposals/apply", json={"proposal_id": p["id"]})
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
    bad_prop: dict[str, Any] = {}
    with c2.stream(
        "POST", "/api/advisor/stream", json={"thread_id": th["id"], "message": "y", "decision_id": dec["id"]}
    ) as r:
        for line in r.iter_lines():
            if line.startswith("data:") and json.loads(line[5:].strip()).get("type") == "done":
                bad_prop = json.loads(line[5:].strip())["proposals"][0]
    assert c2.post("/api/advisor/proposals/apply", json={"proposal_id": bad_prop["id"]}).status_code == 400


def test_proposal_apply_10s_undo_batch_and_expiry(tmp_path: Path) -> None:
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
    client = client_authed(tmp_path, coach=coach)

    # First verify create_decision apply + 10s compensating Undo deletes the created decision
    th = client.post("/api/advisor/threads", json={"title": "Undo test"}).json()["thread"]
    sse = client.post("/api/advisor/stream", json={"thread_id": th["id"], "message": "Help me decide on a laptop"})
    assert sse.status_code == 200
    thread_data = client.get(f"/api/advisor/threads/{th['id']}").json()
    props = thread_data["proposals"]
    assert len(props) == 2
    p_create, p_mutate = props[0], props[1]

    applied = client.post("/api/advisor/proposals/apply", json={"proposal_id": p_create["id"]})
    assert applied.status_code == 200
    applied_body = applied.json()
    assert applied_body["undoable"] is True
    created_dec_id = applied_body["result"]["decision"]["id"]
    assert client.get(f"/api/decisions/{created_dec_id}").status_code == 200

    undone = client.post("/api/advisor/proposals/undo", json={"proposal_id": p_create["id"]})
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
    cfg_short = make_settings(tmp_path / "short_undo")
    app_short = create_decisions_app(cfg_short, coach_runner=coach2, proposal_undo_window_seconds=10.0)
    c2 = TestClient(app_short, base_url="http://127.0.0.1:8170")
    assert c2.post("/api/auth/dev").status_code == 200
    dec2 = c2.post(
        "/api/decisions",
        json={"title": "Original Title", "mode": "quick", "options": [{"title": "Opt 1"}]},
    ).json()["decision"]
    th2 = c2.post("/api/advisor/threads", json={"title": "Batch test", "decision_id": dec2["id"]}).json()["thread"]
    c2.post("/api/advisor/stream", json={"thread_id": th2["id"], "message": "Update board", "decision_id": dec2["id"]})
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
    assert c2.post("/api/advisor/proposals/undo", json={"proposal_id": props2[0]["id"]}).status_code == 409
    assert c2.get(f"/api/decisions/{dec2['id']}").json()["decision"] == after_batch

    # Undo the second proposal (restores options back to 1!)
    undo_opt = c2.post("/api/advisor/proposals/undo", json={"proposal_id": props2[1]["id"]})
    assert undo_opt.status_code == 200
    assert len(undo_opt.json()["data"]["decision"]["options"]) == 1

    # An unrelated change from another tab is protected too.
    assert c2.post(f"/api/decisions/{dec2['id']}/options", json={"title": "Manual"}).status_code == 200
    assert c2.post("/api/advisor/proposals/undo", json={"proposal_id": props2[0]["id"]}).status_code == 409
    current = c2.get(f"/api/decisions/{dec2['id']}").json()["decision"]
    assert [opt["title"] for opt in current["options"]] == ["Opt 1", "Manual"]

    # Verify 409 when undo window expires
    cfg_exp = make_settings(tmp_path / "exp_undo")
    app_exp = create_decisions_app(cfg_exp, coach_runner=coach2, proposal_undo_window_seconds=0.05)
    c3 = TestClient(app_exp, base_url="http://127.0.0.1:8170")
    assert c3.post("/api/auth/dev").status_code == 200
    dec3 = c3.post("/api/decisions", json={"title": "Exp Test", "mode": "quick"}).json()["decision"]
    th3 = c3.post("/api/advisor/threads", json={"title": "Exp", "decision_id": dec3["id"]}).json()["thread"]
    c3.post("/api/advisor/stream", json={"thread_id": th3["id"], "message": "Update", "decision_id": dec3["id"]})
    p_exp = c3.get(f"/api/advisor/threads/{th3['id']}").json()["proposals"][0]
    assert c3.post("/api/advisor/proposals/apply", json={"proposal_id": p_exp["id"]}).status_code == 200
    time.sleep(0.08)
    expired = c3.post("/api/advisor/proposals/undo", json={"proposal_id": p_exp["id"]})
    assert expired.status_code == 409
    assert existing_dec["id"]
