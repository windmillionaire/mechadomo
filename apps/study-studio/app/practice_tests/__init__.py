"""Practice test generation, normalization, HTML rendering, retake, and grading package."""

from __future__ import annotations

from app.practice_tests.lifecycle import (
    create_retake_test,
    finalize_generated_test,
    finalize_graded_test,
    load_practice_test_answer_key,
    load_test_and_submission,
    render_existing_practice_test_html,
    render_practice_test_html,
    save_submission_and_mark_grading,
)
from app.practice_tests.mistakes import (
    MAX_DRILL_QUESTIONS,
    MISTAKE_CAUSE_LABELS,
    collect_topic_mistakes,
    create_mistakes_drill_test,
    extract_cleared_mistake_sources,
    find_graded_mistake_question,
)
from app.practice_tests.normalize import (
    normalize_results_data,
    normalize_test_data,
    strip_answer_keys,
    summarize_test_weakness,
)
from app.practice_tests.prompts import (
    DIFFICULTY_LABELS,
    PRACTICE_TEST_KIND,
    PRACTICE_TEST_SLUG_RE,
    QUESTION_MIX_LABELS,
    build_generate_test_prompts,
    build_grade_test_prompts,
    is_valid_practice_test_slug,
    list_prior_test_paths,
    next_practice_test_slug,
    test_number_from_slug,
)
from app.practice_tests.template import PRACTICE_TEST_HTML_TEMPLATE

__all__ = [
    "DIFFICULTY_LABELS",
    "MAX_DRILL_QUESTIONS",
    "MISTAKE_CAUSE_LABELS",
    "PRACTICE_TEST_HTML_TEMPLATE",
    "PRACTICE_TEST_KIND",
    "PRACTICE_TEST_SLUG_RE",
    "QUESTION_MIX_LABELS",
    "build_generate_test_prompts",
    "build_grade_test_prompts",
    "collect_topic_mistakes",
    "create_mistakes_drill_test",
    "create_retake_test",
    "extract_cleared_mistake_sources",
    "finalize_generated_test",
    "finalize_graded_test",
    "find_graded_mistake_question",
    "is_valid_practice_test_slug",
    "list_prior_test_paths",
    "load_practice_test_answer_key",
    "load_test_and_submission",
    "next_practice_test_slug",
    "normalize_results_data",
    "normalize_test_data",
    "render_existing_practice_test_html",
    "render_practice_test_html",
    "save_submission_and_mark_grading",
    "strip_answer_keys",
    "summarize_test_weakness",
    "test_number_from_slug",
]
