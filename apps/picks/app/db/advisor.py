"""AI Curator advisor thread, message, and proposal persistence for Picks."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from toolbox_core.advisor_store import AdvisorStoreConfig, AdvisorStoreMixin

from app.db.schema import VALID_MEDIA, BasePicksDB


class AdvisorMixin(AdvisorStoreMixin, BasePicksDB):
    """Advisor threads, messages, and persisted canonical proposal lookups/updates."""

    ADVISOR_STORE_CONFIG = AdvisorStoreConfig(
        owner_col="user_email",
        threads_table="advisor_threads",
        messages_table="advisor_messages",
        proposals_mode="inline_json",
        proposals_table=None,
        proposals_col="proposals_json",
        usage_table="usage_log",
        conversation_id_col="conversation_id",
        steps_col="steps_json",
        model_col="model_used",
        message_has_owner_col=False,
        default_thread_title="Curator Chat",
        thread_extra_cols=("medium",),
        usage_usd_col="est_usd",
        usage_has_workflow_col=True,
        usage_has_auth_mode_col=True,
        usage_has_cached_tokens_col=True,
        usage_has_total_tokens_col=True,
        usage_has_month_key_col=False,
    )

    def create_thread(
        self,
        owner: str,
        *,
        title: str | None = None,
        thread_id: str | None = None,
        conversation_id: str = "",
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        sanitized_extra: dict[str, Any] = {}
        if extra and "medium" in extra:
            raw_medium = str(extra["medium"] or "").strip().lower()
            sanitized_extra["medium"] = raw_medium if raw_medium in VALID_MEDIA else "book"
        else:
            sanitized_extra["medium"] = "book"
        return super().create_thread(
            owner,
            title=title,
            thread_id=thread_id,
            conversation_id=conversation_id,
            extra=sanitized_extra,
        )

    # ── Legacy route/test aliases ────────────────────────────────────────────

    def list_advisor_threads(self, user_email: str, limit: int = 30) -> list[dict[str, Any]]:
        return self.list_threads(user_email, limit=limit)

    def create_advisor_thread(
        self,
        user_email: str,
        *,
        medium: str = "book",
        title: str = "Curator Chat",
    ) -> dict[str, Any]:
        clean_medium = medium if medium in VALID_MEDIA else "book"
        return self.create_thread(user_email, title=title, extra={"medium": clean_medium})

    def get_advisor_thread(self, user_email: str, thread_id: str) -> dict[str, Any] | None:
        thread = self.get_thread(user_email, thread_id)
        if thread is None:
            return None
        thread["messages"] = self.list_messages(user_email, thread_id)
        return thread

    def update_advisor_thread(
        self,
        user_email: str,
        thread_id: str,
        *,
        title: str | None = None,
        conversation_id: str | None = None,
    ) -> None:
        self.update_thread(
            user_email,
            thread_id,
            title=title[:120] if title is not None else None,
            conversation_id=conversation_id[:200] if conversation_id is not None else None,
        )

    def append_advisor_message(
        self,
        thread_id: str,
        *,
        role: str,
        content: str,
        proposals: list[dict[str, Any]] | None = None,
        steps: list[dict[str, Any]] | None = None,
        model_used: str = "",
    ) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT user_email FROM advisor_threads WHERE id = ?",
                (thread_id,),
            ).fetchone()
        if row is None:
            raise LookupError(f"Thread {thread_id!r} not found.")
        return self.append_message(
            str(row["user_email"]),
            thread_id,
            role=role,
            content=content,
            proposals=proposals,
            steps=steps,
            model=model_used[:80],
            auto_title=False,
        )

    def delete_advisor_thread(self, user_email: str, thread_id: str) -> bool:
        return self.delete_thread(user_email, thread_id)
