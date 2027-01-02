"""AI Language Tutor routes backed by ``toolbox_core.app_routes.register_advisor_routes``."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, FastAPI, Request

from app.prompts import (
    StreamingProposalSanitizer,
    export_tutor_workspace,
    extract_proposals_with_malformed,
)
from app.proposals import VALID_PROPOSAL_ACTIONS, LanguageProposalContext
from app.routes.deps import AppRuntime, enforce_usage_caps
from toolbox_core.agent_runner import ToolboxAgentRunner, format_recovery_transcript
from toolbox_core.app_routes import TurnPrepResult, register_advisor_routes
from toolbox_core.overrides import load_custom_prompt


class _ProfileScopedTutorStore:
    """Thin adapter scoping Language Lab's tutor threads to the active learner profile."""

    def __init__(self, db: Any) -> None:
        self._db = db

    def __getattr__(self, name: str) -> Any:
        return getattr(self._db, name)

    def list_threads(
        self,
        owner: str,
        *,
        limit: int = 40,
        filters: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        threads = self._db.list_threads(owner, limit=limit, filters=filters)
        if not threads and filters and filters.get("profile_id"):
            prof = self._db.get_active_profile(owner)
            created = self._db.create_thread(owner, prof["id"], f"{prof['name']} Tutor")
            return [created]
        return threads

    def create_thread(
        self,
        owner: str,
        *,
        title: str | None = None,
        thread_id: str | None = None,
        conversation_id: str = "",
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        merged_extra = dict(extra or {})
        prof = self._db.get_active_profile(owner)
        profile_id = str(merged_extra.get("profile_id") or prof["id"])
        merged_extra["profile_id"] = profile_id
        clean_title = (title or "").strip()
        if not clean_title or clean_title == "Language Tutor":
            clean_title = f"{prof['name']} Tutor"
        return self._db.create_thread(
            owner,
            profile_id,
            clean_title,
            thread_id=thread_id,
            conversation_id=conversation_id,
            extra=merged_extra,
        )

    def replace_advisor_proposal(
        self,
        owner: str,
        proposal_id: str,
        updated_envelope: Mapping[str, Any],
        *,
        applied_result: Mapping[str, Any] | None = None,
    ) -> bool:
        updated = dict(updated_envelope)
        action = str(updated.get("action") or updated.get("kind") or "").strip().lower()
        if action:
            updated["action"] = action
            updated["kind"] = action
        meta = updated.get("meta")
        if isinstance(meta, Mapping) and meta.get("result_summary"):
            updated["applied_summary"] = str(meta["result_summary"])
        return bool(
            self._db.replace_advisor_proposal(
                owner,
                proposal_id,
                updated,
                applied_result=applied_result,
            )
        )


class _LanguageTutorRunnerProxy(ToolboxAgentRunner):
    """Bridges ``ToolboxAgentRunner`` and legacy test fakes exposing ``run_turn``."""

    def __init__(self, rt: AppRuntime) -> None:
        self._rt = rt

    def auth_mode_for_role(self, user_role: str) -> str:
        target = self._rt.agy_runner
        if hasattr(target, "auth_mode_for_role") and callable(target.auth_mode_for_role):
            return str(target.auth_mode_for_role(user_role))
        admin_auth = str(getattr(self._rt.cfg, "admin_auth_mode", "antigravity") or "antigravity")
        return "subscription" if (user_role == "admin" and admin_auth != "api_key") else "api_key"

    async def cancel(self, scope_id: str) -> bool:
        target = self._rt.agy_runner
        if hasattr(target, "cancel"):
            return bool(await target.cancel(scope_id))
        return False

    async def stream_turn(
        self,
        *,
        prompt: str,
        scope_id: str,
        user_id: str = "user",
        user_role: str = "member",
        workspace_dir: Path | str | None = None,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
        active_tab: str = "",
        turn_id: str = "",
        timeout_str: str | None = None,
        memory: str | None = None,
        cpus: str | None = None,
        isolate_gemini_dir: Path | str | None = None,
        extra_mounts: Sequence[str | tuple[Path | str, str] | tuple[Path | str, str, str]] = (),
        bridges_status: Mapping[str, Any] | None = None,
        capabilities: Mapping[str, Any] | Sequence[str] | None = None,
        system_prompt: str = "",
        backend: Literal["docker", "gemini_api"] | None = None,
        fallback_prompt: str | Callable[[], str] | None = None,
        user_suite_notes: str = "",
    ) -> AsyncIterator[dict[str, Any]]:
        target = self._rt.agy_runner
        eff_turn_id = turn_id or uuid.uuid4().hex[:10]
        if isinstance(target, ToolboxAgentRunner):
            call_kwargs: dict[str, Any] = {
                "prompt": prompt,
                "scope_id": scope_id,
                "turn_id": eff_turn_id,
                "user_id": user_id,
                "user_role": user_role,
                "workspace_dir": workspace_dir,
                "conversation_id": conversation_id,
                "model": model,
                "effort": effort,
                "active_tab": active_tab,
            }
            if fallback_prompt is not None:
                call_kwargs["fallback_prompt"] = fallback_prompt
            if user_suite_notes:
                call_kwargs["user_suite_notes"] = user_suite_notes
            async for ev in target.stream_turn(**call_kwargs):
                yield ev
            return

        effective_prompt = (
            f"{prompt}\n\n## Personal Suite Instructions\n\n{user_suite_notes.strip()}"
            if (user_suite_notes or "").strip()
            else prompt
        )
        sanitizer = StreamingProposalSanitizer()
        async for ev in target.run_turn(
            scope_key=scope_id,
            turn_id=eff_turn_id,
            user_id=user_id,
            user_role=user_role,
            workspace_dir=workspace_dir,
            prompt=effective_prompt,
            conversation_id=conversation_id,
            model=model,
            active_tab=active_tab,
        ):
            kind = ev.get("type")
            if kind == "delta":
                safe_text, prop_ev = sanitizer.feed_snapshot(str(ev.get("content") or ""))
                yield {"type": "delta", "content": safe_text}
                if prop_ev is not None:
                    yield {"type": "proposal_building", **prop_ev}
            elif kind == "done":
                raw_proposals = ev.get("proposals")
                malformed: list[str] = list(ev.get("malformed_proposals") or [])
                if isinstance(raw_proposals, list) and "clean_text" in ev:
                    clean_prose = str(ev.get("clean_text") or "")
                    proposals: list[dict[str, Any]] = []
                    for prop in raw_proposals:
                        if not isinstance(prop, dict):
                            continue
                        act = str(prop.get("action") or prop.get("kind") or "").strip().lower()
                        if not (self._rt.proposal_registry.has(act) or act in VALID_PROPOSAL_ACTIONS):
                            malformed.append(json.dumps(prop, ensure_ascii=False))
                            continue
                        item = dict(prop)
                        item["action"] = act
                        item["kind"] = act
                        proposals.append(item)
                else:
                    raw_out = str(ev.get("raw_text") or ev.get("content") or "")
                    clean_prose, proposals, parsed_malformed = extract_proposals_with_malformed(raw_out)
                    malformed.extend(parsed_malformed)
                yield {
                    **ev,
                    "type": "done",
                    "clean_text": clean_prose,
                    "content": clean_prose,
                    "proposals": proposals,
                    "malformed_proposals": malformed,
                }
            else:
                yield ev


def register_tutor_routes(
    app: FastAPI,
    *,
    rt: AppRuntime,
    get_current_user_dep: Callable[..., Any],
) -> APIRouter:
    """Register Language Lab's AI Tutor routes via ``toolbox_core.app_routes.register_advisor_routes``."""
    scoped_store = _ProfileScopedTutorStore(rt.db)
    runner_proxy = _LanguageTutorRunnerProxy(rt)

    def _prepare_turn(
        user: dict[str, Any],
        body: Any,
        workspace_dir: Path,
        thread: dict[str, Any] | None,
        request: Request,
    ) -> TurnPrepResult:
        uid = str(user["id"])
        msg_text = body.message.strip()
        prof = rt.db.get_active_profile(uid)
        tid = str((thread or {}).get("id") or "")
        existing_msgs = rt.db.list_messages(uid, tid) if tid else []
        if tid and len(existing_msgs) <= 1 and str((thread or {}).get("title") or "").endswith("Tutor"):
            short_title = msg_text.splitlines()[0][:52].strip()
            if len(short_title) >= 4:
                rt.db.update_thread(uid, tid, title=short_title)

        custom_prompt = load_custom_prompt(rt.cfg.data_dir)
        mem_stats: dict[str, Any] = {
            "due_total": 0,
            "reviewed_today": 0,
            "total_cards": 0,
            "streak_days": 0,
            "decks": [],
        }
        if rt.memory_client.is_configured:
            mem_ctx = rt.memory_client.get_context(str(user["email"]), source_app="language")
            if isinstance(mem_ctx, dict):
                mem_stats = {
                    "due_total": int(mem_ctx.get("due_count") or 0),
                    "reviewed_today": int(mem_ctx.get("reviewed_today") or 0),
                    "total_cards": int(mem_ctx.get("total_cards") or 0),
                    "streak_days": int(mem_ctx.get("streak_days") or 0),
                    "decks": list(mem_ctx.get("decks") or []),
                }
            else:
                mem_summary = rt.memory_client.get_summary(str(user["email"]), source_app="language")
                mem_stats = {
                    "due_total": int(mem_summary.get("due_count") or 0),
                    "reviewed_today": int(mem_summary.get("reviewed_today") or 0),
                    "total_cards": int(mem_summary.get("total_cards") or 0),
                    "streak_days": 0,
                    "decks": [
                        {"name": name, **(vals if isinstance(vals, dict) else {})}
                        for name, vals in (mem_summary.get("by_deck") or {}).items()
                    ],
                }
        ws = export_tutor_workspace(
            workspace_dir,
            profile=prof,
            trouble_spots=rt.db.list_trouble_spots(uid, prof["id"]),
            review_stats=mem_stats,
            recent_speaking=rt.db.list_speaking_attempts(uid, prof["id"], limit=10),
            recent_videos=rt.db.list_videos(uid, prof["id"], status="all"),
            custom_prompt=custom_prompt,
        )
        app_notes = str(
            rt.suite_prefs_db.get_app_override(str(user["email"]), "language").get("ai_notes") or ""
        ).strip()
        turn_parts = [msg_text]
        if app_notes:
            turn_parts.append(f"## App Tutor Notes\n{app_notes}")
        if custom_prompt and not (thread or {}).get("conversation_id"):
            turn_parts.append(f"## Custom User Instructions\n{custom_prompt}")
        turn_prompt = "\n\n".join(turn_parts)
        chosen_model = body.model.strip()
        effort = (
            rt.cfg.admin_default_effort if user["role"] == "admin" else rt.cfg.member_default_effort
        )
        prior = existing_msgs[:-1] if existing_msgs else []

        def _build_recovery_prompt() -> str:
            transcript = format_recovery_transcript(prior)
            base_parts = [msg_text]
            if app_notes:
                base_parts.append(f"## App Tutor Notes\n{app_notes}")
            if custom_prompt:
                base_parts.append(f"## Custom User Instructions\n{custom_prompt}")
            base = "\n\n".join(base_parts)
            return f"{transcript}\n\n{base}" if transcript else base

        return TurnPrepResult(
            prompt=turn_prompt,
            workspace_dir=ws,
            model=chosen_model,
            effort=effort,
            active_tab=str(getattr(body, "active_tab", "") or ""),
            fallback_prompt=_build_recovery_prompt,
        )

    def _enrich_proposals(
        raw_props: list[dict[str, Any]],
        _user: dict[str, Any],
    ) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for prop in raw_props:
            item = dict(prop)
            act = str(item.get("action") or item.get("kind") or "").strip().lower()
            item["action"] = act
            item["kind"] = act
            out.append(item)
        return out

    def _record_usage(
        user: dict[str, Any],
        used_model: str,
        usage: dict[str, Any],
        *,
        auth_mode: str = "",
    ) -> None:
        rt.db.log_usage(
            user_id=user["id"],
            workflow="tutor_chat",
            model=used_model,
            auth_mode=auth_mode or "api_key",
            input_tokens=int(usage.get("input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            cached_tokens=int(usage.get("cached_tokens") or 0),
        )

    return register_advisor_routes(
        app,
        settings=rt.cfg,
        get_current_user=get_current_user_dep,
        runner=runner_proxy,
        proposal_registry=rt.proposal_registry,
        store=scoped_store,
        prefix="/api/tutor",
        owner_key_fn=lambda user: str(user["id"]),
        scope_id_builder=lambda user, _tid: str(user["id"]),
        thread_list_filter=lambda user, _req: {"profile_id": rt.db.get_active_profile(user["id"])["id"]},
        proposal_context_builder=lambda user: LanguageProposalContext(
            user_id=user["id"],
            profile_id=rt.db.get_active_profile(user["id"])["id"],
            db=rt.db,
            memory_client=rt.memory_client,
            user_email=str(user["email"]),
            language_origin=rt.cfg.language_origin,
        ),
        prepare_turn=_prepare_turn,
        enrich_proposals=_enrich_proposals,
        default_thread_title="Language Tutor",
        check_budget=lambda user, _auth_mode: enforce_usage_caps(rt, user),
        record_usage=_record_usage,
        proposal_filter=lambda p: (
            rt.proposal_registry.has(str(p.get("action") or p.get("kind") or "").strip().lower())
            or str(p.get("action") or p.get("kind") or "").strip().lower() in VALID_PROPOSAL_ACTIONS
        ),
        suite_prefs_db=rt.suite_prefs_db,
    )
