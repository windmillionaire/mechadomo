"""Health Tracker analytics package."""

from __future__ import annotations

from app.analytics.dashboard import build_doctor_summary, compute_dashboard
from app.analytics.interventions import (
    compute_correlations,
    compute_timeline_markers,
    compute_timeline_spans,
    evaluate_interventions,
)
from app.analytics.med_response import compute_med_response
from app.analytics.nudges import build_evening_push_rundown, compute_routine_and_nudges, format_due_med_names
from app.analytics.series import (
    ABSENCE_AUTO_RULES,
    METRIC_META,
    auto_detect_intervention_status,
    build_daily_series,
    classify_bp_aha,
    find_urgent_bp_alert,
)

__all__ = [
    "ABSENCE_AUTO_RULES",
    "METRIC_META",
    "auto_detect_intervention_status",
    "build_daily_series",
    "build_doctor_summary",
    "build_evening_push_rundown",
    "classify_bp_aha",
    "compute_correlations",
    "compute_dashboard",
    "compute_med_response",
    "compute_routine_and_nudges",
    "compute_timeline_markers",
    "compute_timeline_spans",
    "evaluate_interventions",
    "find_urgent_bp_alert",
    "format_due_med_names",
]
