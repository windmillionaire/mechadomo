"""Practice test JSON normalization, answer-key stripping, and weakness summarization."""

from __future__ import annotations

from typing import Any

from app.db import utc_now


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _clean_number(val: float) -> int | float:
    rounded = round(val, 2)
    return int(rounded) if rounded == int(rounded) else rounded


def normalize_test_data(raw: Any, *, test_number: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise TypeError("test.json must be a JSON object.")

    raw_questions = raw.get("questions")
    if not isinstance(raw_questions, list) or not raw_questions:
        raise ValueError("test.json must contain a non-empty 'questions' list.")

    questions: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_questions, start=1):
        if not isinstance(item, dict):
            continue
        qid = str(item.get("id") or f"q{idx}").strip() or f"q{idx}"
        if qid in seen_ids:
            qid = f"q{idx}"
        seen_ids.add(qid)

        qtype = str(item.get("type") or "free_response").strip().lower().replace("-", "_").replace(" ", "_")
        if qtype in {"mc", "mcq", "multiplechoice", "multiple_choice"}:
            qtype = "multiple_choice"
        elif qtype in {"short", "shortanswer", "short_answer", "numeric"}:
            qtype = "short_answer"
        else:
            qtype = "free_response"

        raw_choices = item.get("choices") or item.get("options") or []
        choices: list[dict[str, str]] = []
        if isinstance(raw_choices, list):
            for c_idx, ch in enumerate(raw_choices):
                letter = chr(ord("A") + c_idx) if c_idx < 26 else str(c_idx + 1)
                if isinstance(ch, dict):
                    cid = str(ch.get("id") or ch.get("label") or letter).strip() or letter
                    ctext = str(ch.get("text") or ch.get("value") or "").strip()
                    if ctext:
                        choices.append({"id": cid, "text": ctext})
                elif isinstance(ch, str) and ch.strip():
                    choices.append({"id": letter, "text": ch.strip()})

        if qtype == "multiple_choice" and not choices:
            qtype = "short_answer"

        pts = max(1.0, _safe_float(item.get("points"), 10.0))
        prompt = str(item.get("prompt") or item.get("question") or "").strip()
        if not prompt:
            continue

        entry: dict[str, Any] = {
            "id": qid,
            "type": qtype,
            "points": _clean_number(pts),
            "topic_tag": str(item.get("topic_tag") or item.get("topic") or "").strip()[:80],
            "prompt": prompt,
            "choices": choices,
            "answer_key": str(item.get("answer_key") or item.get("answer") or "").strip(),
            "rubric": str(item.get("rubric") or item.get("explanation") or "").strip(),
        }
        src_slug = str(item.get("source_test_slug") or "").strip()
        src_qid = str(item.get("source_question_id") or "").strip()[:64]
        if src_slug and src_qid:
            entry["source_test_slug"] = src_slug
            entry["source_question_id"] = src_qid
        questions.append(entry)

    if not questions:
        raise ValueError("test.json did not contain any valid questions.")

    title = str(raw.get("title") or f"Practice Test {test_number}").strip() or f"Practice Test {test_number}"
    instructions = str(
        raw.get("instructions")
        or "Type your answers or attach photos of handwritten work."
    ).strip()
    est_min = int(max(1, _safe_float(raw.get("estimated_minutes"), len(questions) * 3)))
    total_points = _clean_number(sum(float(q["points"]) for q in questions))

    return {
        "title": title,
        "instructions": instructions,
        "estimated_minutes": est_min,
        "total_points": total_points,
        "questions": questions,
    }


def normalize_results_data(raw: Any, test_data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise TypeError("results.json must be a JSON object.")

    raw_q = raw.get("questions")
    by_id: dict[str, dict[str, Any]] = {}
    if isinstance(raw_q, list):
        for entry in raw_q:
            if isinstance(entry, dict) and entry.get("id"):
                by_id[str(entry["id"])] = entry
    elif isinstance(raw_q, dict):
        for k, v in raw_q.items():
            if isinstance(v, dict):
                by_id[str(k)] = v

    normalized_questions: list[dict[str, Any]] = []
    earned_sum = 0.0
    total_sum = 0.0

    for q in test_data.get("questions") or []:
        qid = q["id"]
        max_pts = float(q.get("points") or 10.0)
        entry = by_id.get(qid) or {}
        earned = max(0.0, min(max_pts, _safe_float(entry.get("earned_points"), 0.0)))
        status = str(entry.get("status") or "").strip().lower()
        if status not in {"correct", "partial", "incorrect"}:
            if earned >= max_pts - 1e-6:
                status = "correct"
            elif earned > 0:
                status = "partial"
            else:
                status = "incorrect"

        earned_sum += earned
        total_sum += max_pts
        normalized_questions.append({
            "id": qid,
            "earned_points": _clean_number(earned),
            "max_points": _clean_number(max_pts),
            "status": status,
            "feedback": str(entry.get("feedback") or "").strip(),
            "solution": str(entry.get("solution") or q.get("rubric") or q.get("answer_key") or "").strip(),
        })

    total_points = total_sum if total_sum > 0 else max(1.0, _safe_float(raw.get("total_points"), 100.0))
    percent = round((earned_sum / total_points) * 100) if total_points > 0 else 0

    strengths = [str(s).strip() for s in (raw.get("strengths") or []) if str(s).strip()][:8]
    focus_areas = [str(s).strip() for s in (raw.get("focus_areas") or []) if str(s).strip()][:8]

    return {
        "graded_at": utc_now(),
        "earned_points": _clean_number(earned_sum),
        "total_points": _clean_number(total_points),
        "percent": percent,
        "summary": str(raw.get("summary") or "").strip(),
        "strengths": strengths,
        "focus_areas": focus_areas,
        "questions": normalized_questions,
    }


def strip_answer_keys(test_data: dict[str, Any]) -> dict[str, Any]:
    sanitized_questions = []
    for q in test_data.get("questions") or []:
        sanitized_questions.append({
            "id": q["id"],
            "type": q["type"],
            "points": q["points"],
            "topic_tag": q.get("topic_tag", ""),
            "prompt": q["prompt"],
            "choices": q.get("choices") or [],
        })
    return {
        "title": test_data.get("title", "Practice Test"),
        "instructions": test_data.get("instructions", ""),
        "estimated_minutes": test_data.get("estimated_minutes", 15),
        "total_points": test_data.get("total_points", 0),
        "questions": sanitized_questions,
    }


def summarize_test_weakness(
    test_data: dict[str, Any] | None,
    results: dict[str, Any] | None,
) -> tuple[list[str], dict[str, int], int | None]:
    """Return ``(focus_areas, missed_topic_tag_counts, missed_question_count)``."""
    if not isinstance(results, dict):
        return [], {}, None
    focus_areas = [str(s).strip() for s in (results.get("focus_areas") or []) if str(s).strip()][:8]
    tag_by_qid: dict[str, str] = {}
    if isinstance(test_data, dict):
        for q in test_data.get("questions") or []:
            if isinstance(q, dict) and q.get("id"):
                tag = str(q.get("topic_tag") or q.get("topic") or "").strip()[:80]
                if tag:
                    tag_by_qid[str(q["id"])] = tag

    missed_count = 0
    missed_tags: dict[str, int] = {}
    canonical_label: dict[str, str] = {}
    raw_q = results.get("questions")
    entries: list[tuple[str, dict[str, Any]]] = []
    if isinstance(raw_q, list):
        for item in raw_q:
            if isinstance(item, dict) and item.get("id"):
                entries.append((str(item["id"]), item))
    elif isinstance(raw_q, dict):
        for qid, item in raw_q.items():
            if isinstance(item, dict):
                entries.append((str(qid), item))

    for qid, entry in entries:
        status = str(entry.get("status") or "").strip().lower()
        if status == "correct":
            continue
        missed_count += 1
        tag = tag_by_qid.get(qid, "")
        if not tag:
            continue
        key = tag.lower()
        label = canonical_label.setdefault(key, tag)
        missed_tags[label] = missed_tags.get(label, 0) + 1

    return focus_areas, missed_tags, missed_count
