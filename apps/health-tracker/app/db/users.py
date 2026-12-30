"""Users, profiles, nudges, omni receipts, and API usage persistence."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any

from app.db.schema import (
    BaseDatabase,
    _json_dumps,
    _row_to_entry,
    _row_to_profile,
    _row_to_vital,
    new_id,
    utc_now,
)


class UsersMixin(BaseDatabase):
    def save_omni_receipt(self, uid: str, client_id: str, result: dict[str, Any]) -> None:
        # Keep identifiers only. Deleting a log must also remove its medical contents.
        receipt = {key: result[key] for key in ("batch_id", "used_ai", "screenshot_purged")}
        receipt["ids"] = {kind: [r["id"] for r in rows] for kind, rows in result["created"].items()}
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO omni_receipts (user_id, client_id, result_json) VALUES (?, ?, ?)",
                (uid, client_id, _json_dumps(receipt)),
            )

    def get_omni_receipt(self, uid: str, client_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT result_json FROM omni_receipts WHERE user_id = ? AND client_id = ?", (uid, client_id)
            ).fetchone()
            if not row:
                return None
            receipt = json.loads(row["result_json"])
            ids = receipt.pop("ids")
            created: dict[str, list[dict[str, Any]]] = {}
            for kind, table, convert in (
                ("entries", "health_entries", _row_to_entry),
                ("vitals", "vitals", _row_to_vital),
                ("med_events", "med_events", dict),
                ("labs", "lab_results", dict),
            ):
                created[kind] = []
                for record_id in ids[kind]:
                    record = conn.execute(
                        f"SELECT * FROM {table} WHERE user_id = ? AND id = ?", (uid, record_id)
                    ).fetchone()
                    if record:
                        created[kind].append(convert(record))
            return {
                **receipt,
                "ok": True,
                "replayed": True,
                "created": created,
                "summary": "",
                "ai_fallback_reason": "",
            }

    def upsert_user(self, *, email: str, name: str, picture: str, role: str) -> dict[str, Any]:
        now = utc_now()
        norm_email = email.strip().lower()
        with self.connect() as conn:
            existing = conn.execute("SELECT * FROM users WHERE email = ?", (norm_email,)).fetchone()
            if existing:
                conn.execute(
                    "UPDATE users SET name = ?, picture = ?, role = ?, last_login_at = ? WHERE id = ?",
                    (name or existing["name"], picture or existing["picture"], role, now, existing["id"]),
                )
                uid = str(existing["id"])
            else:
                uid = new_id("usr")
                conn.execute(
                    "INSERT INTO users (id, email, name, picture, role, created_at, last_login_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (uid, norm_email, name or norm_email.split("@")[0], picture, role, now, now),
                )
            self._ensure_profile_conn(conn, uid, now)
            row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
            return dict(row)

    def _ensure_profile_conn(self, conn: sqlite3.Connection, user_id: str, now: str) -> None:
        exists = conn.execute("SELECT 1 FROM user_profile WHERE user_id = ?", (user_id,)).fetchone()
        if not exists:
            conn.execute(
                "INSERT INTO user_profile (user_id, updated_at) VALUES (?, ?)",
                (user_id, now),
            )

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def get_profile(self, user_id: str) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            self._ensure_profile_conn(conn, user_id, now)
            row = conn.execute("SELECT * FROM user_profile WHERE user_id = ?", (user_id,)).fetchone()
            return _row_to_profile(row)

    def update_profile(self, user_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        allowed = {
            "age",
            "sex",
            "height_in",
            "units",
            "timezone",
            "target_weight_lb",
            "target_bp_sys",
            "target_bp_dia",
            "target_sleep_hours",
            "goals_text",
            "health_notes",
            "doctor_questions",
            "nudge_notes",
            "sample_seeded",
        }
        cols: list[str] = []
        vals: list[Any] = []
        for k, v in updates.items():
            if k not in allowed:
                continue
            if k == "doctor_questions":
                cols.append("doctor_questions_json = ?")
                vals.append(_json_dumps(v if isinstance(v, list) else []))
            elif k == "nudge_notes":
                cols.append("nudge_notes_json = ?")
                vals.append(_json_dumps(v if isinstance(v, list) else []))
            elif k == "sample_seeded":
                cols.append("sample_seeded = ?")
                vals.append(1 if v else 0)
            else:
                cols.append(f"{k} = ?")
                vals.append(v)
        with self.connect() as conn:
            self._ensure_profile_conn(conn, user_id, now)
            if cols:
                cols.append("updated_at = ?")
                vals.append(now)
                vals.append(user_id)
                conn.execute(f"UPDATE user_profile SET {', '.join(cols)} WHERE user_id = ?", vals)
            row = conn.execute("SELECT * FROM user_profile WHERE user_id = ?", (user_id,)).fetchone()
            return _row_to_profile(row)

    def add_nudge_note(
        self,
        user_id: str,
        *,
        text: str,
        prefill: str = "",
        expires_on: str = "",
        source: str = "advisor",
    ) -> dict[str, Any]:
        clean_text = str(text or "").strip()[:140]
        if not clean_text:
            raise ValueError("Nudge text is required.")
        with self.transaction():
            prof = self.get_profile(user_id)
            notes = list(prof.get("nudge_notes") or [])
            item = {
                "id": new_id("ndg"),
                "text": clean_text,
                "prefill": str(prefill or "").strip()[:60],
                "expires_on": str(expires_on or "").strip()[:10],
                "source": str(source or "advisor")[:32],
                "created_at": utc_now(),
            }
            # Deduplicate by lowercased text and cap at 6 active custom nudges
            notes = [n for n in notes if str(n.get("text") or "").strip().lower() != clean_text.lower()]
            notes.insert(0, item)
            self.update_profile(user_id, {"nudge_notes": notes[:6]})
            return item

    def delete_nudge_note(self, user_id: str, nudge_id: str) -> bool:
        with self.transaction():
            prof = self.get_profile(user_id)
            notes = list(prof.get("nudge_notes") or [])
            kept = [n for n in notes if str(n.get("id") or "") != nudge_id]
            if len(kept) == len(notes):
                return False
            self.update_profile(user_id, {"nudge_notes": kept})
            return True

    def record_usage(
        self,
        user_id: str,
        *,
        workflow: str,
        model: str,
        auth_mode: str,
        usage: dict[str, int] | None,
    ) -> None:
        u = usage or {}
        in_tok = int(u.get("input_tokens") or 0)
        out_tok = int(u.get("output_tokens") or 0)
        cached = int(u.get("cached_tokens") or 0)
        # Rough blended Gemini API estimate for cap accounting when auth_mode == api_key
        est_usd = round(((max(0, in_tok - cached) * 1.25 + cached * 0.30 + out_tok * 5.0) / 1_000_000), 5)
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO usage_events (
                    id, user_id, workflow, model, auth_mode,
                    input_tokens, output_tokens, cached_tokens, est_usd, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (new_id("use"), user_id, workflow, model, auth_mode, in_tok, out_tok, cached, est_usd, utc_now()),
            )

    def monthly_usage(self, user_id: str | None = None) -> dict[str, Any]:
        month_prefix = datetime.now(UTC).strftime("%Y-%m")
        with self.connect() as conn:
            if user_id:
                row = conn.execute(
                    """
                    SELECT
                      COALESCE(SUM(input_tokens + output_tokens), 0) AS total_tokens,
                      COALESCE(SUM(est_usd), 0.0) AS total_usd
                    FROM usage_events
                    WHERE user_id = ? AND auth_mode = 'api_key' AND created_at LIKE ?
                    """,
                    (user_id, f"{month_prefix}%"),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT
                      COALESCE(SUM(input_tokens + output_tokens), 0) AS total_tokens,
                      COALESCE(SUM(est_usd), 0.0) AS total_usd
                    FROM usage_events
                    WHERE auth_mode = 'api_key' AND created_at LIKE ?
                    """,
                    (f"{month_prefix}%",),
                ).fetchone()
            return {
                "total_tokens": int(row["total_tokens"] or 0),
                "total_usd": round(float(row["total_usd"] or 0.0), 4),
            }
