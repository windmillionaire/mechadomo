"""Practice test constants, slug utilities, and generation/grading prompt builders."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.prompts import (
    DEFAULT_STUDY_LEVEL,
    STUDY_STATE_FILENAME,
    study_level_guidance,
    study_level_label,
)

PRACTICE_TEST_KIND = "practice-test"
PRACTICE_TEST_SLUG_RE = re.compile(r"^practice-test-(\d+)$")

DIFFICULTY_LABELS: dict[str, str] = {
    "match": "Match conversation & target level",
    "foundational": "Foundational (core concepts & confidence building)",
    "exam": "Exam-level (typical test/exam rigor for this target level)",
    "challenge": "Challenge (harder synthesis & stretch problems for this target level)",
}

QUESTION_MIX_LABELS: dict[str, str] = {
    "mixed": "Mixed (multiple choice, short answer, and free response/derivations)",
    "free_response": "Free response & step-by-step derivations (ideal for handwritten work)",
    "objective": "Multiple choice & concise short answer (quick self-check)",
}


def next_practice_test_slug(topic_dir: Path) -> tuple[str, int]:
    artifacts_dir = topic_dir / "artifacts"
    max_num = 0
    if artifacts_dir.is_dir():
        for child in artifacts_dir.iterdir():
            m = PRACTICE_TEST_SLUG_RE.match(child.name)
            if m:
                max_num = max(max_num, int(m.group(1)))
    num = max_num + 1
    return f"practice-test-{num}", num


def is_valid_practice_test_slug(slug: str) -> bool:
    return bool(PRACTICE_TEST_SLUG_RE.match(slug or ""))


def test_number_from_slug(slug: str) -> int:
    m = PRACTICE_TEST_SLUG_RE.match(slug or "")
    return int(m.group(1)) if m else 1


def list_prior_test_paths(topic_dir: Path, exclude_slug: str = "") -> list[str]:
    artifacts_dir = topic_dir / "artifacts"
    if not artifacts_dir.is_dir():
        return []
    found: list[tuple[int, str]] = []
    for child in artifacts_dir.iterdir():
        if child.name == exclude_slug or not child.is_dir():
            continue
        m = PRACTICE_TEST_SLUG_RE.match(child.name)
        if m and (child / "test.json").is_file():
            found.append((int(m.group(1)), child.name))
    found.sort(key=lambda item: item[0])
    return [name for _, name in found]


def build_generate_test_prompts(
    *,
    slug: str,
    test_number: int,
    question_count: int,
    difficulty: str,
    question_mix: str,
    focus: str,
    topic_title: str,
    topic_description: str,
    topic_level: str = DEFAULT_STUDY_LEVEL,
    is_first_turn: bool,
    prior_slugs: list[str],
    upload_filenames: list[str],
    open_mistakes: list[dict[str, Any]] | None = None,
    cleared_mistake_count: int = 0,
    pinned_turns: list[dict[str, Any]] | None = None,
) -> tuple[str, str]:
    diff_key = difficulty if difficulty in DIFFICULTY_LABELS else "match"
    mix_key = question_mix if question_mix in QUESTION_MIX_LABELS else "mixed"
    clean_focus = " ".join((focus or "").split()).strip()[:400]
    lvl_label = study_level_label(topic_level)
    lvl_guidance = study_level_guidance(topic_level)

    summary_bits = [f"{question_count} questions", lvl_label, diff_key]
    if mix_key != "mixed":
        summary_bits.append(mix_key.replace("_", " "))
    display_prompt = f"Generate Practice Test #{test_number} ({' · '.join(summary_bits)})"
    if clean_focus:
        display_prompt += f"\nFocus: {clean_focus}"

    prefix_parts: list[str] = []
    if is_first_turn and (topic_title or topic_description):
        t_line = f"Topic: {topic_title}" if topic_title else "Topic"
        t_line += f" — Level: {lvl_label}"
        if topic_description:
            t_line += f" — Notes: {topic_description}"
        prefix_parts.append(f"[{t_line}]")

    prior_note = ""
    if prior_slugs:
        paths = ", ".join(f"`artifacts/{s}/test.json` & `artifacts/{s}/results.json`" for s in prior_slugs[-5:])
        prior_note = (
            f"\n- Prior practice tests exist in this topic ({paths}). Inspect them so you do NOT repeat "
            f"previous questions; consult `{STUDY_STATE_FILENAME}` to see which mistakes are still OPEN vs. CLEARED."
        )

    state_notes: list[str] = []
    clean_open = [m for m in (open_mistakes or []) if isinstance(m, dict)]
    if clean_open:
        items_desc: list[str] = []
        for m in clean_open[:8]:
            ref = f"{m.get('test_slug')}/{m.get('question_id')}"
            tag = f" [{m['topic_tag']}]" if m.get("topic_tag") else ""
            cause = f" (cause: {m['cause']})" if m.get("cause") else ""
            rule = f' — student rule: "{m["prevention_note"]}"' if m.get("prevention_note") else ""
            items_desc.append(f"{ref}{tag}{cause}{rule}")
        state_notes.append(
            f"\n- Open Error Log items to prioritize ({len(clean_open)} open — full details in `{STUDY_STATE_FILENAME}`): "
            + "; ".join(items_desc)
        )
    elif cleared_mistake_count > 0:
        state_notes.append(
            f"\n- Error Log status: all {cleared_mistake_count} prior mistake(s) are CLEARED in `{STUDY_STATE_FILENAME}`. "
            "Do NOT re-drill already-cleared items; test fresh variations or deeper synthesis instead."
        )
    if cleared_mistake_count > 0 and clean_open:
        state_notes.append(
            f"\n- Note: {cleared_mistake_count} earlier mistake(s) are already CLEARED in `{STUDY_STATE_FILENAME}` — "
            "focus reinforcement on the OPEN items above rather than cleared ones."
        )

    clean_pinned = [p for p in (pinned_turns or []) if isinstance(p, dict)]
    if clean_pinned:
        pin_desc = "; ".join(
            f"Turn #{p.get('turn_number')}: {p.get('title')}"
            for p in clean_pinned[:6]
        )
        state_notes.append(
            f"\n- Pinned Study Sheet material ({len(clean_pinned)} pinned in `{STUDY_STATE_FILENAME}`): {pin_desc}."
        )
    study_state_note = "".join(state_notes)

    uploads_note = ""
    if upload_filenames:
        listed = ", ".join(f"`uploads/{name}`" for name in upload_filenames[:12])
        uploads_note = (
            f"\n- Uploaded study materials in this workspace: {listed}. "
            "Use `read_file` on relevant uploads if you have not already reviewed them."
        )

    focus_line = f"\n- Requested focus: {clean_focus}" if clean_focus else ""

    instructions = f"""Generate Practice Test #{test_number} for this topic based on our conversation and study materials.

Requirements:
- Target student level: {lvl_label} ({lvl_guidance})
- Question count: {question_count}
- Difficulty: {DIFFICULTY_LABELS[diff_key]}
- Question mix: {QUESTION_MIX_LABELS[mix_key]}{focus_line}{prior_note}{study_state_note}{uploads_note}
- For any math, numerical, algebraic, or quantitative questions, run Python to verify every calculation and answer key before writing the test.
- Write ONLY the JSON file `artifacts/{slug}/test.json` (do NOT create `artifacts/{slug}/index.html` or `meta.json` — Study Studio generates the interactive test UI automatically from `test.json`).
- Use `$...$` for inline LaTeX math and `$$...$$` for display math inside strings (remember to double-escape backslashes in JSON, e.g. `"$\\\\int x^2\\\\,dx$"`).

Required JSON schema for `artifacts/{slug}/test.json`:
```json
{{
  "title": "Practice Test {test_number}: Short Descriptive Title",
  "instructions": "Brief student-facing instructions (mention they can attach photos of handwritten work for free-response questions).",
  "estimated_minutes": {max(5, question_count * 3)},
  "questions": [
    {{
      "id": "q1",
      "type": "multiple_choice",
      "points": 10,
      "topic_tag": "concept name",
      "prompt": "Clear question text (supports Markdown and LaTeX).",
      "choices": [
        {{"id": "A", "text": "Option A"}},
        {{"id": "B", "text": "Option B"}},
        {{"id": "C", "text": "Option C"}},
        {{"id": "D", "text": "Option D"}}
      ],
      "answer_key": "A",
      "rubric": "Concise explanation of why A is correct and common traps."
    }},
    {{
      "id": "q2",
      "type": "short_answer",
      "points": 10,
      "topic_tag": "concept name",
      "prompt": "Question expecting a short final answer or expression.",
      "answer_key": "Expected answer",
      "rubric": "Key steps and acceptable equivalent forms."
    }},
    {{
      "id": "q3",
      "type": "free_response",
      "points": 20,
      "topic_tag": "concept name",
      "prompt": "Multi-step problem, explanation, or derivation.",
      "answer_key": "Final result",
      "rubric": "Point breakdown for partial credit."
    }}
  ]
}}
```

After writing `artifacts/{slug}/test.json`, reply concisely in chat (2-4 sentences): state what concepts the test covers, point out anything tailored to earlier discussion or missed items, and include a link `[Open Practice Test #{test_number}](file:///workspace/artifacts/{slug}/index.html)`. Do not spoil the answers in chat."""

    effective_prompt = "\n\n".join([*prefix_parts, instructions])
    return display_prompt, effective_prompt


def build_grade_test_prompts(
    *,
    slug: str,
    test_data: dict[str, Any],
    submission: dict[str, Any],
    attached_photos: list[str],
    is_retry: bool = False,
) -> tuple[str, str]:
    test_num = test_number_from_slug(slug)
    title = str(test_data.get("title") or f"Practice Test {test_num}")
    questions = test_data.get("questions") or []
    answers = submission.get("answers") or {}

    answered_count = 0
    for q in questions:
        qid = q["id"]
        ans = answers.get(qid) or {}
        if (ans.get("choice") or "").strip() or (ans.get("text") or "").strip() or (ans.get("photos") or []):
            answered_count += 1

    photo_note = f", {len(attached_photos)} photo(s) attached" if attached_photos else ""
    prefix_verb = "Retry grading for" if is_retry else "Submitted"
    display_prompt = (
        f"{prefix_verb} {title} ({answered_count}/{len(questions)} answered{photo_note})"
    )

    photo_instructions = ""
    if attached_photos:
        listed = "\n".join(f"- `uploads/{name}`" for name in attached_photos)
        photo_instructions = (
            "\n- The student attached handwritten work photo(s) for their answers:\n"
            f"{listed}\n"
            "  You MUST inspect every attached photo with `read_file` before grading those questions, "
            "carefully reading all steps shown in their handwriting."
        )

    effective_prompt = f"""Grade the student's submission for {title}.

Steps:
- Read `artifacts/{slug}/test.json` (questions, point values, answer keys, and rubrics) and `artifacts/{slug}/submission.json` (the student's choices, typed responses, and per-question photo filenames).{photo_instructions}
- For math, derivations, or quantitative work, verify calculations with Python rather than guessing.
- Award fair partial credit on short-answer and free-response questions based on conceptual correctness and intermediate steps. Diagnose *why* any error happened, not just that it was wrong.
- Write the graded results as valid JSON to `artifacts/{slug}/results.json` (do NOT overwrite `index.html` or `meta.json` — Study Studio updates the graded test view automatically).
- Use `$...$` and `$$...$$` for LaTeX math (double-escaped in JSON strings).

Required JSON schema for `artifacts/{slug}/results.json`:
```json
{{
  "earned_points": 34,
  "total_points": 40,
  "percent": 85,
  "summary": "2-3 sentence overall diagnostic summary of performance.",
  "strengths": ["Concept 1", "Concept 2"],
  "focus_areas": ["Specific gap to practice next"],
  "questions": [
    {{
      "id": "q1",
      "earned_points": 10,
      "max_points": 10,
      "status": "correct",
      "feedback": "Specific feedback addressing what the student wrote (or selected).",
      "solution": "Clean step-by-step worked solution."
    }}
  ]
}}
```
Use `status` values `"correct"`, `"partial"`, or `"incorrect"` for every question id in `test.json`.

After writing `artifacts/{slug}/results.json`, reply concisely in chat with:
1. Overall score (points & percentage) and a link `[View Graded {title}](file:///workspace/artifacts/{slug}/index.html)`.
2. A short bulleted summary of strengths and the main conceptual gaps to review next (do not dump raw JSON)."""

    return display_prompt, effective_prompt
