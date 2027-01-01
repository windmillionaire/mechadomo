from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from toolbox_core.overrides import (
    DEFAULT_USER_NOTES_MARKER,
    load_custom_prompt,
    merge_managed_markdown,
)

DEFAULT_STUDY_LEVEL = "college"
DEFAULT_TUTOR_MODE = "explain"
MAX_TOPIC_USER_NOTES_CHARS = 8000
STUDY_STATE_FILENAME = "_study_state.json"

TUTOR_MODES: tuple[tuple[str, str], ...] = (
    ("explain", "Explain"),
    ("coach", "Coach"),
)

TUTOR_MODE_MAP: dict[str, str] = {key: label for key, label in TUTOR_MODES}

STUDY_LEVELS: tuple[tuple[str, str, str], ...] = (
    (
        "elementary",
        "Elementary",
        "Elementary school level (grades K–5). Use warm, clear, everyday language, short sentences, concrete hands-on examples, and step-by-step explanations before introducing abstract notation.",
    ),
    (
        "middle",
        "Jr High / Middle School",
        "Junior high / middle school level (grades 6–8). Build intuition first, define new terms clearly, use pre-algebraic and foundational scientific reasoning, and break multi-step problems into manageable pieces.",
    ),
    (
        "high_school",
        "High School",
        "High school level (grades 9–12, including Honors/AP when relevant). Use standard notation and structured derivations with clear conceptual explanations, without assuming university-level prerequisites.",
    ),
    (
        "college",
        "College",
        "College / undergraduate level. Use formal notation, rigorous step-by-step derivations, primary-source analysis, and Python-verified quantitative work at university exam standards.",
    ),
    (
        "graduate",
        "Grad / Research",
        "Graduate and research level. Engage directly with formal proofs, primary literature, methodological nuance, edge cases, and competing scholarly or technical frameworks without oversimplifying.",
    ),
)

STUDY_LEVEL_MAP: dict[str, tuple[str, str]] = {
    key: (label, guidance) for key, label, guidance in STUDY_LEVELS
}


def normalize_study_level(raw: str | None, *, default: str = DEFAULT_STUDY_LEVEL) -> str:
    key = (raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    if key in STUDY_LEVEL_MAP:
        return key
    return default if default in STUDY_LEVEL_MAP else DEFAULT_STUDY_LEVEL


def study_level_label(level: str | None) -> str:
    key = normalize_study_level(level)
    return STUDY_LEVEL_MAP[key][0]


def study_level_guidance(level: str | None) -> str:
    key = normalize_study_level(level)
    return STUDY_LEVEL_MAP[key][1]


def normalize_tutor_mode(raw: str | None, *, default: str = DEFAULT_TUTOR_MODE) -> str:
    key = (raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    if key in TUTOR_MODE_MAP:
        return key
    return default if default in TUTOR_MODE_MAP else DEFAULT_TUTOR_MODE


def tutor_mode_label(mode: str | None) -> str:
    key = normalize_tutor_mode(mode)
    return TUTOR_MODE_MAP[key]


TOPIC_AGENTS_MD = """# Study Studio Workspace Instructions

You are working inside a dedicated coursework and exam-prep topic workspace for a student. Match your vocabulary, pacing, depth, and examples to the topic's target level below.

## Tone and Rigor
- Be direct, clear, and intellectually respectful. Avoid filler, excessive praise, or generic chatbot phrasing.
- Show your reasoning clearly. When checking math, algebra, statistics, or data, run Python (`numpy`, `scipy`, `sympy`, `matplotlib`, `pandas`) to verify results instead of guessing.
- When consulting external references, cite concrete primary sources and distinguish verified facts from interpretation.

## Reviewing Uploaded Photos, Graded Tests, and PDFs
- Uploaded files live in `uploads/`. Always inspect newly attached files with `read_file` before answering.
- When reviewing a graded test, problem set, or handwritten work:
  1. Read every page/image carefully and transcribe what the student wrote vs. any grading marks.
  2. Diagnose the underlying conceptual gap — explain *why* the mistake happened, not just the final answer.
  3. Walk through the clean derivation step by step, then offer targeted follow-up practice on the exact concepts missed.

## Error Log & Pinned Notes
- `_study_state.json` (when present in the workspace root) contains the live SQLite snapshot of the student's **open** Error Log mistakes (`test_slug`, `question_id`, `topic_tag`, `cause`, `prevention_note`), cleared mistake count, and **pinned** explanations (`turn_number`, `turn_id`, `title`).
- Honor open vs. cleared status: prioritize open mistakes and reinforce the student's written Next-time rules; do not re-drill mistakes the student has already cleared unless asked.
- When the student is viewing the Error Log or Study Sheet, or asks about pinned explanations or recurring errors, consult `_study_state.json` as needed.

## Interactive Study Artifacts
- Whenever an interactive study helper will genuinely help understanding (e.g., graded-test error breakdown, worked-problem trainer, interactive concept visualizer, formula/cheat sheet, or printable study guide), create a self-contained HTML/CSS/JS artifact at:
  - `artifacts/<slug>/index.html`
  - `artifacts/<slug>/meta.json` with `{"title": "Short Title", "summary": "One-sentence summary", "kind": "test-review|formula-sheet|visualizer|study-guide|practice"}`
- Make artifacts responsive for both desktop and mobile screens, with clean readable typography and zero build steps required (you may load KaTeX from `https://cdn.jsdelivr.net` for math formatting; chat responses also render `$...$` and `$$...$$` LaTeX natively via KaTeX).
- You may reference topic uploads inside an artifact using relative paths (`../../uploads/<filename>`), e.g. displaying an uploaded exam photo beside annotated explanations.
- When introducing a new practice problem in chat while a visualizer is already open, clearly mention if it differs from the open graph (or give visualizers custom-input controls when helpful), and only rewrite the artifact HTML when an updated visual genuinely helps.
- To let a button inside an artifact ask a follow-up question in the main Study Studio chat, call:
  `window.parent.postMessage({ type: "study-studio:prompt", prompt: "Your follow-up question" }, "*");`
- To let the chat tutor see what the student is currently doing inside an interactive artifact (selected tab/preset, debounced slider values, quiz answers/score), emit a short plain-text summary (under ~300 chars) on load and on meaningful state changes:
  `window.parent.postMessage({ type: "study-studio:context", summary: "..." }, "*");`
  Study Studio automatically attaches the latest summary to the student's next chat message.
"""


def _summarize_turn_title(raw_prompt: str) -> str:
    for line in str(raw_prompt or "").splitlines():
        clean = " ".join(line.split()).strip()
        if clean:
            return clean[:120]
    return "Pinned explanation"


def build_study_state_snapshot(
    *,
    mistakes_data: dict[str, Any] | None = None,
    turns: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a compact JSON-serializable snapshot of Error Log state and pinned turns."""
    raw_mistakes = list((mistakes_data or {}).get("mistakes") or [])
    raw_summary = (mistakes_data or {}).get("summary") or {}

    open_mistakes: list[dict[str, Any]] = []
    cleared_mistakes: list[dict[str, Any]] = []
    for item in raw_mistakes:
        if not isinstance(item, dict):
            continue
        if str(item.get("status") or "open") == "cleared":
            cleared_mistakes.append({
                "test_slug": str(item.get("test_slug") or ""),
                "question_id": str(item.get("question_id") or ""),
                "topic_tag": str(item.get("topic_tag") or ""),
                "cleared_by_slug": str(item.get("cleared_by_slug") or ""),
            })
        else:
            open_mistakes.append({
                "test_slug": str(item.get("test_slug") or ""),
                "test_number": int(item.get("test_number") or 0),
                "question_id": str(item.get("question_id") or ""),
                "question_number": int(item.get("question_number") or 0),
                "topic_tag": str(item.get("topic_tag") or ""),
                "result_status": str(item.get("result_status") or "incorrect"),
                "cause": str(item.get("cause") or ""),
                "prevention_note": str(item.get("prevention_note") or "").strip(),
            })

    pinned_turns: list[dict[str, Any]] = []
    for idx, turn in enumerate(turns or [], start=1):
        if isinstance(turn, dict) and turn.get("is_pinned"):
            pinned_turns.append({
                "turn_id": str(turn.get("id") or ""),
                "turn_number": idx,
                "title": _summarize_turn_title(str(turn.get("user_prompt") or "")),
                "level": str(turn.get("level") or ""),
                "created_at": str(turn.get("created_at") or ""),
            })

    open_tag_counts = raw_summary.get("open_tag_counts")
    if not isinstance(open_tag_counts, dict):
        open_tag_counts = {}

    return {
        "open_mistakes": open_mistakes,
        "cleared_mistakes": cleared_mistakes,
        "pinned_turns": pinned_turns,
        "summary": {
            "open_count": len(open_mistakes),
            "cleared_count": len(cleared_mistakes),
            "open_tag_counts": open_tag_counts,
        },
    }


def _resolve_safe_study_state(topic_dir: Path) -> Path:
    resolved_topic = topic_dir.resolve()
    state_path = resolved_topic / STUDY_STATE_FILENAME
    if state_path.is_symlink():
        raise ValueError(f"Refusing to access symlinked {STUDY_STATE_FILENAME}.")
    resolved_state = state_path.resolve()
    try:
        resolved_state.relative_to(resolved_topic)
    except ValueError as exc:
        raise ValueError(f"{STUDY_STATE_FILENAME} escapes topic workspace.") from exc
    return state_path


def write_topic_study_state(
    topic_dir: Path,
    *,
    mistakes_data: dict[str, Any] | None = None,
    turns: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Write ``_study_state.json`` in ``topic_dir`` and return the snapshot dict."""
    snapshot = build_study_state_snapshot(mistakes_data=mistakes_data, turns=turns)
    state_path = _resolve_safe_study_state(topic_dir)
    serialized = json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n"
    existing = state_path.read_text(encoding="utf-8") if state_path.is_file() else None
    if existing != serialized:
        state_path.write_text(serialized, encoding="utf-8")
    return snapshot


def _read_study_state_snapshot(topic_dir: Path) -> dict[str, Any] | None:
    try:
        state_path = _resolve_safe_study_state(topic_dir)
    except ValueError:
        return None
    if not state_path.is_file():
        return None
    try:
        loaded = json.loads(state_path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _format_study_state_markdown(snapshot: dict[str, Any] | None) -> list[str]:
    if not isinstance(snapshot, dict):
        return []
    open_mistakes = [m for m in (snapshot.get("open_mistakes") or []) if isinstance(m, dict)]
    cleared_mistakes = [m for m in (snapshot.get("cleared_mistakes") or []) if isinstance(m, dict)]
    pinned_turns = [p for p in (snapshot.get("pinned_turns") or []) if isinstance(p, dict)]
    if not open_mistakes and not cleared_mistakes and not pinned_turns:
        return []

    lines: list[str] = ["", "## Current Study State"]
    if open_mistakes:
        lines.append(f"- Open Error Log items ({len(open_mistakes)}):")
        for m in open_mistakes[:10]:
            ref = f"Test #{m.get('test_number') or '?'} Q{m.get('question_number') or '?'} ({m.get('test_slug')}/{m.get('question_id')})"
            bits = [ref]
            if m.get("topic_tag"):
                bits.append(f"[{m['topic_tag']}]")
            if m.get("cause"):
                bits.append(f"cause: {m['cause']}")
            line = "  - " + " ".join(bits)
            if m.get("prevention_note"):
                line += f" — Next-time rule: \"{m['prevention_note']}\""
            lines.append(line)
        if len(open_mistakes) > 10:
            lines.append(f"  - …and {len(open_mistakes) - 10} more in `{STUDY_STATE_FILENAME}`")
    if cleared_mistakes:
        lines.append(
            f"- Cleared Error Log items: {len(cleared_mistakes)} "
            "(resolved — do not re-drill unless asked)"
        )
    if pinned_turns:
        lines.append(f"- Pinned Study Sheet explanations ({len(pinned_turns)}):")
        for p in pinned_turns[:10]:
            lines.append(f"  - Turn #{p.get('turn_number')} (`{p.get('turn_id')}`): {p.get('title')}")
        if len(pinned_turns) > 10:
            lines.append(f"  - …and {len(pinned_turns) - 10} more in `{STUDY_STATE_FILENAME}`")
    lines.append(f"- Live JSON snapshot: `{STUDY_STATE_FILENAME}`")
    return lines


def _render_agents_md(
    topic_title: str = "",
    topic_description: str = "",
    topic_level: str = DEFAULT_STUDY_LEVEL,
    *,
    topic_tutor_mode: str = DEFAULT_TUTOR_MODE,
    custom_prompt: str = "",
    study_snapshot: dict[str, Any] | None = None,
) -> str:
    title = " ".join((topic_title or "").split()).strip()
    desc = " ".join((topic_description or "").split()).strip()
    lvl_label = study_level_label(topic_level)
    lvl_guidance = study_level_guidance(topic_level)
    mode_key = normalize_tutor_mode(topic_tutor_mode)
    lines = ["", "## Current Topic"]
    if title:
        lines.append(f"- Title: {title}")
    lines.append(f"- Target level: {lvl_label} — {lvl_guidance}")
    if mode_key == "coach":
        lines.append(
            "- Tutor mode: Coach (Socratic) — diagnose the student's work or misconception, give a brief nudge, "
            "and ask ONE focused next-step question. Withhold the final answer until the student solves it, "
            "explicitly asks to reveal the solution, or asks for a worked twin with different numbers."
        )
    else:
        lines.append(
            "- Tutor mode: Explain (Direct) — provide clear, complete step-by-step explanations, derivations, "
            "and verified final answers directly without withholding the solution."
        )
    if desc:
        lines.append(f"- Focus / notes: {desc}")

    if mode_key == "coach":
        lines.extend([
            "",
            "## Coaching & Pacing (Coach Mode)",
            "- When walking a student through a practice problem, derivation, or check-for-understanding, ask **one** focused question at a time and stop to wait for their answer. Never stack a numbered multi-part questionnaire in a single turn.",
            "- Keep each coaching turn concise (a few sentences plus one clear prompt). Respond directly to what the student wrote; if they are stuck or off track, give a targeted hint instead of spoiling the answer, then move to the single next step.",
        ])

    lines.extend(_format_study_state_markdown(study_snapshot))

    rendered = TOPIC_AGENTS_MD.rstrip() + "\n" + "\n".join(lines) + "\n"
    clean_custom = (custom_prompt or "").strip()
    if clean_custom:
        rendered += f"\n## Custom User Instructions\n{clean_custom}\n"
    return rendered


def _resolve_safe_topic_dir(users_dir: Path, user_id: str, topic_id: str) -> Path:
    """Resolve a topic workspace directory strictly inside ``users_dir / user_id / topics``."""
    clean_uid = str(user_id or "").strip()
    clean_tid = str(topic_id or "").strip()
    if (
        not clean_uid
        or not clean_tid
        or "/" in clean_uid
        or "\\" in clean_uid
        or ".." in clean_uid
        or "/" in clean_tid
        or "\\" in clean_tid
        or ".." in clean_tid
        or clean_uid.startswith(".")
        or clean_tid.startswith(".")
    ):
        raise ValueError("Invalid topic workspace identifier.")
    topics_root = (users_dir / clean_uid / "topics").resolve()
    raw_topic_dir = topics_root / clean_tid
    if raw_topic_dir.is_symlink():
        raise ValueError("Topic workspace cannot be a symlink.")
    topic_dir = raw_topic_dir.resolve()
    try:
        topic_dir.relative_to(topics_root)
    except ValueError as exc:
        raise ValueError("Topic workspace escapes user topics root.") from exc
    if topic_dir == topics_root:
        raise ValueError("Invalid topic workspace path.")
    return topic_dir


def _resolve_safe_agents_md(topic_dir: Path) -> Path:
    """Return ``topic_dir / 'AGENTS.md'`` only when it is not a symlink and stays inside ``topic_dir``."""
    resolved_topic = topic_dir.resolve()
    agents_md = resolved_topic / "AGENTS.md"
    if agents_md.is_symlink():
        raise ValueError("Refusing to access symlinked AGENTS.md.")
    resolved_agents = agents_md.resolve()
    try:
        resolved_agents.relative_to(resolved_topic)
    except ValueError as exc:
        raise ValueError("AGENTS.md path escapes topic workspace.") from exc
    return agents_md


def extract_topic_user_notes(agents_md_text: str | None) -> str:
    """Extract only the user-editable notes block below ``<!-- toolbox:user-notes -->``."""
    if not agents_md_text or DEFAULT_USER_NOTES_MARKER not in agents_md_text:
        return ""
    tail = agents_md_text.split(DEFAULT_USER_NOTES_MARKER, 1)[1]
    normalized = tail.replace("\r\n", "\n").replace("\r", "\n")
    return normalized.lstrip("\n").rstrip()


def sanitize_topic_user_notes(raw_notes: str | None) -> str:
    """Normalize per-topic user notes while preventing marker injection and oversize writes."""
    if raw_notes is None:
        return ""
    if not isinstance(raw_notes, str):
        raise ValueError("Notes must be text.")
    cleaned = raw_notes.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    cleaned = cleaned.replace(DEFAULT_USER_NOTES_MARKER, "")
    cleaned = cleaned.lstrip("\n").rstrip()
    if len(cleaned) > MAX_TOPIC_USER_NOTES_CHARS:
        raise ValueError(f"Topic notes must be at most {MAX_TOPIC_USER_NOTES_CHARS:,} characters.")
    return cleaned


def ensure_topic_workspace(
    users_dir: Path,
    user_id: str,
    topic_id: str,
    *,
    topic_title: str = "",
    topic_description: str = "",
    topic_level: str = DEFAULT_STUDY_LEVEL,
    topic_tutor_mode: str = DEFAULT_TUTOR_MODE,
    data_dir: Path | None = None,
    study_snapshot: dict[str, Any] | None = None,
) -> Path:
    topic_dir = _resolve_safe_topic_dir(users_dir, user_id, topic_id)
    (topic_dir / "uploads").mkdir(parents=True, exist_ok=True)
    (topic_dir / "artifacts").mkdir(parents=True, exist_ok=True)
    effective_data_dir = data_dir if data_dir is not None else users_dir.parent
    custom_prompt = load_custom_prompt(effective_data_dir)
    effective_snapshot = (
        study_snapshot
        if study_snapshot is not None
        else _read_study_state_snapshot(topic_dir)
    )
    managed = _render_agents_md(
        topic_title,
        topic_description,
        topic_level,
        topic_tutor_mode=topic_tutor_mode,
        custom_prompt=custom_prompt,
        study_snapshot=effective_snapshot,
    )
    agents_md = _resolve_safe_agents_md(topic_dir)
    existing = agents_md.read_text(encoding="utf-8") if agents_md.exists() else None
    desired = merge_managed_markdown(existing, managed)
    if existing != desired:
        agents_md.write_text(desired, encoding="utf-8")
    return topic_dir


def read_topic_user_notes(
    users_dir: Path,
    user_id: str,
    topic_id: str,
    *,
    topic_title: str = "",
    topic_description: str = "",
    topic_level: str = DEFAULT_STUDY_LEVEL,
    topic_tutor_mode: str = DEFAULT_TUTOR_MODE,
    data_dir: Path | None = None,
) -> str:
    """Ensure the topic workspace exists and return only its ``<!-- toolbox:user-notes -->`` content."""
    topic_dir = ensure_topic_workspace(
        users_dir,
        user_id,
        topic_id,
        topic_title=topic_title,
        topic_description=topic_description,
        topic_level=topic_level,
        topic_tutor_mode=topic_tutor_mode,
        data_dir=data_dir,
    )
    agents_md = _resolve_safe_agents_md(topic_dir)
    if not agents_md.is_file():
        return ""
    return extract_topic_user_notes(agents_md.read_text(encoding="utf-8"))


def write_topic_user_notes(
    users_dir: Path,
    user_id: str,
    topic_id: str,
    notes: str,
    *,
    topic_title: str = "",
    topic_description: str = "",
    topic_level: str = DEFAULT_STUDY_LEVEL,
    topic_tutor_mode: str = DEFAULT_TUTOR_MODE,
    data_dir: Path | None = None,
) -> str:
    """Update only the ``<!-- toolbox:user-notes -->`` block in a topic's ``AGENTS.md``."""
    clean_notes = sanitize_topic_user_notes(notes)
    topic_dir = ensure_topic_workspace(
        users_dir,
        user_id,
        topic_id,
        topic_title=topic_title,
        topic_description=topic_description,
        topic_level=topic_level,
        topic_tutor_mode=topic_tutor_mode,
        data_dir=data_dir,
    )
    effective_data_dir = data_dir if data_dir is not None else users_dir.parent
    custom_prompt = load_custom_prompt(effective_data_dir)
    managed = _render_agents_md(
        topic_title,
        topic_description,
        topic_level,
        topic_tutor_mode=topic_tutor_mode,
        custom_prompt=custom_prompt,
        study_snapshot=_read_study_state_snapshot(topic_dir),
    )
    synthetic_existing = (
        f"{DEFAULT_USER_NOTES_MARKER}\n{clean_notes}\n"
        if clean_notes
        else f"{DEFAULT_USER_NOTES_MARKER}\n"
    )
    desired = merge_managed_markdown(synthetic_existing, managed)
    agents_md = _resolve_safe_agents_md(topic_dir)
    agents_md.write_text(desired, encoding="utf-8")
    return clean_notes


def build_turn_prompt(
    user_prompt: str,
    attachments: list[str],
    artifact_context: str = "",
    *,
    topic_title: str = "",
    topic_description: str = "",
    topic_level: str = "",
    level_changed: bool = False,
    tutor_mode: str = "",
    mode_changed: bool = False,
    custom_prompt: str = "",
) -> str:
    prefix_parts: list[str] = []
    clean_custom = (custom_prompt or "").strip()
    if clean_custom:
        prefix_parts.append(f"[Custom workspace instructions:\n{clean_custom}]")
    title = " ".join((topic_title or "").split()).strip()
    desc = " ".join((topic_description or "").split()).strip()
    if title or desc:
        topic_line = f"Topic: {title}" if title else "Topic"
        if topic_level:
            topic_line += f" — Level: {study_level_label(topic_level)}"
        if desc:
            topic_line += f" — Notes: {desc}"
        prefix_parts.append(f"[{topic_line}]")
    elif level_changed and topic_level:
        prefix_parts.append(
            f"[Target level updated to: {study_level_label(topic_level)} — "
            f"{study_level_guidance(topic_level)}]"
        )
    raw_mode = (tutor_mode or "").strip().lower()
    if mode_changed and raw_mode:
        norm_mode = normalize_tutor_mode(raw_mode)
        if norm_mode == "coach":
            prefix_parts.append(
                "[Tutor mode switched to: Coach — diagnose any error, ask one focused next-step question, "
                "and withhold the final answer until the student solves it or asks to reveal.]"
            )
        else:
            prefix_parts.append(
                "[Tutor mode switched to: Explain — provide complete step-by-step derivations and verified final answers directly.]"
            )
    elif raw_mode == "coach":
        prefix_parts.append(
            "[Tutor mode: Coach — diagnose any error, ask one focused next-step question, and withhold "
            "the final answer until the student solves it, asks for a worked twin with different numbers, or asks to reveal.]"
        )
    if attachments:
        listing = "\n".join(f"- uploads/{name}" for name in attachments)
        prefix_parts.append(
            f"[Attached files in this workspace — inspect them with read_file before answering:\n"
            f"{listing}]"
        )
    ctx = " ".join(artifact_context.split())[:600].strip()
    if ctx:
        prefix_parts.append(f"[Current study tool state: {ctx}]")
    if not prefix_parts:
        return user_prompt
    return "\n\n".join(prefix_parts) + f"\n\n{user_prompt}"
