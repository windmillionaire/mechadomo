"""Speaking drills, speaking attempts, and trouble spots persistence mixin."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from app.db.base import DatabaseBase
from app.db.schema import _json_loads, _new_id, utc_now

_ATTEMPT_SELECT_COLUMNS = """
    sa.*,
    CASE WHEN sa.video_id != '' THEN COALESCE(
        (SELECT v.title FROM videos v
         WHERE v.user_id = sa.user_id AND v.profile_id = sa.profile_id
           AND (v.id = sa.video_id OR v.youtube_id = sa.video_id)
         LIMIT 1), ''
    ) ELSE '' END AS video_title
"""


class SpeakingMixin(DatabaseBase):
    """CRUD for speaking drills, recorded accent attempts, and recurring trouble spots."""

    def add_speak_drill(
        self,
        user_id: str,
        profile_id: str,
        *,
        title: str,
        category: str = "scenario",
        difficulty: str = "A2",
        prompt: str,
        target_phrase: str = "",
        focus_sounds: list[str] | None = None,
        source: str = "manual",
    ) -> dict[str, Any]:
        did = _new_id("drl")
        now = utc_now()
        clean_sounds: list[str] = []
        seen_sounds: set[str] = set()
        for s in focus_sounds or []:
            tag = str(s or "").strip()[:60]
            key = tag.lower()
            if tag and key not in seen_sounds:
                seen_sounds.add(key)
                clean_sounds.append(tag)
            if len(clean_sounds) >= 10:
                break
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO speak_drills (
                    id, user_id, profile_id, title, category, difficulty, prompt,
                    target_phrase, focus_sounds_json, source, completed_count,
                    last_intelligibility, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '', ?)""",
                (
                    did,
                    user_id,
                    profile_id,
                    title.strip()[:120] or "Speaking Drill",
                    category.strip()[:30] or "scenario",
                    difficulty.strip()[:20] or "A2",
                    prompt.strip()[:800],
                    target_phrase.strip()[:500],
                    json.dumps(clean_sounds, ensure_ascii=False),
                    source.strip()[:24],
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM speak_drills WHERE id = ?", (did,)).fetchone()
            assert row is not None
            d = dict(row)
            d["focus_sounds"] = _json_loads(d.pop("focus_sounds_json", "[]"), [])
            return d

    def list_speak_drills(self, user_id: str, profile_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT * FROM speak_drills
                   WHERE user_id = ? AND profile_id = ?
                   ORDER BY completed_count ASC, created_at DESC""",
                (user_id, profile_id),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["focus_sounds"] = _json_loads(d.pop("focus_sounds_json", "[]"), [])
            out.append(d)
        return out

    def get_speak_drill(self, user_id: str, drill_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM speak_drills WHERE user_id = ? AND id = ?",
                (user_id, drill_id),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["focus_sounds"] = _json_loads(d.pop("focus_sounds_json", "[]"), [])
            return d

    def delete_speak_drill(self, user_id: str, drill_id: str, *, profile_id: str = "") -> bool:
        pid = (profile_id or "").strip()
        with self.connect() as conn:
            if pid:
                cur = conn.execute(
                    "DELETE FROM speak_drills WHERE user_id = ? AND profile_id = ? AND id = ?",
                    (user_id, pid, drill_id),
                )
            else:
                cur = conn.execute(
                    "DELETE FROM speak_drills WHERE user_id = ? AND id = ?",
                    (user_id, drill_id),
                )
            return cur.rowcount > 0

    def record_speaking_attempt(
        self,
        user_id: str,
        profile_id: str,
        *,
        card_id: str = "",
        video_id: str = "",
        drill_id: str = "",
        prompt_text: str = "",
        target_text: str = "",
        audio_filename: str = "",
        audio_mime: str = "",
        duration_sec: float = 0.0,
        blind_heard: str = "",
        intelligibility: str = "understood_with_accent",
        headline: str = "",
        fixes: list[dict[str, Any]] | None = None,
        natural_alt: str = "",
        trouble_tags: list[dict[str, Any]] | None = None,
        ambiguous_spans: list[str] | None = None,
        first_listen_clarity: str = "",
        model_used: str = "",
        eval_mode: str = "neon",
    ) -> dict[str, Any]:
        aid = _new_id("spk")
        now = utc_now()
        fixes_list = fixes or []
        tags_list = trouble_tags or []
        spans_list = [str(s).strip()[:120] for s in (ambiguous_spans or []) if str(s).strip()][:5]
        clean_clarity = str(first_listen_clarity or "").strip()[:32]
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO speaking_attempts (
                    id, user_id, profile_id, card_id, video_id, drill_id, prompt_text,
                    target_text, audio_filename, audio_mime, duration_sec, blind_heard,
                    intelligibility, headline, fixes_json, natural_alt, trouble_tags_json,
                    ambiguous_spans_json, first_listen_clarity, model_used, eval_mode, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    aid,
                    user_id,
                    profile_id,
                    card_id,
                    video_id,
                    drill_id,
                    prompt_text[:600],
                    target_text[:600],
                    audio_filename[:160],
                    audio_mime[:60],
                    round(float(duration_sec or 0.0), 2),
                    blind_heard[:600],
                    intelligibility,
                    headline[:300],
                    json.dumps(fixes_list, ensure_ascii=False),
                    natural_alt[:400],
                    json.dumps(tags_list, ensure_ascii=False),
                    json.dumps(spans_list, ensure_ascii=False),
                    clean_clarity,
                    model_used[:60],
                    eval_mode[:20],
                    now,
                ),
            )
            if drill_id:
                conn.execute(
                    """UPDATE speak_drills
                       SET completed_count = completed_count + 1, last_intelligibility = ?
                       WHERE user_id = ? AND profile_id = ? AND id = ?""",
                    (intelligibility, user_id, profile_id, drill_id),
                )
            for t in tags_list:
                tag_key = str(t.get("tag") or "").strip().lower()[:60]
                if not tag_key:
                    continue
                label = str(t.get("label") or tag_key.replace("_", " ").title()).strip()[:100]
                cat = str(t.get("category") or "accent").strip().lower()
                if cat not in {"accent", "grammar", "listening"}:
                    cat = "accent"
                tip = str(t.get("tip") or "").strip()[:240]
                example = (target_text or blind_heard or "")[:160]
                existing = conn.execute(
                    "SELECT id, hit_count FROM trouble_spots WHERE user_id = ? AND profile_id = ? AND tag = ?",
                    (user_id, profile_id, tag_key),
                ).fetchone()
                if existing:
                    conn.execute(
                        """UPDATE trouble_spots
                           SET hit_count = hit_count + 1, label = ?, recent_example = ?,
                               last_tip = COALESCE(NULLIF(?, ''), last_tip),
                               resolved = 0, last_seen_at = ?
                           WHERE id = ?""",
                        (label, example, tip, now, existing["id"]),
                    )
                else:
                    conn.execute(
                        """INSERT INTO trouble_spots (
                            id, user_id, profile_id, tag, category, label, hit_count,
                            recent_example, last_tip, resolved, last_seen_at
                        ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, 0, ?)""",
                        (_new_id("trb"), user_id, profile_id, tag_key, cat, label, example, tip, now),
                    )
            row = conn.execute(
                f"SELECT {_ATTEMPT_SELECT_COLUMNS} FROM speaking_attempts sa WHERE sa.id = ?",
                (aid,),
            ).fetchone()
            assert row is not None
            return self._hydrate_attempt(row)

    def _hydrate_attempt(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["fixes"] = _json_loads(d.pop("fixes_json", "[]"), [])
        d["trouble_tags"] = _json_loads(d.pop("trouble_tags_json", "[]"), [])
        raw_spans = _json_loads(d.pop("ambiguous_spans_json", "[]"), [])
        d["ambiguous_spans"] = [str(s).strip() for s in raw_spans if str(s).strip()] if isinstance(raw_spans, list) else []
        d["first_listen_clarity"] = str(d.get("first_listen_clarity") or "")
        d["video_title"] = str(d.get("video_title") or "")
        return d

    def list_speaking_attempts(
        self,
        user_id: str,
        profile_id: str,
        *,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                f"""SELECT {_ATTEMPT_SELECT_COLUMNS}
                    FROM speaking_attempts sa
                    WHERE sa.user_id = ? AND sa.profile_id = ?
                    ORDER BY sa.created_at DESC LIMIT ?""",
                (user_id, profile_id, limit),
            ).fetchall()
            return [self._hydrate_attempt(r) for r in rows]

    def list_trouble_spots(self, user_id: str, profile_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT * FROM trouble_spots
                   WHERE user_id = ? AND profile_id = ?
                   ORDER BY resolved ASC, hit_count DESC, last_seen_at DESC""",
                (user_id, profile_id),
            ).fetchall()
            return [{**dict(r), "resolved": bool(r["resolved"])} for r in rows]

    def toggle_trouble_spot_resolved(
        self,
        user_id: str,
        trouble_id: str,
        resolved: bool,
        *,
        profile_id: str = "",
    ) -> bool:
        pid = (profile_id or "").strip()
        with self.connect() as conn:
            if pid:
                cur = conn.execute(
                    "UPDATE trouble_spots SET resolved = ? WHERE user_id = ? AND profile_id = ? AND id = ?",
                    (1 if resolved else 0, user_id, pid, trouble_id),
                )
            else:
                cur = conn.execute(
                    "UPDATE trouble_spots SET resolved = ? WHERE user_id = ? AND id = ?",
                    (1 if resolved else 0, user_id, trouble_id),
                )
            return cur.rowcount > 0
