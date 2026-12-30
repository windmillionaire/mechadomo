"""Taste profiles, genre/creator analytics, exploration trails, and full user exports for Picks."""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

from app.db.library import LibraryMixin
from app.db.schema import (
    DEFAULT_GENRES,
    VALID_MEDIA,
    VALID_RATINGS,
    _json_loads,
    _row_to_item,
    _row_to_step,
    new_id,
    utc_now,
)


class TasteTrailsMixin(LibraryMixin):
    """Taste summary aggregations, exploration trails, and atomic JSON data export."""

    # ── Taste Profile & Stats ─────────────────────────────────────────────────

    def get_taste_notes(self, user_email: str, medium: str) -> str:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT notes FROM taste_profiles WHERE user_email = ? AND medium = ?",
                (user_email, medium),
            ).fetchone()
            return str(row["notes"]) if row else ""

    def set_taste_notes(self, user_email: str, medium: str, notes: str) -> str:
        clean = str(notes or "").strip()[:4000]
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO taste_profiles (user_email, medium, notes, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_email, medium) DO UPDATE SET notes = excluded.notes, updated_at = excluded.updated_at
                """,
                (user_email, medium, clean, now),
            )
        return clean

    def compute_taste_summary(self, user_email: str, medium: str) -> dict[str, Any]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM library_items WHERE user_email = ? AND medium = ?",
                (user_email, medium),
            ).fetchall()
        items = [_row_to_item(r) for r in rows]
        status_counts = Counter(it["status"] for it in items)
        rating_counts = Counter(it["rating"] for it in items if it["status"] == "consumed" and it["rating"])
        genre_counts: Counter[str] = Counter()
        status_genre_counts: dict[str, Counter[str]] = {
            "all": Counter(),
            "want": Counter(),
            "consumed": Counter(),
            "passed": Counter(),
        }
        genre_greats: dict[str, list[str]] = {}
        subgenre_counts: Counter[str] = Counter()
        creator_scores: Counter[str] = Counter()
        creator_counts: Counter[str] = Counter()
        decade_counts: Counter[str] = Counter()
        great_items: list[dict[str, Any]] = []
        anti_items: list[dict[str, Any]] = []
        want_items: list[dict[str, Any]] = []

        score_map = {"Great": 3, "Good": 1, "Meh": -1, "Bad": -2}
        for it in items:
            st = it["status"]
            for g in it["genres"]:
                status_genre_counts["all"][g] += 1
                if st in status_genre_counts:
                    status_genre_counts[st][g] += 1
            if st == "want":
                want_items.append(it)
            if st != "consumed":
                continue
            rating = it["rating"]
            weight = score_map.get(rating, 0)
            for g in it["genres"]:
                genre_counts[g] += 1
                if rating == "Great":
                    genre_greats.setdefault(g, []).append(it["title"])
            if it["subgenre"]:
                subgenre_counts[it["subgenre"]] += 1
            if it["creator"]:
                creator_counts[it["creator"]] += 1
                creator_scores[it["creator"]] += max(1, weight) if weight >= 0 else weight
            if it["release_year"]:
                dec = f"{(int(it['release_year']) // 10) * 10}s"
                decade_counts[dec] += 1
            if rating == "Great":
                great_items.append(it)
            elif rating in ("Meh", "Bad"):
                anti_items.append(it)

        # Build genre cards (default genres + any user genres)
        all_genre_names = list(DEFAULT_GENRES.get(medium, []))
        for g, _ in genre_counts.most_common():
            if g not in all_genre_names:
                all_genre_names.append(g)

        genre_cards: list[dict[str, Any]] = []
        for g in all_genre_names:
            greats = genre_greats.get(g, [])[:3]
            genre_cards.append(
                {
                    "name": g,
                    "count": genre_counts.get(g, 0),
                    "great_count": len(genre_greats.get(g, [])),
                    "sample_greats": greats,
                }
            )
        genre_cards.sort(key=lambda c: (-int(c["count"]), str(c["name"])))

        top_creators = [
            {"name": name, "count": creator_counts[name], "score": score}
            for name, score in creator_scores.most_common(12)
            if score > 0
        ]

        return {
            "medium": medium,
            "total": len(items),
            "counts": {
                "want": status_counts.get("want", 0),
                "consumed": status_counts.get("consumed", 0),
                "passed": status_counts.get("passed", 0),
            },
            "ratings": {r: rating_counts.get(r, 0) for r in VALID_RATINGS},
            "genres": genre_cards,
            "genres_by_status": {
                key: [
                    {"name": name, "count": cnt}
                    for name, cnt in sorted(ctr.items(), key=lambda kv: (-kv[1], kv[0]))
                ]
                for key, ctr in status_genre_counts.items()
            },
            "top_subgenres": [
                {"name": name, "count": cnt} for name, cnt in subgenre_counts.most_common(12)
            ],
            "top_creators": top_creators,
            "decades": [{"decade": d, "count": c} for d, c in sorted(decade_counts.items())],
            "sample_greats": [
                {
                    "id": it["id"],
                    "title": it["title"],
                    "creator": it["creator"],
                    "release_year": it["release_year"],
                    "genres": it["genres"],
                }
                for it in great_items[:16]
            ],
            "anti_count": len(anti_items),
            "want_count": len(want_items),
            "notes": self.get_taste_notes(user_email, medium),
        }

    # ── Exploration Trails ────────────────────────────────────────────────────

    def create_trail(
        self,
        user_email: str,
        *,
        medium: str,
        title: str,
        seed_query: str = "",
        seed_genre: str = "",
        refiners: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        trail_id = new_id("trl")
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO trails (id, user_email, medium, title, seed_query, seed_genre, refiners_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trail_id,
                    user_email,
                    medium,
                    title[:160],
                    seed_query[:500],
                    seed_genre[:80],
                    json.dumps(refiners or {}, ensure_ascii=False),
                    now,
                    now,
                ),
            )
        trail = self.get_trail(user_email, trail_id)
        assert trail is not None
        return trail

    def add_trail_step(
        self,
        user_email: str,
        trail_id: str,
        *,
        parent_step_id: str = "",
        depth: int = 0,
        label: str,
        steer_prompt: str = "",
        anchor_title: str = "",
        anchor_creator: str = "",
        picks: list[dict[str, Any]],
        pivot_chips: list[str],
        excluded_titles: list[str],
        model_used: str = "",
    ) -> dict[str, Any]:
        step_id = new_id("stp")
        now = utc_now()
        with self.connect() as conn:
            owner = conn.execute(
                "SELECT id FROM trails WHERE id = ? AND user_email = ?",
                (trail_id, user_email),
            ).fetchone()
            if not owner:
                raise ValueError("Trail not found.")
            conn.execute(
                """
                INSERT INTO trail_steps (
                    id, trail_id, parent_step_id, depth, label, steer_prompt,
                    anchor_title, anchor_creator, picks_json, pivot_chips_json,
                    excluded_titles_json, model_used, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    step_id,
                    trail_id,
                    parent_step_id,
                    depth,
                    label[:120],
                    steer_prompt[:600],
                    anchor_title[:240],
                    anchor_creator[:180],
                    json.dumps(picks, ensure_ascii=False),
                    json.dumps(pivot_chips, ensure_ascii=False),
                    json.dumps(excluded_titles[:120], ensure_ascii=False),
                    model_used[:80],
                    now,
                ),
            )
            conn.execute(
                "UPDATE trails SET updated_at = ? WHERE id = ?",
                (now, trail_id),
            )
            row = conn.execute("SELECT * FROM trail_steps WHERE id = ?", (step_id,)).fetchone()
            assert row is not None
            return _row_to_step(row)

    def get_trail(self, user_email: str, trail_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM trails WHERE id = ? AND user_email = ?",
                (trail_id, user_email),
            ).fetchone()
            if not row:
                return None
            steps = conn.execute(
                "SELECT * FROM trail_steps WHERE trail_id = ? ORDER BY created_at ASC",
                (trail_id,),
            ).fetchall()
        d = dict(row)
        d["refiners"] = _json_loads(d.pop("refiners_json", "{}"), {})
        d["steps"] = [_row_to_step(s) for s in steps]
        return d

    def list_trails(
        self,
        user_email: str,
        *,
        medium: str | None = None,
        limit: int = 12,
    ) -> list[dict[str, Any]]:
        where = ["t.user_email = ?"]
        params: list[Any] = [user_email]
        if medium in VALID_MEDIA:
            where.append("t.medium = ?")
            params.append(medium)
        out = []
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT t.*,
                       (SELECT COUNT(*) FROM trail_steps s WHERE s.trail_id = t.id) AS step_count,
                       (
                           SELECT s.picks_json
                           FROM trail_steps s
                           WHERE s.trail_id = t.id
                           ORDER BY s.created_at DESC, s.rowid DESC
                           LIMIT 1
                       ) AS latest_picks_json
                FROM trails t
                WHERE {' AND '.join(where)}
                ORDER BY t.updated_at DESC
                LIMIT ?
                """,
                [*params, max(1, min(limit, 50))],
            ).fetchall()
            for r in rows:
                d = dict(r)
                d["refiners"] = _json_loads(d.pop("refiners_json", "{}"), {})
                latest_picks = _json_loads(d.pop("latest_picks_json", "[]") or "[]", [])
                pick_titles: list[str] = []
                total_pick_count = 0
                seen: set[str] = set()
                trail_medium = str(d.get("medium") or "")
                if isinstance(latest_picks, list):
                    for p in latest_picks:
                        if not isinstance(p, dict):
                            continue
                        title = str(p.get("title") or "").strip()
                        key = title.casefold()
                        if not title or key in seen:
                            continue
                        seen.add(key)
                        total_pick_count += 1
                        match = self._match_item_in_conn(
                            conn,
                            user_email,
                            str(p.get("medium") or trail_medium),
                            title=title,
                            creator=str(p.get("creator") or ""),
                        )
                        if match:
                            continue
                        pick_titles.append(title)
                d["pick_titles"] = pick_titles
                d["total_pick_count"] = total_pick_count
                out.append(d)
        return out

    def delete_trail(self, user_email: str, trail_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM trails WHERE id = ? AND user_email = ?",
                (trail_id, user_email),
            )
            return cur.rowcount > 0

    def export_user_data(self, user_email: str) -> dict[str, Any]:
        with self.connect() as conn:
            # Keep all parts of the export on the same SQLite snapshot.
            if not conn.in_transaction:
                conn.execute("BEGIN")
            books = self._all_items(conn, user_email, "book")
            movies = self._all_items(conn, user_email, "movie")
            notes = dict(
                conn.execute("SELECT medium, notes FROM taste_profiles WHERE user_email = ?", (user_email,))
            )
            trails: dict[str, dict[str, Any]] = {}
            for row in conn.execute(
                "SELECT * FROM trails WHERE user_email = ? ORDER BY updated_at DESC, id",
                (user_email,),
            ):
                trail = dict(row)
                trail["refiners"] = _json_loads(trail.pop("refiners_json"), {})
                trail["steps"] = []
                trail["step_count"] = 0
                trails[trail["id"]] = trail
            for row in conn.execute(
                """SELECT s.* FROM trail_steps s JOIN trails t ON t.id = s.trail_id
                   WHERE t.user_email = ? ORDER BY s.created_at, s.id""",
                (user_email,),
            ):
                trail = trails[row["trail_id"]]
                trail["steps"].append(_row_to_step(row))
                trail["step_count"] += 1
        return {
            "exported_at": utc_now(),
            "user_email": user_email,
            "taste_notes": {medium: notes.get(medium, "") for medium in VALID_MEDIA},
            "books": books,
            "movies": movies,
            "trails": list(trails.values()),
        }
