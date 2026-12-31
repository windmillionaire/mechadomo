"""Curated scenario seeders and clean reset for Study Studio Sample Workspace."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from fastapi import Request

from app.config import Settings
from app.db import Database, utc_now
from app.practice_tests import finalize_generated_test, finalize_graded_test
from app.prompts import ensure_topic_workspace, write_topic_user_notes
from toolbox_core.sample_workspace import SampleScenario, SampleWorkspaceProvider

STUDY_SAMPLE_SCENARIOS: tuple[SampleScenario, ...] = (
    SampleScenario(
        key="rich",
        label="High-school STEM & practice test",
        description=(
            "Three high-school topics with Python/LaTeX turns, a graded practice test "
            "with Error Log, a ready-to-take test, and interactive visualizers"
        ),
        default_role="member",
    ),
    SampleScenario(
        key="near_cap",
        label="Student near token cap",
        description="High-school STEM workspace plus synthetic monthly AI usage near the member budget cap",
        default_role="member",
    ),
    SampleScenario(
        key="empty",
        label="Empty state",
        description="Blank workspace for reviewing first-topic onboarding and empty states",
        default_role="member",
    ),
)

_BOX_VISUALIZER_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <title>Optimization Box Explorer</title>
  <style>
    :root {
      color-scheme: light dark;
      --bg: #f8f7f4;
      --surface: #ffffff;
      --border: #dedad1;
      --text: #1c1f24;
      --muted: #5d6470;
      --accent: #2c6e6a;
    }
    @media (prefers-color-scheme: dark) {
      :root {
        --bg: #131518;
        --surface: #1b1e23;
        --border: #303640;
        --text: #eceff4;
        --muted: #9aa3b2;
        --accent: #5cbdb6;
      }
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      padding: 1.25rem;
      font-family: system-ui, -apple-system, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
    }
    .card {
      max-width: 680px;
      margin: 0 auto;
      padding: 1.15rem 1.25rem;
      border-radius: 12px;
      border: 1px solid var(--border);
      background: var(--surface);
    }
    h1 { margin: 0 0 0.25rem; font-size: 1.15rem; }
    .sub { margin: 0 0 1rem; color: var(--muted); font-size: 0.9rem; }
    .controls { display: flex; flex-direction: column; gap: 0.5rem; margin-bottom: 1rem; }
    .row { display: flex; justify-content: space-between; align-items: baseline; gap: 0.75rem; }
    .metrics {
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 0.65rem;
      margin: 0.75rem 0 1rem;
    }
    .metric {
      padding: 0.6rem 0.75rem;
      border-radius: 8px;
      border: 1px solid var(--border);
    }
    .metric-label { font-size: 0.75rem; color: var(--muted); }
    .metric-val { font-size: 1.05rem; font-weight: 700; font-variant-numeric: tabular-nums; }
    svg { width: 100%; height: auto; display: block; border-radius: 8px; border: 1px solid var(--border); }
    input[type="range"] { width: 100%; accent-color: var(--accent); }
  </style>
</head>
<body>
  <div class="card">
    <h1>Open-Top Box Optimization Explorer</h1>
    <p class="sub">Cardboard sheet: 12 in × 10 in. Cut squares of side x from each corner: V(x) = x(12 - 2x)(10 - 2x).</p>
    <div class="controls">
      <div class="row">
        <label for="cut-x">Corner cut side x (inches)</label>
        <strong id="x-out">1.81 in</strong>
      </div>
      <input
        id="cut-x"
        type="range"
        min="0.1"
        max="4.9"
        step="0.01"
        value="1.81"
        autocomplete="off"
        data-1p-ignore="true"
        data-lpignore="true"
        data-bwignore="true"
        data-form-type="other"
      >
    </div>
    <div class="metrics">
      <div class="metric">
        <div class="metric-label">Volume V(x)</div>
        <div class="metric-val" id="v-out">96.77 in³</div>
      </div>
      <div class="metric">
        <div class="metric-label">Slope V'(x)</div>
        <div class="metric-val" id="dv-out">0.03</div>
      </div>
      <div class="metric">
        <div class="metric-label">Optimal x*</div>
        <div class="metric-val">1.811 in</div>
      </div>
    </div>
    <svg id="curve" viewBox="0 0 560 220" role="img" aria-label="Volume curve V(x) from x=0 to x=5">
      <line x1="44" y1="190" x2="536" y2="190" stroke="currentColor" stroke-opacity="0.25" />
      <line x1="44" y1="20" x2="44" y2="190" stroke="currentColor" stroke-opacity="0.25" />
      <path id="curve-path" fill="none" stroke="var(--accent)" stroke-width="2.5" />
      <circle id="opt-dot" r="4" fill="currentColor" fill-opacity="0.35" />
      <circle id="cur-dot" r="6" fill="var(--accent)" />
    </svg>
  </div>
  <script>
    const V = (x) => x * (12 - 2 * x) * (10 - 2 * x);
    const dV = (x) => 12 * x * x - 88 * x + 120;
    const xStar = (11 - Math.sqrt(31)) / 3;
    const mapX = (x) => 44 + (x / 5) * 492;
    const mapY = (v) => 190 - (v / 110) * 165;

    const pts = [];
    for (let i = 0; i <= 100; i += 1) {
      const x = (i / 100) * 5;
      pts.push(`${i === 0 ? "M" : "L"}${mapX(x).toFixed(1)},${mapY(V(x)).toFixed(1)}`);
    }
    document.getElementById("curve-path").setAttribute("d", pts.join(" "));
    const optDot = document.getElementById("opt-dot");
    optDot.setAttribute("cx", mapX(xStar).toFixed(1));
    optDot.setAttribute("cy", mapY(V(xStar)).toFixed(1));

    const slider = document.getElementById("cut-x");
    const curDot = document.getElementById("cur-dot");
    const render = () => {
      const x = Number(slider.value);
      const v = V(x);
      const dv = dV(x);
      document.getElementById("x-out").textContent = `${x.toFixed(2)} in`;
      document.getElementById("v-out").textContent = `${v.toFixed(2)} in³`;
      document.getElementById("dv-out").textContent = dv.toFixed(2);
      curDot.setAttribute("cx", mapX(x).toFixed(1));
      curDot.setAttribute("cy", mapY(v).toFixed(1));
      window.parent.postMessage({
        type: "study-studio:context",
        summary: `Optimization Box Explorer: x=${x.toFixed(2)} in, V(x)=${v.toFixed(2)} in³, V'(x)=${dv.toFixed(2)}`,
      }, "*");
    };
    slider.addEventListener("input", render);
    render();
  </script>
</body>
</html>
"""

_PROJECTILE_LAB_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <title>Projectile Motion Lab</title>
  <style>
    :root {
      color-scheme: light dark;
      --bg: #f8f7f4;
      --surface: #ffffff;
      --border: #dedad1;
      --text: #1c1f24;
      --muted: #5d6470;
      --accent: #2c6e6a;
    }
    @media (prefers-color-scheme: dark) {
      :root {
        --bg: #131518;
        --surface: #1b1e23;
        --border: #303640;
        --text: #eceff4;
        --muted: #9aa3b2;
        --accent: #5cbdb6;
      }
    }
    body {
      margin: 0;
      padding: 1.25rem;
      font-family: system-ui, -apple-system, sans-serif;
      background: var(--bg);
      color: var(--text);
    }
    .card {
      max-width: 680px;
      margin: 0 auto;
      padding: 1.15rem;
      border-radius: 12px;
      border: 1px solid var(--border);
      background: var(--surface);
    }
    h1 { margin: 0 0 0.25rem; font-size: 1.15rem; }
    .sub { margin: 0 0 1rem; color: var(--muted); font-size: 0.9rem; }
    .row { display: flex; justify-content: space-between; margin: 0.45rem 0 0.2rem; font-size: 0.9rem; }
    input[type="range"] { width: 100%; accent-color: var(--accent); }
    .stats { display: grid; grid-template-columns: repeat(3, 1fr); gap: 0.6rem; margin: 0.9rem 0; }
    .stat { padding: 0.55rem 0.7rem; border: 1px solid var(--border); border-radius: 8px; }
    .lbl { font-size: 0.75rem; color: var(--muted); }
    .val { font-size: 1rem; font-weight: 700; font-variant-numeric: tabular-nums; }
    svg { width: 100%; height: auto; display: block; border: 1px solid var(--border); border-radius: 8px; }
  </style>
</head>
<body>
  <div class="card">
    <h1>Projectile Trajectory &amp; Range Lab</h1>
    <p class="sub">Level ground (g = 9.81 m/s²). Explore how launch speed and angle affect flight time, peak height, and range.</p>
    <div class="row"><label for="v0">Launch speed v₀</label><strong id="v0-out">24 m/s</strong></div>
    <input id="v0" type="range" min="10" max="40" step="1" value="24" autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other">
    <div class="row"><label for="ang">Launch angle θ</label><strong id="ang-out">45°</strong></div>
    <input id="ang" type="range" min="15" max="75" step="1" value="45" autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other">
    <div class="stats">
      <div class="stat"><div class="lbl">Flight Time</div><div class="val" id="t-out">3.46 s</div></div>
      <div class="stat"><div class="lbl">Max Height</div><div class="val" id="h-out">14.68 m</div></div>
      <div class="stat"><div class="lbl">Range R</div><div class="val" id="r-out">58.72 m</div></div>
    </div>
    <svg viewBox="0 0 560 200" role="img" aria-label="Projectile trajectory arc">
      <line x1="36" y1="172" x2="536" y2="172" stroke="currentColor" stroke-opacity="0.25" />
      <path id="arc" fill="none" stroke="var(--accent)" stroke-width="2.5" />
    </svg>
  </div>
  <script>
    const g = 9.81;
    const v0El = document.getElementById("v0");
    const angEl = document.getElementById("ang");
    const arc = document.getElementById("arc");
    const draw = () => {
      const v0 = Number(v0El.value);
      const deg = Number(angEl.value);
      const rad = (deg * Math.PI) / 180;
      const vx = v0 * Math.cos(rad);
      const vy = v0 * Math.sin(rad);
      const tFlight = (2 * vy) / g;
      const hMax = (vy * vy) / (2 * g);
      const range = vx * tFlight;
      document.getElementById("v0-out").textContent = `${v0} m/s`;
      document.getElementById("ang-out").textContent = `${deg}°`;
      document.getElementById("t-out").textContent = `${tFlight.toFixed(2)} s`;
      document.getElementById("h-out").textContent = `${hMax.toFixed(2)} m`;
      document.getElementById("r-out").textContent = `${range.toFixed(2)} m`;
      const pts = [];
      for (let i = 0; i <= 60; i += 1) {
        const t = (i / 60) * tFlight;
        const x = vx * t;
        const y = vy * t - 0.5 * g * t * t;
        const px = 36 + (x / 170) * 500;
        const py = 172 - (y / 85) * 148;
        pts.push(`${i === 0 ? "M" : "L"}${px.toFixed(1)},${py.toFixed(1)}`);
      }
      arc.setAttribute("d", pts.join(" "));
      window.parent.postMessage({
        type: "study-studio:context",
        summary: `Projectile Lab: v0=${v0} m/s, theta=${deg} deg, range=${range.toFixed(1)} m, hMax=${hMax.toFixed(1)} m`,
      }, "*");
    };
    v0El.addEventListener("input", draw);
    angEl.addEventListener("input", draw);
    draw();
  </script>
</body>
</html>
"""

_HISTORY_OUTLINE_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <title>Industrial Revolution DBQ Outline</title>
  <style>
    :root {
      color-scheme: light dark;
      --bg: #f8f7f4;
      --surface: #ffffff;
      --border: #dedad1;
      --text: #1c1f24;
      --muted: #5d6470;
      --accent: #2c6e6a;
    }
    @media (prefers-color-scheme: dark) {
      :root {
        --bg: #131518;
        --surface: #1b1e23;
        --border: #303640;
        --text: #eceff4;
        --muted: #9aa3b2;
        --accent: #5cbdb6;
      }
    }
    body {
      margin: 0;
      padding: 1.25rem;
      font-family: system-ui, -apple-system, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.55;
    }
    .sheet {
      max-width: 720px;
      margin: 0 auto;
      padding: 1.25rem 1.4rem;
      border-radius: 12px;
      border: 1px solid var(--border);
      background: var(--surface);
    }
    h1 { margin: 0 0 0.35rem; font-size: 1.2rem; }
    h2 { margin: 1.1rem 0 0.35rem; font-size: 0.95rem; color: var(--accent); text-transform: uppercase; letter-spacing: 0.04em; }
    p, li { font-size: 0.93rem; }
    .thesis { padding: 0.75rem 0.9rem; border-left: 3px solid var(--accent); background: color-mix(in oklab, var(--accent) 8%, transparent); border-radius: 6px; }
  </style>
</head>
<body>
  <article class="sheet">
    <h1>Industrial Revolution DBQ Essay Organizer</h1>
    <p class="thesis"><strong>Working Thesis:</strong> While mechanized textile mills accelerated British output and urbanization between 1780 and 1850, eyewitness testimony from child laborers and parliamentary inspectors forced the state to abandon pure laissez-faire policies in favor of statutory workplace regulation.</p>
    <h2>Body 1 — Productivity &amp; Factory Discipline</h2>
    <ul>
      <li>Contrast domestic cottage spinning with Arkwright's water frame and steam-powered looms.</li>
      <li>Evidence: Mill owners' testimony emphasizing capital efficiency and export competitiveness.</li>
    </ul>
    <h2>Body 2 — Human Cost &amp; Parliamentary Investigation</h2>
    <ul>
      <li>Cite the <strong>Sadler Committee Report (1832)</strong>: 14-hour shifts, unguarded machinery, and stunted schooling.</li>
      <li>Sourcing note: Sadler sought legislative reform, so pair his witnesses with the more cautious 1833 Royal Commission findings.</li>
    </ul>
    <h2>Body 3 — Legislative Turning Point &amp; Limits</h2>
    <ul>
      <li>Analyze the <strong>Factory Act of 1833</strong>: banned textile employment under age 9 and introduced paid factory inspectors.</li>
      <li>Nuance: Enforcement remained uneven initially, yet established the precedent for modern labor law.</li>
    </ul>
  </article>
</body>
</html>
"""


def _write_study_artifact(topic_dir: Path, slug: str, *, title: str, summary: str, kind: str, html: str) -> None:
    art_dir = topic_dir / "artifacts" / slug
    art_dir.mkdir(parents=True, exist_ok=True)
    (art_dir / "meta.json").write_text(
        json.dumps({"title": title, "summary": summary, "kind": kind}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    (art_dir / "index.html").write_text(html, encoding="utf-8")


def _seed_calc_practice_tests(db: Database, topic_id: str, topic_dir: Path) -> int:
    """Seed one graded AP Calculus practice test (with Error Log note) plus one ready-to-take test."""
    # 1. Graded Practice Test #1
    pt1_dir = topic_dir / "artifacts" / "practice-test-1"
    pt1_dir.mkdir(parents=True, exist_ok=True)
    test1_payload = {
        "title": "Practice Test 1: Derivatives & Optimization",
        "instructions": "Show exact values before rounding. Attach handwritten work for free-response problems if helpful.",
        "estimated_minutes": 20,
        "questions": [
            {
                "id": "q1",
                "type": "multiple_choice",
                "points": 10,
                "topic_tag": "Chain Rule",
                "prompt": "Find $\\frac{d}{dx}\\left[\\sin(3x^2 + 1)\\right]$.",
                "choices": [
                    {"id": "A", "text": "$\\cos(3x^2 + 1)$"},
                    {"id": "B", "text": "$6x\\cos(3x^2 + 1)$"},
                    {"id": "C", "text": "$-6x\\cos(3x^2 + 1)$"},
                    {"id": "D", "text": "$6x\\sin(3x^2 + 1)$"},
                ],
                "answer_key": "B",
                "rubric": "Differentiate outer $\\sin(u)$ to $\\cos(u)$ and multiply by inner derivative $u' = 6x$.",
            },
            {
                "id": "q2",
                "type": "multiple_choice",
                "points": 10,
                "topic_tag": "Product Rule",
                "prompt": "If $f(x) = x^2 e^{-3x}$, what is $f'(x)$?",
                "choices": [
                    {"id": "A", "text": "$(2x - 3x^2)e^{-3x}$"},
                    {"id": "B", "text": "$(2x + 3x^2)e^{-3x}$"},
                    {"id": "C", "text": "$-6xe^{-3x}$"},
                    {"id": "D", "text": "$(2 - 3x)e^{-3x}$"},
                ],
                "answer_key": "A",
                "rubric": "Apply product rule: $2x e^{-3x} + x^2(-3e^{-3x}) = (2x - 3x^2)e^{-3x}$.",
            },
            {
                "id": "q3",
                "type": "short_answer",
                "points": 15,
                "topic_tag": "Implicit Differentiation",
                "prompt": "Given $x^2 y + y^3 = 10$, evaluate $\\frac{dy}{dx}$ at the point $(1, 2)$.",
                "answer_key": "-4/13",
                "rubric": "Differentiate implicitly: $2xy + x^2 y' + 3y^2 y' = 0 \\Rightarrow y' = \\frac{-2xy}{x^2 + 3y^2}$. At $(1,2)$, $y' = \\frac{-4}{1 + 12} = -\\frac{4}{13}$.",
            },
            {
                "id": "q4",
                "type": "free_response",
                "points": 25,
                "topic_tag": "Optimization",
                "prompt": (
                    "A rectangular garden with area $180\\text{ m}^2$ is fenced on three sides (the fourth side borders "
                    "a stone wall). Find the dimensions that minimize the total fencing required, and justify that "
                    "your answer gives a global minimum."
                ),
                "answer_key": "Width 3*sqrt(10) m (perpendicular to wall), length 6*sqrt(10) m (parallel to wall).",
                "rubric": (
                    "Let $x$ be the two sides perpendicular to the wall and $y = 180/x$ be the side parallel to the wall. "
                    "Fence length $P(x) = 2x + 180/x$ for $x > 0$. Set $P'(x) = 2 - 180/x^2 = 0 \\Rightarrow x = \\sqrt{90} = 3\\sqrt{10}\\text{ m}$ "
                    "and $y = 6\\sqrt{10}\\text{ m}$. Since $P''(x) = 360/x^3 > 0$ for all $x > 0$, this is the unique global minimum."
                ),
            },
        ],
    }
    submission1_payload = {
        "submitted_at": utc_now(),
        "answers": {
            "q1": {"choice": "B", "text": "", "photos": []},
            "q2": {"choice": "A", "text": "", "photos": []},
            "q3": {"choice": "", "text": "4/13", "photos": []},
            "q4": {
                "choice": "",
                "text": "P(x) = 2x + 180/x, so P'(x) = 2 - 180/x^2 = 0 gives x = sqrt(90) = 3*sqrt(10) m and y = 6*sqrt(10) m.",
                "photos": [],
            },
        },
    }
    results1_payload = {
        "summary": (
            "Strong mastery of the chain and product rules (20/20 on MC). Watch sign tracking when isolating "
            "dy/dx in implicit differentiation, and always include a second-derivative or sign-chart justification on AP optimization."
        ),
        "strengths": ["Chain Rule", "Product Rule"],
        "focus_areas": ["Implicit Differentiation", "Optimization"],
        "questions": [
            {
                "id": "q1",
                "earned_points": 10,
                "max_points": 10,
                "status": "correct",
                "feedback": "Clean chain rule application.",
                "solution": "$\\frac{d}{dx}[\\sin(3x^2+1)] = 6x\\cos(3x^2+1)$.",
            },
            {
                "id": "q2",
                "earned_points": 10,
                "max_points": 10,
                "status": "correct",
                "feedback": "Correctly combined product rule and chain rule.",
                "solution": "$f'(x) = (2x - 3x^2)e^{-3x}$.",
            },
            {
                "id": "q3",
                "earned_points": 9,
                "max_points": 15,
                "status": "partial",
                "feedback": "Magnitude 4/13 is right, but moving $2xy$ to the right side introduces a negative sign.",
                "solution": "$2xy + (x^2 + 3y^2)\\frac{dy}{dx} = 0 \\Rightarrow \\frac{dy}{dx} = \\frac{-2(1)(2)}{1 + 3(4)} = -\\frac{4}{13}$.",
            },
            {
                "id": "q4",
                "earned_points": 19,
                "max_points": 25,
                "status": "partial",
                "feedback": "Exact dimensions are spot on! Add $P''(x) = 360/x^3 > 0$ on $(0, \\infty)$ to earn the justification rubric point.",
                "solution": "$x = 3\\sqrt{10}\\text{ m}$, $y = 6\\sqrt{10}\\text{ m}$; $P''(x) = 360/x^3 > 0$ on $(0, \\infty)$ confirms a global minimum.",
            },
        ],
    }
    (pt1_dir / "test.json").write_text(json.dumps(test1_payload, indent=2, ensure_ascii=False), encoding="utf-8")
    (pt1_dir / "submission.json").write_text(
        json.dumps(submission1_payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (pt1_dir / "results.json").write_text(json.dumps(results1_payload, indent=2, ensure_ascii=False), encoding="utf-8")
    finalize_graded_test(topic_dir, "practice-test-1")

    db.upsert_mistake_note(
        topic_id,
        "practice-test-1",
        "q3",
        cause="slip",
        prevention_note="Move non-dy/dx terms across the equals sign explicitly before dividing.",
        status="open",
    )

    # 2. Ready-to-take Practice Test #2
    pt2_dir = topic_dir / "artifacts" / "practice-test-2"
    pt2_dir.mkdir(parents=True, exist_ok=True)
    test2_payload = {
        "title": "Practice Test 2: Quick AP Drill — Implicit & Optimization",
        "instructions": "Targeted 3-question check focusing on implicit signs and global extremum justification.",
        "estimated_minutes": 12,
        "questions": [
            {
                "id": "q1",
                "type": "multiple_choice",
                "points": 10,
                "topic_tag": "Implicit Differentiation",
                "prompt": "For $x^2 + y^2 = 25$, what is the slope of the tangent line at $(3, -4)$?",
                "choices": [
                    {"id": "A", "text": "$-\\frac{3}{4}$"},
                    {"id": "B", "text": "$\\frac{3}{4}$"},
                    {"id": "C", "text": "$\\frac{4}{3}$"},
                    {"id": "D", "text": "$-\\frac{4}{3}$"},
                ],
                "answer_key": "B",
                "rubric": "$2x + 2yy' = 0 \\Rightarrow y' = -x/y = -3/(-4) = 3/4$.",
            },
            {
                "id": "q2",
                "type": "short_answer",
                "points": 15,
                "topic_tag": "Chain Rule",
                "prompt": "Differentiate $g(x) = \\ln(4x^2 + 5)$ and evaluate $g'(1)$.",
                "answer_key": "8/9",
                "rubric": "$g'(x) = \\frac{8x}{4x^2 + 5}$, so $g'(1) = \\frac{8}{9}$.",
            },
            {
                "id": "q3",
                "type": "free_response",
                "points": 20,
                "topic_tag": "Optimization",
                "prompt": (
                    "Find two positive numbers whose sum is $24$ such that the product of the first number "
                    "and the square of the second number is maximized. Justify why your critical point is a maximum."
                ),
                "answer_key": "First number = 8, second number = 16.",
                "rubric": (
                    "Let $P(y) = (24 - y)y^2 = 24y^2 - y^3$ on $(0, 24)$. "
                    "$P'(y) = 48y - 3y^2 = 3y(16 - y) = 0 \\Rightarrow y = 16, x = 8$. "
                    "$P'(y)$ changes from positive to negative at $y = 16$, so it is the global maximum."
                ),
            },
        ],
    }
    (pt2_dir / "test.json").write_text(json.dumps(test2_payload, indent=2, ensure_ascii=False), encoding="utf-8")
    finalize_generated_test(topic_dir, "practice-test-2", 2)
    return 2


def reset_study_sample(db: Database, cfg: Settings, user: dict[str, Any]) -> dict[str, int]:
    """Delete all topics, turns, mistake notes, usage rows, and disk workspaces for the sample user."""
    uid = str(user["id"])
    removed: dict[str, int] = {}
    with db.connect() as conn:
        cur_m = conn.execute(
            "DELETE FROM mistake_notes WHERE topic_id IN (SELECT id FROM topics WHERE user_id = ?)",
            (uid,),
        )
        removed["mistake_notes"] = cur_m.rowcount
        cur_t = conn.execute("DELETE FROM topics WHERE user_id = ?", (uid,))
        removed["topics"] = cur_t.rowcount
        cur_u = conn.execute("DELETE FROM api_usage WHERE user_id = ?", (uid,))
        removed["api_usage"] = cur_u.rowcount
    db.set_user_default_level(uid, "college")
    user_ws = cfg.users_dir / uid
    if user_ws.is_dir():
        shutil.rmtree(user_ws, ignore_errors=True)
    return removed


def has_study_sample_data(db: Database, user: dict[str, Any]) -> bool:
    return bool(db.list_topics(str(user["id"])))


def _add_completed_turn(
    db: Database,
    *,
    topic_id: str,
    user_id: str,
    prompt: str,
    response_md: str,
    model: str,
    level: str,
    tutor_mode: str,
    steps: list[dict[str, Any]],
    input_tokens: int,
    output_tokens: int,
    thinking_tokens: int = 0,
    cache_read_tokens: int = 0,
    duration_seconds: float = 2.4,
    pinned: bool = False,
) -> dict[str, Any]:
    turn = db.create_turn(
        topic_id=topic_id,
        user_prompt=prompt,
        attachments=[],
        model=model,
        effort="high",
        level=level,
        tutor_mode=tutor_mode,
    )
    db.finish_turn(
        turn["id"],
        status="SUCCESS",
        response_md=response_md,
        steps=steps,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        thinking_tokens=thinking_tokens,
        cache_read_tokens=cache_read_tokens,
        duration_seconds=duration_seconds,
    )
    if pinned:
        db.set_turn_pinned(topic_id, turn["id"], user_id, True)
    return turn


def _seed_rich_study_workspace(db: Database, cfg: Settings, uid: str) -> dict[str, int]:
    db.set_user_default_level(uid, "high_school")

    # 1. World History topic (created first -> 3rd in sidebar)
    hist = db.create_topic(
        user_id=uid,
        title="World History — Industrial Revolution Essay",
        description="AP World DBQ outline comparing British textile factory expansion with the 1832 Sadler Report and 1833 Factory Act.",
        model="gemini-helium-high",
        effort="high",
        level="high_school",
        tutor_mode="explain",
    )
    hist_dir = ensure_topic_workspace(
        cfg.users_dir,
        uid,
        hist["id"],
        topic_title=hist["title"],
        topic_description=hist["description"],
        topic_level="high_school",
        topic_tutor_mode="explain",
    )
    _add_completed_turn(
        db,
        topic_id=hist["id"],
        user_id=uid,
        prompt="Help me sharpen my DBQ thesis on how British industrialization reshaped labor policy between 1780 and 1850.",
        response_md=(
            "A strong AP World DBQ thesis needs a **line of reasoning** that connects economic change to state response.\n\n"
            "### Working Thesis\n"
            "> Although mechanized textile mills dramatically raised British output and urban growth between 1780 and 1850, "
            "parliamentary investigations into child labor—especially the **Sadler Committee Report (1832)**—pushed Britain "
            "away from strict laissez-faire toward statutory regulation under the **Factory Act of 1833**.\n\n"
            "### Evidence Pairing Strategy\n"
            "- **Paragraph 1 (Economic acceleration):** Steam-powered spinning and factory clock discipline replacing cottage production.\n"
            "- **Paragraph 2 (Social fallout & sourcing):** Use testimony from mill workers while explicitly noting Michael Sadler's reformist purpose.\n"
            "- **Paragraph 3 (Policy turning point):** Show why paid factory inspectors in 1833 mattered more than earlier unenforced statutes."
        ),
        model="gemini-helium-high",
        level="high_school",
        tutor_mode="explain",
        steps=[
            {
                "index": 1,
                "state": "DONE",
                "tool": "write_file",
                "detail": "artifacts/essay-outline/index.html",
                "duration": 0.4,
                "has_error": False,
            }
        ],
        input_tokens=1420,
        output_tokens=480,
        thinking_tokens=180,
        cache_read_tokens=0,
        duration_seconds=2.8,
    )
    _write_study_artifact(
        hist_dir,
        "essay-outline",
        title="DBQ Essay Organizer",
        summary="Thesis, primary-source pairing, and sourcing checkpoints for the Industrial Revolution essay",
        kind="study-guide",
        html=_HISTORY_OUTLINE_HTML,
    )

    # 2. Physics topic (created second -> 2nd in sidebar)
    phys = db.create_topic(
        user_id=uid,
        title="Physics — Projectile Motion & Energy",
        description="AP Physics 1 2D kinematics, launch-angle range tradeoffs, and mechanical energy conservation.",
        model="gemini-4-neon-medium",
        effort="high",
        level="high_school",
        tutor_mode="coach",
    )
    phys_dir = ensure_topic_workspace(
        cfg.users_dir,
        uid,
        phys["id"],
        topic_title=phys["title"],
        topic_description=phys["description"],
        topic_level="high_school",
        topic_tutor_mode="coach",
    )
    _add_completed_turn(
        db,
        topic_id=phys["id"],
        user_id=uid,
        prompt="A ball is launched from level ground at $v_0 = 24\\text{ m/s}$ and $\\theta = 35^\\circ$. How far does it travel, and what is its speed at the peak?",
        response_md=(
            "Let's decompose the initial velocity into independent horizontal and vertical components ($g = 9.81\\text{ m/s}^2$):\n\n"
            "$$v_{0x} = 24\\cos(35^\\circ) \\approx 19.66\\text{ m/s}, \\qquad v_{0y} = 24\\sin(35^\\circ) \\approx 13.77\\text{ m/s}$$\n\n"
            "1. **Time of flight:** Because it lands at the same height ($\\Delta y = 0$),\n"
            "   $$t = \\frac{2v_{0y}}{g} = \\frac{2(13.77)}{9.81} \\approx 2.81\\text{ s}$$\n"
            "2. **Horizontal range:**\n"
            "   $$R = v_{0x} t = \\frac{v_0^2 \\sin(2\\theta)}{g} = \\frac{24^2 \\sin(70^\\circ)}{9.81} \\approx 55.17\\text{ m}$$\n"
            "3. **Speed at the peak:** $v_y = 0$, so the ball still moves horizontally at **$19.66\\text{ m/s}$**.\n\n"
            "*Coach check:* Which other launch angle gives the exact same $55.17\\text{ m}$ range on level ground, and why?"
        ),
        model="gemini-4-neon-medium",
        level="high_school",
        tutor_mode="coach",
        steps=[
            {
                "index": 1,
                "state": "DONE",
                "tool": "run_command",
                "detail": "python3 -c \"import math; ...\" # Verified R=55.17m, t=2.81s",
                "duration": 0.2,
                "has_error": False,
            },
            {
                "index": 2,
                "state": "DONE",
                "tool": "write_file",
                "detail": "artifacts/projectile-lab/index.html",
                "duration": 0.3,
                "has_error": False,
            },
        ],
        input_tokens=1680,
        output_tokens=520,
        thinking_tokens=310,
        cache_read_tokens=400,
        duration_seconds=3.1,
        pinned=True,
    )
    _add_completed_turn(
        db,
        topic_id=phys["id"],
        user_id=uid,
        prompt="55 degrees, because 2*55 = 110 and sin(110°) = sin(70°)?",
        response_md=(
            "Exactly right! Complementary angles ($\\theta$ and $90^\\circ - \\theta$) swap $v_{0x}$ and $v_{0y}$, "
            "leaving the product $2v_{0x}v_{0y} = v_0^2\\sin(2\\theta)$ unchanged.\n\n"
            "- At $35^\\circ$: lower arc ($h_{\\max} \\approx 9.66\\text{ m}$), shorter flight time ($2.81\\text{ s}$).\n"
            "- At $55^\\circ$: higher arc ($h_{\\max} \\approx 19.70\\text{ m}$), longer flight time ($4.01\\text{ s}$).\n\n"
            "Try sliding $\\theta$ between $35^\\circ$ and $55^\\circ$ in the **Projectile Trajectory Lab** to compare both arcs directly."
        ),
        model="gemini-4-neon-medium",
        level="high_school",
        tutor_mode="coach",
        steps=[
            {
                "index": 1,
                "state": "DONE",
                "tool": "run_command",
                "detail": "python3 -c \"import math; ...\" # Checked 35 vs 55 deg peak heights",
                "duration": 0.15,
                "has_error": False,
            }
        ],
        input_tokens=2140,
        output_tokens=310,
        thinking_tokens=190,
        cache_read_tokens=1500,
        duration_seconds=2.0,
    )
    _write_study_artifact(
        phys_dir,
        "projectile-lab",
        title="Projectile Trajectory Lab",
        summary="Interactive speed and launch-angle visualizer showing flight time, max height, and range",
        kind="visualizer",
        html=_PROJECTILE_LAB_HTML,
    )

    # 3. AP Calculus topic (created last -> 1st in sidebar & auto-selected)
    calc = db.create_topic(
        user_id=uid,
        title="AP Calculus — Derivatives & Optimization",
        description="Chain rule, implicit differentiation, and closed-interval optimization for Unit 4 exam prep.",
        model="gemini-4-neon-medium",
        effort="high",
        level="high_school",
        tutor_mode="explain",
    )
    calc_dir = ensure_topic_workspace(
        cfg.users_dir,
        uid,
        calc["id"],
        topic_title=calc["title"],
        topic_description=calc["description"],
        topic_level="high_school",
        topic_tutor_mode="explain",
    )
    write_topic_user_notes(
        cfg.users_dir,
        uid,
        calc["id"],
        "Unit 4 exam is Friday. Focus on exact radical answers, AP justification wording, and sign discipline on implicit differentiation.",
        topic_title=calc["title"],
        topic_description=calc["description"],
        topic_level="high_school",
        topic_tutor_mode="explain",
    )
    _add_completed_turn(
        db,
        topic_id=calc["id"],
        user_id=uid,
        prompt="Can you give me a compact formula card for Chain Rule, Product Rule, and Implicit Differentiation with one worked example?",
        response_md=(
            "Here is a concise Unit 4 cheat sheet verified with `sympy`:\n\n"
            "| Rule | Formula | Common Pitfall |\n"
            "| --- | --- | --- |\n"
            "| **Product Rule** | $(fg)' = f'g + fg'$ | Don't multiply $f'g'$ directly |\n"
            "| **Chain Rule** | $\\frac{d}{dx}[f(g(x))] = f'(g(x))\\cdot g'(x)$ | Don't drop the inner derivative $g'(x)$ |\n"
            "| **Implicit** | $\\frac{d}{dx}[h(y)] = h'(y)\\frac{dy}{dx}$ | Attach $\\frac{dy}{dx}$ to *every* $y$-term |\n\n"
            "### Worked Example: $f(x) = x^2 e^{-3x}$\n"
            "$$f'(x) = (2x)e^{-3x} + x^2(-3e^{-3x}) = x(2 - 3x)e^{-3x}$$\n"
            "Critical numbers occur where $f'(x) = 0$: **$x = 0$** and **$x = \\frac{2}{3}$** (since $e^{-3x} > 0$ everywhere)."
        ),
        model="gemini-4-neon-medium",
        level="high_school",
        tutor_mode="explain",
        steps=[
            {
                "index": 1,
                "state": "DONE",
                "tool": "run_command",
                "detail": "python3 -c \"import sympy as sp; ...\" # Verified f'(x) = x*(2 - 3*x)*exp(-3*x)",
                "duration": 0.25,
                "has_error": False,
            }
        ],
        input_tokens=1540,
        output_tokens=460,
        thinking_tokens=220,
        cache_read_tokens=0,
        duration_seconds=2.5,
        pinned=True,
    )
    _add_completed_turn(
        db,
        topic_id=calc["id"],
        user_id=uid,
        prompt="Walk me through maximizing the volume of an open-top box cut from a 12 in × 10 in cardboard sheet.",
        response_md=(
            "Cutting congruent $x \\times x$ squares from each corner leaves base dimensions $(12 - 2x)$ by $(10 - 2x)$ "
            "and height $x$ on the feasible domain **$0 < x < 5$**.\n\n"
            "### 1. Objective Function\n"
            "$$V(x) = x(12 - 2x)(10 - 2x) = 4x^3 - 44x^2 + 120x$$\n\n"
            "### 2. Critical Points\n"
            "$$V'(x) = 12x^2 - 88x + 120 = 4(3x^2 - 22x + 30) = 0$$\n"
            "Using the quadratic formula:\n"
            "$$x = \\frac{22 \\pm \\sqrt{484 - 360}}{6} = \\frac{11 \\pm \\sqrt{31}}{3}$$\n"
            "- $x_1 = \\frac{11 - \\sqrt{31}}{3} \\approx 1.811\\text{ in}$ (inside $(0, 5)$)\n"
            "- $x_2 = \\frac{11 + \\sqrt{31}}{3} \\approx 5.523\\text{ in}$ (outside domain)\n\n"
            "### 3. Justification & Maximum Volume\n"
            "Since $V''(x) = 24x - 88$ satisfies $V''(1.811) \\approx -44.5 < 0$ (and $V(0) = V(5) = 0$), "
            "$x^* = \\frac{11 - \\sqrt{31}}{3}$ yields the global maximum volume:\n"
            "$$V(x^*) \\approx 96.77\\text{ in}^3$$\n\n"
            "Open the **Optimization Box Explorer** in the Study Tool pane to drag $x$ and watch $V'(x)$ cross zero at $x^*$."
        ),
        model="gemini-4-neon-medium",
        level="high_school",
        tutor_mode="explain",
        steps=[
            {
                "index": 1,
                "state": "DONE",
                "tool": "run_command",
                "detail": "python3 -c \"import sympy as sp; ...\" # Verified x*=(11-sqrt(31))/3, V*=96.7706",
                "duration": 0.3,
                "has_error": False,
            },
            {
                "index": 2,
                "state": "DONE",
                "tool": "write_file",
                "detail": "artifacts/optimization-visualizer/index.html",
                "duration": 0.35,
                "has_error": False,
            },
        ],
        input_tokens=2260,
        output_tokens=590,
        thinking_tokens=340,
        cache_read_tokens=1400,
        duration_seconds=3.4,
    )
    _write_study_artifact(
        calc_dir,
        "optimization-visualizer",
        title="Optimization Box Explorer",
        summary="Interactive volume curve V(x) = x(12-2x)(10-2x) with critical point slider",
        kind="visualizer",
        html=_BOX_VISUALIZER_HTML,
    )
    tests_seeded = _seed_calc_practice_tests(db, calc["id"], calc_dir)

    return {
        "topics": 3,
        "turns": 5,
        "practice_tests": tests_seeded,
        "artifacts": 5,
    }


def _seed_near_cap_usage(db: Database, cfg: Settings, uid: str) -> None:
    limits = cfg.effective_limits()
    usd_lim = float(limits.get("member_monthly_usd_limit") or 0.0)
    tok_lim = int(limits.get("member_monthly_token_limit") or 0)
    existing = db.user_monthly_usage(uid)
    existing_tok = int(existing.get("input_tokens") or 0) + int(existing.get("output_tokens") or 0)
    existing_usd = float(existing.get("estimated_cost_usd") or 0.0)

    target_usd = round(usd_lim * 0.85, 2) if usd_lim > 0 else 4.25
    target_tokens = int(tok_lim * 0.85) if tok_lim > 0 else 1_700_000
    delta_tokens = max(0, target_tokens - existing_tok)
    delta_usd = round(max(0.0, target_usd - existing_usd), 4)
    if delta_tokens == 0 and delta_usd == 0.0:
        return
    in_tok = int(delta_tokens * 0.75)
    out_tok = max(0, delta_tokens - in_tok)
    db.record_api_usage(
        uid,
        workflow="sample_study_turn",
        model="gemini-4-neon-medium",
        input_tokens=in_tok,
        output_tokens=out_tok,
        cost_usd=delta_usd,
    )


def seed_study_sample(
    db: Database,
    cfg: Settings,
    user: dict[str, Any],
    scenario: str,
    _request: Request | None = None,
) -> dict[str, int]:
    """Seed one curated Study Studio scenario into the sample user's isolated workspace."""
    uid = str(user["id"])
    if scenario == "empty":
        return {"topics": 0}
    counts = _seed_rich_study_workspace(db, cfg, uid)
    if scenario == "near_cap":
        _seed_near_cap_usage(db, cfg, uid)
        counts["api_usage"] = 1
    return counts


def build_study_sample_provider(db: Database, cfg: Settings) -> SampleWorkspaceProvider:
    return SampleWorkspaceProvider(
        scenarios=STUDY_SAMPLE_SCENARIOS,
        default_scenario="rich",
        seed=lambda user, scenario, request=None: seed_study_sample(db, cfg, user, scenario, request),
        reset=lambda user, _request=None: reset_study_sample(db, cfg, user),
        has_data=lambda user, _request=None: has_study_sample_data(db, user),
    )
