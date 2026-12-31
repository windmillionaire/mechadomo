"""YouTube immersion videos persistence mixin for Language Lab."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from app.db.base import DatabaseBase
from app.db.schema import _json_loads, _new_id, utc_now


class VideosMixin(DatabaseBase):
    """CRUD and Gemini breakdown persistence for YouTube immersion videos."""

    def _hydrate_video(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["breakdown"] = _json_loads(d.pop("breakdown_json", "{}"), {})
        return d

    def upsert_video(
        self,
        user_id: str,
        profile_id: str,
        *,
        youtube_id: str,
        title: str,
        channel: str = "",
        duration_sec: int = 0,
        thumbnail_url: str = "",
        topic_tag: str = "",
        dialect_tag: str = "",
        cefr_estimate: str = "",
        status: str = "queued",
    ) -> dict[str, Any]:
        now = utc_now()
        yt_id = youtube_id.strip()[:32]
        with self.transaction() as conn:
            existing = conn.execute(
                "SELECT id FROM videos WHERE user_id = ? AND profile_id = ? AND youtube_id = ?",
                (user_id, profile_id, yt_id),
            ).fetchone()
            if existing:
                vid = str(existing["id"])
                conn.execute(
                    """UPDATE videos
                       SET title = COALESCE(NULLIF(?, ''), title),
                           channel = COALESCE(NULLIF(?, ''), channel),
                           duration_sec = CASE WHEN ? > 0 THEN ? ELSE duration_sec END,
                           thumbnail_url = COALESCE(NULLIF(?, ''), thumbnail_url),
                           topic_tag = COALESCE(NULLIF(?, ''), topic_tag),
                           dialect_tag = COALESCE(NULLIF(?, ''), dialect_tag),
                           cefr_estimate = COALESCE(NULLIF(?, ''), cefr_estimate),
                           updated_at = ?
                       WHERE id = ?""",
                    (
                        title.strip()[:200],
                        channel.strip()[:120],
                        int(duration_sec or 0),
                        int(duration_sec or 0),
                        thumbnail_url.strip()[:300],
                        topic_tag.strip()[:60],
                        dialect_tag.strip()[:40],
                        cefr_estimate.strip()[:20],
                        now,
                        vid,
                    ),
                )
            else:
                vid = _new_id("vid")
                conn.execute(
                    """INSERT INTO videos (
                        id, user_id, profile_id, youtube_id, title, channel, duration_sec,
                        thumbnail_url, topic_tag, dialect_tag, cefr_estimate, status,
                        breakdown_json, analyzed_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', '', ?, ?)""",
                    (
                        vid,
                        user_id,
                        profile_id,
                        yt_id,
                        title.strip()[:200] or f"YouTube Video ({yt_id})",
                        channel.strip()[:120],
                        max(0, int(duration_sec or 0)),
                        thumbnail_url.strip()[:300] or f"https://i.ytimg.com/vi/{yt_id}/hqdefault.jpg",
                        topic_tag.strip()[:60],
                        dialect_tag.strip()[:40],
                        cefr_estimate.strip()[:20],
                        status if status in {"queued", "watched", "archived"} else "queued",
                        now,
                        now,
                    ),
                )
            video = self.get_video(user_id, vid)
            assert video is not None
            return video

    def get_video(self, user_id: str, video_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM videos WHERE user_id = ? AND id = ?",
                (user_id, video_id),
            ).fetchone()
            return self._hydrate_video(row) if row else None

    def get_video_by_youtube_id(
        self,
        user_id: str,
        profile_id: str,
        youtube_id: str,
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM videos WHERE user_id = ? AND profile_id = ? AND youtube_id = ?",
                (user_id, profile_id, youtube_id.strip()[:32]),
            ).fetchone()
            return self._hydrate_video(row) if row else None

    def restore_video_snapshot(
        self,
        user_id: str,
        video_id: str,
        snapshot: dict[str, Any],
    ) -> dict[str, Any] | None:
        with self.transaction() as conn:
            cur = conn.execute(
                """UPDATE videos
                   SET title = ?, channel = ?, duration_sec = ?, thumbnail_url = ?,
                       topic_tag = ?, dialect_tag = ?, cefr_estimate = ?, status = ?, updated_at = ?
                   WHERE user_id = ? AND id = ?""",
                (
                    str(snapshot.get("title") or "")[:200],
                    str(snapshot.get("channel") or "")[:120],
                    max(0, int(snapshot.get("duration_sec") or 0)),
                    str(snapshot.get("thumbnail_url") or "")[:300],
                    str(snapshot.get("topic_tag") or "")[:60],
                    str(snapshot.get("dialect_tag") or "")[:40],
                    str(snapshot.get("cefr_estimate") or "")[:20],
                    str(snapshot.get("status") or "queued"),
                    utc_now(),
                    user_id,
                    video_id,
                ),
            )
            if cur.rowcount == 0:
                return None
            return self.get_video(user_id, video_id)

    def list_videos(
        self,
        user_id: str,
        profile_id: str,
        *,
        status: str = "",
        topic_tag: str = "",
    ) -> list[dict[str, Any]]:
        clauses = ["user_id = ?", "profile_id = ?"]
        params: list[Any] = [user_id, profile_id]
        if status and status != "all":
            clauses.append("status = ?")
            params.append(status)
        if topic_tag:
            clauses.append("topic_tag = ?")
            params.append(topic_tag)
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM videos WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC",
                params,
            ).fetchall()
            return [self._hydrate_video(r) for r in rows]

    def save_video_breakdown(
        self,
        user_id: str,
        video_id: str,
        breakdown: dict[str, Any],
        *,
        dialect_tag: str = "",
        cefr_estimate: str = "",
    ) -> dict[str, Any] | None:
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """UPDATE videos
                   SET breakdown_json = ?,
                       dialect_tag = COALESCE(NULLIF(?, ''), dialect_tag),
                       cefr_estimate = COALESCE(NULLIF(?, ''), cefr_estimate),
                       analyzed_at = ?,
                       updated_at = ?
                   WHERE user_id = ? AND id = ?""",
                (
                    json.dumps(breakdown, ensure_ascii=False),
                    dialect_tag.strip()[:40],
                    cefr_estimate.strip()[:20],
                    now,
                    now,
                    user_id,
                    video_id,
                ),
            )
        return self.get_video(user_id, video_id)

    def update_video_status(self, user_id: str, video_id: str, status: str) -> dict[str, Any] | None:
        if status not in {"queued", "watched", "archived"}:
            return None
        with self.connect() as conn:
            conn.execute(
                "UPDATE videos SET status = ?, updated_at = ? WHERE user_id = ? AND id = ?",
                (status, utc_now(), user_id, video_id),
            )
        return self.get_video(user_id, video_id)

    def delete_video(self, user_id: str, video_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM videos WHERE user_id = ? AND id = ?", (user_id, video_id))
            return cur.rowcount > 0

    def analyzed_youtube_seconds_today(self) -> int:
        day_prefix = utc_now()[:10]
        with self.connect() as conn:
            row = conn.execute(
                """SELECT COALESCE(SUM(CASE WHEN v.duration_sec > 0 THEN v.duration_sec ELSE 360 END), 0)
                   FROM videos v
                   LEFT JOIN users u ON u.id = v.user_id
                   WHERE v.analyzed_at LIKE ?
                     AND LOWER(COALESCE(u.email, '')) NOT LIKE '%+sample@%'
                     AND LOWER(COALESCE(u.email, '')) NOT LIKE '%-sample@%'""",
                (f"{day_prefix}%",),
            ).fetchone()
            return int(row[0] or 0)
