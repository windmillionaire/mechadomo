"""Tests for Error Log & Cross-Test Drill, Cornell Study Sheet,
Socratic Coach Mode & Verification Provenance, workspace snapshots, and practice-test draft persistence.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from conftest import CSRF_HEADERS, FakeAgentRunner, auth_cookie, make_settings
from fastapi.testclient import TestClient

from app.artifact_server import create_artifact_app
from app.db import Database
from app.main import create_studio_app
from app.practice_tests import (
    finalize_generated_test,
    finalize_graded_test,
    render_practice_test_html,
)
from app.prompts import build_turn_prompt


def _seed_graded_test(
    topic_dir: Path,
    slug: str,
    test_number: int,
    *,
    title: str,
    questions: list[dict[str, Any]],
    results_questions: list[dict[str, Any]],
    answers: dict[str, dict[str, Any]] | None = None,
) -> None:
    test_dir = topic_dir / "artifacts" / slug
    test_dir.mkdir(parents=True, exist_ok=True)
    (test_dir / "test.json").write_text(
        json.dumps(
            {
                "title": title,
                "instructions": "Show your work.",
                "estimated_minutes": 15,
                "questions": questions,
            }
        ),
        encoding="utf-8",
    )
    assert finalize_generated_test(topic_dir, slug, test_number) is not None
    if answers is not None:
        (test_dir / "submission.json").write_text(
            json.dumps({"submitted_at": "2026-12-30T12:00:00Z", "answers": answers}),
            encoding="utf-8",
        )
    (test_dir / "results.json").write_text(
        json.dumps(
            {
                "summary": f"Summary for {title}",
                "strengths": ["Setup"],
                "focus_areas": [q.get("topic_tag", "") for q in questions if q.get("topic_tag")],
                "questions": results_questions,
            }
        ),
        encoding="utf-8",
    )
    meta = finalize_graded_test(topic_dir, slug)
    assert meta is not None and meta["test_meta"]["status"] == "graded"


class _DrillGradingRunner(FakeAgentRunner):
    """Grades practice-test-3 with q1 correct and q2 partial so auto-clear & dedup are verified."""

    async def run_turn(
        self,
        *,
        turn_id: str,
        user_id: str,
        user_role: str,
        topic_id: str,
        topic_dir: Path,
        prompt: str,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
    ) -> AsyncIterator[dict[str, Any]]:
        self.calls.append({"topic_id": topic_id, "prompt": prompt, "model": model})
        conv_id = conversation_id or "conv-drill"
        yield {"type": "init", "conversation_id": conv_id, "model": model or "default"}
        m = re.search(r"artifacts/(practice-test-\d+)/results\.json", prompt)
        if m:
            slug = m.group(1)
            test_dir = topic_dir / "artifacts" / slug
            (test_dir / "results.json").write_text(
                json.dumps(
                    {
                        "summary": "Cleared Q1, still refining Q2.",
                        "strengths": ["Integration by Parts"],
                        "focus_areas": ["Trig Substitution"],
                        "questions": [
                            {
                                "id": "q1",
                                "earned_points": 20,
                                "max_points": 20,
                                "status": "correct",
                                "feedback": "Exact solution.",
                                "solution": "Clean work.",
                            },
                            {
                                "id": "q2",
                                "earned_points": 10,
                                "max_points": 20,
                                "status": "partial",
                                "feedback": "Reference triangle inverted.",
                                "solution": "Draw sec theta = x/3.",
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
        yield {"type": "delta", "text": "Graded drill."}
        yield {
            "type": "result",
            "conversation_id": conv_id,
            "status": "SUCCESS",
            "response": "Graded drill.",
            "error": "",
            "usage": {"input_tokens": 200, "output_tokens": 80, "thinking_tokens": 0, "cache_read_tokens": 0},
            "duration_seconds": 0.9,
        }


def test_study1_mistake_notebook_crud_drill_autoclear_and_isolation(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    runner = _DrillGradingRunner()
    studio_client = TestClient(create_studio_app(settings, runner=runner))
    artifact_client = TestClient(create_artifact_app(settings))
    db = Database(settings.db_path)

    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    daughter = db.upsert_user(email="daughter@example.com", name="Daughter", role="member")
    son_cookies = auth_cookie(settings, son)
    daughter_cookies = auth_cookie(settings, daughter)

    topic_id = studio_client.post(
        "/api/topics",
        json={"title": "AP Calc BC"},
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    ).json()["topic"]["id"]
    topic_dir = settings.users_dir / son["id"] / "topics" / topic_id

    # Seed two graded tests with misses across both
    _seed_graded_test(
        topic_dir,
        "practice-test-1",
        1,
        title="Practice Test 1: Parts",
        questions=[
            {
                "id": "q1",
                "type": "multiple_choice",
                "points": 10,
                "topic_tag": "U-Sub",
                "prompt": "Evaluate $\\int 2x\\cos(x^2)dx$.",
                "choices": [{"id": "A", "text": "$\\sin(x^2)+C$"}],
                "answer_key": "A",
                "rubric": "SECRET_T1_Q1",
            },
            {
                "id": "q2",
                "type": "free_response",
                "points": 20,
                "topic_tag": "Integration by Parts",
                "prompt": "Compute $\\int e^x \\sin(2x) dx$.",
                "answer_key": "SECRET_T1_Q2_KEY",
                "rubric": "SECRET_T1_Q2_RUBRIC",
            },
        ],
        results_questions=[
            {"id": "q1", "earned_points": 10, "max_points": 10, "status": "correct", "feedback": "Nice", "solution": "A"},
            {
                "id": "q2",
                "earned_points": 4,
                "max_points": 20,
                "status": "incorrect",
                "feedback": "Dropped minus sign moving -4I.",
                "solution": "$5I = e^x(\\sin 2x - 2\\cos 2x)$",
            },
        ],
        answers={
            "q1": {"choice": "A", "text": "", "photos": []},
            "q2": {"choice": "", "text": "Got -3I", "photos": []},
        },
    )
    _seed_graded_test(
        topic_dir,
        "practice-test-2",
        2,
        title="Practice Test 2: Trig Sub",
        questions=[
            {
                "id": "q1",
                "type": "free_response",
                "points": 20,
                "topic_tag": "Trig Substitution",
                "prompt": "Evaluate $\\int \\frac{dx}{x^2\\sqrt{x^2-9}}$.",
                "answer_key": "SECRET_T2_Q1_KEY",
                "rubric": "SECRET_T2_Q1_RUBRIC",
            },
        ],
        results_questions=[
            {
                "id": "q1",
                "earned_points": 14,
                "max_points": 20,
                "status": "partial",
                "feedback": "Inverted sin theta.",
                "solution": "$\\frac{\\sqrt{x^2-9}}{9x}+C$",
            },
        ],
        answers={"q1": {"choice": "", "text": "Used x = 3 sec theta", "photos": []}},
    )

    # 1. Auth & cross-user isolation on GET /mistakes
    assert studio_client.get(f"/api/topics/{topic_id}/mistakes").status_code == 401
    assert studio_client.get(f"/api/topics/{topic_id}/mistakes", cookies=daughter_cookies).status_code == 404

    # 2. Topic detail includes live mistakes_summary with open_tag_counts
    detail = studio_client.get(f"/api/topics/{topic_id}", cookies=son_cookies).json()
    assert detail["mistakes_summary"]["total"] == 2
    assert detail["mistakes_summary"]["open_count"] == 2
    assert detail["mistakes_summary"]["cleared_count"] == 0
    assert detail["mistakes_summary"]["open_tag_counts"] == {
        "Integration by Parts": 1,
        "Trig Substitution": 1,
    }

    # 3. GET /mistakes aggregates across both tests newest-first
    res = studio_client.get(f"/api/topics/{topic_id}/mistakes", cookies=son_cookies)
    assert res.status_code == 200
    body = res.json()
    assert len(body["mistakes"]) == 2
    assert [(m["test_slug"], m["question_id"]) for m in body["mistakes"]] == [
        ("practice-test-2", "q1"),
        ("practice-test-1", "q2"),
    ]
    assert body["mistakes"][0]["submitted"]["text"] == "Used x = 3 sec theta"
    assert body["mistakes"][1]["result_status"] == "incorrect"
    assert body["summary"]["open_cause_counts"]["unclassified"] == 2

    # 4. PATCH cause, prevention_note, and status (partial updates preserve other fields)
    p1 = studio_client.patch(
        f"/api/topics/{topic_id}/mistakes/practice-test-1/q2",
        json={"cause": "slip"},
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    )
    assert p1.status_code == 200
    assert p1.json()["mistake"]["cause"] == "slip"
    assert p1.json()["mistake"]["prevention_note"] == ""

    p2 = studio_client.patch(
        f"/api/topics/{topic_id}/mistakes/practice-test-1/q2",
        json={"prevention_note": "Circle sign before moving looped integral."},
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    )
    assert p2.status_code == 200
    assert p2.json()["mistake"]["cause"] == "slip"
    assert p2.json()["mistake"]["prevention_note"] == "Circle sign before moving looped integral."
    assert p2.json()["summary"]["open_cause_counts"]["slip"] == 1
    assert len(p2.json()["summary"]["open_rules"]) == 1
    assert p2.json()["summary"]["open_rules"][0]["prevention_note"] == "Circle sign before moving looped integral."

    # Validation, CSRF & isolation guards on PATCH
    assert (
        studio_client.patch(
            f"/api/topics/{topic_id}/mistakes/practice-test-1/q2",
            json={"cause": "invalid_cause"},
            cookies=son_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 400
    )
    assert (
        studio_client.patch(
            f"/api/topics/{topic_id}/mistakes/practice-test-1/q2",
            json={"status": "done"},
            cookies=son_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 400
    )
    assert (
        studio_client.patch(
            f"/api/topics/{topic_id}/mistakes/bad-slug/q2",
            json={"cause": "slip"},
            cookies=son_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 400
    )
    assert (
        studio_client.patch(
            f"/api/topics/{topic_id}/mistakes/practice-test-1/q99",
            json={"cause": "slip"},
            cookies=son_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 404
    )
    assert (
        studio_client.patch(
            f"/api/topics/{topic_id}/mistakes/practice-test-1/q2",
            json={"cause": "concept"},
            cookies=daughter_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 404
    )
    assert (
        studio_client.patch(
            f"/api/topics/{topic_id}/mistakes/practice-test-1/q2",
            json={"cause": "concept"},
            cookies=son_cookies,
            headers={"Origin": "https://evil.example.com"},
        ).status_code
        == 403
    )

    # 5. Zero-token cross-test Mistake Drill (no LLM calls!)
    calls_before = len(runner.calls)
    assert (
        studio_client.post(
            f"/api/topics/{topic_id}/tests/retake-mistakes",
            json={},
            cookies=daughter_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 404
    )
    assert (
        studio_client.post(
            f"/api/topics/{topic_id}/tests/retake-mistakes",
            json={},
            cookies=son_cookies,
            headers={"Origin": "https://evil.example.com"},
        ).status_code
        == 403
    )

    # Order explicit items so q1 is practice-test-1/q2 and q2 is practice-test-2/q1
    drill = studio_client.post(
        f"/api/topics/{topic_id}/tests/retake-mistakes",
        json={
            "items": [
                {"test_slug": "practice-test-1", "question_id": "q2"},
                {"test_slug": "practice-test-2", "question_id": "q1"},
            ]
        },
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    )
    assert drill.status_code == 200
    assert len(runner.calls) == calls_before  # strictly zero LLM tokens!
    drill_data = drill.json()
    assert drill_data["slug"] == "practice-test-3"
    assert drill_data["question_count"] == 2
    assert len(drill_data["source_mistakes"]) == 2

    # Drill HTML strips answer keys & rubrics before grading
    drill_html = artifact_client.get(f"/p/{drill_data['artifact_token']}/{drill_data['path']}")
    assert drill_html.status_code == 200
    assert "SECRET_T1_Q2_KEY" not in drill_html.text
    assert "SECRET_T2_Q1_RUBRIC" not in drill_html.text

    # Cause filter drill with non-matching cause returns 400
    assert (
        studio_client.post(
            f"/api/topics/{topic_id}/tests/retake-mistakes",
            json={"cause": "misread"},
            cookies=son_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 400
    )

    # 6. Grade Mistake Drill (practice-test-3): q1 correct -> auto-clears practice-test-1/q2;
    # q2 partial -> stays open AND does NOT create a duplicate Error Log entry!
    grade_resp = studio_client.post(
        f"/api/topics/{topic_id}/tests/practice-test-3/submit",
        json={
            "answers": {
                "q1": {"choice": "", "text": "5I = e^x(sin 2x - 2 cos 2x)", "photos": []},
                "q2": {"choice": "", "text": "Attempt 2", "photos": []},
            }
        },
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    )
    assert grade_resp.status_code == 200
    assert '"mistakes_summary"' in grade_resp.text

    after_drill = studio_client.get(f"/api/topics/{topic_id}/mistakes", cookies=son_cookies).json()
    assert after_drill["summary"]["total"] == 2  # no duplicate entry from practice-test-3/q2!
    assert after_drill["summary"]["open_count"] == 1
    assert after_drill["summary"]["cleared_count"] == 1
    assert after_drill["summary"]["open_tag_counts"] == {"Trig Substitution": 1}
    assert after_drill["summary"]["open_rules"] == []

    by_key = {(m["test_slug"], m["question_id"]): m for m in after_drill["mistakes"]}
    cleared_item = by_key[("practice-test-1", "q2")]
    assert cleared_item["status"] == "cleared"
    assert cleared_item["cleared_by_slug"] == "practice-test-3"
    assert cleared_item["cause"] == "slip"
    assert cleared_item["prevention_note"] == "Circle sign before moving looped integral."
    assert by_key[("practice-test-2", "q1")]["status"] == "open"

    # Reopening clears cleared_by_slug cleanly
    reopened = studio_client.patch(
        f"/api/topics/{topic_id}/mistakes/practice-test-1/q2",
        json={"status": "open"},
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    ).json()["mistake"]
    assert reopened["status"] == "open"
    assert reopened["cleared_by_slug"] == ""

    # Deleting practice-test-1 via unified /artifacts/{slug} removes its mistake notes cleanly
    del_resp = studio_client.delete(
        f"/api/topics/{topic_id}/artifacts/practice-test-1",
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    )
    assert del_resp.status_code == 200
    assert db.list_mistake_notes(topic_id) == {}


def test_study1_mistake_drill_caps_at_8_questions(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    studio_client = TestClient(create_studio_app(settings, runner=FakeAgentRunner()))
    db = Database(settings.db_path)
    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    cookies = auth_cookie(settings, son)

    topic_id = studio_client.post(
        "/api/topics",
        json={"title": "Physics"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    ).json()["topic"]["id"]
    topic_dir = settings.users_dir / son["id"] / "topics" / topic_id

    questions = [
        {
            "id": f"q{i}",
            "type": "short_answer",
            "points": 10,
            "topic_tag": f"Tag {i}",
            "prompt": f"Problem {i}",
            "answer_key": f"Ans {i}",
        }
        for i in range(1, 12)
    ]
    results_q = [
        {"id": f"q{i}", "earned_points": 0, "max_points": 10, "status": "incorrect", "feedback": "Missed", "solution": "Sol"}
        for i in range(1, 12)
    ]
    _seed_graded_test(
        topic_dir,
        "practice-test-1",
        1,
        title="Practice Test 1: Big Exam",
        questions=questions,
        results_questions=results_q,
    )

    drill = studio_client.post(
        f"/api/topics/{topic_id}/tests/retake-mistakes",
        json={"limit": 15},
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    assert drill.status_code == 200
    assert drill.json()["question_count"] == 8


def test_study3_coach_mode_persistence_prompts_and_sse(tmp_path: Path) -> None:
    # build_turn_prompt remains backward-compatible when tutor_mode omitted or explain
    assert build_turn_prompt("hi", []) == "hi"
    assert build_turn_prompt("hi", [], tutor_mode="explain") == "hi"
    coach_prompt = build_turn_prompt("help me factor", [], tutor_mode="coach")
    assert "[Tutor mode: Coach" in coach_prompt and coach_prompt.endswith("help me factor")
    switched_prompt = build_turn_prompt("next", [], tutor_mode="explain", mode_changed=True)
    assert "[Tutor mode switched to: Explain" in switched_prompt

    settings = make_settings(tmp_path)
    runner = FakeAgentRunner()
    client = TestClient(create_studio_app(settings, runner=runner))
    db = Database(settings.db_path)
    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    cookies = auth_cookie(settings, son)

    # Default topic mode is explain — Socratic withholding guidance MUST NOT appear in AGENTS.md
    t_default = client.post(
        "/api/topics",
        json={"title": "Quadratics", "level": "high_school"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    ).json()["topic"]
    assert t_default["tutor_mode"] == "explain"
    explain_agents_md = (
        settings.users_dir / son["id"] / "topics" / t_default["id"] / "AGENTS.md"
    ).read_text(encoding="utf-8")
    assert "Tutor mode: Explain (Direct)" in explain_agents_md
    assert "Coaching & Pacing (Coach Mode)" not in explain_agents_md
    assert "ask **one** focused question at a time" not in explain_agents_md
    assert "flashcards" not in explain_agents_md.lower()

    # Turn 1 in explain mode
    r1 = client.post(
        f"/api/topics/{t_default['id']}/turns",
        json={"prompt": "Explain discriminant"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    assert r1.status_code == 200
    assert '"tutor_mode": "explain"' in r1.text
    assert '"level": "high_school"' in r1.text
    assert "Tutor mode switched" not in runner.calls[-1]["prompt"]

    # Switch topic to coach mode -> persists in DB and AGENTS.md includes Socratic Coach guidance
    patched = client.patch(
        f"/api/topics/{t_default['id']}",
        json={"tutor_mode": "coach"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    assert patched.status_code == 200
    assert patched.json()["topic"]["tutor_mode"] == "coach"
    agents_md = (settings.users_dir / son["id"] / "topics" / t_default["id"] / "AGENTS.md").read_text(encoding="utf-8")
    assert "Tutor mode: Coach (Socratic)" in agents_md
    assert "Coaching & Pacing (Coach Mode)" in agents_md
    assert "ask **one** focused question at a time" in agents_md

    # Turn 2 after switch emits Coach switch directive and persists tutor_mode='coach' on turn
    r2 = client.post(
        f"/api/topics/{t_default['id']}/turns",
        json={"prompt": "I got x=3 and x=-2"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    assert r2.status_code == 200
    assert "[Tutor mode switched to: Coach" in runner.calls[-1]["prompt"]
    assert '"tutor_mode": "coach"' in r2.text

    # Turn 3 while remaining in Coach mode preserves Coach guidance
    r3 = client.post(
        f"/api/topics/{t_default['id']}/turns",
        json={"prompt": "Try -4 and +3"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    assert r3.status_code == 200
    assert "[Tutor mode: Coach" in runner.calls[-1]["prompt"]

    # Switch back to Explain -> emits Explain switch directive
    client.patch(
        f"/api/topics/{t_default['id']}",
        json={"tutor_mode": "explain"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    r4 = client.post(
        f"/api/topics/{t_default['id']}/turns",
        json={"prompt": "Show final summary"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    assert r4.status_code == 200
    assert "[Tutor mode switched to: Explain" in runner.calls[-1]["prompt"]

    turns = db.list_turns(t_default["id"])
    assert [t["tutor_mode"] for t in turns] == ["explain", "coach", "coach", "explain"]


def test_practice_test_draft_persists_flagged_and_timer_runtime() -> None:
    """Execute embedded practice test script in Node to verify flagged + timerRemainingSec persistence."""
    sample_test = {
        "title": "Practice Test 1: Timer & Flags",
        "instructions": "Work neatly.",
        "estimated_minutes": 15,
        "total_points": 20,
        "questions": [
            {
                "id": "q1",
                "type": "multiple_choice",
                "points": 10,
                "topic_tag": "Algebra",
                "prompt": "Pick A.",
                "choices": [{"id": "A", "text": "Opt A"}, {"id": "B", "text": "Opt B"}],
                "answer_key": "A",
                "rubric": "R1",
            },
            {
                "id": "q2",
                "type": "short_answer",
                "points": 10,
                "topic_tag": "Calc",
                "prompt": "Find 2+2.",
                "choices": [],
                "answer_key": "4",
                "rubric": "R2",
            },
        ],
    }
    html = render_practice_test_html(
        slug="practice-test-1",
        test_number=1,
        status="ready",
        test_data=sample_test,
    )
    assert "serializeFlagged" in html
    assert "timerRemainingSec" in html
    assert "study-studio:jump-question" in html

    # Extract embedded JSON state and inline script from generated practice test HTML
    state_match = re.search(r'<script id="practice-test-state" type="application/json">(.*?)</script>', html, re.S)
    script_matches = re.findall(r"<script>(.*?)</script>", html, re.S)
    assert state_match is not None and script_matches
    state_json = state_match.group(1)
    inline_script = script_matches[-1]

    node_harness = r"""
const vm = require("node:vm");
const stateJson = process.env.TEST_STATE_JSON;
const inlineScript = process.env.TEST_INLINE_SCRIPT;

function makeClassList(el) {
  const set = new Set();
  Object.defineProperty(el, "className", {
    get() { return [...set].join(" "); },
    set(val) {
      set.clear();
      for (const tok of String(val || "").split(/\s+/).filter(Boolean)) set.add(tok);
    },
    enumerable: true,
  });
  return {
    add(...cls) { cls.forEach((c) => set.add(c)); },
    remove(...cls) { cls.forEach((c) => set.delete(c)); },
    toggle(c, force) {
      const next = force === undefined ? !set.has(c) : Boolean(force);
      if (next) set.add(c); else set.delete(c);
      return next;
    },
    contains(c) { return set.has(c); },
  };
}

function makeEl(tag, id = "") {
  const attrs = new Map();
  const listeners = new Map();
  const children = [];
  const el = {
    tagName: String(tag).toUpperCase(),
    id,
    className: "",
    textContent: "",
    value: "",
    hidden: false,
    disabled: false,
    checked: false,
    dataset: {},
    children,
    parentNode: null,
    returnValue: "",
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    addEventListener(ev, fn) {
      if (!listeners.has(ev)) listeners.set(ev, []);
      listeners.get(ev).push(fn);
    },
    dispatch(ev, eventObj = {}) {
      for (const fn of listeners.get(ev) || []) fn(eventObj);
    },
    append(...nodes) {
      for (const n of nodes) {
        if (n && typeof n === "object") { n.parentNode = el; children.push(n); }
      }
    },
    replaceChildren(...nodes) { children.length = 0; el.append(...nodes); },
    closest(sel) {
      let cur = el;
      while (cur) {
        if (sel.startsWith(".") && cur.classList?.contains(sel.slice(1))) return cur;
        cur = cur.parentNode;
      }
      return null;
    },
    querySelector(sel) {
      for (const c of children) {
        if (sel.startsWith(".") && c.classList?.contains(sel.slice(1))) return c;
        if (c.tagName && c.tagName.toLowerCase() === sel.toLowerCase()) return c;
        const deep = c.querySelector?.(sel);
        if (deep) return deep;
      }
      return null;
    },
    querySelectorAll(sel) {
      const out = [];
      for (const c of children) {
        if (sel.startsWith(".") && c.classList?.contains(sel.slice(1))) out.push(c);
        if (c.querySelectorAll) out.push(...c.querySelectorAll(sel));
      }
      return out;
    },
    scrollIntoView() { el._scrolled = true; },
    showModal() {},
    close() {},
    focus() {},
  };
  el.classList = makeClassList(el);
  return el;
}

function runInstance({ initialStorage = {}, opaqueStorage = false }) {
  const storage = new Map(Object.entries(initialStorage));
  const posted = [];
  const winListeners = new Map();
  let intervalCb = null;
  const byId = new Map();

  function registerTree(node) {
    if (!node || typeof node !== "object") return;
    if (node.id) byId.set(node.id, node);
    for (const c of node.children || []) registerTree(c);
  }

  const root = makeEl("main", "root");
  const stateEl = makeEl("script", "practice-test-state");
  stateEl.textContent = stateJson;
  const confirmDlg = makeEl("dialog", "confirm-submit-dialog");
  const confirmMsg = makeEl("p", "confirm-submit-msg");
  const lightbox = makeEl("dialog", "photo-lightbox");
  const lbTitle = makeEl("h1", "photo-lightbox-title");
  const lbImg = makeEl("img", "photo-lightbox-img");
  for (const el of [root, stateEl, confirmDlg, confirmMsg, lightbox, lbTitle, lbImg]) byId.set(el.id, el);

  const document = {
    readyState: "complete",
    createElement(tag) {
      const el = makeEl(tag);
      const origSetId = Object.getOwnPropertyDescriptor(el, "id");
      let _id = "";
      Object.defineProperty(el, "id", {
        get() { return _id; },
        set(v) { _id = String(v); if (_id) byId.set(_id, el); },
      });
      return el;
    },
    createTextNode(t) { return { textContent: String(t) }; },
    getElementById(id) { registerTree(root); return byId.get(id) || null; },
    addEventListener() {},
  };

  const localStorage = opaqueStorage
    ? {
        getItem() { throw new Error("SecurityError"); },
        setItem() { throw new Error("SecurityError"); },
        removeItem() { throw new Error("SecurityError"); },
      }
    : {
        getItem(k) { return storage.has(k) ? storage.get(k) : null; },
        setItem(k, v) { storage.set(k, String(v)); },
        removeItem(k) { storage.delete(k); },
      };

  const windowObj = {
    localStorage,
    parent: { postMessage(msg) { posted.push(msg); } },
    self: {},
    top: {},
    matchMedia: () => ({ matches: false }),
    setInterval(fn) { intervalCb = fn; return 1; },
    clearInterval() { intervalCb = null; },
    setTimeout(fn) { fn(); return 1; },
    clearTimeout() {},
    addEventListener(ev, fn) {
      if (!winListeners.has(ev)) winListeners.set(ev, []);
      winListeners.get(ev).push(fn);
    },
    dispatchMessage(data) {
      for (const fn of winListeners.get("message") || []) fn({ data });
    },
  };

  const sandbox = {
    window: windowObj,
    document,
    HTMLDialogElement: { prototype: { closedBy: "any" } },
    CSS: { supports: () => false },
    URL: { createObjectURL: () => "blob:1", revokeObjectURL() {} },
    console,
  };
  vm.runInNewContext(inlineScript, sandbox);
  registerTree(root);

  return {
    root,
    byId,
    storage,
    posted,
    windowObj,
    tick(n = 1) { for (let i = 0; i < n; i++) intervalCb?.(); },
    getById(id) { return document.getElementById(id); },
  };
}

// Scenario 1: Local storage persistence of flagged + timerRemainingSec + answers
const inst1 = runInstance({});
const q1Card = inst1.getById("q-card-q1");
const q1FlagBtn = q1Card.querySelector(".flag-btn");
q1FlagBtn.dispatch("click");
const toggleBtn = inst1.getById("timer-toggle-btn");
toggleBtn.dispatch("click"); // start
inst1.tick(25); // 900 -> 875
toggleBtn.dispatch("click"); // pause -> persists immediately

const savedRaw = inst1.storage.get("study.testDraft.practice-test-1");
if (!savedRaw) throw new Error("Expected localStorage draft to be saved");
const savedObj = JSON.parse(savedRaw);
if (!savedObj.flagged || savedObj.flagged.q1 !== true) throw new Error("Flagged q1 not persisted: " + savedRaw);
if (savedObj.timerRemainingSec !== 875) throw new Error("Expected timerRemainingSec=875, got " + savedObj.timerRemainingSec);

const lastDraftMsg = [...inst1.posted].reverse().find((m) => m.type === "study-studio:draft-state");
if (!lastDraftMsg || lastDraftMsg.flagged.q1 !== true || lastDraftMsg.timerRemainingSec !== 875) {
  throw new Error("postDraftState missing flagged/timerRemainingSec: " + JSON.stringify(lastDraftMsg));
}

// Scenario 2: Reload with localStorage restores flagged q1 and timer=875
const inst2 = runInstance({ initialStorage: { "study.testDraft.practice-test-1": savedRaw } });
if (inst2.getById("timer-readout").textContent !== "14:35") {
  throw new Error("Expected restored timer 14:35, got " + inst2.getById("timer-readout").textContent);
}
if (!inst2.getById("q-card-q1").classList.contains("is-flagged")) {
  throw new Error("Expected q1 card restored as flagged");
}
if (inst2.getById("timer-toggle-btn").textContent !== "Resume") {
  throw new Error("Expected Resume label after restoring timer, got " + inst2.getById("timer-toggle-btn").textContent);
}

// Scenario 3: Opaque iframe restores answers + flagged + timerRemainingSec via postMessage AND handles jump-question
const inst3 = runInstance({ opaqueStorage: true });
const draftReq = inst3.posted.find((m) => m.type === "study-studio:draft-request");
if (!draftReq) throw new Error("Expected opaque iframe to send draft-request");
inst3.windowObj.dispatchMessage({
  type: "study-studio:draft-restore",
  slug: "practice-test-1",
  answers: { q2: { choice: "", text: "4" } },
  flagged: { q2: true },
  timerRemainingSec: 600,
});
if (inst3.getById("answer-q2").value !== "4") throw new Error("Expected restored answer '4'");
if (!inst3.getById("q-card-q2").classList.contains("is-flagged")) throw new Error("Expected q2 flagged after postMessage restore");
if (inst3.getById("timer-readout").textContent !== "10:00") throw new Error("Expected restored timer 10:00");
inst3.windowObj.dispatchMessage({ type: "study-studio:jump-question", qid: "q2" });
if (!inst3.getById("q-card-q2")._scrolled) throw new Error("Expected jump-question to scroll to q-card-q2");

// Scenario 4: Legacy flat draft object restores safely without error
const inst4 = runInstance({
  initialStorage: { "study.testDraft.practice-test-1": JSON.stringify({ q2: { choice: "", text: "legacy" } }) },
});
if (inst4.getById("answer-q2").value !== "legacy") throw new Error("Legacy flat draft failed to restore");
console.log("OK");
"""
    node_bin = shutil.which("node")
    assert node_bin is not None, "node binary required for practice-test draft runtime check"
    proc = subprocess.run(
        [node_bin, "-e", node_harness],
        env={**os.environ, "TEST_STATE_JSON": state_json, "TEST_INLINE_SCRIPT": inline_script},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node practice-test draft test failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    assert proc.stdout.strip() == "OK"


def test_study2_and_study3_frontend_helpers_and_print_contract(tmp_path: Path) -> None:
    app_root = Path(__file__).resolve().parents[1]
    static_dir = app_root / "app" / "static"

    # 1. Verify HTML & CSS hooks for STUDY-1, STUDY-2, STUDY-3 and CORE-1 print isolation
    settings = make_settings(tmp_path)
    client = TestClient(create_studio_app(settings, runner=FakeAgentRunner()))
    idx = client.get("/")
    assert idx.status_code == 200
    for marker in (
        'id="tutor-mode-switch"',
        'id="tutor-mode-explain"',
        'id="tutor-mode-coach"',
        'id="hint-ladder"',
        'data-hint-rung="nudge"',
        'data-hint-rung="check"',
        'data-hint-rung="twin"',
        'data-hint-rung="reveal"',
        'id="open-study-sheet-btn"',
        'id="error-log-view"',
        'id="study-sheet-view"',
    ):
        assert marker in idx.text, f"Missing expected marker in index.html: {marker}"

    css_text = (static_dir / "styles.css").read_text(encoding="utf-8")
    assert 'body[data-tb-printing-section="true"]' in css_text
    assert 'body:not([data-tb-printing-section="true"]) .artifact-pane' in css_text
    assert ".cornell-notes-prose.is-covered" in css_text

    sheet_js = (static_dir / "js" / "study_sheet.js").read_text(encoding="utf-8")
    assert "printSection" in sheet_js
    assert "tb-print-sheet" in sheet_js
    assert "tb-print-keep" in sheet_js
    assert "tb-no-print" in sheet_js

    mistakes_js = (static_dir / "js" / "mistakes.js").read_text(encoding="utf-8")
    assert "createQueryEpoch" in mistakes_js
    assert "token.isCurrent()" in mistakes_js
    assert "disableAutofill" in mistakes_js
    assert "printErrorLog" in mistakes_js
    assert "Mistake Notebook" not in mistakes_js
    assert "Mistake Notebook" not in idx.text

    artifacts_js = (static_dir / "js" / "artifacts.js").read_text(encoding="utf-8")
    assert "open_tag_counts" in artifacts_js
    assert "Mistake Notebook" not in artifacts_js
    assert "/practice-tests/" not in artifacts_js

    events_js = (static_dir / "js" / "events.js").read_text(encoding="utf-8")
    assert "flashcards" not in events_js
    assert "syncEffortVisibility" not in events_js
    assert "topicTuneDialog" not in events_js
    assert "pinnedTurnsPopover" not in events_js

    # 2. Run Node runtime checks on extractTurnProvenance + state.js saveTestDraft/loadSavedTestDraft
    state_js_path = (static_dir / "js" / "state.js").resolve()
    sheet_js_path = (static_dir / "js" / "study_sheet.js").resolve()
    node_check = f"""
import fs from "node:fs";

// Test extractTurnProvenance logic directly from study_sheet.js source via pure extraction
const sheetSrc = fs.readFileSync({json.dumps(str(sheet_js_path))}, "utf8");
const stateSrc = fs.readFileSync({json.dumps(str(state_js_path))}, "utf8");

// Execute normalizeSavedTestDraft / saveTestDraft / loadSavedTestDraft in a controlled store
const store = new Map();
globalThis.localStorage = {{
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: (k) => store.delete(k),
}};
const stateExports = (() => {{
  const stripped = stateSrc
    .replace(/^import\\s+.*$/gm, "")
    .replace(/export\\s+const\\s+boot\\s*=.*;/, "const boot = {{}};")
    .replace(/export\\s+/g, "");
  const fn = new Function(stripped + "\\nreturn {{ saveTestDraft, loadSavedTestDraft, normalizeSavedTestDraft, formatStudyLevelLabel, shortFilename, isImageFilename }};");
  return fn();
}})();

stateExports.saveTestDraft("top1", "practice-test-1", {{
  answers: {{ q1: {{ choice: "A", text: "" }} }},
  flagged: {{ q2: true }},
  timerRemainingSec: 512,
}});
const restored = stateExports.loadSavedTestDraft("top1", "practice-test-1");
if (!restored || restored.answers.q1.choice !== "A" || restored.flagged.q2 !== true || restored.timerRemainingSec !== 512) {{
  throw new Error("saveTestDraft/loadSavedTestDraft roundtrip failed: " + JSON.stringify(restored));
}}
// Passing only answers map preserves existing flagged + timerRemainingSec
stateExports.saveTestDraft("top1", "practice-test-1", {{ q1: {{ choice: "B", text: "hi" }} }});
const merged = stateExports.loadSavedTestDraft("top1", "practice-test-1");
if (merged.answers.q1.choice !== "B" || merged.flagged.q2 !== true || merged.timerRemainingSec !== 512) {{
  throw new Error("Plain answers save failed to preserve flagged/timer: " + JSON.stringify(merged));
}}
// Legacy flat localStorage entry loads cleanly
store.set("study.testDraft.top1.practice-test-2", JSON.stringify({{ q1: {{ choice: "C", text: "" }} }}));
const legacy = stateExports.loadSavedTestDraft("top1", "practice-test-2");
if (legacy.answers.q1.choice !== "C" || Object.keys(legacy.flagged).length !== 0 || legacy.timerRemainingSec !== null) {{
  throw new Error("Legacy flat draft normalization failed: " + JSON.stringify(legacy));
}}

// Test extractTurnProvenance
const fnMatch = sheetSrc.match(/export function extractTurnProvenance\\(turn\\) \\{{[\\s\\S]*?\\n\\}}/);
if (!fnMatch) throw new Error("Could not find extractTurnProvenance");
const extractTurnProvenance = new Function(
  "shortFilename",
  "isImageFilename",
  fnMatch[0].replace(/^export\\s+/, "") + "\\nreturn extractTurnProvenance;",
)(stateExports.shortFilename, stateExports.isImageFilename);

const prov1 = extractTurnProvenance({{
  steps: [
    {{ tool: "read_file", detail: "uploads/hw_q7.jpg", state: "DONE", has_error: false }},
    {{ tool: "run_command", detail: "python3 -c 'print(2+2)'", state: "DONE", has_error: false }},
  ],
}});
if (!prov1.pythonVerified || prov1.filesReadCount !== 1 || prov1.filesReadLabel !== "Read 1 photo") {{
  throw new Error("Unexpected prov1: " + JSON.stringify(prov1));
}}

const prov2 = extractTurnProvenance({{
  steps: [
    {{ tool: "run_command", detail: "python3 bad.py", state: "DONE", has_error: true }},
    {{ tool: "read_file", detail: "uploads/notes.pdf", state: "DONE", has_error: false }},
    {{ tool: "read_file", detail: "uploads/hw.jpg", state: "DONE", has_error: false }},
  ],
}});
if (prov2.pythonVerified || prov2.filesReadCount !== 2 || prov2.filesReadLabel !== "Read 2 files") {{
  throw new Error("Unexpected prov2: " + JSON.stringify(prov2));
}}
console.log("OK");
"""
    node_bin = shutil.which("node")
    assert node_bin is not None, "node binary required for frontend helper runtime check"
    proc = subprocess.run(
        [node_bin, "--input-type=module", "-e", node_check],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node helper test failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    assert proc.stdout.strip() == "OK"


def test_study2_untagged_open_tag_counts_fallback_and_clear(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    client = TestClient(create_studio_app(settings, runner=FakeAgentRunner()))
    db = Database(settings.db_path)
    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    cookies = auth_cookie(settings, son)

    topic_id = client.post(
        "/api/topics",
        json={"title": "Linear Algebra"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    ).json()["topic"]["id"]
    topic_dir = settings.users_dir / son["id"] / "topics" / topic_id

    # Seed an untagged graded test with focus_areas=["Eigenvalues"]
    test_dir = topic_dir / "artifacts" / "practice-test-1"
    test_dir.mkdir(parents=True, exist_ok=True)
    (test_dir / "test.json").write_text(
        json.dumps({
            "title": "Practice Test 1: Matrices",
            "questions": [
                {"id": "q1", "type": "short_answer", "points": 10, "prompt": "Find det(A)"},
            ],
        }),
        encoding="utf-8",
    )
    finalize_generated_test(topic_dir, "practice-test-1", 1)
    (test_dir / "results.json").write_text(
        json.dumps({
            "summary": "Review eigenvalues.",
            "focus_areas": ["Eigenvalues"],
            "questions": [
                {"id": "q1", "earned_points": 0, "max_points": 10, "status": "incorrect", "feedback": "Check trace"},
            ],
        }),
        encoding="utf-8",
    )
    finalize_graded_test(topic_dir, "practice-test-1")

    # While q1 is open, open_tag_counts falls back to focus_areas
    before = client.get(f"/api/topics/{topic_id}/mistakes", cookies=cookies).json()
    assert before["summary"]["open_tag_counts"] == {"Eigenvalues": 1}

    # Once q1 is cleared, open_tag_counts clears to {}
    cleared = client.patch(
        f"/api/topics/{topic_id}/mistakes/practice-test-1/q1",
        json={"status": "cleared"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    ).json()
    assert cleared["summary"]["open_count"] == 0
    assert cleared["summary"]["open_tag_counts"] == {}


def test_study3_workspace_state_snapshot_on_turns_and_test_generation(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    runner = FakeAgentRunner()
    client = TestClient(create_studio_app(settings, runner=runner))
    db = Database(settings.db_path)
    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    cookies = auth_cookie(settings, son)

    topic_id = client.post(
        "/api/topics",
        json={"title": "AP Calc BC", "level": "high_school"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    ).json()["topic"]["id"]
    topic_dir = settings.users_dir / son["id"] / "topics" / topic_id

    # Create and pin Turn 1
    assert (
        client.post(
            f"/api/topics/{topic_id}/turns",
            json={"prompt": "Derive integration by parts formula"},
            cookies=cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )
    t1_id = client.get(f"/api/topics/{topic_id}", cookies=cookies).json()["turns"][0]["id"]
    assert (
        client.patch(
            f"/api/topics/{topic_id}/turns/{t1_id}",
            json={"is_pinned": True},
            cookies=cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )

    # Seed graded test with 2 misses: mark q1 open with rule, q2 cleared
    _seed_graded_test(
        topic_dir,
        "practice-test-1",
        1,
        title="Practice Test 1: Integration",
        questions=[
            {"id": "q1", "type": "free_response", "points": 15, "topic_tag": "Parts", "prompt": "Integrate x e^x"},
            {"id": "q2", "type": "short_answer", "points": 10, "topic_tag": "U-Sub", "prompt": "Integrate 2x cos(x^2)"},
        ],
        results_questions=[
            {"id": "q1", "earned_points": 5, "max_points": 15, "status": "partial", "feedback": "Sign error"},
            {"id": "q2", "earned_points": 0, "max_points": 10, "status": "incorrect", "feedback": "Forgot du"},
        ],
    )
    assert (
        client.patch(
            f"/api/topics/{topic_id}/mistakes/practice-test-1/q1",
            json={"cause": "slip", "prevention_note": "Double-check minus sign in uv - integral v du."},
            cookies=cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"/api/topics/{topic_id}/mistakes/practice-test-1/q2",
            json={"status": "cleared"},
            cookies=cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )

    # Run a tutor turn -> writes _study_state.json and updates AGENTS.md with open mistake + pinned turn
    assert (
        client.post(
            f"/api/topics/{topic_id}/turns",
            json={"prompt": "Review my Error Log rules"},
            cookies=cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )
    state_file = topic_dir / "_study_state.json"
    assert state_file.is_file()
    snapshot = json.loads(state_file.read_text(encoding="utf-8"))
    assert snapshot["summary"]["open_count"] == 1
    assert snapshot["summary"]["cleared_count"] == 1
    assert snapshot["open_mistakes"][0]["question_id"] == "q1"
    assert snapshot["open_mistakes"][0]["cause"] == "slip"
    assert "Double-check minus sign" in snapshot["open_mistakes"][0]["prevention_note"]
    assert len(snapshot["pinned_turns"]) == 1
    assert snapshot["pinned_turns"][0]["turn_id"] == t1_id
    assert "Derive integration by parts formula" in snapshot["pinned_turns"][0]["title"]

    agents_text = (topic_dir / "AGENTS.md").read_text(encoding="utf-8")
    assert "## Current Study State" in agents_text
    assert "Double-check minus sign in uv - integral v du." in agents_text
    assert "Derive integration by parts formula" in agents_text
    assert "Cleared Error Log items: 1" in agents_text

    # Practice test generation honors open vs. cleared mistakes & pinned material
    assert (
        client.post(
            f"/api/topics/{topic_id}/tests/generate",
            json={"question_count": 4, "difficulty": "exam"},
            cookies=cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )
    gen_prompt = runner.calls[-1]["prompt"]
    assert "_study_state.json" in gen_prompt
    assert "practice-test-1/q1" in gen_prompt
    assert "Double-check minus sign" in gen_prompt
    assert "Derive integration by parts formula" in gen_prompt
    assert "already CLEARED" in gen_prompt

    # Clearing q1 too switches generation guidance to fresh synthesis instead of re-drilling
    assert (
        client.patch(
            f"/api/topics/{topic_id}/mistakes/practice-test-1/q1",
            json={"status": "cleared"},
            cookies=cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/topics/{topic_id}/tests/generate",
            json={"question_count": 4, "difficulty": "exam"},
            cookies=cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )
    gen_prompt_cleared = runner.calls[-1]["prompt"]
    assert "all 2 prior mistake(s) are CLEARED" in gen_prompt_cleared
    assert "practice-test-1/q1" not in gen_prompt_cleared


def test_wave4_card_actions_overflow_menu_and_hairline_cohesion(tmp_path: Path) -> None:
    """Verify Wave 4 .tb-card-actions, shared overflow menu migration, and flat hairline cohesion."""
    app_root = Path(__file__).resolve().parents[1]
    static_dir = app_root / "app" / "static"

    settings = make_settings(tmp_path)
    client = TestClient(create_studio_app(settings, runner=FakeAgentRunner()))
    idx = client.get("/")
    assert idx.status_code == 200
    html = idx.text

    # Test-asserted popovers & Cornell Study Sheet remain intact; hand-rolled action menus removed
    for keep_id in (
        'id="new-artifact-popover"',
        'id="practice-print-popover"',
        'id="selection-ask-popover"',
        'id="study-sheet-view"',
        'id="topic-actions-btn"',
        'id="artifact-more-btn"',
    ):
        assert keep_id in html
    for removed_id in ('id="topic-actions-menu"', 'id="artifact-more-popover"', "study-menu-item"):
        assert removed_id not in html

    mistakes_js = (static_dir / "js" / "mistakes.js").read_text(encoding="utf-8")
    uploads_js = (static_dir / "js" / "uploads.js").read_text(encoding="utf-8")
    events_js = (static_dir / "js" / "events.js").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")

    # 1. Error Log mistake cards use createCardActions + closeActionMenu with JSDoc types
    assert "createCardActions(" in mistakes_js
    assert "closeActionMenu()" in mistakes_js
    assert 'import("toolbox-ui").CardPrimaryAction[]' in mistakes_js
    assert 'import("toolbox-ui").ActionMenuItem[]' in mistakes_js
    assert "mistake-card-body" in mistakes_js
    assert "mistake-card-actions" not in mistakes_js

    # 2. Sidebar upload rows use createOverflowButton + closeActionMenu
    assert "createOverflowButton(" in uploads_js
    assert "closeActionMenu()" in uploads_js
    assert 'import("toolbox-ui").ActionMenuItem[]' in uploads_js

    # 3. Topic actions & mobile study tool actions use shared openActionMenu
    assert "openActionMenu(" in events_js
    assert 'import("toolbox-ui").ActionMenuItem[]' in events_js

    # 4. Single-source --tb-card-pad-* tokens, zero 3px card fingernails, flattened mobile Overview
    assert "--tb-card-pad-t:" in css
    assert "--tb-card-pad-x:" in css
    assert "--tb-card-pad-b:" in css
    assert "--tb-card-radius:" in css
    assert "corner-shape: squircle;" in css
    assert ".mistake-card-body {" in css
    assert ".mistake-card-actions" not in css
    assert ".topic-actions-popover" not in css
    assert ".artifact-more-popover" not in css
    assert ".study-menu-item" not in css
    assert "border-inline-start: 3px" not in css
    assert ".topic-card {" in css
    assert ".overview-grid {" in css

    # 5. Runtime check in Node: 4-action split (Memory ON) vs 3-action zero-overflow (Memory OFF)
    node_script = f"""
import assert from "node:assert/strict";
import fs from "node:fs";

const src = fs.readFileSync({json.dumps(str((static_dir / "js" / "mistakes.js").resolve()))}, "utf8");
const cardActionCalls = [];

const createdTags = [];
const autofillTargets = [];
function makeEl(tag) {{
  createdTags.push(tag.toLowerCase());
  const el = {{
    tagName: tag.toUpperCase(),
    className: "",
    textContent: "",
    value: "",
    htmlFor: "",
    id: "",
    type: "",
    rows: 0,
    maxLength: 0,
    placeholder: "",
    disabled: false,
    dataset: {{}},
    style: {{ setProperty() {{}} }},
    attrs: {{}},
    children: [],
    childNodes: [],
    setAttribute(k, v) {{ this.attrs[k] = String(v); }},
    getAttribute(k) {{ return this.attrs[k] ?? null; }},
    addEventListener() {{}},
    append(...nodes) {{
      for (const n of nodes) {{
        this.children.push(n);
        this.childNodes.push(n);
      }}
    }},
    replaceChildren(...nodes) {{
      this.children.length = 0;
      this.childNodes.length = 0;
      this.append(...nodes);
    }},
  }};
  return el;
}}

const state = {{
  activeTopicId: "top1",
  activeTopic: {{ id: "top1", title: "AP Calc BC" }},
  artifacts: [],
  mistakes: [],
  mistakesSummary: {{ graded_test_count: 1 }},
  memoryEnabled: true,
  memoryMistakeRefs: new Set(),
}};
const els = {{ errorLogView: makeEl("div") }};

const stripped = src
  .replace(/^import[\\s\\S]*?from\\s+"[^"]+";\\s*$/gm, "")
  .replace(/export\\s+/g, "");

const renderErrorLogView = new Function(
  "ariaNotify",
  "closeActionMenu",
  "createCardActions",
  "createQueryEpoch",
  "disableAutofill",
  "fetchMemoryRefs",
  "openRememberDialog",
  "printSection",
  "showToast",
  "tbIcon",
  "api",
  "memoryApiFetch",
  "els",
  "setMobileView",
  "renderStudyMarkdown",
  "ERROR_LOG_PATH",
  "state",
  "document",
  "window",
  stripped + "\\nreturn renderErrorLogView;",
)(
  () => {{}},
  () => {{}},
  (opts) => {{
    cardActionCalls.push(opts);
    const bar = makeEl("div");
    bar.className = "tb-card-actions" + (opts.className ? " " + opts.className : "");
    return bar;
  }},
  () => ({{ next: () => ({{ isCurrent: () => true }}) }}),
  (el) => {{ autofillTargets.push(el); }},
  async () => ({{ configured: false, cards: [] }}),
  async () => {{}},
  () => true,
  () => {{}},
  (name) => makeEl("tb-icon-" + name),
  async () => ({{}}),
  async () => ({{}}),
  els,
  () => {{}},
  () => {{}},
  "__error-log__",
  state,
  {{ createElement: makeEl, createTextNode: (t) => ({{ textContent: String(t) }}) }},
  {{ location: {{ origin: "https://study.example.com" }}, setTimeout, clearTimeout }},
);

const sampleMistake = {{
  test_slug: "practice-test-1",
  test_number: 1,
  question_id: "q2",
  question_number: 2,
  topic_tag: "Chain Rule",
  prompt: "Differentiate sin(x^2)",
  result_status: "incorrect",
  earned_points: 0,
  max_points: 10,
  submitted: {{ text: "cos(x^2)", photos: [] }},
  feedback: "Missing 2x",
  solution: "2x cos(x^2)",
  cause: "slip",
  prevention_note: "Apply inner derivative.",
  status: "open",
  cleared_by_slug: "",
}};

// Case 1: Memory ON + linked test -> 4 total actions: 2 primary [Ask Tutor, Mark Cleared] + 2 overflow [Remember, Open Test #1]
state.memoryEnabled = true;
state.mistakes = [{{ ...sampleMistake }}];
renderErrorLogView();
assert.equal(cardActionCalls.length, 1);
assert.deepEqual(cardActionCalls[0].primary.map((a) => a.label), ["Ask Tutor", "Mark Cleared"]);
assert.equal(cardActionCalls[0].primary[0].variant, "ai");
assert.equal(cardActionCalls[0].primary[0].icon, "robot");
assert.equal(cardActionCalls[0].primary[1].icon, "check");
assert.deepEqual(cardActionCalls[0].overflow.map((a) => a.label), ["Remember", "Open Test #1"]);
assert.deepEqual(cardActionCalls[0].overflow.map((a) => a.icon), ["memory", "arrow-right"]);
assert.equal(cardActionCalls[0].className, "tb-no-print");

// Case 2: Memory OFF + linked test -> 3 total actions directly in primary, ZERO overflow
cardActionCalls.length = 0;
state.memoryEnabled = false;
state.mistakes = [{{ ...sampleMistake }}];
renderErrorLogView();
assert.equal(cardActionCalls.length, 1);
assert.deepEqual(cardActionCalls[0].primary.map((a) => a.label), ["Ask Tutor", "Mark Cleared", "Test #1"]);
assert.equal(cardActionCalls[0].overflow.length, 0);

// Case 3: Memory ON + no linked test -> 3 total actions directly in primary, ZERO overflow
cardActionCalls.length = 0;
state.memoryEnabled = true;
state.mistakes = [{{ ...sampleMistake, test_slug: "" }}];
renderErrorLogView();
assert.equal(cardActionCalls.length, 1);
assert.deepEqual(cardActionCalls[0].primary.map((a) => a.label), ["Ask Tutor", "Mark Cleared", "Remember"]);
assert.equal(cardActionCalls[0].overflow.length, 0);

// Finding #24: Next-time rule renders a wrapping <textarea> with disableAutofill applied
assert.ok(createdTags.includes("textarea"), "Expected wrapping <textarea> for Error Log Next-time rule");
assert.ok(
  autofillTargets.some((el) => el.tagName === "TEXTAREA" && el.className === "mistake-prevention-input" && el.rows === 2),
  "Expected disableAutofill on Next-time rule <textarea rows=2>",
);

console.log("OK");
"""
    node_bin = shutil.which("node")
    assert node_bin is not None
    proc = subprocess.run(
        [node_bin, "--input-type=module", "-e", node_script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Wave 4 mistakes runtime check failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    assert proc.stdout.strip() == "OK"

