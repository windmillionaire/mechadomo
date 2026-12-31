"""Thin re-export of the shared FSRS-4.5 scheduler and diagnostics in ``toolbox_core.fsrs``."""

from __future__ import annotations

from toolbox_core.fsrs import (
    DECAY,
    DEFAULT_WEIGHTS,
    FACTOR,
    FSRS_SNAPSHOT_FIELDS,
    GRADE_LABELS,
    MAX_INTERVAL_DAYS,
    REQUEST_RETENTION,
    VALID_FSRS_STATES,
    extract_fsrs_snapshot,
    forecast_due_load,
    format_interval,
    is_leech,
    leitner_box,
    parse_iso_utc,
    preview_intervals,
    restore_fsrs_snapshot,
    schedule_review,
    to_iso_utc,
    utc_now_dt,
)

LEARN_LEECH_THRESHOLD = 3

__all__ = [
    "DECAY",
    "DEFAULT_WEIGHTS",
    "FACTOR",
    "FSRS_SNAPSHOT_FIELDS",
    "GRADE_LABELS",
    "LEARN_LEECH_THRESHOLD",
    "MAX_INTERVAL_DAYS",
    "REQUEST_RETENTION",
    "VALID_FSRS_STATES",
    "extract_fsrs_snapshot",
    "forecast_due_load",
    "format_interval",
    "is_leech",
    "leitner_box",
    "parse_iso_utc",
    "preview_intervals",
    "restore_fsrs_snapshot",
    "schedule_review",
    "to_iso_utc",
    "utc_now_dt",
]
