"""Declarative SQLite advisor thread, message, proposal, and usage persistence mixin."""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from toolbox_core.proposals import normalize_proposal

_IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]*$")

# (model_prefix, (input_usd_per_1m, output_usd_per_1m, cached_input_usd_per_1m))
# Longer/more-specific prefixes appear before shorter ones.
GEMINI_PRICING_PER_1M: tuple[tuple[str, tuple[float, float, float]], ...] = (
    ("gemini-4-carbon", (4.00, 20.00, 0.20)),
    ("gemini-4-neon", (3.00, 15.00, 0.15)),
    ("gemini-4-hydrogen", (1.50, 7.50, 0.075)),
    ("gemini-4-helium", (0.30, 1.50, 0.03)),
    ("gemini-helium", (0.30, 1.50, 0.03)),
    ("gemini-nano-banana-3", (2.00, 120.00, 0.20)),
    ("gemini-nano-banana-2", (0.50, 40.00, 0.05)),
    ("gemini-3-pro-image", (2.00, 120.00, 0.20)),
    ("gemini-3.1-flash-image", (0.50, 40.00, 0.05)),
    ("gemini-3.8-flash-lite-tts", (0.25, 5.00, 0.025)),
    ("gemini-3.8-flash-tts", (0.50, 10.00, 0.05)),
    ("gemini-3.8-flash", (1.50, 7.50, 0.15)),
    ("gemini-2.5-pro", (1.25, 10.00, 0.3125)),
    ("gemini-2.5-flash-image", (0.30, 30.00, 0.03)),
    ("gemini-2.5-flash", (0.30, 2.50, 0.03)),
)
DEFAULT_GEMINI_PRICING_PER_1M: tuple[float, float, float] = (1.50, 7.50, 0.075)


def _validate_ident(name: str, field_name: str) -> str:
    if not isinstance(name, str) or not _IDENT_RE.match(name):
        raise ValueError(
            f"AdvisorStoreConfig.{field_name} must match ^[a-z_][a-z0-9_]*$, got {name!r}."
        )
    return name


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def _loads_json(raw: Any, fallback: Any) -> Any:
    if not raw:
        return fallback
    if not isinstance(raw, str):
        return raw
    try:
        parsed = json.loads(raw)
    except ValueError:
        return fallback
    if isinstance(fallback, list) and not isinstance(parsed, list):
        return fallback
    if isinstance(fallback, dict) and not isinstance(parsed, dict):
        return fallback
    return parsed


def estimate_gemini_cost_usd(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cached_tokens: int = 0,
) -> float:
    """Estimate USD spend for a Gemini API call using shared per-1M-token model rates."""
    low = (model or "").strip().lower()
    in_rate, out_rate, cache_rate = DEFAULT_GEMINI_PRICING_PER_1M
    for prefix, rates in GEMINI_PRICING_PER_1M:
        if low.startswith(prefix) or prefix in low:
            in_rate, out_rate, cache_rate = rates
            break
    in_tok = max(0, int(input_tokens or 0))
    out_tok = max(0, int(output_tokens or 0))
    cache_tok = max(0, int(cached_tokens or 0))
    billable_in = max(0, in_tok - cache_tok)
    cost = (
        (billable_in / 1_000_000.0) * in_rate
        + (cache_tok / 1_000_000.0) * cache_rate
        + (out_tok / 1_000_000.0) * out_rate
    )
    return round(cost, 6)


@dataclass(frozen=True)
class AdvisorStoreConfig:
    """Declarative mapping onto existing or newly scaffolded advisor SQLite tables."""

    owner_col: str = "user_email"
    threads_table: str = "advisor_threads"
    messages_table: str = "advisor_messages"
    proposals_mode: Literal["table", "inline_json"] = "table"
    proposals_table: str | None = "advisor_proposals"
    proposals_col: str = "proposals_json"
    usage_table: str = "ai_usage"
    conversation_id_col: str = "conversation_id"
    steps_col: str = "steps_json"
    model_col: str | None = "model"
    message_has_owner_col: bool = True
    message_context_col: str | None = None
    message_usage_col: str | None = None
    message_extra_cols: tuple[str, ...] = ()
    proposal_action_col: str = "action"
    proposal_has_undo_col: bool = True
    proposal_has_meta_col: bool = True
    proposal_has_applied_result_col: bool = True
    proposal_has_applied_at_col: bool = True
    proposal_has_updated_at_col: bool = True
    proposal_has_envelope_col: bool = True
    proposal_extra_cols: tuple[str, ...] = ()
    default_thread_title: str = "AI Advisor"
    thread_extra_cols: tuple[str, ...] = ()
    usage_usd_col: str = "cost_usd"
    usage_has_workflow_col: bool = True
    usage_has_auth_mode_col: bool = True
    usage_has_cached_tokens_col: bool = True
    usage_has_total_tokens_col: bool = True
    usage_has_month_key_col: bool = False
    usage_filter_api_key_only: bool = False
    usage_extra_cols: tuple[str, ...] = ()
    include_message_count: bool = False
    normalize_owner_lower: bool | None = None

    def __post_init__(self) -> None:
        if self.proposals_mode not in {"table", "inline_json"}:
            raise ValueError(
                f"AdvisorStoreConfig.proposals_mode must be 'table' or 'inline_json', "
                f"got {self.proposals_mode!r}."
            )
        # Allow shorthand AdvisorStoreConfig(proposals_table=None) -> inline_json mode.
        if self.proposals_table is None and self.proposals_mode == "table":
            object.__setattr__(self, "proposals_mode", "inline_json")

        _validate_ident(self.owner_col, "owner_col")
        _validate_ident(self.threads_table, "threads_table")
        _validate_ident(self.messages_table, "messages_table")
        _validate_ident(self.usage_table, "usage_table")
        _validate_ident(self.conversation_id_col, "conversation_id_col")
        _validate_ident(self.steps_col, "steps_col")
        _validate_ident(self.proposals_col, "proposals_col")
        _validate_ident(self.proposal_action_col, "proposal_action_col")
        _validate_ident(self.usage_usd_col, "usage_usd_col")

        if self.proposals_mode == "table":
            if self.proposals_table is None:
                raise ValueError("AdvisorStoreConfig.proposals_table is required when proposals_mode='table'.")
            _validate_ident(self.proposals_table, "proposals_table")
        elif self.proposals_table is not None:
            _validate_ident(self.proposals_table, "proposals_table")

        if self.model_col is not None:
            _validate_ident(self.model_col, "model_col")
        if self.message_context_col is not None:
            _validate_ident(self.message_context_col, "message_context_col")
        if self.message_usage_col is not None:
            _validate_ident(self.message_usage_col, "message_usage_col")

        for field_name, cols in (
            ("thread_extra_cols", self.thread_extra_cols),
            ("message_extra_cols", self.message_extra_cols),
            ("proposal_extra_cols", self.proposal_extra_cols),
            ("usage_extra_cols", self.usage_extra_cols),
        ):
            seen: set[str] = set()
            for col in cols:
                _validate_ident(col, field_name)
                if col in seen:
                    raise ValueError(f"Duplicate column {col!r} in AdvisorStoreConfig.{field_name}.")
                seen.add(col)

    @property
    def should_lowercase_owner(self) -> bool:
        if self.normalize_owner_lower is not None:
            return bool(self.normalize_owner_lower)
        return self.owner_col == "user_email"


def build_advisor_schema_sql(config: AdvisorStoreConfig | None = None) -> str:
    """Generate ``CREATE TABLE IF NOT EXISTS`` DDL matching ``config`` (without WAL pragmas)."""
    cfg = config or AdvisorStoreConfig()
    default_title_sql = cfg.default_thread_title.replace("'", "''")

    # 1. Threads table
    thread_cols = [
        "id TEXT PRIMARY KEY",
        f"{cfg.owner_col} TEXT NOT NULL",
        f"title TEXT NOT NULL DEFAULT '{default_title_sql}'",
        f"{cfg.conversation_id_col} TEXT NOT NULL DEFAULT ''",
    ]
    for col in cfg.thread_extra_cols:
        thread_cols.append(f"{col} TEXT NOT NULL DEFAULT ''")
    thread_cols.extend(["created_at TEXT NOT NULL", "updated_at TEXT NOT NULL"])

    # 2. Messages table
    msg_cols = [
        "id TEXT PRIMARY KEY",
        f"thread_id TEXT NOT NULL REFERENCES {cfg.threads_table}(id) ON DELETE CASCADE",
    ]
    if cfg.message_has_owner_col:
        msg_cols.append(f"{cfg.owner_col} TEXT NOT NULL")
    msg_cols.extend(
        [
            "role TEXT NOT NULL",
            "content TEXT NOT NULL",
            f"{cfg.steps_col} TEXT NOT NULL DEFAULT '[]'",
        ]
    )
    if cfg.proposals_mode == "inline_json":
        msg_cols.append(f"{cfg.proposals_col} TEXT NOT NULL DEFAULT '[]'")
    if cfg.model_col is not None:
        msg_cols.append(f"{cfg.model_col} TEXT NOT NULL DEFAULT ''")
    if cfg.message_context_col is not None:
        msg_cols.append(f"{cfg.message_context_col} TEXT NOT NULL DEFAULT '{{}}'")
    if cfg.message_usage_col is not None:
        msg_cols.append(f"{cfg.message_usage_col} TEXT NOT NULL DEFAULT '{{}}'")
    for col in cfg.message_extra_cols:
        msg_cols.append(f"{col} TEXT NOT NULL DEFAULT ''")
    msg_cols.append("created_at TEXT NOT NULL")

    statements = [
        f"CREATE TABLE IF NOT EXISTS {cfg.threads_table} (\n    "
        + ",\n    ".join(thread_cols)
        + "\n);",
        f"CREATE INDEX IF NOT EXISTS idx_{cfg.threads_table}_owner_updated "
        f"ON {cfg.threads_table} ({cfg.owner_col}, updated_at DESC);",
        f"CREATE TABLE IF NOT EXISTS {cfg.messages_table} (\n    "
        + ",\n    ".join(msg_cols)
        + "\n);",
        f"CREATE INDEX IF NOT EXISTS idx_{cfg.messages_table}_thread_created "
        f"ON {cfg.messages_table} (thread_id, created_at ASC);",
    ]

    # 3. Optional normalized proposals table
    if cfg.proposals_mode == "table" and cfg.proposals_table is not None:
        prop_cols = [
            "id TEXT PRIMARY KEY",
            f"thread_id TEXT NOT NULL REFERENCES {cfg.threads_table}(id) ON DELETE CASCADE",
            f"message_id TEXT NOT NULL REFERENCES {cfg.messages_table}(id) ON DELETE CASCADE",
            f"{cfg.owner_col} TEXT NOT NULL",
        ]
        for col in cfg.proposal_extra_cols:
            prop_cols.append(f"{col} TEXT NOT NULL DEFAULT ''")
        prop_cols.extend(
            [
                f"{cfg.proposal_action_col} TEXT NOT NULL",
                "title TEXT NOT NULL",
                "summary TEXT NOT NULL DEFAULT ''",
                "payload_json TEXT NOT NULL DEFAULT '{}'",
                "status TEXT NOT NULL DEFAULT 'pending'",
            ]
        )
        if cfg.proposal_has_undo_col:
            prop_cols.append("undo_payload_json TEXT NOT NULL DEFAULT ''")
        if cfg.proposal_has_meta_col:
            prop_cols.append("meta_json TEXT NOT NULL DEFAULT '{}'")
        if cfg.proposal_has_applied_result_col:
            prop_cols.append("applied_result_json TEXT NOT NULL DEFAULT '{}'")
        if cfg.proposal_has_envelope_col:
            prop_cols.append("envelope_json TEXT NOT NULL DEFAULT '{}'")
        if cfg.proposal_has_applied_at_col:
            prop_cols.append("applied_at TEXT NOT NULL DEFAULT ''")
        prop_cols.append("created_at TEXT NOT NULL")
        if cfg.proposal_has_updated_at_col:
            prop_cols.append("updated_at TEXT NOT NULL DEFAULT ''")

        statements.append(
            f"CREATE TABLE IF NOT EXISTS {cfg.proposals_table} (\n    "
            + ",\n    ".join(prop_cols)
            + "\n);"
        )
        statements.append(
            f"CREATE INDEX IF NOT EXISTS idx_{cfg.proposals_table}_thread_created "
            f"ON {cfg.proposals_table} (thread_id, created_at ASC);"
        )
        statements.append(
            f"CREATE INDEX IF NOT EXISTS idx_{cfg.proposals_table}_message "
            f"ON {cfg.proposals_table} (message_id);"
        )

    # 4. Usage table
    usage_cols = [
        "id TEXT PRIMARY KEY",
        f"{cfg.owner_col} TEXT NOT NULL",
    ]
    if cfg.usage_has_workflow_col:
        usage_cols.append("workflow TEXT NOT NULL DEFAULT 'chat'")
    usage_cols.append("model TEXT NOT NULL DEFAULT ''")
    if cfg.usage_has_auth_mode_col:
        usage_cols.append("auth_mode TEXT NOT NULL DEFAULT 'api_key'")
    usage_cols.extend(
        [
            "input_tokens INTEGER NOT NULL DEFAULT 0",
            "output_tokens INTEGER NOT NULL DEFAULT 0",
        ]
    )
    if cfg.usage_has_cached_tokens_col:
        usage_cols.append("cached_tokens INTEGER NOT NULL DEFAULT 0")
    if cfg.usage_has_total_tokens_col:
        usage_cols.append("total_tokens INTEGER NOT NULL DEFAULT 0")
    usage_cols.append(f"{cfg.usage_usd_col} REAL NOT NULL DEFAULT 0.0")
    if cfg.usage_has_month_key_col:
        usage_cols.append("month_key TEXT NOT NULL DEFAULT ''")
    for col in cfg.usage_extra_cols:
        usage_cols.append(f"{col} TEXT NOT NULL DEFAULT ''")
    usage_cols.append("created_at TEXT NOT NULL")

    statements.append(
        f"CREATE TABLE IF NOT EXISTS {cfg.usage_table} (\n    "
        + ",\n    ".join(usage_cols)
        + "\n);"
    )
    statements.append(
        f"CREATE INDEX IF NOT EXISTS idx_{cfg.usage_table}_owner_created "
        f"ON {cfg.usage_table} ({cfg.owner_col}, created_at);"
    )

    return "\n\n".join(statements) + "\n"


def _normalize_auto_title(content: str, fallback: str) -> str:
    for line in (content or "").splitlines():
        cleaned = " ".join(line.strip().split())
        if cleaned:
            return cleaned[:64]
    cleaned = " ".join((content or "").strip().split())
    return cleaned[:64] if cleaned else fallback


class AdvisorStoreMixin:
    """Reusable SQLite advisor persistence mixin for ``SQLiteDatabase`` subclasses."""

    ADVISOR_STORE_CONFIG: AdvisorStoreConfig = AdvisorStoreConfig()

    if TYPE_CHECKING:
        def _connect(self) -> AbstractContextManager[sqlite3.Connection]: ...
        def transaction(self) -> AbstractContextManager[sqlite3.Connection]: ...

    def _advisor_cfg(self) -> AdvisorStoreConfig:
        return self.ADVISOR_STORE_CONFIG

    @property
    def owner_column(self) -> str:
        return self._advisor_cfg().owner_col

    def _norm_owner(self, owner: str) -> str:
        clean = str(owner or "").strip()
        if self._advisor_cfg().should_lowercase_owner:
            return clean.lower()
        return clean

    def _hydrate_thread_row(self, row: sqlite3.Row) -> dict[str, Any]:
        cfg = self._advisor_cfg()
        d = dict(row)
        conv_val = str(d.get(cfg.conversation_id_col) or "")
        d["conversation_id"] = conv_val
        if cfg.include_message_count and "message_count" in d:
            d["message_count"] = int(d["message_count"] or 0)
        return d

    def _hydrate_proposal_row(self, row: sqlite3.Row) -> dict[str, Any]:
        cfg = self._advisor_cfg()
        d = dict(row)
        base: dict[str, Any] = {}
        if cfg.proposal_has_envelope_col and d.get("envelope_json"):
            parsed_env = _loads_json(d.get("envelope_json"), {})
            if isinstance(parsed_env, dict):
                base.update(parsed_env)

        action = str(d.get(cfg.proposal_action_col) or base.get("action") or "").strip()
        payload = _loads_json(d.get("payload_json"), base.get("payload") or {})
        meta: dict[str, Any] = {}
        if isinstance(base.get("meta"), dict):
            meta.update(base["meta"])
        if cfg.proposal_has_meta_col and d.get("meta_json"):
            parsed_meta = _loads_json(d.get("meta_json"), {})
            if isinstance(parsed_meta, dict):
                meta.update(parsed_meta)

        applied_result: dict[str, Any] | None = None
        if cfg.proposal_has_applied_result_col and d.get("applied_result_json"):
            parsed_res = _loads_json(d.get("applied_result_json"), {})
            if isinstance(parsed_res, dict) and parsed_res:
                applied_result = parsed_res

        undo_payload: dict[str, Any] | None = base.get("undo_payload") if isinstance(base.get("undo_payload"), dict) else None
        if cfg.proposal_has_undo_col:
            raw_undo = d.get("undo_payload_json")
            if raw_undo not in (None, "", "null"):
                parsed_undo = _loads_json(raw_undo, None)
                undo_payload = parsed_undo if isinstance(parsed_undo, dict) else None
            elif raw_undo in ("", "null"):
                undo_payload = None

        applied_at_raw = d.get("applied_at") if cfg.proposal_has_applied_at_col else base.get("applied_at")
        applied_at = str(applied_at_raw).strip() if applied_at_raw else None

        out: dict[str, Any] = {
            "id": str(d["id"]),
            "title": str(d.get("title") or base.get("title") or action),
            "action": action,
            "summary": str(d.get("summary") or base.get("summary") or ""),
            "payload": payload if isinstance(payload, dict) else {},
            "undo_payload": undo_payload,
            "status": str(d.get("status") or base.get("status") or "pending"),
            "applied_at": applied_at,
            "meta": meta,
            "thread_id": str(d.get("thread_id") or ""),
            "message_id": str(d.get("message_id") or ""),
            "created_at": str(d.get("created_at") or ""),
        }
        if cfg.proposal_action_col != "action":
            out[cfg.proposal_action_col] = action
        if applied_result is not None:
            out["applied_result"] = applied_result
        for col in cfg.proposal_extra_cols:
            if col in d:
                out[col] = d[col]
        return out

    def _hydrate_message_row(
        self,
        row: sqlite3.Row,
        *,
        proposals: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        cfg = self._advisor_cfg()
        d = dict(row)
        trace = _loads_json(d.pop(cfg.steps_col, "[]"), [])
        if cfg.proposals_mode == "inline_json":
            inline_props = _loads_json(d.pop(cfg.proposals_col, "[]"), [])
            msg_props = [dict(p) for p in inline_props if isinstance(p, dict)]
        else:
            d.pop(cfg.proposals_col, None)
            msg_props = list(proposals or [])

        model_val = ""
        if cfg.model_col is not None:
            model_val = str(d.get(cfg.model_col) or "")
            d["model"] = model_val
        else:
            d.setdefault("model", "")

        if cfg.message_context_col is not None and cfg.message_context_col in d:
            d["context"] = _loads_json(d.pop(cfg.message_context_col, "{}"), {})
        if cfg.message_usage_col is not None and cfg.message_usage_col in d:
            d["usage"] = _loads_json(d.pop(cfg.message_usage_col, "{}"), {})

        d["steps"] = trace
        d["tool_trace"] = trace
        d["proposals"] = msg_props
        return d

    # ── Threads ──────────────────────────────────────────────────────────────

    def _thread_select_sql(self, *, where_sql: str, extra_tail: str = "") -> str:
        cfg = self._advisor_cfg()
        if cfg.include_message_count:
            return (
                f"SELECT t.*, "
                f"(SELECT COUNT(*) FROM {cfg.messages_table} m WHERE m.thread_id = t.id) AS message_count "
                f"FROM {cfg.threads_table} t WHERE {where_sql}{extra_tail}"
            )
        return f"SELECT t.* FROM {cfg.threads_table} t WHERE {where_sql}{extra_tail}"

    def _get_thread_in_conn(
        self,
        conn: sqlite3.Connection,
        norm_owner: str,
        thread_id: str,
    ) -> dict[str, Any] | None:
        cfg = self._advisor_cfg()
        sql = self._thread_select_sql(where_sql=f"t.id = ? AND t.{cfg.owner_col} = ?")
        row = conn.execute(sql, (thread_id, norm_owner)).fetchone()
        return self._hydrate_thread_row(row) if row is not None else None

    def get_thread(self, owner: str, thread_id: str) -> dict[str, Any] | None:
        """Pure read lookup for a thread owned by ``owner``; never creates rows."""
        tid = str(thread_id or "").strip()
        if not tid:
            return None
        norm_owner = self._norm_owner(owner)
        with self._connect() as conn:
            return self._get_thread_in_conn(conn, norm_owner, tid)

    def create_thread(
        self,
        owner: str,
        *,
        title: str | None = None,
        thread_id: str | None = None,
        conversation_id: str = "",
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Atomically insert and return a new advisor thread."""
        cfg = self._advisor_cfg()
        norm_owner = self._norm_owner(owner)
        tid = str(thread_id or "").strip() or _new_id("thr")
        clean_title = (str(title).strip()[:120] if title is not None else "") or cfg.default_thread_title
        clean_conv = str(conversation_id or "").strip()
        now = _utc_now_iso()

        extra_vals: dict[str, Any] = {}
        if extra:
            allowed_extra = set(cfg.thread_extra_cols)
            for k, v in extra.items():
                if k not in allowed_extra:
                    raise ValueError(f"Unknown thread extra column {k!r} (allowed: {sorted(allowed_extra)}).")
                extra_vals[k] = v

        cols = ["id", cfg.owner_col, "title", cfg.conversation_id_col]
        vals: list[Any] = [tid, norm_owner, clean_title, clean_conv]
        for col in cfg.thread_extra_cols:
            if col in extra_vals:
                cols.append(col)
                vals.append(extra_vals[col])
        cols.extend(["created_at", "updated_at"])
        vals.extend([now, now])

        placeholders = ", ".join("?" for _ in cols)
        col_sql = ", ".join(cols)
        with self.transaction() as conn:
            conn.execute(
                f"INSERT INTO {cfg.threads_table} ({col_sql}) VALUES ({placeholders})",
                vals,
            )
            created = self._get_thread_in_conn(conn, norm_owner, tid)
            assert created is not None
            return created

    def get_or_create_thread(
        self,
        owner: str,
        thread_id: str | None = None,
        *,
        title: str | None = None,
        extra: Mapping[str, Any] | None = None,
        reuse_latest: bool = False,
    ) -> dict[str, Any]:
        """Atomically fetch an existing owned thread or create a fresh one on write/stream."""
        cfg = self._advisor_cfg()
        norm_owner = self._norm_owner(owner)
        tid = str(thread_id or "").strip()
        with self.transaction() as conn:
            if tid:
                found = self._get_thread_in_conn(conn, norm_owner, tid)
                if found is not None:
                    return found
            elif reuse_latest:
                sql = self._thread_select_sql(
                    where_sql=f"t.{cfg.owner_col} = ?",
                    extra_tail=" ORDER BY t.updated_at DESC, t.rowid DESC LIMIT 1",
                )
                row = conn.execute(sql, (norm_owner,)).fetchone()
                if row is not None:
                    return self._hydrate_thread_row(row)
            return self.create_thread(norm_owner, title=title, extra=extra)

    def list_threads(
        self,
        owner: str,
        *,
        limit: int = 40,
        filters: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """List threads for ``owner`` ordered by most recently updated first."""
        cfg = self._advisor_cfg()
        norm_owner = self._norm_owner(owner)
        clauses = [f"t.{cfg.owner_col} = ?"]
        params: list[Any] = [norm_owner]

        if filters:
            allowed_filter_cols = set(cfg.thread_extra_cols)
            for col, val in filters.items():
                if col not in allowed_filter_cols:
                    raise ValueError(
                        f"Unknown thread filter column {col!r} (allowed: {sorted(allowed_filter_cols)})."
                    )
                if val is None:
                    clauses.append(f"t.{col} IS NULL")
                else:
                    clauses.append(f"t.{col} = ?")
                    params.append(val)

        params.append(max(1, int(limit)))
        sql = self._thread_select_sql(
            where_sql=" AND ".join(clauses),
            extra_tail=" ORDER BY t.updated_at DESC, t.rowid DESC LIMIT ?",
        )
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._hydrate_thread_row(r) for r in rows]

    def update_thread(
        self,
        owner: str,
        thread_id: str,
        *,
        title: str | None = None,
        conversation_id: str | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Atomically update thread fields for ``owner`` and return the updated thread or ``None``."""
        cfg = self._advisor_cfg()
        tid = str(thread_id or "").strip()
        if not tid:
            return None
        norm_owner = self._norm_owner(owner)

        sets: list[str] = []
        params: list[Any] = []
        if title is not None:
            clean_title = str(title).strip()[:120]
            if clean_title:
                sets.append("title = ?")
                params.append(clean_title)
        if conversation_id is not None:
            sets.append(f"{cfg.conversation_id_col} = ?")
            params.append(str(conversation_id).strip())
        if extra:
            allowed_extra = set(cfg.thread_extra_cols)
            for k, v in extra.items():
                if k not in allowed_extra:
                    raise ValueError(f"Unknown thread extra column {k!r} (allowed: {sorted(allowed_extra)}).")
                sets.append(f"{k} = ?")
                params.append(v)

        now = _utc_now_iso()
        sets.append("updated_at = ?")
        params.append(now)

        with self.transaction() as conn:
            existing = self._get_thread_in_conn(conn, norm_owner, tid)
            if existing is None:
                return None
            params.extend([tid, norm_owner])
            conn.execute(
                f"UPDATE {cfg.threads_table} SET {', '.join(sets)} WHERE id = ? AND {cfg.owner_col} = ?",
                params,
            )
            return self._get_thread_in_conn(conn, norm_owner, tid)

    def update_thread_conversation_id(self, owner: str, thread_id: str, conversation_id: str) -> bool:
        """Update only the stored conversation ID for an owned thread."""
        return self.update_thread(owner, thread_id, conversation_id=conversation_id) is not None

    def delete_thread(self, owner: str, thread_id: str) -> bool:
        """Atomically delete an owned thread along with its messages and proposals."""
        cfg = self._advisor_cfg()
        tid = str(thread_id or "").strip()
        if not tid:
            return False
        norm_owner = self._norm_owner(owner)
        with self.transaction() as conn:
            exists = conn.execute(
                f"SELECT 1 FROM {cfg.threads_table} WHERE id = ? AND {cfg.owner_col} = ?",
                (tid, norm_owner),
            ).fetchone()
            if exists is None:
                return False
            if cfg.proposals_mode == "table" and cfg.proposals_table is not None:
                conn.execute(f"DELETE FROM {cfg.proposals_table} WHERE thread_id = ?", (tid,))
            conn.execute(f"DELETE FROM {cfg.messages_table} WHERE thread_id = ?", (tid,))
            cur = conn.execute(
                f"DELETE FROM {cfg.threads_table} WHERE id = ? AND {cfg.owner_col} = ?",
                (tid, norm_owner),
            )
            return cur.rowcount > 0

    # ── Messages & Proposals ─────────────────────────────────────────────────

    def _insert_table_proposal(
        self,
        conn: sqlite3.Connection,
        *,
        norm_owner: str,
        thread_id: str,
        message_id: str,
        proposal: dict[str, Any],
        now: str,
        proposal_extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        cfg = self._advisor_cfg()
        assert cfg.proposals_table is not None
        norm = normalize_proposal(proposal)

        cols = ["id", "thread_id", "message_id", cfg.owner_col]
        vals: list[Any] = [norm["id"], thread_id, message_id, norm_owner]

        extra_map = dict(proposal_extra or {})
        for col in cfg.proposal_extra_cols:
            val = extra_map.get(col)
            if val is None:
                val = norm["payload"].get(col)
            if val is None:
                val = norm["meta"].get(col, "")
            cols.append(col)
            vals.append(val)

        cols.extend([cfg.proposal_action_col, "title", "summary", "payload_json", "status"])
        vals.extend(
            [
                norm["action"],
                norm["title"],
                norm["summary"],
                json.dumps(norm["payload"], ensure_ascii=False),
                norm["status"],
            ]
        )
        if cfg.proposal_has_undo_col:
            cols.append("undo_payload_json")
            vals.append(
                json.dumps(norm["undo_payload"], ensure_ascii=False)
                if norm.get("undo_payload") is not None
                else ""
            )
        if cfg.proposal_has_meta_col:
            cols.append("meta_json")
            vals.append(json.dumps(norm.get("meta") or {}, ensure_ascii=False))
        if cfg.proposal_has_applied_result_col:
            cols.append("applied_result_json")
            applied_res = norm.get("meta", {}).get("applied_result")
            vals.append(json.dumps(applied_res if isinstance(applied_res, Mapping) else {}, ensure_ascii=False))
        if cfg.proposal_has_envelope_col:
            cols.append("envelope_json")
            vals.append(json.dumps(norm, ensure_ascii=False))
        if cfg.proposal_has_applied_at_col:
            cols.append("applied_at")
            vals.append(str(norm.get("applied_at") or ""))
        cols.append("created_at")
        vals.append(now)
        if cfg.proposal_has_updated_at_col:
            cols.append("updated_at")
            vals.append(now)

        placeholders = ", ".join("?" for _ in cols)
        conn.execute(
            f"INSERT INTO {cfg.proposals_table} ({', '.join(cols)}) VALUES ({placeholders})",
            vals,
        )
        row = conn.execute(
            f"SELECT * FROM {cfg.proposals_table} WHERE id = ? AND {cfg.owner_col} = ?",
            (norm["id"], norm_owner),
        ).fetchone()
        assert row is not None
        return self._hydrate_proposal_row(row)

    def append_message(
        self,
        owner: str,
        thread_id: str,
        *,
        role: str,
        content: str,
        proposals: Sequence[Mapping[str, Any]] | None = None,
        tool_trace: Sequence[Mapping[str, Any]] | None = None,
        steps: Sequence[Mapping[str, Any]] | None = None,
        model: str = "",
        usage: Mapping[str, Any] | None = None,
        context: Mapping[str, Any] | None = None,
        extra: Mapping[str, Any] | None = None,
        proposal_extra: Mapping[str, Any] | None = None,
        auto_title: bool = True,
    ) -> dict[str, Any]:
        """Atomically append a message (and any proposals), auto-titling default threads on first user turn."""
        cfg = self._advisor_cfg()
        norm_owner = self._norm_owner(owner)
        tid = str(thread_id or "").strip()
        mid = _new_id("msg")
        now = _utc_now_iso()
        trace_list = [dict(s) for s in (tool_trace if tool_trace is not None else (steps or ()))]
        normalized_props = [
            normalize_proposal(p) for p in (proposals or ()) if isinstance(p, Mapping)
        ]

        extra_vals: dict[str, Any] = {}
        if extra:
            allowed_extra = set(cfg.message_extra_cols)
            for k, v in extra.items():
                if k not in allowed_extra:
                    raise ValueError(f"Unknown message extra column {k!r} (allowed: {sorted(allowed_extra)}).")
                extra_vals[k] = v

        cols = ["id", "thread_id"]
        vals: list[Any] = [mid, tid]
        if cfg.message_has_owner_col:
            cols.append(cfg.owner_col)
            vals.append(norm_owner)
        cols.extend(["role", "content", cfg.steps_col])
        vals.extend([str(role), str(content), json.dumps(trace_list, ensure_ascii=False)])

        if cfg.proposals_mode == "inline_json":
            cols.append(cfg.proposals_col)
            vals.append(json.dumps(normalized_props, ensure_ascii=False))
        if cfg.model_col is not None:
            cols.append(cfg.model_col)
            vals.append(str(model or ""))
        if cfg.message_context_col is not None:
            cols.append(cfg.message_context_col)
            vals.append(json.dumps(dict(context or {}), ensure_ascii=False))
        if cfg.message_usage_col is not None:
            cols.append(cfg.message_usage_col)
            vals.append(json.dumps(dict(usage or {}), ensure_ascii=False))
        for col in cfg.message_extra_cols:
            if col in extra_vals:
                cols.append(col)
                vals.append(extra_vals[col])
        cols.append("created_at")
        vals.append(now)

        placeholders = ", ".join("?" for _ in cols)
        with self.transaction() as conn:
            thread_row = conn.execute(
                f"SELECT id, title FROM {cfg.threads_table} WHERE id = ? AND {cfg.owner_col} = ?",
                (tid, norm_owner),
            ).fetchone()
            if thread_row is None:
                raise LookupError(f"Thread {tid!r} not found.")

            conn.execute(
                f"INSERT INTO {cfg.messages_table} ({', '.join(cols)}) VALUES ({placeholders})",
                vals,
            )

            saved_proposals: list[dict[str, Any]]
            if cfg.proposals_mode == "table" and cfg.proposals_table is not None:
                saved_proposals = [
                    self._insert_table_proposal(
                        conn,
                        norm_owner=norm_owner,
                        thread_id=tid,
                        message_id=mid,
                        proposal=prop,
                        now=now,
                        proposal_extra=proposal_extra,
                    )
                    for prop in normalized_props
                ]
            else:
                saved_proposals = normalized_props

            if auto_title and str(role) == "user":
                current_title = str(thread_row["title"] or "").strip()
                if current_title in {"", cfg.default_thread_title}:
                    cnt_row = conn.execute(
                        f"SELECT COUNT(*) AS c FROM {cfg.messages_table} WHERE thread_id = ? AND role = 'user'",
                        (tid,),
                    ).fetchone()
                    if cnt_row is not None and int(cnt_row["c"]) == 1:
                        new_title = _normalize_auto_title(str(content), cfg.default_thread_title)
                        conn.execute(
                            f"UPDATE {cfg.threads_table} SET title = ?, updated_at = ? "
                            f"WHERE id = ? AND {cfg.owner_col} = ?",
                            (new_title, now, tid, norm_owner),
                        )
                    else:
                        conn.execute(
                            f"UPDATE {cfg.threads_table} SET updated_at = ? WHERE id = ? AND {cfg.owner_col} = ?",
                            (now, tid, norm_owner),
                        )
                else:
                    conn.execute(
                        f"UPDATE {cfg.threads_table} SET updated_at = ? WHERE id = ? AND {cfg.owner_col} = ?",
                        (now, tid, norm_owner),
                    )
            else:
                conn.execute(
                    f"UPDATE {cfg.threads_table} SET updated_at = ? WHERE id = ? AND {cfg.owner_col} = ?",
                    (now, tid, norm_owner),
                )

            msg_row = conn.execute(
                f"SELECT * FROM {cfg.messages_table} WHERE id = ?",
                (mid,),
            ).fetchone()
            assert msg_row is not None
            hydrated = self._hydrate_message_row(msg_row, proposals=saved_proposals)
            if usage and "usage" not in hydrated:
                hydrated["usage"] = dict(usage)
            return hydrated

    def list_messages(
        self,
        owner: str,
        thread_id: str,
        *,
        limit: int = 80,
    ) -> list[dict[str, Any]]:
        """List messages in an owned thread with hydrated ``steps``, ``tool_trace``, and ``proposals``."""
        cfg = self._advisor_cfg()
        norm_owner = self._norm_owner(owner)
        tid = str(thread_id or "").strip()
        if not tid:
            return []
        max_rows = max(1, int(limit))

        with self._connect() as conn:
            if cfg.message_has_owner_col:
                msg_rows = conn.execute(
                    f"SELECT * FROM {cfg.messages_table} "
                    f"WHERE {cfg.owner_col} = ? AND thread_id = ? "
                    f"ORDER BY created_at ASC, rowid ASC LIMIT ?",
                    (norm_owner, tid, max_rows),
                ).fetchall()
            else:
                msg_rows = conn.execute(
                    f"SELECT m.* FROM {cfg.messages_table} m "
                    f"JOIN {cfg.threads_table} t ON t.id = m.thread_id "
                    f"WHERE t.{cfg.owner_col} = ? AND m.thread_id = ? "
                    f"ORDER BY m.created_at ASC, m.rowid ASC LIMIT ?",
                    (norm_owner, tid, max_rows),
                ).fetchall()

            props_by_msg: dict[str, list[dict[str, Any]]] = {}
            if cfg.proposals_mode == "table" and cfg.proposals_table is not None and msg_rows:
                prop_rows = conn.execute(
                    f"SELECT * FROM {cfg.proposals_table} "
                    f"WHERE {cfg.owner_col} = ? AND thread_id = ? "
                    f"ORDER BY created_at ASC, rowid ASC",
                    (norm_owner, tid),
                ).fetchall()
                for pr in prop_rows:
                    hp = self._hydrate_proposal_row(pr)
                    props_by_msg.setdefault(str(pr["message_id"]), []).append(hp)

        return [
            self._hydrate_message_row(r, proposals=props_by_msg.get(str(r["id"]), []))
            for r in msg_rows
        ]

    def list_proposals(self, owner: str, thread_id: str) -> list[dict[str, Any]]:
        """List all proposals in an owned thread in chronological order."""
        cfg = self._advisor_cfg()
        norm_owner = self._norm_owner(owner)
        tid = str(thread_id or "").strip()
        if not tid:
            return []
        if cfg.proposals_mode == "table" and cfg.proposals_table is not None:
            with self._connect() as conn:
                rows = conn.execute(
                    f"SELECT * FROM {cfg.proposals_table} "
                    f"WHERE {cfg.owner_col} = ? AND thread_id = ? "
                    f"ORDER BY created_at ASC, rowid ASC",
                    (norm_owner, tid),
                ).fetchall()
            return [self._hydrate_proposal_row(r) for r in rows]

        out: list[dict[str, Any]] = []
        for msg in self.list_messages(norm_owner, tid, limit=500):
            for prop in msg.get("proposals") or []:
                if isinstance(prop, dict):
                    out.append(dict(prop))
        return out

    def find_advisor_proposal(
        self,
        owner: str,
        proposal_id: str,
    ) -> tuple[str, dict[str, Any]] | None:
        """Locate an owned proposal by ID and return ``(message_id, proposal_dict)`` or ``None``."""
        cfg = self._advisor_cfg()
        norm_owner = self._norm_owner(owner)
        pid = str(proposal_id or "").strip()
        if not pid:
            return None

        with self._connect() as conn:
            if cfg.proposals_mode == "table" and cfg.proposals_table is not None:
                row = conn.execute(
                    f"SELECT * FROM {cfg.proposals_table} WHERE id = ? AND {cfg.owner_col} = ?",
                    (pid, norm_owner),
                ).fetchone()
                if row is None:
                    return None
                return str(row["message_id"]), self._hydrate_proposal_row(row)

            if cfg.message_has_owner_col:
                rows = conn.execute(
                    f"SELECT id, {cfg.proposals_col} FROM {cfg.messages_table} "
                    f"WHERE {cfg.owner_col} = ? AND {cfg.proposals_col} != '[]' AND {cfg.proposals_col} != '' "
                    f"ORDER BY created_at DESC, rowid DESC",
                    (norm_owner,),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"SELECT m.id, m.{cfg.proposals_col} FROM {cfg.messages_table} m "
                    f"JOIN {cfg.threads_table} t ON t.id = m.thread_id "
                    f"WHERE t.{cfg.owner_col} = ? AND m.{cfg.proposals_col} != '[]' AND m.{cfg.proposals_col} != '' "
                    f"ORDER BY m.created_at DESC, m.rowid DESC",
                    (norm_owner,),
                ).fetchall()

        for r in rows:
            props = _loads_json(r[cfg.proposals_col], [])
            for p in props:
                if isinstance(p, dict) and str(p.get("id") or "").strip() == pid:
                    return str(r["id"]), dict(p)
        return None

    def replace_advisor_proposal(
        self,
        owner: str,
        proposal_id: str,
        updated_envelope: Mapping[str, Any],
        *,
        applied_result: Mapping[str, Any] | None = None,
    ) -> bool:
        """Atomically persist an updated proposal envelope in table or inline-JSON mode."""
        cfg = self._advisor_cfg()
        norm_owner = self._norm_owner(owner)
        pid = str(proposal_id or "").strip()
        if not pid:
            return False

        updated = dict(updated_envelope)
        updated.setdefault("id", pid)
        if applied_result is not None:
            meta = dict(updated.get("meta") or {}) if isinstance(updated.get("meta"), Mapping) else {}
            meta["applied_result"] = dict(applied_result)
            updated["meta"] = meta
        now = _utc_now_iso()

        with self.transaction() as conn:
            if cfg.proposals_mode == "table" and cfg.proposals_table is not None:
                existing = conn.execute(
                    f"SELECT thread_id FROM {cfg.proposals_table} WHERE id = ? AND {cfg.owner_col} = ?",
                    (pid, norm_owner),
                ).fetchone()
                if existing is None:
                    return False

                norm = normalize_proposal(updated)
                sets = [
                    f"{cfg.proposal_action_col} = ?",
                    "title = ?",
                    "summary = ?",
                    "payload_json = ?",
                    "status = ?",
                ]
                params: list[Any] = [
                    norm["action"],
                    norm["title"],
                    norm["summary"],
                    json.dumps(norm["payload"], ensure_ascii=False),
                    norm["status"],
                ]
                if cfg.proposal_has_undo_col:
                    sets.append("undo_payload_json = ?")
                    params.append(
                        json.dumps(norm["undo_payload"], ensure_ascii=False)
                        if norm.get("undo_payload") is not None
                        else ""
                    )
                if cfg.proposal_has_meta_col:
                    sets.append("meta_json = ?")
                    params.append(json.dumps(norm.get("meta") or {}, ensure_ascii=False))
                if cfg.proposal_has_applied_result_col:
                    res_obj = (
                        dict(applied_result)
                        if applied_result is not None
                        else (
                            dict(norm["meta"]["applied_result"])
                            if isinstance(norm.get("meta", {}).get("applied_result"), Mapping)
                            else {}
                        )
                    )
                    sets.append("applied_result_json = ?")
                    params.append(json.dumps(res_obj, ensure_ascii=False))
                if cfg.proposal_has_envelope_col:
                    sets.append("envelope_json = ?")
                    params.append(json.dumps(norm, ensure_ascii=False))
                if cfg.proposal_has_applied_at_col:
                    sets.append("applied_at = ?")
                    params.append(str(norm.get("applied_at") or ""))
                if cfg.proposal_has_updated_at_col:
                    sets.append("updated_at = ?")
                    params.append(now)

                params.extend([pid, norm_owner])
                cur = conn.execute(
                    f"UPDATE {cfg.proposals_table} SET {', '.join(sets)} WHERE id = ? AND {cfg.owner_col} = ?",
                    params,
                )
                conn.execute(
                    f"UPDATE {cfg.threads_table} SET updated_at = ? WHERE id = ? AND {cfg.owner_col} = ?",
                    (now, existing["thread_id"], norm_owner),
                )
                return cur.rowcount > 0

            # Inline-JSON mode: atomic read-modify-write inside BEGIN IMMEDIATE
            if cfg.message_has_owner_col:
                rows = conn.execute(
                    f"SELECT id, thread_id, {cfg.proposals_col} FROM {cfg.messages_table} "
                    f"WHERE {cfg.owner_col} = ? AND {cfg.proposals_col} != '[]' AND {cfg.proposals_col} != '' "
                    f"ORDER BY created_at DESC, rowid DESC",
                    (norm_owner,),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"SELECT m.id, m.thread_id, m.{cfg.proposals_col} FROM {cfg.messages_table} m "
                    f"JOIN {cfg.threads_table} t ON t.id = m.thread_id "
                    f"WHERE t.{cfg.owner_col} = ? AND m.{cfg.proposals_col} != '[]' AND m.{cfg.proposals_col} != '' "
                    f"ORDER BY m.created_at DESC, m.rowid DESC",
                    (norm_owner,),
                ).fetchall()

            for r in rows:
                props = _loads_json(r[cfg.proposals_col], [])
                changed = False
                for idx, p in enumerate(props):
                    if isinstance(p, dict) and str(p.get("id") or "").strip() == pid:
                        props[idx] = dict(updated)
                        changed = True
                        break
                if changed:
                    conn.execute(
                        f"UPDATE {cfg.messages_table} SET {cfg.proposals_col} = ? WHERE id = ?",
                        (json.dumps(props, ensure_ascii=False), r["id"]),
                    )
                    conn.execute(
                        f"UPDATE {cfg.threads_table} SET updated_at = ? WHERE id = ? AND {cfg.owner_col} = ?",
                        (now, r["thread_id"], norm_owner),
                    )
                    return True
            return False

    # ── Usage Metering ───────────────────────────────────────────────────────

    def record_usage(
        self,
        owner: str,
        *,
        workflow: str = "chat",
        model: str = "",
        usage: Mapping[str, Any] | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        cached_tokens: int | None = None,
        total_tokens: int | None = None,
        auth_mode: str = "api_key",
        cost_usd: float | None = None,
        extra: Mapping[str, Any] | None = None,
        created_at: str | None = None,
    ) -> dict[str, Any]:
        """Record one AI usage event and return the persisted summary dict."""
        cfg = self._advisor_cfg()
        norm_owner = self._norm_owner(owner)
        u = dict(usage or {})

        in_tok = max(
            0,
            int(
                input_tokens
                if input_tokens is not None
                else (u.get("input_tokens") or u.get("promptTokenCount") or 0)
            ),
        )
        out_tok = max(
            0,
            int(
                output_tokens
                if output_tokens is not None
                else (u.get("output_tokens") or u.get("candidatesTokenCount") or 0)
            ),
        )
        cache_tok = max(
            0,
            int(
                cached_tokens
                if cached_tokens is not None
                else (
                    u.get("cached_tokens")
                    or u.get("cache_read_tokens")
                    or u.get("cachedContentTokenCount")
                    or 0
                )
            ),
        )
        tot_tok = max(
            0,
            int(
                total_tokens
                if total_tokens is not None
                else (u.get("total_tokens") or u.get("totalTokenCount") or (in_tok + out_tok))
            ),
        )

        if cost_usd is not None:
            resolved_usd = round(max(0.0, float(cost_usd)), 6)
        else:
            raw_usd = None
            for k in ("cost_usd", "est_usd", "estimated_usd"):
                if u.get(k) is not None:
                    raw_usd = u[k]
                    break
            resolved_usd = (
                round(max(0.0, float(raw_usd)), 6)
                if raw_usd is not None
                else estimate_gemini_cost_usd(model, in_tok, out_tok, cache_tok)
            )

        now = str(created_at or "").strip() or _utc_now_iso()
        month_key = now[:7]
        uid = _new_id("usg")

        extra_vals: dict[str, Any] = {}
        if extra:
            allowed_extra = set(cfg.usage_extra_cols)
            for k, v in extra.items():
                if k not in allowed_extra:
                    raise ValueError(f"Unknown usage extra column {k!r} (allowed: {sorted(allowed_extra)}).")
                extra_vals[k] = v

        cols = ["id", cfg.owner_col]
        vals: list[Any] = [uid, norm_owner]
        if cfg.usage_has_workflow_col:
            cols.append("workflow")
            vals.append(str(workflow or "chat"))
        cols.append("model")
        vals.append(str(model or ""))
        if cfg.usage_has_auth_mode_col:
            cols.append("auth_mode")
            vals.append(str(auth_mode or "api_key"))
        cols.extend(["input_tokens", "output_tokens"])
        vals.extend([in_tok, out_tok])
        if cfg.usage_has_cached_tokens_col:
            cols.append("cached_tokens")
            vals.append(cache_tok)
        if cfg.usage_has_total_tokens_col:
            cols.append("total_tokens")
            vals.append(tot_tok)
        cols.append(cfg.usage_usd_col)
        vals.append(resolved_usd)
        if cfg.usage_has_month_key_col:
            cols.append("month_key")
            vals.append(month_key)
        for col in cfg.usage_extra_cols:
            if col in extra_vals:
                cols.append(col)
                vals.append(extra_vals[col])
        cols.append("created_at")
        vals.append(now)

        placeholders = ", ".join("?" for _ in cols)
        with self.transaction() as conn:
            conn.execute(
                f"INSERT INTO {cfg.usage_table} ({', '.join(cols)}) VALUES ({placeholders})",
                vals,
            )

        return {
            "id": uid,
            cfg.owner_col: norm_owner,
            "workflow": str(workflow or "chat"),
            "model": str(model or ""),
            "auth_mode": str(auth_mode or "api_key"),
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "cached_tokens": cache_tok,
            "total_tokens": tot_tok,
            "cost_usd": resolved_usd,
            "created_at": now,
        }

    record_ai_usage = record_usage

    def get_monthly_usage(
        self,
        owner: str | None = None,
        *,
        month_key: str | None = None,
    ) -> dict[str, Any]:
        """Aggregate monthly token and USD usage for one owner or across the whole app."""
        cfg = self._advisor_cfg()
        month = (month_key or datetime.now(UTC).strftime("%Y-%m")).strip()

        clauses: list[str] = []
        params: list[Any] = []
        if cfg.usage_has_month_key_col:
            clauses.append("month_key = ?")
            params.append(month)
        else:
            clauses.append("created_at LIKE ?")
            params.append(f"{month}%")

        if cfg.usage_filter_api_key_only and cfg.usage_has_auth_mode_col:
            clauses.append("auth_mode = 'api_key'")

        if owner is not None and str(owner).strip():
            clauses.append(f"{cfg.owner_col} = ?")
            params.append(self._norm_owner(owner))

        tok_expr = (
            "COALESCE(SUM(total_tokens), 0)"
            if cfg.usage_has_total_tokens_col
            else "COALESCE(SUM(input_tokens + output_tokens), 0)"
        )
        cache_expr = (
            "COALESCE(SUM(cached_tokens), 0)"
            if cfg.usage_has_cached_tokens_col
            else "0"
        )
        sql = (
            f"SELECT COALESCE(SUM(input_tokens), 0) AS in_tok, "
            f"COALESCE(SUM(output_tokens), 0) AS out_tok, "
            f"{cache_expr} AS cache_tok, "
            f"{tok_expr} AS tot_tok, "
            f"COALESCE(SUM({cfg.usage_usd_col}), 0.0) AS usd, "
            f"COUNT(*) AS cnt "
            f"FROM {cfg.usage_table} WHERE {' AND '.join(clauses)}"
        )
        with self._connect() as conn:
            row = conn.execute(sql, params).fetchone()

        in_tok = int(row["in_tok"] or 0) if row is not None else 0
        out_tok = int(row["out_tok"] or 0) if row is not None else 0
        cache_tok = int(row["cache_tok"] or 0) if row is not None else 0
        tot_tok = int(row["tot_tok"] or 0) if row is not None else 0
        usd = round(float(row["usd"] or 0.0), 6) if row is not None else 0.0
        cnt = int(row["cnt"] or 0) if row is not None else 0

        return {
            "month": month,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "cached_tokens": cache_tok,
            "total_tokens": tot_tok,
            "cost_usd": usd,
            "total_usd": usd,
            "estimated_usd": usd,
            "total_cost_usd": usd,
            "events": cnt,
        }


__all__ = [
    "AdvisorStoreConfig",
    "AdvisorStoreMixin",
    "DEFAULT_GEMINI_PRICING_PER_1M",
    "GEMINI_PRICING_PER_1M",
    "build_advisor_schema_sql",
    "estimate_gemini_cost_usd",
]
