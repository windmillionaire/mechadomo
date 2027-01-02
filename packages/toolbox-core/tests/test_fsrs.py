"""Unit tests for toolbox_core.fsrs (FSRS-4.5 scheduler, leech, Leitner box, forecast & Undo snapshots)."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest

from toolbox_core.fsrs import (
    FSRS_SNAPSHOT_FIELDS,
    extract_fsrs_snapshot,
    forecast_due_load,
    format_interval,
    is_leech,
    leitner_box,
    preview_intervals,
    restore_fsrs_snapshot,
    schedule_review,
    to_iso_utc,
)


@dataclass
class _CardObj:
    state: str = "new"
    stability: float = 0.0
    difficulty: float = 0.0
    reps: int = 0
    lapses: int = 0
    interval_days: float = 0.0
    due_at: str = ""
    last_reviewed_at: str = ""
    suspended: bool = False


def test_is_leech_defaults_and_custom_thresholds() -> None:
    assert is_leech(None) is False
    assert is_leech(0) is False
    assert is_leech(7) is False
    assert is_leech(8) is True
    assert is_leech(12) is True

    # Language Lab & Learn use threshold=3 for early leech triage
    assert is_leech(2, threshold=3) is False
    assert is_leech(3, threshold=3) is True
    assert is_leech(5, threshold=3) is True

    # Guard against non-positive threshold making 0-lapse cards leeches
    assert is_leech(0, threshold=0) is False
    assert is_leech(1, threshold=0) is True
    assert is_leech(-2, threshold=1) is False


def test_leitner_box_deterministic_buckets_across_card_types() -> None:
    # Box 1: None, new, or reps == 0
    assert leitner_box(None) == 1
    assert leitner_box({}) == 1
    assert leitner_box({"state": "new", "reps": 0, "interval_days": 0.0}) == 1
    assert leitner_box(_CardObj(state="review", reps=0, interval_days=10.0)) == 1

    # Box 2: learning, relearning, or interval < 4d
    assert leitner_box({"state": "learning", "reps": 1, "interval_days": 0.5}) == 2
    assert leitner_box({"state": "relearning", "reps": 6, "interval_days": 0.01}) == 2
    assert leitner_box(_CardObj(state="review", reps=2, interval_days=3.9)) == 2

    # Box 3: reviewing (4d <= interval < 21d)
    assert leitner_box({"state": "review", "reps": 2, "interval_days": 4.0}) == 3
    assert leitner_box({"state": "review", "reps": 4, "interval_days": 20.9}) == 3

    # Box 4: mature (21d <= interval < 60d)
    assert leitner_box({"state": "review", "reps": 5, "interval_days": 21.0}) == 4
    assert leitner_box(_CardObj(state="review", reps=6, interval_days=59.5)) == 4

    # Box 5: mastered (>= 60d)
    assert leitner_box({"state": "review", "reps": 8, "interval_days": 60.0}) == 5
    assert leitner_box(_CardObj(state="review", reps=12, interval_days=180.0)) == 5

    # Falls back to stability when interval_days is 0 on a review card
    assert leitner_box({"state": "review", "reps": 4, "interval_days": 0.0, "stability": 25.0}) == 4

    # Handles sqlite3.Row seamlessly
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT 'review' AS state, 5 AS reps, 30.0 AS interval_days, 28.0 AS stability"
    ).fetchone()
    assert leitner_box(row) == 4
    conn.close()


def test_leitner_box_tracks_fsrs_progression_and_lapse_reset() -> None:
    now = datetime(2026, 4, 1, 12, 0, tzinfo=UTC)
    card = None
    assert leitner_box(card) == 1

    # Hard on new -> learning (0.5d) -> Box 2
    card = schedule_review(card, 2, now=now)
    assert leitner_box(card) == 2

    # Repeated Good reviews progress smoothly through Box 3 -> Box 4 -> Box 5
    boxes_seen = {leitner_box(card)}
    cur_t = now
    for _ in range(7):
        cur_t = cur_t + timedelta(days=max(1.0, float(card["interval_days"])))
        card = schedule_review(card, 3, now=cur_t)
        boxes_seen.add(leitner_box(card))
    assert {2, 3, 4, 5}.issubset(boxes_seen)
    assert leitner_box(card) == 5

    # Forgetting (Again) resets to relearning -> Box 2
    cur_t = cur_t + timedelta(days=10)
    lapsed = schedule_review(card, 1, now=cur_t)
    assert lapsed["state"] == "relearning"
    assert leitner_box(lapsed) == 2


def test_forecast_due_load_timezone_overdue_suspended_and_horizon() -> None:
    # 2026-06-15 03:30 UTC is 2026-06-14 20:30 in America/Los_Angeles (PDT, UTC-7)
    now = datetime(2026, 6, 15, 3, 30, tzinfo=UTC)

    cards = [
        # Overdue prior to 2026-06-14 00:00 PDT (2026-06-14 07:00 UTC)
        {"state": "review", "due_at": "2026-06-13T18:00:00Z"},
        # Due today in LA (2026-06-14 22:00 PDT == 2026-06-15 05:00 UTC) -> day 0 in LA, day 0 in UTC!
        {"state": "review", "due_at": "2026-06-15T05:00:00Z"},
        # Due tomorrow in LA (2026-06-15 01:00 PDT == 2026-06-15 08:00 UTC) -> day 1 in LA, day 0 in UTC!
        _CardObj(state="learning", due_at="2026-06-15T08:00:00Z"),
        # Unscheduled new card -> day 0 new
        {"state": "new", "due_at": ""},
        # Due in 3 days in LA (2026-06-17 12:00 PDT == 2026-06-17 19:00 UTC)
        {"state": "review", "due_at": "2026-06-17T19:00:00Z"},
        # Beyond 7-day window -> excluded
        {"state": "review", "due_at": "2026-06-25T19:00:00Z"},
        # Suspended card due today -> excluded by default
        {"state": "review", "due_at": "2026-06-14T15:00:00Z", "suspended": True},
        # Unscheduled review card with empty due_at -> skipped
        {"state": "review", "due_at": ""},
    ]

    la = forecast_due_load(cards, "America/Los_Angeles", days=7, now=now)
    assert len(la) == 7
    assert la[0] == {
        "date": "2026-06-14",
        "day_offset": 0,
        "day_label": "Today",
        "count": 3,
        "overdue": 1,
        "new": 1,
        "review": 2,
    }
    assert la[1] == {
        "date": "2026-06-15",
        "day_offset": 1,
        "day_label": "Mon",
        "count": 1,
        "overdue": 0,
        "new": 0,
        "review": 1,
    }
    assert la[2]["count"] == 0
    assert la[2]["day_label"] == "Tue"
    assert la[3] == {
        "date": "2026-06-17",
        "day_offset": 3,
        "day_label": "Wed",
        "count": 1,
        "overdue": 0,
        "new": 0,
        "review": 1,
    }
    assert sum(b["count"] for b in la) == 5

    # Including suspended cards picks up the suspended card on day 0
    la_with_susp = forecast_due_load(cards, "America/Los_Angeles", days=7, now=now, include_suspended=True)
    assert la_with_susp[0]["count"] == 4

    # In UTC, "today" is 2026-06-15, so 2026-06-15T05:00Z and 2026-06-15T08:00Z are BOTH day 0
    utc = forecast_due_load(cards, "UTC", days=5, now=now)
    assert len(utc) == 5
    assert utc[0]["date"] == "2026-06-15"
    assert utc[0]["count"] == 4  # overdue(1) + 05:00Z + 08:00Z + new("")
    assert utc[0]["overdue"] == 1


def test_forecast_due_load_handles_dst_transitions_cleanly() -> None:
    # America/New_York springs forward on 2026-03-08 (23-hour day: 05:00Z -> 04:00Z next day)
    now = datetime(2026, 3, 8, 12, 0, tzinfo=UTC)
    cards = [
        # 2026-03-08 23:30 EDT == 2026-03-09 03:30 UTC (still March 8 local!)
        {"state": "review", "due_at": "2026-03-09T03:30:00Z"},
        # 2026-03-09 00:30 EDT == 2026-03-09 04:30 UTC (March 9 local!)
        {"state": "review", "due_at": "2026-03-09T04:30:00Z"},
    ]
    res = forecast_due_load(cards, "America/New_York", days=3, now=now)
    assert res[0]["date"] == "2026-03-08" and res[0]["count"] == 1
    assert res[1]["date"] == "2026-03-09" and res[1]["count"] == 1
    assert res[2]["date"] == "2026-03-10" and res[2]["count"] == 0

    # Invalid timezone falls back safely to UTC
    fallback = forecast_due_load(cards, "Not/A_Timezone", days=2, now=now)
    assert fallback[0]["date"] == "2026-03-08"
    assert fallback[1]["date"] == "2026-03-09"
    assert fallback[1]["count"] == 2


def test_extract_and_restore_fsrs_snapshot_atomic_undo_roundtrip() -> None:
    now = datetime(2026, 5, 1, 9, 0, tzinfo=UTC)
    original_card = {
        "id": "crd_123",
        "front": "Bonjour",
        "back": "Hello",
        "state": "review",
        "stability": 12.3456,
        "difficulty": 4.82,
        "reps": 4,
        "lapses": 1,
        "interval_days": 11.0,
        "due_at": "2026-05-01T08:00:00Z",
        "last_reviewed_at": "2026-04-20T08:00:00Z",
    }

    snap = extract_fsrs_snapshot(original_card)
    assert tuple(snap.keys()) == FSRS_SNAPSHOT_FIELDS
    snap_json = json.dumps(snap)

    # Simulate an accidental "Again" tap (grade=1) overwriting FSRS state
    next_state = schedule_review(original_card, 1, now=now)
    mutated_card = {**original_card, **{k: next_state[k] for k in FSRS_SNAPSHOT_FIELDS}}
    assert mutated_card["state"] == "relearning"
    assert mutated_card["lapses"] == 2
    assert mutated_card["reps"] == 5

    # Atomic 1-step Undo from JSON string restores exact prior tuple without mutating input card
    restored_tuple = restore_fsrs_snapshot(snap_json)
    assert restored_tuple == snap

    restored_card = restore_fsrs_snapshot(snap_json, card=mutated_card)
    assert restored_card == original_card
    assert mutated_card["state"] == "relearning"  # original mutated dict untouched

    # Extract also works from object / dataclass & datetime fields
    obj = _CardObj(
        state="learning",
        stability=1.4,
        difficulty=5.2,
        reps=1,
        lapses=0,
        interval_days=0.5,
        due_at=to_iso_utc(now),
        last_reviewed_at=to_iso_utc(now - timedelta(hours=12)),
    )
    obj_snap = extract_fsrs_snapshot(obj)
    assert restore_fsrs_snapshot(obj_snap) == obj_snap

    # Also verifies formatting & preview helpers remain backward compatible
    assert format_interval(0.5) == "12h"
    assert set(preview_intervals(original_card, now=now).keys()) == {"1", "2", "3", "4"}


def test_restore_fsrs_snapshot_rejects_empty_legacy_and_corrupt_payloads() -> None:
    for bad in (
        None,
        "",
        "{}",
        "[]",
        "not-json",
        {},
        {"reps": 3},  # missing state
        {"state": "unknown"},
        {"state": "review", "reps": -1},
        {"state": "review", "reps": True},
        {"state": "review", "stability": float("nan")},
        {"state": "review", "interval_days": -2.0},
    ):
        with pytest.raises(ValueError):
            restore_fsrs_snapshot(bad)  # type: ignore[arg-type]
