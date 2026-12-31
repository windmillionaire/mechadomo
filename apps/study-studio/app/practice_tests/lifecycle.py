"""Practice test HTML rendering, artifact persistence, retake creation, and grading lifecycle."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.db import utc_now
from app.practice_tests.normalize import (
    normalize_results_data,
    normalize_test_data,
    strip_answer_keys,
    summarize_test_weakness,
)
from app.practice_tests.prompts import (
    PRACTICE_TEST_KIND,
    next_practice_test_slug,
    test_number_from_slug,
)
from app.practice_tests.template import PRACTICE_TEST_HTML_TEMPLATE


def render_practice_test_html(
    *,
    slug: str,
    test_number: int,
    status: str,
    test_data: dict[str, Any],
    submission: dict[str, Any] | None = None,
    results: dict[str, Any] | None = None,
) -> str:
    include_keys = status == "graded" and results is not None
    payload = {
        "slug": slug,
        "testNumber": test_number,
        "status": status,
        "test": test_data if include_keys else strip_answer_keys(test_data),
        "submission": submission,
        "results": results if include_keys else None,
    }
    embedded_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    title_escaped = (
        str(test_data.get("title") or f"Practice Test {test_number}")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    return PRACTICE_TEST_HTML_TEMPLATE.replace("__TITLE__", title_escaped).replace(
        "__STATE_JSON__", embedded_json
    )


def _write_test_files(
    *,
    test_dir: Path,
    slug: str,
    test_number: int,
    status: str,
    test_data: dict[str, Any],
    submission: dict[str, Any] | None = None,
    results: dict[str, Any] | None = None,
) -> dict[str, Any]:
    q_count = len(test_data.get("questions") or [])
    total_pts = test_data.get("total_points", 0)
    focus_areas, missed_tags, missed_count = summarize_test_weakness(test_data, results)

    if status == "graded" and results is not None:
        summary = f"Score: {results['percent']}% ({results['earned_points']}/{results['total_points']}) · Graded"
    elif status == "grading":
        summary = f"{q_count} questions · Grading…"
    elif status == "grading_failed":
        summary = f"{q_count} questions · Grading Interrupted (retry available)"
    else:
        summary = f"{q_count} questions · {total_pts} pts · Ready"

    meta: dict[str, Any] = {
        "title": test_data["title"],
        "summary": summary,
        "kind": PRACTICE_TEST_KIND,
        "test_meta": {
            "slug": slug,
            "test_number": test_number,
            "status": status,
            "question_count": q_count,
            "total_points": total_pts,
            "earned_points": results["earned_points"] if results else None,
            "percent": results["percent"] if results else None,
            "focus_areas": focus_areas,
            "missed_tags": missed_tags,
            "missed_count": missed_count,
            "graded_at": results.get("graded_at") if results else None,
        },
    }
    (test_dir / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    html = render_practice_test_html(
        slug=slug,
        test_number=test_number,
        status=status,
        test_data=test_data,
        submission=submission,
        results=results,
    )
    (test_dir / "index.html").write_text(html, encoding="utf-8")
    return meta


def create_retake_test(
    topic_dir: Path,
    source_slug: str,
    *,
    mode: str = "missed",
) -> tuple[str, dict[str, Any]]:
    clean_mode = (mode or "missed").strip().lower()
    if clean_mode not in {"missed", "all"}:
        raise ValueError("Invalid retake mode. Use 'missed' or 'all'.")

    src_dir = topic_dir / "artifacts" / source_slug
    src_test_file = src_dir / "test.json"
    if not src_test_file.is_file():
        raise FileNotFoundError(f"Practice test '{source_slug}' not found.")

    src_num = test_number_from_slug(source_slug)
    src_test = normalize_test_data(
        json.loads(src_test_file.read_text(encoding="utf-8")),
        test_number=src_num,
    )

    src_questions = list(src_test.get("questions") or [])
    if clean_mode == "missed":
        src_res_file = src_dir / "results.json"
        if not src_res_file.is_file():
            raise ValueError("Practice test must be graded before retaking missed questions.")
        src_results = normalize_results_data(
            json.loads(src_res_file.read_text(encoding="utf-8")),
            src_test,
        )
        missed_ids = {
            str(q["id"])
            for q in (src_results.get("questions") or [])
            if q.get("status") != "correct"
        }
        selected = [q for q in src_questions if q["id"] in missed_ids]
        if not selected:
            raise ValueError("No missed questions to retake — you got 100% on this test.")
    else:
        selected = src_questions
        if not selected:
            raise ValueError("Source practice test has no questions.")

    new_slug, new_num = next_practice_test_slug(topic_dir)
    new_dir = topic_dir / "artifacts" / new_slug
    new_dir.mkdir(parents=True, exist_ok=True)

    raw_title = str(src_test.get("title") or f"Practice Test {src_num}").strip()
    stripped_title = re.sub(
        r"^(?:Practice\s+Test\s+\d+\s*[:—-]\s*)?(?:Retake(?:\s+Missed)?(?:\s*\(#\d+\))?\s*[—:-]\s*)*",
        "",
        raw_title,
        flags=re.IGNORECASE,
    ).strip()
    if clean_mode == "missed":
        new_title = (
            f"Practice Test {new_num}: Retake Missed — {stripped_title}"
            if stripped_title
            else f"Practice Test {new_num}: Retake Missed (#{src_num})"
        )
        instructions = (
            f"Retake of {len(selected)} missed question(s) "
            f"from Practice Test #{src_num}."
        )
    else:
        new_title = (
            f"Practice Test {new_num}: Retake — {stripped_title}"
            if stripped_title
            else f"Practice Test {new_num}: Retake (#{src_num})"
        )
        instructions = src_test.get("instructions") or "Answer each question below."

    ratio = len(selected) / max(1, len(src_questions))
    est_minutes = max(3, round(int(src_test.get("estimated_minutes") or 15) * ratio))

    retake_questions: list[dict[str, Any]] = []
    for idx, q in enumerate(selected, start=1):
        copied = dict(q)
        orig_qid = str(q.get("id") or f"q{idx}")
        copied["id"] = f"q{idx}"
        copied["source_test_slug"] = str(q.get("source_test_slug") or source_slug)
        copied["source_question_id"] = str(q.get("source_question_id") or orig_qid)
        if isinstance(q.get("choices"), list):
            copied["choices"] = [dict(c) for c in q["choices"]]
        retake_questions.append(copied)

    retake_payload = {
        "title": new_title,
        "instructions": instructions,
        "estimated_minutes": est_minutes,
        "questions": retake_questions,
    }
    (new_dir / "test.json").write_text(
        json.dumps(retake_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    meta = finalize_generated_test(topic_dir, new_slug, new_num)
    if meta is None:
        raise ValueError("Failed to finalize retake practice test.")
    return new_slug, meta


def finalize_generated_test(topic_dir: Path, slug: str, test_number: int) -> dict[str, Any] | None:
    test_dir = topic_dir / "artifacts" / slug
    test_file = test_dir / "test.json"
    if not test_file.is_file():
        return None
    try:
        raw = json.loads(test_file.read_text(encoding="utf-8"))
        normalized = normalize_test_data(raw, test_number=test_number)
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        return None
    test_file.write_text(json.dumps(normalized, indent=2, ensure_ascii=False), encoding="utf-8")
    return _write_test_files(
        test_dir=test_dir,
        slug=slug,
        test_number=test_number,
        status="ready",
        test_data=normalized,
    )


def save_submission_and_mark_grading(
    topic_dir: Path,
    slug: str,
    answers: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    test_dir = topic_dir / "artifacts" / slug
    test_file = test_dir / "test.json"
    if not test_file.is_file():
        raise FileNotFoundError(f"Practice test '{slug}' not found.")

    test_number = test_number_from_slug(slug)
    test_data = normalize_test_data(json.loads(test_file.read_text(encoding="utf-8")), test_number=test_number)
    submission = {
        "submitted_at": utc_now(),
        "answers": answers,
    }
    (test_dir / "submission.json").write_text(json.dumps(submission, indent=2, ensure_ascii=False), encoding="utf-8")
    _write_test_files(
        test_dir=test_dir,
        slug=slug,
        test_number=test_number,
        status="grading",
        test_data=test_data,
        submission=submission,
    )
    return test_data, submission


def load_test_and_submission(topic_dir: Path, slug: str) -> tuple[dict[str, Any], dict[str, Any]]:
    test_dir = topic_dir / "artifacts" / slug
    test_file = test_dir / "test.json"
    sub_file = test_dir / "submission.json"
    if not test_file.is_file():
        raise FileNotFoundError(f"Practice test '{slug}' not found.")
    if not sub_file.is_file():
        raise FileNotFoundError(f"No saved submission for '{slug}'.")
    test_number = test_number_from_slug(slug)
    test_data = normalize_test_data(json.loads(test_file.read_text(encoding="utf-8")), test_number=test_number)
    submission = json.loads(sub_file.read_text(encoding="utf-8"))
    _write_test_files(
        test_dir=test_dir,
        slug=slug,
        test_number=test_number,
        status="grading",
        test_data=test_data,
        submission=submission,
    )
    return test_data, submission


def finalize_graded_test(topic_dir: Path, slug: str) -> dict[str, Any] | None:
    test_dir = topic_dir / "artifacts" / slug
    test_file = test_dir / "test.json"
    sub_file = test_dir / "submission.json"
    res_file = test_dir / "results.json"
    if not test_file.is_file():
        return None
    test_number = test_number_from_slug(slug)
    try:
        test_data = normalize_test_data(json.loads(test_file.read_text(encoding="utf-8")), test_number=test_number)
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        return None

    submission: dict[str, Any] | None = None
    if sub_file.is_file():
        try:
            submission = json.loads(sub_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            submission = None

    if res_file.is_file():
        try:
            raw_res = json.loads(res_file.read_text(encoding="utf-8"))
            results = normalize_results_data(raw_res, test_data)
            res_file.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
            return _write_test_files(
                test_dir=test_dir,
                slug=slug,
                test_number=test_number,
                status="graded",
                test_data=test_data,
                submission=submission,
                results=results,
            )
        except (OSError, json.JSONDecodeError, ValueError):
            pass

    return _write_test_files(
        test_dir=test_dir,
        slug=slug,
        test_number=test_number,
        status="grading_failed",
        test_data=test_data,
        submission=submission,
        results=None,
    )


def render_existing_practice_test_html(test_dir: Path, slug: str) -> str | None:
    test_file = test_dir / "test.json"
    if not test_file.is_file():
        return None
    test_number = test_number_from_slug(slug)
    try:
        test_data = normalize_test_data(json.loads(test_file.read_text(encoding="utf-8")), test_number=test_number)
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        return None

    submission: dict[str, Any] | None = None
    sub_file = test_dir / "submission.json"
    if sub_file.is_file():
        try:
            submission = json.loads(sub_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            submission = None

    results: dict[str, Any] | None = None
    res_file = test_dir / "results.json"
    if res_file.is_file():
        try:
            results = normalize_results_data(json.loads(res_file.read_text(encoding="utf-8")), test_data)
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            results = None

    status = "ready"
    meta_file = test_dir / "meta.json"
    if meta_file.is_file():
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            tm = meta.get("test_meta") if isinstance(meta, dict) else None
            if isinstance(tm, dict) and tm.get("status") in {"ready", "grading", "graded", "grading_failed"}:
                status = str(tm["status"])
        except (OSError, json.JSONDecodeError):
            pass
    if results is not None:
        status = "graded"

    return render_practice_test_html(
        slug=slug,
        test_number=test_number,
        status=status,
        test_data=test_data,
        submission=submission,
        results=results,
    )


def load_practice_test_answer_key(topic_dir: Path, slug: str) -> dict[str, Any]:
    """Load structured answer keys and solutions for detachable paper-exam printing."""
    artifacts_root = (topic_dir / "artifacts").resolve()
    test_dir = (artifacts_root / slug).resolve()
    try:
        test_dir.relative_to(artifacts_root)
    except ValueError as exc:
        raise ValueError("Practice test path escapes artifacts directory.") from exc

    test_file = test_dir / "test.json"
    if not test_file.is_file() or test_file.is_symlink():
        raise FileNotFoundError(f"Practice test '{slug}' not found.")

    test_number = test_number_from_slug(slug)
    test_data = normalize_test_data(
        json.loads(test_file.read_text(encoding="utf-8")),
        test_number=test_number,
    )

    results_by_id: dict[str, dict[str, Any]] = {}
    res_file = test_dir / "results.json"
    if res_file.is_file() and not res_file.is_symlink():
        try:
            normalized_res = normalize_results_data(
                json.loads(res_file.read_text(encoding="utf-8")),
                test_data,
            )
            results_by_id = {
                str(entry["id"]): entry
                for entry in (normalized_res.get("questions") or [])
                if isinstance(entry, dict) and entry.get("id")
            }
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            results_by_id = {}

    key_questions: list[dict[str, Any]] = []
    for idx, q in enumerate(test_data.get("questions") or [], start=1):
        qid = str(q["id"])
        answer_key = str(q.get("answer_key") or "").strip()
        choice_text = ""
        if q.get("type") == "multiple_choice" and answer_key:
            for ch in q.get("choices") or []:
                if str(ch.get("id") or "").strip().upper() == answer_key.upper():
                    choice_text = str(ch.get("text") or "").strip()
                    break
        graded_entry = results_by_id.get(qid) or {}
        rubric = str(q.get("rubric") or "").strip()
        solution = str(graded_entry.get("solution") or rubric or answer_key).strip()
        key_questions.append({
            "id": qid,
            "number": idx,
            "type": q["type"],
            "points": q["points"],
            "topic_tag": str(q.get("topic_tag") or "").strip(),
            "answer_key": answer_key,
            "answer_choice_text": choice_text,
            "rubric": rubric,
            "solution": solution,
        })

    return {
        "slug": slug,
        "title": test_data["title"],
        "total_points": test_data["total_points"],
        "estimated_minutes": test_data["estimated_minutes"],
        "questions": key_questions,
    }
