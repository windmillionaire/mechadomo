"""Tests for Wave 2 Study Studio polish items:
- POLISH-STUDY-1: Printable Blank Paper-Exam Worksheet + Separate Answer Key
- POLISH-STUDY-2: Sidebar Topic Metadata & Level/Course Filter Chips
- POLISH-STUDY-3: Per-topic AGENTS.md <!-- toolbox:user-notes --> editor & security
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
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
from app.prompts import (
    MAX_TOPIC_USER_NOTES_CHARS,
    read_topic_user_notes,
    write_topic_user_notes,
)
from toolbox_core.overrides import DEFAULT_USER_NOTES_MARKER


def _sample_test_payload() -> dict:
    return {
        "title": "Practice Test 1: Derivatives & Chain Rule",
        "instructions": "Show all steps clearly.",
        "estimated_minutes": 20,
        "total_points": 35,
        "questions": [
            {
                "id": "q1",
                "type": "multiple_choice",
                "points": 10,
                "topic_tag": "Power Rule",
                "prompt": "Find $\\frac{d}{dx}(x^4)$.",
                "choices": [
                    {"id": "A", "text": "$4x^3$"},
                    {"id": "B", "text": "$x^3$"},
                ],
                "answer_key": "A",
                "rubric": "SECRET_RUBRIC_POWER_RULE: bring down exponent 4.",
            },
            {
                "id": "q2",
                "type": "short_answer",
                "points": 10,
                "topic_tag": "Product Rule",
                "prompt": "Differentiate $x e^x$.",
                "choices": [],
                "answer_key": "SECRET_KEY_PRODUCT: $(x+1)e^x$",
                "rubric": "Apply $(fg)' = f'g + fg'$.",
            },
            {
                "id": "q3",
                "type": "free_response",
                "points": 15,
                "topic_tag": "Chain Rule",
                "prompt": "Differentiate $\\ln(\\sin(x^2))$ and state its domain.",
                "choices": [],
                "answer_key": "$2x\\cot(x^2)$",
                "rubric": "Outer $\\ln$, middle $\\sin$, inner $x^2$.",
            },
        ],
    }


def _sample_results_payload() -> dict:
    return {
        "earned_points": 20,
        "total_points": 35,
        "percent": 57,
        "summary": "Review chain rule setup.",
        "strengths": ["Power Rule"],
        "focus_areas": ["Chain Rule"],
        "questions": [
            {
                "id": "q1",
                "earned_points": 10,
                "max_points": 10,
                "status": "correct",
                "feedback": "Correct.",
                "solution": "Power rule gives $4x^3$.",
            },
            {
                "id": "q2",
                "earned_points": 10,
                "max_points": 10,
                "status": "correct",
                "feedback": "Clean.",
                "solution": "$(x+1)e^x$.",
            },
            {
                "id": "q3",
                "earned_points": 0,
                "max_points": 15,
                "status": "incorrect",
                "feedback": "Forgot inner derivative $2x$.",
                "solution": "$\\frac{2x\\cos(x^2)}{\\sin(x^2)} = 2x\\cot(x^2)$.",
            },
        ],
    }


def test_polish_study1_answer_key_endpoint_isolation_and_ready_html_key_hiding(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    studio_client = TestClient(create_studio_app(settings, runner=FakeAgentRunner()))
    artifact_client = TestClient(create_artifact_app(settings))
    db = Database(settings.db_path)

    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    daughter = db.upsert_user(email="daughter@example.com", name="Daughter", role="member")
    son_cookies = auth_cookie(settings, son)
    daughter_cookies = auth_cookie(settings, daughter)

    topic_id = studio_client.post(
        "/api/topics",
        json={"title": "AP Calc AB"},
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    ).json()["topic"]["id"]
    topic_dir = settings.users_dir / son["id"] / "topics" / topic_id

    test_dir = topic_dir / "artifacts" / "practice-test-1"
    test_dir.mkdir(parents=True, exist_ok=True)
    (test_dir / "test.json").write_text(json.dumps(_sample_test_payload()), encoding="utf-8")
    assert finalize_generated_test(topic_dir, "practice-test-1", 1) is not None

    # Ready HTML served on artifact origin still strips answer keys & rubrics
    detail = studio_client.get(f"/api/topics/{topic_id}", cookies=son_cookies).json()
    ready_html = artifact_client.get(
        f"/p/{detail['artifact_token']}/artifacts/practice-test-1/index.html"
    )
    assert ready_html.status_code == 200
    assert "SECRET_RUBRIC_POWER_RULE" not in ready_html.text
    assert "SECRET_KEY_PRODUCT" not in ready_html.text
    assert "tb-print-sheet" in ready_html.text
    assert "worksheet-header-fields" in ready_html.text
    assert "mc-print-bubble" in ready_html.text
    assert "worksheet-work-area" in ready_html.text
    assert "break-before: page;" in ready_html.text
    assert 'body[data-test-status="ready"]:not([data-print-mode="graded"]) .q-card[hidden]' in ready_html.text
    assert 'body[data-print-mode="worksheet"] .choice-option:not(.readonly):has(input:checked)' in ready_html.text
    assert "border-color: #d4d4d4 !important;" in ready_html.text
    assert "background: #ffffff !important;" in ready_html.text
    assert "border-radius: 999px;" not in ready_html.text

    # Auth, ownership, and slug safety on /answer-key
    assert studio_client.get(f"/api/topics/{topic_id}/tests/practice-test-1/answer-key").status_code == 401
    assert (
        studio_client.get(
            f"/api/topics/{topic_id}/tests/practice-test-1/answer-key",
            cookies=daughter_cookies,
        ).status_code
        == 404
    )
    assert (
        studio_client.get(
            f"/api/topics/{topic_id}/tests/not-a-test/answer-key",
            cookies=son_cookies,
        ).status_code
        == 400
    )
    assert (
        studio_client.get(
            f"/api/topics/{topic_id}/tests/practice-test-99/answer-key",
            cookies=son_cookies,
        ).status_code
        == 404
    )

    # Owner gets structured detachable answer key for ready test
    key_res = studio_client.get(
        f"/api/topics/{topic_id}/tests/practice-test-1/answer-key",
        cookies=son_cookies,
    )
    assert key_res.status_code == 200
    assert key_res.headers.get("cache-control") == "no-store"
    key_data = key_res.json()
    assert key_data["slug"] == "practice-test-1"
    assert key_data["total_points"] == 35
    assert len(key_data["questions"]) == 3
    assert key_data["questions"][0]["answer_key"] == "A"
    assert key_data["questions"][0]["answer_choice_text"] == "$4x^3$"
    assert "SECRET_RUBRIC_POWER_RULE" in key_data["questions"][0]["solution"]
    assert "SECRET_KEY_PRODUCT" in key_data["questions"][1]["answer_key"]

    # After grading, /answer-key prefers graded worked solutions when present
    (test_dir / "results.json").write_text(json.dumps(_sample_results_payload()), encoding="utf-8")
    assert finalize_graded_test(topic_dir, "practice-test-1") is not None
    graded_key = studio_client.get(
        f"/api/topics/{topic_id}/tests/practice-test-1/answer-key",
        cookies=son_cookies,
    ).json()
    assert graded_key["questions"][2]["solution"] == "$\\frac{2x\\cos(x^2)}{\\sin(x^2)} = 2x\\cot(x^2)$."


def test_polish_study1_practice_test_print_modes_and_answer_key_cleanup_runtime() -> None:
    """Execute embedded practice test print logic in Node for ready + graded modes."""
    test_data = _sample_test_payload()
    ready_html = render_practice_test_html(
        slug="practice-test-1",
        test_number=1,
        status="ready",
        test_data=test_data,
    )
    graded_html = render_practice_test_html(
        slug="practice-test-1",
        test_number=1,
        status="graded",
        test_data=test_data,
        submission={"answers": {"q1": {"choice": "A", "text": "", "photos": []}}},
        results=_sample_results_payload(),
    )

    def _extract_parts(html: str) -> tuple[str, str]:
        state_m = re.search(r'<script id="practice-test-state" type="application/json">(.*?)</script>', html, re.S)
        scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
        assert state_m is not None and scripts
        return state_m.group(1), scripts[-1]

    ready_state, ready_script = _extract_parts(ready_html)
    graded_state, graded_script = _extract_parts(graded_html)

    node_harness = r"""
const vm = require("node:vm");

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
    append(...nodes) {
      for (const n of nodes) {
        if (n && typeof n === "object") { n.parentNode = el; children.push(n); }
      }
    },
    remove() {
      if (!el.parentNode) return;
      const idx = el.parentNode.children.indexOf(el);
      if (idx >= 0) el.parentNode.children.splice(idx, 1);
      el.parentNode = null;
    },
    replaceChildren(...nodes) { children.length = 0; el.append(...nodes); },
    querySelectorAll(sel) {
      const out = [];
      for (const c of children) {
        if (sel.startsWith(".") && c.classList?.contains(sel.slice(1))) out.push(c);
        if (c.querySelectorAll) out.push(...c.querySelectorAll(sel));
      }
      return out;
    },
    showModal() {},
    close() {},
    focus() {},
  };
  el.classList = makeClassList(el);
  return el;
}

function runTest(stateJson, scriptSrc) {
  const winListeners = new Map();
  const byId = new Map();
  const printSnapshots = [];

  function findById(node, targetId) {
    if (!node || typeof node !== "object") return null;
    if (node.id === targetId) return node;
    for (const c of node.children || []) {
      const found = findById(c, targetId);
      if (found) return found;
    }
    return null;
  }

  const body = makeEl("body");
  const root = makeEl("main", "root");
  body.append(root);
  const stateEl = makeEl("script", "practice-test-state");
  stateEl.textContent = stateJson;
  const confirmDlg = makeEl("dialog", "confirm-submit-dialog");
  const confirmMsg = makeEl("p", "confirm-submit-msg");
  const lightbox = makeEl("dialog", "photo-lightbox");
  const lbTitle = makeEl("h1", "photo-lightbox-title");
  const lbImg = makeEl("img", "photo-lightbox-img");
  for (const el of [root, stateEl, confirmDlg, confirmMsg, lightbox, lbTitle, lbImg]) byId.set(el.id, el);

  const document = {
    body,
    readyState: "complete",
    createElement(tag) { return makeEl(tag); },
    createTextNode(t) { return { textContent: String(t) }; },
    getElementById(id) { return findById(body, id) || byId.get(id) || null; },
    addEventListener() {},
  };

  const windowObj = {
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    parent: { postMessage() {} },
    self: {},
    top: {},
    matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
    setInterval: () => 1,
    clearInterval() {},
    setTimeout: () => 1,
    clearTimeout() {},
    addEventListener(ev, fn) {
      if (!winListeners.has(ev)) winListeners.set(ev, []);
      winListeners.get(ev).push(fn);
    },
    removeEventListener(ev, fn) {
      const list = winListeners.get(ev) || [];
      winListeners.set(ev, list.filter((x) => x !== fn));
    },
    print() {
      const keySheet = document.getElementById("answer-key-sheet");
      printSnapshots.push({
        printMode: body.dataset.printMode || "",
        testStatus: body.dataset.testStatus || "",
        hasAnswerKeySheet: Boolean(keySheet),
        keyItemsCount: keySheet ? keySheet.querySelectorAll(".answer-key-item").length : 0,
      });
    },
    dispatch(ev, payload = {}) {
      for (const fn of [...(winListeners.get(ev) || [])]) fn(payload);
    },
  };

  vm.runInNewContext(scriptSrc, {
    window: windowObj,
    document,
    HTMLDialogElement: { prototype: { closedBy: "any" } },
    CSS: { supports: () => false },
    URL: { createObjectURL: () => "blob:1", revokeObjectURL() {} },
    console,
  });

  return { body, root, document, windowObj, printSnapshots };
}

// 1. Ready test prints blank worksheet cleanly and transiently mounts+scrubs answer key
const readyInst = runTest(process.env.READY_STATE, process.env.READY_SCRIPT);
if (readyInst.body.dataset.testStatus !== "ready") throw new Error("Expected ready testStatus");
if (readyInst.root.querySelectorAll(".worksheet-header-fields").length !== 1) throw new Error("Missing worksheet header fields");
if (readyInst.root.querySelectorAll(".mc-print-bubble").length !== 2) throw new Error("Expected 2 MC print bubbles");
if (readyInst.root.querySelectorAll(".worksheet-work-area").length !== 2) throw new Error("Expected 2 worksheet work areas");
if (readyInst.document.getElementById("answer-key-sheet") !== null) throw new Error("Ready test must not mount answer key before print");

readyInst.windowObj.dispatch("message", { data: { type: "study-studio:print", mode: "worksheet" } });
if (readyInst.printSnapshots[0].printMode !== "worksheet" || readyInst.printSnapshots[0].hasAnswerKeySheet) {
  throw new Error("Unexpected ready worksheet snapshot: " + JSON.stringify(readyInst.printSnapshots[0]));
}
readyInst.windowObj.dispatch("afterprint");
if (readyInst.body.dataset.printMode !== undefined) throw new Error("Expected printMode cleared after afterprint");

readyInst.windowObj.dispatch("message", {
  data: {
    type: "study-studio:print",
    mode: "worksheet-key",
    answerKey: {
      title: "Practice Test 1",
      total_points: 35,
      questions: [
        { id: "q1", number: 1, type: "multiple_choice", points: 10, topic_tag: "Power Rule", answer_key: "A", answer_choice_text: "4x^3", solution: "Power rule." },
        { id: "q2", number: 2, type: "short_answer", points: 10, topic_tag: "Product Rule", answer_key: "(x+1)e^x", solution: "Product rule." },
      ],
    },
  },
});
if (readyInst.printSnapshots[1].printMode !== "worksheet-key" || !readyInst.printSnapshots[1].hasAnswerKeySheet || readyInst.printSnapshots[1].keyItemsCount !== 2) {
  throw new Error("Unexpected ready worksheet-key snapshot: " + JSON.stringify(readyInst.printSnapshots[1]));
}
readyInst.windowObj.dispatch("afterprint");
if (readyInst.document.getElementById("answer-key-sheet") !== null) {
  throw new Error("Answer key sheet must be scrubbed from ready DOM after printing");
}

// 2. Graded test supports worksheet-key directly from embedded state AND graded report mode
const gradedInst = runTest(process.env.GRADED_STATE, process.env.GRADED_SCRIPT);
if (gradedInst.body.dataset.testStatus !== "graded") throw new Error("Expected graded testStatus");
if (gradedInst.root.querySelectorAll(".worksheet-pts-badge").length !== 3) throw new Error("Expected 3 worksheet point badges on graded test");
gradedInst.windowObj.dispatch("message", { data: { type: "study-studio:print", mode: "worksheet-key" } });
if (gradedInst.printSnapshots[0].printMode !== "worksheet-key" || gradedInst.printSnapshots[0].keyItemsCount !== 3) {
  throw new Error("Unexpected graded worksheet-key snapshot: " + JSON.stringify(gradedInst.printSnapshots[0]));
}
gradedInst.windowObj.dispatch("afterprint");
gradedInst.windowObj.dispatch("message", { data: { type: "study-studio:print", mode: "graded" } });
if (gradedInst.printSnapshots[1].printMode !== "graded" || gradedInst.printSnapshots[1].hasAnswerKeySheet) {
  throw new Error("Unexpected graded report snapshot: " + JSON.stringify(gradedInst.printSnapshots[1]));
}
console.log("OK");
"""
    node_bin = shutil.which("node")
    assert node_bin is not None, "node binary required for practice-test print runtime test"
    proc = subprocess.run(
        [node_bin, "-e", node_harness],
        env={
            **os.environ,
            "READY_STATE": ready_state,
            "READY_SCRIPT": ready_script,
            "GRADED_STATE": graded_state,
            "GRADED_SCRIPT": graded_script,
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node print runtime test failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    assert proc.stdout.strip() == "OK"


def test_polish_study2_sidebar_metadata_and_level_course_filter_chips(tmp_path: Path) -> None:
    app_root = Path(__file__).resolve().parents[1]
    static_dir = app_root / "app" / "static"

    settings = make_settings(tmp_path)
    client = TestClient(create_studio_app(settings, runner=FakeAgentRunner()))
    db = Database(settings.db_path)
    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    cookies = auth_cookie(settings, son)

    # Verify backend list_topics exposes level, turn_count, upload_count
    t1 = client.post(
        "/api/topics",
        json={"title": "AP Calc BC: Taylor Series", "level": "high_school"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    ).json()["topic"]
    client.post(
        f"/api/topics/{t1['id']}/turns",
        json={"prompt": "Explain ratio test"},
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    client.post(
        f"/api/topics/{t1['id']}/uploads",
        files=[("files", ("notes.txt", b"series notes", "text/plain"))],
        cookies=cookies,
        headers=CSRF_HEADERS,
    )
    topics_list = client.get("/api/topics", cookies=cookies).json()["topics"]
    assert topics_list[0]["level"] == "high_school"
    assert topics_list[0]["turn_count"] == 1
    assert topics_list[0]["upload_count"] == 1

    # Verify HTML & CSS hooks
    idx = client.get("/")
    assert idx.status_code == 200
    assert 'id="topic-level-filters"' in idx.text
    assert 'id="practice-print-popover"' in idx.text
    assert 'data-print-test-mode="worksheet"' in idx.text
    assert 'data-print-test-mode="worksheet-key"' in idx.text
    assert 'id="topic-notes-disclosure"' in idx.text
    assert 'id="topic-notes-form"' in idx.text
    assert 'id="topic-notes-input"' in idx.text

    css_text = (static_dir / "styles.css").read_text(encoding="utf-8")
    for cls in (".topic-level-filters", ".topic-level-tag", ".topic-counts", ".topic-notes-disclosure"):
        assert cls in css_text

    # Run Node runtime checks over state.js + topics.js pure facet/filter/metadata helpers
    state_js_path = (static_dir / "js" / "state.js").resolve()
    topics_js_path = (static_dir / "js" / "topics.js").resolve()
    node_check = f"""
import fs from "node:fs";

const stateSrc = fs.readFileSync({json.dumps(str(state_js_path))}, "utf8");
const topicsSrc = fs.readFileSync({json.dumps(str(topics_js_path))}, "utf8");

const stateExports = (() => {{
  const stripped = stateSrc
    .replace(/^import\\s+.*$/gm, "")
    .replace(/export\\s+const\\s+boot\\s*=.*;/, "const boot = {{}};")
    .replace(/export\\s+/g, "");
  return new Function(stripped + "\\nreturn {{ STUDY_LEVEL_ORDER, normalizeStudyLevelKey, formatShortStudyLevelLabel }};")();
}})();

const helperStart = topicsSrc.indexOf("const GENERIC_COURSE_PREFIXES");
const helperEnd = topicsSrc.indexOf("export function bumpSelectTopicSeq");
if (helperStart < 0 || helperEnd < 0) throw new Error("Failed to locate topics.js filter helpers");
const helperBody = topicsSrc.slice(helperStart, helperEnd).replace(/export\\s+/g, "");
const topicHelpers = new Function(
  "STUDY_LEVEL_ORDER",
  "normalizeStudyLevelKey",
  "formatShortStudyLevelLabel",
  helperBody + "\\nreturn {{ extractTopicCoursePrefix, extractTopicFilterFacets, filterTopicsList, formatTopicCountsLabel }};",
)(
  stateExports.STUDY_LEVEL_ORDER,
  stateExports.normalizeStudyLevelKey,
  stateExports.formatShortStudyLevelLabel,
);

const sampleTopics = [
  {{ id: "1", title: "AP Calc BC: Taylor Series", level: "high_school", description: "Convergence", turn_count: 4, upload_count: 2 }},
  {{ id: "2", title: "AP Calc BC: Polar Area", level: "high_school", description: "", turn_count: 1, upload_count: 0 }},
  {{ id: "3", title: "Chem 101 — Acid Base", level: "college", description: "Buffers", turn_count: 0, upload_count: 1 }},
  {{ id: "4", title: "Chem 101 — Kinetics", level: "college", description: "Rate laws", turn_count: 2, upload_count: 0 }},
  {{ id: "5", title: "Exam: Midterm Review", level: "college", description: "", turn_count: 0, upload_count: 0 }},
  {{ id: "6", title: "Exam: Final Review", level: "college", description: "", turn_count: 0, upload_count: 0 }},
];

const facets = topicHelpers.extractTopicFilterFacets(sampleTopics);
if (facets.levels.map((l) => l.id).join(",") !== "high_school,college") {{
  throw new Error("Unexpected level facets: " + JSON.stringify(facets.levels));
}}
if (facets.courses.map((c) => c.label).sort().join(",") !== "AP Calc BC,Chem 101") {{
  throw new Error("Expected recurring non-generic courses AP Calc BC + Chem 101, got: " + JSON.stringify(facets.courses));
}}

// Single-level workspace suppresses redundant single level chip
const singleLvlFacets = topicHelpers.extractTopicFilterFacets(sampleTopics.slice(2));
if (singleLvlFacets.levels.length !== 0) {{
  throw new Error("Expected no level chips when only 1 level exists");
}}

const byLevel = topicHelpers.filterTopicsList(sampleTopics, {{ level: "high_school" }});
if (byLevel.map((t) => t.id).join(",") !== "1,2") throw new Error("Level filter mismatch");

const byCourse = topicHelpers.filterTopicsList(sampleTopics, {{ course: "chem 101" }});
if (byCourse.map((t) => t.id).join(",") !== "3,4") throw new Error("Course filter mismatch");

const combined = topicHelpers.filterTopicsList(sampleTopics, {{ level: "college", course: "chem 101", query: "buffers" }});
if (combined.map((t) => t.id).join(",") !== "3") throw new Error("Combined filter mismatch");

if (topicHelpers.formatTopicCountsLabel(0, 0) !== "0 turns") throw new Error("Counts 0,0 mismatch");
if (topicHelpers.formatTopicCountsLabel(1, 0) !== "1 turn") throw new Error("Counts 1,0 mismatch");
if (topicHelpers.formatTopicCountsLabel(3, 1) !== "3 turns · 1 file") throw new Error("Counts 3,1 mismatch");
if (topicHelpers.formatTopicCountsLabel(5, 2) !== "5 turns · 2 files") throw new Error("Counts 5,2 mismatch");
console.log("OK");
"""
    node_bin = shutil.which("node")
    assert node_bin is not None
    proc = subprocess.run(
        [node_bin, "--input-type=module", "-e", node_check],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node topics filter check failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    assert proc.stdout.strip() == "OK"


def test_polish_study3_topic_user_notes_crud_marker_preservation_and_security(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    client = TestClient(create_studio_app(settings, runner=FakeAgentRunner()))
    db = Database(settings.db_path)

    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    daughter = db.upsert_user(email="daughter@example.com", name="Daughter", role="member")
    son_cookies = auth_cookie(settings, son)
    daughter_cookies = auth_cookie(settings, daughter)

    topic_id = client.post(
        "/api/topics",
        json={"title": "AP Physics C", "level": "high_school"},
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    ).json()["topic"]["id"]
    agents_md = settings.users_dir / son["id"] / "topics" / topic_id / "AGENTS.md"

    # 1. Auth, cross-user isolation, and CSRF protection
    assert client.get(f"/api/topics/{topic_id}/notes").status_code == 401
    assert client.put(f"/api/topics/{topic_id}/notes", json={"notes": "x"}).status_code == 401
    assert client.get(f"/api/topics/{topic_id}/notes", cookies=daughter_cookies).status_code == 404
    assert (
        client.put(
            f"/api/topics/{topic_id}/notes",
            json={"notes": "hijack"},
            cookies=daughter_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 404
    )
    assert (
        client.put(
            f"/api/topics/{topic_id}/notes",
            json={"notes": "csrf"},
            cookies=son_cookies,
            headers={"Origin": "https://evil.example.com"},
        ).status_code
        == 403
    )

    # 2. Initially empty; GET never leaks managed AGENTS.md header above marker
    detail0 = client.get(f"/api/topics/{topic_id}", cookies=son_cookies).json()
    assert detail0["has_user_notes"] is False
    get0 = client.get(f"/api/topics/{topic_id}/notes", cookies=son_cookies)
    assert get0.status_code == 200
    assert get0.headers.get("cache-control") == "no-store"
    assert get0.json()["notes"] == ""
    assert "Study & Research Workspace Instructions" not in get0.json()["notes"]

    # 3. PUT saves teacher rubric / calculator rules strictly below <!-- toolbox:user-notes -->
    rules_text = "No graphing calculator allowed.\nUse $g = 9.8\\,\\text{m/s}^2$ and keep 3 sig figs."
    put1 = client.put(
        f"/api/topics/{topic_id}/notes",
        json={"notes": rules_text},
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    )
    assert put1.status_code == 200
    assert put1.json()["notes"] == rules_text

    raw_agents = agents_md.read_text(encoding="utf-8")
    assert raw_agents.count(DEFAULT_USER_NOTES_MARKER) == 1
    header, tail = raw_agents.split(DEFAULT_USER_NOTES_MARKER, 1)
    assert "# Study & Research Workspace Instructions" in header
    assert "No graphing calculator allowed." in tail
    assert "3 sig figs." in tail

    # Topic detail reflects has_user_notes=True and GET returns only the user-notes block
    assert client.get(f"/api/topics/{topic_id}", cookies=son_cookies).json()["has_user_notes"] is True
    assert client.get(f"/api/topics/{topic_id}/notes", cookies=son_cookies).json()["notes"] == rules_text

    # 4. Subsequent topic updates (rename, level, coach mode) regenerate header while preserving user notes
    patched = client.patch(
        f"/api/topics/{topic_id}",
        json={"title": "AP Physics C: Mechanics", "level": "college", "tutor_mode": "coach"},
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    )
    assert patched.status_code == 200
    after_patch_agents = agents_md.read_text(encoding="utf-8")
    assert "AP Physics C: Mechanics" in after_patch_agents
    assert "Tutor mode: Coach (Socratic)" in after_patch_agents
    assert after_patch_agents.count(DEFAULT_USER_NOTES_MARKER) == 1
    assert client.get(f"/api/topics/{topic_id}/notes", cookies=son_cookies).json()["notes"] == rules_text

    # 5. Marker injection inside user notes is stripped cleanly (keeps single marker boundary)
    put_inject = client.put(
        f"/api/topics/{topic_id}/notes",
        json={"notes": f"Rule A\n{DEFAULT_USER_NOTES_MARKER}\nRule B"},
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    )
    assert put_inject.status_code == 200
    assert DEFAULT_USER_NOTES_MARKER not in put_inject.json()["notes"]
    assert agents_md.read_text(encoding="utf-8").count(DEFAULT_USER_NOTES_MARKER) == 1

    # 6. Oversize notes rejected cleanly
    assert (
        client.put(
            f"/api/topics/{topic_id}/notes",
            json={"notes": "x" * (MAX_TOPIC_USER_NOTES_CHARS + 1)},
            cookies=son_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 400
    )

    # 7. Clearing notes preserves the marker block and resets has_user_notes=False
    put_clear = client.put(
        f"/api/topics/{topic_id}/notes",
        json={"notes": "   \n  "},
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    )
    assert put_clear.status_code == 200
    assert put_clear.json()["notes"] == ""
    assert DEFAULT_USER_NOTES_MARKER in agents_md.read_text(encoding="utf-8")
    assert client.get(f"/api/topics/{topic_id}", cookies=son_cookies).json()["has_user_notes"] is False

    # 8. Path traversal & symlink safety guards
    with pytest.raises(ValueError):
        read_topic_user_notes(settings.users_dir, son["id"], "../escape")
    with pytest.raises(ValueError):
        write_topic_user_notes(settings.users_dir, "../other", topic_id, "oops")
    with pytest.raises(ValueError):
        write_topic_user_notes(settings.users_dir, son["id"], "sub/dir", "oops")

    outside_secret = tmp_path / "host-secret.md"
    outside_secret.write_text(f"HEADER\n{DEFAULT_USER_NOTES_MARKER}\nTOP_SECRET_LEAK\n", encoding="utf-8")
    agents_md.unlink()
    agents_md.symlink_to(outside_secret)

    # Symlinked AGENTS.md must be refused on both GET and PUT without reading or overwriting target
    sym_get = client.get(f"/api/topics/{topic_id}/notes", cookies=son_cookies)
    assert sym_get.status_code == 400
    assert "TOP_SECRET_LEAK" not in sym_get.text

    sym_put = client.put(
        f"/api/topics/{topic_id}/notes",
        json={"notes": "overwrite attempt"},
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    )
    assert sym_put.status_code == 400
    assert "TOP_SECRET_LEAK" in outside_secret.read_text(encoding="utf-8")
    assert "overwrite attempt" not in outside_secret.read_text(encoding="utf-8")

    # Verify resetTopicNotesEditor always re-enables Clear button after topic switch
    topics_src = (Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "topics.js").read_text(
        encoding="utf-8"
    )
    reset_fn = topics_src.split("export function resetTopicNotesEditor", 1)[1].split("async function loadActiveTopicNotes", 1)[0]
    assert "els.topicNotesClearBtn.disabled = false;" in reset_fn
    assert "els.topicNotesSaveBtn.disabled = false;" in reset_fn
