"""Cross-app user preferences and thin-app override persistence (``~/.config/toolbox/suite_prefs.db``)."""

from __future__ import annotations

import contextlib
import json
import math
import os
import re
import sqlite3
import sys
import tempfile
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from toolbox_core.sqlite import Migration, SQLiteDatabase, ensure_columns, run_migrations
from toolbox_core.tz import validate_tz

VALID_TIMEZONE_MODES: frozenset[str] = frozenset({"auto", "pinned"})
VALID_UNITS: frozenset[str] = frozenset({"us", "metric"})
VALID_AI_TIERS: frozenset[str] = frozenset({"auto", "fast", "balanced", "deep"})
VALID_FILING_STATUSES: frozenset[str] = frozenset({"", "single", "mfj", "hoh", "mfs"})

MAX_HOME_CITY_LEN = 80
MAX_HOME_AREA_LEN = 80
MAX_SHARE_NAME_LEN = 40
MAX_SUITE_AI_NOTES_LEN = 2000
MAX_APP_AI_NOTES_LEN = 4000

_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_TIME_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_APP_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_DISALLOWED_SHARE_NAME_RE = re.compile(r"[\x00-\x1f\x7f<>]")

_BOOTSTRAP_PREF_KEYS: tuple[str, ...] = (
    "timezone_mode",
    "timezone",
    "units",
    "default_currency",
    "home_city",
    "home_area",
    "share_name",
    "ai_tier",
    "finance_defaults",
)


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _norm_email(email: str) -> str:
    clean = str(email or "").strip().lower()
    if not clean:
        raise ValueError("User email is required.")
    return clean


def _norm_app_key(app_key: str) -> str:
    clean = str(app_key or "").strip().lower()
    if not clean or not _APP_KEY_RE.match(clean):
        raise ValueError(f"Invalid app_key {app_key!r}.")
    return clean


def resolve_suite_prefs_db_path(data_dir: Path | str | None = None) -> Path:
    """Resolve the path to ``suite_prefs.db`` with strict pytest isolation.

    Priority:
    1. ``TOOLBOX_SUITE_PREFS_DB`` environment variable (when non-empty).
    2. When executing inside a pytest test (``PYTEST_CURRENT_TEST`` is set):
       ``<data_dir>/_pytest_suite_prefs.db`` if ``data_dir`` is given, else a
       process-scoped file in the system temp directory — NEVER the live user's
       ``~/.config/toolbox/suite_prefs.db``.
    3. When running under pytest collection (``"pytest" in sys.modules`` before
       ``PYTEST_CURRENT_TEST`` is set, e.g. module-level ``app = create_app()``):
       a process-scoped file in the system temp directory — touching neither
       ``~/.config/toolbox/suite_prefs.db`` nor a real app's ``data_dir``.
    4. Default ``~/.config/toolbox/suite_prefs.db``.
    """
    env_override = os.environ.get("TOOLBOX_SUITE_PREFS_DB", "").strip()
    if env_override:
        return Path(env_override).expanduser()
    if os.environ.get("PYTEST_CURRENT_TEST"):
        if data_dir is not None and str(data_dir).strip():
            return Path(data_dir).expanduser() / "_pytest_suite_prefs.db"
        return Path(tempfile.gettempdir()) / f"toolbox_pytest_suite_prefs_{os.getpid()}.db"
    if "pytest" in sys.modules:
        return Path(tempfile.gettempdir()) / f"toolbox_pytest_suite_prefs_{os.getpid()}.db"
    return Path.home() / ".config" / "toolbox" / "suite_prefs.db"


def resolve_settings_suite_prefs_db(settings: Any) -> Path:
    """Resolve ``suite_prefs.db`` path from a settings object (or fallback)."""
    raw = getattr(settings, "suite_prefs_db", None)
    if raw is not None and str(raw).strip():
        return Path(raw).expanduser()
    return resolve_suite_prefs_db_path(getattr(settings, "data_dir", None))


def default_finance_defaults() -> dict[str, Any]:
    """Return a fresh copy of default shared finance tax assumptions."""
    return {
        "filing_status": "",
        "marginal_tax_rate_pct": None,
        "ltcg_rate_pct": None,
        "stcg_rate_pct": None,
        "synced_from": "",
        "synced_at": "",
    }


def default_suite_prefs() -> dict[str, Any]:
    """Return a fresh copy of default Tier-1 cross-app suite preferences."""
    return {
        "timezone_mode": "auto",
        "timezone": "",
        "units": "us",
        "default_currency": "USD",
        "home_city": "",
        "home_area": "",
        "share_name": "",
        "ai_tier": "auto",
        "suite_ai_notes": "",
        "reminder_morning_time": "08:30",
        "reminder_evening_time": "20:30",
        "quiet_hours_start": "",
        "quiet_hours_end": "",
        "finance_defaults": default_finance_defaults(),
        "version": 1,
        "updated_at": "",
    }


def normalize_share_name(raw: Any, *, strict: bool = True) -> str:
    """Normalize and validate the optional public share attribution name."""
    if raw is None:
        return ""
    text = str(raw)
    if _DISALLOWED_SHARE_NAME_RE.search(text):
        if strict:
            raise ValueError("share_name must not contain control characters or angle brackets.")
        text = _DISALLOWED_SHARE_NAME_RE.sub(" ", text)
    cleaned = " ".join(text.split())
    if len(cleaned) > MAX_SHARE_NAME_LEN:
        if strict:
            raise ValueError(f"share_name must be at most {MAX_SHARE_NAME_LEN} characters.")
        cleaned = cleaned[:MAX_SHARE_NAME_LEN].rstrip()
    return cleaned


def default_bootstrap_prefs() -> dict[str, Any]:
    """Return a fresh copy of the compact bootstrap ``suite_prefs`` payload."""
    full = default_suite_prefs()
    return {k: full[k] for k in _BOOTSTRAP_PREF_KEYS}


def effective_suite_tz(prefs: Mapping[str, Any] | None) -> str | None:
    """Return the pinned IANA timezone from ``suite_prefs`` if pinned & valid, else ``None``."""
    if not isinstance(prefs, Mapping):
        return None
    if str(prefs.get("timezone_mode") or "auto").strip().lower() != "pinned":
        return None
    return validate_tz(str(prefs.get("timezone") or ""))


def _validate_pct_bound(raw: Any, *, field_name: str, low: float, high: float) -> float | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise ValueError(f"{field_name} must be a number between {low:g} and {high:g}.")
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be a number between {low:g} and {high:g}.") from exc
    if not math.isfinite(val) or val < low or val > high:
        raise ValueError(f"{field_name} must be between {low:g} and {high:g}.")
    return round(val, 4)


def normalize_finance_defaults(
    raw: Any,
    *,
    existing: Mapping[str, Any] | None = None,
    strict: bool = True,
) -> dict[str, Any]:
    """Normalize and validate the ``finance_defaults`` dict, merging onto ``existing`` when provided."""
    base = default_finance_defaults()
    if isinstance(existing, Mapping):
        for k in base:
            if k in existing:
                base[k] = existing[k]

    if raw is None:
        return base
    if not isinstance(raw, Mapping):
        if strict:
            raise ValueError("finance_defaults must be an object.")
        return base

    out = dict(base)
    if "filing_status" in raw:
        fs = str(raw["filing_status"] or "").strip().lower()
        if fs not in VALID_FILING_STATUSES:
            if strict:
                raise ValueError(
                    "filing_status must be one of: '', 'single', 'mfj', 'hoh', 'mfs'."
                )
        else:
            out["filing_status"] = fs

    for key, hi in (
        ("marginal_tax_rate_pct", 60.0),
        ("ltcg_rate_pct", 45.0),
        ("stcg_rate_pct", 60.0),
    ):
        if key in raw:
            try:
                out[key] = _validate_pct_bound(raw[key], field_name=key, low=0.0, high=hi)
            except ValueError:
                if strict:
                    raise

    for key in ("synced_from", "synced_at"):
        if key in raw:
            out[key] = str(raw[key] or "").strip()[:64]

    return out


def _validate_hhmm(raw: Any, *, field_name: str, allow_empty: bool = False) -> str:
    val = str(raw if raw is not None else "").strip()
    if not val:
        if allow_empty:
            return ""
        raise ValueError(f"{field_name} must be in HH:MM 24-hour format.")
    if not _TIME_HHMM_RE.match(val):
        raise ValueError(f"{field_name} must be in HH:MM 24-hour format (00:00-23:59).")
    return val


def _migrate_v1(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS suite_user_prefs (
            user_email TEXT PRIMARY KEY,
            timezone_mode TEXT NOT NULL DEFAULT 'auto',
            timezone TEXT NOT NULL DEFAULT '',
            units TEXT NOT NULL DEFAULT 'us',
            default_currency TEXT NOT NULL DEFAULT 'USD',
            home_city TEXT NOT NULL DEFAULT '',
            home_area TEXT NOT NULL DEFAULT '',
            ai_tier TEXT NOT NULL DEFAULT 'auto',
            suite_ai_notes TEXT NOT NULL DEFAULT '',
            reminder_morning_time TEXT NOT NULL DEFAULT '08:30',
            reminder_evening_time TEXT NOT NULL DEFAULT '20:30',
            quiet_hours_start TEXT NOT NULL DEFAULT '',
            quiet_hours_end TEXT NOT NULL DEFAULT '',
            finance_defaults_json TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS suite_app_overrides (
            user_email TEXT NOT NULL,
            app_key TEXT NOT NULL,
            prefs_json TEXT NOT NULL DEFAULT '{}',
            ai_notes TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL,
            PRIMARY KEY (user_email, app_key)
        );
        """
    )


def _migrate_v2(conn: sqlite3.Connection) -> None:
    ensure_columns(
        conn,
        "suite_user_prefs",
        {"share_name": "TEXT NOT NULL DEFAULT ''"},
    )


_MIGRATIONS: tuple[Migration, ...] = (
    Migration(version=1, name="initial_suite_prefs", up=_migrate_v1),
    Migration(version=2, name="add_share_name", up=_migrate_v2),
)


class SuitePrefsDB(SQLiteDatabase):
    """WAL-safe SQLite store for Tier-1 cross-app preferences and thin-app overrides."""

    def __init__(
        self,
        db_path: Path | str | None = None,
        *,
        data_dir: Path | str | None = None,
    ) -> None:
        target = (
            Path(db_path).expanduser()
            if db_path is not None
            else resolve_suite_prefs_db_path(data_dir)
        )
        parent = target.parent
        parent_existed = parent.exists()
        parent.mkdir(parents=True, exist_ok=True)
        default_dir = (Path.home() / ".config" / "toolbox").resolve()
        try:
            should_chmod_dir = (not parent_existed) or (parent.resolve() == default_dir)
        except OSError:
            should_chmod_dir = not parent_existed
        if should_chmod_dir:
            with contextlib.suppress(OSError):
                os.chmod(parent, 0o700)

        super().__init__(target, busy_timeout_ms=10_000)
        run_migrations(self, _MIGRATIONS)
        with contextlib.suppress(OSError):
            os.chmod(self.db_path, 0o600)

    def _row_to_prefs(self, row: sqlite3.Row | None) -> dict[str, Any]:
        if row is None:
            return default_suite_prefs()
        raw_fin: Any = {}
        try:
            parsed = json.loads(str(row["finance_defaults_json"] or "{}"))
            if isinstance(parsed, dict):
                raw_fin = parsed
        except ValueError:
            raw_fin = {}
        mode = str(row["timezone_mode"] or "auto").strip().lower()
        if mode not in VALID_TIMEZONE_MODES:
            mode = "auto"
        tz_val = "" if mode == "auto" else (validate_tz(str(row["timezone"] or "")) or "")
        row_keys = set(row.keys()) if hasattr(row, "keys") else set()
        raw_share_name = row["share_name"] if "share_name" in row_keys else ""
        return {
            "timezone_mode": mode,
            "timezone": tz_val,
            "units": str(row["units"] or "us"),
            "default_currency": str(row["default_currency"] or "USD"),
            "home_city": str(row["home_city"] or ""),
            "home_area": str(row["home_area"] or ""),
            "share_name": normalize_share_name(raw_share_name, strict=False),
            "ai_tier": str(row["ai_tier"] or "auto"),
            "suite_ai_notes": str(row["suite_ai_notes"] or ""),
            "reminder_morning_time": str(row["reminder_morning_time"] or "08:30"),
            "reminder_evening_time": str(row["reminder_evening_time"] or "20:30"),
            "quiet_hours_start": str(row["quiet_hours_start"] or ""),
            "quiet_hours_end": str(row["quiet_hours_end"] or ""),
            "finance_defaults": normalize_finance_defaults(raw_fin, strict=False),
            "version": int(row["version"] or 1),
            "updated_at": str(row["updated_at"] or ""),
        }

    def get_prefs(self, email: str) -> dict[str, Any]:
        """Return Tier-1 suite preferences for ``email`` (defaults when no row exists)."""
        norm = _norm_email(email)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM suite_user_prefs WHERE user_email = ?",
                (norm,),
            ).fetchone()
        return self._row_to_prefs(row)

    def get_bootstrap_prefs(self, email: str) -> dict[str, Any]:
        """Return the compact bootstrap preference subset for ``email``."""
        full = self.get_prefs(email)
        return {k: full[k] for k in _BOOTSTRAP_PREF_KEYS}

    def update_prefs(self, email: str, patch: Mapping[str, Any]) -> dict[str, Any]:
        """Validate and apply a partial preference patch, incrementing ``version`` atomically."""
        norm = _norm_email(email)
        if not isinstance(patch, Mapping):
            raise ValueError("Preference patch must be a mapping.")

        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM suite_user_prefs WHERE user_email = ?",
                (norm,),
            ).fetchone()
            cur = self._row_to_prefs(row)

            # Timezone mode & IANA timezone
            if "timezone_mode" in patch:
                mode = str(patch["timezone_mode"] or "").strip().lower()
                if mode not in VALID_TIMEZONE_MODES:
                    raise ValueError("timezone_mode must be 'auto' or 'pinned'.")
            else:
                mode = cur["timezone_mode"]

            if mode == "auto":
                tz_val = ""
            else:
                raw_tz = patch.get("timezone", cur["timezone"])
                valid_tz = validate_tz(str(raw_tz or ""))
                if not valid_tz:
                    raise ValueError(
                        "A valid IANA timezone is required when timezone_mode is 'pinned'."
                    )
                tz_val = valid_tz

            # Units
            if "units" in patch:
                units = str(patch["units"] or "").strip().lower()
                if units not in VALID_UNITS:
                    raise ValueError("units must be 'us' or 'metric'.")
            else:
                units = cur["units"]

            # Currency
            if "default_currency" in patch:
                currency = str(patch["default_currency"] or "").strip().upper()
                if not _CURRENCY_RE.match(currency):
                    raise ValueError(
                        "default_currency must be a 3-letter ISO 4217 code (e.g. 'USD')."
                    )
            else:
                currency = cur["default_currency"]

            # Home city & area
            if "home_city" in patch:
                home_city = str(patch["home_city"] if patch["home_city"] is not None else "").strip()
                if len(home_city) > MAX_HOME_CITY_LEN:
                    raise ValueError(f"home_city must be at most {MAX_HOME_CITY_LEN} characters.")
            else:
                home_city = cur["home_city"]

            if "home_area" in patch:
                home_area = str(patch["home_area"] if patch["home_area"] is not None else "").strip()
                if len(home_area) > MAX_HOME_AREA_LEN:
                    raise ValueError(f"home_area must be at most {MAX_HOME_AREA_LEN} characters.")
            else:
                home_area = cur["home_area"]

            # Public share attribution name
            if "share_name" in patch:
                share_name = normalize_share_name(patch["share_name"], strict=True)
            else:
                share_name = cur["share_name"]

            # AI tier
            if "ai_tier" in patch:
                ai_tier = str(patch["ai_tier"] or "").strip().lower()
                if ai_tier not in VALID_AI_TIERS:
                    raise ValueError("ai_tier must be one of: 'auto', 'fast', 'balanced', 'deep'.")
            else:
                ai_tier = cur["ai_tier"]

            # Suite AI notes
            if "suite_ai_notes" in patch:
                suite_ai_notes = str(
                    patch["suite_ai_notes"] if patch["suite_ai_notes"] is not None else ""
                ).strip()
                if len(suite_ai_notes) > MAX_SUITE_AI_NOTES_LEN:
                    raise ValueError(
                        f"suite_ai_notes must be at most {MAX_SUITE_AI_NOTES_LEN} characters."
                    )
            else:
                suite_ai_notes = cur["suite_ai_notes"]

            # Reminder default times & quiet hours
            if "reminder_morning_time" in patch:
                morning_time = _validate_hhmm(
                    patch["reminder_morning_time"], field_name="reminder_morning_time"
                )
            else:
                morning_time = cur["reminder_morning_time"]

            if "reminder_evening_time" in patch:
                evening_time = _validate_hhmm(
                    patch["reminder_evening_time"], field_name="reminder_evening_time"
                )
            else:
                evening_time = cur["reminder_evening_time"]

            if "quiet_hours_start" in patch:
                quiet_start = _validate_hhmm(
                    patch["quiet_hours_start"],
                    field_name="quiet_hours_start",
                    allow_empty=True,
                )
            else:
                quiet_start = cur["quiet_hours_start"]

            if "quiet_hours_end" in patch:
                quiet_end = _validate_hhmm(
                    patch["quiet_hours_end"],
                    field_name="quiet_hours_end",
                    allow_empty=True,
                )
            else:
                quiet_end = cur["quiet_hours_end"]

            # Finance defaults (merged onto existing)
            if "finance_defaults" in patch:
                finance_defaults = normalize_finance_defaults(
                    patch["finance_defaults"],
                    existing=cur["finance_defaults"],
                    strict=True,
                )
            else:
                finance_defaults = cur["finance_defaults"]

            now = _utc_now_iso()
            next_version = int(cur["version"]) + 1
            fin_json = json.dumps(finance_defaults, separators=(",", ":"), sort_keys=True)

            conn.execute(
                """
                INSERT INTO suite_user_prefs (
                    user_email, timezone_mode, timezone, units, default_currency,
                    home_city, home_area, share_name, ai_tier, suite_ai_notes,
                    reminder_morning_time, reminder_evening_time,
                    quiet_hours_start, quiet_hours_end,
                    finance_defaults_json, updated_at, version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_email) DO UPDATE SET
                    timezone_mode = excluded.timezone_mode,
                    timezone = excluded.timezone,
                    units = excluded.units,
                    default_currency = excluded.default_currency,
                    home_city = excluded.home_city,
                    home_area = excluded.home_area,
                    share_name = excluded.share_name,
                    ai_tier = excluded.ai_tier,
                    suite_ai_notes = excluded.suite_ai_notes,
                    reminder_morning_time = excluded.reminder_morning_time,
                    reminder_evening_time = excluded.reminder_evening_time,
                    quiet_hours_start = excluded.quiet_hours_start,
                    quiet_hours_end = excluded.quiet_hours_end,
                    finance_defaults_json = excluded.finance_defaults_json,
                    updated_at = excluded.updated_at,
                    version = excluded.version
                """,
                (
                    norm,
                    mode,
                    tz_val,
                    units,
                    currency,
                    home_city,
                    home_area,
                    share_name,
                    ai_tier,
                    suite_ai_notes,
                    morning_time,
                    evening_time,
                    quiet_start,
                    quiet_end,
                    fin_json,
                    now,
                    next_version,
                ),
            )
            saved = conn.execute(
                "SELECT * FROM suite_user_prefs WHERE user_email = ?",
                (norm,),
            ).fetchone()
            return self._row_to_prefs(saved)

    def get_app_override(self, email: str, app_key: str) -> dict[str, Any]:
        """Return thin-app override values and AI notes for ``(email, app_key)``."""
        norm_email = _norm_email(email)
        norm_app = _norm_app_key(app_key)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT prefs_json, ai_notes FROM suite_app_overrides WHERE user_email = ? AND app_key = ?",
                (norm_email, norm_app),
            ).fetchone()
        if row is None:
            return {"values": {}, "ai_notes": ""}
        try:
            parsed = json.loads(str(row["prefs_json"] or "{}"))
            values = dict(parsed) if isinstance(parsed, dict) else {}
        except ValueError:
            values = {}
        return {"values": values, "ai_notes": str(row["ai_notes"] or "")}

    def update_app_override(
        self,
        email: str,
        app_key: str,
        *,
        values: Mapping[str, Any] | None = None,
        ai_notes: str | None = None,
        merge_values: bool = True,
        max_ai_notes_length: int = MAX_APP_AI_NOTES_LEN,
    ) -> dict[str, Any]:
        """Update per-app override values and/or AI notes atomically."""
        norm_email = _norm_email(email)
        norm_app = _norm_app_key(app_key)

        if values is not None and not isinstance(values, Mapping):
            raise ValueError("App override values must be a mapping.")
        if ai_notes is not None:
            clean_notes = str(ai_notes).strip()
            if len(clean_notes) > max_ai_notes_length:
                raise ValueError(f"ai_notes must be at most {max_ai_notes_length} characters.")
        else:
            clean_notes = None

        with self.transaction() as conn:
            row = conn.execute(
                "SELECT prefs_json, ai_notes FROM suite_app_overrides WHERE user_email = ? AND app_key = ?",
                (norm_email, norm_app),
            ).fetchone()
            existing_vals: dict[str, Any] = {}
            existing_notes = ""
            if row is not None:
                try:
                    parsed = json.loads(str(row["prefs_json"] or "{}"))
                    if isinstance(parsed, dict):
                        existing_vals = dict(parsed)
                except ValueError:
                    existing_vals = {}
                existing_notes = str(row["ai_notes"] or "")

            if values is not None:
                new_vals = {**existing_vals, **dict(values)} if merge_values else dict(values)
            else:
                new_vals = existing_vals
            new_notes = clean_notes if clean_notes is not None else existing_notes
            now = _utc_now_iso()
            prefs_json = json.dumps(new_vals, separators=(",", ":"), sort_keys=True)

            conn.execute(
                """
                INSERT INTO suite_app_overrides (user_email, app_key, prefs_json, ai_notes, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_email, app_key) DO UPDATE SET
                    prefs_json = excluded.prefs_json,
                    ai_notes = excluded.ai_notes,
                    updated_at = excluded.updated_at
                """,
                (norm_email, norm_app, prefs_json, new_notes, now),
            )
        return {"values": new_vals, "ai_notes": new_notes}


__all__ = [
    "MAX_APP_AI_NOTES_LEN",
    "MAX_HOME_AREA_LEN",
    "MAX_HOME_CITY_LEN",
    "MAX_SHARE_NAME_LEN",
    "MAX_SUITE_AI_NOTES_LEN",
    "SuitePrefsDB",
    "VALID_AI_TIERS",
    "VALID_FILING_STATUSES",
    "VALID_TIMEZONE_MODES",
    "VALID_UNITS",
    "default_bootstrap_prefs",
    "default_finance_defaults",
    "default_suite_prefs",
    "effective_suite_tz",
    "normalize_finance_defaults",
    "normalize_share_name",
    "resolve_settings_suite_prefs_db",
    "resolve_suite_prefs_db_path",
]
