"""Cross-test Error Log aggregation, zero-token drills, and auto-clear tracking."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.practice_tests.lifecycle import finalize_generated_test
from app.practice_tests.normalize import normalize_results_data, normalize_test_data
from app.practice_tests.prompts import (
    PRACTICE_TEST_SLUG_RE,
    is_valid_practice_test_slug,
    next_practice_test_slug,
    test_number_from_slug,
)

MAX_DRILL_QUESTIONS = 8

MISTAKE_CAUSE_LABELS: dict[str, str] = {
    "concept": "Concept Gap",
    "setup": "Setup / Method",
    "slip": "Sign / Arithmetic",
    "misread": "Misread Prompt",
}


def _iter_graded_test_dirs(topic_dir: Path) -> list[tuple[int, str, Path]]:
    artifacts_dir = topic_dir / "artifacts"
    if not artifacts_dir.is_dir():
        return []
    found: list[tuple[int, str, Path]] = []
    for child in artifacts_dir.iterdir():
        if not child.is_dir():
            continue
        m = PRACTICE_TEST_SLUG_RE.match(child.name)
        if not m:
            continue
        if (child / "test.json").is_file() and (child / "results.json").is_file():
            found.append((int(m.group(1)), child.name, child))
    found.sort(key=lambda item: item[0])
    return found


def _load_graded_test_bundle(
    test_dir: Path,
    slug: str,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]] | None:
    test_file = test_dir / "test.json"
    res_file = test_dir / "results.json"
    if not test_file.is_file() or not res_file.is_file():
        return None
    test_number = test_number_from_slug(slug)
    try:
        test_data = normalize_test_data(
            json.loads(test_file.read_text(encoding="utf-8")),
            test_number=test_number,
        )
        results = normalize_results_data(
            json.loads(res_file.read_text(encoding="utf-8")),
            test_data,
        )
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        return None

    submission: dict[str, Any] = {}
    sub_file = test_dir / "submission.json"
    if sub_file.is_file():
        try:
            loaded = json.loads(sub_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                submission = loaded
        except (OSError, json.JSONDecodeError):
            submission = {}
    return test_data, results, submission


def collect_topic_mistakes(
    topic_dir: Path,
    notes_map: dict[tuple[str, str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Aggregate all partial/incorrect questions across graded practice tests in ``topic_dir``."""
    notes = notes_map or {}
    graded_dirs = _iter_graded_test_dirs(topic_dir)
    entries: list[dict[str, Any]] = []
    seen_canonical: set[tuple[str, str]] = set()
    focus_areas_by_slug: dict[str, list[str]] = {}
    graded_test_count = 0

    for test_number, slug, test_dir in graded_dirs:
        bundle = _load_graded_test_bundle(test_dir, slug)
        if bundle is None:
            continue
        graded_test_count += 1
        test_data, results, submission = bundle
        focus_areas_by_slug[slug] = [
            str(area).strip()
            for area in (results.get("focus_areas") or [])
            if str(area).strip()
        ]
        questions = list(test_data.get("questions") or [])
        res_by_id = {str(r["id"]): r for r in (results.get("questions") or []) if isinstance(r, dict)}
        answers_map = submission.get("answers") if isinstance(submission.get("answers"), dict) else {}

        for q_idx, q in enumerate(questions, start=1):
            qid = str(q["id"])
            res_q = res_by_id.get(qid)
            if not res_q or res_q.get("status") == "correct":
                continue

            # Deduplicate retake/drill misses whose original source question is already tracked
            src_slug = str(q.get("source_test_slug") or "").strip()
            src_qid = str(q.get("source_question_id") or "").strip()
            if src_slug and src_qid and (src_slug, src_qid) in seen_canonical:
                continue

            canonical_key = (slug, qid)
            seen_canonical.add(canonical_key)

            note = notes.get(canonical_key) or {}
            cause = str(note.get("cause") or "")
            status = "cleared" if str(note.get("status") or "open") == "cleared" else "open"
            sub_raw = answers_map.get(qid) if isinstance(answers_map, dict) else None
            sub_ans = sub_raw if isinstance(sub_raw, dict) else {}
            photos = [str(p) for p in (sub_ans.get("photos") or []) if str(p).strip()]

            entries.append({
                "test_slug": slug,
                "test_number": test_number,
                "test_title": str(test_data.get("title") or f"Practice Test {test_number}"),
                "question_id": qid,
                "question_number": q_idx,
                "topic_tag": str(q.get("topic_tag") or ""),
                "question_type": str(q.get("type") or "free_response"),
                "prompt": str(q.get("prompt") or ""),
                "choices": list(q.get("choices") or []),
                "result_status": str(res_q.get("status") or "incorrect"),
                "earned_points": res_q.get("earned_points", 0),
                "max_points": res_q.get("max_points", q.get("points", 10)),
                "submitted": {
                    "choice": str(sub_ans.get("choice") or ""),
                    "text": str(sub_ans.get("text") or ""),
                    "photos": photos,
                },
                "feedback": str(res_q.get("feedback") or ""),
                "solution": str(res_q.get("solution") or ""),
                "graded_at": str(results.get("graded_at") or ""),
                "cause": cause,
                "prevention_note": str(note.get("prevention_note") or ""),
                "status": status,
                "cleared_by_slug": str(note.get("cleared_by_slug") or ""),
                "updated_at": str(note.get("updated_at") or ""),
            })

    # Present newest practice tests first, keeping natural question order within each test
    entries.sort(key=lambda item: (-int(item["test_number"]), int(item["question_number"])))

    open_items = [m for m in entries if m["status"] == "open"]
    cleared_items = [m for m in entries if m["status"] == "cleared"]

    def _count_causes(items: list[dict[str, Any]]) -> dict[str, int]:
        counts = {"concept": 0, "setup": 0, "slip": 0, "misread": 0, "unclassified": 0}
        for it in items:
            c = it.get("cause") or ""
            counts[c if c in MISTAKE_CAUSE_LABELS else "unclassified"] += 1
        return counts

    open_tag_counts: dict[str, int] = {}
    canonical_tag_label: dict[str, str] = {}
    open_tags_by_slug: dict[str, set[str]] = {}
    untagged_open_slugs: set[str] = set()

    for it in open_items:
        slug_key = str(it["test_slug"])
        raw_tag = str(it.get("topic_tag") or "").strip()
        if raw_tag:
            tkey = raw_tag.lower()
            label = canonical_tag_label.setdefault(tkey, raw_tag)
            open_tag_counts[label] = open_tag_counts.get(label, 0) + 1
            open_tags_by_slug.setdefault(slug_key, set()).add(tkey)
        else:
            untagged_open_slugs.add(slug_key)

    # Fall back to graded test focus_areas only while at least one untagged mistake on that test remains open
    for slug_key in sorted(untagged_open_slugs):
        seen_for_slug = open_tags_by_slug.get(slug_key, set())
        for raw_focus in focus_areas_by_slug.get(slug_key, ()):
            clean_focus = raw_focus.strip()
            if not clean_focus:
                continue
            fkey = clean_focus.lower()
            if fkey in seen_for_slug:
                continue
            seen_for_slug.add(fkey)
            label = canonical_tag_label.setdefault(fkey, clean_focus)
            open_tag_counts[label] = open_tag_counts.get(label, 0) + 1

    sorted_open_tag_counts = dict(
        sorted(open_tag_counts.items(), key=lambda kv: (-kv[1], kv[0].lower()))
    )

    open_rules = [
        {
            "test_slug": str(it["test_slug"]),
            "test_number": int(it["test_number"]),
            "question_id": str(it["question_id"]),
            "question_number": int(it["question_number"]),
            "topic_tag": str(it.get("topic_tag") or ""),
            "cause": str(it.get("cause") or ""),
            "prevention_note": str(it.get("prevention_note") or "").strip(),
        }
        for it in open_items
        if str(it.get("prevention_note") or "").strip()
    ]

    return {
        "mistakes": entries,
        "summary": {
            "total": len(entries),
            "open_count": len(open_items),
            "cleared_count": len(cleared_items),
            "graded_test_count": graded_test_count,
            "open_cause_counts": _count_causes(open_items),
            "cleared_cause_counts": _count_causes(cleared_items),
            "open_tag_counts": sorted_open_tag_counts,
            "open_rules": open_rules,
        },
    }


def find_graded_mistake_question(
    topic_dir: Path,
    test_slug: str,
    question_id: str,
) -> dict[str, Any] | None:
    """Return the matching question dict if ``(test_slug, question_id)`` exists in a graded test."""
    if not is_valid_practice_test_slug(test_slug):
        return None
    test_dir = topic_dir / "artifacts" / test_slug
    bundle = _load_graded_test_bundle(test_dir, test_slug)
    if bundle is None:
        return None
    test_data, results, _ = bundle
    res_ids = {str(r["id"]) for r in (results.get("questions") or []) if isinstance(r, dict)}
    for q in test_data.get("questions") or []:
        if str(q["id"]) == question_id and question_id in res_ids:
            return q
    return None


def create_mistakes_drill_test(
    topic_dir: Path,
    selected_pairs: list[tuple[str, str]],
    *,
    cause_filter: str = "",
    limit: int = MAX_DRILL_QUESTIONS,
) -> tuple[str, dict[str, Any], list[dict[str, str]]]:
    """Build a zero-token ready practice test directly from saved ``test.json`` files."""
    cap = max(1, min(MAX_DRILL_QUESTIONS, int(limit or MAX_DRILL_QUESTIONS)))
    loaded_tests: dict[str, dict[str, Any]] = {}
    drill_questions: list[dict[str, Any]] = []
    source_refs: list[dict[str, str]] = []
    seen_pairs: set[tuple[str, str]] = set()

    for raw_slug, raw_qid in selected_pairs:
        if len(drill_questions) >= cap:
            break
        slug = str(raw_slug or "").strip()
        qid = str(raw_qid or "").strip()
        if not is_valid_practice_test_slug(slug) or not qid or (slug, qid) in seen_pairs:
            continue
        if slug not in loaded_tests:
            test_file = topic_dir / "artifacts" / slug / "test.json"
            if not test_file.is_file():
                continue
            try:
                loaded_tests[slug] = normalize_test_data(
                    json.loads(test_file.read_text(encoding="utf-8")),
                    test_number=test_number_from_slug(slug),
                )
            except (OSError, json.JSONDecodeError, ValueError, TypeError):
                continue
        src_test = loaded_tests[slug]
        matched = next((q for q in src_test.get("questions") or [] if str(q["id"]) == qid), None)
        if not matched:
            continue
        seen_pairs.add((slug, qid))
        copied = dict(matched)
        copied["id"] = f"q{len(drill_questions) + 1}"
        copied["source_test_slug"] = slug
        copied["source_question_id"] = qid
        if isinstance(matched.get("choices"), list):
            copied["choices"] = [dict(c) for c in matched["choices"]]
        drill_questions.append(copied)
        source_refs.append({
            "test_slug": slug,
            "question_id": qid,
            "topic_tag": str(matched.get("topic_tag") or ""),
        })

    if not drill_questions:
        raise ValueError("No open mistakes available to drill.")

    new_slug, new_num = next_practice_test_slug(topic_dir)
    new_dir = topic_dir / "artifacts" / new_slug
    new_dir.mkdir(parents=True, exist_ok=True)

    cause_label = MISTAKE_CAUSE_LABELS.get((cause_filter or "").strip().lower(), "")
    title = (
        f"Practice Test {new_num}: Mistake Drill — {cause_label}"
        if cause_label
        else f"Practice Test {new_num}: Mistake Drill"
    )
    est_minutes = max(5, len(drill_questions) * 3)
    instructions = (
        f"Cross-test drill of {len(drill_questions)} open mistake"
        f"{'s' if len(drill_questions) != 1 else ''} from your Error Log. "
        "Correct answers automatically clear matching Error Log items."
    )
    payload = {
        "title": title,
        "instructions": instructions,
        "estimated_minutes": est_minutes,
        "questions": drill_questions,
    }
    (new_dir / "test.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    meta = finalize_generated_test(topic_dir, new_slug, new_num)
    if meta is None:
        raise ValueError("Failed to finalize mistake drill practice test.")
    return new_slug, meta, source_refs


def extract_cleared_mistake_sources(topic_dir: Path, slug: str) -> list[tuple[str, str]]:
    """Return ``(source_test_slug, source_question_id)`` pairs answered ``correct`` in graded ``slug``."""
    if not is_valid_practice_test_slug(slug):
        return []
    bundle = _load_graded_test_bundle(topic_dir / "artifacts" / slug, slug)
    if bundle is None:
        return []
    test_data, results, _ = bundle
    res_by_id = {str(r["id"]): r for r in (results.get("questions") or []) if isinstance(r, dict)}
    cleared: list[tuple[str, str]] = []
    for q in test_data.get("questions") or []:
        qid = str(q["id"])
        res_q = res_by_id.get(qid)
        if not res_q or res_q.get("status") != "correct":
            continue
        src_slug = str(q.get("source_test_slug") or "").strip()
        src_qid = str(q.get("source_question_id") or "").strip()
        if src_slug and src_qid and is_valid_practice_test_slug(src_slug):
            cleared.append((src_slug, src_qid))
    return cleared
