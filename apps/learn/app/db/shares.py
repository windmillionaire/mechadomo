"""Cross-user lesson sharing, inbox management, and copy-on-open trail cloning."""

from __future__ import annotations

import sqlite3
from typing import Any

from app.db.schema import BaseDatabase, new_id, utc_now_iso


class SharesMixin(BaseDatabase):
    def create_lesson_share(
        self,
        *,
        owner_user: dict[str, Any],
        lesson_id: str,
        recipient_emails: list[str] | None = None,
        note: str = "",
        include_trail: bool = True,
        target_artifact_slug: str = "",
        target_artifact_title: str = "",
        target_section_id: str = "",
    ) -> dict[str, Any] | None:
        owner_uid = str(owner_user["id"])
        owner_email = str(owner_user.get("email") or "").strip().lower()
        owner_name = str(owner_user.get("name") or "").strip() or (
            owner_email.split("@")[0] if owner_email else "Member"
        )
        clean_note = (note or "").strip()[:300]
        clean_slug = (target_artifact_slug or "").strip()[:120]
        clean_art_title = (target_artifact_title or "").strip()[:160]
        clean_sec = (target_section_id or "").strip()[:80]
        now = utc_now_iso()

        with self.connect() as conn:
            lsn = conn.execute(
                "SELECT * FROM lessons WHERE id = ? AND user_id = ?",
                (lesson_id, owner_uid),
            ).fetchone()
            if not lsn:
                return None

            trail_count = 1
            if include_trail:
                seen = {str(lsn["id"])}
                cur_parent = lsn["parent_lesson_id"]
                while cur_parent and str(cur_parent) not in seen and trail_count < 12:
                    seen.add(str(cur_parent))
                    p = conn.execute(
                        "SELECT id, parent_lesson_id FROM lessons WHERE id = ? AND user_id = ?",
                        (cur_parent, owner_uid),
                    ).fetchone()
                    if not p:
                        break
                    trail_count += 1
                    cur_parent = p["parent_lesson_id"]

            share_id = new_id("shr")
            conn.execute(
                """INSERT INTO lesson_shares
                   (id, owner_user_id, owner_name, owner_email, lesson_id, lesson_title,
                    domain_key, domain_name, note, include_trail, trail_count,
                    target_artifact_slug, target_artifact_title, target_section_id, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    share_id,
                    owner_uid,
                    owner_name,
                    owner_email,
                    lesson_id,
                    str(lsn["title"]),
                    str(lsn["domain_key"]),
                    str(lsn["domain_name"]),
                    clean_note,
                    1 if include_trail else 0,
                    trail_count,
                    clean_slug,
                    clean_art_title,
                    clean_sec,
                    now,
                ),
            )

            clean_recipients: list[str] = []
            seen_recips: set[str] = set()
            for raw in recipient_emails or []:
                em = str(raw or "").strip().lower()
                if not em or em == owner_email or em in seen_recips:
                    continue
                seen_recips.add(em)
                clean_recipients.append(em)
                conn.execute(
                    """INSERT OR IGNORE INTO lesson_share_recipients
                       (share_id, recipient_email, created_at)
                       VALUES (?, ?, ?)""",
                    (share_id, em, now),
                )

            row = conn.execute("SELECT * FROM lesson_shares WHERE id = ?", (share_id,)).fetchone()
        return self._serialize_share(row, recipients=clean_recipients) if row else None

    def list_shared_inbox(self, recipient_email: str, *, limit: int = 12) -> list[dict[str, Any]]:
        norm = (recipient_email or "").strip().lower()
        if not norm:
            return []
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT s.*, r.created_at AS shared_at
                   FROM lesson_share_recipients r
                   JOIN lesson_shares s ON s.id = r.share_id
                   JOIN lessons l ON l.id = s.lesson_id
                   WHERE r.recipient_email = ?
                     AND r.dismissed_at = ''
                     AND r.opened_at = ''
                   ORDER BY r.created_at DESC
                   LIMIT ?""",
                (norm, limit),
            ).fetchall()
        return [self._serialize_share(r) for r in rows]

    def dismiss_shared_inbox_item(self, share_id: str, recipient_email: str) -> bool:
        norm = (recipient_email or "").strip().lower()
        if not norm:
            return False
        with self.connect() as conn:
            cur = conn.execute(
                """UPDATE lesson_share_recipients
                   SET dismissed_at = ?
                   WHERE share_id = ? AND recipient_email = ?""",
                (utc_now_iso(), share_id, norm),
            )
        return cur.rowcount > 0

    def revoke_lesson_share(self, owner_uid: str, lesson_id: str, share_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                """DELETE FROM lesson_shares
                   WHERE id = ? AND lesson_id = ? AND owner_user_id = ?""",
                (share_id, lesson_id, owner_uid),
            )
        return cur.rowcount > 0

    def list_lesson_shares(self, owner_uid: str, lesson_id: str) -> list[dict[str, Any]]:
        """List active shares created by owner_uid for lesson_id with per-recipient opened_at status."""
        with self.connect() as conn:
            share_rows = conn.execute(
                """SELECT * FROM lesson_shares
                   WHERE owner_user_id = ? AND lesson_id = ?
                   ORDER BY created_at DESC
                   LIMIT 50""",
                (owner_uid, lesson_id),
            ).fetchall()
            if not share_rows:
                return []

            share_ids = [str(r["id"]) for r in share_rows]
            placeholders = ",".join("?" for _ in share_ids)

            recip_rows = conn.execute(
                f"""SELECT r.share_id, r.recipient_email, r.opened_at, r.dismissed_at, r.created_at,
                           u.name AS user_name
                    FROM lesson_share_recipients r
                    LEFT JOIN users u ON LOWER(u.email) = r.recipient_email
                    WHERE r.share_id IN ({placeholders})
                    ORDER BY r.created_at ASC, r.recipient_email ASC""",
                share_ids,
            ).fetchall()

            accept_rows = conn.execute(
                f"""SELECT a.share_id, a.accepted_at, u.email AS user_email, u.name AS user_name
                    FROM lesson_share_accepts a
                    JOIN users u ON u.id = a.user_id
                    WHERE a.share_id IN ({placeholders})
                    ORDER BY a.accepted_at ASC""",
                share_ids,
            ).fetchall()

        recips_by_share: dict[str, list[dict[str, Any]]] = {}
        recip_emails_by_share: dict[str, set[str]] = {}
        for r in recip_rows:
            sid = str(r["share_id"])
            email = str(r["recipient_email"] or "").strip().lower()
            if not email:
                continue
            name = str(r["user_name"] or "").strip() or email.split("@")[0]
            opened_at = str(r["opened_at"] or "")
            dismissed_at = str(r["dismissed_at"] or "")
            status = "opened" if opened_at else ("dismissed" if dismissed_at else "pending")
            recips_by_share.setdefault(sid, []).append(
                {
                    "email": email,
                    "name": name,
                    "opened_at": opened_at,
                    "dismissed_at": dismissed_at,
                    "status": status,
                }
            )
            recip_emails_by_share.setdefault(sid, set()).add(email)

        accepts_by_share: dict[str, list[dict[str, Any]]] = {}
        for a in accept_rows:
            sid = str(a["share_id"])
            email = str(a["user_email"] or "").strip().lower()
            if not email:
                continue
            name = str(a["user_name"] or "").strip() or email.split("@")[0]
            accepted_at = str(a["accepted_at"] or "")
            # Backfill opened_at if targeted recipient accepted via share link
            if email in recip_emails_by_share.get(sid, set()):
                for entry in recips_by_share.get(sid, []):
                    if entry["email"] == email and not entry["opened_at"]:
                        entry["opened_at"] = accepted_at
                        entry["status"] = "opened"
                continue
            accepts_by_share.setdefault(sid, []).append(
                {
                    "email": email,
                    "name": name,
                    "opened_at": accepted_at,
                }
            )

        out: list[dict[str, Any]] = []
        for sr in share_rows:
            sid = str(sr["id"])
            recip_details = recips_by_share.get(sid, [])
            open_accepts = accepts_by_share.get(sid, [])
            item = self._serialize_share(sr, recipients=[r["email"] for r in recip_details])
            item["recipient_statuses"] = recip_details
            item["open_link_accepts"] = open_accepts
            item["opened_count"] = sum(1 for r in recip_details if r["opened_at"]) + len(open_accepts)
            out.append(item)
        return out

    def clone_shared_lesson_for_user(
        self,
        share_id: str,
        recipient_user: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, list[tuple[str, str, str, str]]]:
        """Copy-on-open a shared lesson (plus optional ancestor trail) into recipient_user's account."""
        recip_uid = str(recipient_user["id"])
        recip_email = str(recipient_user.get("email") or "").strip().lower()
        now = utc_now_iso()

        with self.connect() as conn:
            share = conn.execute("SELECT * FROM lesson_shares WHERE id = ?", (share_id,)).fetchone()
            if not share:
                return None, []

            owner_uid = str(share["owner_user_id"])
            src_target_id = str(share["lesson_id"])

            # Verify the source lesson still exists
            target_row = conn.execute(
                "SELECT * FROM lessons WHERE id = ? AND user_id = ?",
                (src_target_id, owner_uid),
            ).fetchone()
            if not target_row:
                return None, []

            # Owner opening their own share link opens their original lesson directly
            if owner_uid == recip_uid:
                conn.execute(
                    "UPDATE lessons SET last_opened_at = ? WHERE id = ? AND user_id = ?",
                    (now, src_target_id, owner_uid),
                )
                return (
                    {
                        "lesson_id": src_target_id,
                        "reused": True,
                        "is_owner": True,
                        "target_artifact_slug": str(share["target_artifact_slug"] or ""),
                        "target_section_id": str(share["target_section_id"] or ""),
                        "shared_by_name": "",
                        "shared_note": "",
                    },
                    [],
                )

            # Enforce explicit recipient allowlist when targeted recipients were selected
            # (empty recipient list remains an open household share link).
            recip_rows = conn.execute(
                "SELECT recipient_email FROM lesson_share_recipients WHERE share_id = ?",
                (share_id,),
            ).fetchall()
            if recip_rows:
                allowed_emails = {
                    str(r["recipient_email"] or "").strip().lower() for r in recip_rows
                }
                if not recip_email or recip_email not in allowed_emails:
                    return None, []

            if recip_email:
                conn.execute(
                    """UPDATE lesson_share_recipients
                       SET opened_at = CASE WHEN opened_at = '' THEN ? ELSE opened_at END
                       WHERE share_id = ? AND recipient_email = ?""",
                    (now, share_id, recip_email),
                )

            # Reuse existing cloned copy if this user already accepted this share
            prev = conn.execute(
                "SELECT * FROM lesson_share_accepts WHERE share_id = ? AND user_id = ?",
                (share_id, recip_uid),
            ).fetchone()
            if prev and prev["cloned_lesson_id"]:
                existing_copy = conn.execute(
                    "SELECT id FROM lessons WHERE id = ? AND user_id = ?",
                    (prev["cloned_lesson_id"], recip_uid),
                ).fetchone()
                if existing_copy:
                    conn.execute(
                        "UPDATE lessons SET last_opened_at = ? WHERE id = ? AND user_id = ?",
                        (now, str(existing_copy["id"]), recip_uid),
                    )
                    return (
                        {
                            "lesson_id": str(existing_copy["id"]),
                            "reused": True,
                            "is_owner": False,
                            "target_artifact_slug": str(share["target_artifact_slug"] or ""),
                            "target_section_id": str(prev["target_section_id"] or ""),
                            "shared_by_name": str(share["owner_name"] or ""),
                            "shared_note": str(share["note"] or ""),
                        },
                        [],
                    )

            # Collect chain from root -> ... -> target (if include_trail) or just [target]
            chain_rows: list[sqlite3.Row] = [target_row]
            if int(share["include_trail"] or 0):
                seen_ids = {src_target_id}
                cur_parent = target_row["parent_lesson_id"]
                while cur_parent and str(cur_parent) not in seen_ids and len(chain_rows) < 12:
                    seen_ids.add(str(cur_parent))
                    p = conn.execute(
                        "SELECT * FROM lessons WHERE id = ? AND user_id = ?",
                        (cur_parent, owner_uid),
                    ).fetchone()
                    if not p:
                        break
                    chain_rows.append(p)
                    cur_parent = p["parent_lesson_id"]
                chain_rows.reverse()

            old_to_new_lesson: dict[str, str] = {}
            old_to_new_meta: dict[str, tuple[str, int]] = {}  # src_id -> (root_id, depth_level)
            old_to_new_section: dict[str, str] = {}
            file_copy_jobs: list[tuple[str, str, str, str]] = []

            for idx, src in enumerate(chain_rows):
                src_id = str(src["id"])
                is_target = idx == len(chain_rows) - 1

                # For ancestor nodes in a trail, reuse an already-cloned copy if the recipient has one
                if not is_target:
                    reused_anc = conn.execute(
                        """SELECT id, root_lesson_id, depth_level
                           FROM lessons
                           WHERE user_id = ? AND cloned_from_lesson_id = ?
                           ORDER BY last_opened_at DESC LIMIT 1""",
                        (recip_uid, src_id),
                    ).fetchone()
                    if reused_anc:
                        anc_id = str(reused_anc["id"])
                        old_to_new_lesson[src_id] = anc_id
                        old_to_new_meta[src_id] = (
                            str(reused_anc["root_lesson_id"] or anc_id),
                            int(reused_anc["depth_level"] or 0),
                        )
                        continue

                new_lsn_id = new_id("lsn")
                src_parent = src["parent_lesson_id"]
                mapped_parent = old_to_new_lesson.get(str(src_parent)) if src_parent else None
                if mapped_parent and str(src_parent) in old_to_new_meta:
                    root_id, parent_depth = old_to_new_meta[str(src_parent)]
                    depth_level = parent_depth + 1
                else:
                    root_id = new_lsn_id
                    depth_level = 0

                mapped_parent_sec = old_to_new_section.get(str(src["parent_section_id"] or ""), "")

                conn.execute(
                    """INSERT INTO lessons
                       (id, user_id, domain_key, domain_name, title, subtitle, hook, connections,
                        key_takeaways_json, threads_json, parent_lesson_id, parent_section_id,
                        root_lesson_id, depth_level, depth_mode, status, model_used,
                        created_at, updated_at, last_opened_at, completed_at,
                        shared_by_name, shared_note, source_share_id, cloned_from_lesson_id)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'reading', ?, ?, ?, ?, '', ?, ?, ?, ?)""",
                    (
                        new_lsn_id,
                        recip_uid,
                        str(src["domain_key"]),
                        str(src["domain_name"]),
                        str(src["title"]),
                        str(src["subtitle"]),
                        str(src["hook"]),
                        str(src["connections"]),
                        str(src["key_takeaways_json"]),
                        str(src["threads_json"]),
                        mapped_parent,
                        mapped_parent_sec,
                        root_id,
                        depth_level,
                        str(src["depth_mode"] or "standard"),
                        str(src["model_used"] or ""),
                        now,
                        now,
                        now,
                        str(share["owner_name"] or ""),
                        str(share["note"] or "") if is_target else "",
                        share_id,
                        src_id,
                    ),
                )
                old_to_new_lesson[src_id] = new_lsn_id
                old_to_new_meta[src_id] = (root_id, depth_level)

                # Clone sections
                sec_rows = conn.execute(
                    "SELECT * FROM lesson_sections WHERE lesson_id = ? ORDER BY position ASC",
                    (src_id,),
                ).fetchall()
                for sr in sec_rows:
                    old_sid = str(sr["id"])
                    new_sid = new_id("sec")
                    old_to_new_section[old_sid] = new_sid
                    conn.execute(
                        """INSERT INTO lesson_sections
                           (id, lesson_id, user_id, position, heading, body_md, svg_markup,
                            svg_caption, threads_json, is_deep_addition, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            new_sid,
                            new_lsn_id,
                            recip_uid,
                            int(sr["position"]),
                            str(sr["heading"]),
                            str(sr["body_md"]),
                            str(sr["svg_markup"]),
                            str(sr["svg_caption"]),
                            str(sr["threads_json"]),
                            int(sr["is_deep_addition"] or 0),
                            now,
                        ),
                    )

                # Clone inline expansions
                exp_rows = conn.execute(
                    "SELECT * FROM section_expansions WHERE lesson_id = ? ORDER BY created_at ASC",
                    (src_id,),
                ).fetchall()
                for er in exp_rows:
                    mapped_sid = old_to_new_section.get(str(er["section_id"]))
                    if not mapped_sid:
                        continue
                    conn.execute(
                        """INSERT INTO section_expansions
                           (id, lesson_id, section_id, user_id, prompt_focus, title, body_md,
                            threads_json, model_used, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            new_id("exp"),
                            new_lsn_id,
                            mapped_sid,
                            recip_uid,
                            str(er["prompt_focus"] or ""),
                            str(er["title"]),
                            str(er["body_md"]),
                            str(er["threads_json"]),
                            str(er["model_used"] or ""),
                            now,
                        ),
                    )

                # Clone media metadata (files copied on disk after commit)
                media_rows = conn.execute(
                    "SELECT * FROM lesson_media WHERE lesson_id = ? ORDER BY created_at ASC",
                    (src_id,),
                ).fetchall()
                for mr in media_rows:
                    conn.execute(
                        """INSERT INTO lesson_media
                           (id, lesson_id, section_id, user_id, source, title, caption,
                            attribution, source_url, filename, mime_type, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            new_id("med"),
                            new_lsn_id,
                            old_to_new_section.get(str(mr["section_id"] or ""), ""),
                            recip_uid,
                            str(mr["source"]),
                            str(mr["title"]),
                            str(mr["caption"]),
                            str(mr["attribution"]),
                            str(mr["source_url"]),
                            str(mr["filename"]),
                            str(mr["mime_type"]),
                            now,
                        ),
                    )

                # Clone cached lesson-level recommendations if present
                rec_row = conn.execute(
                    """SELECT * FROM recommendation_batches
                       WHERE user_id = ? AND scope_type = 'lesson' AND scope_key = ?
                       ORDER BY created_at DESC LIMIT 1""",
                    (owner_uid, src_id),
                ).fetchone()
                if rec_row:
                    conn.execute(
                        """INSERT INTO recommendation_batches
                           (id, user_id, scope_type, scope_key, scope_label,
                            books_json, videos_json, model_used, created_at)
                           VALUES (?, ?, 'lesson', ?, ?, ?, ?, ?, ?)""",
                        (
                            new_id("rec"),
                            recip_uid,
                            new_lsn_id,
                            str(rec_row["scope_label"]),
                            str(rec_row["books_json"]),
                            str(rec_row["videos_json"]),
                            str(rec_row["model_used"] or ""),
                            now,
                        ),
                    )

                file_copy_jobs.append((owner_uid, src_id, recip_uid, new_lsn_id))

            final_lesson_id = old_to_new_lesson[src_target_id]
            mapped_target_sec = old_to_new_section.get(str(share["target_section_id"] or ""), "")

            conn.execute(
                """INSERT INTO lesson_share_accepts
                   (share_id, user_id, cloned_lesson_id, target_section_id, accepted_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(share_id, user_id) DO UPDATE SET
                     cloned_lesson_id = excluded.cloned_lesson_id,
                     target_section_id = excluded.target_section_id,
                     accepted_at = excluded.accepted_at""",
                (share_id, recip_uid, final_lesson_id, mapped_target_sec, now),
            )

        return (
            {
                "lesson_id": final_lesson_id,
                "reused": False,
                "is_owner": False,
                "target_artifact_slug": str(share["target_artifact_slug"] or ""),
                "target_section_id": mapped_target_sec,
                "shared_by_name": str(share["owner_name"] or ""),
                "shared_note": str(share["note"] or ""),
            },
            file_copy_jobs,
        )
