"""Pure-Python FSRS-4.5 spaced repetition scheduler shared across learning apps.

Grades:
  1 = Again (forgot / needs immediate retry)
  2 = Hard  (recalled with difficulty)
  3 = Good  (recalled comfortably)
  4 = Easy  (instant effortless recall)
"""

from __future__ import annotations

import json
import math
from bisect import bisect_right
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from toolbox_core.tz import local_day_bounds_utc, normalize_tz, zoneinfo_or_default

# FSRS-4.5 default 17 weights
DEFAULT_WEIGHTS: tuple[float, ...] = (
    0.4872,
    1.4003,
    3.7145,
    13.8206,
    5.1618,
    1.2298,
    0.8975,
    0.031,
    1.6474,
    0.1367,
    1.0461,
    2.1072,
    0.0793,
    0.3246,
    1.587,
    0.2272,
    2.8755,
)

DECAY = -0.5
FACTOR = 19.0 / 81.0
REQUEST_RETENTION = 0.90
MAX_INTERVAL_DAYS = 365.0

GRADE_LABELS: dict[int, str] = {
    1: "Again",
    2: "Hard",
    3: "Good",
    4: "Easy",
}

FSRS_SNAPSHOT_FIELDS: tuple[str, ...] = (
    "state",
    "stability",
    "difficulty",
    "reps",
    "lapses",
    "interval_days",
    "due_at",
    "last_reviewed_at",
)

VALID_FSRS_STATES: frozenset[str] = frozenset({"new", "learning", "review", "relearning"})


def _card_field(card: Any, key: str, default: Any = None) -> Any:
    """Read a field from a dict, sqlite3.Row, dataclass, or arbitrary object."""
    if card is None:
        return default
    if isinstance(card, Mapping):
        return card.get(key, default)
    keys_fn = getattr(card, "keys", None)
    if callable(keys_fn):
        try:
            keys = keys_fn()
            if key in keys:
                return card[key]
            return default
        except (TypeError, KeyError, IndexError):
            pass
    return getattr(card, key, default)


def utc_now_dt() -> datetime:
    return datetime.now(UTC)


def parse_iso_utc(raw: str | None) -> datetime | None:
    text = (raw or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def to_iso_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _clamp_difficulty(d: float) -> float:
    return max(1.0, min(10.0, d))


def _init_stability(grade: int, w: tuple[float, ...] = DEFAULT_WEIGHTS) -> float:
    return max(0.1, w[grade - 1])


def _init_difficulty(grade: int, w: tuple[float, ...] = DEFAULT_WEIGHTS) -> float:
    return _clamp_difficulty(w[4] - (grade - 3) * w[5])


def _retrievability(elapsed_days: float, stability: float) -> float:
    if stability <= 0:
        return 0.0
    if elapsed_days <= 0:
        return 1.0
    return (1.0 + FACTOR * elapsed_days / stability) ** DECAY


def _next_interval_days(stability: float, retention: float = REQUEST_RETENTION) -> float:
    interval = (stability / FACTOR) * (retention ** (1.0 / DECAY) - 1.0)
    return max(1.0, min(MAX_INTERVAL_DAYS, round(interval, 2)))


def _next_difficulty(d: float, grade: int, w: tuple[float, ...] = DEFAULT_WEIGHTS) -> float:
    next_d = d - w[6] * (grade - 3)
    # Mean reversion toward initial Good difficulty
    mean_d = _init_difficulty(3, w)
    return _clamp_difficulty(w[7] * mean_d + (1.0 - w[7]) * next_d)


def _next_recall_stability(
    d: float,
    s: float,
    r: float,
    grade: int,
    w: tuple[float, ...] = DEFAULT_WEIGHTS,
) -> float:
    hard_penalty = w[15] if grade == 2 else 1.0
    easy_bonus = w[16] if grade == 4 else 1.0
    inc = (
        math.exp(w[8])
        * (11.0 - d)
        * (s ** (-w[9]))
        * (math.exp((1.0 - r) * w[10]) - 1.0)
        * hard_penalty
        * easy_bonus
    )
    return max(0.1, s * (1.0 + inc))


def _next_forget_stability(
    d: float,
    s: float,
    r: float,
    w: tuple[float, ...] = DEFAULT_WEIGHTS,
) -> float:
    new_s = w[11] * (d ** (-w[12])) * (((s + 1.0) ** w[13]) - 1.0) * math.exp((1.0 - r) * w[14])
    return max(0.1, min(s, new_s))


def format_interval(days: float) -> str:
    if days < 1.0 / 24.0:
        mins = max(1, round(days * 24.0 * 60.0))
        return f"{mins}m"
    if days < 1.0:
        hrs = max(1, round(days * 24.0))
        return f"{hrs}h"
    if days < 14.0:
        d = max(1, round(days))
        return f"{d}d"
    if days < 60.0:
        wks = round(days / 7.0, 1)
        return f"{int(wks)}w" if wks == int(wks) else f"{wks}w"
    mos = round(days / 30.0, 1)
    return f"{int(mos)}mo" if mos == int(mos) else f"{mos}mo"


def schedule_review(
    card_state: dict[str, Any] | None,
    grade: int,
    *,
    now: datetime | None = None,
    retention: float = REQUEST_RETENTION,
) -> dict[str, Any]:
    """Compute the next FSRS-4.5 state and due timestamp for a review grade (1..4)."""
    if grade not in {1, 2, 3, 4}:
        raise ValueError("Grade must be 1 (Again), 2 (Hard), 3 (Good), or 4 (Easy).")

    ts = (now or utc_now_dt()).astimezone(UTC)
    cur = card_state or {}
    state = str(cur.get("state") or "new").strip().lower()
    stability = float(cur.get("stability") or 0.0)
    difficulty = float(cur.get("difficulty") or 0.0)
    reps = int(cur.get("reps") or 0)
    lapses = int(cur.get("lapses") or 0)
    last_reviewed = parse_iso_utc(cur.get("last_reviewed_at"))

    if state == "new" or reps == 0 or stability <= 0.0:
        new_s = _init_stability(grade)
        new_d = _init_difficulty(grade)
        if grade == 1:
            new_state = "learning"
            interval_days = 10.0 / (24.0 * 60.0)  # 10 min
            lapses += 1
        elif grade == 2:
            new_state = "learning"
            interval_days = 0.5  # 12 hours
        elif grade == 3:
            new_state = "review"
            interval_days = max(1.0, round(_next_interval_days(new_s, retention)))
        else:
            new_state = "review"
            interval_days = max(3.0, round(_next_interval_days(new_s, retention)))
        reps += 1
    else:
        elapsed_days = 0.0
        if last_reviewed is not None:
            elapsed_days = max(0.0, (ts - last_reviewed).total_seconds() / 86400.0)
        r = _retrievability(elapsed_days, stability)
        new_d = _next_difficulty(difficulty or _init_difficulty(3), grade)

        if grade == 1:
            new_s = _next_forget_stability(new_d, stability, r)
            new_state = "relearning"
            interval_days = 10.0 / (24.0 * 60.0)  # 10 min retry
            lapses += 1
            reps += 1
        else:
            new_s = _next_recall_stability(new_d, stability, r, grade)
            new_state = "review"
            raw_days = _next_interval_days(new_s, retention)
            if grade == 2:
                interval_days = max(1.0, round(raw_days * 0.8))
            elif grade == 4:
                interval_days = max(2.0, round(raw_days * 1.3))
            else:
                interval_days = max(1.0, round(raw_days))
            reps += 1

    due_dt = ts + timedelta(days=interval_days)
    return {
        "state": new_state,
        "stability": round(new_s, 4),
        "difficulty": round(new_d, 4),
        "reps": reps,
        "lapses": lapses,
        "interval_days": round(interval_days, 4),
        "interval_label": format_interval(interval_days),
        "last_reviewed_at": to_iso_utc(ts),
        "due_at": to_iso_utc(due_dt),
    }


def preview_intervals(
    card_state: dict[str, Any] | None,
    *,
    now: datetime | None = None,
) -> dict[str, str]:
    """Return next-interval label previews keyed by grade string ('1'..'4')."""
    ts = now or utc_now_dt()
    return {
        str(g): schedule_review(card_state, g, now=ts)["interval_label"]
        for g in (1, 2, 3, 4)
    }


def is_leech(lapses: int | None, threshold: int = 8) -> bool:
    """Return True when a card's lapse count meets or exceeds ``threshold`` (default 8)."""
    if lapses is None:
        return False
    return int(lapses) >= max(1, int(threshold))


def leitner_box(card: Any) -> int:
    """Map an FSRS card (dict, sqlite3.Row, or object) to a deterministic 1..5 Leitner box.

    - Box 1: New / unstudied (``state == 'new'`` or ``reps <= 0``)
    - Box 2: Learning / relearning, or short interval (``< 4d``)
    - Box 3: Reviewing (``4d <= interval < 21d``)
    - Box 4: Mature (``21d <= interval < 60d``)
    - Box 5: Mastered (``>= 60d``)
    """
    if card is None:
        return 1
    state = str(_card_field(card, "state") or "new").strip().lower() or "new"
    reps = int(_card_field(card, "reps") or 0)
    if state == "new" or reps <= 0:
        return 1
    if state in {"learning", "relearning"}:
        return 2
    interval_days = float(_card_field(card, "interval_days") or 0.0)
    stability = float(_card_field(card, "stability") or 0.0)
    effective_days = interval_days if interval_days > 0.0 else stability
    if effective_days < 4.0:
        return 2
    if effective_days < 21.0:
        return 3
    if effective_days < 60.0:
        return 4
    return 5


def _coerce_due_utc(raw: Any) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.replace(tzinfo=UTC) if raw.tzinfo is None else raw.astimezone(UTC)
    if isinstance(raw, str):
        return parse_iso_utc(raw)
    return None


def forecast_due_load(
    cards: Iterable[Any],
    tz_name: str | None = None,
    days: int = 7,
    *,
    now: datetime | None = None,
    include_suspended: bool = False,
) -> list[dict[str, Any]]:
    """Forecast daily due card counts over ``days`` local calendar days in ``tz_name``.

    Uses DST-safe ``toolbox_core.tz.local_day_bounds_utc`` boundaries. Cards due before
    today's local start roll into day 0 (``overdue`` counter + total ``count``).
    Suspended cards are excluded unless ``include_suspended=True``.
    """
    norm_tz = normalize_tz(tz_name)
    tz = zoneinfo_or_default(norm_tz)
    horizon = max(1, min(90, int(days)))

    ref = now or utc_now_dt()
    now_utc = ref.replace(tzinfo=UTC) if ref.tzinfo is None else ref.astimezone(UTC)
    today_local = now_utc.astimezone(tz).date()

    buckets: list[dict[str, Any]] = []
    starts: list[datetime] = []
    last_end_utc = now_utc
    for offset in range(horizon):
        day = today_local + timedelta(days=offset)
        day_start_utc, day_end_utc = local_day_bounds_utc(day, norm_tz)
        starts.append(day_start_utc)
        last_end_utc = day_end_utc
        buckets.append(
            {
                "date": day.isoformat(),
                "day_offset": offset,
                "day_label": "Today" if offset == 0 else day.strftime("%a"),
                "count": 0,
                "overdue": 0,
                "new": 0,
                "review": 0,
            }
        )

    day0_start_utc = starts[0]

    for card in cards:
        if not include_suspended and bool(_card_field(card, "suspended", False)):
            continue
        state = str(_card_field(card, "state") or "new").strip().lower() or "new"
        is_new = state == "new"
        due_dt = _coerce_due_utc(_card_field(card, "due_at"))

        if due_dt is None:
            if is_new:
                buckets[0]["count"] += 1
                buckets[0]["new"] += 1
            continue

        if due_dt < day0_start_utc:
            buckets[0]["count"] += 1
            buckets[0]["overdue"] += 1
            buckets[0]["new" if is_new else "review"] += 1
            continue

        if due_dt >= last_end_utc:
            continue

        idx = bisect_right(starts, due_dt) - 1
        if 0 <= idx < horizon:
            buckets[idx]["count"] += 1
            buckets[idx]["new" if is_new else "review"] += 1

    return buckets


def extract_fsrs_snapshot(card: Any) -> dict[str, Any]:
    """Extract an atomic, JSON-serializable 8-field FSRS snapshot for 1-step grade Undo."""
    state = str(_card_field(card, "state") or "new").strip().lower() or "new"
    if state not in VALID_FSRS_STATES:
        state = "new"
    raw_due = _card_field(card, "due_at")
    raw_last = _card_field(card, "last_reviewed_at")
    due_str = to_iso_utc(raw_due) if isinstance(raw_due, datetime) else str(raw_due or "")
    last_str = to_iso_utc(raw_last) if isinstance(raw_last, datetime) else str(raw_last or "")
    return {
        "state": state,
        "stability": float(_card_field(card, "stability") or 0.0),
        "difficulty": float(_card_field(card, "difficulty") or 0.0),
        "reps": int(_card_field(card, "reps") or 0),
        "lapses": int(_card_field(card, "lapses") or 0),
        "interval_days": float(_card_field(card, "interval_days") or 0.0),
        "due_at": due_str,
        "last_reviewed_at": last_str,
    }


def restore_fsrs_snapshot(
    snapshot: Mapping[str, Any] | str | None,
    *,
    card: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate and normalize a stored FSRS snapshot for atomic 1-step grade Undo.

    Accepts either a mapping or a JSON object string (such as ``review_logs.prev_state_json``).
    Raises ``ValueError`` on empty/malformed/legacy snapshots rather than overwriting card
    state with blank defaults. When ``card`` is provided, returns a non-mutating copy of
    ``card`` with the 8 FSRS fields restored.
    """
    if isinstance(snapshot, str):
        raw_str = snapshot.strip()
        if not raw_str:
            raise ValueError("FSRS snapshot JSON is empty.")
        try:
            parsed = json.loads(raw_str)
        except ValueError as exc:
            raise ValueError(f"Invalid FSRS snapshot JSON: {exc}") from exc
        if not isinstance(parsed, Mapping):
            raise ValueError("FSRS snapshot JSON must decode to an object.")
        data: Mapping[str, Any] = parsed
    elif isinstance(snapshot, Mapping):
        data = snapshot
    else:
        raise ValueError("FSRS snapshot must be a mapping or JSON object string.")

    if not data or "state" not in data:
        raise ValueError("FSRS snapshot is empty or missing required 'state' field.")

    state = str(data.get("state") or "").strip().lower()
    if state not in VALID_FSRS_STATES:
        raise ValueError(f"Invalid FSRS snapshot state: {state!r}")

    def _finite_nonneg_float(key: str) -> float:
        try:
            val = float(data.get(key) or 0.0)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid FSRS snapshot numeric field {key!r}.") from exc
        if not math.isfinite(val) or val < 0.0:
            raise ValueError(f"FSRS snapshot field {key!r} must be a finite non-negative number.")
        return val

    def _nonneg_int(key: str) -> int:
        raw_val = data.get(key)
        if isinstance(raw_val, bool):
            raise ValueError(f"Invalid FSRS snapshot integer field {key!r}.")
        try:
            val = int(raw_val or 0)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid FSRS snapshot integer field {key!r}.") from exc
        if val < 0:
            raise ValueError(f"FSRS snapshot field {key!r} must be >= 0.")
        return val

    raw_due = data.get("due_at")
    raw_last = data.get("last_reviewed_at")
    restored: dict[str, Any] = {
        "state": state,
        "stability": _finite_nonneg_float("stability"),
        "difficulty": _finite_nonneg_float("difficulty"),
        "reps": _nonneg_int("reps"),
        "lapses": _nonneg_int("lapses"),
        "interval_days": _finite_nonneg_float("interval_days"),
        "due_at": to_iso_utc(raw_due) if isinstance(raw_due, datetime) else str(raw_due or ""),
        "last_reviewed_at": to_iso_utc(raw_last) if isinstance(raw_last, datetime) else str(raw_last or ""),
    }

    if card is not None:
        merged = dict(card)
        merged.update(restored)
        return merged
    return restored


__all__ = [
    "DECAY",
    "DEFAULT_WEIGHTS",
    "FACTOR",
    "FSRS_SNAPSHOT_FIELDS",
    "GRADE_LABELS",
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
